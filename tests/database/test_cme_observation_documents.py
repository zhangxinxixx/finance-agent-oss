from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from apps.api.services.options_observation_service import get_options_display_snapshot
from apps.data_layer.cme_evidence_ingestion import refresh_cme_source_scopes
from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.cme import CmeParseRun
from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_observations import (
    CmeObservationDocument,
    CmeObservationVersion,
)
from database.queries.cme_evidence import persist_parse_evidence
from database.queries.cme_observations import (
    CmeObservationReadError,
    read_cme_observation_document,
)
from tests.database.test_cme_evidence_foundation import TRADE, pg as pg_fixture, seed
from tests.helpers.cme_observations import _seed_rows, _session
from tests.helpers.warehouse import create_collection_schema

pg = pg_fixture
TEMPLATE = "cme_options_observation.v1"


def _project(session, suffix="a", phase="FINAL"):
    raw, batch, fact, header, totals, coverage = seed(session, suffix=suffix)
    fact.version_type = fact.parse_status = fact.quality_status = phase
    batch.quality_status = phase
    header["phase"] = phase
    evidence = persist_parse_evidence(
        session, header=header, totals=totals, coverage=coverage
    )
    session.add(CmeParseRun(
        raw_file_id=raw.id,
        status="FINAL",
        detail_rows_count=1,
        notes_json=json.dumps({"parse_evidence_edition": evidence.edition_fingerprint}),
        created_at=datetime.now(UTC),
    ))
    session.flush()
    return refresh_cme_source_scopes(session, {("OG", TRADE)})[0]


def _engine():
    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    return engine


def test_prepared_document_matches_current_observation_payload_and_full_lineage():
    with _session() as session:
        _seed_rows(session)
        old = get_options_display_snapshot("2026-07-15", db=session)
        prepared = read_cme_observation_document(session, trade_date="2026-07-15")
        content = prepared.content

        expected = copy.deepcopy(old)
        expected["snapshot_id"] = content["snapshot_id"]
        expected["available_at"] = content["available_at"]
        expected["persisted_at"] = content["persisted_at"]
        expected["data_source"]["input_snapshot_ids"] = [content["snapshot_id"]]
        for trace in expected["source_trace"]:
            trace["snapshot_id"] = content["snapshot_id"]
        assert content == expected
        assert content["selected_source_refs"] == old["selected_source_refs"]
        ref = content["selected_source_refs"][0]
        assert ref["warehouse_fact_ids"]
        assert ref["source_record_ids"]
        assert ref["warehouse_batch_ids"]
        assert ref["version_sha256s"]
        assert ref["raw_path"] == "2026-07-15.pdf"


def test_document_times_keep_source_availability_and_persistence_meanings_separate():
    engine = _engine()
    try:
        with Session(engine) as session, session.begin():
            started = datetime.now(UTC)
            summary = _project(session)
            version = session.get(CmeObservationVersion, summary["observation_version_id"])
            document = session.get(CmeObservationDocument, (version.id, TEMPLATE))
            content = json.loads(document.body_text)
            assert content["generated_at"] == version.retrieved_at.isoformat()
            assert content["available_at"] == version.available_at.isoformat()
            assert content["persisted_at"] == version.persisted_at.isoformat()
            assert started <= document.generated_at <= datetime.now(UTC)
            assert version.persisted_at <= document.generated_at <= document.persisted_at
            assert document.generated_at != version.retrieved_at
            assert content["trade_date"] == version.trade_date.isoformat()
            assert content["data_source"]["report_date"] == version.report_date.isoformat()
            assert version.trade_date != version.report_date
    finally:
        engine.dispose()


def test_same_semantic_receipt_replay_keeps_document_hash_and_time():
    engine = _engine()
    try:
        with Session(engine) as session, session.begin():
            summary = _project(session)
            version = session.get(CmeObservationVersion, summary["observation_version_id"])
            first = session.get(CmeObservationDocument, (version.id, TEMPLATE))
            identity = (
                first.content_sha256, first.generated_at, first.persisted_at, first.body_text
            )
            replay = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]
            second = session.get(CmeObservationDocument, (version.id, TEMPLATE))
            assert replay["observation_version_id"] == version.id
            assert (
                second.content_sha256,
                second.generated_at,
                second.persisted_at,
                second.body_text,
            ) == identity
            assert session.scalar(select(func.count()).select_from(CmeObservationDocument)) == 1
    finally:
        engine.dispose()


