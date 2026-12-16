"""Explicit weekly supplements. Network requests are never made by research readers."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import partial
from hashlib import sha256
import json
from pathlib import Path

import httpx

from apps.collectors.fred.collector import collect_fred_series, parse_fred_payload
from apps.collectors.research.weekly_gold import _CBOE, _document
from apps.features.research.market_risk_capex import ISSUERS, OCF_TAG, build_capex
from apps.parsers.research.market_risk import breadth, crude_settlements, debt, forward_pe, nasdaq_closes, net_interest
from apps.parsers.research.weekly_markets import cboe_closes

# The warehouse may still carry Thursday's high-yield spread on the next business day.
# Compare the same FRED vintage for both credit indexes when a newer release is available.
FRED_REFRESH = {"BAMLH0A0HYM2", "DTWEXBGS"}
FRED_SUPPLEMENT = {
    "BAMLH0A0HYM2": "BAMLH0A0HYM2",
    "DTWEXBGS": "DTWEXBGS",
    "BAMLC0A0CM": "BAMLC0A0CM",
    "CCSA": "CCSA",
    "DRCRELEXFACBS": "CRE",
    "GASDESW": "DIESEL",
    "A191RL1Q225SBEA": "A191RL1Q225SBEA",
    "PB0000031Q225SBEA": "PB0000031Q225SBEA",
    "PPIFID": "PPIFID",
    "WPSFD49116": "WPSFD49116",
    "NASDAQSOX": "SOX",
    "WLRRAA": "H41_RRP",
    "WREPO": "H41_REPO",
    "WPC": "H41_PRIMARY",
    "DFEDTARL": "DFEDTARL",
    "DFEDTARU": "DFEDTARU",
}
_FISCAL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"


def _cboe(raw, day, ticker):
    rows = cboe_closes(raw, day, ticker, lookback_days=57)
    return {"VIXCLS" if ticker == "VIX" else ticker: {r["date"]: str(r["value"]) for r in rows}}


def requests_for_week(day: date):
    start = day - timedelta(days=57)
    for ticker in ("SPX", "VIX", "RUT"):
        yield ticker, f"{_CBOE}{ticker}_History.csv", partial(_cboe, day=day, ticker=ticker)
    for ticker in ("SOXX", "QQQ"):
        url = f"https://api.nasdaq.com/api/quote/{ticker}/historical?assetclass=etf&fromdate={start}&todate={day}&limit=65"
        yield ticker, url, partial(nasdaq_closes, day=day, symbol=ticker)
        yield (
            f"{ticker}_PE",
            f"https://stockanalysis.com/etf/{ticker.lower()}/",
            partial(forward_pe, day=day, symbol=ticker),
        )
    prior_end = day.replace(day=1) - timedelta(days=1)
    month = prior_end.replace(day=min(day.day, prior_end.day))
    for observed in (day, day - timedelta(days=7), month):
        yield (
            f"breadth_{observed}",
            f"https://deanfi.com/insights/marketpulse/{observed}/",
            partial(breadth, day=observed),
        )
    for observed in (day, day - timedelta(days=7)):
        slug = f"friday-{observed:%B}-{observed.day}".lower()
        url = f"https://buttondown.com/bertbeck/archive/energy-edge-after-market-recap-{slug}/"
        yield f"oil_{observed}", url, partial(crude_settlements, day=observed)
    yield (
        "DEBT",
        (
            f"{_FISCAL}v2/accounting/od/debt_to_penny?fields=record_date,tot_pub_debt_out_amt"
            f"&filter=record_date:gte:{start},record_date:lte:{day}&sort=-record_date&page[size]=64"
        ),
        partial(debt, day=day),
    )
    yield (
        "MTS",
        (
            f"{_FISCAL}v1/accounting/mts/mts_table_9?filter=classification_desc:eq:Net%20Interest,record_date:lte:{day}"
            "&sort=-record_date&page[size]=2"
        ),
        partial(net_interest, day=day),
    )


def _sec_urls():
    for name, (cik, tag) in ISSUERS.items():
        for field, concept in (("cash_capex", tag), ("operating_cash_flow", OCF_TAG)):
            yield name, field, f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{concept}.json"


def _download(client, root, day, key, url):
    try:
        _, ref = _document(client, root, day, url)
        return key, ref, None
    except httpx.HTTPStatusError as exc:
        reason = f"HTTP {exc.response.status_code}"
    except httpx.RequestError as exc:
        reason = type(exc).__name__
    return key, None, dict(source=key, url=url, reason=reason)


def capture_public(root: Path, day: date, *, api_key=None):
    """Capture raw public inputs. Only explicit weekly runs call this function."""
    refs, gaps = {}, []

    def add(result):
        key, receipt, error = result
        if error:
            gaps.append(error)
        else:
            refs[key] = receipt

    # FRED TLS handshakes can fail independently. Reuse one established connection for this small batch.
    with httpx.Client(
        timeout=16, trust_env=False, limits=httpx.Limits(max_connections=1, keepalive_expiry=30)
    ) as client:
        data = collect_fred_series(
            storage_root=root,
            retrieved_date=datetime.now(UTC).date().isoformat(),
            symbols=tuple(FRED_SUPPLEMENT),
            api_key=api_key,
            shared_client=client,
        )
    for symbol in FRED_SUPPLEMENT:
        url = f"https://fred.stlouisfed.org/series/{symbol}"
        p = next((p for p in data.points if p.symbol == symbol), None)
        if not p:
            failed = next((r for r in data.source_refs if r.get("symbol") == symbol), {})
            gaps.append(dict(source=symbol, url=url, reason=failed.get("reason_code", "no_observations")))
            continue
        refs[symbol] = dict(
            url=url,
            retrieved_at=p.retrieved_at,
            raw_path=p.raw_path,
            sha256=sha256((root / p.raw_path).read_bytes()).hexdigest(),
        )

    # Retry dropped connections once, never an HTTP error or an unavailable quota.
    with httpx.Client(
        timeout=18,
        transport=httpx.HTTPTransport(retries=1),
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/136.0.0.0 Safari/537.36"},
    ) as client:
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(_download, client, root, day, key, url) for key, url, _ in requests_for_week(day)]
            for job in jobs:
                add(job.result())
    with httpx.Client(
        timeout=18,
        transport=httpx.HTTPTransport(retries=1),
        headers={"User-Agent": "FinanceAgent personal research 1.0 (public financial statements)"},
    ) as client:
        for company, field, url in _sec_urls():
            result = _download(client, root, day, f"{company}.{field}", url)
            add(result)
            if result[2] and result[2]["reason"] in {"HTTP 403", "HTTP 429"}:
                break
    return dict(week_end=str(day), receipts=refs, gaps=gaps)


def _verified_bytes(root, ref, url, day, cutoff, *, fred=None):
    fetched = datetime.fromisoformat(ref["retrieved_at"])
    if ref["url"] != url or not fetched.tzinfo or not day <= fetched.date() or fetched > cutoff:
        raise ValueError("source or collection time mismatch")
    file = (root / ref["raw_path"]).resolve()
    if fred:
        expected = root / "raw/macro/fred" / str(fetched.date())
        if file.parent != expected or not file.name.startswith(f"{fred}-"):
            raise ValueError("FRED series or collection date mismatch")
    elif file != root / "raw/research_weekly" / str(day) / ref["sha256"]:
        raise ValueError("weekly capture location mismatch")
    raw = file.read_bytes()
    if sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("weekly input hash mismatch")
    return raw


def parse_public(capture, root: Path, day: date, cutoff: datetime):
    """Decode both live and offline inputs through the same parsers. Refuse to replace an invalid original."""
    if capture["week_end"] != str(day):
        raise ValueError("weekly capture date mismatch")
    series, sources, gaps, documents = {}, {}, list(capture["gaps"]), {}
    refs = capture["receipts"]

    def read(key, url, *, fred=None):
        if key not in refs:
            if not any(g["source"] == key for g in gaps):
                gaps.append(dict(source=key, reason="not_captured", url=url))
            return None
        return _verified_bytes(root, refs[key], url, day, cutoff, fred=fred)

    for key, symbol in FRED_SUPPLEMENT.items():
        if key in FRED_REFRESH and key not in refs:
            continue
        url = f"https://fred.stlouisfed.org/series/{key}"
        raw = read(key, url, fred=key)
        if raw is None:
            continue
        ref = refs[key]
        result = parse_fred_payload(
            symbol=key,
            payload=json.loads(raw),
            retrieved_date=str(day),
            raw_path=ref["raw_path"],
            source_url=url,
            retrieved_at=ref["retrieved_at"],
        )
        values = {}
        for point in result.points:
            if values.setdefault(point.date, str(point.value)) != str(point.value):
                raise ValueError(f"conflicting FRED {key} on {point.date}")
        if not values:
            gaps.append(dict(source=key, reason="empty_observation_window"))
            continue
        series[symbol] = values
        sources[symbol] = [dict(source_key=key, **ref)]

    for key, url, parser in requests_for_week(day):
        raw = read(key, url)
        if raw is None:
            continue
        try:
            result = parser(raw)
            if not result or not all(result.values()):
                raise ValueError("empty weekly window")
        except (ValueError, KeyError, TypeError) as exc:
            gaps.append(dict(source=key, reason=f"{type(exc).__name__}: {str(exc)[:120]}", url=url))
            continue
        for identifier, values in result.items():
            symbol, _, contract = identifier.partition("/")
            ref = dict(source_key=key, dates=[min(values), max(values)], **refs[key])
            if contract:
                if str(day) not in values and (symbol not in sources or sources[symbol][0]["contract"] != contract):
                    gaps.append(dict(source=symbol, reason="incomparable_delivery_month", contract=contract))
                    continue
                ref.update(contract=contract, evidence_kind="reported_settlement")
            series.setdefault(symbol, {}).update(values)
            sources.setdefault(symbol, []).append(ref)

    for company, field, url in _sec_urls():
        key = f"{company}.{field}"
        raw = read(key, url)
        if raw is not None:
            documents.setdefault(company, {})[field] = json.loads(raw)
            sources[key] = [dict(source_key=key, **refs[key])]
    capex = build_capex(documents, week_end=day)
    if capex["status"] != "available":
        gaps.append(dict(source="SEC", reason=capex.get("reason", capex["status"])))
    return dict(series=series, sources=sources, gaps=gaps, capex=capex)
