import json
from datetime import date

import pytest

from apps.parsers.research.weekly_rates import parse_auctions, parse_h41

FRIDAY = date(2026, 12, 11)


def _auction(day, **fields):
    return {
        "securityType": "Bond",
        "originalSecurityTerm": "30-Year",
        "securityTerm": "29-Year 11-Month",
        "reopening": "Yes",
        "inflationProtected": "No",
        "floatingRate": "No",
        "cusip": "912810UY2",
        "competitiveAuctionCloseDate": f"{day}T00:00:00",
        "issueDate": "2026-12-15T00:00:00",
        "highYield": "5.300",
        "bidToCoverRatio": "2.57",
        "indirectBiddersCompetitiveParAwarded": "15550549500",
        "directBiddersCompetitiveParAwarded": "4632500000",
        "primaryDealersCompetitiveParAwarded": "1785960000",
        "subtotalCompetitiveParAwardedInsideOfOfferingAmount": "21969009500",
        "offeringAmount": "22000000000",
        "totalParAwardedInsideOfOfferingAmount": "22000010300",
        **fields,
    }


def _json(*rows):
    return json.dumps(rows).encode()


def test_auction_uses_close_date_and_previous_nominal_auction_of_same_original_term():
    raw = _json(
        _auction(
            "2026-11-12",
            reopening="No",
            securityTerm="30-Year",
            highYield="5.441",
            bidToCoverRatio="2.36",
            issueDate="2026-11-16T00:00:00",
            indirectBiddersCompetitiveParAwarded="16987621000",
            directBiddersCompetitiveParAwarded="5112193100",
            primaryDealersCompetitiveParAwarded="2840322500",
            subtotalCompetitiveParAwardedInsideOfOfferingAmount="24940136600",
            offeringAmount="25000000000",
            totalParAwardedInsideOfOfferingAmount="25000011800",
        ),
        _auction("2026-12-03", inflationProtected="Yes"),
        _auction("2026-12-04", originalSecurityTerm="20-Year"),
        _auction("2026-12-10", announcementDate="2026-12-03T00:00:00"),
        _auction("2026-12-14"),
    )

    (item,) = parse_auctions(raw, FRIDAY, "Bond")
    assert item["period"] == "2026-12-10（拍卖日）"
    fact = item["fact"]
    assert "原始期限 30 年" in fact
    assert "续发（本次期限 29-Year 11-Month，CUSIP 912810UY2，发行日 2026-12-15）" in fact
    assert "中标收益率 5.300%，投标倍数 2.57 倍" in fact
    assert "占 70.78%，分母为发行额内竞争性获配面额 21,969,009,500 美元" in fact
    assert "公告发行面额 22,000,000,000 美元" in fact
    assert "前次同原始期限拍卖 2026-11-12 新发" in fact
    assert "5.441%" in fact
    assert "68.11%" in fact
    assert "尾差" not in fact
    assert "published_bjt" not in item


def test_note_keeps_two_and_ten_years_and_excludes_frns():
    raw = _json(
        _auction(
            "2026-12-07",
            securityType="Note",
            originalSecurityTerm="2-Year",
            securityTerm="2-Year",
            cusip="91282CRY9",
            reopening="No",
            highYield="4.700",
        ),
        _auction(
            "2026-12-08",
            securityType="Note",
            originalSecurityTerm="10-Year",
            securityTerm="9-Year 11-Month",
            cusip="91282CRX1",
            highYield="4.977",
            primaryDealersCompetitiveParAwarded="",
        ),
        _auction("2026-12-09", securityType="Note", originalSecurityTerm="2-Year", floatingRate="Yes"),
    )
    two, ten = parse_auctions(raw, FRIDAY, "Note")
    assert "原始期限 2 年" in two["fact"]
    assert "原始期限 10 年" in ten["fact"]
    assert "间接竞标获配面额 15,550,549,500 美元" in ten["fact"]
    assert "分母" not in ten["fact"]


def test_auction_empty_week_and_blank_result():
    assert parse_auctions(b"[]", FRIDAY, "Bond") == []
    assert parse_auctions(_json(_auction("2026-12-04"), _auction("2026-12-14")), FRIDAY, "Bond") == []
    assert parse_auctions(_json(_auction("2026-12-10", highYield=" ")), FRIDAY, "Bond") == []


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"{}",
        b"[{}]",
        _json(_auction("2026-12-10", securityType="Note")),
        _json(_auction("2026-12-10", inflationProtected="")),
        _json(_auction("2026-12-10", cusip="wrong")),
        _json(_auction("2026-12-10", highYield="NaN")),
        _json(_auction("2026-12-10"), _auction("2026-12-10")),
    ],
)
def test_auction_rejects_wrong_source_or_malformed_result(raw):
    with pytest.raises(ValueError):
        parse_auctions(raw, FRIDAY, "Bond")


