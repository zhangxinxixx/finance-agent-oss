"""Dated public observations for the market risk report. Price series exclude dividends."""

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import re

from bs4 import BeautifulSoup


def _positive(raw: str) -> Decimal:
    try:
        value = Decimal(str(raw).strip().removeprefix("$").replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("invalid market value") from exc
    if not value.is_finite() or value <= 0:
        raise ValueError("expected a positive, finite market value")
    return value


def _add(values: dict, observed: date, value: Decimal):
    if values.setdefault(observed.isoformat(), str(value)) != str(value):
        raise ValueError(f"conflicting observations on {observed}")


def nasdaq_closes(raw: bytes, day: date, symbol: str) -> dict:
    response = json.loads(raw)
    data = response["data"]
    if response["status"]["rCode"] != 200 or not data or data["symbol"] != symbol:
        raise ValueError(f"Nasdaq {symbol} identity unavailable")
    values = {}
    for row in data["tradesTable"]["rows"]:
        observed = datetime.strptime(row["date"], "%m/%d/%Y").date()
        if day - timedelta(days=57) <= observed <= day and observed.weekday() < 5:
            _add(values, observed, _positive(row["close"]))
    return {symbol: values}


def debt(raw: bytes, day: date) -> dict:
    values = {}
    for row in json.loads(raw)["data"]:
        observed = date.fromisoformat(row["record_date"])
        if observed <= day:
            _add(values, observed, _positive(row["tot_pub_debt_out_amt"]) / 10**9)
    return {"DEBT": values}


def net_interest(raw: bytes, day: date) -> dict:
    """MTS table 9 is fiscal-year-to-date. Never compare two successive cumulative releases."""
    out = {"NET_INTEREST": {}, "PRIOR_NET_INTEREST": {}}
    for row in json.loads(raw)["data"]:
        observed = date.fromisoformat(row["record_date"])
        if observed > day:
            continue
        if (row["table_nbr"], row["classification_desc"], row["line_code_nbr"]) != ("9", "Net Interest", "320"):
            raise ValueError("unexpected MTS classification")
        if (observed + timedelta(days=1)).day != 1 or int(row["record_fiscal_year"]) != observed.year + (
            observed.month >= 10
        ):
            raise ValueError("MTS period mismatch")
        for prefix, key in (("current", "NET_INTEREST"), ("prior", "PRIOR_NET_INTEREST")):
            _add(out[key], observed, _positive(row[f"{prefix}_fytd_rcpt_outly_amt"]) / 10**9)
    return out


def _month_day(observed):
    return f"{observed:%b} {observed.day}"


def breadth(raw: bytes, day: date) -> dict:
    """Only read the named date column of this vendor's S&P 500 series."""
    soup = BeautifulSoup(raw, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    if "S&P 500" not in title or f"{_month_day(day)}, {day.year}" not in title:
        raise ValueError("unexpected breadth universe or report date")
    result = {}
    for table in soup.find_all("table"):
        rows = [[cell.get_text(" ", strip=True) for cell in tr.select("th,td")] for tr in table.select("tr")]
        if not rows or _month_day(day) not in rows[0]:
            continue
        col = rows[0].index(_month_day(day))
        for row in rows[1:]:
            if not row or row[0] not in {"% Above 50-Day MA", "% Above 200-Day MA"}:
                continue
            if col >= len(row) or not re.fullmatch(r"\d+(\.\d+)?%", row[col]):
                raise ValueError("unverified breadth percent")
            value = Decimal(row[col][:-1])
            if value > 100:
                raise ValueError("invalid breadth percentage")
            key = "SPX_ABOVE50" if row[0] == "% Above 50-Day MA" else "SPX_ABOVE200"
            _add(result.setdefault(key, {}), day, value)
    if len(result) != 2:
        raise ValueError("missing S&P breadth")
    return result


def forward_pe(raw: bytes, day: date, symbol: str) -> dict:
    """A point-in-time vendor snapshot, without a claim about historical consensus."""
    soup = BeautifulSoup(raw, "html.parser")
    if not soup.title or not soup.title.get_text(strip=True).startswith(f"{symbol} ETF "):
        raise ValueError("ETF identity mismatch")
    if f"At close: {_month_day(day)}, {day.year}," not in " ".join(soup.stripped_strings):
        raise ValueError("ETF quote is not from the selected session")
    fields = [c.find_next_sibling("td") for c in soup.find_all("td", string="Forward PE")]
    if len(fields) != 1 or not fields[0]:
        raise ValueError("forward P/E not uniquely identified")
    return {f"{symbol}_PE": {str(day): str(_positive(fields[0].get_text(strip=True)))}}


def crude_settlements(raw: bytes, day: date) -> dict:
    """Price-service recap. Keep the delivery month and explicitly identify this as a secondary source."""
    soup = BeautifulSoup(raw, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    if f"Energy Edge — After-Market Recap | Friday, {day:%B} {day.day}, {day.year}" not in title:
        raise ValueError("unexpected petroleum report or date")
    values = {}
    for table in soup.find_all("table"):
        rows = [[c.get_text(" ", strip=True) for c in row.select("th,td")] for row in table.select("tr")]
        if not rows or rows[0][:2] != ["Contract", f"Fri {_month_day(day)}"]:
            continue
        for row in rows[1:]:
            if len(row) < 2:
                continue
            contract = re.fullmatch(r"(WTI|Brent) ([A-Z][a-z]{2}-\d{2}) \(\$/bbl\)", row[0])
            if contract:
                month = datetime.strptime(contract[2], "%b-%y").date()
                if month < day.replace(day=1) or (month - day).days > 93:
                    raise ValueError("unexpected crude delivery month")
                key = f"{contract[1].upper()}_SETTLE/{month:%Y-%m}"
                _add(values.setdefault(key, {}), day, _positive(row[1]))
    if len(values) != 2 or {key.split("/")[0] for key in values} != {"BRENT_SETTLE", "WTI_SETTLE"}:
        raise ValueError("missing or ambiguous front-month pair")
    return values
