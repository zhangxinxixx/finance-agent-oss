"""Prepared bodies are derived, immutable, atomic, and never rendered by GET."""

import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import get_structure_object, get_structure_result, persist_structure_result
from apps.worker.pipelines import cme, cme_persistence
from database.migrations.runtime import get_repository_alembic_head
from database.models.cme_publication import CmePublicationEvent
from database.models.cme_results import CmeResultInput, CmeResultVersion
from database.models.cme_serving import CmeServingDocument
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_serving import CmeServingConflict, get_serving_document, put_serving_document
from tests.database.test_cme_results import pg as pg_fixture, seed
from tests.worker.test_cme_persistence import ingest

pg = pg_fixture


def test_exposure_total_uses_all_rows_preserves_signed_zero_and_unknown_proxy():
    def exposure(expiry, vega, theta, method="black76"):
        return SimpleNamespace(expiry=expiry, method=method, iv=.2,
                               vega_exposure_1vol=vega, theta_exposure_day=theta)
    result = SimpleNamespace(expiries=["DEC26", "JAN27", "FEB27", "MAR27"], exposures=[
        *[exposure("DEC26", 1, -2) for _ in range(15)],
        exposure("JAN27", 5, -7), exposure("JAN27", -5, 7),
        exposure("FEB27", 1, -2), exposure("FEB27", 0, 0, method="proxy"),
    ])
    totals = cme_persistence._serving_exposure_totals(result)
    assert totals["DEC26"] == {"total_vega": 15, "total_theta": -30}
    assert totals["JAN27"] == {"total_vega": 0, "total_theta": 0}
    assert totals["FEB27"] == totals["MAR27"] == {"total_vega": None, "total_theta": None}


def test_full_typed_exposure_document_and_database_hash_constraints(pg):
    engine, config = pg
    with Session(engine) as db:
        snapshot, history, _ = seed(db, days=1)
        record = persist_structure_result(db, snapshot, input_rows=history[max(history)])
        identity, original_hash = record.id, record.content_hash
        with pytest.raises(CmeServingConflict, match="paired typed"):
            cme_persistence.generate_cme_serving_documents(db, structure_result_id=identity,
                                                         decision_result_ids=[identity])
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 0
        cme_persistence.generate_cme_serving_documents(db, structure_result_id=identity, decision_result_ids=[])
        document = get_serving_document(db, result_id=identity, kind="snapshot")
        original_time = document.generated_at
        payload = json.loads(document.body_text)
        typed = get_structure_object(db, identity)
        for expiry in typed.expiries:
            exposures = [row for row in typed.exposures if row.expiry == expiry]
            assert len(exposures) > 10
            value = payload["exposure"][expiry]
            assert value["total_vega"] == math.fsum(row.vega_exposure_1vol for row in exposures)
            assert value["total_theta"] == math.fsum(row.theta_exposure_day for row in exposures) < 0
            assert value["total_vega"] != sum(row["vex"] for row in value["vex_top"])
        assert "total_vega" not in get_structure_result(db, identity)["exposure"][typed.expiries[0]]
        assert record.content_hash == original_hash
        assert document.content_sha256 == hashlib.sha256(document.body_text.encode()).hexdigest()
        same = put_serving_document(db, result_id=identity, kind="snapshot", body_text=document.body_text)
        assert same.generated_at == original_time
        with pytest.raises(CmeServingConflict):
            put_serving_document(db, result_id=identity, kind="snapshot", body_text="{}")
        with pytest.raises(CmeServingConflict):
            put_serving_document(db, result_id=identity, kind="decision", body_text="{}")
        db.commit()
        db.add(CmeServingDocument(id=str(uuid4())))
        assert get_serving_document(db, result_id=identity, kind="snapshot") is not None
        db.rollback()  # a read did not flush the caller's incomplete entity
        for operation in (
            text("UPDATE cme_serving_document SET body_text='{}' WHERE result_id=:identity"),
            text("DELETE FROM cme_serving_document WHERE result_id=:identity"),
            text("INSERT INTO cme_serving_document SELECT :id,result_id,'snapshot','bad-hash','application/json','{}',content_sha256,generated_at FROM cme_serving_document LIMIT 1"),
        ):
            with pytest.raises(IntegrityError) as error, db.begin_nested():
                db.execute(operation, {"identity": identity, "id": str(uuid4())})
            assert error.value.orig.pgcode == "23514"
        with pytest.raises(IntegrityError) as error, db.begin_nested():
            db.execute(text("INSERT INTO cme_serving_document SELECT :id,result_id,kind,template_version,content_type,body_text,content_sha256,generated_at FROM cme_serving_document LIMIT 1"), {"id": str(uuid4())})
        assert error.value.orig.pgcode == "23505"
        db.rollback()
    with pytest.raises(RuntimeError, match="populated CME"):
        command.downgrade(config, "20261024_0015")


