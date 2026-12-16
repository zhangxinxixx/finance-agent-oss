"""Conditional spot price-action research for a frozen gold session report."""

from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
import re
from zoneinfo import ZoneInfo

from apps.features.research.price_action import analyze_bars

from .intraday_v1.execution_math import (
    DEFAULT_RULES,
    atr14_from_closed_bars,
    compute_rr,
    compute_stop_price,
    compute_worst_acceptable_price,
)
from .intraday_v1.models import H1, H4, M5, M15, closed_bars, sign, utc
from .intraday_v11.models import fixed_decimal


PERIODS = {"4h": H4, "1h": H1, "15m": M15, "5m": M5}
BJT = ZoneInfo("Asia/Shanghai")
CENT = Decimal("0.01")
TREND = {"bullish": "波段高低点抬高", "bearish": "波段高低点下移", "unconfirmed": "波段方向尚未确认"}
SIDE = {"long": "多", "short": "空"}


def _bjt(stamp: datetime) -> str:
    return stamp.astimezone(BJT).strftime("%m-%d %H:%M")


def _read_frame(rows, cutoff, period):
    mapped = []
    for row in rows:
        close, received = utc(str(row["close_at"])), utc(str(row["retrieved_at"]))
        if not row.get("is_closed", True) or close > cutoff or received > cutoff:
            continue
        if received < close:
            raise ValueError("spot receipt precedes candle close")
        mapped.append(dict(
            open_at=row["open_at"], close_at=close, available_at=received,
            open=str(row["o"]), high=str(row["h"]), low=str(row["l"]), close=str(row["c"]),
        ))
    bars = closed_bars(mapped, cutoff, period)
    if not bars:
        return (), {}, {"judgment": "缺少可用收盘", "evidence": ["截止前没有已收盘并取得的现货记录。"]}

    gaps = [i for i in range(1, len(bars)) if bars[i - 1].close_at != bars[i].open_at]
    evidence = [f"北京时间 {_bjt(bars[-1].close_at)} 收 {bars[-1].close:.2f}。"]
    if gaps:
        gap = gaps[-1]
        evidence.append(f"发现 {len(gaps)} 处缺段。最近缺段为 {_bjt(bars[gap - 1].close_at)}"
                        f" 至 {_bjt(bars[gap].open_at)}，只用其后的连续行情确认结构。")
        bars = bars[gap:]
    if cutoff - bars[-1].close_at > period or len(bars) < 5:
        return (), {}, {"judgment": "连续收盘不足或已过时", "evidence": evidence}

    pa = analyze_bars([
        dict(close_time=bar.close_at.isoformat(), open=bar.open, high=bar.high, low=bar.low, close=bar.close)
        for bar in bars
    ])
    for side, label in (("high", "高"), ("low", "低")):
        pivot = next((p for p in reversed(pa["pivots"]) if p["side"] == side), None)
        if pivot:
            evidence.append(f"确认摆动{label}点 {pivot['price']:.2f}（{pivot['label']}），"
                            f"{_bjt(utc(pivot['confirmed_at']))} 完成右侧收盘确认。")
    return bars, pa, {"judgment": TREND[pa["structure_trend"]], "evidence": evidence}


def _last_break(pa):
    return next((event for event in reversed(pa["events"]) if "pivot_confirmed_at" in event), None)


def _targets(direction, recent, pivots, recovery):
    side = sign(direction)
    edge = max(side * bar.favorable_extreme(direction) for bar in recent)
    pivot_side = "high" if direction == "long" else "low"
    levels = [side * p["price"] for p in pivots if p["side"] == pivot_side and side * p["price"] > edge]
    if recovery:
        # First obstacle is the recent range edge, followed by the nearest confirmed pivot beyond it.
        return (side * edge, side * min(levels)) if levels else None

    # A failed recovery retraces through the latest confirmed pivots, in reverse time order.
    if levels:
        first = levels[-1]
        second = next((value for value in reversed(levels[:-1]) if value > first), None)
        if second is not None:
            return side * first, side * second
    return None


