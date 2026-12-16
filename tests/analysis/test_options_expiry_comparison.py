from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from apps.analysis.options.decision import build_options_decision, without_aggregate_gamma
from apps.analysis.options.expiry_comparison import GEX_FIELDS, build_expiry_comparison
from apps.features.options.black76 import OptionExposure
from apps.features.options.semantics import build_gex_semantics


def _edition(day, phase, months, *, net=100.0, vol=0.2, strikes=(3300, 4200, 5400)):
    snapshot = {
        "snapshot_id": f"frozen:{day}:{phase}", "trade_date": day,
        "data_source": {"product": "OG", "status": phase, "expiries": list(months)},
        "gex_semantics": build_gex_semantics(selected_expiries=months, used_settlement_implied_gamma=True,
                                            proxy_row_count=0, black76_row_count=6),
        "gex": {"by_expiry": {}, "netgex_aggregate": {"net_gex": net * len(months)}},
        "audit": {"black76_audit": {}, "data_audit": {"model_gex_coverage_by_expiry": dict.fromkeys(months, True)},
                  "gex_audit": {"gex_definition": "Gamma × OI × contract_multiplier × F^2 × 0.01",
                                "gex_scope": "main_analysis_range"}},
    }
    legs = []
    for expiry in months:
        snapshot["gex"]["by_expiry"][expiry] = {
            "summary": {"net_gex": net},
            "iv_skew": {"atm_iv": vol, "put_25d_iv": vol + .01, "call_25d_iv": vol, "skew_25d": .01,
                        "put_10d_iv": vol + .02, "call_10d_iv": vol, "tail_skew_10d": .02},
        }
        snapshot["audit"]["black76_audit"][expiry] = {
            "expiry_date": "2026-08-26" if expiry == "SEP26" else "2026-09-25",
            "expiry_source": "pg64_expiration_calendar", "F_source": "pg62_futures_settlement",
            "F": 4200.0, "T": 0.2, "discount_rate": 0.0, "iv_source": "settlement-implied Black-76 IV",
            "iv_selection": "model_delta_nearest_target_abs_delta",
        }
        legs.extend(OptionExposure(strike, side, vol, .1, 100.0, 0.0, 0.0, 0.0, "black76", [], expiry=expiry)
                    for strike in strikes for side in ("CALL", "PUT"))
    return snapshot, SimpleNamespace(expiries=months, exposures=legs, normalized_rows=legs,
                                     feature_version="cme_options_analysis.nearest_two.v1",
                                     time_to_expiry=dict.fromkeys(months, 0.2),
                                     analysis_strike_min=3200, analysis_strike_max=5600)


def _compare(current, previous, *, day="2026-07-14"):
    return build_expiry_comparison(*current, previous_trade_date=day,
                                  previous_snapshot=previous[0], previous_structure=previous[1])


def test_compares_frozen_values_preserving_zero_units_phases_and_inputs():
    current = _edition("2026-07-15", "FINAL", ("SEP26", "OCT26"), net=0.0, vol=.22123456)
    previous = _edition("2026-07-14", "PRELIM", ("SEP26", "OCT26"), vol=.20123456)
    for snapshot, _ in (current, previous):
        for expiry in ("SEP26", "OCT26"):
            iv = snapshot["gex"]["by_expiry"][expiry]["iv_skew"]
            iv.update(put_25d_iv=iv["call_25d_iv"], skew_25d=0.0)
    before = deepcopy((current, previous))
    result = _compare(current, previous)
    assert result == {"status": "available", "previous_trade_date": "2026-07-14",
                      "previous_snapshot_id": previous[0]["snapshot_id"], "previous_phase": "PRELIMINARY",
                      "current_phase": "FINAL", "items": [
                          {"expiry": expiry, "net_gex_current": 0.0, "net_gex_previous": 100.0,
                           "net_gex_change": -100.0,
                           "atm_iv_change_pp": 2.0, "put_25d_change_pp": 2.0, "call_25d_change_pp": 2.0,
                           "skew_25d_change_pp": 0.0, "put_10d_change_pp": 2.0, "call_10d_change_pp": 2.0,
                           "skew_10d_change_pp": 0.0,
                           "previous_iv": previous[0]["gex"]["by_expiry"][expiry]["iv_skew"]}
                          for expiry in ("SEP26", "OCT26")
                      ]}
    assert (current, previous) == before


