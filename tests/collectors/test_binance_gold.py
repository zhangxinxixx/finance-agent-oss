import hashlib
import io
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest

from apps.collectors.market import binance_gold

DAY = date(2026, 3, 16)
START = datetime(2026, 3, 16, tzinfo=UTC)
MS = 1_773_619_200_000
KLINE = [MS, "4998.20", "5011.90", "4995.86", "5011.09", "1312.741", MS + 59_999,
         "6569277.34523", 2650, "763.550", "3822062.57066", "0"]
INSTANT = {"symbol": "XAUUSDT", "time": MS + 123, "openInterest": "0.000"}
HIST = {"symbol": "XAUUSDT", "timestamp": MS, "sumOpenInterest": "47700.3700000000000000",
        "sumOpenInterestValue": "239503711.6423305600000000"}
FUNDING = {"symbol": "XAUUSDT", "fundingTime": MS + 1, "fundingRate": "-0.00001234", "markPrice": "4999.990"}
KLINE_CSV = (
    "open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore\n"
    + ",".join(map(str, KLINE)) + "\n"
)
METRICS_CSV = (
    "create_time,symbol,sum_open_interest,sum_open_interest_value,count_toptrader_long_short_ratio,"
    "sum_toptrader_long_short_ratio,count_long_short_ratio,sum_taker_long_short_vol_ratio\n"
    "2026-03-16 00:05:00,XAUUSDT,47627.234,,3.49,2.47,3.79,0.51\n"
    "2026-03-16 00:00:00,XAUUSDT,47700.3700000000000000,239503711.6423305600000000,3.51,2.42,3.83,0.86\n"
)
FUNDING_CSV = (
    "calc_time,funding_interval_hours,last_funding_rate\n"
    f"{MS - 14_400_000},4,0.00088\n{MS + 1},4,-0.00001234\n{MS + 14_400_001},4,0E-8\n{MS + 86_400_001},4,0.0003\n"
)
ARCHIVE_PATHS = {
    "kline": "/data/futures/um/daily/klines/XAUUSDT/1m/XAUUSDT-1m-2026-03-16.zip",
    "oi": "/data/futures/um/daily/metrics/XAUUSDT/XAUUSDT-metrics-2026-03-16.zip",
    "funding": "/data/futures/um/monthly/fundingRate/XAUUSDT/XAUUSDT-fundingRate-2026-03.zip",
}


def _run(root, handler, archive_date=None):
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = list(binance_gold.iter_binance_gold(storage_root=root, archive_date=archive_date, client=client))
        assert not client.is_closed
        return result


def _live_payloads():
    return {"klines": [KLINE], "openInterest": INSTANT, "openInterestHist": [HIST], "fundingRate": [FUNDING]}


def _json_bytes(payload):
    return json.dumps(payload, indent=2).encode() + b"\n"


def _archive_responses(kind, csv_text, member=None):
    path = ARCHIVE_PATHS[kind]
    filename = Path(path).name
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as zipped:
        zipped.writestr(member or Path(filename).with_suffix(".csv").name, csv_text)
    body = buffer.getvalue()
    checksum = f"{hashlib.sha256(body).hexdigest()}  {filename}\n".encode()
    return {path: body, path + ".CHECKSUM": checksum}


def _archive_handler(responses):
    def handler(request):
        assert request.url.host == "data.binance.vision" and request.method == "GET"
        if request.url.path not in responses:
            return httpx.Response(404)
        return httpx.Response(200, content=responses[request.url.path])

    return handler


