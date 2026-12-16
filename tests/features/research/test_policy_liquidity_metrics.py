from datetime import date, datetime
from decimal import Decimal
from copy import deepcopy

import pytest

from apps.features.research.policy_events import policy_events
from apps.features.research.policy_liquidity import (
    comparison,
    funding_distribution,
    monitor,
)
from apps.parsers.research.policy_sources import decode
from tests.parsers.research.test_policy_liquidity import PLAN, SCHEDULE


DAY = date(2026, 12, 14)
PREVIOUS = "2026-12-04"
CURRENT = "2026-12-11"


def _inputs():
    raw = {
        "sofr": {
            PREVIOUS: dict(
                rate_pct="3.91", p1_pct="3.87", p25_pct="3.88", p75_pct="3.95", p99_pct="3.98", volume_bn="3243"
            ),
            CURRENT: dict(
                rate_pct="4.13", p1_pct="4.09", p25_pct="4.10", p75_pct="4.18", p99_pct="4.22", volume_bn="3222"
            ),
        },
        "overnight": {PREVIOUS: dict(rate_pct="3.89"), CURRENT: dict(rate_pct="4.14")},
        "srf_allot": {d: dict(accepted_bn="0.001") for d in [PREVIOUS, CURRENT]},
        "borrowing": {
            "published_at": "2026-11-02T20:00:00+00:00",
            "quarters": [
                dict(quarter="2026Q4", net_borrowing_bn="618", tga_target_bn="850"),
                dict(quarter="2027Q1", net_borrowing_bn="800", tga_target_bn="1000"),
            ],
        },
        "prior_borrowing": {
            "published_at": "2026-08-03T19:00:00+00:00",
            "quarters": [dict(quarter="2026Q3"), dict(quarter="2026Q4", net_borrowing_bn="628")],
        },
        "refund": dict(
            published_at="2026-11-04T13:30:00+00:00", anchor_bn="850", anchor_month="December", peak_bn="1025"
        ),
        "tga_daily": {"2026-12-10": "805.541", "2026-12-03": "888.126"},
        "acmfile": {
            "2026-12-10": dict(fitted_pct="4.959", premium_pct="0.596", risk_neutral_pct="4.363"),
            "2026-12-03": dict(fitted_pct="5.040", premium_pct="0.651", risk_neutral_pct="4.389"),
        },
        "rmp": [
            dict(start="2026-12-14", end="2027-01-14", rmp_bn="10", reinvest_bn="12.4"),
            dict(start="2026-11-16", end="2026-12-11", rmp_bn="0", reinvest_bn="14"),
        ],
        "sched": [dict(operation="2026-12-15", settlement="2026-12-16", max_bn="4.2", segment="Bill")],
    }
    local = {
        "IORB": {PREVIOUS: "3.90", CURRENT: "4.15"},
        "WRESBAL": {"2026-12-09": "2992.295", "2026-12-02": "2905.422"},
        "WTREGEN": {"2026-12-09": "867.519", "2026-12-02": "962.700"},
        "DGS10": {"2026-10-30": "5.01", "2026-11-03": "5.02", PREVIOUS: "5.01", CURRENT: "4.88"},
    }
    return raw, local


def test_same_day_distributions_actuals_and_forward_ranges():
    raw, local = _inputs()
    before = deepcopy((raw, local))
    out = monitor(raw, local, DAY, [])
    assert before == (raw, local)
    assert out["status"] == "PARTIAL" and out["direction"] == "easing"
    assert not out["publish_allowed"] and not out["execution_ready"]
    v = out["views"]["sofr"]
    assert [Decimal(v["current"][key]) for key in ("median_bp", "tail_bp", "iqr_bp")] == [-2, 7, 8]
    assert [Decimal(v["change"][key]) for key in ("median_bp", "tail_bp", "iqr_bp")] == [-3, -1, 1]
    assert Decimal(out["views"]["effr"]["current"]["effr_bp"]) == -1
    assert Decimal(out["views"]["reserves"]["change"]["level_bn"]) == Decimal("86.873")
    t = out["treasury"]
    assert Decimal(t["next_target"]["gap_bn"]) == Decimal("44.459")
    assert t["path"]["vs_anchor_bn"] == "175"
    assert t["qra"]["revision_bn"] == "-10" and t["qra"]["increase_bn"] == "182"
    assert round(Decimal(t["qra"]["growth_pct"]), 1) == Decimal("29.4")
    assert out["plan"]["change"]["rmp_bn"] == "10"
    assert out["plan"]["schedule"][0]["accepted_bn"] is None
    assert Decimal(out["views"]["acm"]["change"]["premium_pct"]) == Decimal("-5.5")


