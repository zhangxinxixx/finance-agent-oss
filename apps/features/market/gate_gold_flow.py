"""Aggregate completed Gate XAU_USDT contract stats in native units."""

from decimal import Context, Decimal, InvalidOperation, localcontext

_STEP = 900
_WINDOW = 24 * 60 * 60
_LEVELS = {
    "mark_price": ("mark_price", "price_change"),
    "open_interest": ("open_interest", "oi_change"),
    "top_long": ("top_long_size", "top_long_change"),
    "top_short": ("top_short_size", "top_short_change"),
    "long_users": ("long_users", "long_users_change"),
    "short_users": ("short_users", "short_users_change"),
}
_FLOWS = {
    "buy": "long_taker_size",
    "sell": "short_taker_size",
    "long_liq": "long_liq_size",
    "short_liq": "short_liq_size",
}
_FIELDS = {name: source for name, (source, _) in _LEVELS.items()} | _FLOWS
_Number = int | Decimal


def _read_number(row: dict, field: str, stamp: int) -> _Number | None:
    raw = row.get(field)
    if raw is None:
        return None
    if field == "mark_price" and type(raw) is float:
        raw = str(raw)
    try:
        number = Decimal(raw) if type(raw) in (int, str, Decimal) else None
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite() or number < 0:
        raise ValueError(f"invalid Gate {field} at {stamp}")
    if field == "mark_price":
        return number
    if number == number.to_integral_value():
        return int(number)
    if field in ("long_users", "short_users"):
        raise ValueError(f"invalid Gate {field} at {stamp}: expected a whole user count")
    return number


def _difference(current: _Number | None, previous: _Number | None) -> _Number | None:
    return current - previous if current is not None and previous is not None else None


def build_gate_flow_24h(rows: list[dict], *, end: int) -> dict:
    """Build 96 quarter hours ending at the exclusive UTC cutoff ``end``.

    Sizes are in contracts, with exact integers or decimals. Prices are decimals
    and price changes are signed in the same units. A point is observed when
    at least one of its source fields is present. Each flow total requires all
    96 values for that flow. Level totals require the preceding and final values.
    """
    if type(end) is not int or end % _STEP:
        raise ValueError("end must be Unix seconds on the 15-minute grid")
    start = end - _WINDOW
    baseline = start - _STEP
    buckets: dict[int, dict[str, _Number | None]] = {}
    for row in rows:
        stamp = row.get("time")
        if type(stamp) is not int or stamp % _STEP:
            raise ValueError(f"Gate time must be Unix seconds on the 15-minute grid: {stamp!r}")
        if baseline <= stamp < end:
            fields = {name: _read_number(row, source, stamp) for name, source in _FIELDS.items()}
            if buckets.setdefault(stamp, fields) != fields:
                raise ValueError(f"conflicting Gate rows at {stamp}")

    if not any(
        stamp >= start and any(value is not None for value in fields.values()) for stamp, fields in buckets.items()
    ):
        raise ValueError("no valid Gate observations in the 24-hour window")

    # Include every decimal place and two extra digits for summing up to 96 terms.
    numbers = [Decimal(value) for fields in buckets.values() for value in fields.values() if value is not None]
    precision = max(value.adjusted() for value in numbers) - min(value.as_tuple().exponent for value in numbers) + 3
    empty = dict.fromkeys(_FIELDS)
    opening = previous = buckets.get(baseline, empty)
    points = []
    cvd = 0
    with localcontext(Context(prec=precision)):
        for stamp in range(start, end, _STEP):
            current = buckets.get(stamp, empty)
            delta = _difference(current["buy"], current["sell"])
            cvd = cvd + delta if cvd is not None and delta is not None else None
            point = {"time": stamp, "observed": any(value is not None for value in current.values()), **current}
            point.update({change: _difference(current[name], previous[name]) for name, (_, change) in _LEVELS.items()})
            point.update(delta=delta, cvd=cvd)
            points.append(point)
            previous = current

        closing = buckets.get(end - _STEP, empty)
        totals = {change: _difference(closing[name], opening[name]) for name, (_, change) in _LEVELS.items()}
        for name in (*_FLOWS, "delta"):
            amounts = [point[name] for point in points if point[name] is not None]
            totals[name] = sum(amounts) if len(amounts) == len(points) else None

    return {
        "start": start,
        "end": end,
        "observed": sum(point["observed"] for point in points),
        "points": points,
        "totals": totals,
    }
