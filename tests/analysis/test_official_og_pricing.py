"""Official PG62/PG64 inputs repair only a verified settlement, not the coverage gate."""

from datetime import datetime

from apps.analysis.options.chain_scope import selected_month_band_gap
from apps.analysis.options.official_pricing import pricing_from_settlement_metrics
from apps.analysis.options.snapshot import build_options_snapshot, snapshot_to_dict
from apps.features.options.black76 import calc_time_to_expiry, compute_exposure, compute_netgex_grid
from apps.features.options.normalize import normalize_option_rows


def _metrics():
    return {
        "sources": {"PG62": {"acquired_at": "2026-12-10T13:24:02+00:00"}},
        "months": [
            {
                "expiry": "JAN27",
                "settlement": 3801.8,
                "last_trade_at": "2026-12-28T12:30:00-06:00",
                "underlying": "GC FEB27",
            },
            {
                "expiry": "FEB27",
                "settlement": 3801.8,
                "last_trade_at": "2027-01-26T12:30:00-06:00",
                "underlying": "GC FEB27",
            },
        ],
        "controls": [
            {"expiry": "JAN27", "side": "CALL", "field": "open_interest", "diff": 0},
            {"expiry": "JAN27", "side": "PUT", "field": "open_interest", "diff": 0},
            {"expiry": "FEB27", "side": "CALL", "field": "open_interest", "diff": 0},
            {"expiry": "FEB27", "side": "PUT", "field": "open_interest", "diff": 0},
        ],
    }


def _row(**overrides):
    payload = {
        "trade_date": "2026-12-09",
        "report_date": "2026-12-09",
        "product_code": "OG",
        "expiry": "JAN27",
        "strike": 2900,
        "option_type": "CALL",
        "settlement": 902.0,
        "delta": 0.99,
        "open_interest": 20,
        "oi_change": 0,
        "total_volume": 0,
        "block_volume": 0,
        "pnt_volume": 0,
        "globex_volume": 0,
        "outcry_volume": 0,
        "exercises": 0,
        "pt_change": 0.0,
    }
    payload.update(overrides)
    return payload


def test_conflicting_open_interest_control_is_not_used():
    metrics = _metrics()
    metrics["controls"][0]["diff"] = 1
    assert pricing_from_settlement_metrics(
        metrics, selected_expiries=("JAN27", "FEB27"), trade_date="2026-12-09",
    ) is None


def test_deep_itm_call_is_unsolvable_at_parity_and_solvable_at_pg62_settlement():
    row = normalize_option_rows([_row()], strike_min=2000, strike_max=12000)[0][0]
    estimated_t = calc_time_to_expiry("2026-12-09", expiry="JAN27")[0]
    parity = compute_exposure(row, 3802.1, estimated_t)
    official = compute_exposure(row, 3801.8, estimated_t)
    assert parity.iv is None and parity.method == "proxy"
    assert official.method == "black76" and official.iv is not None

    blocked = compute_netgex_grid([row], F=3802.1, T=estimated_t, grid_min=3600, grid_max=4000, grid_step=50)
    assert blocked.gamma_zero_method == "unavailable"
    official_t = calc_time_to_expiry("2026-12-09", expiry_date=datetime(2026, 12, 28).date())[0]
    solved = compute_netgex_grid(
        [row], F=3801.8, T=official_t, grid_min=3600, grid_max=4000, grid_step=50,
        time_by_expiry={"JAN27": official_t},
    )
    assert solved.gamma_zero_method != "unavailable"
    assert solved.net_gex_values


def test_snapshot_uses_printed_expiry_without_replacing_it_by_the_delivery_month_estimate():
    pricing = pricing_from_settlement_metrics(
        _metrics(), selected_expiries=("JAN27",), trade_date="2026-12-09",
    )
    rows = [
        _row(),
        _row(option_type="PUT", strike=4700, settlement=900.0, open_interest=10, delta=-0.99),
    ]
    result = build_options_snapshot(
        rows,
        trade_date="2026-12-09",
        expiries=["JAN27"],
        data_source_status="PRELIM",
        official_pricing=pricing,
        expiry_selection={"selected_expiries": ["JAN27"]},
    )
    assert result.forward_by_expiry["JAN27"]["f_source"] == "pg62_futures_settlement"
    assert result.forward_by_expiry["JAN27"]["f_value"] == 3801.8
    assert result.expiry_dates["JAN27"] == "2026-12-28"
    assert result.report_p0_source == "pg62_futures_settlement"
    assert result.report_p0_timestamp == "2026-12-10T13:24:02+00:00"
    assert "JAN27:pg64_expiration_calendar" in result.expiry_warnings
    covered = next(exposure for exposure in result.exposures if exposure.strike == 2900)
    assert covered.method == "black76"
    assert result.netgex.gamma_zero_method != "unavailable"


