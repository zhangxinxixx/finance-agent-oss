import json
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import localcontext
from zoneinfo import ZoneInfo

import pytest

from apps.features.research.gold_period import build_period_evidence
from apps.features.research.gold_weekly_comparisons import build_weekly_comparisons

PRIOR_FRIDAY = "2026-12-04"
MONDAY = "2026-12-07"
TUESDAY = "2026-12-08"
WEDNESDAY = "2026-12-09"
THURSDAY = "2026-12-10"
FRIDAY = "2026-12-11"
NY = ZoneInfo("America/New_York")


def _bar(day, price, clock="17:00"):
    end = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=NY)
    fact = int(end.timestamp())
    return {
        "open_at": (end - timedelta(minutes=5)).isoformat(),
        "close_at": end.isoformat(),
        "retrieved_at": end.isoformat(),
        "o": price,
        "h": price,
        "l": price,
        "c": price,
        "fact": fact,
        "sha256": f"{fact:064x}",
    }


def _price(*bars):
    cutoff = datetime.fromisoformat(f"{FRIDAY}T20:00").replace(tzinfo=NY)
    return build_period_evidence(bars, date.fromisoformat(FRIDAY), "weekly", cutoff)


def _series(*points):
    return {"history": [{"date": day, "value": value} for day, value in points]}


def test_daily_price_evidence_cannot_be_labeled_as_weekly():
    cutoff = datetime.fromisoformat(f"{FRIDAY}T20:00").replace(tzinfo=NY)
    price = build_period_evidence([], date.fromisoformat(FRIDAY), "daily", cutoff)

    with pytest.raises(ValueError, match="weekly price evidence required"):
        build_weekly_comparisons(price, {})


def test_weekly_and_adjacent_gold_windows_are_exact_decimal_and_serializable():
    price = _price(
        _bar(PRIOR_FRIDAY, "3000.10"),
        _bar(MONDAY, "3001.10"),
        _bar(TUESDAY, "3000.10"),
        _bar(WEDNESDAY, "3002.10"),
        _bar(THURSDAY, "2999.90"),
        _bar(FRIDAY, "3000.00"),
    )
    observations = {"DGS2": _series((FRIDAY, 4.74), (PRIOR_FRIDAY, 4.79))}
    original = deepcopy((price, observations))

    with localcontext() as context:
        context.prec = 4
        result = build_weekly_comparisons(price, observations)

    assert (price, observations) == original
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["gold_source"] == {
        "source_key": "twelvedata_xauusd_5m",
        "price_fields": ["price.baseline.scheduled_1700_close", "price.sessions[].scheduled_1700_close"],
        "timezone": "America/New_York",
        "close_time": "17:00",
        "unit": "USD/oz",
        "change_unit": "USD/oz",
        "change_pct_unit": "%",
    }
    weekly = result["weekly"]
    assert (weekly["start_date"], weekly["end_date"]) == (PRIOR_FRIDAY, FRIDAY)
    assert weekly["gold"] == {"start": "3000.1", "end": "3000", "change": "-0.1", "change_pct": "-0.003333"}
    daily = result["adjacent_sessions"]
    assert [(w["start_date"], w["end_date"]) for w in daily] == [
        (PRIOR_FRIDAY, MONDAY),
        (MONDAY, TUESDAY),
        (TUESDAY, WEDNESDAY),
        (WEDNESDAY, THURSDAY),
        (THURSDAY, FRIDAY),
    ]
    assert [w["gold"]["change"] for w in daily] == ["1", "-1", "2", "-2.2", "0.1"]
    assert daily[-1]["gold"]["change_pct"] == "0.003333"


def test_rates_indices_and_curves_use_their_stated_endpoint_and_change_units():
    points = {
        "DGS2": ((4.79, 4.78, 4.74), "-5", "-4"),
        "DGS10": ((5.01, 4.93, 4.88), "-13", "-5"),
        "DGS30": ((5.37, 5.3, 5.26), "-11", "-4"),
        "DFII5": ((2.73, 2.64, 2.64), "-9", "0"),
        "DFII10": ((2.9, 2.8, 2.79), "-11", "-1"),
        "DFII30": ((3.26, 3.18, 3.17), "-9", "-1"),
        "T10YIE": ((2.11, 2.13, 2.09), "-2", "-4"),
        "BAMLH0A0HYM2": ((3.55, 3.65, 3.76), "21", "11"),
        "DXY": ((104.95, 105.67, 105.493), "0.543", "-0.177"),
        "DTWEXBGS": ((124.6154, 124.59, 124.5892), "-0.0262", "-0.0008"),
        "VIXCLS": ((21.67, 26.23, 20.73), "-0.94", "-5.5"),
    }
    observations = {
        key: _series(*zip((PRIOR_FRIDAY, THURSDAY, FRIDAY), values, strict=True))
        for key, (values, _, _) in points.items()
    }

    result = build_weekly_comparisons(_price(), observations)

    weekly = result["weekly"]["observations"]
    friday = result["adjacent_sessions"][-1]["observations"]
    for key, (_, weekly_change, friday_change) in points.items():
        assert weekly[key]["change"] == weekly_change
        assert friday[key]["change"] == friday_change
        assert result["observation_series"][key]["observation_keys"] == [key]
    assert weekly["DGS10-DGS2"] == {"start": "22", "end": "14", "change": "-8"}
    assert friday["DGS10-DGS2"] == {"start": "15", "end": "14", "change": "-1"}
    assert weekly["DGS30-DGS10"] == {"start": "36", "end": "38", "change": "2"}
    assert friday["DGS30-DGS10"] == {"start": "37", "end": "38", "change": "1"}
    assert result["observation_series"]["DGS10-DGS2"] == {
        "observation_keys": ["DGS10", "DGS2"],
        "unit": "bp",
        "change_unit": "bp",
    }
    assert result["observation_series"]["DGS2"]["unit"] == "%"
    assert result["observation_series"]["DGS2"]["change_unit"] == "bp"
    assert result["observation_series"]["VIXCLS"]["unit"] == "点"
    assert result["observation_series"]["VIXCLS"]["change_unit"] == "点"


