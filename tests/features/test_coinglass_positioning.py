import pytest

from apps.features.market.coinglass_positioning import positioning_reading


_METRICS = {
    "price_change_pct_24h": 1.5,
    "open_interest_change_xau_24h": 24.0,
    "open_interest_change_pct_xau_24h": 2.4,
}


@pytest.mark.parametrize(
    ("price", "oi_change", "oi_pct", "flow", "state", "headline", "flow_text"),
    [
        (1.5, 24, 2.4, 500, "long_build", "增仓偏多", "主动买额高于主动卖额"),
        (-1.5, 24, 2.4, -500, "short_build", "增仓偏空", "主动卖额高于主动买额"),
        (1.5, -24, -2.4, 500, "short_cover", "减仓偏空头回补", "主动买额高于主动卖额"),
        (-1.5, -24, -2.4, -500, "long_unwind", "减仓偏多头平仓", "主动卖额高于主动买额"),
    ],
)
def test_price_and_native_positioning_quadrants(price, oi_change, oi_pct, flow, state, headline, flow_text):
    result = positioning_reading(
        {
            "price_change_pct_24h": price,
            "open_interest_change_xau_24h": oi_change,
            "open_interest_change_pct_xau_24h": oi_pct,
            "futures_net_flow_24h_usd": flow,
        }
    )

    assert set(result) == {"state", "headline", "detail", "cross_check"}
    assert all(isinstance(value, str) for value in result.values())
    assert result["state"] == state
    assert headline in result["headline"]
    assert f"{price:+g}%" in result["detail"]
    assert f"{oi_change:+g} XAU（{oi_pct:+g}%）" in result["detail"]
    assert f"{flow_text}，与价格方向一致" in result["cross_check"]


@pytest.mark.parametrize("field", list(_METRICS))
def test_missing_core_metric_prevents_directional_reading(field):
    metrics = _METRICS.copy()
    del metrics[field]

    result = positioning_reading(metrics)

    assert result == positioning_reading(metrics | {field: None})
    assert result["state"] == "insufficient"
    assert "缺失" in result["detail"]


@pytest.mark.parametrize("field", list(_METRICS))
def test_zero_core_metric_prevents_directional_reading(field):
    result = positioning_reading(_METRICS | {field: 0})

    assert result["state"] == "flat"
    assert "缺失" not in result["detail"]


@pytest.mark.parametrize(("oi_change", "oi_pct"), [(24, -2.4), (-24, 2.4)])
def test_conflicting_native_interest_signs_prevent_directional_reading(oi_change, oi_pct):
    result = positioning_reading(
        _METRICS
        | {
            "open_interest_change_xau_24h": oi_change,
            "open_interest_change_pct_xau_24h": oi_pct,
            "futures_net_flow_24h_usd": 500,
        }
    )

    assert result["state"] == "conflict"
    assert "原生持仓数量与百分比方向冲突" in result["headline"]


def test_opposing_taker_direction_withholds_quadrant_and_retains_facts():
    result = positioning_reading(_METRICS | {"futures_net_flow_24h_usd": -500})

    assert result["state"] == "conflict"
    assert "增仓" in result["headline"]
    assert "+24 XAU（+2.4%）" in result["detail"]
    assert "主动卖额高于主动买额，主动成交未印证价格走势" in result["cross_check"]


def test_close_to_even_taker_flow_keeps_the_price_oi_hypothesis_tentative():
    result = positioning_reading({
        "price_change_pct_24h": 0.55,
        "open_interest_change_xau_24h": -7457.4253,
        "open_interest_change_pct_xau_24h": -1.8672,
        "taker_buy_24h_usd": 436064576.25,
        "taker_sell_24h_usd": 436628112.54,
        "futures_net_flow_24h_usd": -563536.29,
        "volume_24h_usd": 889235301.16,
    })
    assert result["state"] == "conflict"
    assert result["headline"] == "价涨减仓，空头回补待确认"
    assert "净卖额占双边主动成交额的 0.065%" in result["cross_check"]
    assert "冲突" not in result["cross_check"]


def test_usd_notional_interest_cannot_override_or_replace_native_interest():
    nominal = {"open_interest_change_usd_24h": -3500, "open_interest_change_pct_24h": -3.5}

    assert positioning_reading(_METRICS | nominal) == positioning_reading(_METRICS)
    assert positioning_reading({"price_change_pct_24h": 1.5} | nominal)["state"] == "insufficient"


def test_optional_metrics_keep_missing_and_zero_distinct_and_report_liquidations_separately():
    available = positioning_reading(
        _METRICS
        | {
            "futures_net_flow_24h_usd": 0,
            "long_liquidations_24h_usd": 5000,
            "short_liquidations_24h_usd": 0,
        }
    )
    missing = positioning_reading(_METRICS | {"long_liquidations_24h_usd": 5000})

    assert available["state"] == missing["state"] == "long_build"
    assert available["cross_check"] == "主动买额与主动卖额相等。已发生强平金额为多头 5,000.00 USD、空头 0.00 USD。"
    assert missing["cross_check"] == "主动成交方向缺失。已发生强平金额为多头 5,000.00 USD、空头 缺失。"