def _plan(direction, level, recent, pivots, atr, market_close, *, recovery):
    targets = _targets(direction, recent, pivots, recovery)
    if not targets:
        return None
    side = sign(direction)
    toward_entry = ROUND_FLOOR if side == 1 else ROUND_CEILING
    tp1, tp2 = [target.quantize(CENT, rounding=toward_entry) for target in targets]
    anchor = side * min(side * bar.adverse_extreme(direction) for bar in recent)
    stop = compute_stop_price(direction, anchor, atr).quantize(CENT, rounding=toward_entry)
    edge = level + side * DEFAULT_RULES.range_edge_tolerance_usd
    low, high = sorted((level, edge))
    worst = compute_worst_acceptable_price(direction, low, high, stop, tp1)
    if worst is None or side * (tp2 - tp1) <= 0:
        return None
    worst = worst.quantize(CENT, rounding=toward_entry)
    low, high = (low, worst) if side == 1 else (worst, high)
    rr1, rr2 = (compute_rr(direction, worst, stop, target, DEFAULT_RULES.estimated_cost_usd_per_oz)
                for target in (tp1, tp2))
    if high <= low or rr1 is None or rr1 < DEFAULT_RULES.min_rr or rr2 is None:
        return None

    relation, retest = ("上方", "回踩") if side == 1 else ("下方", "反抽")
    opposite = "下方" if side == 1 else "上方"
    follow_through = "15m" if recovery else "1H"
    partial = DEFAULT_RULES.tp1_partial_weight
    return dict(
        direction=direction, status="waiting", title=f"{level:.2f} {'守住' if recovery else '反转'}后观察做{SIDE[direction]}",
        condition=(f"1H 须收在 {level:.2f} {relation}，最近完整 4H 也须收在同侧。"
                   f"两项成立后，连续 15m 行情中等待{retest}触及 {low:.2f}–{high:.2f}，并收在 {level:.2f} {relation}。"
                   "确认收盘后，仅在价格仍处于或再次进入区间时观察。5m 辅助观察回撤，盘中刺穿不计。"),
        entry_low=str(low), entry_high=str(high), entry_worst=str(worst), stop=str(stop),
        stop_anchor=str(anchor), stop_distance_usd=str(abs(worst - stop)), tp1=str(tp1), tp2=str(tp2),
        rr1=str(rr1.quantize(CENT, rounding=ROUND_FLOOR)), rr2=str(rr2.quantize(CENT, rounding=ROUND_FLOOR)),
        assumed_cost_usd_per_oz=str(DEFAULT_RULES.estimated_cost_usd_per_oz),
        target_basis=("TP1 为最近三根 15m 的顺向边界，TP2 为其外最近的已确认 15m 摆动位。" if recovery else
                      "TP1 和 TP2 为逆向回到的两级已确认 15m 摆动位。"),
        management=(f"假设完成入场，TP1 减 {partial:.0%}，余仓止损移至实际入场价。"
                    f"待 {follow_through} 收盘延续越过 TP1，再观察 TP2，TP2 处理余下 {1 - partial:.0%}。"),
        invalidation=(f"确认后，若 4H、1H 或连续 15m 收回到 {level:.2f} {opposite}，撤销该方向。"
                      f"入场前触及 {stop:.2f}、先到 TP1 或出现数据缺段，撤销原预案。"
                      f"北京时间 {_bjt(market_close)} 收市时预案到期。"),
        trade_permission=False,
    )


