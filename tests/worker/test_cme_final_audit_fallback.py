"""FINAL authority survives an ineligible optional PRELIM audit source.

Use disposable SQLite facts/receipts and the real source qualification readers.
Publication head/attempt writes are stubbed; ledger behavior is outside this fix.
"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from apps.features.options.reconcile import reconcile_cme_versions
from apps.worker.pipelines import cme_persistence as persistence
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import CmeOptionFact
from database.queries.warehouse_cme import WarehouseCmeReadError, get_cme_option_rows
from tests.helpers.warehouse import create_collection_schema
from tests.worker.test_cme_persistence import ingest


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'audit.db'}")
    create_collection_schema(engine)
    monkeypatch.setattr(persistence, "freeze_head_expectations", Mock(return_value={}))
    monkeypatch.setattr(persistence, "begin_attempt", Mock(return_value=SimpleNamespace(id="audit-attempt")))
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _freeze(db):
    # Scope discovery supplies facts, but cannot override the selected FINAL.
    return persistence.freeze_cme_inputs(
        db, list(db.scalars(select(CmeOptionFact))), run_id="final-audit")


def _receipt(db, phase):
    return db.scalar(select(LoadBatch).where(LoadBatch.quality_status == phase))


def _comparison(frozen):
    return reconcile_cme_versions(
        frozen.reference_rows, frozen.current_rows, report_date=frozen.current_rows[0].report_date)


@pytest.mark.parametrize("status,rejected,error", [
    ("partial", 1, None),
    ("loaded", 1, None),
    ("failed", 0, "fixture-rejected"),
])
def test_good_final_bad_prelim_receipt_has_no_comparison(db, monkeypatch, tmp_path, status, rejected, error):
    ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
    ingest(db, monkeypatch, tmp_path, phase="FINAL")
    receipt = _receipt(db, "PRELIMINARY")
    receipt.status, receipt.rejected, receipt.error_code = status, rejected, error
    db.commit()
    # Prove this is a real receipt qualification failure, not a mocked error.
    with pytest.raises(WarehouseCmeReadError, match="^DWD_CME_QUALITY_BLOCKED$"):
        get_cme_option_rows(db, report_date="2026-10-22", version_type="PRELIMINARY")

    frozen = _freeze(db)

    assert frozen.quality_status == "pass"
    assert {row.version_type for row in frozen.current_rows} == {"FINAL"}
    assert frozen.history_rows == {frozen.trade_date: frozen.current_rows}
    assert frozen.reference_rows == []
    assert frozen.reasons == ["prelim_comparison_unavailable:DWD_CME_QUALITY_BLOCKED"]
    comparison = _comparison(frozen)
    assert comparison["current_selection"] == "FINAL"
    assert comparison["delta"]["comparison_available"] is False
    assert comparison["delta"]["changed"] is None


def test_bad_final_does_not_fall_back_to_good_prelim(db, monkeypatch, tmp_path):
    ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
    ingest(db, monkeypatch, tmp_path, phase="FINAL")
    _receipt(db, "FINAL").status = "partial"
    db.commit()
    assert get_cme_option_rows(db, report_date="2026-10-22", version_type="PRELIMINARY")
    audit_reader = Mock(wraps=persistence.get_cme_option_rows)
    monkeypatch.setattr(persistence, "get_cme_option_rows", audit_reader)

    with pytest.raises(WarehouseCmeReadError, match="^DWD_CME_QUALITY_BLOCKED$"):
        _freeze(db)

    audit_reader.assert_not_called()
    persistence.begin_attempt.assert_not_called()


def test_bad_final_total_stays_unqualified_despite_good_prelim(db, monkeypatch, tmp_path):
    ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
    ingest(db, monkeypatch, tmp_path, phase="FINAL", bad_total=True)

    frozen = _freeze(db)

    assert {row.version_type for row in frozen.current_rows} == {"FINAL"}
    assert {row.version_type for row in frozen.reference_rows} == {"PRELIMINARY"}
    assert frozen.quality_status == "fail"
    assert "CME_TOTAL_MISMATCH" in frozen.reasons


def test_qualified_prelim_remains_primary_when_no_final_exists(db, monkeypatch, tmp_path):
    ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
    audit_reader = Mock(wraps=persistence.get_cme_option_rows)
    monkeypatch.setattr(persistence, "get_cme_option_rows", audit_reader)

    frozen = _freeze(db)

    assert frozen.quality_status == "pass"
    assert {row.version_type for row in frozen.current_rows} == {"PRELIMINARY"}
    assert frozen.reference_rows == []
    assert frozen.reasons == []
    audit_reader.assert_not_called()


@pytest.mark.parametrize("has_prelim", [False, True])
def test_absent_or_valid_prelim_retains_real_comparison_state(db, monkeypatch, tmp_path, has_prelim):
    if has_prelim:
        ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
    ingest(db, monkeypatch, tmp_path, phase="FINAL")

    frozen = _freeze(db)

    assert frozen.quality_status == "pass"
    assert {row.version_type for row in frozen.current_rows} == {"FINAL"}
    assert bool(frozen.reference_rows) is has_prelim
    if has_prelim:
        assert {row.version_type for row in frozen.reference_rows} == {"PRELIMINARY"}
        assert frozen.reasons == []
    else:
        assert frozen.reasons == ["prelim_comparison_unavailable:DWD_CME_FACTS_MISSING"]
    assert _comparison(frozen)["delta"]["comparison_available"] is has_prelim


@pytest.mark.parametrize("error", [
    OperationalError("audit read", {}, RuntimeError("fixture SQL failure")),
    RuntimeError("fixture technical failure"),
    ValueError("fixture invalid comparison request"),
    WarehouseCmeReadError("DWD_CME_SCHEMA_MISSING"),
    WarehouseCmeReadError("DWD_CME_ARGUMENT_INVALID"),
    WarehouseCmeReadError("DWD_CME_UNKNOWN_ERROR"),
])
def test_audit_technical_errors_still_fail(db, monkeypatch, tmp_path, error):
    ingest(db, monkeypatch, tmp_path, phase="FINAL")
    monkeypatch.setattr(persistence, "get_cme_option_rows", Mock(side_effect=error))

    with pytest.raises(type(error)) as raised:
        _freeze(db)

    assert raised.value is error
    persistence.begin_attempt.assert_not_called()
