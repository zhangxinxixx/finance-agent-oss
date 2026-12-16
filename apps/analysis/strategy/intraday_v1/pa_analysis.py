"""Closed-candle research attached to a single immutable intraday decision."""

from collections import defaultdict
from datetime import time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from ..intraday_v11.models import fixed_decimal
from .direction_arbiter import alternating_swings
from .execution_math import atr14_from_closed_bars
from .models import H4, M15, closed_bars, confirmed_swings, utc


FRAMES = ("1w", "1d", "4h", "1h", "15m", "5m")
CHART_LIMIT = 24
BEIJING = ZoneInfo("Asia/Shanghai")
WEEK_RULE = "按 UTC 日线开盘日期聚合，周一 00:00 至周六 00:00，周一至周五五根日线均已收盘并可见才计入。"
H4_READS = {
    "BULLISH": "已确认波段高低点抬高",
    "BEARISH": "已确认波段高低点下移",
    "TRANSITION": "波段结构处于过渡期",
    "UNKNOWN": "已确认波段不足以定向",
}
H1_READS = {
    "UPTREND_PROTECTED": "上行结构保护有效",
    "DOWNTREND_PROTECTED": "下行结构保护有效",
    "PROTECTION_BROKEN": "结构保护已破位",
    "BOUNDED_RANGE": "已确认震荡区间",
    "UNCLEAR": "尚未确认受保护趋势或区间",
}


def _iso(stamp):
    return utc(stamp).isoformat().replace("+00:00", "Z")


def _complete_weeks(daily):
    groups = defaultdict(list)
    for bar in daily:
        opening = bar["open_at"]
        if opening.weekday() < 5 and opening.time() == time.min:
            groups[opening.date() - timedelta(days=opening.weekday())].append(bar)
    return [
        dict(
            open_at=week[0]["open_at"], close_at=week[-1]["close_at"],
            open=week[0]["open"], high=max(b["high"] for b in week),
            low=min(b["low"] for b in week), close=week[-1]["close"],
        )
        for week in groups.values() if len(week) == 5
    ]


def _new_frame(frame, proof):
    return dict(
        timeframe=frame, source=proof.get("source"), bar_count=proof.get("count"),
        first_close_at=None, last_close_at=proof.get("last_close_at"),
        judgment=None, evidence=[], missing_reason=None, candles=[], confirmations=[],
    )


def _chart(row, series, cutoff):
    row["bar_count"] = len(series)
    if not series:
        row["missing_reason"] = "截至本批没有可见的已收盘 K 线。"
        return
    row["first_close_at"] = _iso(series[0]["close_at"])
    row["last_close_at"] = _iso(series[-1]["close_at"])
    row["candles"] = [
        {"close_at": _iso(b["close_at"]), **{k: float(b[k]) for k in ("open", "high", "low", "close")}}
        for b in series[-CHART_LIMIT:]
    ]
    last = series[-1]
    move = "收涨" if last["close"] > last["open"] else "收跌" if last["close"] < last["open"] else "平收"
    row["judgment"] = f"最近一根{move}"
    row["evidence"].append(
        f"最近一根开盘 {last['open']:.2f}，最高 {last['high']:.2f}，"
        f"最低 {last['low']:.2f}，收盘 {last['close']:.2f}。"
    )
    if len(series) > 1:
        previous = series[-2]
        if last["close"] > previous["high"]:
            move = "收盘越过前一根高点"
        elif last["close"] < previous["low"]:
            move = "收盘跌破前一根低点"
        elif last["low"] < previous["low"] and last["high"] > previous["high"]:
            move = "上下沿均被扫过，收回前一根区间"
        elif last["low"] < previous["low"]:
            move = "下探前低后收回区间"
        elif last["high"] > previous["high"]:
            move = "上探前高后收回区间"
        else:
            move = "高低点留在前一根区间内"
        row["judgment"] = move
        row["evidence"].append(f"{move}。前一根区间 {previous['low']:.2f}–{previous['high']:.2f}。")
    if row["timeframe"] == "15m":
        atr = atr14_from_closed_bars(closed_bars(series, cutoff, M15))
        if atr is not None:
            row["evidence"].append(f"15 分钟 ATR14 为 {atr:.2f} 美元/盎司，用于波幅与止损测算。")
        if len(series) >= 26:
            ema = series[0]["close"]
            for item in series[1:]:
                ema += Decimal(2) / 27 * (item["close"] - ema)
            position = "高于" if last["close"] > ema else "低于" if last["close"] < ema else "等于"
            row["evidence"].append(f"收盘 {last['close']:.2f} {position} EMA26 {ema:.2f}。")
    if row["timeframe"] == "4h":
        pivots = alternating_swings(confirmed_swings(closed_bars(series, cutoff, H4)))
        for side, label in (("high", "高点"), ("low", "低点")):
            prices = [pivot.price for pivot in pivots if pivot.side == side]
            if len(prices) >= 2:
                prior, latest = prices[-2:]
                row["evidence"].append(f"趋势判定采用的最近两个波段{label}为 {prior:.2f}、{latest:.2f}。")