def test_missing_document_is_not_generated_by_reader_but_explicit_replay_fills_it():
    engine = _engine()
    try:
        with Session(engine) as session, session.begin():
            summary = _project(session)
            identity = summary["observation_version_id"]
            version = session.get(CmeObservationVersion, identity)
            version_identity = (version.content_hash, version.persisted_at)
        with engine.begin() as connection:
            connection.execute(text(
                "DELETE FROM cme_observation_document WHERE version_id=:identity"
            ), {"identity": identity})
        with Session(engine) as session:
            with pytest.raises(CmeObservationReadError, match="projection_not_ready"):
                read_cme_observation_document(session)
            assert session.scalar(select(func.count()).select_from(CmeObservationDocument)) == 0
        with Session(engine) as session, session.begin():
            replay_started = datetime.now(UTC)
            replay = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]
            assert replay["observation_version_id"] == identity
            prepared = read_cme_observation_document(session)
            assert prepared.version_id == identity
            assert replay_started <= prepared.generated_at <= datetime.now(UTC)
            version = session.get(CmeObservationVersion, identity)
            assert (version.content_hash, version.persisted_at) == version_identity
    finally:
        engine.dispose()


def test_reader_requires_document_for_exact_current_generation_not_an_older_one():
    engine = _engine()
    try:
        with Session(engine) as session, session.begin():
            first = _project(session, "a", "PRELIMINARY")
            second = _project(session, "b")
            assert first["observation_version_id"] != second["observation_version_id"]
        with engine.begin() as connection:
            connection.execute(text(
                "DELETE FROM cme_observation_document WHERE version_id=:identity"
            ), {"identity": second["observation_version_id"]})
        with Session(engine) as session:
            assert session.get(CmeObservationDocument, (
                first["observation_version_id"], TEMPLATE
            )) is not None
            with pytest.raises(CmeObservationReadError, match="projection_not_ready"):
                read_cme_observation_document(session)
    finally:
        engine.dispose()


def test_missing_document_table_is_schema_not_ready():
    engine = _engine()
    try:
        with Session(engine) as session, session.begin():
            _project(session)
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE cme_observation_document"))
        with Session(engine) as session:
            with pytest.raises(CmeObservationReadError, match="schema_not_ready"):
                read_cme_observation_document(session)
    finally:
        engine.dispose()


@pytest.mark.parametrize("defect", ["hash", "snapshot_id", "source_phase", "trade_date"])
def test_reader_rejects_bad_hash_or_document_identity(defect):
    engine = _engine()
    try:
        with Session(engine) as session, session.begin():
            summary = _project(session)
            identity = summary["observation_version_id"]
        with engine.begin() as connection:
            body = connection.scalar(text(
                "SELECT body_text FROM cme_observation_document WHERE version_id=:identity"
            ), {"identity": identity})
            if defect == "hash":
                connection.execute(text(
                    "UPDATE cme_observation_document SET body_text=:body WHERE version_id=:identity"
                ), {"identity": identity, "body": body + " "})
            else:
                content = json.loads(body)
                if defect == "snapshot_id":
                    content["snapshot_id"] = "wrong"
                elif defect == "source_phase":
                    content["data_source"]["version_type"] = "PRELIMINARY"
                else:
                    content["trade_date"] = "2026-01-01"
                changed = json.dumps(content, sort_keys=True, separators=(",", ":"))
                connection.execute(text(
                    "UPDATE cme_observation_document SET body_text=:body,content_sha256=:digest "
                    "WHERE version_id=:identity"
                ), {
                    "identity": identity,
                    "body": changed,
                    "digest": hashlib.sha256(changed.encode()).hexdigest(),
                })
        with Session(engine) as session:
            reason = "document_hash_mismatch" if defect == "hash" else "document_identity_mismatch"
            with pytest.raises(CmeObservationReadError, match=reason):
                read_cme_observation_document(session)
    finally:
        engine.dispose()


def test_reader_rejects_document_generation_before_typed_version():
    engine = _engine()
    try:
        with Session(engine) as session, session.begin():
            summary = _project(session)
            identity = summary["observation_version_id"]
        with engine.begin() as connection:
            connection.execute(text(
                "UPDATE cme_observation_document "
                "SET generated_at='2000-01-01 00:00:00.000000' WHERE version_id=:identity"
            ), {"identity": identity})
        with Session(engine) as session:
            with pytest.raises(CmeObservationReadError, match="document_identity_mismatch"):
                read_cme_observation_document(session)
    finally:
        engine.dispose()


