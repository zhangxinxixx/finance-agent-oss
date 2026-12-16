"""Read positioning clues from a single CoinGlass XAU futures snapshot."""

_QUADRANTS = {
    (True, True): ("long_build", "价格上涨，增仓偏多", "价涨增仓，多头主导待确认"),
    (False, True): ("short_build", "价格下跌，增仓偏空", "价跌增仓，空头主导待确认"),
    (True, False): ("short_cover", "价格上涨，减仓偏空头回补", "价涨减仓，空头回补待确认"),
    (False, False): ("long_unwind", "价格下跌，减仓偏多头平仓", "价跌减仓，多头平仓待确认"),
}


def _flow_cross_check(metrics: dict, price_change: float | None) -> tuple[str, bool]:
    flow = metrics.get("futures_net_flow_24h_usd")
    if flow is None:
        return "主动成交方向缺失。", False
    if flow == 0:
        return "主动买额与主动卖额相等。", False

    buy = metrics.get("taker_buy_24h_usd")
    sell = metrics.get("taker_sell_24h_usd")
    if buy is not None and sell is not None and buy >= 0 and sell >= 0 and buy + sell > 0:
        # Scale the imbalance by the two reported taker legs, not total market turnover.
        net = "净买额" if flow > 0 else "净卖额"
        direction = f"{net}占双边主动成交额的 {abs(flow) / (buy + sell):.3%}"
    else:
        direction = "主动买额高于主动卖额" if flow > 0 else "主动卖额高于主动买额"
    if price_change is None or price_change == 0:
        return f"{direction}。", False
    if (flow > 0) == (price_change > 0):
        return f"{direction}，与价格方向一致。", False
    return f"{direction}，主动成交未印证价格走势。", True


def _change_text(value: float | None, unit: str) -> str:
    return "缺失" if value is None else f"{value:+g}{unit}"


def positioning_reading(metrics: dict) -> dict:
    """Return a research hypothesis and cross-checks from normalized same-snapshot metrics."""
    price_change = metrics.get("price_change_pct_24h")
    oi_change = metrics.get("open_interest_change_xau_24h")
    oi_change_pct = metrics.get("open_interest_change_pct_xau_24h")
    flow_text, flow_conflict = _flow_cross_check(metrics, price_change)

    if price_change is None or oi_change is None or oi_change_pct is None:
        state, headline = "insufficient", "24h 价格或原生持仓数据缺失"
    elif oi_change > 0 > oi_change_pct or oi_change_pct > 0 > oi_change:
        state, headline = "conflict", "24h 原生持仓数量与百分比方向冲突"
    elif price_change == 0 or oi_change == 0 or oi_change_pct == 0:
        state, headline = "flat", "24h 价格或原生持仓方向未确认"
    else:
        state, headline, tentative = _QUADRANTS[price_change > 0, oi_change > 0]
        if flow_conflict:
            state, headline = "conflict", tentative

    detail = (
        f"24h 价格变化 {_change_text(price_change, '%')}，"
        f"原生持仓数量变化 {_change_text(oi_change, ' XAU')}（{_change_text(oi_change_pct, '%')}）。"
    )
    long = metrics.get("long_liquidations_24h_usd")
    short = metrics.get("short_liquidations_24h_usd")
    long_text = "缺失" if long is None else f"{long:,.2f} USD"
    short_text = "缺失" if short is None else f"{short:,.2f} USD"
    return {
        "state": state,
        "headline": headline,
        "detail": detail,
        "cross_check": f"{flow_text}已发生强平金额为多头 {long_text}、空头 {short_text}。",
    }
