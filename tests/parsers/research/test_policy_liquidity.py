"""Small synthetic excerpts of the documented public formats. No network access."""

from datetime import UTC, date, datetime
import json

import pytest

from apps.parsers.research.nyfed_funding import reference_rates, standing_repo
from apps.parsers.research.policy_liquidity import (
    borrowing,
    cash_path,
    nyfed_plan,
    purchase_schedule,
    qra_links,
    reserve_demand,
)
from apps.parsers.research.treasury_calendar import (
    calendar_xml,
    cash_balances,
    dealer_results,
    outstanding_at_maturity,
    settlement_windows,
)

DAY = date(2026, 12, 14)
NOW = datetime(2026, 12, 14, 15, tzinfo=UTC)
PLAN = b"""<table>
<tr><td>12/14/2026 -<br>1/14/2027</td><td>$12.4 billion in reinvestment purchases and $10 billion in reserve management purchases</td></tr>
<tr><td>11/16/2026 - 12/11/2026</td><td>$14.0 billion in reinvestment purchases and no reserve management purchases</td></tr>
</table>"""
SCHEDULE = b"""Operation Date,Settlement Date,Operation Time (ET),Operation Type,Security Type and Maturity,Maximum Operation Size,Period
12/15/2026,12/16/2026,09:00-09:20 AM,Bill Purchases,Bill<br>1 to 4 months,$ 4.200 billion,12/14/2026-<br>1/14/2027
"""


def test_incremental_and_reinvestment_purchases_remain_separate():
    a, b = nyfed_plan(PLAN)
    assert a == {"rmp_bn": "10", "reinvest_bn": "12.4", "start": "2026-12-14", "end": "2027-01-14"}
    assert b["rmp_bn"] == "0"
    op = purchase_schedule(SCHEDULE)[0]
    assert (op["max_bn"], op["settlement"]) == ("4.200", "2026-12-16")
    with pytest.raises(ValueError):
        nyfed_plan(PLAN.replace(b"$10 billion", b"unknown"))
    with pytest.raises(ValueError):
        purchase_schedule(SCHEDULE.replace(b"12/16", b"12/13"))
    with pytest.raises(ValueError):
        purchase_schedule(SCHEDULE + SCHEDULE.splitlines(keepends=True)[1])


def _release(body):
    return (
        '<article><div class="field--name-field-news-publication-date"><time datetime="2026-11-04T13:30:00Z">'
        "November</time></div><p>" + body + "</p></article>"
    ).encode()


def test_quarter_rollover_peak_and_targets_are_distinct():
    text = (
        "During the October–December 2026 quarter, Treasury expects to borrow $618 billion in privately-held net "
        "marketable debt, assuming an end-of-December cash balance of $850 billion. "
        "During the January-March 2027 quarter, Treasury expects to borrow $800 billion in privately-held net "
        "marketable debt, assuming an end-of-March cash balance of $1 trillion."
    )
    q = borrowing(_release(text))
    assert q["quarters"][1] == dict(quarter="2027Q1", net_borrowing_bn="800", tga_target_bn="1000")
    with pytest.raises(ValueError):
        borrowing(_release(text.replace("end-of-March", "end-of-April")))
    path = cash_path(
        _release(
            "Assuming a $850 billion cash balance at the end of December. The account (TGA) could "
            "peak at $1.025 trillion (plus or minus $50 billion) in late November and late January."
        )
    )
    assert path["windows"][-1] == dict(month="2027-01", part="late")
    assert (path["lower_bn"], path["upper_bn"]) == ("975.000", "1075.000")
    with pytest.raises(ValueError):
        qra_links(b'<a href="https://other.invalid/news/press-releases/test">Financing Estimates</a>')


def test_rde_has_release_time_and_observation_time():
    csv = (
        b"Date,Elasticity - 50th percentile (main),Elasticity - 2.5th percentile,Elasticity - 97.5th percentile\n"
        b"11/16/2026,-0.326848,-0.703618,0.106498\n"
    )
    meta = json.dumps({"interactive": {"latestRelease": {"info": "10:00 a.m ET November 19, 2026"}}})
    result = reserve_demand(csv, meta)
    assert result["published_at"] == "2026-11-19T10:00:00-05:00"
    assert result["estimates"][-1]["includes_zero"] is True
    with pytest.raises(ValueError):
        reserve_demand(csv.replace(b"11/16", b"11/20"), meta)
    with pytest.raises(ValueError):
        reserve_demand(csv.replace(b"-0.703618", b"0.703618"), meta)


def test_percentiles_and_volume_must_be_valid():
    row = dict(
        type="SOFR",
        effectiveDate="2026-12-11",
        percentRate=4.13,
        percentPercentile1=4.09,
        percentPercentile25=4.10,
        percentPercentile75=4.18,
        percentPercentile99=4.22,
        volumeInBillions=3222,
        revisionIndicator="",
    )
    assert reference_rates(json.dumps(dict(refRates=[row])), "SOFR", DAY)["2026-12-11"]["volume_bn"] == "3222"
    for change in (
        dict(type="EFFR"),
        dict(volumeInBillions=0),
        dict(percentPercentile25=4.5),
        dict(percentPercentile99="NaN"),
        dict(effectiveDate="2026-12-15"),
    ):
        with pytest.raises(ValueError):
            reference_rates(json.dumps(dict(refRates=[row | change])), "SOFR", DAY)


