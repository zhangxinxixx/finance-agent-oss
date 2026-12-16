from datetime import date
from io import BytesIO

import pytest
from openpyxl import Workbook

from apps.parsers.research.weekly_markets import cboe_closes, iau_tonnes, ny_fed_calendar, reserve_tonnage

FRIDAY = date(2026, 12, 11)


def test_cboe_prices_require_correct_header_and_closing_date():
    csv = b"DATE,SPX\n12/04/2026,90\n12/06/2026,90\n12/11/2026,100\n12/14/2026,130\n"
    assert cboe_closes(csv, FRIDAY, "SPX") == [
        {"date": "2026-12-11", "value": 100},
        {"date": "2026-12-04", "value": 90},
    ]
    with pytest.raises(ValueError, match="columns"):
        cboe_closes(csv, FRIDAY, "VIX")
    with pytest.raises(ValueError, match="conflicting"):
        cboe_closes(csv + b"12/11/2026,105\n", FRIDAY, "SPX")
    assert cboe_closes(b"DATE,SPX\n12/10/2026,90", FRIDAY, "SPX") == []
    assert cboe_closes(b"DATE,OPEN,HIGH,LOW,CLOSE\n12/11/2026,10,14,9,12", FRIDAY, "VIX")[0]["value"] == 12


def test_iau_uses_its_own_metric_date_not_the_fund_nav_date():
    html = (
        (
            '<title>iShares Gold Trust | IAU</title>{"nav":{"formattedAsOfDate":"Dec 11, 2026"},'
            '"tonnes":{"label":"Tonnes in Trust","name":"tonnes","formattedValue":"459.63",'
            '"formattedAsOfDate":"Dec 10, 2026"}}'
        )
        .replace('"', "&quot;")
        .encode()
    )
    assert iau_tonnes(html, FRIDAY) == [{"date": "2026-12-10", "value": 459.63}]
    assert iau_tonnes(html.replace(b"Dec 10", b"Dec 14"), FRIDAY) == []
    with pytest.raises(ValueError, match="identity"):
        iau_tonnes(html.replace(b"IAU", b"GLD"), FRIDAY)
    with pytest.raises(ValueError, match="ambiguous"):
        iau_tonnes(html + html.replace(b"459.63", b"459.70"), FRIDAY)


def test_safe_ounces_never_monetary_value_or_duplicate_units():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["项目 Item", "2026.10", None, 2026.11, None, "2026.12"])
    sheet.append(["黄金", 123, 124, 125, 126, 127])
    sheet.append(["Gold"])
    sheet.append([None, "7830万盎司", "7830万盎司", "7894万盎司", "7894万盎司", None])
    data = BytesIO()
    workbook.save(data)
    assert reserve_tonnage(data.getvalue(), FRIDAY) == [
        {"date": "2026-11-01", "value": 7894},
        {"date": "2026-10-01", "value": 7830},
    ]
    sheet["D4"] = "999.90亿美元"
    data = BytesIO()
    workbook.save(data)
    with pytest.raises(ValueError, match="quantity"):
        reserve_tonnage(data.getvalue(), FRIDAY)


@pytest.mark.parametrize(
    ("friday", "label", "stamp"),
    [
        (FRIDAY, "December 2026", "2026-12-15T21:30:00+08:00"),
        (date(2026, 7, 10), "July 2026", "2026-07-15T20:30:00+08:00"),
    ],
)
def test_new_york_calendar_dst_and_untimed_items(friday, label, stamp):
    source = f"""<h2>{label}</h2><table><tr><td class="somatdR">15<br/><span>
    <a>Advance Retail Sales</a><br/>(08:30)<br/><a>Unscheduled update</a><br/>
    <a>Ambiguous</a><br/>(02:00)</span></td><td class="somatdR">26<br/>Later<br/>(09:15)</td></tr></table>"""
    assert ny_fed_calendar(source.encode(), friday, friday) == [{"title": "Advance Retail Sales", "at": stamp}]
    with pytest.raises(ValueError, match="month"):
        ny_fed_calendar(source.encode(), date(2025, 12, 1), friday)
