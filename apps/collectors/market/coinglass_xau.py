"""Collect the CoinGlass public XAU open interest page and archive its HTML evidence."""

import json
import math
import re
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle

SOURCE = "coinglass_xau_futures"
SOURCE_URL = "https://www.coinglass.com/zh/open-interest/XAU"

# Only the XAU summary supplies the native OI changes. The exchange ranking
# covers a different universe (XAU + GOLD) and must never enter these metrics.
_FIELDS = {
    "price_usd": ("market.price", "USD"),
    "price_change_pct_24h": ("market.h24PriceChangePercent", "%"),
    "open_interest_xau": ("market.openInterestAmount", "XAU"),
    "open_interest_change_xau_24h": ("market.h24OiAmountChange", "XAU"),
    "open_interest_change_pct_xau_24h": ("market.h24OiAmountChangePercent", "%"),
    "open_interest_usd": ("market.openInterest", "USD"),
    "open_interest_change_pct_24h": ("market.h24OiChangePercent", "%"),
    "volume_24h_usd": ("market.volUsd", "USD"),
    "volume_change_pct_24h": ("overview.futuresVolChangePercent24h", "%"),
    "high_price_24h_usd": ("range.high", "USD"),
    "low_price_24h_usd": ("range.low", "USD"),
    "funding_rate_pct_8h": ("funding.ratePercent", "%"),
    "funding_rate_annualized_pct": ("funding.annualizedPercent", "%"),
    "long_liquidations_24h_usd": ("overview.liquidation24h.longUsd", "USD"),
    "short_liquidations_24h_usd": ("overview.liquidation24h.shortUsd", "USD"),
    "futures_net_flow_24h_usd": ("overview.futuresNetflow24h", "USD"),
    "taker_buy_sell_ratio_24h": ("overview.futuresTakerRatio24h", "ratio"),
    "taker_buy_pct_24h": ("overview.futuresTakerBuySharePercent24h", "%"),
    "taker_buy_24h_usd": ("overview.futuresTakerBuyUsd24h", "USD"),
    "taker_sell_24h_usd": ("overview.futuresTakerSellUsd24h", "USD"),
}
METRIC_UNITS = {name: unit for name, (_, unit) in _FIELDS.items()}


def _number(snap: dict, path: str) -> float | None:
    value = snap
    for key in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    if type(value) not in (float, int):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _time(milliseconds: int) -> str:
    if type(milliseconds) is not int or not 10**12 <= milliseconds < 10**13:
        raise ValueError("CoinGlass snapshot requires a millisecond timestamp")
    return datetime.fromtimestamp(milliseconds / 1000, UTC).isoformat()


def _distribution(summary: dict) -> dict | None:
    scope = summary.get("exchangeScope") or {}
    symbols = scope.get("symbols")
    timestamp = summary["blockTimes"].get("exchanges")
    if not timestamp or not summary.get("exchanges") or not isinstance(symbols, list) or "XAU" not in symbols:
        return None
    return {
        "symbols": symbols, "observed_at": _time(timestamp),
        "open_interest_usd": _number(scope, "openInterest"),
        "venues": [
            {"name": row["exchangeName"], "oi_usd": _number(row, "openInterest"),
             "share_pct": _number(row, "rate"), "change_pct_24h": _number(row, "h24Change")}
            for row in summary["exchanges"]
        ],
    }


