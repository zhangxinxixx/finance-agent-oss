"""NY Fed and Treasury public releases. Monetary amounts returned in USD billions."""

from __future__ import annotations

from calendar import month_name
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import StringIO
from urllib.parse import urljoin
from zoneinfo import ZoneInfo
import csv
import json
import re

from bs4 import BeautifulSoup
import xlrd

ET = ZoneInfo("America/New_York")
BN = Decimal("1000000000")


def amount(value):
    try:
        number = Decimal(str(value).replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("non-numeric amount") from exc
    if not number.is_finite():
        raise ValueError("non-finite amount")
    return number


def _text(node):
    return " ".join(" ".join(node.stripped_strings).split())


def _us_date(raw):
    return datetime.strptime(raw.strip(), "%m/%d/%Y").date().isoformat()


def _billions(value, unit):
    return amount(value) * (1000 if unit == "trillion" else 1)


def nyfed_plan(raw):
    rows = []
    for tr in BeautifulSoup(raw, "html.parser").select("tr"):
        cells = tr.find_all("td")
        if len(cells) < 2:
            continue
        dates = re.fullmatch(r"(\d+/\d+/\d{4})\s*[-–]\s*(\d+/\d+/\d{4})", _text(cells[0]))
        if not dates:
            continue
        text = _text(cells[1]).lower()
        reinvest = re.search(r"\$([\d.]+) billion in reinvestment purchases", text)
        rmp = re.search(r"(?:\$([\d.]+) billion in |(no) )reserve management purchases", text)
        if not reinvest or not rmp:
            if not rows or "reserve management" in text:
                raise ValueError("unrecognized New York Fed purchase terms")
            break
        rows.append(
            dict(
                start=_us_date(dates[1]),
                end=_us_date(dates[2]),
                rmp_bn=str(amount(rmp[1]) if rmp[1] else Decimal(0)),
                reinvest_bn=reinvest[1],
            )
        )
        if len(rows) == 2:
            break
    if not rows or any(r["end"] < r["start"] for r in rows):
        raise ValueError("missing or reversed RMP period")
    if len(rows) > 1 and rows[0]["start"] <= rows[1]["end"]:
        raise ValueError("ambiguous RMP schedule order")
    return rows


def purchase_schedule(raw):
    rows = []
    for row in csv.DictReader(StringIO(raw.decode("utf-8-sig"))):
        match = re.fullmatch(r"\$\s*([\d.]+)\s+billion", row["Maximum Operation Size"].strip(), re.I)
        period = re.sub(r"<br\s*/?>", " ", row["Period"]).split("-")
        if not match or len(period) != 2 or "purchase" not in row["Operation Type"].lower():
            raise ValueError("unverified purchase schedule")
        op, settle = (_us_date(row[k]) for k in ("Operation Date", "Settlement Date"))
        start, end = map(_us_date, period)
        if not start <= op <= end or settle < op or amount(match[1]) <= 0:
            raise ValueError("purchase dates or amount inconsistent")
        rows.append(
            dict(
                operation=op,
                settlement=settle,
                start=start,
                end=end,
                segment=re.sub(r"<br\s*/?>", " ", row["Security Type and Maturity"]).strip(),
                window_et=re.sub(r"<br\s*/?>", "", row["Operation Time (ET)"]).strip(),
                max_bn=match[1],
            )
        )
    if not rows or len({(r["operation"], r["segment"], r["window_et"]) for r in rows}) != len(rows):
        raise ValueError("empty or duplicate operations")
    return sorted(rows, key=lambda r: r["operation"])


def purchases(raw):
    out = {}
    for row in json.loads(raw)["treasury"]["auctions"]:
        if row["auctionStatus"] != "Results" or row["operationDirection"] != "P":
            continue
        identity = row["operationId"]
        value = amount(row["totalParAmtAccepted"]) / BN
        if identity in out or value < 0 or row["settlementDate"] < row["operationDate"]:
            raise ValueError("conflicting purchase results")
        out[identity] = dict(
            id=identity,
            operation=row["operationDate"],
            settlement=row["settlementDate"],
            updated_et=row["lastUpdated"],
            accepted_bn=str(value),
            kind=row["operationType"],
        )
    return sorted(out.values(), key=lambda r: r["operation"])


def qra_links(raw):
    wanted = {
        "Financing Estimates": "borrowing",
        "Policy Statement": "refund",
        "Auction Schedule: XML Format": "auctionplan",
        "Buyback Schedule: XML Format": "buyplan",
    }
    urls = {}
    for a in BeautifulSoup(raw, "html.parser").select("a[href]"):
        key = next((k for name, k in wanted.items() if _text(a).startswith(name)), None)
        if not key:
            continue
        url = urljoin("https://home.treasury.gov", a["href"])
        if not re.fullmatch(
            r"https://home\.treasury\.gov/(?:news/press-releases/[A-Za-z0-9]+/?|system/files/221/[\w.-]+\.xml)", url
        ):
            raise ValueError("unexpected Treasury refunding reference")
        if urls.setdefault(key, url) != url:
            raise ValueError("ambiguous refunding link")
    # Documents may be posted on different days. The collector reports each
    # missing document individually while preserving the verified releases.
    if not urls:
        raise ValueError("empty Treasury refunding index")
    return urls


def _announcement(raw):
    soup = BeautifulSoup(raw, "html.parser")
    clock = soup.select_one("article .field--name-field-news-publication-date time[datetime]")
    if not clock:
        raise ValueError("Treasury release time missing")
    ts = datetime.fromisoformat(clock["datetime"])
    if not ts.tzinfo:
        raise ValueError("Treasury release timezone missing")
    return ts.isoformat(), _text(clock.find_parent("article"))


def borrowing(raw):
    at, text = _announcement(raw)
    rows = []
    for m in re.finditer(
        r"During the (\w+)[–—-](\w+) (\d{4}) quarter, Treasury expects to borrow \$([\d,.]+) "
        r"(billion|trillion) in privately-held net marketable debt, assuming an end-of-(\w+) cash balance "
        r"of \$([\d,.]+) (billion|trillion)",
        text,
    ):
        month = list(month_name).index(m[2])
        if month % 3 or m[2] != m[6] or m[1] != month_name[month - 2]:
            raise ValueError("mismatched QRA quarter")
        rows.append(
            dict(
                quarter=f"{m[3]}Q{month // 3}",
                net_borrowing_bn=str(_billions(m[4], m[5])),
                tga_target_bn=str(_billions(m[7], m[8])),
            )
        )
    if len(rows) != 2 or rows[0]["quarter"] >= rows[1]["quarter"]:
        raise ValueError("missing two projected QRA quarters")
    return dict(published_at=at, quarters=rows)


def cash_path(raw):
    at, text = _announcement(raw)
    target = re.search(r"\$([\d,.]+) (billion|trillion) cash balance at the end of (\w+)", text)
    peak = re.search(
        r"\(TGA\) could peak at \$([\d,.]+) (trillion|billion) \(plus or minus "
        r"\$([\d,.]+) (trillion|billion)\) in ([^.]+)\.",
        text,
    )
    if not target or not peak:
        raise ValueError("no comparable TGA peak projection")
    estimate, error = _billions(peak[1], peak[2]), _billions(peak[3], peak[4])
    published = datetime.fromisoformat(at).astimezone(ET)
    windows = []
    for part in re.split(r",\s*and\s+|\s+and\s+|,\s*", peak[5].strip()):
        match = re.fullmatch(r"(early|mid|late)[- ](\w+)", part.strip())
        if not match:
            raise ValueError("unrecognized Treasury projection window")
        month = list(month_name).index(match[2])
        windows.append(dict(month=f"{published.year + (month < published.month)}-{month:02}", part=match[1]))
    return dict(
        published_at=at,
        anchor_month=target[3],
        anchor_bn=str(_billions(target[1], target[2])),
        windows=windows,
        peak_bn=str(estimate),
        tolerance_bn=str(error),
        lower_bn=str(estimate - error),
        upper_bn=str(estimate + error),
    )


def reserve_demand(history, meta):
    source = json.loads(meta)["interactive"]
    stamp = re.sub(
        r"\b([ap])\.m\.?",
        lambda m: f"{m.group(1).upper()}M",
        source["latestRelease"]["info"].strip(),
        flags=re.I,
    )
    ts = datetime.strptime(stamp, "%I:%M %p ET %B %d, %Y").replace(tzinfo=ET)
    reader = csv.reader(StringIO(history.decode("utf-8-sig")))
    columns = next(reader)
    if columns[:4] != [
        "Date",
        "Elasticity - 50th percentile (main)",
        "Elasticity - 2.5th percentile",
        "Elasticity - 97.5th percentile",
    ]:
        raise ValueError("unexpected RDE fields")
    values = []
    for row in reader:
        if not row:
            continue
        observed = _us_date(row[0])
        if observed > str(ts.date()):
            raise ValueError("RDE history newer than its published edition")
        mid, lo, hi = map(amount, row[1:4])
        if not lo <= mid <= hi:
            raise ValueError("invalid RDE interval")
        values.append(
            dict(date=observed, median_bp=str(mid), lower_bp=str(lo), upper_bp=str(hi), includes_zero=lo <= 0 <= hi)
        )
    if not values or (ts.date() - date.fromisoformat(values[-1]["date"])).days > 31:
        raise ValueError("RDE release and data dates do not match")
    return dict(published_at=ts.isoformat(), estimates=values[-6:])


def acm_daily(raw, as_of):
    book = xlrd.open_workbook(file_contents=raw, on_demand=True)
    try:
        sheet = book.sheet_by_name("ACM Daily")
        columns = sheet.row_values(0)
        indices = [columns.index(k) for k in ("DATE", "ACMY10", "ACMTP10", "ACMRNY10")]
        rows = {}
        for idx in range(sheet.nrows - 1, 0, -1):
            dt, y, tp, rn = [sheet.cell_value(idx, j) for j in indices]
            observed = datetime.strptime(dt, "%d-%b-%Y").date()
            if observed > as_of:
                continue
            if observed < as_of - timedelta(days=60):
                break
            if abs(amount(y) - amount(tp) - amount(rn)) > Decimal("0.00001") or str(observed) in rows:
                raise ValueError("ACM fitted-yield reconciliation failed")
            rows[str(observed)] = dict(fitted_pct=str(y), premium_pct=str(tp), risk_neutral_pct=str(rn))
        if not rows:
            raise ValueError("no recent daily ACM estimates")
        return rows
    finally:
        book.release_resources()
