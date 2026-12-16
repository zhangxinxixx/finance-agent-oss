"""Event-time research on completed UTC quarter hours."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from math import fsum, isfinite, log
from statistics import correlation

MINUTE = timedelta(minutes=1)
WINDOW = 15 * MINUTE
LAGS_MINUTES = tuple(range(-60, 61, 15))
Bar = tuple[datetime, float, float]
Series = dict[datetime, float]


def _utc(stamp: datetime) -> datetime:
    if stamp.utcoffset() is None:
        raise ValueError("timestamps must carry a time zone")
    return stamp.astimezone(UTC)


def _floor_quarter(stamp: datetime) -> datetime:
    return stamp.replace(minute=stamp.minute // 15 * 15, second=0, microsecond=0)


def _complete_windows(rows: Iterable[Bar], bar_minutes: int):
    if bar_minutes not in (1, 5, 15):
        raise ValueError("input candles must span 1, 5 or 15 minutes")
    buckets: dict[datetime, dict[datetime, tuple[float, float]]] = defaultdict(dict)
    for stamp, first, second in rows:
        stamp = _utc(stamp)
        if stamp.second or stamp.microsecond or stamp.minute % bar_minutes:
            raise ValueError("candle open is off its UTC time grid")
        bucket = buckets[_floor_quarter(stamp)]
        if stamp in bucket:
            raise ValueError("duplicate candle open within source")
        bucket[stamp] = float(first), float(second)
    for start, components in sorted(buckets.items()):
        if len(components) == 15 // bar_minutes:
            yield start + WINDOW, [components[t] for t in sorted(components)]


def volume_deltas(rows: Iterable[Bar]) -> tuple[Series, Series]:
    """Input is (minute open, base volume, taker-buy base volume)."""
    delta, fraction = {}, {}
    for end, bars in _complete_windows(rows, 1):
        if any(not isfinite(size) or not 0 <= buy <= size for size, buy in bars):
            raise ValueError("invalid base or taker-buy volume")
        volume = fsum(size for size, _ in bars)
        delta[end] = fsum(2 * buy - size for size, buy in bars)
        if volume:
            fraction[end] = delta[end] / volume
    return delta, fraction


def reference_returns(rows: Iterable[Bar], bar_minutes: int) -> Series:
    """Log return from first open to last close of each complete window."""
    result = {}
    for end, bars in _complete_windows(rows, bar_minutes):
        opening, closing = bars[0][0], bars[-1][1]
        if not all(isfinite(price) and price > 0 for price in (opening, closing)):
            raise ValueError("reference return requires finite, positive prices")
        result[end] = log(closing / opening)
    return result


def oi_changes(rows: Iterable[tuple[datetime, float]]) -> Series:
    """Differences in native open-interest units at observed quarter-hour boundaries."""
    levels = {}
    for stamp, level in rows:
        stamp = _utc(stamp)
        if stamp == _floor_quarter(stamp):
            if stamp in levels or not isfinite(level) or level < 0:
                raise ValueError("invalid or duplicate 5m open interest")
            levels[stamp] = float(level)
    return {t: level - levels[t - WINDOW] for t, level in levels.items() if t - WINDOW in levels}


def settled_funding(rows: Iterable[tuple[datetime, float]]) -> Series:
    """Latest actual settlement in (t-15m, t], available at t without forward fill."""
    result = {}
    for stamp, rate in sorted(rows):
        stamp = _utc(stamp)
        if not isfinite(rate):
            raise ValueError("funding rate must be finite")
        start = _floor_quarter(stamp)
        result[start if stamp == start else start + WINDOW] = float(rate)
    return result


def coverage(stamps: Iterable[datetime]) -> dict:
    times = [_utc(t) for t in stamps]
    return {
        "count": len(times),
        "first_utc": min(times).isoformat() if times else None,
        "last_utc": max(times).isoformat() if times else None,
    }


def lag_correlations(
    feature: Mapping[datetime, float], returns: Mapping[datetime, float], *, min_pairs: int = 30
) -> list[dict]:
    """Pair feature(t) with return(t + lag) by timestamp, with both windows end-labelled."""
    if min_pairs < 3:
        raise ValueError("min_pairs must be at least 3")
    feature = {_utc(t): v for t, v in feature.items()}
    returns = {_utc(t): v for t, v in returns.items()}
    results = []
    for lag in LAGS_MINUTES:
        offset = lag * MINUTE
        times = sorted(t for t in feature if t + offset in returns)
        x = [feature[t] for t in times]
        y = [returns[t + offset] for t in times]
        rho, reason = None, None
        if not times:
            reason = "no_timestamp_pairs"
        elif len(times) < min_pairs:
            reason = "insufficient_pairs"
        elif min(x) == max(x) or min(y) == max(y):
            reason = "constant_series"
        else:
            rho = correlation(x, y)
        pair_coverage = coverage(times)
        results.append({
            "lag_minutes": lag, "pairs": len(times), "pearson_r": rho, "unavailable_reason": reason,
            "first_feature_end_utc": pair_coverage["first_utc"],
            "last_feature_end_utc": pair_coverage["last_utc"],
        })
    return results
