import json
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import ROUND_UP, localcontext

import pytest

from apps.features.research.market_risk import build_risk_metrics


WEEK_END = date(2026, 12, 11)


def _thresholds(report):
    return {(item["symbol"], item["threshold"]): item for item in report["thresholds"]}


def test_weekly_snapshot_keeps_actual_baselines_and_is_json_serializable():
    series = {
        "DGS10": {"2026-12-11": "4.91", "2026-12-04": "4.89", "2026-11-12": "4.74", "2026-11-10": "4.61"},
        "DGS2": {"2026-12-11": "4.50", "2026-12-04": "4.40"},
        "BAMLH0A0HYM2": {
            "2026-12-10": "3.76",
            "2026-12-03": "3.48",
            "2026-12-09": "3.64",
            "2026-12-08": "3.60",
            "2026-12-07": "3.59",
            "2026-12-04": "3.55",
        },
        "SOFR": {"2026-12-10": "3.65", "2026-12-03": "3.68", "2026-12-11": "3.67"},
        "IORB": {"2026-12-10": "3.65", "2026-12-03": "3.65", "2026-12-09": "3.65"},
        "WRESBAL": {"2026-12-09": "2992.295", "2026-12-02": "2905.422", "2026-11-11": "2800"},
        "WTREGEN": {"2026-12-09": "867.519", "2026-12-02": "962.700"},
    }
    original = deepcopy(series)
    with localcontext() as context:
        context.prec = 3
        context.rounding = ROUND_UP
        report = build_risk_metrics(series, week_end=WEEK_END)

    assert series == original
    assert json.loads(json.dumps(report, allow_nan=False)) == report
    assert report["week_end"] == "2026-12-11"
    metrics = report["metrics"]
    assert metrics["DGS10"]["month_date"] == "2026-11-12"
    assert metrics["DGS10"]["month_value"] == "4.74"
    assert metrics["DGS10"]["month_change"] == "17"
    assert metrics["BAMLH0A0HYM2"] == {
        "date": "2026-12-10",
        "value": "3.76",
        "week_date": "2026-12-03",
        "week_value": "3.48",
        "week_change": "28",
        "month_date": None,
        "month_value": None,
        "month_change": None,
        "change_unit": "bp",
        "status": "available",
    }
    assert metrics["10Y2Y"]["value"] == "41"
    assert metrics["10Y2Y"]["week_change"] == "-8"
    assert metrics["SOFR_IORB"]["value"] == "0"
    assert metrics["SOFR_IORB"]["week_value"] == "3"
    assert metrics["SOFR_IORB"]["week_change"] == "-3"
    assert metrics["SOFR_IORB"]["change_unit"] == "bp"
    assert report["derived_series"]["SOFR_IORB"] == {"2026-12-03": "3", "2026-12-10": "0"}
    assert metrics["WRESBAL"]["value"] == "2992.295"
    assert metrics["WRESBAL"]["week_value"] == "2905.422"
    assert metrics["WRESBAL"]["week_change"] == "86.873"
    assert metrics["WRESBAL"]["month_date"] == "2026-11-11"
    assert metrics["WRESBAL"]["month_change"] == "192.295"
    assert metrics["WTREGEN"]["value"] == "867.519"
    assert metrics["WTREGEN"]["week_value"] == "962.7"
    assert metrics["WTREGEN"]["week_change"] == "-95.181"
    assert _thresholds(report)["BAMLH0A0HYM2", "3.5"] == {
        "symbol": "BAMLH0A0HYM2",
        "op": ">=",
        "threshold": "3.5",
        "triggered": True,
        "observations": 5,
        "start_date": "2026-12-04",
        "end_date": "2026-12-10",
    }
    assert all(item["symbol"] != "SOFR_IORB" for item in report["thresholds"])


