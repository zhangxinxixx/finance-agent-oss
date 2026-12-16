"""Replay closed spot bars against the zones visible at a research cutoff."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Context, Decimal, localcontext
from typing import Any


def _utc(value: datetime | str) -> datetime:
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return stamp.astimezone(UTC)


def _evaluate(level, bars, published_at, buffer):
    low, high = (Decimal(str(level[key])) for key in ("zone_low", "zone_high"))
    if low > high:
        raise ValueError("zone_low exceeds zone_high")
    role = level["initial_role"]
    if role not in {"resistance", "support", "target", "boundary"}:
        raise ValueError(f"unknown initial_role: {role}")
    # Orient neutral targets from the first approach outside the published zone.
    side = {"resistance": 1, "support": -1}.get(role)
    if side is None:
        reference = Decimal(str(level["reference_price"]))
        if reference < low:
            side = 1
        elif reference > high:
            side = -1
    state = "UNTOUCHED"
    changed_at = published_at
    first_touch = None
    touches = 0
    traversed = False
    pending_touch = False
    for at, opening, bottom, top, close in bars:
        if at < published_at:
            continue
        touched = bottom <= high and top >= low
        if touched:
            touches += 1
            first_touch = first_touch or at
        if side is None:
            if opening < low:
                side = 1
            elif opening > high:
                side = -1
            else:
                # A bar starting inside supplies no evidence of approach direction.
                side = 1 if close < low else -1 if close > high else None
                continue

        # In oriented coordinates a confirmed break is always above the far edge.
        near, far = (low, high) if side == 1 else (-high, -low)
        end = side * close
        extreme = top if side == 1 else -bottom
        broken = state in {"BROKEN_AWAITING_RETEST", "RETESTED_HELD"}
        next_state = state
        if broken:
            if end < near:
                next_state = "SWEPT_RECLAIMED"
            elif touched and end > far:
                next_state = "RETESTED_HELD"
        elif end > far + buffer:
            next_state = "BROKEN_AWAITING_RETEST"
        elif touched and extreme > far and end <= far:
            next_state = "SWEPT_RECLAIMED"
        elif (touched or pending_touch) and end < near:
            next_state = "TESTED_REJECTED"

        # A cleared target stays spent, even after a later reclaim, gap past zone, or another test.
        traversed |= end > far + buffer or extreme > far
        pending_touch = (touched or pending_touch) and near <= end <= far and extreme <= far
        if next_state != state:
            state, changed_at = next_state, at

    return {
        **level,
        "state": state,
        "first_touched_at": first_touch,
        "state_changed_at": changed_at,
        "touch_count": touches,
    }, traversed


def evaluate_level_interactions(
    levels: Sequence[Mapping[str, Any]],
    bars_15m: Sequence[Mapping[str, Any]],
    as_of: datetime,
    break_buffer: Decimal = Decimal("0.00"),
) -> dict[str, list[dict[str, Any]]]:
    """Classify published levels, preserving input order within each partition.

    Count one touch per intersecting bar. A close inside without a resolved
    rejection keeps the last confirmed state. Gaps can break a level without
    recording a wick touch. Equal close/publication/cutoff times are eligible.
    """
    cutoff = _utc(as_of)
    if break_buffer < 0:
        raise ValueError("break_buffer must be nonnegative")
    versions = {}
    for bar in bars_15m:
        at = _utc(bar["close_at"])
        available = at if bar.get("available_at") is None else _utc(bar["available_at"])
        if at <= cutoff and available <= cutoff:
            values = tuple(Decimal(str(bar[k])) for k in ("open", "low", "high", "close"))
            versions.setdefault(at, {}).setdefault(available, set()).add(values)
    bars = []
    for at, history in sorted(versions.items()):
        latest = history[max(history)]
        if len(latest) != 1:
            raise ValueError(f"conflicting 15m bars at {at.isoformat()}")
        bars.append((at, *next(iter(latest))))
    result = {"active_levels": [], "traversed_levels": []}
    with localcontext(Context(prec=50)):
        for level in levels:
            published_at = _utc(level["published_at"])
            if published_at <= cutoff:
                record, traversed = _evaluate(level, bars, published_at, break_buffer)
                result["traversed_levels" if traversed else "active_levels"].append(record)
    return result
