from copy import deepcopy
from datetime import date, timedelta
from decimal import localcontext

import pytest

from apps.features.research.market_risk_releases import build_risk_releases

WEEK_END = date(2026, 12, 11)


def test_published_growth_and_employment_levels():
    series = {
        "A191RL1Q225SBEA": {"2026-07-01": "4.3", "2026-04-01": "2.2", "2027-01-01": "99"},
        "PB0000031Q225SBEA": {"2026-01-01": "7.2", "2026-07-01": "5.8"},
        "CES0000000001": {"2026-09-01": "1000", "2026-10-01": "1000.0", "2026-11-01": "994.0"},
        "LNS14000000": {"2026-10-01": "4.1", "2026-11-01": "4.0"},
    }
    original = deepcopy(series)
    result = build_risk_releases(series, week_end=WEEK_END)

    assert result["GDP"] == {
        "date": "2026-07-01",
        "value": "4.3",
        "previous_date": "2026-04-01",
        "previous_value": "2.2",
        "change": "2.1",
        "unit": "%",
        "change_unit": "pp",
        "status": "available",
        "symbols": ["A191RL1Q225SBEA"],
    }
    sales = result["PRIVATE_SALES"]
    assert (sales["value"], sales["previous_date"], sales["previous_value"], sales["change"]) == (
        "5.8",
        None,
        None,
        None,
    )
    payrolls = result["PAYROLLS"]
    assert (payrolls["date"], payrolls["previous_date"]) == ("2026-11-01", "2026-10-01")
    assert (payrolls["value"], payrolls["previous_value"], payrolls["change"]) == ("-6", "0", "-6")
    assert payrolls["unit"] == payrolls["change_unit"] == "thousands"
    assert result["UNEMPLOYMENT"]["change"] == "-0.1"
    assert series == original


@pytest.mark.parametrize(
    ("key", "symbol"),
    [
        ("CPI_YOY", "CPIAUCNS"),
        ("CPI_MOM", "CPIAUCSL"),
        ("CORE_CPI_YOY", "CPILFENS"),
        ("CORE_CPI_MOM", "CPILFESL"),
        ("ENERGY_MOM", "CPIENGSL"),
        ("PPI_YOY", "PPIFID"),
        ("PPI_MOM", "PPIFIS"),
        ("PPI_CORE_MOM", "WPSFD49116"),
        ("PCE_YOY", "PCEPI"),
        ("PCE_MOM", "PCEPI"),
        ("CORE_PCE_YOY", "PCEPILFE"),
        ("CORE_PCE_MOM", "PCEPILFE"),
    ],
)
def test_price_rates_use_exact_dates_and_designated_source(key, symbol):
    series = {
        symbol: {
            "2026-11-01": "132",
            "2025-10-01": "96",
            "2025-11-01": "110",
            "2026-09-01": "100",
            "2026-10-01": "120",
            "2027-01-01": "900",
        }
    }
    row = build_risk_releases(series, week_end=WEEK_END)[key]

    assert (row["date"], row["previous_date"]) == ("2026-11-01", "2026-10-01")
    expected = ("20", "25", "-5") if key.endswith("_YOY") else ("10", "20", "-10")
    assert (row["value"], row["previous_value"], row["change"]) == expected
    assert (row["unit"], row["change_unit"], row["symbols"], row["status"]) == ("%", "pp", [symbol], "available")


def test_missing_period_does_not_substitute_alternative_basis_or_older_rate():
    series = {
        "CPIAUCNS": {"2025-10-01": "100", "2025-12-01": "100", "2026-10-01": "117", "2026-11-01": "120"},
        "CPIAUCSL": {"2026-09-01": "98", "2026-11-01": "120"},
        "CES0000000001": {"2026-09-01": "1000", "2026-11-01": "1002"},
        "LNS14000000": {"2027-01-01": "4.0"},
    }
    result = build_risk_releases(series, week_end=WEEK_END)

    yoy = result["CPI_YOY"]
    assert (yoy["date"], yoy["value"], yoy["status"]) == ("2026-11-01", None, "unavailable")
    assert (yoy["previous_date"], yoy["previous_value"], yoy["change"]) == ("2026-10-01", "17", None)
    for key in ("CPI_MOM", "PAYROLLS", "UNEMPLOYMENT", "CORE_CPI_YOY"):
        row = result[key]
        assert row["status"] == "unavailable"
        assert (row["value"], row["previous_date"], row["previous_value"], row["change"]) == (None, None, None, None)
    assert result["UNEMPLOYMENT"]["date"] is None


def test_zero_denominator_and_zero_change_are_distinct():
    series = {
        "PCEPI": {"2026-09-01": "0", "2026-10-01": "0", "2026-11-01": "100"},
        "PCEPILFE": {"2026-09-01": "123.4", "2026-10-01": "123.4", "2026-11-01": "123.4"},
    }
    result = build_risk_releases(series, week_end=WEEK_END)
    assert result["PCE_MOM"]["status"] == "unavailable"
    assert result["PCE_MOM"]["value"] is None
    core = result["CORE_PCE_MOM"]
    assert (core["value"], core["previous_value"], core["change"], core["status"]) == ("0", "0", "0", "available")


def test_decimal_calculation_is_independent_of_callers_context():
    series = {"PCEPI": {"2025-12-01": "3", "2026-01-01": "4"}}
    with localcontext(prec=3):
        row = build_risk_releases(series, week_end=date(2026, 2, 6))["PCE_MOM"]
    assert row["value"] == "33.33333333333333333333333333333333"


def test_non_finite_observation_cannot_produce_a_release():
    with pytest.raises(ValueError, match="LNS14000000.*2026-12-01"):
        build_risk_releases({"LNS14000000": {"2026-12-01": "NaN"}}, week_end=WEEK_END)