@pytest.mark.parametrize(
    ("symbol", "day", "base", "level", "baseline", "unit", "delta"),
    [
        ("DFII10", "2026-12-11", "2026-12-04", "-0.01", "-0.03", "bp", "2"),
        ("BAMLC0A0CM", "2026-12-11", "2026-12-04", "1.19", "1.20", "bp", "-1"),
        ("DTWEXBGS", "2026-12-10", "2026-12-03", "122.4", "120", "%", "2"),
        ("SPX", "2026-12-11", "2026-12-04", "5580", "6000", "%", "-7"),
        ("VIXCLS", "2026-12-11", "2026-12-04", "21.2", "20", "points", "1.2"),
        ("GC_DEC", "2026-12-11", "2026-12-04", "4080", "4000", "%", "2"),
        ("H41_PRIMARY", "2026-12-09", "2026-12-02", "11", "9.9", "usd_bn", "1.1"),
        ("DIESEL", "2026-12-07", "2026-11-30", "3.29", "3.21", "usd", "0.08"),
        ("DEBT", "2026-12-10", "2026-12-03", "3.85e4", "38480.1", "usd_bn", "19.9"),
        ("ICSA", "2026-12-05", "2026-11-28", "216000", "217000", "people", "-1000"),
        ("CCSA", "2026-11-28", "2026-11-21", "1900000", "1890000", "people", "10000"),
    ],
)
def test_change_unit_uses_the_series_observation_date(symbol, day, base, level, baseline, unit, delta):
    metrics = build_risk_metrics({symbol: {day: level, base: baseline}}, week_end=WEEK_END)["metrics"]
    assert metrics[symbol]["status"] == "available"
    assert metrics[symbol]["week_date"] == base
    assert metrics[symbol]["change_unit"] == unit
    assert metrics[symbol]["week_change"] == delta


def test_daily_month_end_is_clamped_and_weekly_baselines_require_exact_dates():
    series = {
        "SPX": {"2026-07-31": "6000", "2026-06-30": "4800", "2026-07-01": "5000"},
        "WRESBAL": {"2026-07-29": "3000", "2026-07-23": "2990", "2026-07-01": "2900", "2026-06-29": "2800"},
    }
    metrics = build_risk_metrics(series, week_end=date(2026, 7, 31))["metrics"]
    assert metrics["SPX"]["month_date"] == "2026-06-30"
    assert metrics["SPX"]["month_change"] == "25"
    assert metrics["WRESBAL"]["week_date"] is None
    assert metrics["WRESBAL"]["week_change"] is None
    assert metrics["WRESBAL"]["month_date"] == "2026-07-01"
    assert metrics["WRESBAL"]["month_change"] == "100"


def test_missing_inputs_and_future_observations_do_not_supply_baselines_or_spreads():
    series = {
        "SOFR": {"2026-12-10": "3.67", "2026-11-25": "3.68"},
        "IORB": {"2026-12-11": "3.65", "2026-11-24": "3.65"},
        "SOFR_IORB": {"2026-12-10": "100"},
        "BRENT_SETTLE": {"2026-12-12": "120"},
        "SPX": {"2026-12-11": "100", "2026-12-04": "0", "2026-12-12": "NaN"},
        "CRE": {"2026-10-01": "1.8", "2026-07-01": "1.7"},
    }
    report = build_risk_metrics(series, week_end=WEEK_END)
    metrics = report["metrics"]
    for symbol in ("SOFR_IORB", "10Y2Y", "BRENT_SETTLE", "DGS2"):
        assert metrics[symbol]["status"] == "unavailable"
        assert all(value is None for key, value in metrics[symbol].items() if key not in {"change_unit", "status"})
    assert report["derived_series"] == {"SOFR_IORB": {}, "10Y2Y": {}}
    assert _thresholds(report)["BRENT_SETTLE", "110"]["triggered"] is None
    assert metrics["SOFR"]["week_date"] is None
    assert metrics["SOFR"]["month_date"] is None
    assert metrics["SPX"]["date"] == "2026-12-11"
    assert metrics["SPX"]["week_date"] == "2026-12-04"
    assert metrics["SPX"]["week_value"] == "0"
    assert metrics["SPX"]["week_change"] is None
    assert metrics["CRE"]["status"] == "available"
    assert metrics["CRE"]["value"] == "1.8"
    assert metrics["CRE"]["change_unit"] == "pp"
    assert metrics["CRE"]["week_date"] is None
    assert metrics["CRE"]["month_date"] is None


