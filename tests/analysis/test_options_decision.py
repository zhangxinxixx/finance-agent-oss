from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.analysis.options.decision import SCHEMA_VERSION, build_options_decision
from apps.features.options.pnt import PNT_ACTIVITY_METHOD


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/options/decision_rows_2026-07-15.json"


def _rows() -> dict[str, list[dict]]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _snapshot(*, trade_date: str = "2026-07-15", gamma_zero: float | None = 4144.7, net_gex: float = -123.0) -> dict:
    return {
        "trade_date": trade_date,
        "data_source": {"product": "OG", "status": "FINAL", "expiries": ["AUG26", "SEP26"]},
        "parameters": {
            "report_p0": 4052.0,
            "report_p0_source": "CME settlement",
            "model_f": {"AUG26": 4141.0, "SEP26": 4148.0},
        },
        "gex": {
            "by_expiry": {
                "AUG26": {"summary": {"net_gex": net_gex / 2}},
                "SEP26": {"summary": {"net_gex": net_gex / 2}},
            },
            "netgex_aggregate": {
                "net_gex": net_gex,
                "gamma_zero": {"price": gamma_zero, "method": "interpolated"},
                "price_grid": [4100, 4125, 4150, 4175],
                "net_gex_values": [-20, -10, 10, 20],
            }
        },
        "support_resistance": {
            "support": [{"strike": 4000, "wall_score": 8.0}],
            "resistance": [{"strike": 4200, "wall_score": 7.5}],
        },
        "wall_scores": [
            {
                "strike": 4050,
                "expiry": "AUG26",
                "wall_type": "pin",
                "dominant_side": "Put",
                "oi": 2200,
                "gex": 90.0,
                "net_gex": -10.0,
                "wall_score": 0.75,
            },
            {
                "strike": 4000,
                "expiry": "AUG26",
                "wall_type": "active",
                "dominant_side": "Put",
                "oi": 5200,
                "gex": 200.0,
                "net_gex": -120.0,
                "wall_score": 0.9,
            },
            {
                "strike": 3900,
                "expiry": "AUG26",
                "wall_type": "active",
                "dominant_side": "Put",
                "oi": 2800,
                "gex": 70.0,
                "net_gex": -45.0,
                "wall_score": 0.6,
            },
            {
                "strike": 4200,
                "expiry": "AUG26",
                "wall_type": "turnover",
                "dominant_side": "Call",
                "oi": 4000,
                "gex": 110.0,
                "net_gex": 35.0,
                "wall_score": 0.7,
            },
        ],
        "intent": {
            "type": "I1_defensive",
            "score": 0.55,
            "confidence": 0.55,
            "evidence": ["put protection remains active"],
        },
        "audit": {
            "intent_audit": {
                "wording": "I1 防守型",
                "defense_score": 0.55,
                "rebalance_score": 0.41,
                "trap_score": 0.20,
                "trend_score": 0.35,
            }
        },
        "source_trace": [{"name": "CME", "source_ref": "cme://bulletin", "file": "storage/raw/cme.pdf"}],
    }