def test_missing_projection_is_backfilled_by_worker_without_changing_result_identity(pg, monkeypatch, tmp_path):
    engine, config = pg
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path)
        with monkeypatch.context() as old:
            old.setattr(cme_persistence, "generate_cme_serving_documents", lambda *a, **kw: None)
            old.setattr(cme, "export_cme_result", lambda *a, **kw: {"status": "deferred"})
            first = cme.run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="old-published")
        old_hashes = list(db.execute(select(CmeResultVersion.id, CmeResultVersion.identity_hash,
                                           CmeResultVersion.content_hash).order_by(CmeResultVersion.id)))
        assert len(old_hashes) == 21
        db.commit()
    command.upgrade(config, "head")
    with Session(engine, expire_on_commit=False) as db:
        statements = []
        def capture(connection, cursor, statement, parameters, context, many):
            statements.append(statement.lstrip().upper())
        event.listen(engine, "before_cursor_execute", capture)
        try:
            assert get_serving_document(db, result_id=first["persistence"]["result_id"], kind="snapshot") is None
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert statements and all(statement.startswith("SELECT") for statement in statements)
        replay = cme.run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="old-published")
        assert replay["persistence"]["replayed"]
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 24
        assert list(db.execute(select(CmeResultVersion.id, CmeResultVersion.identity_hash,
                                      CmeResultVersion.content_hash).order_by(CmeResultVersion.id))) == old_hashes
        snapshot_id = replay["persistence"]["result_id"]
        assert json.loads(get_serving_document(db, result_id=snapshot_id, kind="snapshot").body_text)["snapshot_id"] == snapshot_id
        for identity in replay["persistence"]["decision_result_ids"]:
            decision = json.loads(get_serving_document(db, result_id=identity, kind="decision").body_text)
            assert decision["meta"]["input_snapshot_ids"] == [snapshot_id]
            assert decision["meta"]["structure_result_id"] == snapshot_id
            assert decision["meta"]["result_id"] == identity
        assert get_serving_document(db, result_id=snapshot_id, kind="html").body_text


def test_documents_exist_before_publish_and_publication_failure_rolls_back_together(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path)
        def fail_publish(session, **kwargs):
            assert session.scalar(select(func.count()).select_from(CmeServingDocument)) == 24
            assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
            raise RuntimeError("publication rejected after rendering")
        monkeypatch.setattr(cme_persistence, "publish_page", fail_publish)
        with pytest.raises(RuntimeError, match="publication rejected"):
            cme.run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="atomic-serving")
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 0
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 0
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0


def test_bad_total_keeps_prepared_audit_documents_without_publication(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path, bad_total=True)
        summary = cme.run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="bad-total-documents")
        assert summary["persistence"]["quality_status"] == "fail"
        assert summary["export_status"] == "blocked"
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 24
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent).where(CmePublicationEvent.action == "publish")) == 0


def test_real_preliminary_producer_stores_canonical_phase_and_publishes(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
        summary = cme.run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="preliminary-documents")
        info = summary["persistence"]
        assert info["publication_status"] == "published"
        assert {record.source_phase for record in db.scalars(select(CmeResultVersion))} == {"PRELIMINARY"}
        assert summary["export_status"] == "succeeded"
        document = get_serving_document(db, result_id=info["result_id"], kind="snapshot")
        assert json.loads(document.body_text)["data_source"]["status"] == "PRELIM"
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 24


