"""Causal XAUUSD structure projection from completed bars of one source.

The projection records 15-minute swings, breaks, failures and retests. An
hourly event is a separate close through a 1-hour swing that was already
confirmed before that hour closed. It is not a follow-through of every older
15-minute swing the same close happens to be beyond. Nothing here grants
entry permission or reads TradingView, GC futures, macro, CME or account state.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from typing import Any, Mapping

from apps.features.research.price_action import analyze_bars


SCHEMA_VERSION = "xauusd_structure.v1"
EVENT_SCHEMA_VERSION = "xauusd_structure_event.v1"
_BREAK_TYPES = {"STRUCTURE_BREAK", "BOS", "CHoCH"}
_DURATION = {"15m": timedelta(minutes=15), "1h": timedelta(hours=1), "4h": timedelta(hours=4)}
_FRESH_LIMIT = _DURATION["15m"] + timedelta(seconds=75)
STANCE_LABELS = {
    "follow_candidate": "突破跟随候选",
    "retest_confirmed": "回踩确认",
    "wait": "等待",
    "veto": "否决",
    "unavailable": "未冻结",
}
KIND_LABELS = {
    "breakout_15m": "15分钟突破",
    "failed_break_15m": "跌回",
    "reclaim_15m": "收回",
    "retest_hold_15m": "回踩确认",
    "confirmation_1h": "小时确认",
}


def project_structure(
    *,
    bars_15m: list[Mapping[str, Any]],
    bars_1h: list[Mapping[str, Any]] | None,
    bars_4h: list[Mapping[str, Any]] | None,
    as_of: datetime,
    source_family: str,
) -> dict[str, Any]:
    """Project one observation from bars the caller has already closed and filtered."""

    observed_at = _as_utc(as_of)
    if not source_family:
        raise ValueError("source_family is required")
    bars = _prepare(bars_15m, "15m")
    hourly = _prepare(bars_1h or [], "1h")
    background_bars = _prepare(bars_4h or [], "4h")
    latest_close = bars[-1]["close_at"] if bars else None
    freshness = _freshness(observed_at, latest_close, has_bars=bool(bars))
    detected = _detect_15m(bars, source_family) if bars else []
    confirmations = _confirmations(hourly, source_family) if hourly else []
    events = detected + confirmations
    structure_stance, structure_reason, stance_event_id = _structure_stance(events)
    higher = _higher_timeframe(confirmations, hourly)
    background = _background(background_bars)
    if freshness != "fresh":
        stance = "wait"
        reason = "market_missing" if freshness == "missing" else "market_stale"
    else:
        stance = structure_stance
        reason = structure_reason
    status = "missing" if freshness == "missing" else "stale" if freshness == "stale" else "available"
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "source_family": source_family,
        "as_of": observed_at,
        "freshness": freshness,
        "latest_15m_close": latest_close,
        "stance": stance,
        "structure_stance": structure_stance,
        "stance_event_id": stance_event_id,
        "reason": reason,
        "entry_permission": False,
        "higher_timeframe": higher,
        "background_4h": background,
        "events": events,
    }


def event_identity(
    *,
    source_family: str,
    kind: str,
    direction: str,
    swing_open_time: datetime,
    event_open_time: datetime,
) -> str:
    payload = {
        "schema": EVENT_SCHEMA_VERSION,
        "asset": "XAUUSD",
        "source_family": source_family,
        "kind": kind,
        "direction": direction,
        "swing_open_time": _as_utc(swing_open_time).isoformat(),
        "event_open_time": _as_utc(event_open_time).isoformat(),
    }
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def evidence_hash(evidence: Mapping[str, Any]) -> str:
    return sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _detect_15m(bars: list[dict[str, Any]], source_family: str) -> list[dict[str, Any]]:
    analysis = analyze_bars(bars)
    by_close = {bar["close_time"]: bar for bar in bars}
    events: list[dict[str, Any]] = []
    for raw in analysis["events"]:
        if raw.get("type") not in _BREAK_TYPES:
            continue
        bar = by_close.get(raw.get("time"))
        swing_close = _parse_time(raw.get("pivot_time"))
        confirmed = _parse_time(raw.get("pivot_confirmed_at"))
        if bar is None or swing_close is None or confirmed is None or confirmed >= bar["close_at"]:
            continue
        direction = raw.get("direction")
        if direction not in {"bullish", "bearish"}:
            continue
        swing_open = swing_close - _DURATION["15m"]
        swing_price = _num(raw.get("price"))
        if swing_price is None:
            continue
        events.append(_event(
            source_family=source_family,
            kind="breakout_15m",
            direction=direction,
            timeframe="15m",
            lineage="15m_break",
            swing_open=swing_open,
            swing_price=swing_price,
            swing_confirmed_at=confirmed,
            bar=bar,
            structure_class=str(raw.get("type")),
            rule="strict_left2_right2_close_cross",
            series=bars,
        ))
        events.extend(_follow_through(
            bars, bar, direction, swing_open, swing_price, confirmed, source_family,
        ))
    return events


def _follow_through(
    bars: list[dict[str, Any]],
    break_bar: dict[str, Any],
    direction: str,
    swing_open: datetime,
    swing_price: float,
    confirmed_at: datetime,
    source_family: str,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    state = "follow_candidate"
    retest_open: datetime | None = None
    for bar in bars:
        if bar["open_time"] <= break_bar["open_time"]:
            continue
        close = bar["close"]
        held = close > swing_price if direction == "bullish" else close < swing_price
        failed = close <= swing_price if direction == "bullish" else close >= swing_price
        touched = bar["low"] <= swing_price if direction == "bullish" else bar["high"] >= swing_price
        if state != "veto" and failed:
            events.append(_event(
                source_family=source_family, kind="failed_break_15m", direction=direction, timeframe="15m",
                lineage="15m_follow_through",
                swing_open=swing_open, swing_price=swing_price, swing_confirmed_at=confirmed_at, bar=bar,
                structure_class=None, rule="later_15m_close_back_through_broken_swing", series=bars,
            ))
            state = "veto"
            continue
        if state == "veto" and held:
            events.append(_event(
                source_family=source_family, kind="reclaim_15m", direction=direction, timeframe="15m",
                lineage="15m_follow_through",
                swing_open=swing_open, swing_price=swing_price, swing_confirmed_at=confirmed_at, bar=bar,
                structure_class=None, rule="later_15m_close_reclaimed_broken_swing", series=bars,
            ))
            state = "follow_candidate"
            retest_open = None
            continue
        if state == "follow_candidate" and held and touched and retest_open is None:
            events.append(_event(
                source_family=source_family, kind="retest_hold_15m", direction=direction, timeframe="15m",
                lineage="15m_follow_through",
                swing_open=swing_open, swing_price=swing_price, swing_confirmed_at=confirmed_at, bar=bar,
                structure_class=None, rule="later_15m_wick_tagged_swing_and_close_held", series=bars,
            ))
            state = "retest_confirmed"
            retest_open = bar["open_time"]
    return events


def _confirmations(hourly: list[dict[str, Any]], source_family: str) -> list[dict[str, Any]]:
    """Breaks of 1h swings already confirmed before the breaking hour closed.

    The active previous high and previous low come from the same causal pivot
    rule as the 15-minute feed. One hourly close can cross that pair once. It
    does not confirm each older 15-minute swing still sitting below the close,
    and a later hour that remains beyond the same swing is not a new event.
    """

    analysis = analyze_bars(hourly)
    by_close = {bar["close_time"]: bar for bar in hourly}
    confirmations: list[dict[str, Any]] = []
    seen: set[tuple[str, datetime, datetime]] = set()
    for raw in analysis["events"]:
        if raw.get("type") not in _BREAK_TYPES:
            continue
        bar = by_close.get(raw.get("time"))
        swing_close = _parse_time(raw.get("pivot_time"))
        confirmed = _parse_time(raw.get("pivot_confirmed_at"))
        if bar is None or swing_close is None or confirmed is None or confirmed >= bar["close_at"]:
            continue
        direction = raw.get("direction")
        if direction not in {"bullish", "bearish"}:
            continue
        swing_price = _num(raw.get("price"))
        if swing_price is None:
            continue
        swing_open = swing_close - _DURATION["1h"]
        identity = (direction, swing_open, bar["open_time"])
        if identity in seen:
            continue
        seen.add(identity)
        confirmations.append(_event(
            source_family=source_family,
            kind="confirmation_1h",
            direction=direction,
            timeframe="1h",
            lineage="independent_1h_swing",
            swing_open=swing_open,
            swing_price=swing_price,
            swing_confirmed_at=confirmed,
            bar=bar,
            structure_class=str(raw.get("type")),
            rule="completed_1h_close_crosses_confirmed_1h_swing",
            series=hourly,
        ))
    return confirmations


def _higher_timeframe(confirmations: list[dict[str, Any]], hourly: list[dict[str, Any]]) -> dict[str, Any]:
    empty = {
        "status": "missing" if not hourly else "waiting",
        "bar_open_time": None,
        "bar_close_time": None,
        "swing_price": None,
        "lineage": "independent_1h_swing",
        "follows_15m": False,
    }
    if not confirmations:
        return empty
    latest = confirmations[-1]
    return {
        "status": "confirmed",
        "bar_open_time": latest["event_open_time"].isoformat(),
        "bar_close_time": latest["event_close_time"].isoformat(),
        "swing_price": latest["evidence"]["swing"]["price"],
        "direction": latest["direction"],
        "lineage": "independent_1h_swing",
        "follows_15m": False,
    }


def _background(bars: list[dict[str, Any]]) -> dict[str, Any]:
    if len(bars) < 5:
        return {"status": "missing", "trend": None, "latest_swing": None, "reason": "insufficient_completed_4h_bars"}
    analysis = analyze_bars(bars)
    pivots = analysis.get("pivots") or []
    if not pivots:
        return {"status": "missing", "trend": None, "latest_swing": None, "reason": "no_confirmed_4h_swing"}
    latest = pivots[-1]
    return {
        "status": "available",
        "trend": analysis.get("structure_trend") or "unconfirmed",
        "latest_swing": {
            "side": latest.get("side"),
            "price": _num(latest.get("price")),
            "label": latest.get("label"),
            "confirmed_at": latest.get("confirmed_at"),
        },
        "reason": None,
    }


def _structure_stance(events: list[dict[str, Any]]) -> tuple[str, str, str | None]:
    """Return the stance and the one event that last assigned it.

    The swing is the latest 15-minute break. Later follow-through on that same
    swing can replace the stance. An hourly confirmation and any other swing
    are not candidates.
    """

    breaks = [item for item in events if item["kind"] == "breakout_15m"]
    if not breaks:
        return "wait", "no_15m_swing_break", None
    latest = breaks[-1]
    swing_open = latest["evidence"]["swing"]["open_time"]
    related = [
        item for item in events
        if item["evidence"]["swing"]["open_time"] == swing_open and item["kind"] != "confirmation_1h"
    ]
    stance = "follow_candidate"
    reason = "breakout_15m"
    chosen = latest
    for item in related:
        if item["kind"] == "failed_break_15m":
            stance, reason, chosen = "veto", "failed_break_15m", item
        elif item["kind"] == "reclaim_15m":
            stance, reason, chosen = "follow_candidate", "reclaim_15m", item
        elif item["kind"] == "retest_hold_15m" and stance != "veto":
            stance, reason, chosen = "retest_confirmed", "retest_hold_15m", item
    return stance, reason, chosen.get("event_id")


def event_rule(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministic trigger and reversal text. This is not a model opinion."""

    kind = str(evidence.get("kind") or "")
    swing = evidence.get("swing") if isinstance(evidence.get("swing"), Mapping) else {}
    bar = evidence.get("bar") if isinstance(evidence.get("bar"), Mapping) else {}
    side = "前高" if swing.get("side") == "high" else "前低" if swing.get("side") == "low" else "摆动"
    price = swing.get("price")
    close = bar.get("close")
    when = bar.get("close_time")
    confirmed = swing.get("confirmed_at")
    if kind == "breakout_15m":
        trigger = f"15分钟收盘在 {when} 以 {close} 越过当时已确认的{side} {price}（该摆动确认于 {confirmed}）。"
        reversal = ["其后任一15分钟收盘回到该摆动另一侧，则这次突破的跟随候选失效。"]
    elif kind == "failed_break_15m":
        trigger = f"15分钟收盘在 {when} 以 {close} 回到已突破{side} {price} 的另一侧。这是15分钟跟进，不是小时确认。"
        reversal = ["其后15分钟收盘重新回到突破方向，则该跌回不再否决跟随。"]
    elif kind == "reclaim_15m":
        trigger = f"15分钟收盘在 {when} 以 {close} 重新站回{side} {price} 的突破一侧。"
        reversal = ["其后15分钟收盘再次回到该摆动另一侧，则这次收回失效。"]
    elif kind == "retest_hold_15m":
        trigger = f"15分钟在 {when} 以影线触及{side} {price}，收盘 {close} 仍留在突破一侧。"
        reversal = ["其后15分钟收盘回到该摆动另一侧，则回踩确认失效。"]
    elif kind == "confirmation_1h":
        trigger = (
            f"1小时收盘在 {when} 以 {close} 越过当时已确认的1小时{side} {price}"
            f"（该小时摆动确认于 {confirmed}）。这是独立的小时结构，不是对更早15分钟摆动的跟进。"
        )
        reversal = ["其后1小时收盘回到该1小时摆动另一侧时，这次小时突破不再成立。它不改变15分钟跟随状态，也不授予交易资格。"]
    else:
        trigger = "未识别的结构事件，不推断触发依据。"
        reversal = ["缺少对应规则时不补造改判条件。"]
    return {"trigger_basis": trigger, "reversal_conditions": reversal, "entry_permission": False}


