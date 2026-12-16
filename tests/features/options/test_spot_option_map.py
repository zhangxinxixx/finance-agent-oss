from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D, localcontext

import pytest

from apps.analysis.options.decision import build_options_decision
from apps.features.options.spot_option_map import build_spot_option_price_map


QUOTE = datetime(2026, 7, 15, 17, 30, tzinfo=UTC)
CUTOFF = QUOTE + timedelta(minutes=10)


def candle(seconds=0, close="4061.15"):
    at = QUOTE + timedelta(seconds=seconds)
    return {"open_time": at - timedelta(minutes=5), "close_at": at, "close": close}


def decision(edition="PRELIM"):
    return {
        "status": "partial",
        "meta": {
            "current_trade_date": "2026-07-15",
            "oi_as_of_date": "2026-07-14",
            "underlying_gc_contract": "GCQ26",
            "option_expiry": "AUG26",
        },
        "data_quality": {"cme_status": edition},
        "price_context": {
            "report_p0": "4072.45",
            "report_p0_timestamp": QUOTE.isoformat(),
            "report_p0_source": "CME settlement",
            "live_p0": "9999",
        },
        "large_oi_levels": [
            {"strike": "4100", "expiry": "AUG26", "call_oi": 55, "put_oi": 28, "total_oi_change": -3, "volume": 13}
        ],
        "pnt_summary": {"top_activity": [
            {"strike": 4100, "expiry": "AUG26", "option_type": "CALL", "pnt": 4},
            {"strike": 4100, "expiry": "AUG26", "option_type": "PUT", "pnt": 0, "block": 3},
        ]},
        "key_levels": [
            {"strike": "4100", "role": "call_wall", "expiry_scope": "AUG26"},
            {"strike": "4050", "role": "put_wall", "expiry_scope": "AUG26"},
            {"strike": "4090", "role": "magnet_pin", "expiry_scope": "AUG26"},
            {"band": {"lower": 4080, "upper": 4085}, "role": "gamma_flip", "expiry_scope": "aggregate"},
        ],
        "gamma_summary": {"gamma_zero": "4082.5", "method": "interpolated"},
        "oi_summary": {"call": {"delta": -1}, "put": {"delta": -2}, "total": {"delta": -3}},
    }


def test_closest_closed_bar_maps_three_separate_layers_and_preserves_inputs():
    original = decision()
    bars = [candle(300, "4100"), candle(-300, "4000"), candle(), candle(900, "4200")]
    before = deepcopy((original, bars))
    result = build_spot_option_price_map(original, bars, CUTOFF)
    assert (original, bars) == before
    assert result["edition"] == "PRELIMINARY"
    assert result["bulletin_trade_date"] == "2026-07-15"
    assert result["oi_as_of_date"] == "2026-07-14"
    assert result["option_expiry"] == "AUG26" and result["underlying_gc_contract"] == "GCQ26"
    assert result["gc_quote_at"] == result["spot_quote_at"] == QUOTE
    assert result["sync_basis"]["status"] == "mapped"
    assert result["sync_basis"]["basis_usd"] == D("11.30")
    rows = result["observed_strikes"]
    assert [(r["strike"], r["epistemic_layer"], r["coordinate_space"]) for r in rows] == [
        (D(4100), "OBSERVED", "GC_futures"),
        (D(4050), "OBSERVED", "GC_futures"),
    ]
    assert [rows[0][k] for k in ("call_oi", "put_oi", "delta_oi", "volume", "pnt")] == [55, 28, -3, 13, {"CALL": 4}]
    assert rows[1]["delta_oi"] is None and rows[1]["call_oi"] is None
    zones = {z["role"]: z for z in result["calculated_spot_zones"]}
    assert set(zones) == {"call_wall", "put_wall", "oi_concentration"}
    assert {z["epistemic_layer"] for z in zones.values()} == {"CALCULATED"}
    assert {z["coordinate_space"] for z in zones.values()} == {"XAUUSD_spot"}
    assert zones["call_wall"]["mapped_spot_price"] == D("4088.70")
    assert zones["call_wall"]["mapped_spot_band"] == [D("4086.70"), D("4090.70")]
    assert zones["put_wall"]["mapped_spot_price"] == D("4038.70")
    estimated = result["estimated_gamma"]
    assert estimated["epistemic_layer"] == "ESTIMATED" and estimated["dealer_position_unknown"] is True
    assert estimated["assumption_note"] and estimated["method"] == "interpolated"
    assert estimated["gamma_flip_gc_proxy"] == D("4082.5") and estimated["gamma_flip_spot_proxy"] == D("4071.20")
    assert estimated["pin_zone"] == [{"strike": D(4090), "expiry": "AUG26", "coordinate_space": "GC_futures"}]


