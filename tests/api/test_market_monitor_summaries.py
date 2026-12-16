from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.routes.market_monitor_routes import router
from apps.api.services import market_funds_structure_service as service
from database.models.engine import get_db


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: None
    with TestClient(app) as client:
        yield client


def _view(kind, payload):
    return {kind: payload, "status": "ready", "publication_channel": "market",
            "asset": "XAUUSD", "source_refs": [{"reference": "official"}]}


def test_funds_maps_typed_values_and_separates_report_histories(client, monkeypatch):
    etf = {"ticker": "GLD", "verification_status": "official_primary", "source_key": "official_spdr_gld",
           "gold_holdings_tonnes_reported_on": "2026-11-23", "gold_holdings_tonnes": 1048.68,
           "gold_holdings_tonnes_delta": 0, "gold_holdings_tonnes_weekly_anchor_date": "2026-11-16"}
    cot = {"report_type": "combined", "report_date": "2026-11-17", "previous_report_date": "2026-11-10",
           "freshness_status": "stale", "managed_money": {"latest": {"net": 14, "long": 20, "short": 6},
                                                        "delta": {"net": -2}}, "open_interest": {"value": 60, "delta": 0}}
    futures = {**cot, "report_type": "futures_only", "managed_money": {}}
    def latest(db, *, flow_kind, report_type):
        return _view("official_etf", etf) if flow_kind == "official_etf" else _view("cot", cot if report_type == "combined" else futures)
    def history(db, *, flow_kind):
        if flow_kind == "cot":
            return {"items": [_view("cot", cot), _view("cot", futures), _view("cot", {**cot, "managed_money": {}})]}
        return {"items": [
            {**_view(flow_kind, {**etf, "gold_holdings_tonnes": 777}), "publication_channel": "research"},
            _view(flow_kind, etf), _view(flow_kind, {**etf, "gold_holdings_tonnes": 80}),
            _view(flow_kind, {**etf, "gold_holdings_tonnes_reported_on": "2026-11-20"}),
        ]}
    monkeypatch.setattr(service, "get_latest_flow_view", latest)
    monkeypatch.setattr(service, "get_flow_history_view", history)
    payload = client.get("/api/market/funds/summary").json()
    assert payload["schema_version"] == "market_funds_summary.v1"
    assert datetime.fromisoformat(payload["generated_at"]).utcoffset().total_seconds() == 0
    assert payload["status"] == payload["etf"]["status"] == "partial" and payload["cot"]["status"] == "available"
    gld, iau = payload["etf"]["funds"]
    assert gld["holdings_tonnes"] == 1048.68 and gld["daily_change_tonnes"] == 0
    assert gld["weekly_change_tonnes"] is None and gld["weekly_anchor_date"] == "2026-11-16"
    assert gld["source_refs"] and iau["verification_status"] == "not_ingested" and iau["holdings_tonnes"] is None
    assert [(p["observation_date"], p["holdings_tonnes"]) for p in payload["etf"]["history"]] == [
        ("2026-11-20", 1048.68), ("2026-11-23", 1048.68)]
    combined = payload["cot"]["reports"]["combined"]
    assert combined["history"] == [{"report_date": "2026-11-17", "managed_money_net": 14,
        "managed_money_long": 20, "managed_money_short": 6, "managed_money_net_change": -2, "open_interest": 60}]
    assert combined["open_interest_change"] == 0 and combined["freshness_status"] == "stale"
    assert payload["cot"]["reports"]["futures_only"]["managed_money_net"] is None


def test_failed_flow_read_preserves_independent_report(client, monkeypatch):
    def latest(db, *, flow_kind, report_type):
        if report_type == "futures_only":
            return _view("cot", {"report_type": report_type, "managed_money": {"latest": {"net": 0}}})
        raise service.FlowReadError("database_unavailable")
    def history(*args, **kwargs):
        raise service.FlowReadError("schema_not_ready")
    monkeypatch.setattr(service, "get_latest_flow_view", latest)
    monkeypatch.setattr(service, "get_flow_history_view", history)
    payload = client.get("/api/market/funds/summary").json()
    assert payload["status"] == payload["cot"]["status"] == "partial"
    assert payload["cot"]["reports"]["futures_only"]["managed_money_net"] == 0
    assert payload["etf"]["status"] == "unavailable"
    assert "cot.history: schema_not_ready" in payload["warnings"]


@pytest.mark.parametrize("silver,date,ratio", [(50, "2026-11-23", 80), (50, "2026-11-22", None),
                                              (None, None, None), (0, "2026-11-23", None)])
def test_structure_requires_positive_same_day_spot_quotes(client, monkeypatch, silver, date, ratio):
    metrics = [{"key": "XAUUSD", "latest_value": 4000, "latest_date": "2026-11-23",
                "interpretation": "gold-feed", "unit": "USD/oz", "status": "ok"}]
    if silver is not None:
        metrics.append({"key": "XAGUSD", "latest_value": silver, "latest_date": date,
                        "interpretation": "silver-feed", "unit": "USD/oz", "status": "ok"})
    monkeypatch.setattr(service, "get_market_monitor_overview", lambda: {"metrics": metrics})
    payload = client.get("/api/market/structure/summary").json()
    assert payload["schema_version"] == "market_structure_summary.v1" and payload["status"] == "partial"
    assert payload["quotes"]["xauusd"]["source"] == "gold-feed"
    assert payload["gold_silver_ratio"]["value"] == ratio
    assert payload["gold_silver_ratio"]["same_window"] is (ratio is not None)
    assert all(f["status"] == "unavailable" for f in payload["factors"][1:])
    if silver in (None, 0):
        assert payload["quotes"]["xagusd"]["value"] is None and payload["quotes"]["xagusd"]["reason"]