def test_decision_builds_cross_month_oi_roll_and_negative_gamma() -> None:
    rows = _rows()
    rows["2026-07-15"][0]["pnt_volume"] = 150
    rows["2026-07-15"][0]["total_volume"] = 180
    result = build_options_decision(
        _snapshot(),
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        previous_snapshot=_snapshot(trade_date="2026-07-14", gamma_zero=4146.9, net_gex=-100.0),
        history_rows_by_date=rows,
        live_price_context={
            "price": 4130.0,
            "gc_equivalent_price": 4130.0,
            "timestamp": "2026-07-15T12:00:00Z",
            "source": "canonical",
            "coordinate_space": "GC futures",
            "basis_status": "validated",
        },
        lookback_days=5,
    )

    assert result["schema_version"] == SCHEMA_VERSION
    assert result["status"] == "available"
    assert result["meta"] == {
        "current_trade_date": "2026-07-15",
        "previous_trade_date": "2026-07-14",
        "product": "OG",
        "generated_at": None,
        "lookback_days": 5,
        "comparison_status": "available",
    }
    assert result["oi_summary"]["total"] == {
        "current": 328499.0,
        "previous": 327456.0,
        "delta": 1043.0,
        "pct_change": 1043.0 / 327456.0 * 100,
    }
    aug, sep = result["oi_by_expiry"]
    assert aug["expiry"] == "AUG26" and aug["total"]["current"] == 215236.0 and aug["total"]["delta"] == -254.0
    assert sep["expiry"] == "SEP26" and sep["total"]["current"] == 113263.0 and sep["total"]["delta"] == 1297.0
    roll = result["roll_summary"]["items"][0]
    assert {"near_month_outflow", "far_month_inflow", "put_dominant_roll"} <= set(roll["labels"])
    assert result["gamma_summary"]["regime"] == "negative_gamma"
    assert result["gamma_summary"]["flip_band"] == {"lower": 4132.2, "upper": 4157.2, "step": 25.0}
    assert result["intraday_strategy"]["status"] == "available"
    assert result["intraday_strategy"]["long_setup"]["triggers"]
    assert result["intraday_strategy"]["short_setup"]["invalidation"]
    assert result["swing_strategy"]["status"] == "available"
    assert result["gamma_changes"]["gamma_zero_change_1d"] == 4144.7 - 4146.9
    assert result["gamma_changes"]["net_gex_change_1d"] == -23.0
    assert result["large_oi_levels"]
    assert result["nearby_large_oi_levels"]
    assert all(abs(item["distance_pct"]) <= 6.0 for item in result["nearby_large_oi_levels"])
    assert [item["total_oi"] for item in result["large_oi_levels"]] == sorted(
        (item["total_oi"] for item in result["large_oi_levels"]), reverse=True
    )
    assert {"expiry", "strike", "call_oi", "put_oi", "total_oi", "total_oi_change", "volume"} <= set(
        result["large_oi_levels"][0]
    )
    assert result["pnt_summary"]["status"] == "partial"
    assert result["pnt_summary"]["totals"]["total"] is None
    assert result["pnt_summary"]["pnt_totals"]["total"] == 150.0
    assert result["pnt_summary"]["block_totals"]["total"] is None
    assert result["pnt_summary"]["block_coverage_status"] == "not_verified"
    assert result["data_quality"]["position_reference_source"] == "report_p0"
    assert result["data_quality"]["position_reference_price"] == 4052.0
    assert result["data_quality"]["warnings"]
    assert any(item["volume"] >= 180.0 for item in result["large_oi_levels"])
    assert result["intent_summary"]["type"] == "I1_defensive"
    assert result["structure_summary"]["state"] == "negative_gamma_defensive"
    assert result["structure_summary"]["repair_detected"] is False
    assert {path["path_id"] for path in result["scenario_paths"]} == {
        "base_repair_range",
        "bullish_acceptance",
        "bearish_breakdown",
    }
    roles = {level["role"] for level in result["key_levels"]}
    assert {
        "primary_support",
        "primary_resistance",
        "magnet_pin",
        "volatility_hub",
        "gamma_flip",
        "tail_protection",
    } <= roles
    assert all(level["evidence"] and level["invalidation"] for level in result["key_levels"])
    assert result["source_refs"][-1]["source_ref"].startswith("/api/options/decision")


def test_pnt_summary_counts_block_once_and_ranks_by_pnt() -> None:
    rows = [
        {"expiry": "JAN27", "strike": 4000, "option_type": "CALL", "pnt_volume": 470, "block_volume": 470},
        {"expiry": "FEB27", "strike": 4200, "option_type": "PUT", "pnt_volume": 1620, "block_volume": 1620},
    ]
    summary = build_options_decision({"trade_date": "2026-12-10"}, current_rows=rows)["pnt_summary"]
    assert summary["activity_method"] == "cme_pnt_includes_block.v1"
    assert summary["status"] == "available"
    assert summary["totals"] == summary["pnt_totals"] == {"call": 470, "put": 1620, "total": 2090}
    assert summary["block_totals"] == {"call": 470, "put": 1620, "total": 2090}
    jan = summary["top_activity"][1]
    assert jan["strike"] == 4000 and jan["pnt"] == jan["block"] == jan["total_activity"] == 470

    # 800 ranks above 470 even though the old additive measure put it below 940.
    rows[1]["pnt_volume"] = 800
    rows[1]["block_volume"] = 0
    summary = build_options_decision({"trade_date": "2026-12-10"}, current_rows=rows)["pnt_summary"]
    assert [row["strike"] for row in summary["top_activity"]] == [4200, 4000]