def test_missing_endpoints_keep_dates_without_using_nearby_observations_or_gold_bars():
    price = _price(
        _bar(PRIOR_FRIDAY, "3000", "16:55"),
        _bar(WEDNESDAY, "3001"),
        _bar(THURSDAY, "3002", "16:55"),
        _bar(FRIDAY, "3999", "16:55"),
        _bar(FRIDAY, "3003"),
    )
    assert price["sessions"][-1]["comparison"]["basis"] == "same_ny_time_5m_close"
    observations = {
        "DXY": _series(("2026-12-06", 104.95), (THURSDAY, 105.67), (FRIDAY, 105.493)),
        "VIXCLS": _series((THURSDAY, 26.23)),
        "DTWEXBGS": _series((PRIOR_FRIDAY, 124.5892)),
        "DGS30": _series((THURSDAY, 5.30)),
        "DGS10": _series((FRIDAY, 4.88), (WEDNESDAY, 4.92)),
        "BAMLH0A0HYM2": _series((THURSDAY, 3.76), (FRIDAY, None)),
    }

    result = build_weekly_comparisons(price, observations)

    weekly = result["weekly"]
    friday = result["adjacent_sessions"][-1]
    assert (weekly["start_date"], weekly["end_date"]) == (PRIOR_FRIDAY, FRIDAY)
    assert (friday["start_date"], friday["end_date"]) == (THURSDAY, FRIDAY)
    for window in (weekly, friday):
        assert window["gold"] == {"start": None, "end": "3003", "change": None, "change_pct": None}
    assert weekly["observations"]["DXY"] == {"start": None, "end": "105.493", "change": None}
    assert friday["observations"]["DXY"]["change"] == "-0.177"
    assert weekly["observations"]["DTWEXBGS"] == {"start": "124.5892", "end": None, "change": None}
    assert friday["observations"]["VIXCLS"] == {"start": "26.23", "end": None, "change": None}
    assert friday["observations"]["BAMLH0A0HYM2"] == {"start": "3.76", "end": None, "change": None}
    assert friday["observations"]["DGS30-DGS10"] == {"start": None, "end": None, "change": None}


def test_funding_latest_window_uses_the_last_two_dates_common_to_all_three_rates():
    observations = {
        "SOFR": _series((THURSDAY, 4.15), (FRIDAY, 4.15), (WEDNESDAY, 3.91), (PRIOR_FRIDAY, 3.91)),
        "EFFR": _series((THURSDAY, 4.14), (WEDNESDAY, 3.89), (PRIOR_FRIDAY, 3.89)),
        "IORB": _series((FRIDAY, 4.15), (WEDNESDAY, 3.9), (THURSDAY, 4.15)),
    }

    result = build_weekly_comparisons(_price(), observations)

    assert result["latest_common_funding"] == {
        "start_date": WEDNESDAY,
        "end_date": THURSDAY,
        "observations": {
            "SOFR-IORB": {"start": "1", "end": "0", "change": "-1"},
            "EFFR-IORB": {"start": "-1", "end": "-1", "change": "0"},
        },
    }
    assert result["observation_series"]["SOFR-IORB"]["observation_keys"] == ["SOFR", "IORB"]
    assert result["weekly"]["observations"]["SOFR-IORB"] == {"start": None, "end": "0", "change": None}
    assert result["adjacent_sessions"][-1]["observations"]["EFFR-IORB"] == {
        "start": "-1",
        "end": None,
        "change": None,
    }


@pytest.mark.parametrize("iorb_day", [THURSDAY, FRIDAY])
def test_funding_one_or_no_common_date_preserves_only_available_endpoint(iorb_day):
    observations = {
        "SOFR": _series((THURSDAY, 4.15)),
        "EFFR": _series((THURSDAY, 4.14)),
        "IORB": _series((iorb_day, 4.15)),
    }

    funding = build_weekly_comparisons(_price(), observations)["latest_common_funding"]

    assert funding["start_date"] is None
    assert funding["end_date"] == (THURSDAY if iorb_day == THURSDAY else None)
    assert funding["observations"]["SOFR-IORB"] == {
        "start": None,
        "end": "0" if iorb_day == THURSDAY else None,
        "change": None,
    }
