from copy import deepcopy
from datetime import datetime, timezone

import pytest

from apps.api.services.gold_market_evidence import cme_structure


NOW = datetime(2026, 12, 12, 15, tzinfo=timezone.utc)


def decision(*levels, report_p0=3745.8, trade_date="2026-12-10"):
    return {
        "status": "partial",
        "meta": {"current_trade_date": trade_date, "product": "OG"},
        "data_quality": {"cme_status": "PRELIM"},
        "price_context": {"structure_coordinate_space": "GC futures", "report_p0": report_p0},
        "source_refs": [{"name": "CME Daily Bulletin"}],
        "key_levels": list(levels),
    }


def level(strike, role, expiry="JAN27", **fields):
    return {"strike": strike, "role": role, "expiry_scope": expiry, "coordinate_space": "GC futures", **fields}


@pytest.mark.parametrize(("trade_date", "status"), [("2026-12-10", "historical"), ("2026-12-11", "reference")])
def test_nearest_walls_preserve_report_levels_and_roles(trade_date, status):
    raw = decision(
        level(4000, "primary_resistance"),
        level(3800, "secondary_resistance"),
        level(3500, "primary_support"),
        level(4050, "secondary_resistance"),
        level(3600, "secondary_support"),
        level(3700, "secondary_support", invalidation=["accepted break below 3700"]),
        level(3850, "magnet_pin"),
        level(3400, "tail_protection"),
        level(None, "gamma_flip", "aggregate", band={"lower": 3661.8, "upper": 3711.8}),
        trade_date=trade_date,
    )
    before = deepcopy(raw)
    result = cme_structure(raw, now=NOW)
    rows = result["levels"]

    assert result["status"] == status
    assert result["basis_status"] == "unvalidated"
    assert result["reference_price"] == 3745.8
    assert [(row["price"], row["role"], row["expiry"]) for row in rows] == [
        (row["strike"], row["role"], row["expiry_scope"]) for row in raw["key_levels"]
    ]
    assert [(row["price"], row["nearest"]) for row in rows if "nearest" in row] == [(3800, True), (3700, True)]
    assert all(row["nearest"] is True for row in rows if "nearest" in row)
    assert rows[5]["invalidation"] == ["accepted break below 3700"]
    assert (rows[-1]["lower"], rows[-1]["upper"]) == (3661.8, 3711.8)
    assert raw == before


def test_only_positive_strikes_on_the_report_side_of_the_wall_qualify():
    raw = decision(
        level(1950, "secondary_support", dynamic_role="retest_resistance_candidate"),
        level(2001, "primary_support"),
        level(2000, "secondary_support"),
        level(1999, "primary_resistance"),
        level(2000, "secondary_resistance"),
        level(1998, "secondary_support", coordinate_space="XAUUSD spot"),
        level(1995, "magnet_pin"),
        level(1994, "tail_protection"),
        level(2002, "volatility_hub"),
        level(0, "primary_support"),
        level(float("inf"), "secondary_resistance"),
        level(True, "secondary_support"),
        level(None, "secondary_resistance", band={"lower": 2003, "upper": 2004}),
        report_p0=2000,
    )
    raw["price_context"].update(live_p0=2100, gc_equivalent_p0=2100, basis_status="validated",
                                model_f={"JAN27": {"f_value": 1940}})

    rows = cme_structure(raw, now=NOW)["levels"]

    assert [row["price"] for row in rows if row.get("nearest") is True] == [1950]
    assert len(rows) == 9
    assert (rows[-1]["price"], rows[-1]["lower"], rows[-1]["upper"]) == (None, 2003, 2004)


def test_report_expiries_compete_at_the_same_reference_and_ties_keep_report_order():
    raw = decision(
        level(3500, "primary_support"),
        level(3700, "secondary_support", "FEB27"),
        level(3800, "primary_resistance", "FEB27"),
        level(3800, "secondary_resistance", "JAN27"),
    )

    rows = cme_structure(raw, now=NOW)["levels"]

    assert [row["expiry"] for row in rows] == ["JAN27", "FEB27", "FEB27", "JAN27"]
    assert [(row["price"], row["expiry"]) for row in rows if row.get("nearest") is True] == [
        (3700, "FEB27"), (3800, "FEB27")
    ]


@pytest.mark.parametrize("report_p0", [None, 0, -1, True, "3745.8", float("nan")])
def test_missing_or_invalid_report_anchor_leaves_levels_unmarked(report_p0):
    raw = decision(level(3700, "primary_support"), level(3800, "primary_resistance"), report_p0=report_p0)
    raw["price_context"].update(live_p0=3740, gc_equivalent_p0=3740, basis_status="validated")

    result = cme_structure(raw, now=NOW)

    assert result["status"] == "historical"
    assert [row["price"] for row in result["levels"]] == [3700, 3800]
    assert all("nearest" not in row for row in result["levels"])