def test_pnt_summary_retains_block_only_and_explicit_zero() -> None:
    rows = [
        {"expiry": "JAN27", "strike": 4000, "option_type": "CALL", "block_volume": 470},
        {"expiry": "JAN27", "strike": 4200, "option_type": "PUT", "pnt_volume": 0},
    ]
    summary = build_options_decision({"trade_date": "2026-12-10"}, current_rows=rows)["pnt_summary"]
    assert summary["status"] == "partial"
    assert summary["totals"] == {"call": None, "put": 0, "total": None}
    assert summary["pnt_totals"] == {"call": None, "put": 0, "total": 0}
    assert summary["block_totals"] == {"call": 470, "put": None, "total": 470}
    assert summary["block_coverage_status"] == "partial"
    assert summary["top_activity"] == []
    assert summary["block_only_activity"][0]["block"] == 470
    assert summary["block_only_activity"][0]["total_activity"] is None


def test_decision_preserves_snapshot_generated_at() -> None:
    rows = _rows()
    snapshot = _snapshot()
    snapshot["generated_at"] = "2026-07-15T18:30:00+08:00"

    result = build_options_decision(
        snapshot,
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
    )

    assert result["meta"]["generated_at"] == snapshot["generated_at"]


def test_decision_does_not_compare_unproven_gamma_or_missing_wall_scores() -> None:
    rows = _rows()
    previous = _snapshot(net_gex=-100.0)
    result = build_options_decision(_snapshot(), current_rows=rows["2026-07-15"],
                                    previous_rows=rows["2026-07-14"], previous_snapshot=previous)
    assert result["gamma_changes"]["status"] == "unavailable"
    assert result["wall_changes"]["items"] == []

    previous["trade_date"] = "2026-07-14"
    previous["gex"]["netgex_aggregate"]["net_gex"] = None
    del previous["wall_scores"]
    result = build_options_decision(_snapshot(), current_rows=rows["2026-07-15"],
                                    previous_rows=rows["2026-07-14"], previous_snapshot=previous)
    assert result["gamma_changes"]["status"] == "unavailable"
    assert result["gamma_changes"]["net_gex_change_1d"] is None
    assert result["wall_changes"] == {"status": "unavailable", "reason": "wall_scores_unavailable", "items": []}


def test_wall_score_comparison_requires_the_same_pnt_method() -> None:
    rows = _rows()
    snapshot = {**_snapshot(), "pnt_activity_method": PNT_ACTIVITY_METHOD}
    previous = _snapshot(trade_date="2026-07-14", net_gex=-100)
    inputs = dict(current_rows=rows["2026-07-15"], previous_rows=rows["2026-07-14"], previous_snapshot=previous)
    decision = build_options_decision(snapshot, **inputs)
    assert decision["wall_changes"] == {"status": "unavailable", "reason": "wall_scoring_method_changed", "items": []}
    assert decision["gamma_changes"]["net_gex_change_1d"] == -23
    previous["pnt_activity_method"] = PNT_ACTIVITY_METHOD
    assert build_options_decision(snapshot, **inputs)["wall_changes"]["items"][0]["trend"] == "stable"