@pytest.mark.parametrize(
    ("patch", "bars", "as_of", "reason"),
    [
        ({}, [candle(301)], CUTOFF, "no_synchronized_spot_bar"),
        ({}, [candle(300)], QUOTE, "no_synchronized_spot_bar"),
        ({}, [], CUTOFF, "no_synchronized_spot_bar"),
        ({}, [candle(0, "NaN")], CUTOFF, "no_synchronized_spot_bar"),
        ({"report_p0": None}, [candle()], CUTOFF, "missing_gc_price"),
        (
            {"report_p0": None, "model_f": {"AUG26": {"f_value": 4100, "f_source": "parity_inferred"}}},
            [candle()],
            CUTOFF,
            "missing_gc_price",
        ),
        ({"report_p0_source": "near_expiry_parity_fallback"}, [candle()], CUTOFF, "gc_price_is_model_estimate"),
        ({"report_p0_timestamp": None}, [candle()], CUTOFF, "missing_gc_quote_at"),
        ({"report_p0_timestamp": "2026-07-15T17:30"}, [candle()], CUTOFF, "missing_gc_quote_at"),
        ({}, [candle(-300)], QUOTE - timedelta(seconds=1), "future_gc_quote"),
    ],
)
def test_missing_or_unsynchronized_quote_only_leaves_gc_evidence(patch, bars, as_of, reason):
    data = decision()
    data["price_context"].update(patch)
    result = build_spot_option_price_map(data, bars, as_of)
    assert result["coordinate_space"] == "GC_futures"
    assert result["sync_basis"]["status"] == "unmapped"
    assert result["sync_basis"]["reason_code"] == reason
    assert result["sync_basis"]["basis_usd"] is None and result["spot_quote_at"] is None
    assert result["calculated_spot_zones"] == []
    assert result["observed_strikes"][0]["call_oi"] == 55
    assert result["estimated_gamma"]["gamma_flip_gc_proxy"] == D("4082.5")
    assert result["estimated_gamma"]["gamma_flip_spot_proxy"] is None


def test_unavailable_and_unknown_bulletin():
    result = build_spot_option_price_map(None, [candle()], CUTOFF)
    assert result["edition"] == "NONE" and result["observed_strikes"] == []
    assert result["sync_basis"]["reason_code"] == "options_decision_unavailable"
    data = decision()
    data["status"] = "unavailable"
    failed = build_spot_option_price_map(data, [candle()], CUTOFF)
    assert failed["sync_basis"]["basis_usd"] is None
    assert failed["calculated_spot_zones"] == []
    assert failed["observed_strikes"]


def test_boundary_tie_prefers_earlier_close_and_excludes_late_revision():
    bars = [candle(300, "4060"), candle(-300, "4050"), {**candle(), "available_at": CUTOFF + timedelta(seconds=1)}]
    result = build_spot_option_price_map(decision(), bars, CUTOFF)
    assert result["spot_quote_at"] == QUOTE - timedelta(minutes=5)
    assert result["sync_basis"]["basis_usd"] == D("22.45")
    assert (
        build_spot_option_price_map(decision(), bars, CUTOFF, max_sync_skew_seconds=299)["calculated_spot_zones"] == []
    )


