from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.analysis.options.decision import build_options_decision
from apps.analysis.options.report import render_options_report_markdown
from apps.analysis.options.snapshot import build_options_snapshot, snapshot_to_dict
from apps.analysis.options.visual_report import build_options_visual_report_vm
from apps.features.options.black76 import black76_price, calc_time_to_expiry, compute_netgex_grid
from apps.features.options.normalize import normalize_option_rows
from apps.features.options.selection import select_expiry_window


FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "cme" / "versioned_option_rows.json"


def _row(expiry: str, *, oi: int, expiry_date: str) -> dict:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))["rows"][0]
    return {
        **payload,
        "expiry": expiry,
        "expiry_date": expiry_date,
        "open_interest": oi,
        "report_date": "2026-09-04",
        "trade_date": "2026-09-04",
        "product_code": "OG",
    }


def test_selection_keeps_nearest_plus_top_two_oi_as_union() -> None:
    rows = [
        _row("SEP26", oi=100, expiry_date="2026-09-20"),
        _row("OCT26", oi=900, expiry_date="2026-10-20"),
        _row("DEC26", oi=3000, expiry_date="2026-12-20"),
    ]

    result = select_expiry_window(rows, trade_date="2026-09-04", max_expiries=3, top_n_oi=2)

    assert result.selected_expiries == ["SEP26", "OCT26", "DEC26"]
    assert result.selection_policy["union_selection"]["is_truncated"] is False
    assert result.selection_policy["top_n_oi_included"] == ["DEC26", "OCT26"]


def test_option_rows_never_infer_front_gc_future() -> None:
    rows = [{**_row("OCT26", oi=100, expiry_date="2026-10-20"), "front_active_future_expiry": "OCT26"}]

    result = select_expiry_window(rows, trade_date="2026-09-04", max_expiries=3, top_n_oi=2)

    policy = result.selection_policy
    assert policy["front_active_future_expiry"] is None
    assert policy["front_active_future_status"] == "unavailable_from_option_rows"
    assert policy["front_active_future_inference"] is False


def test_shape_proxy_is_not_reported_as_usd_gex() -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    rows = [
        {
            **fixture["rows"][0],
            "report_date": fixture["trade_date"],
            "trade_date": fixture["trade_date"],
            "product_code": fixture["product"],
        },
        {
            **fixture["rows"][1],
            "settlement": None,
            "report_date": fixture["trade_date"],
            "trade_date": fixture["trade_date"],
            "product_code": fixture["product"],
        },
    ]
    result = build_options_snapshot(rows, trade_date=fixture["trade_date"], p0=4500.0)
    proxy = next(item for item in result.exposures if item.method == "proxy")
    payload = snapshot_to_dict(result)

    assert proxy.gex_1pct == 0.0
    assert proxy.shape_proxy_oi and proxy.shape_proxy_oi > 0
    assert proxy.gex_unit == "unavailable_for_shape_proxy"
    assert payload["gex_semantics"]["shape_proxy_included_in_usd_gex"] is False
    assert payload["audit"]["data_audit"]["shape_proxy_oi_total"] > 0
    assert payload["audit"]["gex_audit"]["proxy_included_in_zero"] is False


def _atm_row(expiry, side, **overrides):
    return {
        "trade_date": "2026-05-06", "product_code": "OG", "expiry": expiry, "strike": 4200,
        "option_type": side, "open_interest": 100, "oi_change": 0, "settlement": 80.0, "delta": 0.5,
        **overrides,
    }


