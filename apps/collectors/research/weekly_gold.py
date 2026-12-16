"""Public releases that are missing or delayed at the weekend warehouse cutoff.

This collection runs only during an explicit weekly generation. Reads, previews and
historical replays consume the frozen observations and never initiate requests.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
import re
from zipfile import BadZipFile

import httpx
from bs4 import BeautifulSoup

from apps.collectors.market.tradingview_chart import collect_tradingview_chart
from apps.parsers.research.weekly_markets import cboe_closes, iau_tonnes, ny_fed_calendar, reserve_tonnage
from apps.parsers.research.weekly_rates import parse_auctions, parse_h41
from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle

_CBOE = "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/"
_IAU = "https://www.ishares.com/us/products/239561/ishares-gold-trust-fund"
_NY_FED = "https://www.newyorkfed.org/research/calendars/"
_H41 = "https://www.federalreserve.gov/releases/h41/current/"
_AUCTIONS = "https://www.treasurydirect.gov/TA_WS/securities/auctioned?format=json&type="
_SAFE = "https://www.safe.gov.cn"


def _document(client, root, day, url):
    # Only canonical HTTPS endpoints or validated SAFE year/workbook paths are requested.
    response = client.get(url)
    received = datetime.now(UTC).isoformat()
    response.raise_for_status()
    raw = response.content
    digest = sha256(raw).hexdigest()
    relative = Path("raw/research_weekly") / str(day) / digest
    write_immutable_artifact_bundle([ImmutableArtifactItem(root / relative, raw, "binary")], storage_root=root)
    return raw, dict(url=url, retrieved_at=received, sha256=digest, raw_path=relative.as_posix())


def _reserves(get, day):
    html, listing = get(_SAFE + "/en/ForexReserves/index.html")
    year = (day.replace(day=1) - timedelta(days=1)).year
    year_links = {
        a["href"]
        for a in BeautifulSoup(html, "html.parser").select("a[href]")
        if a.get_text(" ", strip=True) == f"Official Reserve Assets ({year})"
        and re.fullmatch(r"/en/\d{4}/\d{4}/\d+\.html", a["href"])
    }
    if len(year_links) != 1:
        raise ValueError("official reserve year not listed")
    index, page = get(_SAFE + year_links.pop())
    books = {
        a["href"]
        for a in BeautifulSoup(index, "html.parser").select("a[href]")
        if re.fullmatch(r"/en/file/file/\d{8}/[a-f\d]+\.xlsx", a["href"])
    }
    if len(books) != 1:
        raise ValueError("ambiguous official reserve workbook")
    raw, receipt = get(_SAFE + books.pop())
    return reserve_tonnage(raw, day), {**receipt, "index": page, "directory": listing}


def collect_weekly_sources(root: Path, day: date, *, client=None):
    """Keep a receipt or a named data gap per source. No fallback to a different instrument."""
    months = sorted({(day + timedelta(days=n)).replace(day=1) for n in (-4, 0, 7)})
    jobs = {
        "SPX": ("Cboe 标普500", _CBOE + "SPX_History.csv", lambda raw: cboe_closes(raw, day, "SPX")),
        "VIXCLS": ("Cboe VIX", _CBOE + "VIX_History.csv", lambda raw: cboe_closes(raw, day, "VIX")),
        "IAU": ("iShares IAU 持金量", _IAU, lambda raw: iau_tonnes(raw, day)),
        "SAFE_GOLD": ("国家外汇管理局黄金储备", None, None),
        "H41": ("美联储 H.4.1", _H41, lambda raw: parse_h41(raw, day)),
        "Note": ("美国财政部中期国债拍卖", _AUCTIONS + "Note", lambda raw: parse_auctions(raw, day, "Note")),
        "Bond": ("美国财政部长债拍卖", _AUCTIONS + "Bond", lambda raw: parse_auctions(raw, day, "Bond")),
    }
    for month in months:
        slug = month.strftime("i-%b%y").lower()
        jobs[slug] = ("纽约联储经济日历", f"{_NY_FED}{slug}.html", lambda raw, m=month: ny_fed_calendar(raw, m, day))
    result = dict(observations={}, sources=[], calendar=[], gaps=[], receipts={})
    units = {"SPX": "点", "VIXCLS": "点", "IAU": "吨", "SAFE_GOLD": "万盎司"}

    def fetch(key):
        label, url, parse = jobs[key]
        receipt = None
        try:
            if key == "SAFE_GOLD":
                data, receipt = _reserves(get, day)
            else:
                content, receipt = get(url)
                data = parse(content)
            return key, receipt, data, None
        except (httpx.HTTPError, ValueError, KeyError, BadZipFile) as exc:
            reason = (
                f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
            )
            return key, receipt, [], reason

    def get(url):
        return _document(session, root, day, url)

    with nullcontext(client) if client is not None else httpx.Client(timeout=15) as session:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for key, receipt, rows, error in pool.map(fetch, jobs):
                label, url, _ = jobs[key]
                if receipt:
                    result["receipts"][key] = receipt
                if error or not rows:
                    # An auction need not occur every week.
                    if error or key not in ("Bond", "Note"):
                        result["gaps"].append(
                            dict(source=label, url=url or _SAFE, reason=error or "no_current_observation")
                        )
                    continue
                proof = {k: receipt[k] for k in ("url", "retrieved_at", "sha256", "raw_path")}
                if key in units:
                    result["observations"][key] = dict(
                        source=label, unit=units[key], history=[{**r, **proof} for r in rows]
                    )
                elif key.startswith("i-"):
                    result["calendar"].extend(dict(**r, source="ny_fed_calendar", **proof) for r in rows)
                else:
                    result["sources"].extend(dict(label=label, published_bjt=None, **proof) | r for r in rows)
    # The regular morning archive may stop before the New York close. Fetch the
    # completed 1h bars back through the prior Friday for like-for-like endpoints.
    result["charts"] = collect_tradingview_chart(
        retrieved_date=str(datetime.now(UTC).date()),
        storage_root=root,
        resolution="60",
        symbols=("TVC:DXY", "TVC:US02Y", "TVC:US10Y", "TVC:US30Y", "NYMEX:CL1!", "ICEEUR:BRN1!"),
        bar_count=180,
    )
    return result