def test_decimal_math_is_independent_of_callers_context():
    data = decision(["FINAL"])
    data["price_context"]["report_p0"] = "4072.123456789012345678901234567890123456789012345"
    bars = [candle(0, "4061.123456789012345678901234567890123456789012340")]
    with localcontext(prec=8):
        result = build_spot_option_price_map(data, bars, CUTOFF, zone_half_width_usd=D("0.25"))
    assert result["sync_basis"]["basis_usd"] == D("11.000000000000000000000000000000000000000000005")
    assert result["calculated_spot_zones"][0]["mapped_spot_band"][0] == D(
        "4088.749999999999999999999999999999999999999999995"
    )
    assert result["edition"] == "FINAL"


def test_prelim_to_final_revision_is_same_day_only_and_does_not_change_the_previous_map():
    prelim = decision(["PRELIMINARY"])
    final = decision("FINAL")
    final["key_levels"][0]["strike"] = 4120
    final["oi_summary"]["call"]["delta"] = 4
    final["oi_summary"]["total"]["delta"] = 2
    final["large_oi_levels"][0]["total_oi_change"] = 2
    before = deepcopy((prelim, final))
    diff = build_spot_option_price_map(final, [], CUTOFF, prelim)["edition_revision_diff"]
    assert diff["from_edition"] == "PRELIMINARY" and diff["to_edition"] == "FINAL" and diff["material_change"]
    assert diff["wall_strike_shifts"] == [
        {"expiry": "AUG26", "role": "call_wall", "previous": [4100], "current": [4120]}
    ]
    assert diff["oi_delta_changes"] == {
        "call": {"previous": -1, "current": 4, "change": 5},
        "total": {"previous": -3, "current": 2, "change": 5},
    }
    assert diff["strike_oi_delta_changes"] == [
        {"expiry": "AUG26", "strike": 4100, "previous": -3, "current": 2},
        {"expiry": "AUG26", "strike": 4120, "previous": None, "current": None},
    ]
    assert (prelim, final) == before
    unchanged = build_spot_option_price_map(decision("FINAL"), [], CUTOFF, prelim)["edition_revision_diff"]
    assert unchanged["material_change"] is False
    prelim["meta"]["current_trade_date"] = "2026-07-14"
    assert build_spot_option_price_map(final, [], CUTOFF, prelim)["edition_revision_diff"] is None


def test_contract_scoped_quote_cannot_translate_other_month_or_aggregate_gamma():
    data = decision()
    data["large_oi_levels"].append({**data["large_oi_levels"][0], "expiry": "SEP26"})
    data["key_levels"].append({"role": "primary_support", "strike": 4000, "expiry_scope": "aggregate"})
    data["price_context"].update(
        report_p0=None,
        report_p0_timestamp=None,
        model_f={"AUG26": {"f_value": 4070, "f_source": "gc_settlement", "quote_at": QUOTE}},
    )
    result = build_spot_option_price_map(data, [candle()], CUTOFF)
    assert result["sync_basis"]["basis_usd"] == D("8.85")
    assert {z["expiry"] for z in result["calculated_spot_zones"]} == {"AUG26"}
    assert result["estimated_gamma"]["gamma_flip_spot_proxy"] is None
    assert "SEP26" in {row["expiry"] for row in result["observed_strikes"]}
    del data["meta"]["option_expiry"]
    data["price_context"].update(report_p0=4070, report_p0_timestamp=QUOTE)
    assert build_spot_option_price_map(data, [candle()], CUTOFF)["sync_basis"]["reason_code"] == "ambiguous_gc_expiry"


