"""One persisted Numeric restore supplies decisions, reports and serving bodies."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from apps.analysis.options import persistence
from apps.analysis.options.report import render_options_report_markdown
from apps.analysis.options.snapshot import build_options_snapshot
from apps.analysis.options.visual_report import build_options_visual_report_vm
from apps.features.options.black76 import black76_price
from apps.renderer.html.options_visual import render_options_visual_html
from apps.worker.pipelines import cme_persistence as worker
from database.models.cme_evidence import CmeTotalCheck
from database.models.cme_results import CmeResultBase
from database.models.cme_serving import CmeServingDocument
from database.queries.cme_results import canonical_hash, insert_node, normalize_node
from tests.database.test_cme_publication import result_header


@pytest.fixture
def serving_case(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'typed.db'}")
    CmeResultBase.metadata.create_all(engine)
    CmeServingDocument.__table__.create(engine)
    CmeTotalCheck.__table__.create(engine)
    rows = [dict(trade_date="2026-10-22", report_date="2026-10-22", product_code="OG",
                 expiry=expiry, strike=strike, option_type=side,
                 settlement=black76_price(4200, strike, .2, .2, side), delta=.5,
                 open_interest=1000, oi_change=10, total_volume=20,
                 block_volume=0, pnt_volume=0, globex_volume=20, outcry_volume=0,
                 exercises=0, pt_change=.1, version_type="FINAL")
            for expiry in ("DEC26", "JAN27") for strike in (4000, 4200, 4400) for side in ("CALL", "PUT")]
    raw = build_options_snapshot(rows, product="OG", trade_date="2026-10-22",
                                 user_f=4200.123456789, report_p0=4190.987654321,
                                 data_source_status="FINAL")
    try:
        with Session(engine, expire_on_commit=False) as db:
            record = result_header(quality="unknown")
            db.add(record)
            db.flush()
            insert_node(db, "structure", record.id, normalize_node("structure", raw))
            db.commit()
            yield SimpleNamespace(db=db, record=record, raw=raw, rows=rows)
    finally:
        engine.dispose()


def bodies(case):
    return {row.kind: row.body_text for row in case.db.scalars(select(CmeServingDocument).where(
        CmeServingDocument.result_id == case.record.id))}


def forbid_restore(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("an existing canonical object/document must not be restored again")
    monkeypatch.setattr(persistence, "get_structure_object", forbidden)
    monkeypatch.setattr(persistence, "load_node", forbidden)


def assert_canonical_documents(case, canonical):
    stored = bodies(case)
    assert set(stored) == {"snapshot", "markdown", "visual_json", "html"}
    assert stored["markdown"] == render_options_report_markdown(canonical)
    visual = build_options_visual_report_vm(canonical)
    assert stored["html"] == render_options_visual_html(visual)
    assert json.loads(stored["visual_json"]) == json.loads(json.dumps(
        {**visual.to_dict(), "snapshot_id": case.record.id}))
    snapshot = json.loads(stored["snapshot"])
    assert snapshot["parameters"]["report_p0"] == 4190.98765432
    assert snapshot["parameters"]["f_value"] == 4200.12345679
    for expiry, totals in worker._serving_exposure_totals(canonical).items():
        assert {key: snapshot["exposure"][expiry][key] for key in totals} == totals


def test_direct_generation_loads_structure_once_and_existing_docs_skip_restore(serving_case, monkeypatch):
    case = serving_case
    restored = []
    actual = persistence.get_structure_object
    def restore(*args):
        value = actual(*args)
        restored.append(value)
        return value
    monkeypatch.setattr(persistence, "get_structure_object", restore)
    worker.generate_cme_serving_documents(case.db, structure_result_id=case.record.id, decision_result_ids=[])
    assert len(restored) == 1
    assert_canonical_documents(case, restored[0])
    before = bodies(case)
    forbid_restore(monkeypatch)
    worker.generate_cme_serving_documents(case.db, structure_result_id=case.record.id, decision_result_ids=[])
    assert bodies(case) == before


@pytest.mark.parametrize("provide_snapshot", [False, True])
def test_supplied_canonical_object_reuses_numeric_precision_without_mutating_snapshot(
        serving_case, monkeypatch, provide_snapshot):
    case = serving_case
    canonical = persistence.get_structure_object(case.db, case.record.id)
    snapshot = persistence.structure_object_to_snapshot(case.db, case.record.id, canonical)
    assert canonical.report_p0 != case.raw.report_p0
    assert canonical.report_p0 == 4190.98765432
    assert canonical.forward_by_expiry["DEC26"]["f_value"] == 4200.12345679
    assert snapshot == persistence.get_structure_result(case.db, case.record.id)
    original = deepcopy(snapshot)
    typed_hash = canonical_hash(normalize_node("structure", canonical))
    forbid_restore(monkeypatch)
    worker.generate_cme_serving_documents(case.db, structure_result_id=case.record.id, decision_result_ids=[],
        structure_object=canonical, snapshot=snapshot if provide_snapshot else None)
    assert snapshot == original
    assert canonical_hash(normalize_node("structure", canonical)) == typed_hash
    assert_canonical_documents(case, canonical)


def test_worker_uses_same_restored_object_and_snapshot_for_all_twenty_variants(serving_case, monkeypatch):
    case = serving_case
    db = case.db
    actual_get = db.get
    attempt = SimpleNamespace(status="running")
    monkeypatch.setattr(db, "get", lambda model, identity: attempt if model is worker.CmeAnalysisAttempt
                        else actual_get(model, identity))
    monkeypatch.setattr(persistence, "prepare_cme_inputs", Mock(return_value=None))
    persist_structure = Mock(return_value=case.record)
    monkeypatch.setattr(persistence, "persist_structure_result", persist_structure)
    restored, decision_snapshots, report_objects, serving_inputs = [], [], [], []
    actual_restore = persistence.get_structure_object
    actual_decision = worker.build_options_decision
    actual_report = worker.render_options_report_markdown
    actual_generate = worker.generate_cme_serving_documents

    def restore(*args):
        value = actual_restore(*args)
        restored.append(value)
        return value

    def decision(snapshot, **kwargs):
        decision_snapshots.append(snapshot)
        return actual_decision(snapshot, **kwargs)

    def persist_decision(session, payload, **kwargs):
        record = result_header(variant=kwargs["lookback_days"], structure_id=case.record.id, quality="unknown")
        db.add(record)
        db.flush()
        insert_node(db, "decision", record.id, normalize_node("decision", persistence._report_only_decision(payload)))
        return record

    def report(value):
        report_objects.append(value)
        return actual_report(value)

    def generate(*args, **kwargs):
        serving_inputs.append(kwargs)
        return actual_generate(*args, **kwargs)

    monkeypatch.setattr(persistence, "get_structure_object", restore)
    monkeypatch.setattr(persistence, "persist_decision_result", persist_decision)
    monkeypatch.setattr(worker, "build_options_decision", decision)
    monkeypatch.setattr(worker, "render_options_report_markdown", report)
    monkeypatch.setattr(worker, "generate_cme_serving_documents", generate)
    monkeypatch.setattr(worker, "transition_publication", Mock(return_value=SimpleNamespace(id="event")))
    monkeypatch.setattr(worker, "finish_attempt", Mock())
    monkeypatch.setattr(worker, "_confirm_events", Mock())
    frozen = worker.FrozenCmeInputs(product="OG", trade_date="2026-10-22",
        current_rows=[SimpleNamespace(**row) for row in case.rows], history_rows={}, binding_ids={},
        sources={}, head_expectations={key: SimpleNamespace(barrier_event_id=None)
                                      for key in worker._keys("OG", "2026-10-22")},
        input_known_at=case.record.input_known_at, quality_status="unknown", attempt_id="attempt")
    info = worker.persist_cme_analysis(db, case.raw, frozen)
    persist_structure.assert_called_once()
    assert persist_structure.call_args.args[1] is case.raw
    assert len(restored) == 1 and restored[0] is not case.raw
    assert len(decision_snapshots) == len(info["decision_result_ids"]) == 20
    assert all(value is decision_snapshots[0] for value in decision_snapshots)
    assert serving_inputs[0]["snapshot"] is decision_snapshots[0]
    assert serving_inputs[0]["structure_object"] is restored[0]
    assert len(report_objects) == 1 and report_objects[0] is restored[0]
    assert decision_snapshots[0]["parameters"]["report_p0"] == restored[0].report_p0
    assert restored[0].report_p0 != case.raw.report_p0
    assert len(list(db.scalars(select(CmeServingDocument)))) == 24
    assert_canonical_documents(case, restored[0])