@pytest.mark.parametrize("second", [
    _atm_row("AUG26", "PUT", settlement=None),
    _atm_row("AUG26", "PUT", open_interest=None),
])
def test_selected_expiry_without_model_gex_blocks_cross_expiry_outputs(second):
    rows = [_atm_row("JUN26", "CALL"), second]
    result = build_options_snapshot(rows, p0=4200.0, user_f=4200.0)
    assert result.gex_summary_by_expiry["JUN26"]["net_gex"] > 0
    assert result.gex_summary_by_expiry["AUG26"]["structure"] == "unavailable"
    assert result.gex_summary_by_expiry["AUG26"]["net_gex"] is None
    assert result.netgex.price_grid == result.netgex.net_gex_values == []
    assert result.netgex.gamma_zero is None
    snapshot = snapshot_to_dict(result)
    assert snapshot["gex"]["netgex_aggregate"]["net_gex"] is None
    assert snapshot["gex"]["netgex_aggregate"]["net_gex_direction"] is None
    assert snapshot["gex"]["gamma_flip"]["price"] is None
    assert snapshot["audit"]["gex_audit"]["net_gex"] is None
    assert "| AUG26 | 4200.0 | — | — | — | — | GEX 暂缺 |" in render_options_report_markdown(result)
    visual = build_options_visual_report_vm(result)
    greeks = {card.label: card for card in visual.greeks}
    assert greeks["OI-Signed GEX Proxy"].value == "unavailable"
    assert "AUG26.net_gex" in greeks["OI-Signed GEX Proxy"].note
    assert greeks["Net DEX"].value != "unavailable"
    assert "暂不激活" in visual.scenarios[1].detail
    decision = build_options_decision(snapshot, current_rows=rows)
    assert decision["gamma_summary"]["gamma_zero"] is None
    assert decision["gamma_summary"]["regime"] == "unavailable"


def test_full_model_coverage_can_offset_to_zero_without_inventing_a_flip():
    rows = [_atm_row(expiry, side) for expiry in ("JUN26", "AUG26") for side in ("CALL", "PUT")]
    snapshot = snapshot_to_dict(build_options_snapshot(rows, p0=4200.0, user_f=4200.0))
    aggregate = snapshot["gex"]["netgex_aggregate"]
    for view in snapshot["gex"]["by_expiry"].values():
        assert view["summary"]["call_gex"] == view["summary"]["put_gex"] > 0
    assert aggregate["net_gex"] == 0
    assert aggregate["net_gex_direction"] == "neutral"
    assert aggregate["gamma_zero"]["price"] is None
    assert aggregate["net_gex_values"] and set(aggregate["net_gex_values"]) == {0}
    assert build_options_decision(snapshot, current_rows=rows)["gamma_summary"]["net_gex"] == 0


def test_expiry_with_only_observed_zero_oi_has_zero_gex_without_model_iv():
    rows = [_atm_row("JUN26", "CALL"), _atm_row("AUG26", "PUT", open_interest=0, settlement=None)]
    snapshot = snapshot_to_dict(build_options_snapshot(rows, p0=4200.0, user_f=4200.0))
    gex = snapshot["gex"]
    assert gex["by_expiry"]["AUG26"]["summary"]["net_gex"] == 0
    assert gex["netgex_aggregate"]["net_gex"] == gex["by_expiry"]["JUN26"]["summary"]["net_gex"] > 0


