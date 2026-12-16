"""Parse published TreasuryDirect and Federal Reserve H.4.1 weekly evidence."""

import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from bs4 import BeautifulSoup

_TERMS = {"Bond": (30,), "Note": (2, 10)}
_H41_TITLE = "Federal Reserve Balance Sheet: Factors Affecting Reserve Balances - H.4.1"
_FACTORS = "1. Factors Affecting Reserve Balances of Depository Institutions"
_CONSOLIDATED = "5. Consolidated Statement of Condition of All Federal Reserve Banks"
_RESERVES = "Reserve balances with Federal Reserve Banks"
_TGA = "U.S. Treasury, General Account"
_ASSETS = "Total assets"


def _date_field(row, name):
    value = row.get(name)
    if not isinstance(value, str):
        raise ValueError(f"TreasuryDirect missing {name}")
    return datetime.fromisoformat(value).date()


def _auction_number(row, name):
    value = row.get(name)
    if value is None or isinstance(value, str) and not value.strip():
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value):
        raise ValueError(f"TreasuryDirect invalid {name}")
    return Decimal(value)


def _auction_result(row):
    high = _auction_number(row, "highYield")
    cover = _auction_number(row, "bidToCoverRatio")
    if high is None or cover is None:
        return None
    term, reopening, cusip = (row.get(key, "") for key in ("securityTerm", "reopening", "cusip"))
    if (
        reopening not in ("Yes", "No")
        or not isinstance(term, str)
        or not term.strip()
        or not isinstance(cusip, str)
        or not re.fullmatch(r"[0-9A-Z]{9}", cusip)
        or cover <= 0
    ):
        raise ValueError("TreasuryDirect invalid auction results or identity")
    issue = _date_field(row, "issueDate")
    label = "续发" if reopening == "Yes" else "新发"
    parts = [
        f"{label}（本次期限 {term}，CUSIP {cusip}，发行日 {issue}）",
        f"中标收益率 {high}%",
        f"投标倍数 {cover} 倍",
    ]

    indirect = _auction_number(row, "indirectBiddersCompetitiveParAwarded")
    if indirect is not None:
        parts.append(f"间接竞标获配面额 {indirect:,} 美元")
        inside = _auction_number(row, "subtotalCompetitiveParAwardedInsideOfOfferingAmount")
        dealer = _auction_number(row, "primaryDealersCompetitiveParAwarded")
        direct = _auction_number(row, "directBiddersCompetitiveParAwarded")
        if (
            inside is not None
            and 0 <= indirect <= inside
            and inside > 0
            and dealer is not None
            and direct is not None
            and inside == dealer + direct + indirect
        ):
            parts[-1] += f"（占 {indirect / inside:.2%}，分母为发行额内竞争性获配面额 {inside:,} 美元）"

    for field, label in (
        ("offeringAmount", "公告发行面额"),
        ("totalParAwardedInsideOfOfferingAmount", "发行额内实际获配面额"),
    ):
        amount = _auction_number(row, field)
        if amount is not None:
            parts.append(f"{label} {amount:,} 美元")
    return "，".join(parts)


def parse_auctions(raw: bytes, day: date, kind: str) -> list[dict]:
    """Compare this week's nominal auctions with the immediately preceding same original term."""
    if kind not in _TERMS or day.weekday() != 4:
        raise ValueError("Expected a TreasuryDirect Bond or Note and a Friday")
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError("TreasuryDirect expected a list of auction records")

    monday = day - timedelta(days=4)
    years_by_term = {f"{years}-Year": years for years in _TERMS[kind]}
    candidates = defaultdict(dict)
    for row in rows:
        if not isinstance(row, dict) or row.get("securityType") != kind:
            raise ValueError("TreasuryDirect securityType does not match the requested source")
        term = row.get("originalSecurityTerm")
        if not isinstance(term, str) or not term.strip():
            raise ValueError("TreasuryDirect missing originalSecurityTerm")
        if term not in years_by_term:
            continue
        auction_day = _date_field(row, "competitiveAuctionCloseDate")
        if auction_day > day:
            continue
        flags = (row.get("inflationProtected"), row.get("floatingRate"))
        if any(flag not in ("Yes", "No") for flag in flags):
            raise ValueError("TreasuryDirect missing inflationProtected or floatingRate")
        if flags == ("No", "No"):
            auctions = candidates[years_by_term[term]]
            if auction_day in auctions:
                raise ValueError(f"TreasuryDirect duplicate {term} auction on {auction_day}")
            auctions[auction_day] = row

    facts = []
    for years, auctions in sorted(candidates.items()):
        results = []
        for auction_day in sorted(auctions, reverse=True):
            if auction_day < monday and not results:
                break
            result = _auction_result(auctions[auction_day])
            if result is None:
                continue
            results.append((auction_day, result))
            if auction_day < monday:
                break
        for index, (auction_day, result) in enumerate(results):
            if auction_day < monday:
                break
            fact = f"美国名义国债拍卖，原始期限 {years} 年。{auction_day} {result}。"
            period = f"{auction_day}（拍卖日）"
            if index + 1 < len(results):
                previous_day, previous = results[index + 1]
                fact += f"前次同原始期限拍卖 {previous_day} {previous}。"
            facts.append({"period": period, "fact": fact})
    return facts


