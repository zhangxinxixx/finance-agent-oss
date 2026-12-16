"""Isolated contract tests for immutable typed macro result storage."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from apps.analysis.macro.conclusion import build_macro_conclusion
from apps.features.macro.growth import build_growth_features
from apps.features.macro.inflation import build_inflation
from apps.features.macro.snapshot import build_macro_snapshot
from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.macro_results import (
    MacroOutputNode,
    MacroResult,
    MacroResultBase,
    MacroResultInput,
)
from database.models.warehouse import (
    DateDimension,
    LoadBatch,
    MacroFact,
    MetricDimension,
    SourceDimension,
)
from database.queries.macro_results import (
    MacroResultConflict,
    MacroResultShapeError,
    _number,
    bind_macro_result_alias,
    canonical_hash,
    load_macro_result,
    persist_macro_result,
)


CUTOFF = datetime(2026, 10, 31, 12, tzinfo=UTC)


@pytest.mark.parametrize("precision", [10, 28, 50])
def test_numeric_38_12_preserves_full_precision_and_distinct_hashes(precision):
    values = [
        Decimal("12345678901234567890123456.123456789011"),
        Decimal("12345678901234567890123456.123456789012"),
        Decimal("99999999999999999999999999.999999999999"),
        Decimal("-12345678901234567890123456.123456789012"),
    ]
    with localcontext() as context:
        context.prec = precision
        normalized = [_number(value, "boundary") for value in values]
        assert normalized == values
        assert canonical_hash(normalized[0]) != canonical_hash(normalized[1])
        assert _number(Decimal("1.0000000000005"), "round") == Decimal(1)
        assert _number(Decimal("1.0000000000015"), "round") == Decimal("1.000000000002")
        for overflow in ("1e26", "99999999999999999999999999.9999999999995"):
            with pytest.raises(MacroResultShapeError, match="precision"):
                _number(Decimal(overflow), "overflow")


@pytest.fixture
def store(tmp_path: Path):
    path = tmp_path / "macro.sqlite"
    url = f"sqlite:///{path}"
    command.upgrade(build_alembic_config(url), "head")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        yield engine, build_alembic_config(url)
    finally:
        engine.dispose()


@pytest.fixture
def postgres_store():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL required; no application .env")
    url = make_url(supplied)
    assert url.get_backend_name() == "postgresql"
    schema = f"macro_result_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    engine = create_engine(target)
    config = build_alembic_config(target.render_as_string(hide_password=False))
    try:
        yield engine, config
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


def _seed_fact(session, *, source, metric, day, value, retrieved_at=CUTOFF, reference_period=None):
    date_key = int(day.strftime("%Y%m%d"))
    date_row = session.get(DateDimension, date_key)
    if date_row is None:
        date_row = DateDimension(
            date_key=date_key, date=day, year=day.year, month=day.month,
            day=day.day, weekday=day.weekday(),
        )
        session.add(date_row)
    source_row = session.scalar(select(SourceDimension).where(SourceDimension.source_key == source))
    if source_row is None:
        source_row = SourceDimension(source_key=source, source_type="fixture", name=source, url="https://example.test")
        session.add(source_row)
        session.flush()
    metric_row = session.scalar(select(MetricDimension).where(
        MetricDimension.source_id == source_row.id,
        MetricDimension.symbol == metric,
        MetricDimension.unit == "index",
        MetricDimension.frequency == "fixture",
    ))
    if metric_row is None:
        metric_row = MetricDimension(
            source_id=source_row.id, symbol=metric, unit="index", frequency="fixture"
        )
        session.add(metric_row)
        session.flush()
    batch = session.scalar(select(LoadBatch).where(LoadBatch.source_cursor == "macro-result-fixture"))
    if batch is None:
        batch = LoadBatch(
            dataset="macro", source_cursor="macro-result-fixture", transform_version="fixture.v1",
            status="loaded", audit_task_run_id="fixture", audit_task_step_id="fixture",
            as_of=CUTOFF,
        )
        session.add(batch)
        session.flush()
    version = f"{metric}:{day.isoformat()}:v1".encode().hex().ljust(64, "0")[:64]
    fact = MacroFact(
        batch_id=batch.id,
        version_sha256=version,
        source_record_id=f"{metric}:{day.isoformat()}",
        raw_path="fixture/macro.json",
        as_of=retrieved_at,
        quality_status="pass",
        metric_id=metric_row.id,
        date_key=date_key,
        value=value,
        unit="index",
        retrieved_at=retrieved_at,
        source_url="https://example.test/macro",
        reference_period=reference_period,
        raw_artifact_id="fixture-vintage",
    )
    session.add(fact)
    session.flush()
    return fact


def _fixture(session):
    facts = {}
    points = []
    current = date(2026, 10, 31)
    values = {
        "DGS10": (4.4, 4.3, 4.2, 4.1),
        "T10YIE": (2.3, 2.2, 2.1, 2.0),
        "DXY": (100.0, 100.0, 100.0, 100.0),
    }
    for symbol, series in values.items():
        for day, value in zip((current - timedelta(days=30), current - timedelta(days=7), current - timedelta(days=1), current), series):
            fact = _seed_fact(session, source="fred", metric=symbol, day=day, value=value)
            facts[(symbol, day)] = fact
            points.append({
                "symbol": symbol, "date": day.isoformat(), "value": value,
                "source": "fred", "source_url": fact.source_url,
                "raw_path": fact.raw_path, "retrieved_at": CUTOFF.isoformat(),
            })
    snapshot = build_macro_snapshot(points, as_of=current.isoformat())

    inflation_points = []
    for offset in range(13):
        month = 10 - offset
        year = 2026
        while month <= 0:
            month += 12
            year -= 1
        day = date(year, month, 1)
        fact = _seed_fact(session, source="fred", metric="CPIAUCSL", day=day, value=300 - offset)
        facts[("CPIAUCSL", day)] = fact
        inflation_points.append({
            "symbol": "CPIAUCSL", "date": day.isoformat(), "value": 300 - offset,
            "source": "fred", "source_url": fact.source_url,
            "raw_path": "fixture/inflation-vintage.json", "retrieved_at": CUTOFF.isoformat(),
        })
    inflation = build_inflation(inflation_points, as_of=CUTOFF.isoformat())

    growth_points = []
    growth_refs = []
    for day, value, period in ((date(2026, 9, 30), 2.0, "2026Q3"), (current, 2.0, "2026Q4")):
        fact = _seed_fact(
            session, source="gdp_now", metric="GDP_NOW", day=day,
            value=value, reference_period=period,
        )
        facts[("GDP_NOW", day)] = fact
        growth_points.append({"symbol": "GDP_NOW", "date": day.isoformat(), "value": value})
    growth_refs.append({
        "symbol": "GDP_NOW", "source_key": "gdp_now", "source": "Atlanta Fed",
        "source_url": "https://example.test/gdp", "raw_path": "fixture/gdp.json",
        "retrieved_at": CUTOFF.isoformat(), "reference_period": "2026Q4",
        "previous_reference_period": "2026Q3", "previous_value": 2.0,
        "release_date": current.isoformat(), "release_time": None,
        "collector_status": "success", "staleness": "current",
        "actual_latest_date": current.isoformat(), "official_latest_date": current.isoformat(),
    })
    growth = build_growth_features(
        growth_points,
        as_of=current.isoformat(),
        source_refs=growth_refs,
        collector_health={"gdp_now": growth_refs[0]},
    ).to_dict()
    conclusion = build_macro_conclusion(snapshot).to_dict()

    indicator_payload = snapshot.to_dict()["indicators"]
    bindings = []
    source_for = {
        "US10Y": "DGS10", "T10YIE": "T10YIE", "BREAKEVEN_10Y": "T10YIE", "DXY": "DXY"
    }
    for symbol, row in indicator_payload.items():
        if row.get("components"):
            for ordinal, component in enumerate(row["components"]):
                fact = facts[(component["source_symbol"], date.fromisoformat(component["date"]))]
                bindings.append(_binding("indicator", symbol, "component", ordinal, fact))
            anchor_symbols = [item["source_symbol"] for item in row["components"]]
        else:
            anchor_symbols = [source_for[symbol]]
            bindings.append(_binding("indicator", symbol, "current", 0, facts[(anchor_symbols[0], current)]))
        for role, key in (("previous", "previous_date"), ("weekly", "weekly_anchor_date")):
            if row.get(key):
                for ordinal, anchor_symbol in enumerate(anchor_symbols):
                    bindings.append(_binding(
                        "indicator", symbol, role, ordinal,
                        facts[(anchor_symbol, date.fromisoformat(row[key]))],
                    ))
        if row.get("monthly_change") is not None:
            monthly_day = current - timedelta(days=30)
            monthly_values = [facts[(anchor_symbol, monthly_day)].value for anchor_symbol in anchor_symbols]
            row["monthly_anchor_date"] = monthly_day.isoformat()
            row["monthly_anchor_value"] = (
                float(monthly_values[0])
                if len(monthly_values) == 1
                else float(monthly_values[0]) - float(monthly_values[1])
            )
            for ordinal, anchor_symbol in enumerate(anchor_symbols):
                bindings.append(_binding(
                    "indicator", symbol, "monthly", ordinal,
                    facts[(anchor_symbol, monthly_day)],
                ))
    for ordinal, point in enumerate(inflation_points):
        day = date.fromisoformat(point["date"])
        bindings.append(_binding("inflation", "headline_cpi", "component", ordinal, facts[("CPIAUCSL", day)]))
    indicator_fact_ids = []
    for item in bindings:
        if item["output_kind"] == "indicator" and item["macro_fact_id"] not in indicator_fact_ids:
            indicator_fact_ids.append(item["macro_fact_id"])
    bindings.extend((
        _binding("growth", "GDP_NOW", "current", 0, facts[("GDP_NOW", current)]),
        _binding("growth", "GDP_NOW", "previous", 0, facts[("GDP_NOW", date(2026, 9, 30))]),
    ))
    facts_by_id = {fact.id: fact for fact in facts.values()}
    bindings.extend(
        _binding("conclusion", "legacy", "component", ordinal, facts_by_id[fact_id])
        for ordinal, fact_id in enumerate(indicator_fact_ids)
    )
    return indicator_payload, inflation, growth, conclusion, bindings, facts


def _binding(kind, key, role, ordinal, fact):
    return {
        "output_kind": kind, "output_key": key, "role": role, "ordinal": ordinal,
        "macro_fact_id": fact.id, "version_sha256": fact.version_sha256,
    }


def _header(rule="macro-existing-rules.v1", persisted_at=CUTOFF + timedelta(minutes=1)):
    return {
        "asset": "XAUUSD", "trade_date": date(2026, 10, 31),
        "analysis_cutoff": CUTOFF, "schema_version": "macro_result.v1",
        "rule_version": rule, "status": "ready", "quality_status": "pass",
        "quality_reason": None,
        "input_known_at": CUTOFF, "computed_at": CUTOFF, "persisted_at": persisted_at,
        "publishable": True,
    }


def test_real_feature_roundtrip_exact_inputs_null_zero_lists_and_compatibility(store):
    engine, _ = store
    with Session(engine) as session:
        indicators, inflation, growth, conclusion, inputs, facts = _fixture(session)
        record = persist_macro_result(
            session,
            header=_header(),
            indicators=indicators,
            inflation=inflation,
            growth=growth,
            conclusion=conclusion,
            inputs=inputs,
            aliases=[{"kind": "run", "value": "fixture-run"}],
            compatibility={
                "employment": {"status": "unavailable", "value": None},
                "official_etf": {"status": "not_collected"},
                "cot_reports": {
                    "futures_only": {"status": "partial", "net": 0},
                    "combined": {"status": "unavailable", "net": None},
                },
            },
        )
        session.commit()
        loaded = load_macro_result(session, record.result_id)
        assert loaded["header"]["input_identity_status"] == "proven"
        assert loaded["header"]["publishable"] is True
        assert loaded["indicators"]["DXY"]["daily_change"] == 0
        assert loaded["indicators"]["DXY"]["monthly_anchor_date"] == date(2026, 10, 1)
        assert loaded["indicators"]["DXY"]["monthly_anchor_value"] == 100
        assert loaded["inflation"]["series"]["headline_cpi"]["level"] == 300
        assert loaded["inflation"]["series"]["core_cpi"]["level"] is None
        assert loaded["inflation"]["limitations"] == inflation["limitations"]
        assert loaded["growth"]["metrics"]["GDP_NOW"]["change"] == 0
        assert loaded["growth"]["metrics"]["GDP_NOW"]["release_time"] is None
        assert loaded["conclusion"]["legacy_audit"] is True
        assert loaded["conclusion"]["grants_current_eligibility"] is False
        assert [risk["title"] for risk in loaded["conclusion"]["risks"]] == [
            risk["title"] for risk in conclusion["risks"]
        ]
        assert loaded["compatibility"]["cot_reports"] == {
            "migration_status": "not_migrated", "authoritative_typed": False,
            "payload": {
                "combined": {"net": None, "status": "unavailable"},
                "futures_only": {"net": 0, "status": "partial"},
            },
        }
        latest_cpi = facts[("CPIAUCSL", date(2026, 10, 1))]
        exact = next(item for item in loaded["inputs"] if item["macro_fact_id"] == latest_cpi.id)
        assert exact["version_sha256"] == latest_cpi.version_sha256
        assert exact["source_record_id"] == latest_cpi.source_record_id


def test_idempotency_rule_versions_conflict_and_first_persisted_time(store):
    engine, _ = store
    with Session(engine) as session:
        indicators, inflation, growth, conclusion, inputs, _ = _fixture(session)
        first = persist_macro_result(
            session, header=_header(), indicators=indicators, inflation=inflation,
            growth=growth, conclusion=conclusion, inputs=inputs,
        )
        first_id, first_time, first_computed = first.result_id, first.persisted_at, first.computed_at
        replay_indicators = {
            key: ({**row, "value": Decimal(str(row["value"]) + "000")}
                  if key == "DXY" else row)
            for key, row in indicators.items()
        }
        replay = persist_macro_result(
            session,
            header={
                **_header(persisted_at=CUTOFF + timedelta(hours=2)),
                "computed_at": CUTOFF + timedelta(hours=1),
            },
            indicators=replay_indicators, inflation=inflation, growth=growth,
            conclusion=conclusion, inputs=inputs,
            aliases=[{"kind": "feature", "value": "macro:2026-10-31:fixture"}],
        )
        assert replay.result_id == first_id
        assert replay.persisted_at == first_time
        assert replay.computed_at == first_computed
        other_rule = persist_macro_result(
            session, header=_header(rule="macro-existing-rules.v2"), indicators=indicators,
            inflation=inflation, growth=growth, conclusion=conclusion, inputs=inputs,
        )
        assert other_rule.result_id != first_id
        changed = {**indicators, "DXY": {**indicators["DXY"], "label": "changed"}}
        with pytest.raises(MacroResultConflict):
            persist_macro_result(
                session, header=_header(), indicators=changed, inflation=inflation,
                growth=growth, conclusion=conclusion, inputs=inputs,
            )


def test_two_leg_curve_sparse_yoy_and_fail_closed_publication(store):
    engine, _ = store
    with Session(engine) as session:
        curve_day = date(2026, 10, 9)
        ten = _seed_fact(session, source="fred", metric="DGS10", day=curve_day, value=4.25)
        two = _seed_fact(session, source="fred", metric="DGS2", day=curve_day, value=3.75)
        curve_points = [
            {
                "symbol": symbol, "date": curve_day.isoformat(), "value": value,
                "source": "fred", "source_url": fact.source_url,
                "raw_path": fact.raw_path, "retrieved_at": CUTOFF.isoformat(),
            }
            for symbol, value, fact in (("DGS10", 4.25, ten), ("DGS2", 3.75, two))
        ]
        curve_symbol = "YIELD_SPREAD_10Y_2Y"
        curve = build_macro_snapshot(curve_points, as_of=curve_day.isoformat()).to_dict()["indicators"][curve_symbol]
        curve_inputs = [
            _binding("indicator", curve_symbol, "current", 0, ten),
            _binding("indicator", curve_symbol, "current", 1, two),
        ]
        curve_result = persist_macro_result(
            session,
            header=_header(rule="curve-two-leg.v1"),
            indicators={curve_symbol: curve},
            inputs=curve_inputs,
        )
        assert curve_result.input_identity_status == "proven"
        assert curve_result.publishable is True

        prior = _seed_fact(
            session, source="fred", metric="CPIAUCSL", day=date(2025, 10, 1), value=100
        )
        current = _seed_fact(
            session, source="fred", metric="CPIAUCSL", day=date(2026, 10, 1), value=112
        )
        inflation_points = [
            {
                "symbol": "CPIAUCSL", "date": fact_day.isoformat(), "value": value,
                "source": "fred", "source_url": fact.source_url,
                "raw_path": fact.raw_path, "retrieved_at": CUTOFF.isoformat(),
            }
            for fact_day, value, fact in (
                (date(2025, 10, 1), 100, prior),
                (date(2026, 10, 1), 112, current),
            )
        ]
        inflation = build_inflation(inflation_points, as_of=CUTOFF.isoformat())
        headline = inflation["series"]["headline_cpi"]
        assert headline["yoy_pct"] == 12.0
        assert headline["saar_3m_pct"] is None
        sparse = persist_macro_result(
            session,
            header=_header(rule="sparse-yoy.v1"),
            inflation=inflation,
            inputs=[
                _binding("inflation", "headline_cpi", "component", 0, current),
                _binding("inflation", "headline_cpi", "component", 1, prior),
            ],
        )
        assert sparse.input_identity_status == "proven"
        assert sparse.publishable is True

        same_month = _seed_fact(
            session, source="fred", metric="CPIAUCSL", day=date(2026, 10, 2), value=113
        )
        duplicate_month = persist_macro_result(
            session,
            header={**_header(rule="same-month-is-not-history.v1"), "publishable": False},
            inflation=inflation,
            inputs=[
                _binding("inflation", "headline_cpi", "component", 0, current),
                _binding("inflation", "headline_cpi", "component", 1, same_month),
            ],
        )
        assert duplicate_month.input_identity_status == "unproven"
        foreign_prior = _seed_fact(
            session, source="foreign-vintage", metric="CPIAUCSL",
            day=date(2025, 10, 1), value=100,
        )
        foreign_prior.raw_artifact_id = "foreign-vintage"
        mixed_vintage = persist_macro_result(
            session,
            header={**_header(rule="mixed-vintage.v1"), "publishable": False},
            inflation=inflation,
            inputs=[
                _binding("inflation", "headline_cpi", "component", 0, current),
                _binding("inflation", "headline_cpi", "component", 1, foreign_prior),
            ],
        )
        assert mixed_vintage.input_identity_status == "unproven"

        failed_quality = persist_macro_result(
            session,
            header={**_header(rule="failed-quality.v1"), "quality_status": "fail"},
            indicators={curve_symbol: curve},
            inputs=curve_inputs,
        )
        assert failed_quality.publishable is False
        partial_status = persist_macro_result(
            session,
            header={**_header(rule="partial-status.v1"), "status": "partial"},
            indicators={curve_symbol: curve},
            inputs=curve_inputs,
        )
        assert partial_status.publishable is False
        with pytest.raises(MacroResultShapeError, match="publishable must be boolean"):
            persist_macro_result(
                session,
                header={**_header(rule="string-boolean.v1"), "publishable": "false"},
                indicators={curve_symbol: curve},
                inputs=curve_inputs,
            )

        old_two = _seed_fact(
            session, source="fred", metric="DGS2", day=curve_day - timedelta(days=30), value=3.5
        )
        legacy_monthly = build_macro_snapshot(
            [
                {
                    "symbol": "DGS2", "date": fact_day.isoformat(), "value": value,
                    "source": "fred", "source_url": fact.source_url,
                    "raw_path": fact.raw_path, "retrieved_at": CUTOFF.isoformat(),
                }
                for fact_day, value, fact in (
                    (curve_day - timedelta(days=30), 3.5, old_two),
                    (curve_day, 3.75, two),
                )
            ],
            as_of=curve_day.isoformat(),
        ).to_dict()["indicators"]["US02Y"]
        assert legacy_monthly["monthly_change"] == 0.25
        # The accepted builder now records the real monthly anchor.  Exercise
        # the legacy payload contract explicitly by removing it before the
        # store validates the missing-anchor identity.
        legacy_monthly = {
            key: value
            for key, value in legacy_monthly.items()
            if key not in {"monthly_anchor_date", "monthly_anchor_value"}
        }
        assert "monthly_anchor_date" not in legacy_monthly
        missing_monthly_anchor = persist_macro_result(
            session,
            header={**_header(rule="missing-monthly-anchor.v1"), "publishable": False},
            indicators={"US02Y": legacy_monthly},
            inputs=[
                _binding("indicator", "US02Y", "current", 0, two),
                _binding("indicator", "US02Y", "previous", 0, old_two),
                _binding("indicator", "US02Y", "weekly", 0, old_two),
                _binding("indicator", "US02Y", "monthly", 0, old_two),
            ],
        )
        assert missing_monthly_anchor.input_identity_status == "unproven"

        future = _seed_fact(
            session,
            source="fred",
            metric="DGS5",
            day=curve_day,
            value=4.0,
            retrieved_at=CUTOFF + timedelta(seconds=1),
        )
        future_row = {
            "symbol": "US05Y", "date": curve_day.isoformat(), "value": 4.0,
            "daily_change": None, "weekly_change": None, "monthly_change": None,
            "label": "US05Y", "unit": "%", "direction_note": "",
        }
        with pytest.raises(MacroResultShapeError, match="input_identity_unproven"):
            persist_macro_result(
                session,
                header=_header(rule="future-source.v1"),
                indicators={"US05Y": future_row},
                inputs=[_binding("indicator", "US05Y", "current", 0, future)],
            )


def test_derived_indicator_date_matches_its_explicit_source_legs(store):
    engine, _ = store
    with Session(engine) as session:
        indicators, _, _, _, inputs, _ = _fixture(session)
        symbol = "REAL_10Y"
        row = {**indicators[symbol], "date": "2026-10-30"}
        refs = [item for item in inputs if item["output_kind"] == "indicator" and item["output_key"] == symbol]
        with pytest.raises(MacroResultShapeError, match="input_identity_unproven"):
            persist_macro_result(session, header=_header(), indicators={symbol: row}, inputs=refs)


def test_wrong_revision_missing_bindings_and_numeric_time_guards(store):
    engine, _ = store
    with Session(engine) as session:
        indicators, inflation, growth, conclusion, inputs, _ = _fixture(session)
        wrong = [dict(item) for item in inputs]
        wrong[0]["version_sha256"] = "f" * 64
        with pytest.raises(MacroResultShapeError, match="version_sha256 mismatch"):
            persist_macro_result(
                session, header=_header(), indicators=indicators, inflation=inflation,
                growth=growth, conclusion=conclusion, inputs=wrong,
            )
        unproven_header = {**_header(), "publishable": False}
        unproven = persist_macro_result(
            session, header=unproven_header, indicators=indicators, inputs=[]
        )
        assert unproven.input_identity_status == "unproven"
        assert unproven.publishable is False
        with pytest.raises(MacroResultShapeError, match="cannot be publishable"):
            persist_macro_result(session, header=_header(), indicators=indicators, inputs=[])
        bad = {**indicators, "DXY": {**indicators["DXY"], "value": float("nan")}}
        with pytest.raises(MacroResultShapeError, match="finite"):
            persist_macro_result(session, header=unproven_header, indicators=bad, inputs=[])
        with pytest.raises(MacroResultShapeError, match="timezone-aware"):
            persist_macro_result(
                session,
                header={**unproven_header, "analysis_cutoff": CUTOFF.replace(tzinfo=None)},
                indicators={}, inputs=[],
            )


def test_growth_previous_value_binding_uses_same_fact_field_and_preserves_lineage(store):
    engine, _ = store
    with Session(engine) as session:
        fact = _seed_fact(
            session,
            source="atlanta_fed_gdpnow",
            metric="GDP_NOW",
            day=date(2026, 10, 31),
            value=Decimal("4.7"),
            reference_period="2026-Q3",
        )
        fact.previous_value = Decimal("4.8")
        fact.previous_reference_period = "2026-Q2"
        session.flush()
        point = {
            "symbol": "GDP_NOW",
            "date": "2026-10-31",
            "value": 4.7,
            "warehouse_fact_id": fact.id,
            "version_sha256": fact.version_sha256,
            "source": "atlanta_fed_gdpnow",
            "source_url": fact.source_url,
            "raw_path": fact.raw_path,
            "retrieved_at": CUTOFF.isoformat(),
            "reference_context": {
                "reference_period": "2026-Q3",
                "previous_reference_period": "2026-Q2",
                "previous_value": 4.8,
            },
        }
        source_ref = {
            "symbol": "GDP_NOW",
            "source_key": "gdp_now",
            "source": "atlanta_fed_gdpnow",
            "source_url": fact.source_url,
            "raw_path": fact.raw_path,
            "retrieved_at": CUTOFF.isoformat(),
            "reference_period": "2026-Q3",
            "previous_reference_period": "2026-Q2",
            "previous_value": 4.8,
            "actual_latest_date": "2026-10-31",
            "official_latest_date": "2026-10-31",
            "collector_status": "success",
        }
        growth = build_growth_features(
            [point],
            as_of="2026-10-31",
            source_refs=[source_ref],
            collector_health={"gdp_now": source_ref},
        ).to_dict()
        bindings = []
        build_growth_features(
            [point],
            as_of="2026-10-31",
            source_refs=[source_ref],
            collector_health={"gdp_now": source_ref},
            input_bindings=bindings,
        )
        assert [(item["role"], item["macro_fact_id"], item["value_field"]) for item in bindings] == [
            ("current", fact.id, "value"),
            ("previous", fact.id, "previous_value"),
        ]
        record = persist_macro_result(
            session,
            header=_header(rule="growth-prior-field.v1"),
            growth=growth,
            inputs=bindings,
        )
        assert record.input_identity_status == "proven"
        loaded = load_macro_result(session, record.result_id)
        stored = [item for item in loaded["inputs"] if item["role"] == "previous"][0]
        assert stored["macro_fact_id"] == fact.id
        assert stored["value_field"] == "previous_value"
        assert stored["previous_reference_period"] == "2026-Q2"
        assert stored["observation_date"] == date(2026, 10, 31)
        assert stored["retrieved_at"] == CUTOFF
        with pytest.raises(MacroResultShapeError, match="only valid for a growth previous binding"):
            persist_macro_result(
                session,
                header={**_header(rule="invalid-prior-field.v1"), "publishable": False},
                indicators={"DXY": {"symbol": "DXY", "date": "2026-10-31", "value": 1, "unit": "index", "label": "DXY", "direction_note": ""}},
                inputs=[{**_binding("indicator", "DXY", "current", 0, fact), "value_field": "previous_value"}],
            )


def test_bind_macro_result_alias_is_append_only_idempotent_and_collision_safe(store):
    engine, _ = store
    with Session(engine) as session:
        indicators, _, _, _, inputs, _ = _fixture(session)
        inputs = [item for item in inputs if item["output_kind"] == "indicator"]
        first = persist_macro_result(
            session,
            header={**_header(rule="alias-first.v1"), "publishable": False},
            indicators=indicators,
            inputs=inputs,
        )
        second = persist_macro_result(
            session,
            header={**_header(rule="alias-second.v1"), "publishable": False},
            indicators=indicators,
            inputs=inputs,
        )
        alias = bind_macro_result_alias(session, first.result_id, kind="research", value="research-late")
        replay = bind_macro_result_alias(session, first.result_id, kind="research", value="research-late")
        assert replay.id == alias.id
        with pytest.raises(MacroResultConflict, match="already identifies"):
            bind_macro_result_alias(session, second.result_id, kind="research", value="research-late")


def test_cross_parent_fk_caller_rollback_and_database_immutability(store):
    engine, _ = store
    with Session(engine) as session:
        indicators, _, _, _, inputs, _ = _fixture(session)
        one = persist_macro_result(
            session, header={**_header(), "publishable": False}, indicators=indicators,
            inputs=inputs[:1],
        )
        two = persist_macro_result(
            session, header={**_header(rule="other"), "publishable": False},
            indicators=indicators, inputs=inputs[:1],
        )
        session.commit()
        foreign_node = session.scalar(select(MacroOutputNode).where(MacroOutputNode.result_id == two.result_id))
        source_input = session.scalar(select(MacroResultInput).where(MacroResultInput.result_id == one.result_id))
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                session.add(MacroResultInput(
                    result_id=one.result_id, output_node_id=foreign_node.id,
                    role="current", ordinal=99, macro_fact_id=source_input.macro_fact_id,
                    version_sha256=source_input.version_sha256,
                    metric_symbol=source_input.metric_symbol, source_key=source_input.source_key,
                    observation_date=source_input.observation_date,
                    reference_period=source_input.reference_period,
                    source_record_id=source_input.source_record_id,
                    raw_artifact_id=source_input.raw_artifact_id,
                    source_url=source_input.source_url, retrieved_at=source_input.retrieved_at,
                ))
                session.flush()
        assert session.scalar(select(MacroResult).where(MacroResult.result_id == one.result_id)) is one
    for statement in (
        "UPDATE macro_result SET status='changed'",
        "DELETE FROM macro_result_input",
    ):
        with pytest.raises(IntegrityError, match="macro typed results are immutable"):
            with engine.begin() as connection:
                connection.execute(text(statement))


def test_0026_additive_upgrade_empty_no_backfill_and_populated_downgrade_guard(tmp_path):
    path = tmp_path / "upgrade.sqlite"
    url = f"sqlite:///{path}"
    config = build_alembic_config(url)
    command.upgrade(config, "20261031_0024")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO cme_observation_version "
            "(id,schema_version,snapshot_id,product_code,trade_date,source_generation,source_fingerprint,"
            "projection_status,guard_status,reason,persisted_at,row_count,group_count,content_hash) VALUES "
            "('preserved','cme_options_observation.v1','preserved','OG','2026-10-30',1,:hash,"
            "'unavailable','blocked','fixture','2026-10-31 00:00:00+00',0,0,:hash)"
        ), {"hash": "a" * 64})
        before = connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version"
        )).one()
    command.upgrade(config, "head")
    migration = Path(__file__).resolve().parents[2] / "database/migrations/versions/20261102_0025_macro_results.py"
    assert "database.models" not in migration.read_text()
    inspector = inspect(engine)
    assert {table.name for table in MacroResultBase.metadata.sorted_tables} <= set(inspector.get_table_names())
    for table in MacroResultBase.metadata.sorted_tables:
        assert {column["name"] for column in inspector.get_columns(table.name)} == set(table.c.keys())
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        assert connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version"
        )).one() == before
        assert connection.scalar(text("SELECT count(*) FROM macro_result")) == 0
    command.downgrade(config, "20261031_0024")
    command.upgrade(config, "head")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO macro_result "
            "(result_id,asset,trade_date,analysis_cutoff,schema_version,rule_version,input_set_hash,"
            "identity_hash,content_hash,status,quality_status,input_identity_status,publishable,"
            "input_known_at,computed_at,persisted_at) VALUES "
            "('fixture','XAUUSD','2026-10-31','2026-10-31 12:00:00+00','v1','r1',:a,:b,:c,"
            "'partial','unknown','unproven',false,'2026-10-31 12:00:00+00',"
            "'2026-10-31 12:00:00+00','2026-10-31 12:01:00+00')"
        ), {"a": "a" * 64, "b": "b" * 64, "c": "c" * 64})
    with pytest.raises(RuntimeError, match="refusing to downgrade populated macro serving/publication/results"):
        command.downgrade(config, "20261031_0024")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        assert connection.scalar(text("SELECT count(*) FROM macro_result")) == 1
    engine.dispose()


@pytest.mark.parametrize("exact_value", [
    Decimal("312.123456789012"),
    Decimal("12345678901234567890123456.123456789012"),
    Decimal("99999999999999999999999999.999999999999"),
])
def test_postgres_migration_roundtrip_transactions_ownership_and_immutability(postgres_store, exact_value):
    engine, config = postgres_store
    command.upgrade(config, "20261031_0024")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO cme_observation_version "
            "(id,schema_version,snapshot_id,product_code,trade_date,source_generation,source_fingerprint,"
            "projection_status,guard_status,reason,persisted_at,row_count,group_count,content_hash) VALUES "
            "('macro-pg-preserved','cme_options_observation.v1','macro-pg-preserved','OG','2026-10-30',"
            "1,:hash,'unavailable','blocked','fixture','2026-10-31 00:00:00+00',0,0,:hash)"
        ), {"hash": "a" * 64})
        before = connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version "
            "WHERE id='macro-pg-preserved'"
        )).one()
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version "
            "WHERE id='macro-pg-preserved'"
        )).one() == before
        assert connection.scalar(text("SELECT count(*) FROM macro_result")) == 0

    with Session(engine) as session:
        fact = _seed_fact(
            session,
            source="fred",
            metric="CPIAUCSL",
            day=date(2026, 10, 1),
            value=exact_value,
        )
        session.commit()
        fact_id = fact.id
        inflation = {
            "schema_version": "inflation_momentum.v4",
            "as_of": CUTOFF,
            "series": {
                "headline_cpi": {
                    "status": "available", "reason": None, "symbol": "CPIAUCSL",
                    "observation_date": date(2026, 10, 1), "level": exact_value,
                    "adjustment": "SA", "mom_pct": None, "yoy_pct": None,
                    "yoy_basis": "SA", "saar_3m_pct": None, "saar_6m_pct": None,
                    "previous_saar_3m_pct": None, "momentum": "unavailable",
                    "formula": "fixture exact level only",
                }
            },
            "surprise": {"status": "unavailable", "reason": "not_provided"},
            "ppi_pce_mapping": {"status": "unavailable", "reason": "not_provided"},
            "inflation_type": "model_hypothesis_required",
            "limitations": ["fixture"],
        }
        exact_input = [_binding("inflation", "headline_cpi", "current", 0, fact)]
        rolled_back = persist_macro_result(
            session,
            header=_header(rule="postgres-exact.v1"),
            inflation=inflation,
            inputs=exact_input,
        )
        rolled_back_id = rolled_back.result_id
        session.rollback()
    with Session(engine) as session:
        assert session.get(MacroResult, rolled_back_id) is None
        fact = session.get(MacroFact, fact_id)
        exact_input = [_binding("inflation", "headline_cpi", "current", 0, fact)]
        first = persist_macro_result(
            session,
            header=_header(rule="postgres-exact.v1"),
            inflation=inflation,
            inputs=exact_input,
            aliases=[{"kind": "run", "value": "postgres-first"}],
        )
        session.commit()
        first_id = first.result_id
        first_computed = first.computed_at
        replay = persist_macro_result(
            session,
            header={
                **_header(rule="postgres-exact.v1", persisted_at=CUTOFF + timedelta(hours=2)),
                "computed_at": CUTOFF + timedelta(hours=1),
            },
            inflation=inflation,
            inputs=exact_input,
            aliases=[{"kind": "run", "value": "postgres-replay"}],
        )
        assert replay.result_id == first_id
        assert replay.computed_at == first_computed
        session.commit()
        loaded = load_macro_result(session, first_id)
        assert loaded["inflation"]["series"]["headline_cpi"]["level"] == exact_value
        assert loaded["header"]["analysis_cutoff"].tzinfo is not None
        assert len(loaded["aliases"]) == 2

        second = persist_macro_result(
            session,
            header=_header(rule="postgres-owner.v2"),
            inflation=inflation,
            inputs=exact_input,
        )
        session.commit()
        foreign_node = session.scalar(select(MacroOutputNode).where(
            MacroOutputNode.result_id == second.result_id
        ))
        source_input = session.scalar(select(MacroResultInput).where(
            MacroResultInput.result_id == first_id
        ))
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                session.add(MacroResultInput(
                    result_id=first_id,
                    output_node_id=foreign_node.id,
                    role="current",
                    ordinal=99,
                    macro_fact_id=source_input.macro_fact_id,
                    version_sha256=source_input.version_sha256,
                    metric_symbol=source_input.metric_symbol,
                    source_key=source_input.source_key,
                    observation_date=source_input.observation_date,
                    reference_period=source_input.reference_period,
                    source_record_id=source_input.source_record_id,
                    raw_artifact_id=source_input.raw_artifact_id,
                    source_url=source_input.source_url,
                    retrieved_at=source_input.retrieved_at,
                ))
                session.flush()

    for statement in (
        "UPDATE macro_result SET status='changed' WHERE result_id=:result_id",
        "DELETE FROM macro_result_input WHERE result_id=:result_id",
    ):
        with pytest.raises(IntegrityError, match="macro typed results are immutable"):
            with engine.begin() as connection:
                connection.execute(text(statement), {"result_id": first_id})

    with pytest.raises(RuntimeError, match="refusing to downgrade populated macro serving/publication/results"):
        command.downgrade(config, "20261031_0024")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        assert connection.scalar(text("SELECT count(*) FROM macro_result")) == 2
        assert connection.execute(text(
            "SELECT id,content_hash,persisted_at FROM cme_observation_version "
            "WHERE id='macro-pg-preserved'"
        )).one() == before