def test_live_closed_bars_two_oi_sources_and_settled_funding(tmp_path):
    payloads = _live_payloads()
    calls = []

    def handler(request):
        assert request.method == "GET" and request.url.host == "fapi.binance.com"
        assert request.url.params["symbol"] == "XAUUSDT"
        assert "X-MBX-APIKEY" not in request.headers
        calls.append(request.url.path)
        endpoint = Path(request.url.path).name
        if endpoint == "klines":
            assert request.url.params["interval"] == "1m"
            next_open = int(request.url.params["endTime"]) + 1
            assert next_open % 60_000 == 0
            # An upstream response containing the in-flight bar must still exclude it.
            payloads[endpoint] = [KLINE, [next_open, *KLINE[1:6], next_open + 59_999, *KLINE[7:]]]
        if endpoint == "openInterestHist":
            assert request.url.params["period"] == "5m"
        return httpx.Response(200, content=_json_bytes(payloads[endpoint]))

    batches = _run(tmp_path, handler)
    assert calls == ["/fapi/v1/klines", "/fapi/v1/openInterest", "/futures/data/openInterestHist", "/fapi/v1/fundingRate"]
    assert [b["kind"] for b in batches] == ["kline", "oi", "oi", "funding"]
    for path, batch in zip(calls, batches, strict=True):
        assert batch["error"] is None and batch["retrieved_at"].tzinfo == UTC
        assert not Path(batch["raw_path"]).is_absolute()
        assert (tmp_path / batch["raw_path"]).read_bytes() == _json_bytes(payloads[Path(path).name])
    kline, instant, hist, funding = (b["rows"] for b in batches)
    assert kline == [{
        "event_time": START, "open": Decimal("4998.20"), "high": Decimal("5011.90"), "low": Decimal("4995.86"),
        "close": Decimal("5011.09"), "volume": Decimal("1312.741"), "quote_volume": Decimal("6569277.34523"),
        "trade_count": 2650, "taker_buy_volume": Decimal("763.550"), "taker_buy_quote_volume": Decimal("3822062.57066"),
    }]
    assert instant == [{"event_time": START.replace(microsecond=123000), "interval": "instant",
                        "open_interest": Decimal("0.000"), "open_interest_quote": None}]
    assert hist == [{"event_time": START, "interval": "5m", "open_interest": Decimal(HIST["sumOpenInterest"]),
                     "open_interest_quote": Decimal(HIST["sumOpenInterestValue"])}]
    assert funding == [{"event_time": START.replace(microsecond=1000), "funding_rate": Decimal("-0.00001234"),
                        "mark_price": Decimal("4999.990"), "interval_hours": None}]