def test_existing_prelim_header_and_hash_are_not_rewritten_on_replay(pg, monkeypatch, tmp_path):
    from apps.analysis.options import persistence
    from database.queries.warehouse_cme import get_cme_option_rows

    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
        rows = get_cme_option_rows(db, report_date=state.ingest_result.report_date, product="OG")
        snapshot = cme.build_options_snapshot([cme._row_to_dict(row) for row in rows], product="OG",
                                             trade_date=str(rows[0].trade_date), data_source_status="PRELIM")
        actual = persistence.persist_result
        def legacy_header(session, *, header, **kwargs):
            assert header["source_phase"] == "PRELIMINARY"
            return actual(session, header=dict(header, source_phase="PRELIM"), **kwargs)
        with monkeypatch.context() as old:
            old.setattr(persistence, "persist_result", legacy_header)
            original = persistence.persist_structure_result(db, snapshot, input_rows=rows)
        identity, hashes = original.id, (original.identity_hash, original.content_hash)
        db.commit()
        replay = persistence.persist_structure_result(db, snapshot, input_rows=rows)
        assert replay.id == identity
        assert (replay.identity_hash, replay.content_hash) == hashes
        assert replay.source_phase == "PRELIM"


def test_empty_serving_migration_downgrade_upgrade_is_repeatable(pg):
    engine, config = pg
    command.downgrade(config, "20261024_0015")
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()


def test_concurrent_replay_registers_one_input_set_and_one_document(pg):
    engine, _ = pg
    with Session(engine) as db, db.begin():
        snapshot, history, _ = seed(db, days=1)
    gate = Barrier(2, timeout=20)

    def register():
        with Session(engine) as db, db.begin():
            rows = db.scalars(select(CmeOptionFact)).all()
            gate.wait()
            record = persist_structure_result(db, snapshot, input_rows=rows)
            doc = put_serving_document(db, result_id=record.id, kind="snapshot",
                                       body_text=json.dumps({"snapshot_id": record.id}))
            return record.id, doc.id, doc.generated_at

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(register) for _ in range(2)]
        assert attempts[0].result() == attempts[1].result()
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 1
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 1
        assert db.scalar(select(func.count()).select_from(CmeResultInput)) == len(history[snapshot.trade_date])


def test_v2_projection_appends_without_rewriting_v1_or_typed_identity(pg):
    engine, _ = pg
    with Session(engine) as db:
        snapshot, history, _ = seed(db, days=1)
        record = persist_structure_result(db, snapshot, input_rows=history[max(history)])
        original_hash = record.content_hash
        legacy_body = json.dumps({'snapshot_id': record.id, 'legacy': 'immutable-v1'})
        legacy = put_serving_document(db, result_id=record.id, kind='snapshot',
            template_version='cme-serving.v1', body_text=legacy_body)
        legacy_id, legacy_hash, legacy_time = legacy.id, legacy.content_sha256, legacy.generated_at
        db.commit()
        cme_persistence.generate_cme_serving_documents(db, structure_result_id=record.id, decision_result_ids=[])
        current = get_serving_document(db, result_id=record.id, kind='snapshot')
        assert current.template_version == 'cme-serving.v2'
        assert json.loads(current.body_text)['presentation']['version'] == 'cme-presentation.v2'
        assert json.loads(current.body_text)['presentation']['overview']['aggregate']
        assert current.id != legacy_id
        old = get_serving_document(db, result_id=record.id, kind='snapshot', template_version='cme-serving.v1')
        assert (old.id, old.body_text, old.content_sha256, old.generated_at) == (
            legacy_id, legacy_body, legacy_hash, legacy_time)
        assert record.content_hash == original_hash
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 5


def test_wrong_generated_decision_identity_rolls_back_before_publication(pg, monkeypatch, tmp_path):
    from copy import deepcopy
    from apps.analysis.options import persistence
    from database.models.cme_publication import CmeAnalysisAttempt

    engine, _ = pg
    original = persistence.get_decision_result
    def wrong_variant(*args, **kwargs):
        body = deepcopy(original(*args, **kwargs))
        body['meta']['lookback_days'] = 99
        return body
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path)
        monkeypatch.setattr(persistence, 'get_decision_result', wrong_variant)
        with pytest.raises(CmeServingConflict, match='identity mismatch'):
            cme.run_cme_step('option_wall', state, db=db, storage_root=tmp_path, run_id='wrong-body-identity')
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 0
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 0
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
        assert db.scalar(select(CmeAnalysisAttempt.status)) == 'failed'
