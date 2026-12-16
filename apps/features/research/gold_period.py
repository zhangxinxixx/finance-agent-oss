"""Point-in-time XAU/USD summaries from a single provider's 5-minute bars."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Context, Decimal, InvalidOperation, localcontext
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

from apps.features.research.sessions import build_session_quality

_NY = ZoneInfo("America/New_York")
_DAY = timedelta(days=1)
_BAR = timedelta(minutes=5)
_SESSION_OPEN = time(18)
_SESSION_END = time(17)
_KEY_TIMES = (time(0), time(3), time(8), time(9, 30), time(12), time(15))


@dataclass(frozen=True)
class _Bar:
    close_at: datetime
    retrieved_at: datetime
    high: Decimal
    low: Decimal
    close: Decimal
    fact: int
    sha256: str

    def point(self, price: Decimal) -> dict:
        return {
            "price": format(price, "f"),
            "open_at": _ny_iso(self.close_at - _BAR),
            "close_at": _ny_iso(self.close_at),
            "retrieved_at": _ny_iso(self.retrieved_at),
            "fact": self.fact,
            "sha256": self.sha256,
        }


def _utc(value: datetime | str) -> datetime:
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return stamp.astimezone(UTC)


def _ny_iso(stamp: datetime) -> str:
    return stamp.astimezone(_NY).isoformat()


def _bar_closes(start: datetime, end: datetime) -> tuple[datetime, ...]:
    return tuple(start + i * _BAR for i in range(1, (end - start) // _BAR + 1))


def _session_closes(day: date) -> tuple[datetime, ...]:
    start = datetime.combine(day - _DAY, _SESSION_OPEN, _NY).astimezone(UTC)
    end = datetime.combine(day, _SESSION_END, _NY).astimezone(UTC)
    return _bar_closes(start, end)


def _visible_bar(row: Mapping[str, Any], grid: set[datetime], cutoff: datetime) -> _Bar | None:
    try:
        close_at = _utc(row["close_at"])
        if close_at not in grid:
            return None
        open_at = _utc(row["open_at"])
        retrieved_at = _utc(row["retrieved_at"])
        if close_at - open_at != _BAR or not close_at <= retrieved_at <= cutoff:
            return None
        opening, high, low, close = (Decimal(str(row[key])) for key in ("o", "h", "l", "c"))
        fact, digest = row["fact"], row["sha256"]
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    if not all(value.is_finite() for value in (opening, high, low, close)):
        return None
    if not (0 < low <= min(opening, close) <= max(opening, close) <= high and fact and digest):
        return None
    return _Bar(close_at, retrieved_at, high, low, close, fact, digest)


def _percent(part: Decimal, whole: Decimal) -> str:
    return format(part * 100 / whole, ".6f")


def _price_change(current: Decimal, baseline: Decimal) -> tuple[str, str]:
    change = current - baseline
    return format(change, "f"), _percent(change, baseline)


def _coverage(slots: tuple[datetime, ...], observed: list[_Bar], timezone: ZoneInfo = _NY) -> dict:
    count, expected = len(observed), len(slots)
    # Each gap ends at the next valid bar's open. The terminal boundary also exposes a missing tail.
    edges = (slots[0] - _BAR, *(bar.close_at for bar in observed), slots[-1] + _BAR) if slots else ()
    gaps = [
        {
            "start_at": left.astimezone(timezone).isoformat(),
            "end_at": (right - _BAR).astimezone(timezone).isoformat(),
            "missing_bars": (right - left) // _BAR - 1,
        }
        for left, right in pairwise(edges)
        if right - left > _BAR
    ]
    return {
        "status": "complete" if expected and count == expected else "partial" if count else "unavailable",
        "observed_bars": count,
        "expected_bars": expected,
        "pct": _percent(Decimal(count), Decimal(expected)) if expected else None,
        "missing_intervals": gaps,
    }


def _session(day: date, slots: tuple[datetime, ...], bars: dict[datetime, _Bar]) -> dict:
    start, end = slots[0] - _BAR, slots[-1]
    observed = [bars[stamp] for stamp in slots if stamp in bars]
    quality = build_session_quality({"trade_date": day.isoformat()})
    holiday = quality["calendar_entry"] if quality["day_type"] == "HOLIDAY" else None
    high = max(observed, key=lambda bar: bar.high, default=None)
    low = min(observed, key=lambda bar: bar.low, default=None)
    first, last = (observed[0], observed[-1]) if observed else (None, None)
    scheduled = bars.get(end)
    key_closes = {}
    for clock in _KEY_TIMES:
        bar = bars.get(datetime.combine(day, clock, _NY).astimezone(UTC))
        key_closes[clock.isoformat(timespec="minutes")] = bar.point(bar.close) if bar else None
    return {
        "trade_date": day.isoformat(),
        "start_at": _ny_iso(start),
        "end_at": _ny_iso(end),
        "cme_holiday": {"name": holiday["holiday_name"], "source_refs": holiday["source_refs"]} if holiday else None,
        "coverage": _coverage(slots, observed),
        "first_observed_close": first.point(first.close) if first else None,
        "last_observed_close": last.point(last.close) if last else None,
        "last_close_minutes_before_end": (end - last.close_at) // timedelta(minutes=1) if last else None,
        "scheduled_1700_close": scheduled.point(scheduled.close) if scheduled else None,
        "observed_high": high.point(high.high) if high else None,
        "observed_low": low.point(low.low) if low else None,
        "key_hour_closes": key_closes,
    }


def _comparison(slots: tuple[datetime, ...], baseline: tuple[datetime, ...], bars: dict[datetime, _Bar]) -> dict:
    last = next((stamp for stamp in reversed(slots) if stamp in bars), None)
    prior_last = next((stamp for stamp in reversed(baseline) if stamp in bars), None)
    if last is None or prior_last is None:
        reason = "session_bars_missing" if last is None else "baseline_bars_missing"
        return {"status": "unavailable", "reason": reason}

    # The earlier of the two session-relative endpoints must exist on both dates.
    lag = max(slots[-1] - last, baseline[-1] - prior_last)
    current = bars.get(slots[-1] - lag)
    previous = bars.get(baseline[-1] - lag)
    if current is None or previous is None:
        return {"status": "unavailable", "reason": "no_bar_at_aligned_endpoint"}
    change, change_pct = _price_change(current.close, previous.close)
    return {
        "status": "available",
        "basis": "scheduled_end_5m_close" if lag == timedelta(0) else "same_ny_time_5m_close",
        "ny_time": current.close_at.astimezone(_NY).strftime("%H:%M"),
        "minutes_before_session_end": lag // timedelta(minutes=1),
        "current_close": current.point(current.close),
        "baseline_close": previous.point(previous.close),
        "change": change,
        "change_pct": change_pct,
    }


def build_period_evidence(
    rows: Iterable[Mapping[str, Any]],
    trade_date: date,
    cadence: str,
    cutoff: datetime,
) -> dict:
    """Summarize PIT-selected ``spot(..., '5m', ...)`` rows for a New York trading date.

    ``sessions`` holds the target day or Monday through Friday. Each session's
    ``comparison`` uses the top-level ``baseline`` session on the same clock.
    Prices and percentages are decimal strings. Missing points are ``None``.
    """
    evidence, _ = _period_evidence(rows, trade_date, cadence, cutoff)
    return evidence


def _period_evidence(
    rows: Iterable[Mapping[str, Any]],
    trade_date: date,
    cadence: str,
    cutoff: datetime,
    *,
    asia_slots: tuple[datetime, ...] = (),
) -> tuple[dict, dict[datetime, _Bar]]:
    if cadence not in ("daily", "weekly"):
        raise ValueError("cadence must be daily or weekly")
    weekday = trade_date.weekday()
    if weekday >= 5 or (cadence == "weekly" and weekday != 4):
        raise ValueError("trade_date must be a New York weekday, or Friday for weekly cadence")
    as_of = _utc(cutoff)
    if as_of < datetime.combine(trade_date, _SESSION_END, _NY).astimezone(UTC):
        raise ValueError("cutoff must be at or after the target session's 17:00 New York end")

    if cadence == "daily":
        days = [trade_date]
        baseline_day = trade_date - (3 if weekday == 0 else 1) * _DAY
    else:
        days = [trade_date - i * _DAY for i in range(4, -1, -1)]
        baseline_day = trade_date - 7 * _DAY

    slots = {day: _session_closes(day) for day in [baseline_day, *days]}
    grid = {stamp for closes in slots.values() for stamp in closes}
    grid.update(asia_slots)
    with localcontext(Context(prec=50)):
        bars = {}
        for row in rows:
            bar = _visible_bar(row, grid, as_of)
            if bar is not None:
                bars[bar.close_at] = bar
        baseline = _session(baseline_day, slots[baseline_day], bars)
        sessions = [
            {**_session(day, slots[day], bars), "comparison": _comparison(slots[day], slots[baseline_day], bars)}
            for day in days
        ]
    evidence = {
        "schema_version": "gold_period_evidence.v1",
        "cadence": cadence,
        "trade_date": trade_date.isoformat(),
        "cutoff": _ny_iso(as_of),
        "timezone": _NY.key,
        "source": {
            "source_key": "twelvedata_xauusd_5m",
            "provider": "Twelve Data",
            "symbol": "XAU/USD",
            "timeframe": "5m",
            "unit": "USD/oz",
        },
        "methodology": [
            "纽约常规观察窗口为前日 18:00 至当日 17:00，只纳入截点前已收盘且已取得的完整 5 分钟 K 线。",
            "覆盖率以常规窗口为分母。CME 节假日仅供参考，现货缺段按实际观测标记。",
            "高低点限于已观测 K 线，时间为所在 K 线区间。同值取首次观测。17:00 字段是供应商现货 K 线收盘价。",
            "关键钟点使用纽约当地时间的精确收盘 K 线。日比取上一纽约工作日，周比取上周五。",
            "配对使用两日较早的末根钟点，另一日须有同钟点 K 线。配对缺失时留空。",
            "价格和百分比为十进制字符串，百分比保留六位小数。",
        ],
        "baseline": baseline,
        "sessions": sessions,
    }
    return evidence, bars


_BJT = ZoneInfo("Asia/Shanghai")


def _bjt_iso(stamp: datetime | str) -> str:
    return _utc(stamp).astimezone(_BJT).isoformat()


def build_morning_close_evidence(rows: Iterable[Mapping[str, Any]], cutoff: datetime) -> dict:
    """Project the latest elapsed NY weekday session for a BJT weekday before noon.

    ``close`` and ``prior_close`` require exact 17:00 NY bars. ``change_pct`` is
    a percentage with six decimal places. Absent values are ``None``.
    All timestamps use BJT. Dates and the key-hour labels refer to New York.
    ``next_asia_open_at_bjt`` is the regular spot reopening after this close.
    ``asia_session`` covers today's regular reopening through completed bars
    at the cutoff. Its ``end_at_bjt`` is the last expected full-bar boundary.
    With zero expected bars, the end and coverage percentage are ``None``.
    Its change compares ``last_close`` against the top-level
    ``close``; both points carry their actual closing and retrieval times.
    """
    as_of = _utc(cutoff)
    morning = as_of.astimezone(_BJT)
    if morning.weekday() >= 5 or morning.hour >= 12:
        raise ValueError("morning cutoff must be before noon on a Beijing weekday")

    ny_cutoff = as_of.astimezone(_NY)
    day = ny_cutoff.date()
    if ny_cutoff.time() < _SESSION_END:
        day -= _DAY
    while day.weekday() >= 5:
        day -= _DAY

    reopen_day = day + 2 * _DAY if day.weekday() == 4 else day
    reopen_at = datetime.combine(reopen_day, _SESSION_OPEN, _NY).astimezone(UTC)
    reopen_bjt = reopen_at.astimezone(_BJT)
    asia_start = reopen_bjt if reopen_bjt.date() == morning.date() else None
    asia_slots = _bar_closes(reopen_at, as_of) if asia_start is not None else ()

    period, bars = _period_evidence(rows, day, "daily", as_of, asia_slots=asia_slots)
    (session,) = period["sessions"]
    baseline = period["baseline"]
    source = period["source"]

    def point(value: dict | None) -> dict | None:
        if value is None:
            return None
        return {
            **value,
            **{key: _bjt_iso(value[key]) for key in ("open_at", "close_at", "retrieved_at")},
            "source": source["source_key"],
        }

    close = point(session["scheduled_1700_close"])
    prior_close = point(baseline["scheduled_1700_close"])
    paired = close is not None and prior_close is not None
    comparison = session["comparison"]
    first = session["first_observed_close"]
    last = session["last_observed_close"]
    coverage = session["coverage"]

    asia_observed = [bars[stamp] for stamp in asia_slots if stamp in bars]
    asia_high = max(asia_observed, key=lambda bar: bar.high, default=None)
    asia_low = min(asia_observed, key=lambda bar: bar.low, default=None)
    asia_last = asia_observed[-1] if asia_observed else None
    asia_change = asia_change_pct = None
    with localcontext(Context(prec=50)):
        asia_coverage = _coverage(asia_slots, asia_observed, _BJT)
        if asia_last is not None and close is not None:
            asia_change, asia_change_pct = _price_change(asia_last.close, Decimal(close["price"]))

    return {
        "schema_version": "gold_morning_close_evidence.v1",
        "source": source,
        "timezone": _BJT.key,
        "cutoff_bjt": morning.isoformat(),
        "trade_date": session["trade_date"],
        "prior_trade_date": baseline["trade_date"],
        "start_at_bjt": _bjt_iso(session["start_at"]),
        "close_at_bjt": _bjt_iso(session["end_at"]),
        "close": close,
        "prior_close": prior_close,
        "change": comparison["change"] if paired else None,
        "change_pct": comparison["change_pct"] if paired else None,
        "next_asia_open_at_bjt": reopen_bjt.isoformat(),
        "observed_start_at_bjt": _bjt_iso(first["open_at"]) if first else None,
        "observed_end_at_bjt": _bjt_iso(last["close_at"]) if last else None,
        "observed_high": point(session["observed_high"]),
        "observed_low": point(session["observed_low"]),
        "coverage": {
            **coverage,
            "missing_intervals": [
                {**gap, "start_at": _bjt_iso(gap["start_at"]), "end_at": _bjt_iso(gap["end_at"])}
                for gap in coverage["missing_intervals"]
            ],
        },
        "key_hour_closes_ny": {
            clock: point(session["key_hour_closes"][clock]) for clock in ("08:00", "09:30", "12:00", "15:00")
        },
        "asia_session": {
            "start_at_bjt": asia_start.isoformat() if asia_start is not None else None,
            "end_at_bjt": _bjt_iso(asia_slots[-1]) if asia_slots else None,
            "observed_high": point(asia_high.point(asia_high.high)) if asia_high else None,
            "observed_low": point(asia_low.point(asia_low.low)) if asia_low else None,
            "last_close": point(asia_last.point(asia_last.close)) if asia_last else None,
            "change_from_ny_close": asia_change,
            "change_pct_from_ny_close": asia_change_pct,
            "coverage": asia_coverage,
        },
    }
