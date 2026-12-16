"""Shared closed-bar and swing conventions for the intraday V1.0 core."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

Direction = Literal["long", "short"]
BarInputs = Sequence[Mapping[str, Any]]
M5 = timedelta(minutes=5)
M15 = timedelta(minutes=15)
H1 = timedelta(hours=1)
H4 = timedelta(hours=4)
S1_WICK_BODY_RULE = "s1_structure_wick_body.v1"


def utc(value: datetime | str) -> datetime:
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if stamp.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return stamp.astimezone(UTC)


def decimal(value: Decimal | str | int) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, str, int)):
        raise TypeError("Decimal, str or int required")
    number = value if isinstance(value, Decimal) else Decimal(value)
    if not number.is_finite():
        raise ValueError("finite Decimal required")
    return number


def sign(direction: Direction) -> int:
    return {"long": 1, "short": -1}[direction]


@dataclass(frozen=True)
class Bar:
    open_at: datetime
    close_at: datetime
    available_at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    def favorable_extreme(self, direction: Direction) -> Decimal:
        return self.high if direction == "long" else self.low

    def adverse_extreme(self, direction: Direction) -> Decimal:
        return self.low if direction == "long" else self.high


def closed_bars(rows: BarInputs, as_of: datetime, period: timedelta) -> tuple[Bar, ...]:
    """Select the latest visible revision of each closed bar in a same-source series."""
    cutoff = utc(as_of)
    versions: dict[datetime, dict[datetime, set[Bar]]] = {}
    for row in rows:
        if not row.get("is_closed", True):
            continue
        end = utc(row["close_at"])
        if end > cutoff:
            continue
        available = utc(row.get("available_at") or end)
        if available > cutoff:
            continue
        start = utc(row.get("open_time") or row.get("open_at") or (end - period))
        opening, high, low, close = (decimal(row[key]) for key in ("open", "high", "low", "close"))
        if end - start != period or not (0 < low <= min(opening, close) <= max(opening, close) <= high):
            raise ValueError("invalid bar duration or OHLC")
        available = max(end, available)
        versions.setdefault(end, {}).setdefault(available, set()).add(
            Bar(start, end, available, opening, high, low, close)
        )
    bars = []
    for end, revisions in sorted(versions.items()):
        latest = revisions[max(revisions)]
        if len(latest) != 1:
            raise ValueError(f"conflicting closed bars at {end.isoformat()}")
        bar = next(iter(latest))
        if bars and bar.open_at < bars[-1].close_at:
            raise ValueError("overlapping closed bars")
        bars.append(bar)
    return tuple(bars)


@dataclass(frozen=True)
class Swing:
    side: Literal["high", "low"]
    price: Decimal
    pivot_at: datetime
    confirmed_at: datetime
    available_at: datetime


def confirmed_swings(bars: Sequence[Bar]) -> tuple[Swing, ...]:
    """Strict 2+2 pivots with contiguous evidence. Dual pivots are ambiguous."""
    swings = []
    for index in range(2, len(bars) - 2):
        window = bars[index - 2 : index + 3]
        if any(a.close_at != b.open_at for a, b in zip(window, window[1:])):
            continue
        pivot = window[2]
        others = window[:2] + window[3:]
        high = all(pivot.high > bar.high for bar in others)
        low = all(pivot.low < bar.low for bar in others)
        if high != low:
            swings.append(
                Swing(
                    "high" if high else "low",
                    pivot.high if high else pivot.low,
                    pivot.close_at,
                    window[-1].close_at,
                    max(bar.available_at for bar in window),
                )
            )
    return tuple(swings)


def candle_body_edge(side: Literal["low", "high"], opening: Decimal, closing: Decimal) -> Decimal:
    return min(opening, closing) if side == "low" else max(opening, closing)


def spot_swing_levels(bars: Mapping[str, BarInputs], as_of: datetime) -> list[dict[str, Any]]:
    levels = []
    for frame, period in (("1h", H1), ("4h", H4)):
        sequence = closed_bars(bars[frame], as_of, period)
        by_close = {bar.close_at: bar for bar in sequence}
        for pivot in confirmed_swings(sequence)[-12:]:
            origin = by_close[pivot.pivot_at]
            levels.append(
                dict(
                    level_id=f"{frame}-{pivot.side}-{pivot.pivot_at.isoformat()}",
                    zone_low=pivot.price,
                    zone_high=pivot.price,
                    s1_body_edge=candle_body_edge(pivot.side, origin.open, origin.close),
                    s1_candle_close_at=pivot.pivot_at,
                    published_at=pivot.available_at,
                    initial_role="support" if pivot.side == "low" else "resistance",
                )
            )
    return levels
