"""Strict pivots, causal alternating structure, protected direction and BOS."""

from .models import Bar, Pivot, RuleConfig, Structure, StructureEvent, fixed_decimal


def pivots(bars: tuple[Bar, ...], n: int) -> tuple[Pivot, ...]:
    found = []
    for j in range(n, len(bars) - n):
        window = bars[j - n : j + n + 1]
        others = window[:n] + window[n + 1 :]
        high = all(bars[j].high > b.high for b in others)
        low = all(bars[j].low < b.low for b in others)
        for side in ("dual",) if high and low else ("high",) if high else ("low",) if low else ():
            found.append(
                Pivot(
                    bars[j].slot.close_at,
                    window[-1].slot.close_at,
                    max(b.available_at for b in window),
                    side,
                    bars[j].high if side != "low" else bars[j].low,
                    tuple(b.ref for b in window),
                )
            )
    return tuple(found)


@fixed_decimal
def analyze_structure(bars: tuple[Bar, ...], rules: RuleConfig) -> Structure:
    """Caller has validated a complete, closed, same-source frozen prefix.

    Confirmation events are ordered by actual availability, not pivot time.
    Price events precede newly available pivots at the same instant. Destruction
    discards the old direction sequence; only new independent confirmations can
    rebuild it. DUAL_PIVOT remains evidence but never enters that sequence.
    """
    known = pivots(bars, rules.swing_n)
    events, sequence = [], []
    timeline = [(b.available_at, 0, i, b) for i, b in enumerate(bars)]
    timeline += [(p.available_at, 1, i, p) for i, p in enumerate(known)]
    trend, protection, origin = "undetermined", None, None
    reset_close = reset_available = None
    broken = set()
    for at, kind, index, item in sorted(timeline, key=lambda e: e[:3]):
        if kind == 0:
            bar = item
            if protection and protection.available_at <= at and protection.confirmed_at < bar.slot.close_at:
                destroyed = (trend == "bullish" and bar.close < protection.price - rules.bos_buffer) or (
                    trend == "bearish" and bar.close > protection.price + rules.bos_buffer
                )
                if destroyed:
                    events.append(
                        StructureEvent(
                            "structure_change_watch",
                            bar.slot.close_at,
                            at,
                            protection.pivot_at,
                            (bar.ref, *protection.refs),
                        )
                    )
                    reset_close, reset_available = bar.slot.close_at, at
                    sequence, protection, origin, trend = [], None, None, "transition"
                    continue
            if trend not in {"bullish", "bearish"} or index == 0:
                continue
            side = "high" if trend == "bullish" else "low"
            targets = [p for p in sequence if p.side == side and p.available_at <= bar.slot.open_at]
            guards = [p for p in sequence if p.side != side and p.available_at <= bar.slot.open_at]
            if not targets:
                continue
            pivot = targets[-1]
            key = (pivot.side, pivot.pivot_at)
            threshold = pivot.price + (rules.bos_buffer if side == "high" else -rules.bos_buffer)
            prior = bars[index - 1]
            if prior.available_at > at:
                continue
            crossed = prior.close <= threshold < bar.close if side == "high" else prior.close >= threshold > bar.close
            if crossed and key not in broken:
                broken.add(key)
                protection = guards[-1] if guards else None
                origin = "BOS" if protection else None
                events.append(
                    StructureEvent(
                        "BOS",
                        bar.slot.close_at,
                        at,
                        pivot.pivot_at,
                        (prior.ref, bar.ref, *pivot.refs, *(protection.refs if protection else ())),
                    )
                )
        else:
            pivot = item
            if pivot.side == "dual":
                events.append(StructureEvent("DUAL_PIVOT", pivot.confirmed_at, at, pivot.pivot_at, pivot.refs))
                continue
            if reset_close is not None and (pivot.confirmed_at <= reset_close or at <= reset_available):
                continue
            if sequence and sequence[-1].side == pivot.side:
                old = sequence[-1]
                more_extreme = pivot.price > old.price if pivot.side == "high" else pivot.price < old.price
                if not more_extreme:
                    continue
                sequence[-1] = pivot
            else:
                sequence.append(pivot)
            highs = [p for p in sequence if p.side == "high"]
            lows = [p for p in sequence if p.side == "low"]
            if len(highs) < 2 or len(lows) < 2:
                continue
            new_trend = (
                "bullish"
                if highs[-1].price > highs[-2].price and lows[-1].price > lows[-2].price
                else "bearish"
                if highs[-1].price < highs[-2].price and lows[-1].price < lows[-2].price
                else "transition"
            )
            if new_trend != trend:
                trend = new_trend
                protection = lows[-1] if trend == "bullish" else highs[-1] if trend == "bearish" else None
                origin = "INITIAL_DIRECTION" if protection else None
    return Structure(trend, protection, origin, tuple(sequence), known, tuple(events))


def direction_permission(one: Structure, four: Structure, direction: str) -> str:
    if any(
        s.trend == "undetermined" or (s.trend in {"bullish", "bearish"} and s.protection is None) for s in (one, four)
    ):
        return "UNKNOWN"
    expected = "bullish" if direction == "long" else "bearish"
    return "ALLOW" if one.trend == four.trend == expected else "OBSERVE_ONLY"