def test_storage_band_keeps_full_chain_inventory_and_does_not_claim_aggregate_gamma():
    pricing = pricing_from_settlement_metrics(
        _metrics(), selected_expiries=("JAN27",), trade_date="2026-12-09",
    )
    rows = [
        _row(open_interest=20),
        _row(option_type="PUT", strike=4700, settlement=900.0, open_interest=10, delta=-0.99),
    ]
    bulletin = {
        "strike_band": {"anchor": 3887.5, "band": 2000},
        "by_expiry": {
            "JAN27": {
                "CALL": {"row_count": 532, "open_interest": 114912, "oi_change": 827},
                "PUT": {"row_count": 387, "open_interest": 65702, "oi_change": 2097},
            }
        },
    }
    result = build_options_snapshot(
        rows, trade_date="2026-12-09", expiries=["JAN27"], data_source_status="PRELIM",
        official_pricing=pricing, bulletin_inventory=bulletin,
        expiry_selection={"selected_expiries": ["JAN27"]},
    )
    assert result.gex_semantics["scope"] == "storage_strike_band"
    assert result.oi_participation["scope"] == "unfiltered_bulletin_detail"
    assert result.oi_participation["by_expiry"]["JAN27"]["CALL"]["row_count"] == 532
    assert result.oi_participation["by_expiry"]["JAN27"]["CALL"]["open_interest"] == 114912
    assert "r=0" in result.gex_semantics["interpretation"]
    snap = snapshot_to_dict(result)
    assert snap["gex"]["netgex_aggregate"]["gamma_zero"]["scope"] == "storage_strike_band"
    assert snap["gex"]["netgex_aggregate"]["gamma_zero"]["pricing"] == "black76_r0_pg62_forward_pg64_calendar"
    assert snap["parameters"]["netgex_scope"] == "storage_strike_band"
    gap = result.oi_participation["selected_month_band_gap"]
    assert gap["other_bulletin_months"] == "not_in_this_difference"
    assert "其余到期月" in result.oi_participation["interpretation"]


def _counted(expiry, side, count, open_interest, oi_change):
    return [
        {
            "expiry": expiry,
            "option_type": side,
            "open_interest": open_interest if index == 0 else 0,
            "oi_change": oi_change if index == 0 else 0,
        }
        for index in range(count)
    ]


def test_selected_month_gap_is_the_two_month_omission_not_the_whole_bulletin():
    """2026-12-09 line check: 1,725 stored legs match the original CSV.

    The omission is JAN27 31/6,421 and FEB27 38/10,605. The bulletin's other
    months are outside this difference.
    """
    bulletin = {
        "by_expiry": {
            "JAN27": {
                "CALL": {"row_count": 532, "open_interest": 114912, "oi_change": 827},
                "PUT": {"row_count": 387, "open_interest": 65702, "oi_change": 2097},
            },
            "FEB27": {
                "CALL": {"row_count": 491, "open_interest": 116841, "oi_change": -112},
                "PUT": {"row_count": 384, "open_interest": 62360, "oi_change": 806},
            },
        }
    }
    rows = (
        _counted("JAN27", "CALL", 504, 108498, 817)
        + _counted("JAN27", "PUT", 384, 65695, 2097)
        + _counted("FEB27", "CALL", 454, 106236, -124)
        + _counted("FEB27", "PUT", 383, 62360, 806)
    )
    gap = selected_month_band_gap(rows, bulletin)
    assert gap["modeled_row_count"] == 1725
    assert gap["bulletin_row_count"] == 1794
    assert gap["outside_band_row_count"] == 69
    assert gap["outside_band_open_interest"] == 17026
    assert gap["outside_band_oi_change"] == 22
    january = gap["by_expiry"]["JAN27"]
    february = gap["by_expiry"]["FEB27"]
    assert sum(january[side]["outside_storage_strike_band"]["row_count"] for side in ("CALL", "PUT")) == 31
    assert sum(january[side]["outside_storage_strike_band"]["open_interest"] for side in ("CALL", "PUT")) == 6421
    assert sum(february[side]["outside_storage_strike_band"]["row_count"] for side in ("CALL", "PUT")) == 38
    assert sum(february[side]["outside_storage_strike_band"]["open_interest"] for side in ("CALL", "PUT")) == 10605
    assert gap["other_bulletin_months"] == "not_in_this_difference"