@pytest.mark.parametrize(("endpoint", "bad_payload", "reason"), [
    ("klines", [KLINE, [MS, *KLINE[1:6], MS + 61_000, *KLINE[7:]]], "time bounds"),
    ("klines", [[*KLINE[:9], "NaN", *KLINE[10:]]], "non-finite"),
    ("klines", [[*KLINE[:9], "9999", *KLINE[10:]]], "taker volume"),
    ("klines", [[*KLINE[:3], "5500", *KLINE[4:]]], "OHLC"),
    ("openInterest", {**INSTANT, "openInterest": "-3"}, "negative"),
    ("openInterest", {**INSTANT, "time": MS // 1000}, "millisecond"),
    ("openInterestHist", [HIST, {**HIST, "symbol": "PAXGUSDT"}], "symbol"),
    ("openInterest", {**INSTANT, "openInterest": "-Infinity"}, "non-finite"),
    ("fundingRate", [{"symbol": "XAUUSDT", "nextFundingTime": MS + 1, "lastFundingRate": "0.1"}], "fundingTime"),
    ("fundingRate", [{**FUNDING, "fundingTime": 7_258_118_400_000}], "future"),
    ("fundingRate", [], "no funding"),
])
def test_invalid_or_empty_live_source_keeps_independent_sources(tmp_path, endpoint, bad_payload, reason):
    payloads = {**_live_payloads(), endpoint: bad_payload}
    batches = _run(tmp_path, lambda req: httpx.Response(200, json=payloads[Path(req.url.path).name]))
    failures = [b for b in batches if b["error"] is not None]
    assert len(batches) == 4 and len(failures) == 1
    assert reason in failures[0]["error"] and failures[0]["rows"] == []
    assert json.loads((tmp_path / failures[0]["raw_path"]).read_bytes()) == bad_payload


def test_live_preserves_source_zeros_and_unavailable_mark(tmp_path):
    payloads = {
        **_live_payloads(),
        "klines": [[*KLINE[:5], "0", KLINE[6], "0", 0, "0", "0", "0"]],
        "openInterestHist": [{**HIST, "sumOpenInterestValue": "0.0000"}],
        "fundingRate": [{k: v for k, v in FUNDING.items() if k != "markPrice"}],
    }
    kline, _, oi, funding = _run(tmp_path, lambda req: httpx.Response(200, json=payloads[Path(req.url.path).name]))
    for field in ("volume", "quote_volume", "trade_count", "taker_buy_volume", "taker_buy_quote_volume"):
        assert kline["rows"][0][field] == 0
    assert oi["rows"][0]["open_interest_quote"] == Decimal("0.0000")
    assert funding["rows"][0]["mark_price"] is None


def test_transport_denial_reports_gap_without_switching_hosts(tmp_path):
    paths = []

    def handler(request):
        assert request.url.host == "fapi.binance.com"
        paths.append(request.url.path)
        if request.url.path == "/fapi/v1/openInterest":
            raise httpx.ConnectError("TLS EOF")
        return httpx.Response(451)

    batches = _run(tmp_path, handler)
    assert len(paths) == len(set(paths)) == 4
    for batch in batches:
        assert batch["rows"] == [] and batch["raw_path"] is None
        assert "TLS EOF" in batch["error"] or "451" in batch["error"]


@pytest.fixture
def archives():
    return {
        **_archive_responses("kline", KLINE_CSV),
        **_archive_responses("oi", METRICS_CSV),
        **_archive_responses("funding", FUNDING_CSV),
    }


def test_archive_checksums_original_bytes_utc_day_units_and_replay(tmp_path, archives):
    handler = _archive_handler(archives)
    batches = _run(tmp_path, handler, DAY)
    repeated = _run(tmp_path, handler, DAY)
    for batch, replay in zip(batches, repeated, strict=True):
        assert batch["raw_path"] == replay["raw_path"]
        assert batch["error"] is None and replay["rows"] == batch["rows"]
        path = ARCHIVE_PATHS[batch["kind"]]
        assert batch["source_url"] == "https://data.binance.vision" + path
        raw = tmp_path / batch["raw_path"]
        assert raw.read_bytes() == archives[path]
        assert raw.with_suffix(".zip.CHECKSUM").read_bytes() == archives[path + ".CHECKSUM"]
    kline, oi, funding = (b["rows"] for b in batches)
    assert len(kline) == 1 and kline[0]["event_time"] == START
    assert [row["event_time"] for row in oi] == [START, START.replace(minute=5)]
    assert all(row["interval"] == "5m" for row in oi)
    assert [row["open_interest_quote"] for row in oi] == [Decimal(HIST["sumOpenInterestValue"]), None]
    assert funding == [
        {"event_time": START.replace(microsecond=1000), "funding_rate": Decimal("-0.00001234"), "mark_price": None, "interval_hours": 4},
        {"event_time": START.replace(hour=4, microsecond=1000), "funding_rate": Decimal("0E-8"), "mark_price": None, "interval_hours": 4},
    ]


def _assert_archive_gap(tmp_path, responses, kind, reason):
    batches = _run(tmp_path, _archive_handler(responses), DAY)
    failed = [b for b in batches if b["error"] is not None]
    assert len(failed) == 1 and failed[0]["kind"] == kind and reason in failed[0]["error"]
    assert failed[0]["rows"] == []
    assert all(b["rows"] for b in batches if b["kind"] != kind)


@pytest.mark.parametrize(("kind", "csv_text", "member", "reason"), [
    ("oi", METRICS_CSV, "XAGUSDT-metrics-2026-03-16.csv", "single member"),
    ("oi", METRICS_CSV.replace("XAUUSDT", "XAGUSDT"), None, "symbol"),
    ("oi", METRICS_CSV.replace("2026-03-16", "2026-03-15"), None, "out-of-day"),
    ("kline", KLINE_CSV.replace("taker_buy_volume", "unknown_volume"), None, "missing CSV columns"),
    ("funding", "\n".join(FUNDING_CSV.splitlines()[:2]), None, "no funding"),
])
def test_invalid_archive_reports_only_affected_source(tmp_path, archives, kind, csv_text, member, reason):
    archives.update(_archive_responses(kind, csv_text, member))
    _assert_archive_gap(tmp_path, archives, kind, reason)


@pytest.mark.parametrize(("kind", "suffix"), [("oi", ".CHECKSUM"), ("funding", "")])
def test_unpublished_archive_or_checksum_reports_404(tmp_path, archives, kind, suffix):
    del archives[ARCHIVE_PATHS[kind] + suffix]
    _assert_archive_gap(tmp_path, archives, kind, "404")


@pytest.mark.parametrize("bad_part", ["digest", "filename"])
def test_checksum_must_match_both_digest_and_filename(tmp_path, archives, bad_part):
    path = ARCHIVE_PATHS["oi"] + ".CHECKSUM"
    digest, filename = archives[path].split()
    if bad_part == "digest":
        digest = b"0" * 64
    else:
        filename = filename.replace(b"XAUUSDT", b"XAGUSDT")
    archives[path] = digest + b"  " + filename + b"\n"
    _assert_archive_gap(tmp_path, archives, "oi", "SHA-256")
