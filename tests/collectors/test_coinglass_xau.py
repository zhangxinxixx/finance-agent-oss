import json
from datetime import UTC, datetime

import httpx
import pytest

from apps.collectors.market.coinglass_xau import METRIC_UNITS, SOURCE_URL, fetch_xau_futures


@pytest.fixture
def props():
    timestamp = 1795771609804
    return {"symbol": "XAU", "initial": {
        "detailSummary": {
            "symbol": "XAU", "supported": True, "amountBasis": True,
            "blockTimes": {"market": timestamp, "exchanges": timestamp - 1000},
            "market": {
                "price": 3686.81, "h24PriceChangePercent": 3.03, "dataPending": False,
                "openInterest": 1543598053.1409, "h24OiChangePercent": 10.6,
                "openInterestAmount": 2050, "h24OiAmountChange": 50, "h24OiAmountChangePercent": 2.5,
                "volUsd": 4114679288.9352,
            },
            "exchangeScope": {"symbols": ["XAU", "GOLD"], "openInterest": 1700000000},
            "exchanges": [{"exchangeName": "MEXC", "openInterest": 170000000, "rate": 10, "h24Change": -3}],
        },
        "overview": {
            "symbol": "XAU", "readTime": timestamp + 1500,
            "sources": {key: {"status": "ready"} for key in ("headerFunding", "headerRange", "futures")},
            "values": {
                "hasFutures": True,
                "representativeMarket": {"exchange": "Binance", "instrumentId": "XAUUSDT", "type": 1, "quoteAsset": "USDT"},
                "priceRange24h": {"high": 3691.46, "low": 3558.78},
                "futuresVolChangePercent24h": -61.04,
                "funding": {"intervalHours": 8, "ratePercent": 0.000083696198, "annualizedPercent": 0.09164733681,
                            "includedMarketCount": 12, "eligibleMarketCount": 15, "sourceTimestampKnown": False},
                "liquidation24h": {"longUsd": 234560.72904204, "shortUsd": 3616309.3236572},
                "netflowBasis": "24h_taker_buy_minus_sell_usd; trading_activity_not_onchain_or_exchange_deposits",
                "futuresNetflow24h": -6475246.903675, "futuresTakerRatio24h": 0.996506723945,
                "futuresTakerBuySharePercent24h": 49.91251529,
            },
        },
    }}


def page(props):
    payload = json.dumps({"props": {"pageProps": props}})
    return f'<html lang="zh"><title>黄金</title><script id="__NEXT_DATA__">{payload}</script></html>'.encode()


def fetch(root, body, status=200):
    def handler(request):
        assert str(request.url) == SOURCE_URL
        assert request.method == "GET"
        assert "authorization" not in request.headers
        return httpx.Response(status, content=body)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return fetch_xau_futures(storage_root=root, client=client)


def test_public_snapshot_and_immutable_evidence(tmp_path, props):
    body = page(props)
    start = datetime.now(UTC)
    snapshot = fetch(tmp_path, body)
    assert snapshot["source"] == "coinglass_xau_futures"
    assert snapshot["source_url"] == SOURCE_URL
    observed = datetime.fromisoformat(snapshot["observed_at"])
    assert observed.utcoffset().total_seconds() == 0
    assert round(observed.timestamp() * 1000) == props["initial"]["detailSummary"]["blockTimes"]["market"]
    assert start <= datetime.fromisoformat(snapshot["retrieved_at"]) <= datetime.now(UTC)
    assert snapshot["reference_market"] == {"exchange": "Binance", "instrument": "XAUUSDT", "quote_currency": "USDT"}
    assert snapshot["distribution"]["symbols"] == ["XAU", "GOLD"]
    assert snapshot["distribution"]["open_interest_usd"] == 1700000000
    assert snapshot["funding_coverage"] == {"included": 12, "eligible": 15, "source_time_known": False}
    assert snapshot["distribution"]["venues"][0]["change_pct_24h"] == -3
    metrics = snapshot["metrics"]
    assert metrics == {
        "open_interest_xau": 2050, "open_interest_change_xau_24h": 50, "open_interest_change_pct_xau_24h": 2.5,
        "taker_buy_24h_usd": None, "taker_sell_24h_usd": None,
        "price_usd": 3686.81,
        "price_change_pct_24h": 3.03,
        "high_price_24h_usd": 3691.46,
        "low_price_24h_usd": 3558.78,
        "open_interest_usd": 1543598053.1409,
        "open_interest_change_pct_24h": 10.6,
        "volume_24h_usd": 4114679288.9352,
        "volume_change_pct_24h": -61.04,
        "funding_rate_pct_8h": 0.000083696198,
        "funding_rate_annualized_pct": 0.09164733681,
        "long_liquidations_24h_usd": 234560.72904204,
        "short_liquidations_24h_usd": 3616309.3236572,
        "futures_net_flow_24h_usd": -6475246.903675,
        "taker_buy_sell_ratio_24h": 0.996506723945,
        "taker_buy_pct_24h": 49.91251529,
    }
    assert metrics.keys() == METRIC_UNITS.keys()
    assert metrics["funding_rate_annualized_pct"] == pytest.approx(metrics["funding_rate_pct_8h"] * 1095)
    raw = snapshot["raw_path"]
    assert raw.startswith("raw/")
    assert fetch(tmp_path, body)["raw_path"] == raw
    other = fetch(tmp_path, body + b"\n")["raw_path"]
    assert other != raw
    assert (tmp_path / raw).read_bytes() == body
    assert (tmp_path / other).read_bytes() == body + b"\n"


