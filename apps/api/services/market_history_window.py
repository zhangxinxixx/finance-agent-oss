"""Bounded observation-date lookbacks, independent of daily native resolution."""
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

FIXED_DAY_WINDOWS = {"30D": 30, "90D": 90}
DAILY_WINDOWS = {"1D", "1W", "1M", "3M", "6M", "1Y", *FIXED_DAY_WINDOWS}
INTRADAY_WINDOWS = {"5M", "15M", "30M", "1H", "4H"}


def history_window(*, timeframe: str, start_date: date | None = None,
                   end_date: date | None = None, as_of: datetime | None = None,
                   resolution: str = "native", now: datetime | None = None):
    now = now or datetime.now(timezone.utc)
    cutoff = as_of or now
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    cutoff = cutoff.astimezone(timezone.utc)
    if cutoff > now:
        raise ValueError("as_of must not be in the future")
    if timeframe not in DAILY_WINDOWS:
        raise ValueError("unsupported daily lookback")
    if resolution not in {"native", "1d"}:
        raise ValueError("daily history supports native/1d resolution only; no implicit aggregation")
    end = end_date or cutoff.date()
    if end > cutoff.date():
        raise ValueError("end_date must not be after as_of")
    if timeframe in FIXED_DAY_WINDOWS:
        start = end - timedelta(days=FIXED_DAY_WINDOWS[timeframe] - 1)
        if start_date is not None and start_date != start:
            raise ValueError(f"start_date must match the inclusive {timeframe} window ending at end_date")
    elif start_date is not None:
        start = start_date
    elif timeframe in {"1D", "1W"}:
        start = end - timedelta(days=(1 if timeframe == "1D" else 7) - 1)
    else:
        months = {"1M": 1, "3M": 3, "6M": 6, "1Y": 12}[timeframe]
        month_index = end.year * 12 + end.month - 1 - months
        year, month = divmod(month_index, 12)
        start = date(year, month + 1, min(end.day, monthrange(year, month + 1)[1])) + timedelta(days=1)
    if start > end or (end - start).days >= 366:
        raise ValueError("observation-date window must contain 1..366 calendar days")
    return start, end, cutoff
