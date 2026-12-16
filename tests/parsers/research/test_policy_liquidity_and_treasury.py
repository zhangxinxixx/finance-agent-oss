from datetime import date
import json

import pytest

from apps.parsers.research.policy_liquidity import cash_path, reserve_demand
from apps.parsers.research.treasury_calendar import calendar_xml


def _treasury_html(body: str, published: str = "2026-11-04T08:30:00-05:00") -> bytes:
    return (
        f'<html><body><article>'
        f'<div class="field--name-field-news-publication-date"><time datetime="{published}"></time></div>'
        f'<p>{body}</p>'
        f'</article></body></html>'
    ).encode("utf-8")


def test_cash_path_supports_oxford_comma_windows():
    raw = _treasury_html(
        "Treasury expects to maintain an $850 billion cash balance at the end of March. "
        "The Treasury General Account (TGA) could peak at $1.05 trillion (plus or minus $50 billion) "
        "in early April, mid-May, and late June."
    )
    parsed = cash_path(raw)
    assert parsed["anchor_bn"] == "850"
    assert parsed["peak_bn"] == "1050.00"
    assert parsed["windows"] == [
        {"month": "2027-04", "part": "early"},
        {"month": "2027-05", "part": "mid"},
        {"month": "2027-06", "part": "late"},
    ]


@pytest.mark.parametrize(
    ("release_info", "expected_prefix"),
    [
        ("10:00 a.m. ET November 25, 2026", "2026-11-25T10:00:00-05:00"),
        ("12:30 a.m. ET November 25, 2026", "2026-11-25T00:30:00-05:00"),
        ("2:15 p.m. ET November 25, 2026", "2026-11-25T14:15:00-05:00"),
    ],
)
def test_reserve_demand_parses_12h_am_pm_timestamps(release_info: str, expected_prefix: str):
    meta = json.dumps({"interactive": {"latestRelease": {"info": release_info}}}).encode("utf-8")
    csv_body = (
        "Date,Elasticity - 50th percentile (main),Elasticity - 2.5th percentile,Elasticity - 97.5th percentile\n"
        "11/20/2026,-0.04,-0.09,0.01\n"
    ).encode("utf-8")
    parsed = reserve_demand(csv_body, meta)
    assert parsed["published_at"] == expected_prefix
    assert parsed["estimates"][-1]["includes_zero"] is True


def test_calendar_xml_compares_date_objects_and_filters_window():
    raw = b"""<?xml version="1.0" encoding="UTF-8"?>
    <AuctionCalendar>
      <AuctionCalendarDate>
        <AnnouncementDate>2026-12-10</AnnouncementDate>
        <AuctionDate>2026-12-14</AuctionDate>
        <SettlementDate>2026-12-15</SettlementDate>
        <SecurityType>Note</SecurityType>
        <SecurityTermWeekYear>10-Year</SecurityTermWeekYear>
        <MaturityDate>2036-11-15</MaturityDate>
        <TIPS>No</TIPS>
        <FloatingRate>No</FloatingRate>
      </AuctionCalendarDate>
      <AuctionCalendarDate>
        <AnnouncementDate>2027-01-20</AnnouncementDate>
        <AuctionDate>2027-01-25</AuctionDate>
        <SettlementDate>2027-01-31</SettlementDate>
        <SecurityType>Bill</SecurityType>
        <SecurityTermWeekYear>13-Week</SecurityTermWeekYear>
        <MaturityDate>2027-05-01</MaturityDate>
        <TIPS>No</TIPS>
        <FloatingRate>No</FloatingRate>
      </AuctionCalendarDate>
    </AuctionCalendar>"""
    rows = calendar_xml(raw, date(2026, 12, 11))
    assert len(rows) == 1
    assert rows[0]["settlement"] == "2026-12-15"