def _structure(row, judgment):
    if row["bar_count"] == 0:
        return
    evidence = row["evidence"]
    if row["timeframe"] == "4h":
        label = H4_READS.get(judgment.get("h4_trend"))
        obstacle = judgment.get("h4_major_obstacle")
        if obstacle is not None:
            evidence.append(f"沿结构方向最近的未穿越障碍为 {float(obstacle):.2f}。")
    else:
        label = H1_READS.get(judgment.get("h1_regime"))
        for key, name in (("h1_protection_level", "结构保护位"), ("h1_recovery_level", "结构恢复位")):
            if judgment.get(key) is not None:
                evidence.append(f"{name} {float(judgment[key]):.2f}。")
        bounds = judgment.get("h1_range_bounds")
        if bounds:
            evidence.append(f"区间下沿 {float(bounds[0]):.2f}，上沿 {float(bounds[1]):.2f}。")
    if label:
        row["judgment"] = label


def _setups(row, books, cutoff):
    fifteen = row["timeframe"] == "15m"
    field = "confirm_15m_closed_at" if fifteen else "trigger_5m_closed_at"
    label = "15m 确认" if fifteen else "5m 触发"
    for book in books:
        lifecycle = book.get("lifecycle_status")
        if not lifecycle:
            continue
        stamp = book.get(field)
        if stamp is not None and utc(stamp) > cutoff:
            stamp = None
        confirmed = lifecycle in {"TRIGGERED", "PATTERN_CONFIRMED_PRICE_MISSED"} or (
            fifteen and lifecycle == "ARMED_WAITING_5M"
        )
        if confirmed:
            if stamp is None:
                row["evidence"].append(f"候选记录缺少{label}的实际收盘时间。")
                continue
            state = "confirmed"
        elif lifecycle in {"WAITING_15M", "ARMED_WAITING_5M"}:
            state = "waiting"
        else:
            state = "inactive"
        at = _iso(stamp) if state == "confirmed" else None
        row["confirmations"].append(
            dict(opportunity_id=book["opportunity_id"], direction=book.get("direction"), state=state, closed_at=at)
        )
        strategy = book.get("confirmation_strategy") or book.get("primary_strategy") or "候选"
        condition = book.get("confirmation_15m" if fifteen else "trigger_5m") or label
        if state == "confirmed":
            row["evidence"].append(f"{strategy} 的「{condition}」已在 {at} 收盘确认。")
        elif state == "waiting":
            waiting = "先等待 15m 确认" if not fifteen and lifecycle == "WAITING_15M" else f"等待「{condition}」"
            row["evidence"].append(f"{strategy} {waiting}。")
    states = [item["state"] for item in row["confirmations"]]
    if "confirmed" in states:
        row["judgment"] = f"{states.count('confirmed')} 个候选已有{label}"
    elif "waiting" in states and not fifteen and not any(b.get("lifecycle_status") == "ARMED_WAITING_5M" for b in books):
        row["judgment"] = "先等待 15m 确认"
    elif "waiting" in states:
        row["judgment"] = f"候选等待{label}"
    elif books == []:
        row["evidence"].append(f"本批未列出需要{label}的候选。")