def _event(
    *,
    source_family: str,
    kind: str,
    direction: str,
    timeframe: str,
    lineage: str,
    swing_open: datetime,
    swing_price: float,
    swing_confirmed_at: datetime,
    bar: dict[str, Any],
    structure_class: str | None,
    rule: str,
    series: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    related = series or []
    swing_bar = next((item for item in related if item["open_time"] == swing_open), None)
    confirm_bar = next((item for item in related if item["close_at"] == swing_confirmed_at), None)
    swing = {
        "open_time": swing_open.isoformat(),
        "price": swing_price,
        "side": "high" if direction == "bullish" else "low",
        "confirmed_at": swing_confirmed_at.isoformat(),
    }
    swing.update(_version_fields(swing_bar))
    confirmation = _version_fields(confirm_bar)
    if confirmation:
        swing["confirmation_version"] = confirmation
    candle = {
        "open_time": bar["open_time"].isoformat(),
        "close_time": bar["close_at"].isoformat(),
        "open": _num(bar["open"]),
        "high": _num(bar["high"]),
        "low": _num(bar["low"]),
        "close": _num(bar["close"]),
    }
    candle.update(_version_fields(bar))
    evidence = {
        "schema_version": "xauusd_structure_evidence.v2",
        "kind": kind,
        "direction": direction,
        "timeframe": timeframe,
        "lineage": lineage,
        "follows_15m": lineage == "15m_follow_through",
        "source_family": source_family,
        "instrument": "XAUUSD",
        "swing": swing,
        "bar": candle,
        "structure_class": structure_class,
        "rule": rule,
        "entry_permission": False,
    }
    return {
        "event_id": event_identity(
            source_family=source_family,
            kind=kind,
            direction=direction,
            swing_open_time=swing_open,
            event_open_time=bar["open_time"],
        ),
        "kind": kind,
        "direction": direction,
        "timeframe": timeframe,
        "swing_open_time": swing_open,
        "event_open_time": bar["open_time"],
        "event_close_time": bar["close_at"],
        "available_at": _known_at(bar, swing_bar, confirm_bar),
        "evidence": evidence,
        "evidence_hash": evidence_hash(evidence),
    }


def _prepare(bars: list[Mapping[str, Any]], timeframe: str) -> list[dict[str, Any]]:
    prepared = []
    for bar in bars:
        open_time = _as_utc(bar.get("open_time"))
        item = {
            "open_time": open_time,
            "close_time": (open_time + _DURATION[timeframe]).isoformat(),
            "close_at": open_time + _DURATION[timeframe],
            "open": float(bar["open"]),
            "high": float(bar["high"]),
            "low": float(bar["low"]),
            "close": float(bar["close"]),
        }
        if bar.get("available_at") is not None:
            item["available_at"] = _as_utc(bar.get("available_at"))
        for key in ("source", "version_sha256", "warehouse_fact_id"):
            if bar.get(key) is not None:
                item[key] = bar.get(key)
        prepared.append(item)
    prepared.sort(key=lambda item: item["open_time"])
    return prepared


def _version_fields(bar: dict[str, Any] | None) -> dict[str, Any]:
    if not bar or not bar.get("version_sha256"):
        return {}
    available = bar.get("available_at")
    fields = {
        "source": bar.get("source"),
        "version_sha256": bar.get("version_sha256"),
        "warehouse_fact_id": bar.get("warehouse_fact_id"),
        "available_at": available.isoformat() if isinstance(available, datetime) else available,
    }
    return {key: value for key, value in fields.items() if value is not None}


def _known_at(bar: dict[str, Any], swing_bar: dict[str, Any] | None, confirm_bar: dict[str, Any] | None) -> datetime:
    """Availability is the latest close or source-version time used by this event."""

    moments = [bar["close_at"]]
    for item in (bar, swing_bar, confirm_bar):
        stamp = item.get("available_at") if item else None
        if isinstance(stamp, datetime):
            moments.append(_as_utc(stamp))
    return max(moments)


def _freshness(as_of: datetime, latest_close: datetime | None, *, has_bars: bool) -> str:
    if not has_bars or latest_close is None:
        return "missing"
    if as_of - latest_close > _FRESH_LIMIT:
        return "stale"
    return "fresh"


def _as_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = _parse_time(value)
    if parsed is None or parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
    return parsed.astimezone(UTC)


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in {float("inf"), float("-inf")}:
        return None
    return float(format(number, ".8f"))