@fixed_decimal
def build_session_pa(packet: dict, narrative: str) -> dict:
    """Read the report's frozen XAU/USD spot packet and return JSON-ready research only."""
    source = packet.get("spot_source") or ""
    frames = {name: {"judgment": "未获有效现货快照", "evidence": []} for name in PERIODS}
    result = dict(status="insufficient", summary="缺少有效截止时间或 XAU/USD 现货来源。", frames=frames, plans=[],
                  mode="research", historical_replay=packet.get("historical_replay") is True, trade_permission=False,
                  execution_ready=False, report_id=packet.get("report_id"))
    try:
        cutoff, market_close = utc(str(packet.get("research_cutoff"))), utc(str(packet.get("market_close")))
    except ValueError:
        return result
    if not re.search(r"\bXAU/?USD\b", source, re.I):
        return result
    result.update(research_cutoff=cutoff.astimezone(BJT).isoformat(), spot_source=source)

    series, structures = {}, {}
    spot = packet.get("spot") or {}
    for name, period in PERIODS.items():
        try:
            series[name], structures[name], frames[name] = _read_frame(spot.get(name, []), cutoff, period)
        except (KeyError, TypeError, ValueError, InvalidOperation):
            series[name] = ()
            frames[name] = {"judgment": "冻结行情格式或版本有冲突", "evidence": ["该周期跳过结构确认。"]}
    frames["5m"]["evidence"].append("辅助观察回撤和承接，入场确认由 15m 收盘完成。")
    if not all(series[name] for name in ("4h", "1h", "15m")):
        result["summary"] = "4H、1H 或 15m 缺少有效连续收盘，等待补齐方向及确认周期。"
        return result

    break_4h = _last_break(structures["4h"])
    if not break_4h:
        result["summary"] = "4H 尚无已确认的收盘破位可用作方向分界，等待新结构。"
        return result
    level = break_4h["price"].quantize(CENT)
    direction = "向上" if break_4h["direction"] == "bullish" else "向下"
    frames["4h"]["evidence"].append(f"{_bjt(utc(break_4h['time']))} 收盘{direction}穿越已确认摆动位 {level:.2f}。")
    validation = re.search(r"(?m)^## 下一项验证\s*\n([^#]+)", narrative)
    if validation and re.search(rf"(?<![\d.]){re.escape(f'{level:.2f}')}(?![\d.])", validation[1].replace(",", "")):
        frames["4h"]["evidence"].append(f"综合报告《下一项验证》也以 {level:.2f} 作为待收盘验证的现货分界。")

    recent = series["15m"][-3:]
    for name, count in (("4h", 1), ("1h", 2), ("15m", 3)):
        bars = series[name][-count:]
        side = "上方" if bars[-1].close > level else "下方" if bars[-1].close < level else "附近"
        frames[name]["judgment"] += f"，最新收在分界 {level:.2f} {side}"
        if count > 1:
            closes = "、".join(f"{bar.close:.2f}" for bar in bars)
            frames[name]["evidence"].append(f"最近 {count} 根收盘依次为 {closes}。")
    frames["15m"]["evidence"].append(f"最近三根 15m 低至 {min(bar.low for bar in recent):.2f}，"
                                     f"高至 {max(bar.high for bar in recent):.2f}，用于测算结构保护。")

    break_15m = _last_break(structures["15m"])
    if break_15m:
        direction = "向上" if break_15m["direction"] == "bullish" else "向下"
        frames["15m"]["evidence"].append(f"{_bjt(utc(break_15m['time']))} 收盘{direction}穿越"
                                         f"此前已确认的 {break_15m['price']:.2f}。")

    result["status"] = "waiting"
    closes = [series[k][-1].close for k in ("4h", "1h", "15m")]
    if min(closes[:2]) > level:
        bias = "4H 和 1H 都收在分界上方，先看回踩能否守住"
    elif max(closes[:2]) < level:
        bias = "4H 和 1H 都收在分界下方，先看反抽能否突破"
    else:
        bias = "4H 与 1H 方向分歧，等两者收在分界同一侧"
    result["summary"] = (f"{bias}。最近 15 分钟收在 {closes[2]:,.2f}，"
                         f"接下来用 15 分钟回测检验 {level:,.2f}，盘中触及不算守住。")
    if cutoff >= market_close:
        result.update(status="closed", summary="冻结时点已到本交易时段收市，仅保留历史结构观察。")
        return result
    atr = atr14_from_closed_bars(series["15m"])
    if atr is not None and min(bar.low for bar in recent) <= level <= max(bar.high for bar in recent):
        for direction in ("long", "short"):
            recovery = sign(direction) * (recent[-1].close - level) > 0
            plan = _plan(direction, level, recent, structures["15m"]["pivots"], atr, market_close, recovery=recovery)
            if plan:
                result["plans"].append(plan)
    if not result["plans"]:
        result["summary"] += " 当前缺少能同时满足结构止损上限和首目标回报的入场区。"
    return result
