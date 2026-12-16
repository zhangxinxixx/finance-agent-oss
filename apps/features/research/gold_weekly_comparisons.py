"""Date-aligned comparisons of frozen weekly gold evidence."""

from collections.abc import Mapping
from decimal import Context, Decimal, localcontext
from itertools import pairwise

_RATES = ("DGS2", "DGS10", "DGS30", "DFII5", "DFII10", "DFII30", "T10YIE", "BAMLH0A0HYM2")
_INDICES = ("DXY", "DTWEXBGS", "VIXCLS", "SPX")
_CURVES = {"DGS10-DGS2": ("DGS10", "DGS2"), "DGS30-DGS10": ("DGS30", "DGS10")}
_FUNDING = {"SOFR-IORB": ("SOFR", "IORB"), "EFFR-IORB": ("EFFR", "IORB")}
_CLOSE = "scheduled_1700_close"


def _text(value: Decimal | None) -> str | None:
    return format(value.normalize(), "f") if value is not None else None


def _change(start: Decimal | None, end: Decimal | None, multiplier: int = 1) -> dict:
    change = (end - start) * multiplier if start is not None and end is not None else None
    return {"start": _text(start), "end": _text(end), "change": _text(change)}


def _spread(left: dict[str, Decimal], right: dict[str, Decimal]) -> dict[str, Decimal]:
    return {day: (left[day] - right[day]) * 100 for day in left.keys() & right.keys()}


def build_weekly_comparisons(price: Mapping, observations: Mapping) -> dict:
    """Compare the weekly price and observations from ``gold_period_evidence.prepare``.

    ``weekly`` is prior Friday to this Friday. ``adjacent_sessions`` starts at
    prior Friday and includes Thursday to Friday as the last window. Each
    window uses its stated dates for every series and preserves missing points.
    ``latest_common_funding`` uses the last two dates shared by SOFR, EFFR and
    IORB. Values are decimal strings, with six places for the gold return (%).
    """
    if price["cadence"] != "weekly":
        raise ValueError("weekly price evidence required")

    sessions = [price["baseline"], *price["sessions"]]
    dates = [session["trade_date"] for session in sessions]
    closes = {
        session["trade_date"]: Decimal(point["price"]) if (point := session[_CLOSE]) is not None else None
        for session in sessions
    }
    history = {
        key: {
            row["date"]: Decimal(str(row["value"]))
            for row in observations.get(key, {}).get("history", ())
            if row["value"] is not None
        }
        for key in (*_RATES, *_INDICES, "SOFR", "EFFR", "IORB")
    }
    spreads = _CURVES | _FUNDING
    source = price["source"]

    with localcontext(Context(prec=50)):
        for key, (left, right) in spreads.items():
            history[key] = _spread(history[left], history[right])

        def window(start: str, end: str) -> dict:
            start_close, end_close = closes[start], closes[end]
            gold = _change(start_close, end_close)
            gold["change_pct"] = (
                format((end_close - start_close) * 100 / start_close, ".6f")
                if start_close is not None and end_close is not None
                else None
            )
            return {
                "start_date": start,
                "end_date": end,
                "gold": gold,
                "observations": {
                    key: _change(history[key].get(start), history[key].get(end), 100 if key in _RATES else 1)
                    for key in (*_RATES, *_INDICES, *spreads)
                },
            }

        common_funding_dates = sorted(history["SOFR-IORB"].keys() & history["EFFR-IORB"].keys())
        previous = common_funding_dates[-2] if len(common_funding_dates) >= 2 else None
        latest = common_funding_dates[-1] if common_funding_dates else None
        return {
            "schema_version": "gold_weekly_comparisons.v1",
            "gold_source": {
                "source_key": source["source_key"],
                "price_fields": [f"price.baseline.{_CLOSE}", f"price.sessions[].{_CLOSE}"],
                "timezone": price["timezone"],
                "close_time": "17:00",
                "unit": source["unit"],
                "change_unit": source["unit"],
                "change_pct_unit": "%",
            },
            "observation_series": {
                **{key: {"observation_keys": [key], "unit": "%", "change_unit": "bp"} for key in _RATES},
                **{key: {"observation_keys": [key], "unit": "点", "change_unit": "点"} for key in _INDICES},
                **{
                    key: {"observation_keys": list(legs), "unit": "bp", "change_unit": "bp"}
                    for key, legs in spreads.items()
                },
            },
            "weekly": window(dates[0], dates[-1]),
            "adjacent_sessions": [window(start, end) for start, end in pairwise(dates)],
            "latest_common_funding": {
                "start_date": previous,
                "end_date": latest,
                "observations": {
                    key: _change(history[key].get(previous), history[key].get(latest)) for key in _FUNDING
                },
            },
        }