def test_policy_ranges_compare_same_day_and_share_latest_effective_date():
    series = {
        "DFEDTARL": {
            "2026-11-11": "3.75",
            "2026-12-04": "3.75",
            "2026-12-08": "3.75",
            "2026-12-09": "4",
            "2026-12-10": "4",
            "2026-12-11": "4",
            "2026-12-12": "20",
            "2026-12-13": "30",
        },
        "DFEDTARU": {
            "2026-11-11": "4",
            "2026-12-04": "4",
            "2026-12-08": "4.00",
            "2026-12-09": "4",
            "2026-12-10": "4.25",
            "2026-12-11": "4.25",
            "2026-12-13": "40",
        },
    }
    result = build_risk_releases(series, week_end=date(2026, 12, 12))

    for key, value, previous in (("FED_LOWER", "4", "3.75"), ("FED_UPPER", "4.25", "4")):
        row = result[key]
        assert (row["date"], row["value"], row["status"]) == ("2026-12-11", value, "available")
        assert (row["previous_date"], row["previous_value"], row["change"]) == ("2026-12-04", previous, "25")
        assert (row["month_date"], row["month_change"], row["effective_date"]) == ("2026-11-11", "25", "2026-12-10")
        assert (row["unit"], row["change_unit"], row["symbols"]) == ("%", "bp", ["DFEDTARL", "DFEDTARU"])


@pytest.mark.parametrize("last_older", ["2026-12-08", "2026-12-10"])
def test_policy_gaps_do_not_supply_comparisons_or_an_unproven_effective_date(last_older):
    series = {
        "DFEDTARL": {"2026-11-11": "1", "2026-12-04": "1", last_older: "0.00", "2026-12-11": "0"},
        "DFEDTARU": {"2026-11-10": "2", "2026-12-03": "2", last_older: "0.25", "2026-12-11": "0.25"},
    }
    result = build_risk_releases(series, week_end=WEEK_END)

    assert result["FED_LOWER"]["value"] == "0"
    for key in ("FED_LOWER", "FED_UPPER"):
        row = result[key]
        assert all(
            row[field] is None
            for field in ("previous_date", "previous_value", "change", "month_date", "month_change", "effective_date")
        )


def test_policy_effective_date_requires_consecutive_paired_natural_days():
    series = {
        "DFEDTARL": {"2026-12-04": "0", "2026-12-06": "0.25", "2026-12-07": "0.25"},
        "DFEDTARU": {"2026-12-04": "0.25", "2026-12-06": "0.50", "2026-12-07": "0.50"},
    }
    cutoff = date(2026, 12, 7)
    assert build_risk_releases(series, week_end=cutoff)["FED_UPPER"]["effective_date"] is None
    series["DFEDTARL"]["2026-12-05"] = "0"
    series["DFEDTARU"]["2026-12-05"] = "0.25"
    assert build_risk_releases(series, week_end=cutoff)["FED_UPPER"]["effective_date"] == "2026-12-06"


def test_one_policy_bound_cannot_produce_a_range():
    result = build_risk_releases({"DFEDTARL": {"2026-12-11": "4"}}, week_end=WEEK_END)
    for key in ("FED_LOWER", "FED_UPPER"):
        row = result[key]
        assert row["status"] == "unavailable"
        assert all(row[field] is None for field in ("date", "value", "change", "month_change", "effective_date"))


def test_breadth_uses_calendar_month_and_exact_week_without_forward_fill():
    series = {
        "SPX_ABOVE50": {"2024-02-29": "0", "2024-03-22": "61.2", "2024-03-29": "55.7"},
        "SPX_ABOVE200": {"2024-02-29": "44", "2024-03-23": "65", "2024-03-31": "75"},
    }
    result = build_risk_releases(series, week_end=date(2024, 3, 31))

    short = result["SPX_ABOVE50"]
    assert (short["previous_date"], short["previous_value"], short["change"]) == ("2024-03-22", "61.2", "-5.5")
    assert (short["month_date"], short["month_change"], short["change_unit"]) == ("2024-02-29", "55.7", "pp")
    long = result["SPX_ABOVE200"]
    assert (long["previous_date"], long["change"], long["month_date"], long["month_change"]) == (None, None, None, None)


@pytest.mark.parametrize(
    ("key", "symbol", "day", "age"),
    [
        ("GDP", "A191RL1Q225SBEA", date(2026, 7, 1), 184),
        ("UNEMPLOYMENT", "LNS14000000", date(2026, 11, 1), 100),
        ("SPX_ABOVE50", "SPX_ABOVE50", WEEK_END, 4),
    ],
)
def test_freshness_boundaries_keep_stale_values_visible(key, symbol, day, age):
    series = {symbol: {day.isoformat(): "4.1"}}
    timely = build_risk_releases(series, week_end=day + timedelta(days=age))[key]
    stale = build_risk_releases(series, week_end=day + timedelta(days=age + 1))[key]
    assert timely["status"] == "available"
    assert (stale["status"], stale["date"], stale["value"]) == ("stale", day.isoformat(), "4.1")


def test_minimum_date_and_current_cutoff_are_inclusive():
    day = date.min.isoformat()
    result = build_risk_releases({"PCEPI": {day: "1"}, "SPX_ABOVE50": {day: "12.34"}}, week_end=date.min)
    assert result["PCE_MOM"]["value"] is None
    daily = result["SPX_ABOVE50"]
    assert (daily["date"], daily["value"], daily["previous_date"], daily["month_date"]) == (
        day,
        "12.34",
        None,
        None,
    )