def _level_evidence(rows, option_map, cutoff):
    levels = option_map.get("level_interactions") or {}
    known = [
        level for key in ("active_levels", "traversed_levels") for level in levels.get(key, [])
        if level.get("published_at") and utc(level["published_at"]) <= cutoff
    ]
    for frame in ("1h", "1d"):
        row = rows[frame]
        for side, label in (("low", "低点"), ("high", "高点")):
            prefix = f"{frame}-{side}-"
            matches = [level for level in known if level["level_id"].startswith(prefix)]
            if matches:
                ordered = sorted(matches, key=lambda item: item["level_id"][len(prefix):])
                level = ordered[-1]
                latest = Decimal(str(level["zone_low"]))
                if len(ordered) >= 2:
                    prior = Decimal(str(ordered[-2]["zone_low"]))
                    change = "抬高" if latest > prior else "下移" if latest < prior else "持平"
                    row["evidence"].append(f"本批记录的最近两个{label}从 {prior:.2f} 到 {latest:.2f}，{label}{change}。")
                else:
                    row["evidence"].append(f"已封存{label} {latest:.2f}。")
                if frame == "1d" and not row["judgment"]:
                    row["judgment"] = "已封存日线高低点参考"
    tested = [
        level for level in known if level.get("state") in _LEVEL_STATES
        and level.get("state_changed_at") and utc(level["state_changed_at"]) <= cutoff
    ]
    if tested:
        level = max(tested, key=lambda item: utc(item["state_changed_at"]))
        action = _LEVEL_STATES[level["state"]]
        row = rows["15m"]
        row["evidence"].append(
            f"{utc(level['state_changed_at']).astimezone(BEIJING):%m-%d %H:%M} 北京时间收盘，{float(level['zone_low']):.2f}–"
            f"{float(level['zone_high']):.2f} 区域{action}。"
        )
        if not row["judgment"]:
            row["judgment"] = f"最近一次关键位互动{action}"


_LEVEL_STATES = {
    "SWEPT_RECLAIMED": "扫过后收回", "RETESTED_HELD": "突破后回测守住",
    "BROKEN_AWAITING_RETEST": "收盘突破，等待回测", "TESTED_REJECTED": "测试后遇阻返回",
}


@fixed_decimal
def build_pa_analysis(*, batch_id, cutoff, judgment, books, option_map, proofs, bars=None):
    """Publish from the worker's normalized bars or project only already-frozen historical fields."""
    rows = {}
    for frame in FRAMES:
        proof = proofs.get("1d" if frame == "1w" else frame, {})
        # Early visibility snapshots sometimes sealed only the series digest.
        if not isinstance(proof, dict):
            proof = {}
        if frame == "1w":
            proof = {"source": proof.get("source")}
        row = rows[frame] = _new_frame(frame, proof)
        if bars is None:
            row["missing_reason"] = "此历史批次未封存本周期的 OHLC 图表。"
        else:
            series = _complete_weeks(bars["1d"]) if frame == "1w" else bars[frame]
            _chart(row, series, cutoff)
            if frame == "1w":
                row["evidence"].append(WEEK_RULE)
                if series:
                    last = series[-1]
                    row["evidence"].append(
                        f"最近完整周的五根日线从 {_iso(last['open_at'])} 开盘至 {_iso(last['close_at'])} 收盘。"
                    )
                else:
                    row["missing_reason"] = "截至本批，没有一周具备完整的五根已收盘日线。"
        if frame in {"1h", "4h"}:
            _structure(row, judgment)
        elif frame in {"5m", "15m"}:
            _setups(row, books, cutoff)

    _level_evidence(rows, option_map, cutoff)
    if bars is None:
        # A sealed quote is a single close; it cannot reconstruct a candle or prove a series endpoint.
        quotes = [(b.get("execution_numbers") or {}) for b in books]
        sync = option_map.get("sync_basis") or {}
        points = [(q.get("live_quote_at"), q.get("live_spot_price")) for q in quotes]
        points.append((sync.get("spot_quote_at"), sync.get("spot_price")))
        seen = [(utc(at), price) for at, price in points if at and price is not None and utc(at) <= cutoff]
        if seen:
            at, price = max(seen, key=lambda item: item[0])
            rows["5m"]["evidence"].append(f"批内记录的 5m 收盘价 {float(price):.2f}，时间 {_iso(at)}。")
            if not rows["5m"]["judgment"]:
                rows["5m"]["judgment"] = "已封存单点收盘价"
    return dict(
        schema_version="intraday_plan.pa.v1", batch_id=batch_id, as_of=_iso(cutoff),
        origin="historical_projection" if bars is None else "frozen", timeframes=list(rows.values()),
    )
