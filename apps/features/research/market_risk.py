"""Pure calculations for the Friday market-risk research snapshot."""

import re
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation, localcontext
from operator import ge, lt


_CHANGE_UNITS = {
    "DGS2": "bp",
    "DGS10": "bp",
    "DFII10": "bp",
    "T10YIE": "bp",
    "DTWEXBGS": "%",
    "EFFR": "bp",
    "SOFR": "bp",
    "IORB": "bp",
    "BAMLH0A0HYM2": "bp",
    "BAMLC0A0CM": "bp",
    "WRESBAL": "usd_bn",
    "WTREGEN": "usd_bn",
    "H41_RRP": "usd_bn",
    "H41_REPO": "usd_bn",
    "H41_PRIMARY": "usd_bn",
    "SPX": "%",
    "VIXCLS": "points",
    "SOX": "%",
    "SOXX": "%",
    "QQQ": "%",
    "RUT": "%",
    "XAUUSD": "%",
    "BRENT_SETTLE": "%",
    "WTI_SETTLE": "%",
    "DIESEL": "usd",
    "DEBT": "usd_bn",
    "CRE": "pp",
    "ICSA": "people",
    "CCSA": "people",
    "GC_DEC": "%",
    "10Y2Y": "bp",
    "SOFR_IORB": "bp",
}
_SPREADS = {"10Y2Y": ("DGS10", "DGS2"), "SOFR_IORB": ("SOFR", "IORB")}
_WEEKLY = {"WRESBAL", "WTREGEN", "H41_RRP", "H41_REPO", "H41_PRIMARY", "DIESEL", "ICSA", "CCSA"}
_MAX_AGE_DAYS = {**dict.fromkeys(_WEEKLY, 7), "CCSA": 14, "CRE": 184}
_DECIMAL_STRING = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_THRESHOLDS = (
    ("DGS10", ">=", "5"),
    ("DFII10", ">=", "2.6"),
    ("BAMLH0A0HYM2", ">=", "3.2"),
    ("BAMLH0A0HYM2", ">=", "3.5"),
    ("BAMLH0A0HYM2", ">=", "4.5"),
    ("WRESBAL", "<", "2800"),
    ("BRENT_SETTLE", ">=", "110"),
)

_Observations = dict[date, Decimal]


def build_risk_metrics(series: Mapping[str, Mapping[str, str]], *, week_end: date) -> dict:
    """Return dated levels, baseline values, changes, spreads and threshold streaks.

    Accept YYYY-MM-DD keys and finite decimal strings in the upstream units.
    Rate/OAS levels and thresholds use percentage values, with changes in bp.
    Spreads use bp for levels and changes. Percent changes divide by the baseline
    and are empty for a zero baseline. Arithmetic uses 34 significant digits.
    Other changes are differences in USD billions, USD, index points, or people.
    CRE is a quarterly percentage level with empty weekly and monthly fields.

    Compare each series at its own latest date on or before the Friday cutoff.
    Weekly series use exact 7/28-day baselines. Daily ones use 7 days and the
    previous calendar month, searching up to 3 days either side if needed,
    with the later day preferred in a tie. Daily levels expire after 4 days,
    weekly levels after 7, continuing claims after 14, and CRE after 184.
    Stale history stays visible. Only current observations can trigger thresholds.
    Each triggered threshold reports the inclusive dates of its current streak.
    Invalid in-scope dates or values raise ValueError.
    """
    if type(week_end) is not date or week_end.weekday() != 4:
        raise ValueError("week_end must be a Friday date")

    with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
        observations = {
            symbol: _parse_observations(symbol, series.get(symbol, {}), week_end)
            for symbol in _CHANGE_UNITS
            if symbol not in _SPREADS
        }
        for symbol, (left, right) in _SPREADS.items():
            left_values, right_values = observations[left], observations[right]
            observations[symbol] = {
                day: (left_values[day] - right_values[day]) * 100 for day in left_values.keys() & right_values.keys()
            }
        metrics = {symbol: _metric(symbol, values, week_end) for symbol, values in observations.items()}

    return {
        "week_end": week_end.isoformat(),
        "metrics": metrics,
        "derived_series": {
            symbol: {day.isoformat(): _decimal_text(value) for day, value in sorted(observations[symbol].items())}
            for symbol in _SPREADS
        },
        "thresholds": [
            _threshold(symbol, op, limit, observations[symbol], metrics[symbol]["status"] == "available")
            for symbol, op, limit in _THRESHOLDS
        ],
    }


