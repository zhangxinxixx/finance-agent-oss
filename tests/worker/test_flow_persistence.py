from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from apps.worker.flow_persistence import persist_flow_results
from database.models.flow_results import FlowResult, FlowResultAttempt, ensure_flow_result_tables
from database.models.warehouse import DateDimension, LoadBatch, MacroFact, MetricDimension, SourceDimension, WarehouseBase


def test_persist_flow_results_keeps_report_types_and_uses_caller_transaction():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    ensure_flow_result_tables(engine)
    WarehouseBase.metadata.create_all(engine)
    output = {
        "official_etf": {
            "status": "available", "source_key": "official_spdr_gld", "source_kind": "official_etf_holdings",
            "fund_name": "SPDR Gold Shares", "ticker": "GLD", "fund_scope": "single_fund", "region": "north_america",
            "date_alignment": "same_date", "as_of": "2026-10-31", "single_fund_holdings_change_kind": "trust_holdings_change",
            "provider_role": "official_primary", "verification_status": "official_primary", "source_tier": "official",
        },
        "cot_reports": {
            "futures_only": _cot("futures_only"),
            "combined": _cot("combined"),
        },
    }
    bindings = {
        "official_etf": [_binding("etf")],
        "cot:futures_only": [_binding("futures")],
        "cot:combined": [_binding("combined")],
    }
    with Session(engine) as session:
        source = SourceDimension(source_key="synthetic_fixture", source_type="fixture", name="fixture")
        session.add(source)
        session.flush()
        metric = MetricDimension(source_id=source.id, symbol="FIXTURE", unit="unit", frequency="daily")
        day = DateDimension(date_key=20261030, date=datetime(2026, 10, 30).date(), year=2026, month=10, day=30, weekday=4)
        batch = LoadBatch(dataset="macro", source_cursor="flow-worker-test", status="loaded", audit_task_run_id="fixture", audit_task_step_id="fixture", transform_version="fixture.v1")
        session.add_all([metric, day, batch])
        session.flush()
        session.add(MacroFact(
            id=101, batch_id=batch.id, metric_id=metric.id, date_key=day.date_key,
            version_sha256="a" * 64, source_record_id="fact-101", raw_path="raw/fixture",
            value=1, unit="unit", retrieved_at=datetime(2026, 10, 31, 10, tzinfo=UTC),
            quality_status="pass",
        ))
        session.flush()
        ids = persist_flow_results(
            session, snapshot=output, input_bindings=bindings, run_id="run-1",
            parent_macro_result_id="macro-1", computed_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        )
        assert set(ids) == {"official_etf", "cot:futures_only", "cot:combined"}
        assert session.query(FlowResultAttempt).count() == 3
        assert session.query(FlowResultAttempt).filter(FlowResultAttempt.status == "ready").count() == 3
        assert session.in_transaction()
        session.rollback()
        assert session.scalars(select(FlowResult)).all() == []
        failed_ids = persist_flow_results(
            session, snapshot=output, input_bindings={}, run_id="run-failed",
            parent_macro_result_id="macro-1", computed_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        )
        assert failed_ids == {}
        assert session.query(FlowResultAttempt).filter(FlowResultAttempt.execution_run_id == "run-failed").count() == 3
        assert session.query(FlowResultAttempt).filter(
            FlowResultAttempt.execution_run_id == "run-failed", FlowResultAttempt.status == "unavailable",
        ).count() == 3
        session.rollback()


def _binding(key):
    return {"input_key": key, "input_kind": "dwd_fact", "source_record_id": "fact-101", "macro_fact_id": 101, "version_sha256": "a" * 64, "source_ref": {"source": "synthetic_fixture"}}


def _cot(report_type):
    value = {
        "schema_version": "cot_positioning_snapshot.v1", "as_of": "2026-10-31T12:00:00Z", "readiness": "blocked",
        "freshness_status": "missing", "quality_status": "blocked", "alignment_status": "unknown",
        "report_type": report_type, "report_date": None, "previous_report_date": None,
        "open_interest": {"value": None, "previous": None, "delta": None, "unit": "contracts"},
        "reason_codes": ["synthetic_missing"],
    }
    for group in ("managed_money", "producer_merchant", "swap_dealers", "other_reportables"):
        value[group] = {
            "latest": {"long": None, "short": None, "net": None, "unit": "contracts"},
            "previous": {"long": None, "short": None, "net": None, "unit": "contracts"},
            "delta": {"long": None, "short": None, "net": None, "unit": "contracts"},
        }
    return value