@pytest.mark.parametrize("missing", [{"settlement": None}, {"settlement": 10_000.0}, {"open_interest": None}])
def test_one_uncovered_leg_blocks_a_month_with_other_model_legs(missing):
    def priced_leg(expiry, side, strike, oi):
        t, _, _ = calc_time_to_expiry("2026-05-06", expiry=expiry)
        return _atm_row(expiry, side, strike=strike, open_interest=oi,
                        settlement=black76_price(4200.0, strike, 0.2, t, side))

    complete = [
        priced_leg("JUN26", "CALL", 4300, 700), priced_leg("JUN26", "PUT", 4100, 700),
        priced_leg("AUG26", "CALL", 4400, 500), priced_leg("AUG26", "PUT", 4200, 2000),
    ]
    incomplete = [*complete[:-1], {**complete[-1], **missing}]
    live = {"price": 4450, "gc_equivalent_price": 4450, "basis_status": "validated"}

    def analyze(rows):
        result = build_options_snapshot(rows, p0=4200.0, user_f=4200.0)
        snapshot = snapshot_to_dict(result)
        decision = build_options_decision(snapshot, current_rows=rows, live_price_context=live)
        visual = build_options_visual_report_vm(result)
        return result, snapshot["gex"]["netgex_aggregate"], decision, visual

    result, aggregate, decision, visual = analyze(incomplete)
    assert result.gex_summary_by_expiry["JUN26"]["net_gex"] > 0
    assert result.gex_summary_by_expiry["AUG26"]["net_gex"] is None
    assert result.gex_summary_by_expiry["AUG26"]["gamma_zero"] is None
    assert aggregate["net_gex"] is aggregate["net_gex_direction"] is aggregate["gamma_zero"]["price"] is None
    assert aggregate["price_grid"] == aggregate["net_gex_values"] == []
    assert decision["gamma_summary"]["live_price"] == 4450
    assert decision["gamma_summary"]["regime"] == "unavailable"
    assert decision["gamma_profile"]["price_grid"] == []
    assert "所选到期月 GEX 数据不完整" in render_options_report_markdown(result)
    assert next(card.value for card in visual.greeks if card.label == "OI-Signed GEX Proxy") == "unavailable"
    assert "GEX 覆盖不完整" in visual.core_conclusion

    rows, _ = normalize_option_rows(incomplete)
    grid = compute_netgex_grid(rows, F=4200.0, T=0.25)
    assert grid.price_grid == grid.net_gex_values == []
    assert grid.gamma_zero is None

    # Omitting the Put's risk falsely flips the net sign and would report a
    # positive regime at 4450. A known zero-OI Put really has no such risk.
    zero = [*complete[:-1], {**complete[-1], "open_interest": 0, "settlement": None}]
    _, observed_zero, zero_decision, _ = analyze(zero)
    assert observed_zero["net_gex"] > 0 and observed_zero["gamma_zero"]["price"] is not None
    assert zero_decision["gamma_summary"]["regime"] == "positive_gamma"

    fixed, restored, _, restored_visual = analyze(complete)
    assert fixed.gex_summary_by_expiry["AUG26"]["net_gex"] < 0
    assert restored["net_gex"] < 0 and restored["net_gex_direction"] == "negative"
    assert len(restored["net_gex_values"]) == 41
    assert restored["gamma_zero"]["price"] is None
    assert next(card.value for card in restored_visual.greeks if card.label == "OI-Signed GEX Proxy") != "unavailable"


def test_explicitly_selected_expiry_without_rows_remains_in_the_coverage_scope():
    result = build_options_snapshot(
        [_atm_row("JUN26", "CALL")], expiries=["aug26", "jun26"], p0=4200.0, user_f=4200.0,
    )
    snapshot = snapshot_to_dict(result)
    assert snapshot["expiry_selection"]["selected_expiries"] == ["JUN26", "AUG26"]
    assert snapshot["gex"]["by_expiry"]["AUG26"]["summary"]["net_gex"] is None
    assert snapshot["gex"]["netgex_aggregate"]["net_gex"] is None
    assert snapshot["gex"]["gamma_flip"]["price"] is None

    empty = snapshot_to_dict(build_options_snapshot([], expiries=["JUN26"]))
    assert empty["expiry_selection"]["selected_expiries"] == ["JUN26"]
    assert empty["gex"]["netgex_aggregate"]["net_gex"] is None


def test_normalization_preserves_missing_counts_and_observed_zero_with_duplicates():
    rows = [
        _atm_row("JUN26", "CALL", open_interest=0),
        _atm_row("AUG26", "CALL", open_interest=None, oi_change=None),
        _atm_row("SEP26", "CALL", open_interest=0),
        _atm_row("SEP26", "CALL", open_interest=0),
        _atm_row("OCT26", "CALL", open_interest=None, oi_change=None),
        _atm_row("OCT26", "CALL", open_interest=0),
    ]
    normalized, report = normalize_option_rows(rows)
    assert [(row.open_interest, row.oi_change) for row in normalized] == [(0, 0), (None, None), (0, 0), (None, None)]
    assert report.rows_missing_oi == 2
    assert report.data_quality_counts["zero_oi"] == 2
    assert report.duplicates_merged == 2