def _parse_observations(symbol: str, rows: Mapping[str, str], week_end: date) -> _Observations:
    observations = {}
    for day_text, raw in rows.items():
        try:
            day = date.fromisoformat(day_text)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{symbol} has an invalid observation date {day_text!r}") from exc
        if day.isoformat() != day_text:
            raise ValueError(f"{symbol} has an invalid observation date {day_text!r}")
        if day > week_end:
            continue
        if not isinstance(raw, str) or not _DECIMAL_STRING.fullmatch(raw):
            raise ValueError(f"{symbol} on {day_text} requires a finite decimal string")
        try:
            value = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError(f"{symbol} on {day_text} requires a finite decimal string") from exc
        if not value.is_finite():
            raise ValueError(f"{symbol} on {day_text} requires a finite decimal string")
        observations[day] = value
    return observations


def _metric(symbol: str, values: _Observations, week_end: date) -> dict:
    day = max(values, default=None)
    value = values[day] if day is not None else None
    status = "unavailable"
    week_day = month_day = None
    if day is not None:
        status = "available" if (week_end - day).days <= _MAX_AGE_DAYS.get(symbol, 4) else "stale"
        if symbol != "CRE":
            weekly = symbol in _WEEKLY
            week_day = _baseline_date(values, day.toordinal() - 7, weekly)
            month_target = day.toordinal() - 28 if weekly else _previous_month_ordinal(day)
            month_day = _baseline_date(values, month_target, weekly)

    metric = {
        "date": day.isoformat() if day else None,
        "value": _decimal_text(value),
        "status": status,
        "change_unit": _CHANGE_UNITS[symbol],
    }
    for period, baseline_day in (("week", week_day), ("month", month_day)):
        baseline = values[baseline_day] if baseline_day else None
        metric[f"{period}_date"] = baseline_day.isoformat() if baseline_day else None
        metric[f"{period}_value"] = _decimal_text(baseline)
        metric[f"{period}_change"] = _decimal_text(_change(symbol, value, baseline))
    return metric


def _previous_month_ordinal(day: date) -> int:
    first = day.replace(day=1)
    if first == date.min:
        return 0
    previous_end = first - timedelta(days=1)
    return previous_end.replace(day=min(day.day, previous_end.day)).toordinal()


def _baseline_date(values: _Observations, target: int, weekly: bool) -> date | None:
    if target < 1:
        return None
    for offset in (0,) if weekly else (0, 1, -1, 2, -2, 3, -3):
        if target + offset >= 1:
            candidate = date.fromordinal(target + offset)
            if candidate in values:
                return candidate
    return None


def _change(symbol: str, value: Decimal | None, base: Decimal | None) -> Decimal | None:
    if value is None or base is None:
        return None
    unit = _CHANGE_UNITS[symbol]
    if unit == "%":
        return (value - base) / base * 100 if base else None
    difference = value - base
    return difference * 100 if unit == "bp" and symbol not in _SPREADS else difference


def _threshold(symbol: str, op: str, limit: str, values: _Observations, available: bool) -> dict:
    compare = ge if op == ">=" else lt
    threshold = Decimal(limit)
    triggered = start = end = None
    count = 0
    if available:
        dates = sorted(values, reverse=True)
        triggered = compare(values[dates[0]], threshold)
        if triggered:
            start = end = dates[0]
            count = 1
            for older in dates[1:]:
                if not compare(values[older], threshold) or not _consecutive(start, older, symbol in _WEEKLY):
                    break
                start = older
                count += 1

    return {
        "symbol": symbol,
        "op": op,
        "threshold": limit,
        "triggered": triggered,
        "observations": count,
        "start_date": start.isoformat() if start else None,
        "end_date": end.isoformat() if end else None,
    }


def _consecutive(newer: date, older: date, weekly: bool) -> bool:
    gap = (newer - older).days
    if weekly:
        return gap == 7
    # Allow a weekday holiday without joining a gap with several unobserved weekdays.
    return gap <= 4 and sum((older.weekday() + offset) % 7 < 5 for offset in range(1, gap)) <= 1


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if not value:
        return "0"
    formatted = format(value, "G")
    return formatted.rstrip("0").rstrip(".") if "." in formatted and "E" not in formatted else formatted