def test_partial_snapshot_preserves_missing_and_signed_values(tmp_path, props):
    stats = props["initial"]["detailSummary"]["market"]
    stats.update(openInterest=False, volUsd="--")
    overview = props["initial"]["overview"]
    overview["values"].update(funding={"intervalHours": 8, "ratePercent": -0.002}, liquidation24h={"longUsd": 0})
    overview["sources"]["headerRange"]["status"] = "stale"
    del overview["values"]["futuresNetflow24h"]
    metrics = fetch(tmp_path, page(props))["metrics"]
    assert metrics["funding_rate_pct_8h"] == -0.002
    assert metrics["long_liquidations_24h_usd"] == 0
    for key in (
        "funding_rate_annualized_pct",
        "volume_24h_usd",
        "open_interest_usd",
        "short_liquidations_24h_usd",
        "high_price_24h_usd",
        "futures_net_flow_24h_usd",
    ):
        assert metrics[key] is None


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        (("symbol",), "BTC"),
        (("initial", "detailSummary", "symbol"), "GOLD"),
        (("initial", "detailSummary", "amountBasis"), False),
        (("initial", "detailSummary", "market", "dataPending"), True),
        (("initial", "overview", "symbol"), "ETH"),
        (("initial", "overview", "values", "hasFutures"), False),
        (("initial", "overview", "values", "representativeMarket", "type"), 0),
        (("initial", "overview", "values", "representativeMarket", "instrumentId"), "BTCUSDT"),
        (("initial", "overview", "values", "representativeMarket", "quoteAsset"), "USD"),
        (("initial", "overview", "values", "representativeMarket", "exchange"), ""),
        (("initial", "detailSummary", "blockTimes", "market"), None),
        (("initial", "detailSummary", "blockTimes", "market"), 1795771609),
        (("initial", "detailSummary", "blockTimes", "market"), 4102444800000),
    ],
)
def test_reject_unconfirmed_identity_or_time(tmp_path, props, path, bad):
    parent = props
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = bad
    with pytest.raises(ValueError):
        fetch(tmp_path, page(props))


@pytest.mark.parametrize("funding,valid", [(None, False), (float("nan"), False), (float("inf"), False), (0, True)])
def test_require_at_least_one_futures_metric(tmp_path, props, funding, valid):
    props["initial"]["detailSummary"]["market"] = {"dataPending": False, "price": 3700}
    values = props["initial"]["overview"]["values"]
    props["initial"]["overview"]["values"] = {
        "hasFutures": True, "representativeMarket": values["representativeMarket"],
        "spotVolUsd24h": 10, "funding": {"intervalHours": 8, "ratePercent": funding},
    }
    if valid:
        assert fetch(tmp_path, page(props))["metrics"]["funding_rate_pct_8h"] == 0
    else:
        with pytest.raises(ValueError, match="no futures metrics"):
            fetch(tmp_path, page(props))


def test_http_and_parse_errors_propagate(tmp_path):
    with pytest.raises(httpx.HTTPStatusError):
        fetch(tmp_path, b"Forbidden", 403)
    with pytest.raises(ValueError, match="__NEXT_DATA__"):
        fetch(tmp_path, b"<html>Please log in</html>")
    with pytest.raises(json.JSONDecodeError):
        fetch(tmp_path, b'<script id="__NEXT_DATA__">{</script>')


def test_only_confirmed_taker_delta_and_named_exchange_scope_are_usable(tmp_path, props):
    props["initial"]["overview"]["values"]["netflowBasis"] = "exchange_deposits"
    props["initial"]["detailSummary"]["exchangeScope"]["symbols"] = "XAU"
    snapshot = fetch(tmp_path, page(props))
    assert snapshot["distribution"] is None
    assert snapshot["metrics"]["futures_net_flow_24h_usd"] is None
    assert snapshot["metrics"]["open_interest_change_xau_24h"] == 50