def _text(tag):
    return " ".join(tag.get_text(" ", strip=True).split()) if tag else ""


def _table_rows(table, section, wednesday, labels):
    headers = [_text(cell) for cell in table.select("thead tr > :is(th, td)")]
    if section == _FACTORS:
        match headers:
            case [_, "Averages of daily figures", point, week, "Change from week ended", prior, _]:
                if week != point.replace("Wednesday ", "Week ended ", 1):
                    raise ValueError("H.4.1 table 1 week average date does not match its Wednesday point")
                positions = (4, 1, 2)
            case _:
                raise ValueError("H.4.1 invalid table 1 headers")
    else:
        match headers:
            case [
                "Assets, liabilities, and capital",
                "Eliminations from consolidation",
                point,
                "Change since",
                "Wednesday",
                "Wednesday",
                prior,
                _,
            ]:
                positions = (2, 3)
            case _:
                raise ValueError("H.4.1 invalid table 5 headers")
    if (
        not point.startswith("Wednesday ")
        or datetime.strptime(point.removeprefix("Wednesday "), "%b %d, %Y").date() != wednesday
        or datetime.strptime(prior, "%b %d, %Y").date() != wednesday - timedelta(days=7)
    ):
        raise ValueError("H.4.1 unexpected Wednesday or comparison date")

    for tr in table.select("tbody tr"):
        cells = [_text(cell) for cell in tr.find_all(["th", "td"], recursive=False)]
        if cells and cells[0] in labels:
            if len(cells) != 5:
                raise ValueError(f"H.4.1 invalid row for {cells[0]}")
            yield cells[0], tuple(_fed_amount(cells[i]) for i in positions)


def _fed_amount(value):
    if value in ("", "n.a."):
        return None
    value = value.replace("−", "-").replace(" ", "")
    if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)", value):
        raise ValueError(f"H.4.1 invalid amount {value!r}")
    return int(value.replace(",", ""))


def parse_h41(raw: bytes, day: date) -> list[dict]:
    """Read Wednesday balances and the separately reported weekly comparisons."""
    if day.weekday() != 4:
        raise ValueError("Expected a Friday for the H.4.1 weekly window")
    soup = BeautifulSoup(raw, "html.parser")
    release_text = _text(soup.select_one(".dates")).removeprefix("Release Date: ")
    if not release_text or _text(soup.title) != f"{_H41_TITLE} - {release_text}":
        raise ValueError("Expected a dated Federal Reserve H.4.1 release")
    release = datetime.strptime(release_text, "%B %d, %Y").date()
    wednesday = day - timedelta(days=2)
    if not wednesday <= release <= day:
        return []

    expected = {_FACTORS: {_RESERVES, _TGA}, _CONSOLIDATED: {_TGA, _ASSETS}}
    values = {}
    for table in soup.find_all("table"):
        headings = table.find_previous_siblings("p", limit=2)
        if len(headings) != 2 or table.thead is None:
            continue
        unit, title = map(_text, headings)
        section = title.removesuffix(" (continued)")
        if section not in expected:
            continue
        if unit != "Millions of dollars":
            raise ValueError("H.4.1 expected amounts in millions of dollars")
        for label, amounts in _table_rows(table, section, wednesday, expected[section]):
            if (section, label) in values:
                raise ValueError(f"H.4.1 duplicate row for {label}")
            values[section, label] = amounts
    if values.keys() != {(section, label) for section, labels in expected.items() for label in labels}:
        raise ValueError("H.4.1 missing table 1 or table 5 rows")

    previous = wednesday - timedelta(days=7)
    period = f"{wednesday}（周三，H.4.1 发布日 {release}）"
    # The receipt keeps the fetched /current/ URL. Readers need this release after the next update.
    release_url = f"https://www.federalreserve.gov/releases/h41/{release:%Y%m%d}/"
    facts = []
    for name, label in (
        ("存款机构在联储的准备金余额", _RESERVES),
        ("美国财政部一般账户（TGA）", _TGA),
        ("美联储合并总资产", _ASSETS),
    ):
        point, average, average_change = values.get((_FACTORS, label), (None, None, None))
        balance, point_change = values.get((_CONSOLIDATED, label), (None, None))
        if point is not None and balance is not None and point != balance:
            raise ValueError(f"H.4.1 inconsistent Wednesday amounts for {label}")
        parts = []
        if balance is not None:
            parts.append(f"表 5 周三余额 {balance:,} 百万美元")
            if point_change is not None:
                parts.append(f"较 {previous} 周三 {point_change:+,} 百万美元")
        elif point is not None:
            parts.append(f"表 1 周三余额 {point:,} 百万美元")
        if average is not None:
            parts.append(f"表 1 截至 {wednesday} 当周日均 {average:,} 百万美元")
            if average_change is not None:
                parts.append(f"较截至 {previous} 的一周日均 {average_change:+,} 百万美元")
        if parts:
            facts.append({"period": period, "url": release_url, "fact": f"{name}，" + "，".join(parts) + "。"})
    return facts