def _parse(html: str) -> dict:
    script = BeautifulSoup(html, "html.parser").select_one("script#__NEXT_DATA__")
    if not script or not script.string:
        raise ValueError("CoinGlass HTML missing __NEXT_DATA__")
    props = json.loads(script.string)["props"]["pageProps"]
    initial = props["initial"]
    summary, overview = initial["detailSummary"], initial["overview"]
    values = overview["values"]
    if (any(obj.get("symbol") != "XAU" for obj in (props, summary, overview))
            or values.get("hasFutures") is not True or summary.get("supported") is not True):
        raise ValueError("CoinGlass page is missing the XAU futures identity")
    ref = values.get("representativeMarket")
    if not isinstance(ref, dict) or type(ref.get("type")) is not int or ref["type"] != 1:
        raise ValueError("CoinGlass XAU futures reference market missing or invalid")
    market = {"exchange": ref.get("exchange"), "instrument": ref.get("instrumentId"), "quote_currency": ref.get("quoteAsset")}
    if not all(isinstance(v, str) and v.strip() for v in market.values()):
        raise ValueError("CoinGlass XAU reference market identity incomplete")
    pair = rf"XAU[-_/]?{re.escape(market['quote_currency'])}(?:[-_/].+)?"
    if not re.fullmatch(pair, market["instrument"], re.IGNORECASE):
        raise ValueError("CoinGlass XAU reference instrument and quote mismatch")

    observed = _time(summary["blockTimes"].get("market"))
    stats = summary["market"]
    if stats.get("dataPending") is not False or summary.get("amountBasis") is not True:
        raise ValueError("CoinGlass XAU native open interest not confirmed")
    sources = overview["sources"]
    funding_status = sources.get("headerFunding", {}).get("status")
    range_status = sources.get("headerRange", {}).get("status")
    funding = values.get("funding") or {}
    inputs = {
        "market": stats,
        "overview": values if sources.get("futures", {}).get("status") == "ready" else None,
        "range": values.get("priceRange24h") if range_status == "ready" else None,
        "funding": funding if funding.get("intervalHours") == 8 and funding_status in ("ready", "partial") else None,
    }
    metrics = {name: _number(inputs, path) for name, (path, _) in _FIELDS.items()}
    # Other flow bases, such as exchange deposits, cannot stand in for taker Delta.
    if str(values.get("netflowBasis")).partition(";")[0] != "24h_taker_buy_minus_sell_usd":
        metrics["futures_net_flow_24h_usd"] = None
    price_fields = {"price_usd", "price_change_pct_24h", "high_price_24h_usd", "low_price_24h_usd"}
    if not any(value is not None for name, value in metrics.items() if name not in price_fields):
        raise ValueError("CoinGlass snapshot contains no futures metrics")
    return {
        "observed_at": observed, "reference_market": market, "metrics": metrics,
        "distribution": _distribution(summary), "overview_read_at": _time(overview["readTime"]),
        "funding_status": funding_status, "range_status": range_status,
        "funding_coverage": {
            "included": _number(funding, "includedMarketCount"),
            "eligible": _number(funding, "eligibleMarketCount"),
            "source_time_known": funding.get("sourceTimestampKnown") is True,
        },
        "summary_partial": summary.get("partial") is True,
    }


def fetch_xau_futures(*, storage_root: Path, client: httpx.Client | None = None) -> dict:
    if client is None:
        with httpx.Client(timeout=30) as caller:
            return fetch_xau_futures(storage_root=storage_root, client=caller)
    response = client.get(SOURCE_URL)
    response.raise_for_status()
    retrieved_at = datetime.now(UTC).isoformat()
    content = response.content
    snapshot = _parse(response.text)
    observed_at = snapshot["observed_at"]
    times = [observed_at, snapshot["overview_read_at"]]
    if snapshot["distribution"]:
        times.append(snapshot["distribution"]["observed_at"])
    if max(map(datetime.fromisoformat, times)) > datetime.fromisoformat(retrieved_at):
        raise ValueError("CoinGlass observation is in the future")
    raw_path = Path("raw") / SOURCE / observed_at[:10] / (sha256(content).hexdigest() + ".html")
    write_immutable_artifact_bundle(
        [ImmutableArtifactItem(storage_root / raw_path, content, "text")], storage_root=storage_root
    )
    return {
        "source": SOURCE,
        "source_url": SOURCE_URL,
        "raw_path": raw_path.as_posix(),
        "retrieved_at": retrieved_at,
        **snapshot,
    }