def test_roll_only_compares_shared_month_and_does_not_extrapolate_missing_wings():
    current = _edition("2026-07-15", "FINAL", ("SEP26", "OCT26"), net=0, strikes=(4200,))
    previous = _edition("2026-07-14", "FINAL", ("AUG26", "SEP26"), net=0)
    result = _compare(current, previous)
    assert result["status"] == "partial"
    assert result["reason"] == "selected_expiry_window_changed"
    assert [item["expiry"] for item in result["items"]] == ["SEP26"]
    item = result["items"][0]
    assert item["net_gex_change"] == item["atm_iv_change_pp"] == 0
    assert item["put_10d_change_pp"] is item["call_25d_change_pp"] is item["skew_25d_change_pp"] is None
    assert item["previous_iv"] == {
        "atm_iv": .20, "put_25d_iv": None, "call_25d_iv": None, "skew_25d": None,
        "put_10d_iv": None, "call_10d_iv": None, "tail_skew_10d": None,
    }


@pytest.mark.parametrize("reason", ["invalid_aggregate", "different_strike_scope", "different_gex_scope"])
def test_gex_requires_two_qualified_selected_windows_and_comparable_scope(reason):
    current = _edition("2026-07-15", "FINAL", ("SEP26", "OCT26"))
    previous = _edition("2026-07-14", "FINAL", ("SEP26", "OCT26"))
    if reason == "invalid_aggregate":
        previous[0]["audit"]["data_audit"]["model_gex_coverage_by_expiry"]["OCT26"] = False
    elif reason == "different_strike_scope":
        previous[1].analysis_strike_min = 3900
    else:
        previous[0]["gex_semantics"]["scope"] = "storage_strike_band"
    result = _compare(current, previous)
    assert result["status"] == "partial"
    assert all(item[field] is None for item in result["items"] for field in GEX_FIELDS)
    assert all(item["atm_iv_change_pp"] == 0 for item in result["items"])
    assert all(item["previous_iv"]["atm_iv"] == .20 for item in result["items"])


def _shifted_windows():
    current = _edition("2026-07-15", "PRELIMINARY", ("SEP26",), net=30)
    previous = _edition("2026-07-14", "FINAL", ("SEP26",), net=10)
    current[1].analysis_strike_max = 4800
    previous[1].analysis_strike_min = 3900
    # Only the two sides at 4200 belong to both main windows.
    for (_, structure), amounts in ((current, (120, 100, 110, 100, 199, 100)),
                                    (previous, (175, 100, 100, 120, 130, 100))):
        structure.exposures = [replace(leg, gex_1pct=value)
                               for leg, value in zip(structure.exposures, amounts, strict=True)]
    return current, previous


def test_changed_strike_range_separates_matched_legs_from_published_scope_and_keeps_iv():
    current, previous = _shifted_windows()
    result = _compare(current, previous)
    assert result["reason"] == "strike_window_changed"
    assert result["previous_strike_range"] == [3900, 5600]
    assert result["current_strike_range"] == [3200, 4800]
    row = result["items"][0]
    assert all(row[field] is None for field in GEX_FIELDS)
    assert row["matched_gex"] == {
        "common_legs": 2, "previous_excluded_legs": 2, "current_excluded_legs": 2,
        "net_gex_previous": -20, "net_gex_current": 10, "net_gex_change": 30,
    }
    filtered = without_aggregate_gamma({"expiry_comparison": result})["expiry_comparison"]
    assert "matched_gex" not in filtered["items"][0]
    assert filtered["items"][0]["atm_iv_change_pp"] == 0
    assert row["matched_gex"]["common_legs"] == 2


@pytest.mark.parametrize("problem", ["duplicate", "reconciliation", "coverage", "shape", "sign", "unit"])
def test_common_legs_cannot_bypass_window_model_or_reconciliation_gates(problem):
    current, previous = _shifted_windows()
    body, structure = previous
    legs = structure.exposures
    if problem == "duplicate":
        legs.append(legs[2])
    elif problem == "reconciliation":
        legs[2] = replace(legs[2], gex_1pct=100.01)
    elif problem == "coverage":
        body["audit"]["data_audit"]["model_gex_coverage_by_expiry"]["SEP26"] = False
    elif problem == "shape":
        legs[2] = replace(legs[2], method="proxy")
    elif problem == "unit":
        legs[2] = replace(legs[2], gex_unit="contracts")
    else:
        body["gex_semantics"]["put_contribution_sign"] = "+"
    item = _compare(current, previous)["items"][0]
    assert "matched_gex" not in item
    assert all(item[field] is None for field in GEX_FIELDS)
    assert item["atm_iv_change_pp"] == 0


