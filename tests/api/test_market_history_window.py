from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.services.market_history_window import history_window

NOW = datetime(2026, 10, 27, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize("period,start", [("1D", "2026-10-27"), ("1W", "2026-10-21"),
                                         ("1M", "2026-09-28"), ("3M", "2026-07-28"),
                                         ("1Y", "2025-10-28")])
def test_native_windows_are_actual_calendar_bounds(period, start):
    lower, upper, cutoff = history_window(timeframe=period, now=NOW)
    assert lower.isoformat() == start
    assert upper == NOW.date()
    assert cutoff == NOW


def test_month_end_and_leap_year_window():
    lower, upper, _ = history_window(timeframe="1M", end_date=date(2024, 3, 31), now=NOW)
    assert (lower, upper) == (date(2024, 3, 1), date(2024, 3, 31))
    lower, upper, _ = history_window(timeframe="1Y", end_date=date(2024, 2, 29), now=NOW)
    assert (lower, upper) == (date(2023, 3, 1), date(2024, 2, 29))


@pytest.mark.parametrize("params", [
    {"timeframe": "BAD"}, {"resolution": "weekly"}, {"limit": 0},
    {"start_date": "2026-02-31"}, {"start_date": "2026-10-10", "end_date": "2026-10-01"},
    {"start_date": "2024-01-01", "end_date": "2026-01-01"},
    {"as_of": "2026-01-01T00:00:00"}, {"as_of": "2099-01-01T00:00:00Z"},
    {"timeframe": "5M", "start_date": "2026-01-01"},
])
def test_invalid_window_returns_422_before_database_access(monkeypatch, params):
    def no_database():
        raise AssertionError("invalid requests must not connect")
    monkeypatch.setattr("apps.api.services.market_service._market_session_factory", no_database)
    assert TestClient(app).get("/api/market/monitor/history", params=params).status_code == 422


def test_window_route_keeps_legacy_contract_and_forwards_explicit_bounds(monkeypatch):
    calls = []
    def read(**kwargs):
        calls.append(kwargs)
        return {"series": [], "degraded": True}
    monkeypatch.setattr("apps.api.routes.market_monitor_routes.get_market_monitor_history", read)
    client = TestClient(app)
    assert client.get("/api/market/monitor/history?timeframe=1W&limit=30").status_code == 200
    assert calls[-1] == {"limit": 30, "timeframe": "1W"}
    assert client.get("/api/market/monitor/history?start_date=2026-01-01&end_date=2026-01-31&resolution=1d").status_code == 200
    assert calls[-1]["start_date"] == date(2026, 1, 1)
    assert calls[-1]["end_date"] == date(2026, 1, 31)
    assert calls[-1]["resolution"] == "1d"


@pytest.mark.parametrize("change", [-1.2, 0, 2.3, None])
def test_quote_change_is_never_relabelled_as_weekly(monkeypatch, change):
    from apps.api.services import market_service as service
    monkeypatch.setattr(service, "get_macro_latest", lambda: {"indicators": {}})
    monkeypatch.setattr(service, "get_market_tickers", lambda *, macro: {"tickers": {"xauusd": {"price": 4000, "change_pct": change, "time": "2026-10-26T12:00:00Z"}}})
    monkeypatch.setattr(service, "build_market_regime_agent_summary", lambda *args, **kwargs: None)
    metric = next(m for m in service.get_market_monitor_overview()["metrics"] if m["key"] == "XAUUSD")
    assert metric["one_week_change"] is None
    assert metric["quote_change"]["value"] == change
    assert metric["quote_change"]["window"] is None
    assert metric["quote_change"]["status"] == "window_unverified"