def test_document_reader_is_select_only_and_never_reads_fact_or_legacy_tables():
    engine = _engine()
    with Session(engine) as session, session.begin():
        _project(session)
    statements = []

    def capture(conn, cursor, statement, params, context, many):
        statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", capture)
    try:
        with Session(engine, autoflush=True) as session:
            session.add(CmeObservationVersion(id="dirty-not-flushed"))
            assert read_cme_observation_document(session).content["has_data"] is True
            session.rollback()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        engine.dispose()
    sql = "\n".join(statements)
    assert "insert into" not in sql and "update " not in sql and "delete from" not in sql
    assert "dwh_fact_cme_option" not in sql and "cme_option_rows" not in sql


def test_document_failure_rolls_back_guard_version_and_document(monkeypatch):
    import apps.data_layer.cme_observation_projection as projection

    engine = _engine()
    monkeypatch.setattr(
        projection,
        "_materialize_document",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("document failure")),
    )
    try:
        with Session(engine) as session:
            with pytest.raises(RuntimeError, match="document failure"):
                with session.begin():
                    _project(session)
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(CmeSourceSelectionGuard)) == 0
            assert session.scalar(select(func.count()).select_from(CmeObservationVersion)) == 0
            assert session.scalar(select(func.count()).select_from(CmeObservationDocument)) == 0
    finally:
        engine.dispose()


def _insert_0023_version(connection, identity="preserved-version"):
    connection.execute(text(
        "INSERT INTO cme_observation_version "
        "(id,schema_version,snapshot_id,product_code,trade_date,source_generation,"
        "source_fingerprint,projection_status,guard_status,reason,persisted_at,row_count,"
        "group_count,content_hash) VALUES "
        "(:id,'cme_options_observation.v1',:snapshot,'OG','2026-10-30',1,:hash,"
        "'unavailable','blocked','fixture','2026-10-31 00:00:00+00',0,0,:hash)"
    ), {"id": identity, "snapshot": identity, "hash": "a" * 64})


def _insert_document(connection, identity="preserved-version"):
    body = '{"schema_version":"cme_options_observation.v1"}'
    connection.execute(text(
        "INSERT INTO cme_observation_document "
        "(version_id,template_version,content_type,body_text,content_sha256,generated_at,persisted_at) "
        "VALUES (:id,:template,'application/json',:body,:digest,"
        "'2026-10-31 00:00:00+00','2026-10-31 00:01:00+00')"
    ), {
        "id": identity,
        "template": TEMPLATE,
        "body": body,
        "digest": hashlib.sha256(body.encode()).hexdigest(),
    })


def test_sqlite_0024_preserves_0023_versions_and_makes_documents_immutable(tmp_path):
    path = tmp_path / "documents.sqlite"
    config = build_alembic_config(f"sqlite:///{path}")
    command.upgrade(config, "20261031_0023")
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        _insert_0023_version(connection)
        before = connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version"
        )).one()
    command.upgrade(config, "head")
    with engine.connect() as connection:
        after = connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version"
        )).one()
        assert after == before
        assert connection.scalar(text("SELECT count(*) FROM cme_observation_document")) == 0
    with engine.begin() as connection:
        _insert_document(connection)
    for statement in (
        "UPDATE cme_observation_document SET body_text='changed'",
        "DELETE FROM cme_observation_document",
    ):
        with engine.begin() as connection:
            with pytest.raises(IntegrityError, match="immutable CME observation document"):
                connection.execute(text(statement))
    with pytest.raises(RuntimeError, match="populated CME observation document"):
        command.downgrade(config, "20261031_0023")
    engine.dispose()


def test_postgres_0024_preserves_0023_versions_and_makes_documents_immutable(pg):
    engine, config = pg
    command.downgrade(config, "20261031_0023")
    with engine.begin() as connection:
        _insert_0023_version(connection)
        before = connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version"
        )).one()
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version"
        )).one() == before
        assert connection.scalar(text("SELECT count(*) FROM cme_observation_document")) == 0
    with engine.begin() as connection:
        _insert_document(connection)
    for statement in (
        "UPDATE cme_observation_document SET body_text='changed'",
        "DELETE FROM cme_observation_document",
    ):
        with engine.begin() as connection:
            with pytest.raises(IntegrityError) as error:
                connection.execute(text(statement))
            assert error.value.orig.pgcode == "23514"
    with pytest.raises(RuntimeError, match="populated CME observation document"):
        command.downgrade(config, "20261031_0023")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        assert connection.scalar(text("SELECT count(*) FROM cme_observation_document")) == 1