@pytest.mark.parametrize("mismatch", ["product", "date", "revision", "same_revision", "pricing_method"])
def test_incomparable_edition_cannot_produce_deltas(mismatch):
    current = _edition("2026-07-15", "FINAL", ("SEP26",))
    previous = _edition("2026-07-14", "FINAL", ("SEP26",))
    if mismatch == "product":
        previous[0]["data_source"]["product"] = "OTHER"
    elif mismatch == "date":
        previous[0]["trade_date"] = "2026-07-13"
    elif mismatch == "revision":
        del previous[0]["snapshot_id"]
    elif mismatch == "same_revision":
        previous[0]["snapshot_id"] = current[0]["snapshot_id"]
    else:
        previous[0]["audit"]["black76_audit"]["SEP26"]["F_source"] = "parity_inferred"
    result = _compare(current, previous)
    assert result["status"] == "unavailable"
    assert result["items"] == []


def test_adjacent_session_allows_weekend_but_never_skips_a_missing_session():
    current = _edition("2026-07-20", "FINAL", ("SEP26",))
    previous = _edition("2026-07-17", "FINAL", ("SEP26",))
    assert _compare(current, previous, day="2026-07-17")["status"] == "available"
    older = _edition("2026-07-16", "FINAL", ("SEP26",))
    assert _compare(current, older, day="2026-07-16")["status"] == "unavailable"


@pytest.mark.parametrize(("put", "call", "explanation"), [
    (.20, .18, "偏斜上升，两侧隐波都下降，看涨降得更多"),
    (.22, .19, "偏斜上升，看跌隐波上升，看涨隐波下降"),
    (.22, .24, "偏斜下降，两侧隐波都上升，看涨升得更多"),
    (.20, .20, "偏斜下降，看跌隐波下降，看涨隐波持平"),
])
def test_skew_explanation_distinguishes_relative_moves_and_preserves_independent_iv(put, call, explanation):
    current = _edition("2026-07-15", "PRELIM", ("SEP26",))
    previous = _edition("2026-07-14", "FINAL", ("SEP26",))
    skew = current[0]["gex"]["by_expiry"]["SEP26"]["iv_skew"]
    skew.update(put_25d_iv=put, call_25d_iv=call, skew_25d=put-call, put_10d_iv=None)
    result = _compare(current, previous)
    assert result["items"][0]["skew_explanation"] == "25Δ " + explanation
    assert result["items"][0]["skew_10d_change_pp"] is None
    assert result["items"][0]["previous_iv"]["put_10d_iv"] is None
    assert result["items"][0]["previous_iv"]["tail_skew_10d"] is None
    assert without_aggregate_gamma({"expiry_comparison": result})["expiry_comparison"]["items"][0]["skew_explanation"] == "25Δ " + explanation


def test_read_suppression_withdraws_all_expiry_gex_and_preserves_iv_and_original():
    current = _edition("2026-07-15", "FINAL", ("SEP26",))
    previous = _edition("2026-07-14", "FINAL", ("SEP26",))
    comparison = _compare(current, previous)
    decision = build_options_decision(current[0], current_rows=[], expiry_comparison=comparison)
    before = deepcopy(decision)
    filtered = without_aggregate_gamma(decision)["expiry_comparison"]
    assert filtered["status"] == "partial"
    assert filtered["reason"] == "selected_expiry_gex_unavailable"
    assert all(filtered["items"][0][field] is None for field in GEX_FIELDS)
    assert filtered["items"][0]["atm_iv_change_pp"] == 0
    assert filtered["items"][0]["previous_iv"] == comparison["items"][0]["previous_iv"]
    assert decision == before
    assert "expiry_comparison" not in without_aggregate_gamma({})


def test_previous_iv_does_not_keep_items_without_comparable_metrics():
    current = _edition("2026-07-15", "FINAL", ("SEP26",))
    previous = _edition("2026-07-14", "FINAL", ("SEP26",))
    current[0]["gex"]["by_expiry"]["SEP26"]["iv_skew"] = {}

    gex_only = _compare(current, previous)
    assert gex_only["status"] == "partial"
    assert gex_only["items"][0]["net_gex_change"] == 0
    assert all(value is None for value in gex_only["items"][0]["previous_iv"].values())
    assert without_aggregate_gamma({"expiry_comparison": gex_only})["expiry_comparison"]["items"] == []

    current[0]["audit"]["data_audit"]["model_gex_coverage_by_expiry"]["SEP26"] = False
    unavailable = _compare(current, previous)
    assert unavailable["status"] == "unavailable"
    assert unavailable["reason"] == "metric_coverage_unavailable"
    assert unavailable["items"] == []
