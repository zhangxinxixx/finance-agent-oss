from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from apps.collectors.twelvedata import (
    TwelveDataClient,
    TwelveDataPayloadError,
    TwelveDataQuotaError,
)


NOW = datetime(2026, 7, 16, 10, 5, tzinfo=UTC)


def _client(tmp_path, *, payload: dict, status_code: int = 200, headers: dict[str, str] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "apikey test-key"
        return httpx.Response(status_code, json=payload, headers=headers or {}, request=request)

    return TwelveDataClient(
        api_key="test-key",
        storage_root=tmp_path,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        clock=lambda: NOW,
    )


def _ok_payload() -> dict:
    return {
        "meta": {"symbol": "XAU/USD", "interval": "5min", "type": "Precious Metal"},
        "values": [
            {"datetime": "2026-07-16 10:00:00", "open": "4031", "high": "4033", "low": "4030", "close": "4032"},
            {"datetime": "2026-07-16 09:55:00", "open": "4029", "high": "4032", "low": "4028", "close": "4031"},
        ],
        "status": "ok",
    }


def test_fetch_time_series_archives_raw_and_parses_ascending_candles(tmp_path):
    client = _client(
        tmp_path,
        payload=_ok_payload(),
        headers={"Api-Credits-Used": "3", "Api-Credits-Left": "5", "Api-Credits-Request": "1"},
    )

    result = client.fetch_time_series(interval="5min", outputsize=20)

    assert result.timeframe == "5m"
    assert [item.open_time.isoformat() for item in result.candles] == [
        "2026-07-16T09:55:00+00:00",
        "2026-07-16T10:00:00+00:00",
    ]
    assert result.credits_used == 3
    assert result.credits_left == 5
    assert result.source_ref()["instrument_type"] == "composite_otc_spot_proxy"

    raw_file = tmp_path / result.raw_path
    archived = json.loads(raw_file.read_text(encoding="utf-8"))
    assert archived["request"]["interval"] == "5min"
    assert archived["response_headers"]["api-credits-left"] == "5"
    assert "test-key" not in raw_file.read_text(encoding="utf-8")


def test_fetch_time_series_archives_and_raises_quota_error(tmp_path):
    client = _client(
        tmp_path,
        payload={"code": 429, "message": "API credits exhausted", "status": "error"},
        status_code=429,
        headers={"Api-Credits-Left": "0"},
    )

    with pytest.raises(TwelveDataQuotaError):
        client.fetch_time_series(interval="15min")

    raw_files = list((tmp_path / "raw" / "market" / "twelvedata" / "2026-07-16").glob("*.json"))
    assert len(raw_files) == 1
    assert json.loads(raw_files[0].read_text(encoding="utf-8"))["http_status"] == 429


def test_default_transport_retries_one_tls_eof_then_archives_response(tmp_path, monkeypatch):
    calls = []
    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("[SSL: UNEXPECTED_EOF_WHILE_READING]", request=request)
        return httpx.Response(200, json=_ok_payload(), request=request)
    transport_client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: transport_client)
    result = TwelveDataClient(api_key="test-key", storage_root=tmp_path, clock=lambda: NOW).fetch_time_series(interval="5min")
    assert len(calls) == 2
    assert result.candles[-1].close == 4032
    assert json.loads((tmp_path / result.raw_path).read_text())["response"] == _ok_payload()


@pytest.mark.parametrize("message,attempts", [
    ("[SSL: UNEXPECTED_EOF_WHILE_READING]", 2), ("CERTIFICATE_VERIFY_FAILED", 1),
])
def test_connection_failure_stays_failed_after_bounded_retry(tmp_path, monkeypatch, message, attempts):
    from apps.collectors.twelvedata.client import TwelveDataTransportError
    calls = []
    def handler(request):
        calls.append(request)
        raise httpx.ConnectError(message, request=request)
    transport_client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: transport_client)
    with pytest.raises(TwelveDataTransportError):
        TwelveDataClient(api_key="test-key", storage_root=tmp_path, clock=lambda: NOW).fetch_time_series(interval="5min")
    assert len(calls) == attempts
    raw = next((tmp_path / "raw/market/twelvedata/2026-07-16").glob("*.json"))
    saved = json.loads(raw.read_text())
    assert saved["response"] is None and saved["error"]["type"] == "ConnectError"


def test_fetch_time_series_rejects_invalid_ohlc_after_archival(tmp_path):
    payload = _ok_payload()
    payload["values"][0]["high"] = "4020"
    client = _client(tmp_path, payload=payload)

    with pytest.raises(TwelveDataPayloadError, match="invalid OHLC"):
        client.fetch_time_series(interval="5min")

    assert len(list((tmp_path / "raw" / "market" / "twelvedata" / "2026-07-16").glob("*.json"))) == 1


def test_client_requires_configured_key(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.collectors.twelvedata.client.resolve_runtime_secret", lambda _: None)
    with pytest.raises(RuntimeError, match="TWELVE_DATA_API_KEY"):
        TwelveDataClient(storage_root=tmp_path)


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_nonfinite_candle_is_rejected_after_raw_archive(tmp_path, value):
    payload = _ok_payload()
    payload["values"][0]["close"] = value
    client = _client(tmp_path, payload=payload)

    with pytest.raises(TwelveDataPayloadError, match="non-finite OHLC"):
        client.fetch_time_series(interval="5min")

    assert len(list((tmp_path / "raw" / "market" / "twelvedata" / "2026-07-16").glob("*.json"))) == 1


@pytest.mark.parametrize("field,value", [("symbol", "GC"), ("interval", "15min")])
def test_wrong_provider_coordinates_are_rejected_after_raw_archive(tmp_path, field, value):
    payload = _ok_payload()
    payload["meta"][field] = value
    client = _client(tmp_path, payload=payload)

    with pytest.raises(TwelveDataPayloadError, match="mismatched"):
        client.fetch_time_series(interval="5min")

    assert len(list((tmp_path / "raw" / "market" / "twelvedata" / "2026-07-16").glob("*.json"))) == 1
