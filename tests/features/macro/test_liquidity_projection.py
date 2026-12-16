from datetime import UTC, date, datetime
from decimal import Decimal

from apps.features.macro.liquidity_projection import (
    LIQUIDITY_GROUPS,
    LIQUIDITY_VIEW_VERSION,
    build_liquidity_projection,
)


def _typed_result():
    row = {
        "symbol": "SOFR",
        "date": date(2026, 10, 31),
        "value": Decimal("4.830000000000"),
        "daily_change": Decimal("0.010000000000"),
        "weekly_change": Decimal("0.020000000000"),
        "monthly_change": None,
        "unit": "%",
        "label": "SOFR",
        "direction_note": "typed note",
        "derivation_version": None,
        "previous_date": date(2026, 10, 30),
        "previous_value": Decimal("4.820000000000"),
        "weekly_anchor_date": date(2026, 10, 24),
        "weekly_anchor_value": Decimal("4.810000000000"),
        "monthly_anchor_date": None,
        "monthly_anchor_value": None,
        "components": [],
    }
    return {
        "header": {
            "result_id": "result-liquidity-001",
            "identity_hash": "a" * 64,
            "content_hash": "b" * 64,
            "schema_version": "macro_result.v1",
            "rule_version": "macro-rules.v1",
            "asset": "XAUUSD",
            "trade_date": date(2026, 10, 31),
            "analysis_cutoff": datetime(2026, 10, 31, 12, tzinfo=UTC),
            "quality_status": "pass",
            "quality_reason": None,
            "input_identity_status": "proven",
        },
        "indicators": {"SOFR": row},
        "inputs": [{
            "output_kind": "indicator", "output_key": "SOFR", "role": "current", "ordinal": 0,
            "macro_fact_id": 17, "version_sha256": "c" * 64, "value_field": "value",
            "metric_symbol": "SOFR", "source_key": "fred", "observation_date": date(2026, 10, 31),
            "reference_period": None, "previous_reference_period": None,
            "source_record_id": "SOFR:2026-10-31", "raw_artifact_id": "fred-v1",
            "source_url": "https://example.test/sofr", "retrieved_at": datetime(2026, 10, 31, 12, tzinfo=UTC),
        }],
    }


def test_projection_has_fixed_groups_and_preserves_typed_values_and_anchors():
    view = build_liquidity_projection(_typed_result())

    assert view["view_version"] == LIQUIDITY_VIEW_VERSION
    assert list(view["groups"]) == [item[0] for item in LIQUIDITY_GROUPS]
    metric = next(row for row in view["groups"]["funding"]["metrics"] if row["symbol"] == "SOFR")
    assert metric["value"] == Decimal("4.830000000000")
    assert metric["unit"] == "%"
    assert metric["date"] == date(2026, 10, 31)
    assert metric["comparison"]["weekly"] == {
        "date": date(2026, 10, 24), "value": Decimal("4.810000000000")
    }
    assert metric["source_refs"][0]["macro_fact_id"] == 17
    assert metric["interpretation"]["status"] == "unknown"
    assert "net_liquidity" not in view
    assert "strategy_permission" not in view


def test_projection_keeps_missing_symbols_visible_without_substitution():
    view = build_liquidity_projection(_typed_result())

    quantity = view["groups"]["quantity"]
    walcl = next(row for row in quantity["metrics"] if row["symbol"] == "WALCL")
    assert walcl["status"] == "unavailable"
    assert walcl["label"] == "Fed 总资产（WALCL）"
    assert walcl["unit"] == "B"
    assert walcl["value"] is None
    assert "indicator_missing" in walcl["quality"]["gaps"]