def _slot(slot, value):
    first = slot == "AM"
    return dict(
        operationId=slot,
        auctionStatus="Results",
        operationType="Repo",
        operationMethod="Full Allotment",
        term="Overnight",
        settlementType="Same Day",
        operationDate="2026-12-11",
        settlementDate="2026-12-11",
        maturityDate="2026-12-14",
        note="",
        releaseTime="08:15" if first else "13:30",
        closeTime="08:30" if first else "13:45",
        lastUpdated="2026-12-11 14:00:00",
        totalAmtAccepted=value,
        totalAmtSubmitted=value,
        details=[dict(amtAccepted=value)],
    )


def _repo(*slots):
    return standing_repo(json.dumps({"repo": {"operations": slots}}), NOW)["2026-12-11"]


def test_repo_requires_both_windows_and_reconciled_dollars():
    am, pm = _slot("AM", 0), _slot("PM", 1_000_000)
    assert _repo(am)["accepted_bn"] is None
    assert _repo(am, pm)["accepted_bn"] == "0.001"
    assert _repo(am, _slot("PM", 0))["accepted_bn"] == "0"
    assert _repo(am, pm | {"note": "special operation"})["accepted_bn"] is None
    for rows in ([], [am, am], [pm | {"totalAmtAccepted": 0}], [pm | {"lastUpdated": "2026-12-14 14:55:00"}]):
        with pytest.raises(ValueError):
            _repo(*rows)


def test_dts_selected_balance_and_mspd_cusip_stock_not_issue_flows():
    balance = dict(
        account_type="Treasury General Account (TGA) Closing Balance",
        record_date="2026-12-10",
        open_today_bal="805541",
        close_today_bal="null",
    )
    assert cash_balances(json.dumps({"data": [balance], "meta": {"total-count": 1}}), DAY) == {"2026-12-10": "805.541"}
    row = dict(
        security_type_desc="Marketable",
        record_date="2026-11-30",
        security_class2_desc="912797WF0",
        security_class1_desc="Bills Maturity Value",
        maturity_date="2026-12-15",
        outstanding_amt="312104.0029",
    )
    data = dict(meta={"total-count": 2}, data=[row, row | {"outstanding_amt": "null"}])
    assert outstanding_at_maturity(json.dumps(data), DAY)[0]["outstanding_bn"] == "312.1040029"
    data["data"][1]["outstanding_amt"] = "10"
    with pytest.raises(ValueError):
        outstanding_at_maturity(json.dumps(data), DAY)


def test_net_face_only_after_coverage_and_soma_reconciliation():
    settle = "2026-12-15"
    plan = dict(settlement=settle, operation="2026-12-10", maturity="2027-01-12")
    row = dict(
        settlement=settle,
        maturing_date=settle,
        maturing_kind="Bill",
        maturing_bn="312.1040029",
        offering_bn="100",
        soma_bn="26.6315617",
        soma_outside=True,
        auction=plan["operation"],
        maturity=plan["maturity"],
    )
    other = row | dict(maturing_kind="Coupon", maturing_bn="49.9986465", soma_bn="0", offering_bn="89")

    def window(rows, n=4, face="362.1026494"):
        return settlement_windows([plan] * n, rows, [dict(maturity=settle, outstanding_bn=face)])[0]

    rows = [row, row, row, other]
    assert window(rows)["ex_soma_net_face_bn"] == "53.5289123"
    assert window(rows, n=5)["ex_soma_net_face_bn"] is None
    assert window(rows, face="363")["ex_soma_net_face_bn"] is None
    for change in ({"soma_outside": False}, {"soma_bn": "12"}, {"maturity": "2027-02-02"}, {"soma_bn": None}):
        assert window([row | change, *rows[1:]])["ex_soma_net_face_bn"] is None


def test_calendar_excludes_holidays_and_dealer_denominator_is_competitive():
    xml = b"""<AuctionCalendar><AuctionCalendarDate><HolidayDate>2026-12-25</HolidayDate></AuctionCalendarDate>
    <AuctionCalendarDate><SecurityTermWeekYear>3-Year</SecurityTermWeekYear><SecurityType>NOTE</SecurityType>
    <AnnouncementDate>2026-12-03</AnnouncementDate><AuctionDate>2026-12-07</AuctionDate>
    <SettlementDate>2026-12-15</SettlementDate><MaturityDate>2029-12-15</MaturityDate>
    <TIPS>N</TIPS><FloatingRate>N</FloatingRate></AuctionCalendarDate></AuctionCalendar>"""
    assert len(calendar_xml(xml, DAY)) == 1
    row = dict(
        competitiveAuctionCloseDate="2026-12-10",
        securityType="Bond",
        securityTerm="30-Year",
        cusip="912810UY2",
        subtotalCompetitiveParAwardedInsideOfOfferingAmount="1000",
        primaryDealersCompetitiveParAwarded="81",
        directBiddersCompetitiveParAwarded="119",
        indirectBiddersCompetitiveParAwarded="800",
        highYield="5.300",
        bidToCoverRatio="2.57",
    )
    data = dealer_results(json.dumps([row]), DAY)[0]
    assert data["dealer_pct"] == "8.1000" and data["tail_bp"] is None
    assert not dealer_results(json.dumps([row | {"primaryDealersCompetitiveParAwarded": "80"}]), DAY)
