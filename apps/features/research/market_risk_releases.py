"""Released monthly/quarterly figures, policy targets and market breadth."""

from calendar import monthrange
from collections.abc import Mapping
from datetime import date
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from itertools import pairwise

from apps.features.research.market_risk import _parse_observations

# Source symbol, months between releases, months in the rate calculation.
_PERIOD_RELEASES = {
    "GDP": ("A191RL1Q225SBEA", 3, 0),
    "PRIVATE_SALES": ("PB0000031Q225SBEA", 3, 0),
    "PAYROLLS": ("CES0000000001", 1, 1),
    "UNEMPLOYMENT": ("LNS14000000", 1, 0),
    "CPI_YOY": ("CPIAUCNS", 1, 12),
    "CPI_MOM": ("CPIAUCSL", 1, 1),
    "CORE_CPI_YOY": ("CPILFENS", 1, 12),
    "CORE_CPI_MOM": ("CPILFESL", 1, 1),
    "ENERGY_MOM": ("CPIENGSL", 1, 1),
    "PPI_YOY": ("PPIFID", 1, 12),
    "PPI_MOM": ("PPIFIS", 1, 1),
    "PPI_CORE_MOM": ("WPSFD49116", 1, 1),
    "PCE_YOY": ("PCEPI", 1, 12),
    "PCE_MOM": ("PCEPI", 1, 1),
    "CORE_PCE_YOY": ("PCEPILFE", 1, 12),
    "CORE_PCE_MOM": ("PCEPILFE", 1, 1),
}
_FED_SYMBOLS = ("DFEDTARL", "DFEDTARU")
_BREADTH_SYMBOLS = ("SPX_ABOVE50", "SPX_ABOVE200")
_MAX_PERIOD_AGE = {1: 100, 3: 184}
_MAX_DAILY_AGE = 4

_Observations = dict[date, Decimal]


def build_risk_releases(series: Mapping[str, Mapping[str, str]], *, week_end: date) -> dict:
    """Use point-in-time, same-vintage series selected upstream as of the cutoff.

    Months and quarters are labeled by their first day. GDP and private sales
    are published annualized quarterly rates. Other rates and breadth are in
    percent, with changes in pp, except policy target changes in bp. Payrolls
    and their changes are in thousands of people. Arithmetic uses 34 digits.

    Date comparisons use the latest observation on or before week_end. Daily
    baselines require the exact date seven days back or the same day of the
    prior calendar month. Policy bounds must share dates, and an effective
    date requires a change within the continuous paired daily history.
    """
    symbols = {spec[0] for spec in _PERIOD_RELEASES.values()} | set(_FED_SYMBOLS + _BREADTH_SYMBOLS)
    observations = {symbol: _parse_observations(symbol, series.get(symbol, {}), week_end) for symbol in symbols}

    with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
        releases = {
            key: _period_release(observations[symbol], symbol, week_end, period_months, rate_months, key == "PAYROLLS")
            for key, (symbol, period_months, rate_months) in _PERIOD_RELEASES.items()
        }
        lower, upper = (observations[symbol] for symbol in _FED_SYMBOLS)
        ranges = {day: (lower[day], upper[day]) for day in lower.keys() & upper.keys()}
        if any(low > high for low, high in ranges.values()):
            raise ValueError("invalid Fed policy range")
        effective = _effective_date(ranges)
        for key, bound in zip(("FED_LOWER", "FED_UPPER"), (lower, upper), strict=True):
            row = _daily_release({day: bound[day] for day in ranges}, _FED_SYMBOLS, week_end, "bp")
            releases[key] = {**row, "effective_date": _iso(effective)}
        for symbol in _BREADTH_SYMBOLS:
            releases[symbol] = _daily_release(observations[symbol], (symbol,), week_end, "pp")
    return releases


def _period_release(
    values: _Observations, symbol: str, cutoff: date, period_months: int, rate_months: int, payrolls: bool
) -> dict:
    day = max(values, default=None)
    previous_day = _months_ago(day, period_months)
    value = _period_value(values, day, rate_months, payrolls)
    previous = _period_value(values, previous_day, rate_months, payrolls)
    return _row(
        day,
        value,
        previous_day,
        previous,
        symbols=(symbol,),
        cutoff=cutoff,
        max_age=_MAX_PERIOD_AGE[period_months],
        unit="thousands" if payrolls else "%",
        change_unit="thousands" if payrolls else "pp",
    )


def _period_value(values: _Observations, day: date | None, rate_months: int, payrolls: bool) -> Decimal | None:
    if day is None or day not in values:
        return None
    value = values[day]
    if not rate_months:
        return value
    base_day = _months_ago(day, rate_months)
    if base_day is None or base_day not in values:
        return None
    base = values[base_day]
    difference = value - base
    if payrolls:
        return difference
    return difference / base * 100 if base else None


def _daily_release(values: _Observations, symbols: tuple[str, ...], cutoff: date, change_unit: str) -> dict:
    day = max(values, default=None)
    previous_day = date.fromordinal(day.toordinal() - 7) if day and day.toordinal() > 7 else None
    month_day = _months_ago(day, 1)
    value = values[day] if day else None
    previous = values.get(previous_day) if previous_day else None
    month = values.get(month_day) if month_day else None
    row = _row(
        day,
        value,
        previous_day,
        previous,
        symbols=symbols,
        cutoff=cutoff,
        max_age=_MAX_DAILY_AGE,
        unit="%",
        change_unit=change_unit,
    )
    row.update(month_date=_iso(month_day) if month is not None else None, month_change=_diff(value, month, change_unit))
    return row


def _effective_date(ranges: dict[date, tuple[Decimal, Decimal]]) -> date | None:
    for day, previous in pairwise(sorted(ranges, reverse=True)):
        if (day - previous).days != 1:
            break
        if ranges[day] != ranges[previous]:
            return day
    return None


def _months_ago(day: date | None, months: int) -> date | None:
    if day is None:
        return None
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    if year < 1 or day.day > monthrange(year, month)[1]:
        return None
    return date(year, month, day.day)


def _row(
    day: date | None,
    value: Decimal | None,
    previous_day: date | None,
    previous: Decimal | None,
    *,
    symbols: tuple[str, ...],
    cutoff: date,
    max_age: int,
    unit: str,
    change_unit: str,
) -> dict:
    status = "unavailable"
    if day is not None and value is not None:
        status = "available" if (cutoff - day).days <= max_age else "stale"
    return {
        "date": _iso(day),
        "value": _decimal_text(value),
        "previous_date": _iso(previous_day) if previous is not None else None,
        "previous_value": _decimal_text(previous),
        "change": _diff(value, previous, change_unit),
        "unit": unit,
        "change_unit": change_unit,
        "status": status,
        "symbols": list(symbols),
    }


def _diff(value: Decimal | None, previous: Decimal | None, unit: str) -> str | None:
    if value is None or previous is None:
        return None
    difference = value - previous
    return _decimal_text(difference * 100 if unit == "bp" else difference)


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