def test_flip_zone_strategy_does_not_claim_positive_gamma() -> None:
    rows = _rows()
    result = build_options_decision(
        _snapshot(),
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
        live_price_context={
            "price": 4144.7,
            "gc_equivalent_price": 4144.7,
            "timestamp": "2026-07-15T12:00:00Z",
            "status": "fresh",
            "coverage_status": "complete",
            "coordinate_space": "GC futures",
            "basis_status": "validated",
        },
    )

    assert result["gamma_summary"]["regime"] == "flip_zone"
    assert result["intraday_strategy"]["bias"] == "flip_watch"
    assert "gamma-flip regime" in result["intraday_strategy"]["summary"]
    assert "positive-gamma" not in result["intraday_strategy"]["summary"]


def test_decision_degrades_without_previous_live_gamma_or_history() -> None:
    rows = _rows()
    result = build_options_decision(
        _snapshot(gamma_zero=None),
        current_rows=rows["2026-07-15"],
        previous_rows=None,
        history_rows_by_date={
            "2026-07-15": rows["2026-07-15"],
            "2026-07-14": rows["2026-07-14"],
        },
    )

    assert result["status"] == "partial"
    assert result["oi_summary"]["comparison_status"] == "unavailable"
    assert result["oi_summary"]["total"]["previous"] is None
    assert result["oi_summary"]["put"]["delta"] is None
    assert result["gamma_summary"]["regime"] == "unavailable"
    assert result["intraday_strategy"]["status"] == "unavailable"
    assert result["swing_strategy"] == {
        "status": "unavailable",
        "reason": "insufficient_history",
        "sample_count": 2,
        "required_sample_count": 3,
    }
    assert all(item["total_oi_change"] is None for item in result["large_oi_levels"])
    assert result["scenario_paths"] == []


def test_decision_does_not_use_snapshot_live_price_as_canonical_live_context() -> None:
    rows = _rows()
    snapshot = _snapshot()
    snapshot["parameters"]["live_p0"] = 4130.0
    snapshot["parameters"]["live_p0_source"] = "stale_snapshot"

    result = build_options_decision(
        snapshot,
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
    )

    assert result["price_context"]["live_p0"] is None
    assert result["gamma_summary"]["regime"] == "unavailable"
    assert result["intraday_strategy"]["status"] == "unavailable"
    assert len(result["scenario_paths"]) == 3
    assert result["large_oi_levels"][0]["distance_pct"] is not None


def test_decision_disables_intraday_for_stale_live_price_and_reclassifies_fresh_levels() -> None:
    rows = _rows()
    stale = build_options_decision(
        _snapshot(),
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
        live_price_context={
            "price": 4210.0,
            "gc_equivalent_price": 4210.0,
            "timestamp": "2026-07-15T10:00:00Z",
            "status": "stale",
            "freshness_seconds": 7200,
            "coverage_status": "complete",
            "coordinate_space": "GC futures",
            "basis_status": "validated",
        },
    )
    fresh = build_options_decision(
        _snapshot(),
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
        live_price_context={
            "price": 4210.0,
            "gc_equivalent_price": 4210.0,
            "timestamp": "2026-07-15T12:00:00Z",
            "status": "fresh",
            "freshness_seconds": 30,
            "coverage_status": "complete",
            "coordinate_space": "GC futures",
            "basis_status": "validated",
        },
    )

    assert stale["price_context"]["live_price_status"] == "stale"
    assert stale["intraday_strategy"]["status"] == "unavailable"
    resistance = next(level for level in fresh["key_levels"] if level["structural_role_at_report"] == "primary_resistance")
    assert resistance["current_relation"] == "below_price"
    assert resistance["dynamic_role"] == "retest_support_candidate"


