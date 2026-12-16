"""Explicit public-source collection and verified offline replay for the liquidity monitor."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.parse import urljoin
import re

from bs4 import BeautifulSoup
import httpx

from apps.parsers.research.policy_liquidity import ET, qra_links
from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle


_NY = "https://www.newyorkfed.org"
_API = "https://markets.newyorkfed.org/api"
_FISCAL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1"
_QRA = "https://home.treasury.gov/policy-issues/financing-the-government/quarterly-refunding"
_TD = "https://www.treasurydirect.gov/TA_WS/securities"
_RDE = f"{_NY}/medialibrary/research/interactives/data/elasticity"
_QRA_DOCS = ("borrowing", "refund", "auctionplan", "buyplan", "prior_borrowing")


def official_urls(day: date):
    start = day.replace(day=1)
    previous = start - timedelta(days=1)
    # The monthly statement is a stock as of last month-end, limited to the next three months.
    month_index = start.month + 2
    end = date(start.year + month_index // 12, month_index % 12 + 1, 1) - timedelta(days=1)
    window = f"startDate={day - timedelta(days=35)}&endDate={day}"
    return {
        "rmp": f"{_NY}/markets/domestic-market-operations/monetary-policy-implementation/treasury-securities/treasury-securities-operational-details",
        "sched": f"{_NY}/medialibrary/media/markets/treasury-securities-schedule/current-schedule.csv",
        "tsyops": f"{_API}/tsy/all/results/details/search.json?startDate={day - timedelta(days=28):%m/%d/%Y}&endDate={day:%m/%d/%Y}&securityType=treasury",
        "qra": f"{_QRA}/most-recent-quarterly-refunding-documents",
        "qra_past": f"{_QRA}/quarterly-refunding-archives/quarterly-refunding-financing-estimates-by-calendar-year",
        "direct": f"{_TD}/announced?format=json",
        "auctioned": f"{_TD}/auctioned?format=json",
        "mspd": f"{_FISCAL}/debt/mspd/mspd_table_3_market?filter=record_date:eq:{previous},maturity_date:gte:{start},maturity_date:lte:{end}&sort=maturity_date&page[size]=1000",
        "tga_daily": f"{_FISCAL}/accounting/dts/operating_cash_balance?filter=record_date:gte:{previous.replace(day=1)},record_date:lte:{day}&sort=-record_date&page[size]=200",
        "sofr": f"{_API}/rates/secured/sofr/search.json?{window}",
        "overnight": f"{_API}/rates/unsecured/effr/search.json?{window}",
        "srf_allot": f"{_API}/rp/results/search.json?{window}&operationTypes=Repo&method=allotment",
        "rde_csv": f"{_RDE}/elasticity-data.csv",
        "rdemeta": f"{_RDE}/elasticity-content.json",
        "acmfile": f"{_NY}/medialibrary/media/research/data_indicators/ACMTermPremium.xls",
        "soma": f"{_API}/soma/summary.json",
    }


def _linked_urls(data, gaps):
    if "qra" not in data:
        return {}
    try:
        urls = qra_links(data["qra"])
    except ValueError as exc:
        gaps.append(dict(source="qra", reason=str(exc)))
        return {}
    if "qra_past" in data and "borrowing" in urls:
        links = [
            urljoin(_QRA, a["href"]) for a in BeautifulSoup(data["qra_past"], "html.parser").select("table a[href]")
        ]
        if (
            len(links) >= 2
            and links[0] == urls["borrowing"]
            and re.fullmatch(r"https://home\.treasury\.gov/news/press-releases/[A-Za-z0-9]+/?", links[1])
        ):
            urls["prior_borrowing"] = links[1]
    return urls


def _path(day, digest):
    return Path("raw/policy_liquidity") / str(day) / digest


def capture(root, day, *, client=None):
    """Return a manifest. No credentials, following arbitrary links, or background refresh."""
    errors, refs, discovery = [], {}, {}
    if client is None:
        with httpx.Client(
            timeout=20,
            transport=httpx.HTTPTransport(retries=1),
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/136.0.0.0 Safari/537.36"},
        ) as connection:
            return capture(root, day, client=connection)

    def download(item):
        key, url = item
        try:
            response = client.get(url).raise_for_status()
        except httpx.HTTPStatusError as exc:
            return key, None, f"HTTP {exc.response.status_code}"
        except httpx.RequestError as exc:
            return key, None, type(exc).__name__
        return key, (response.content, datetime.now(UTC).isoformat()), None

    def batch(urls):
        with ThreadPoolExecutor(max_workers=4) as pool:
            for key, result, error in pool.map(download, urls.items()):
                if error:
                    errors.append(dict(source=key, reason=error, url=urls[key]))
                    continue
                raw, timestamp = result
                digest = sha256(raw).hexdigest()
                path = _path(day, digest)
                write_immutable_artifact_bundle([ImmutableArtifactItem(root / path, raw, "binary")], storage_root=root)
                refs[key] = dict(
                    source_key=key, raw_path=str(path), sha256=digest, retrieved_at=timestamp, url=urls[key]
                )
                if key in {"qra", "qra_past"}:
                    discovery[key] = raw

    batch(official_urls(day))
    batch(_linked_urls(discovery, errors))
    return dict(day=str(day), receipts=refs, gaps=errors)


def replay(root, manifest, cutoff):
    """Check the binding to the official source, market date, capture time and bytes before parsing."""
    day = cutoff.astimezone(ET).date()
    if not cutoff.tzinfo or manifest["day"] != str(day):
        raise ValueError("wrong policy monitoring day")
    refs = manifest["receipts"]
    errors, data = list(manifest["gaps"]), {}

    def read(urls):
        for key, url in urls.items():
            if key not in refs:
                continue
            ref = refs[key]
            ts = datetime.fromisoformat(ref["retrieved_at"])
            digest = ref["sha256"]
            expected = root / _path(day, digest)
            if (
                key != ref["source_key"]
                or url != ref["url"]
                or not ts.tzinfo
                or ts > cutoff
                or ts.astimezone(ET).date() != day
                or not re.fullmatch("[0-9a-f]{64}", digest)
                or root / ref["raw_path"] != expected
                or expected.resolve() != expected
            ):
                raise ValueError(f"{key} policy source or time mismatch")
            raw = expected.read_bytes()
            if sha256(raw).hexdigest() != digest:
                raise ValueError(f"{key} policy source digest mismatch")
            data[key] = raw

    base = official_urls(day)
    read(base)
    read(_linked_urls(data, errors))
    if data.keys() != refs.keys():
        raise ValueError("unrecognized or unverified policy reference")
    for key in (*base, *_QRA_DOCS):
        if key not in refs and not any(g["source"] == key for g in errors):
            errors.append(dict(source=key, reason="not_captured"))
    return data, errors
