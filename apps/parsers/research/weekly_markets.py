"""Parse first-party weekly gold research observations with their original dates and units."""

import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
from html import unescape
from io import BytesIO, StringIO
import json
import re
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from openpyxl import load_workbook

NY = ZoneInfo("America/New_York")
BJT = ZoneInfo("Asia/Shanghai")


def cboe_closes(raw: bytes, day: date, ticker: str, *, lookback_days: int = 7) -> list[dict]:
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig")))
    columns = {"SPX": ["DATE", "SPX"], "RUT": ["DATE", "RUT"], "VIX": ["DATE", "OPEN", "HIGH", "LOW", "CLOSE"]}[ticker]
    if reader.fieldnames != columns:
        raise ValueError("Cboe index columns do not match the requested symbol")
    prices = {}
    for row in reader:
        observed = datetime.strptime(row["DATE"], "%m/%d/%Y").date()
        if day - timedelta(days=lookback_days) <= observed <= day and observed.weekday() < 5:
            value = float(row[columns[-1]])
            if not 0 < value < float("inf") or (observed in prices and prices[observed] != value):
                raise ValueError("invalid or conflicting Cboe closes")
            prices[observed] = value
    if day not in prices:
        return []
    return [dict(date=str(d), value=prices[d]) for d in sorted(prices, reverse=True)]


def iau_tonnes(raw: bytes, day: date) -> list[dict]:
    # The issuer embeds a dated, per-metric record inside its product page.
    page = unescape(raw.decode("utf-8"))
    if not re.search(r"<title>\s*iShares Gold Trust\s*\|\s*IAU\s*</title>", page):
        raise ValueError("IAU fund identity mismatch")
    values = set()
    for match in re.finditer(r'"tonnes"\s*:\s*(?=\{)', page):
        item, _ = json.JSONDecoder().raw_decode(page, match.end())
        if item.get("label") == "Tonnes in Trust" and item.get("name") == "tonnes":
            observed = datetime.strptime(item["formattedAsOfDate"], "%b %d, %Y").date()
            value = float(item["formattedValue"].replace(",", ""))
            if not 0 < value < float("inf"):
                raise ValueError("invalid IAU tonnage")
            values.add((observed, value))
    if len(values) != 1:
        raise ValueError("IAU holding date or amount is ambiguous")
    observed, value = values.pop()
    return [dict(date=str(observed), value=value)] if day - timedelta(days=7) < observed <= day else []


def reserve_tonnage(raw: bytes, day: date) -> list[dict]:
    """Read physical ounces only. The adjacent USD and SDR columns repeat the same quantity."""
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        rows = list(book.active.values)
    finally:
        book.close()
    months = next((r for r in rows if "Item" in str(r[0]) and "项目" in str(r[0])), None)
    idx = next((i for i, row in enumerate(rows) if str(row[0]).strip() == "Gold"), None)
    if months is None or idx is None or idx + 1 >= len(rows):
        raise ValueError("official reserve worksheet lacks Gold or reference months")
    values = []
    for month, amount in zip(months, rows[idx + 1], strict=True):
        if month is None or amount is None:
            continue
        if not re.fullmatch(r"\d{4}\.\d{1,2}", str(month).strip()):
            continue
        period = datetime.strptime(f"{Decimal(str(month)):.2f}", "%Y.%m").date()
        number = re.fullmatch(r"([\d,.]+)\s*万盎司", str(amount).strip())
        if not number:
            raise ValueError("reserve quantity is not reported in ten thousand ounces")
        value = float(number[1].replace(",", ""))
        if not 0 < value < float("inf"):
            raise ValueError("invalid gold reserve volume")
        if period < day.replace(day=1):
            values.append(dict(date=str(period), value=value))
    return sorted(values, key=lambda r: r["date"], reverse=True)[:2]


def ny_fed_calendar(raw: bytes, month: date, friday: date) -> list[dict]:
    """Use only explicit Eastern-time release slots, not page update times or all-day dates."""
    soup = BeautifulSoup(raw, "html.parser")
    if month.strftime("%B %Y") not in set(soup.stripped_strings) or not soup.select("td.somatdR"):
        raise ValueError("New York Fed indicator calendar month mismatch")
    events = []
    for cell in soup.select("td.somatdR"):
        content = list(cell.stripped_strings)
        if not content or not content[0].isdigit():
            continue
        day = month.replace(day=int(content[0]))
        if not friday - timedelta(days=4) <= day <= friday + timedelta(days=7):
            continue
        for title, stamp in zip(content[1:], content[2:]):
            # Use the unambiguous morning entries only. Other clocks require separate confirmation.
            if not re.fullmatch(r"\((?:0[89]|1[01]):[0-5]\d\)", stamp) or title.startswith("("):
                continue
            at = datetime.combine(day, datetime.strptime(stamp, "(%H:%M)").time(), NY)
            events.append(dict(title=title, at=at.astimezone(BJT).isoformat()))
    return events