def test_consumes_real_options_decision_builder_without_filling_unknown_metadata():
    snapshot = {
        "trade_date": "2026-07-15",
        "parameters": {"report_p0": 4072.45, "report_p0_source": "CME settlement", "report_p0_timestamp": QUOTE},
        "support_resistance": {"resistance": [{"strike": 4100, "wall_score": 1}]},
    }
    row = {
        "expiry": "AUG26",
        "strike": 4100,
        "option_type": "CALL",
        "version_type": "PRELIMINARY",
        "open_interest": 50,
        "pnt_volume": 5,
        "total_volume": 15,
    }
    data = build_options_decision(snapshot, current_rows=[row], previous_rows=[{**row, "open_interest": 47}])
    result = build_spot_option_price_map(data, [candle()], CUTOFF)
    assert result["edition"] == "PRELIMINARY" and result["option_expiry"] == "AUG26"
    assert result["oi_as_of_date"] is None and result["underlying_gc_contract"] is None
    observed = result["observed_strikes"][0]
    assert (observed["call_oi"], observed["volume"], observed["delta_oi"], observed["pnt"]) == (50, 15, 3, {"CALL": 5})
    assert {z["role"] for z in result["calculated_spot_zones"]} == {"oi_concentration", "primary_resistance"}
    assert result["estimated_gamma"]["gamma_flip_gc_proxy"] is None


def test_later_final_edition_never_exposes_strikes_or_revision_before_its_cutoff():
    final = decision("FINAL")
    final["meta"]["generated_at"] = (CUTOFF + timedelta(seconds=1)).isoformat()
    early = build_spot_option_price_map(final, [candle()], CUTOFF, decision())
    assert early["sync_basis"]["reason_code"] == "decision_not_visible_at_cutoff"
    assert early["observed_strikes"] == early["calculated_spot_zones"] == []
    assert early["edition_revision_diff"] is None and early["estimated_gamma"]["gamma_flip_gc_proxy"] is None


def test_same_close_uses_latest_visible_version_and_conflicting_prices_are_unmapped():
    data = decision()
    late = {**candle(0, "4062.15"), "available_at": CUTOFF}
    for bars in ([candle(), late], [late, candle()]):
        result = build_spot_option_price_map(data, bars, CUTOFF)
        assert result["sync_basis"]["basis_usd"] == D("10.30")
    conflict = build_spot_option_price_map(data, [candle(), candle(0, "4060")], CUTOFF)
    assert conflict["sync_basis"]["reason_code"] == "conflicting_spot_bar"
    assert conflict["calculated_spot_zones"] == []


def test_side_specific_wall_requires_supporting_oi_in_decision_key_level():
    data = decision()
    data["key_levels"][0]["role"] = "primary_resistance"
    data["key_levels"][1]["role"] = "primary_support"
    result = build_spot_option_price_map(data, [candle()], CUTOFF)
    assert {z["role"]: z["zone_type"] for z in result["calculated_spot_zones"]} == {
        "oi_concentration": "oi_concentration",
        "primary_resistance": "call_wall",
        "primary_support": "structure_level",
    }


def test_edition_revision_diff_detects_one_sided_large_oi_strike_add_or_remove():
    prelim = decision("PRELIMINARY")
    prelim["large_oi_levels"].append(
        {"expiry": "AUG26", "strike": 4200, "call_oi": 2500, "put_oi": 0, "total_oi": 2500, "total_oi_change": 0}
    )
    final = decision("FINAL")
    removed = build_spot_option_price_map(final, [candle()], CUTOFF, previous_options_decision=prelim)
    diff = removed["edition_revision_diff"]
    assert diff["material_change"] is True
    assert {"expiry": "AUG26", "strike": D("4200"), "previous": D("0"), "current": None} in diff["strike_oi_delta_changes"]

    prelim_without = decision("PRELIMINARY")
    final_with = decision("FINAL")
    final_with["large_oi_levels"].append(
        {"expiry": "AUG26", "strike": 4250, "call_oi": 3000, "put_oi": 0, "total_oi": 3000, "total_oi_change": 0}
    )
    added = build_spot_option_price_map(final_with, [candle()], CUTOFF, previous_options_decision=prelim_without)
    added_diff = added["edition_revision_diff"]
    assert added_diff["material_change"] is True
    assert {"expiry": "AUG26", "strike": D("4250"), "previous": None, "current": D("0")} in added_diff["strike_oi_delta_changes"]