def test_no_forward_filling_or_stale_risk_downgrade():
    raw, local = _inputs()
    local["IORB"].pop(CURRENT)
    rows = funding_distribution(raw["sofr"], raw["overnight"], local["IORB"])
    assert rows[CURRENT]["tail_bp"] is rows[CURRENT]["effr_bp"] is None
    assert Decimal(rows[CURRENT]["iqr_bp"]) == 8
    assert monitor(raw, local, DAY, [])["direction"] == "unavailable"
    raw, local = _inputs()
    out = monitor(raw, local, date(2026, 12, 20), [])
    assert out["views"]["sofr"]["stale"] and out["direction"] == "unavailable"
    assert comparison({CURRENT: {"a": "2"}, "2026-12-03": {"a": "1"}}, ["a"], DAY)["change"]["a"] is None
    with pytest.raises(ValueError, match="future"):
        comparison({"2026-12-15": {}}, ["a"], DAY)


def test_no_matching_schedule_or_prior_quarter():
    raw, local = _inputs()
    raw["refund"]["anchor_bn"] = "990"
    raw["prior_borrowing"]["quarters"][1]["quarter"] = "2026Q3"
    report = monitor(raw, local, DAY, [])
    assert report["treasury"]["qra"]["revision_bn"] is None
    assert "path" not in report["treasury"]
    gaps = []
    parsed = decode({"rmp": PLAN, "sched": SCHEDULE, "sofr": b"not-json"}, dict(day=str(DAY), receipts={}), gaps)
    assert set(parsed) == {"rmp"}
    assert {g["source"] for g in gaps} == {"sched", "sofr"}


def test_incomplete_srp_cannot_reuse_an_older_day_to_signal_easing():
    raw, local = _inputs()
    raw["srf_allot"][CURRENT] = {"accepted_bn": None}
    for dt in ("2026-12-10", "2026-12-03"):
        raw["srf_allot"][dt] = dict(accepted_bn="0.01")
    result = monitor(raw, local, DAY, [])
    assert result["views"]["srp"]["date"] == "2026-12-10"
    assert result["views"]["sofr"]["date"] == CURRENT
    assert result["direction"] == "unavailable"
    assert any(g["reason"] == "incomplete_day" for g in result["gaps"])


def test_announcement_precedes_execution_and_revisions_are_distinct():
    raw, local = _inputs()
    timestamp = "2026-12-14T13:00:00+00:00"
    refs = {k: dict(retrieved_at=timestamp) for k in raw}
    inputs = {"warehouse": {"series": local}, "manifest": {"day": str(DAY), "receipts": refs}}
    report = monitor(raw, local, DAY, [])
    events, heads = policy_events(report, raw, inputs)
    first = {item["key"]: item for item in events}
    assert first["rmp"]["published_at"] is None
    assert first["rmp"]["feedback"]["status"] == "pending"
    assert first["qra"]["published_at"] < timestamp
    assert Decimal(first["qra"]["feedback"]["change_bp"]["DGS10"]) == 1
    previous = dict(events=events, event_heads=heads)
    inputs["manifest"]["receipts"]["rmp"]["retrieved_at"] = datetime(2026, 12, 14, 15).isoformat() + "+00:00"
    second, _ = policy_events(report, raw, inputs, previous)
    event = next(e for e in second if e["key"] == "rmp")
    assert event["change_kind"] == "unchanged" and event["first_seen_at"] == timestamp
    raw["rmp"][0] = dict(raw["rmp"][0], rmp_bn="15")
    revised, _ = policy_events(monitor(raw, local, DAY, []), raw, inputs, previous)
    event = next(e for e in revised if e["key"] == "rmp")
    assert event["change_kind"] == "revision" and event["prior_version"] == first["rmp"]["version"]
    assert event["review_required"] and event["first_seen_at"] != timestamp


def test_confirmed_purchase_requires_matching_operation_and_settlement():
    raw, local = _inputs()
    row = dict(
        id="1", operation="2026-12-15", settlement="2026-12-16", kind="Outright Bill Purchase", accepted_bn="4.1"
    )
    raw["tsyops"] = [row]
    actual = monitor(raw, local, date(2026, 12, 16), [])["plan"]["schedule"][0]
    assert actual["accepted_bn"] == "4.1" and actual["operation_id"] == "1"
    for invalid in ({"settlement": "2026-12-17"}, {"accepted_bn": "5"}, {"kind": "other"}):
        raw["tsyops"] = [row | invalid]
        assert monitor(raw, local, date(2026, 12, 16), [])["plan"]["schedule"][0]["accepted_bn"] is None