def test_unvalidated_spot_price_cannot_drive_gc_regime_or_intraday_levels() -> None:
    rows = _rows()
    result = build_options_decision(
        _snapshot(),
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
        live_price_context={
            "price": 4210.0,
            "gc_equivalent_price": 4300.0,
            "timestamp": "2026-07-15T12:00:00Z",
            "status": "fresh",
            "coverage_status": "complete",
            "coordinate_space": "XAUUSD spot",
            "basis_status": "unvalidated",
        },
    )

    assert result["price_context"]["live_p0"] == 4210.0
    assert result["price_context"]["live_coordinate_space"] == "XAUUSD spot"
    assert result["price_context"]["gc_equivalent_p0"] is None
    assert result["price_context"]["basis_status"] == "unvalidated"
    assert result["gamma_summary"]["regime"] == "unavailable"
    assert result["gamma_summary"]["live_price"] is None
    assert result["intraday_strategy"]["status"] == "unavailable"
    assert "basis" in result["intraday_strategy"]["reason"]
    assert result["structure_summary"]["reference_price"] == 4052.0
    assert result["structure_summary"]["reference_coordinate_space"] == "GC futures"
    assert result["structure_summary"]["execution_scope"] == "gc_report_only"
    assert all(path["coordinate_space"] == "GC futures" for path in result["scenario_paths"])
    assert all(path["execution_scope"] == "gc_report_only" for path in result["scenario_paths"])

    snapshot_without_report_anchor = _snapshot()
    snapshot_without_report_anchor["parameters"].pop("report_p0")
    snapshot_without_report_anchor["parameters"].pop("report_p0_source")
    missing_anchor = build_options_decision(
        snapshot_without_report_anchor,
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
        live_price_context={
            "price": 4210.0,
            "gc_equivalent_price": 4300.0,
            "timestamp": "2026-07-15T12:00:00Z",
            "status": "fresh",
            "coverage_status": "complete",
            "coordinate_space": "XAUUSD spot",
            "basis_status": "unvalidated",
        },
    )
    assert missing_anchor["structure_summary"]["reference_price"] is None
    assert missing_anchor["structure_summary"]["gamma_zero_relation"] == "unavailable"


def test_intent_wording_follows_i4_type_instead_of_stale_i2_audit_text() -> None:
    rows = _rows()
    snapshot = _snapshot()
    snapshot["intent"] = {
        "type": "I4_trend_launch",
        "score": 0.5488,
        "confidence": 0.5488,
        "evidence": ["call_oi leads put_oi", "call_change leads put_change"],
    }
    snapshot["audit"]["intent_audit"].update(
        {
            "intent_label": "I4_trend_launch",
            "intent_confidence": 0.5488,
            "defense_score": 0.3375,
            "rebalance_score": 0.4854,
            "trap_score": 0.3333,
            "trend_score": 0.5488,
            "wording": "I2 结构化再平衡，偏防守，置信度中低",
        }
    )
    result = build_options_decision(
        snapshot,
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
    )

    intent = result["intent_summary"]
    assert intent["type"] == "I4_trend_launch"
    assert intent["score"] == 0.5488
    assert intent["wording"].startswith("I4 趋势启动")
    assert "I2" not in intent["wording"]
    assert "尚未构成趋势确认" in intent["wording"]


def test_report_only_positive_structure_is_not_a_confirmed_live_trend() -> None:
    rows = _rows()
    snapshot = _snapshot(gamma_zero=4140.0, net_gex=123.0)
    snapshot["parameters"]["report_p0"] = 4200.0
    result = build_options_decision(
        snapshot,
        current_rows=rows["2026-07-15"],
        previous_rows=rows["2026-07-14"],
        history_rows_by_date=rows,
        live_price_context={
            "price": 4210.0,
            "gc_equivalent_price": 4300.0,
            "timestamp": "2026-07-15T12:00:00Z",
            "status": "fresh",
            "coverage_status": "complete",
            "coordinate_space": "XAUUSD spot",
            "basis_status": "unvalidated",
        },
    )

    assert result["structure_summary"]["state"] == "gc_report_trend"
    assert result["structure_summary"]["label"] == "GC报告正 Gamma 结构"
    assert result["structure_summary"]["trend_confirmed"] is False
    bullish = next(path for path in result["scenario_paths"] if path["path_id"] == "bullish_acceptance")
    assert bullish["status"] == "watch"
    assert bullish["execution_scope"] == "gc_report_only"


