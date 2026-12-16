"""Synthetic 4C typed result contracts; no live source or runtime DB."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from apps.features.market.official_etf import build_official_gld_context
from apps.features.positioning.formal_snapshot import build_cot_positioning_snapshot
from database.models.flow_results import (
    FlowCOTGroup,
    FlowETFObservation,
    FlowResult,
    ensure_flow_result_tables,
)
from database.models.warehouse import DateDimension, LoadBatch, MacroFact, MetricDimension, SourceDimension, WarehouseBase
from database.queries.flow_results import (
    FlowInputBindingError,
    FlowResultConflictError,
    get_latest_flow_result,
    record_flow_attempt,
    save_flow_result,
)
from apps.worker.flow_persistence import persist_flow_results, persist_research_flow_results


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    ensure_flow_result_tables(engine)
    with Session(engine) as session:
        WarehouseBase.metadata.create_all(engine)
        source = SourceDimension(source_key="synthetic_fixture", source_type="fixture", name="fixture")
        session.add(source)
        session.flush()
        metric = MetricDimension(source_id=source.id, symbol="FIXTURE", unit="unit", frequency="daily")
        session.add(metric)
        date_row = DateDimension(date_key=20261030, date=__import__("datetime").date(2026, 10, 30), year=2026, month=10, day=30, weekday=4)
        batch = LoadBatch(dataset="macro", source_cursor="flow-test", status="loaded", audit_task_run_id="fixture", audit_task_step_id="fixture", transform_version="fixture.v1")
        session.add_all([metric, date_row, batch])
        session.flush()
        session.add(MacroFact(
            id=101, batch_id=batch.id, metric_id=metric.id, date_key=date_row.date_key,
            version_sha256="a" * 64, source_record_id="fact-101", raw_path="raw/fixture",
            value=1, unit="unit", retrieved_at=datetime(2026, 10, 31, 10, tzinfo=UTC),
            source_url=None, quality_status="pass",
        ))
        cftc_source = SourceDimension(source_key="cftc", source_type="official", name="CFTC")
        ssga_source = SourceDimension(source_key="ssga_gld", source_type="official", name="SSGA")
        session.add_all([cftc_source, ssga_source])
        session.flush()
        cftc_metric = MetricDimension(source_id=cftc_source.id, symbol="COT_GOLD_mm_long", unit="contracts", frequency="weekly")
        ssga_metric = MetricDimension(source_id=ssga_source.id, symbol="GLD_shares_outstanding", unit="shares", frequency="daily")
        session.add_all([cftc_metric, ssga_metric])
        session.flush()
        session.add_all([
            MacroFact(
                id=102, batch_id=batch.id, metric_id=cftc_metric.id, date_key=date_row.date_key,
                version_sha256="c" * 64, source_record_id="cot-fact-102", raw_path="raw/cftc/2026.txt",
                value=110, unit="contracts", retrieved_at=datetime(2026, 10, 31, 10, tzinfo=UTC),
                source_url="https://www.cftc.gov/files/dea/history/fut_disagg_txt_2026.zip", quality_status="pass",
            ),
            MacroFact(
                id=103, batch_id=batch.id, metric_id=ssga_metric.id, date_key=date_row.date_key,
                version_sha256="d" * 64, source_record_id="etf-fact-103", raw_path="raw/ssga",
                value=0, unit="shares", retrieved_at=datetime(2026, 10, 31, 10, tzinfo=UTC),
                source_url="https://example.test/ssga", quality_status="pass",
            ),
        ])
        session.commit()
        yield session
    engine.dispose()


def _binding(key: str, *, version: str | None = "a" * 64, exact: bool = True):
    return {
        "input_key": key,
        "input_kind": "dwd_macro_fact",
        "source_table": "dwh_fact_macro",
        "source_record_id": "fact-101",
        "macro_fact_id": 101 if exact else None,
        "version_sha256": version,
        "observed_date": "2026-10-30",
        "retrieved_at": "2026-10-31T10:00:00Z",
        "source_ref": {"source": "synthetic_fixture", "qualification_reason": "test"},
    }


def _etf_points():
    return [
        {"symbol": "GLD_shares_outstanding", "date": "2026-10-30", "value": 0.0, "source": "ssga_gld", "source_url": "https://example.test/ssga", "raw_path": "raw/ssga"},
        {"symbol": "GLD_shares_outstanding_prev", "date": "2026-10-23", "value": 0.0, "source": "ssga_gld", "source_url": "https://example.test/ssga", "raw_path": "raw/ssga"},
        {"symbol": "GLD_shares_outstanding_weekly_anchor", "date": "2026-10-23", "value": 0.0, "source": "ssga_gld", "source_url": "https://example.test/ssga", "raw_path": "raw/ssga"},
        {"symbol": "GLD_gold_holdings_tonnes", "date": "2026-10-30", "value": 123.5, "source": "spdr_gld", "source_url": "https://example.test/spdr", "raw_path": "raw/spdr"},
        {"symbol": "GLD_gold_holdings_tonnes_prev", "date": "2026-10-23", "value": 120.0, "source": "spdr_gld", "source_url": "https://example.test/spdr", "raw_path": "raw/spdr"},
        {"symbol": "GLD_gold_holdings_tonnes_weekly_anchor", "date": "2026-10-23", "value": 120.0, "source": "spdr_gld", "source_url": "https://example.test/spdr", "raw_path": "raw/spdr"},
    ]


def _etf():
    return build_official_gld_context(
        points=_etf_points(),
        source_refs=[
            {"source": "ssga_gld", "source_tier": "official", "raw_path": "raw/ssga", "source_url": "https://example.test/ssga"},
            {"source": "spdr_gld", "source_tier": "official", "raw_path": "raw/spdr", "source_url": "https://example.test/spdr"},
        ],
    )


def _cot():
    url = "https://www.cftc.gov/files/dea/history/fut_disagg_txt_2026.zip"
    refs = [{
        "source": "cftc", "reference": url, "raw_path": "raw/cftc/2026.txt",
        "raw_archive_path": "raw/cftc/2026.zip", "retrieved_at": "2026-10-31T10:00:00Z",
        "report_type": "futures_only", "qualification_reason": "eligible",
    }]
    rows = []
    for day, base in (("2026-10-23", 100), ("2026-10-30", 110)):
        for symbol, value in (
            ("mm_long", base), ("mm_short", 20), ("producer_long", base), ("producer_short", 20),
            ("swap_long", base), ("swap_short", 20), ("other_long", base), ("other_short", 20),
            ("open_interest", 1000 + base),
        ):
            rows.append({
                "symbol": f"COT_GOLD_{symbol}", "value": value, "date": day, "report_date": day,
                "report_type": "futures_only", "source": "cftc", "source_url": url,
                "raw_path": "raw/cftc/2026.txt", "retrieved_at": "2026-10-31T10:00:00Z",
            })
    return build_cot_positioning_snapshot(
        candidates=rows,
        as_of=datetime(2026, 10, 31, 12, tzinfo=UTC),
        report_type="futures_only",
        source_refs=refs,
    ).model_dump(mode="json")


def test_builder_roundtrips_named_etf_levels_and_null_zero(db):
    output = _etf()
    bindings = [{
        "input_key": "official_etf:GLD_shares_outstanding:2026-10-30",
        "input_kind": "official_etf_point",
        "source_record_id": "etf-fact-103", "macro_fact_id": 103, "version_sha256": "d" * 64,
        "observed_date": "2026-10-30", "selected_value": 0,
        "source_url": "https://example.test/ssga", "raw_path": "raw/ssga",
        "source_ref": {"source": "ssga_gld", "symbol": "GLD_shares_outstanding"},
    }]
    saved = save_flow_result(db, flow_kind="official_etf", output=output, input_bindings=bindings, computed_at="2026-10-31T12:00:00Z")
    db.commit()

    row = db.scalars(select(FlowETFObservation)).one()
    assert row.shares_outstanding == 0
    assert row.nav_per_share is None
    view = get_latest_flow_result(db, flow_kind="official_etf", as_of="2026-11-01T00:00:00Z")
    assert view["official_etf"]["shares_outstanding"] == 0.0
    assert view["official_etf"]["nav_per_share"] is None
    assert saved["input_identity_status"] == "proven"


def test_builder_roundtrips_cot_report_and_participant_grains(db):
    output = _cot()
    bindings = [{
        "input_key": "cot:futures_only:COT_GOLD_mm_long:2026-10-30",
        "input_kind": "cot_report_row", "source_record_id": "cot-fact-102", "macro_fact_id": 102,
        "version_sha256": "c" * 64, "observed_date": "2026-10-30", "report_date": "2026-10-30",
        "selected_value": 110, "source_url": "https://www.cftc.gov/files/dea/history/fut_disagg_txt_2026.zip",
        "raw_path": "raw/cftc/2026.txt", "source_ref": {"source": "cftc", "symbol": "COT_GOLD_mm_long"},
    }]
    saved = save_flow_result(
        db, flow_kind="cot", output=output, report_type="futures_only",
        input_bindings=bindings,
        computed_at="2026-10-31T12:00:00Z",
    )
    db.commit()
    assert db.scalar(select(func.count()).select_from(FlowCOTGroup)) == 4
    view = get_latest_flow_result(db, flow_kind="cot", report_type="futures_only", as_of="2026-11-01T00:00:00Z")
    assert view["cot"]["managed_money"]["latest"]["net"] == 90.0
    assert view["cot"]["open_interest"]["delta"] == 10.0
    assert saved["input_identity_status"] == "proven"


def test_same_raw_new_rule_is_independent_and_replay_conflicts(db):
    output = _etf()
    first = save_flow_result(db, flow_kind="official_etf", output=output, input_bindings=[_binding("x")], rule_version="flow_rules.v1")
    second = save_flow_result(db, flow_kind="official_etf", output=output, input_bindings=[_binding("x")], rule_version="flow_rules.v2")
    assert first["result_id"] != second["result_id"]
    changed = deepcopy(output)
    changed["shares_outstanding"] = 1
    with pytest.raises(FlowResultConflictError, match="conflicting content"):
        save_flow_result(db, flow_kind="official_etf", output=changed, input_bindings=[_binding("x")], rule_version="flow_rules.v1")
    assert db.scalar(select(func.count()).select_from(FlowResult)) == 2


def test_missing_lineage_is_explicit_and_newer_unproven_blocks_older_proven(db):
    output = _etf()
    save_flow_result(db, flow_kind="official_etf", output=output, input_bindings=[_binding("old")], computed_at="2026-10-31T12:00:00Z")
    newer = deepcopy(output)
    newer["as_of"] = "2026-10-31"
    with pytest.raises(FlowInputBindingError):
        save_flow_result(db, flow_kind="official_etf", output=newer, input_bindings=[_binding("new", version=None)], computed_at="2026-10-31T12:00:00Z")
    save_flow_result(db, flow_kind="official_etf", output=newer, input_bindings=[_binding("new", version=None, exact=False)], allow_unproven=True, computed_at="2026-10-31T12:00:00Z")
    db.commit()
    assert get_latest_flow_result(db, flow_kind="official_etf", as_of="2026-11-01T00:00:00Z") is None


def test_fabricated_macro_fact_id_and_hash_are_rejected_even_for_compatibility(db):
    binding = _binding("fabricated")
    binding["macro_fact_id"] = 999999
    with pytest.raises(FlowInputBindingError, match="unknown MacroFact"):
        save_flow_result(db, flow_kind="official_etf", output=_etf(), input_bindings=[binding], allow_unproven=True)


@pytest.mark.parametrize("field,value,match", [
    ("version_sha256", "b" * 64, "version"),
    ("source_record_id", "foreign-record", "source_record_id"),
    ("observed_date", "2026-10-31", "observed_date"),
    ("selected_value", 999, "selected value"),
    ("value_field", "previous_value", "MacroFact.previous_value"),
])
def test_macro_fact_binding_ownership_is_checked(db, field, value, match):
    binding = _binding("mismatch")
    binding[field] = value
    with pytest.raises(FlowInputBindingError, match=match):
        save_flow_result(db, flow_kind="official_etf", output=_etf(), input_bindings=[binding])


def test_snapshot_string_hash_is_unproven_not_current(db):
    binding = _binding("legacy", exact=False)
    binding.update(source_snapshot_id="invented-snapshot", version_sha256="c" * 64)
    saved = save_flow_result(db, flow_kind="official_etf", output=_etf(), input_bindings=[binding], allow_unproven=True, computed_at="2026-10-31T12:00:00Z")
    db.commit()
    assert saved["input_identity_status"] == "unproven"
    assert get_latest_flow_result(db, flow_kind="official_etf", as_of="2026-11-01T00:00:00Z") is None


def test_new_run_unavailable_attempt_blocks_old_result_for_active_request(db):
    output = _etf()
    saved = save_flow_result(
        db, flow_kind="official_etf", output=output, input_bindings=[_binding("run1")],
        parent_macro_result_id="macro-1", computed_at="2026-10-31T12:00:00Z",
    )
    record_flow_attempt(
        db, flow_kind="official_etf", semantic_key="official_spdr_gld", parent_macro_result_id="macro-1",
        execution_run_id="run-1", result_id=saved["result_id"], status="ready", attempted_at="2026-10-31T12:01:00Z",
    )
    db.commit()
    persist_flow_results(
        db, snapshot={"official_etf": output}, input_bindings={}, run_id="run-2",
        parent_macro_result_id="macro-1", computed_at=datetime(2026, 10, 31, 13, tzinfo=UTC),
    )
    db.commit()
    assert get_latest_flow_result(
        db, flow_kind="official_etf", parent_macro_result_id="macro-1", execution_run_id="run-1",
        as_of="2026-11-01T00:00:00Z",
    ) is not None
    assert get_latest_flow_result(
        db, flow_kind="official_etf", parent_macro_result_id="macro-1", execution_run_id="run-2",
        as_of="2026-11-01T00:00:00Z",
    ) is None


def test_research_flow_binding_uses_same_parent_and_execution_not_date(db):
    output = _etf()
    market = persist_flow_results(
        db,
        snapshot={"official_etf": output},
        input_bindings={"official_etf": [_binding("research-source")]},
        run_id="run-research",
        parent_macro_result_id="macro-research",
        computed_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
    )
    db.commit()
    research = persist_research_flow_results(
        db,
        parent_macro_result_id="macro-research",
        research_snapshot_id="research-snapshot-1",
        run_id="run-research",
        computed_at=datetime(2026, 10, 31, 12, 5, tzinfo=UTC),
    )
    db.commit()
    assert research["official_etf"] != market["official_etf"]
    assert get_latest_flow_result(
        db,
        flow_kind="official_etf",
        parent_macro_result_id="macro-research",
        parent_research_snapshot_id="research-snapshot-1",
        publication_channel="research",
        execution_run_id="run-research",
        as_of="2026-11-01T00:00:00Z",
    ) is not None


def test_append_only_guards_and_caller_owned_transaction(db):
    saved = save_flow_result(db, flow_kind="official_etf", output=_etf(), input_bindings=[_binding("x")])
    assert db.in_transaction()
    db.rollback()
    assert db.scalar(select(func.count()).select_from(FlowResult)) == 0
    saved = save_flow_result(db, flow_kind="official_etf", output=_etf(), input_bindings=[_binding("x")])
    db.commit()
    row = db.get(FlowResult, saved["result_id"])
    row.status = "failed"
    with pytest.raises(DatabaseError, match="immutable"):
        db.flush()
    db.rollback()