@pytest.fixture
def h41():
    return b"""
    <title>Federal Reserve Balance Sheet: Factors Affecting Reserve Balances - H.4.1 - December 10, 2026</title>
    <div class="dates">Release Date: December 10, 2026</div>
    <p>1. Factors Affecting Reserve Balances of Depository Institutions (continued)</p>
    <p>Millions of dollars</p>
    <table><thead>
    <tr><td rowspan="3">Reserve Bank credit</td><td colspan="3">Averages of daily figures</td>
        <td rowspan="3">Wednesday<br>Dec 9, 2026</td></tr>
    <tr><td rowspan="2">Week ended Dec 9, 2026</td><td colspan="2">Change from week ended</td></tr>
    <tr><td>Dec 2, 2026</td><td>Dec 10, 2025</td></tr>
    </thead><tbody>
    <tr><td>U.S. Treasury, General Account</td><td>867,519</td><td>-&nbsp;95,181</td><td>+8,573</td><td>823,025</td></tr>
    <tr><td>Reserve balances with Federal Reserve Banks</td>
        <td>2,992,295</td><td>+&nbsp;86,873</td><td>+60,183</td><td>3,042,910</td></tr>
    </tbody></table>
    <p>5. Consolidated Statement of Condition of All Federal Reserve Banks</p>
    <p>Millions of dollars</p>
    <table><thead>
    <tr><td rowspan="3">Assets, liabilities, and capital</td><td rowspan="3">Eliminations from consolidation</td>
        <td rowspan="3">Wednesday Dec 9, 2026</td><td colspan="2">Change since</td></tr>
    <tr><td>Wednesday</td><td>Wednesday</td></tr>
    <tr><td>Dec 2, 2026</td><td>Dec 10, 2025</td></tr>
    </thead><tbody>
    <tr><td>Total assets</td><td>(0)</td><td>6,743,107</td><td>+5,334</td><td>+203,804</td></tr>
    <tr><td>Other deposits held by depository institutions</td>
        <td></td><td>3,042,910</td><td>+131,677</td><td>+69,143</td></tr>
    <tr><td>U.S. Treasury, General Account</td><td></td><td>823,025</td><td>-121,640</td><td>+17,198</td></tr>
    </tbody></table>
    """


def test_h41_keeps_point_and_average_comparisons_distinct(h41):
    reserves, tga, assets = parse_h41(h41, FRIDAY)
    assert {r["url"] for r in (reserves, tga, assets)} == {"https://www.federalreserve.gov/releases/h41/20261210/"}
    assert reserves["period"] == "2026-12-09（周三，H.4.1 发布日 2026-12-10）"
    assert "published_bjt" not in reserves
    assert "周三余额 3,042,910 百万美元" in reserves["fact"]
    assert "截至 2026-12-09 当周日均 2,992,295 百万美元" in reserves["fact"]
    assert "较截至 2026-12-02 的一周日均 +86,873 百万美元" in reserves["fact"]
    assert "131,677" not in reserves["fact"]
    assert "周三余额 823,025 百万美元，较 2026-12-02 周三 -121,640 百万美元" in tga["fact"]
    assert "当周日均 867,519 百万美元，较截至 2026-12-02 的一周日均 -95,181 百万美元" in tga["fact"]
    assert "周三余额 6,743,107 百万美元，较 2026-12-02 周三 +5,334 百万美元" in assets["fact"]
    assert "日均" not in assets["fact"]


def test_h41_link_follows_actual_publication_even_when_delayed_until_friday(h41):
    delayed = h41.replace(b"December 10, 2026", b"December 11, 2026")
    assert parse_h41(delayed, FRIDAY)[0]["url"] == "https://www.federalreserve.gov/releases/h41/20261211/"


def test_h41_outside_week_or_blank_amounts(h41):
    assert parse_h41(h41, date(2026, 12, 4)) == []
    assert parse_h41(h41, date(2026, 12, 18)) == []
    blank = h41
    for amount in (
        b"867,519",
        b"-&nbsp;95,181",
        b"823,025",
        b"2,992,295",
        b"+&nbsp;86,873",
        b"3,042,910",
        b"6,743,107",
        b"+5,334",
        b"-121,640",
    ):
        blank = blank.replace(amount, b"&nbsp;")
    assert parse_h41(blank, FRIDAY) == []


@pytest.mark.parametrize(
    "old,new",
    [
        (b"Federal Reserve Balance Sheet", b"Other website"),
        (b"Millions of dollars", b"Billions of dollars"),
        (b"Dec 2, 2026", b"Dec 1, 2026"),
        (b"Week ended Dec 9, 2026", b"Week ended Dec 8, 2026"),
        (b"Total assets", b"Other assets"),
        (b"6,743,107", b"6,743,10x"),
    ],
)
def test_h41_rejects_wrong_identity_or_malformed_tables(h41, old, new):
    with pytest.raises(ValueError):
        parse_h41(h41.replace(old, new), FRIDAY)