def test_threshold_equality_and_streaks_stop_at_missing_observations():
    report = build_risk_metrics(
        {
            "DGS10": {"2026-12-11": "5", "2026-12-08": "5.10", "2026-12-07": "5.11"},
            "DFII10": {"2026-12-11": "2.6", "2026-12-10": "2.59", "2026-12-09": "2.7"},
            "BAMLH0A0HYM2": {"2026-12-11": "4.5", "2026-12-10": "3.5", "2026-12-09": "3.2"},
            "WRESBAL": {"2026-12-09": "2800", "2026-12-02": "2700"},
            "BRENT_SETTLE": {"2026-12-07": "110", "2026-12-03": "111", "2026-11-25": "112"},
        },
        week_end=WEEK_END,
    )
    thresholds = _thresholds(report)
    assert {key: row["observations"] for key, row in thresholds.items()} == {
        ("DGS10", "5"): 1,
        ("DFII10", "2.6"): 1,
        ("BAMLH0A0HYM2", "3.2"): 3,
        ("BAMLH0A0HYM2", "3.5"): 2,
        ("BAMLH0A0HYM2", "4.5"): 1,
        ("WRESBAL", "2800"): 0,
        ("BRENT_SETTLE", "110"): 2,
    }
    assert thresholds["BRENT_SETTLE", "110"]["start_date"] == "2026-12-03"
    assert thresholds["WRESBAL", "2800"]["op"] == "<"
    assert thresholds["WRESBAL", "2800"]["triggered"] is False
    assert thresholds["WRESBAL", "2800"]["start_date"] is None
    assert thresholds["WRESBAL", "2800"]["end_date"] is None


def test_weekly_threshold_streak_stops_after_a_skipped_week():
    series = {"WRESBAL": {"2026-12-09": "2700", "2026-12-02": "2700", "2026-11-18": "2700"}}
    threshold = _thresholds(build_risk_metrics(series, week_end=WEEK_END))["WRESBAL", "2800"]
    assert threshold["triggered"] is True
    assert threshold["observations"] == 2
    assert threshold["start_date"] == "2026-12-02"
    assert threshold["end_date"] == "2026-12-09"


@pytest.mark.parametrize(("symbol", "age_days"), [("DGS10", 4), ("WRESBAL", 7), ("CCSA", 14), ("CRE", 184)])
def test_last_current_day_and_first_stale_day(symbol, age_days):
    for extra, status in ((0, "available"), (1, "stale")):
        latest = (WEEK_END - timedelta(days=age_days + extra)).isoformat()
        report = build_risk_metrics({symbol: {latest: "27"}}, week_end=WEEK_END)
        assert report["metrics"][symbol]["status"] == status
        assert report["metrics"][symbol]["date"] == latest
        assert report["metrics"][symbol]["value"] == "27"
        if symbol in {"DGS10", "WRESBAL"}:
            threshold = next(row for row in report["thresholds"] if row["symbol"] == symbol)
            assert threshold["triggered"] is (True if extra == 0 else None)
            assert threshold["observations"] == (1 if extra == 0 else 0)


@pytest.mark.parametrize("week_end", [date(2026, 12, 10), datetime(2026, 12, 11), "2026-12-11"])
def test_week_end_requires_a_friday_date(week_end):
    with pytest.raises(ValueError, match="Friday date"):
        build_risk_metrics({}, week_end=week_end)


@pytest.mark.parametrize("raw", ["NaN", "sNaN", "Infinity", "-Inf", ".", "invalid", "5__0", 4.25, True, None])
def test_invalid_in_scope_values_raise(raw):
    with pytest.raises(ValueError, match="DGS10 on 2026-12-11 requires a finite decimal string"):
        build_risk_metrics({"DGS10": {"2026-12-11": raw}}, week_end=WEEK_END)


@pytest.mark.parametrize("raw", ["2026-02-30", "20261211", "2026-W50-5", date(2026, 12, 11)])
def test_invalid_observation_dates_raise(raw):
    with pytest.raises(ValueError, match="DGS10 has an invalid observation date"):
        build_risk_metrics({"DGS10": {raw: "5"}}, week_end=WEEK_END)