@pytest.mark.parametrize(
    ("second_summary", "expected_net"),
    [(None, None), ({"net_gex": None}, None), ({"net_gex": 0}, 5.0), ({"net_gex": -5}, 0.0)],
)
def test_decision_net_gex_requires_all_selected_expiries(second_summary, expected_net) -> None:
    snapshot = _snapshot(gamma_zero=4140.0)
    snapshot["parameters"]["report_p0"] = 4200.0
    snapshot["data_source"]["expiry_selection"] = {"selected_expiries": ["AUG26", "SEP26"]}
    del snapshot["gex"]["netgex_aggregate"]["net_gex"]
    by_expiry = {"AUG26": {"summary": {"net_gex": 5}}, "OCT26": {"summary": {"net_gex": None}}}
    if second_summary is not None:
        by_expiry["SEP26"] = {"summary": second_summary}
    snapshot["gex"]["by_expiry"] = by_expiry
    before = json.dumps(snapshot)

    rows = _rows()
    result = build_options_decision(
        snapshot, current_rows=rows["2026-07-15"], previous_rows=rows["2026-07-14"],
        previous_snapshot=_snapshot(trade_date="2026-07-14", net_gex=-2.0),
    )

    assert result["gamma_summary"]["net_gex"] == expected_net
    assert result["gamma_changes"]["net_gex_change_1d"] == (None if expected_net is None else expected_net + 2)
    assert result["structure_summary"]["state"] == ("unavailable" if expected_net is None else "gc_report_trend")
    assert json.dumps(snapshot) == before


def test_decision_preserves_explicitly_unavailable_net_gex() -> None:
    snapshot = _snapshot()
    snapshot["gex"]["netgex_aggregate"]["net_gex"] = None
    snapshot["audit"]["gex_audit"] = {"net_gex": 10}

    result = build_options_decision(snapshot, current_rows=_rows()["2026-07-15"])

    assert result["gamma_summary"]["net_gex"] is None
    assert result["gamma_summary"]["gamma_zero"] is None
    assert result["gamma_profile"]["net_gex_values"] == []


def test_decision_rank_ties_are_stable_and_reproduce_a_prior_cutoff() -> None:
    strikes = list(range(4000, 4220, 10))
    snapshot = _snapshot()
    snapshot["wall_scores"] = [
        dict(expiry="AUG26", strike=strike, side="CALL", wall_score=.9 if strike == strikes[-1] else .5)
        for strike in strikes
    ]
    previous_snapshot = {**snapshot, "trade_date": "2026-07-14", "wall_scores": [
        {**row, "wall_score": .5} for row in reversed(snapshot["wall_scores"])
    ]}
    current = [
        dict(expiry="AUG26", strike=strike, option_type="CALL", open_interest=2, trade_date="2026-07-15")
        for strike in strikes
    ]
    previous = [{**row, "open_interest": 1, "trade_date": "2026-07-14"} for row in reversed(current)]

    result = build_options_decision(
        snapshot, current_rows=list(reversed(current)), previous_rows=previous, previous_snapshot=previous_snapshot,
    )
    assert [row["strike"] for row in result["oi_change_rankings"]["largest_increases"]] == strikes[:10]
    assert [row["strike"] for row in result["oi_change_rankings"]["largest_decreases"]] == strikes[:10]
    assert [row["strike"] for row in result["wall_changes"]["items"]] == [strikes[-1], *strikes[:19]]

    prior = {"wall_changes": {"items": [snapshot["wall_scores"][-2]]},
             "oi_change_rankings": {"largest_increases": [current[-1]]}}
    replay = build_options_decision(
        snapshot, current_rows=current, previous_rows=previous, previous_snapshot=previous_snapshot,
        prior_rankings=prior,
    )
    assert [row["strike"] for row in replay["oi_change_rankings"]["largest_increases"]] == [
        strikes[-1], *strikes[:9],
    ]
    assert [row["strike"] for row in replay["wall_changes"]["items"]] == [
        strikes[-1], strikes[-2], *strikes[:18],
    ]
    assert replay["wall_changes"]["items"][1]["wall_score_change_1d"] == 0
