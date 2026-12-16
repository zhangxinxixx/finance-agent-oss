"""Tests for unified T2 read-model contracts in v3.3.8."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.services import dashboard_service, event_flow_service, gold_workspace_service, market_service
from apps.api.services.page_calendar_read_model_service import _project_event


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value


def test_market_monitor_groups_no_repo_rrp_duplication_and_regimes(client, monkeypatch):
    indicators = {
        "DXY": {"value": 103.5, "date": "2026-11-20", "unit": "index"},
        "US10Y": {"value": 4.2, "date": "2026-11-20", "unit": "%"},
        "US02Y": {"value": 4.0, "date": "2026-11-20", "unit": "%"},
        "US30Y": {"value": 4.5, "date": "2026-11-20", "unit": "%"},
        "US03M": {"value": 4.4, "date": "2026-11-20", "unit": "%"},
        "ON_RRP_USAGE": {"value": 120.5, "date": "2026-11-20", "unit": "B", "weekly_change": -5.0},
        "WRESBAL": {"value": 3200.0, "date": "2026-11-20", "unit": "B"},
        "BAMLH0A0HYM2": {"value": 3.1, "date": "2026-11-20", "unit": "%"},
        "BAMLC0A0CM": {"value": 0.9, "date": "2026-11-20", "unit": "%"},
        "BRENT_SPOT": {"value": 74.2, "date": "2026-11-20", "unit": "USD/bbl"},
        "WTI_SPOT": {"value": 70.1, "date": "2026-11-20", "unit": "USD/bbl"},
    }
    monkeypatch.setattr(
        market_service,
        "get_market_tickers",
        lambda *, macro: {
            "generated_at": "2026-11-20T12:00:00Z",
            "tickers": {"xauusd": {"price": 2650.0, "time": "2026-11-20T12:00:00Z", "source": "spot"}},
            "market_regime": {"regime": "liquidity_crunch", "confidence": 0.8, "available": True},
            "primary_driver": {"driver": "liquidity"},
        },
    )
    monkeypatch.setattr(market_service, "get_market_macro_latest", lambda: {"snapshot_id": "m1", "indicators": indicators})
    monkeypatch.setattr(
        market_service,
        "build_market_regime_agent_summary",
        lambda: {"agent_name": "market_regime", "regime": "monetary_credit_repricing"},
    )

    resp = client.get("/api/market/monitor")
    assert resp.status_code == 200
    data = resp.json()

    allowed_groups = {"metals", "dollar", "rates", "liquidity", "funding", "positioning"}
    by_key = {m["key"]: m for m in data["metrics"]}
    for item in data["metrics"]:
        assert item["group"] in allowed_groups

    assert by_key["RRP"]["latest_value"] == 120.5 and by_key["RRP"]["source_symbol"] == "ON_RRP_USAGE"
    assert by_key["REPO"]["latest_value"] is None and by_key["REPO"]["status"] == "unavailable"

    for key, val in (
        ("RESERVES", 3200.0),
        ("HY_OAS", 3.1),
        ("IG_OAS", 0.9),
        ("US30Y", 4.5),
        ("US03M", 4.4),
        ("BRENT", 74.2),
        ("WTI", 70.1),
    ):
        assert by_key[key]["latest_value"] == val

    assert set(data["market_regimes"].keys()) == {
        "rate_pressure",
        "transition_release",
        "trend_tailwind",
        "liquidity_crunch",
        "monetary_credit_repricing",
    }
    assert data["market_regimes"]["liquidity_crunch"]["status"] == "ok"
    assert data["realtime_regime"]["regime_short_label"] == "流动性踩踏"
    assert data["realtime_regime"]["label_zh"] == "流动性踩踏态"
    assert data["agent_market_regime"]["regime_short_label"] == "货币信用重定价"
    assert data["agent_market_regime"]["label_zh"] == "货币信用重定价态"


def test_gold_workspace_optional_flags_and_derived_yield_spreads(client, monkeypatch):
    calls = {"commentary": 0}
    macro_legs = {
        "source_refs": {
            "DGS2": {"source": "fred"},
            "DGS10": {"source": "fred"},
            "DGS30": {"source": "fred"},
        },
        "indicators": {
            "US02Y": {"value": 4.10, "date": "2026-10-06", "daily_change": 0.05},
            "US10Y": {"value": 4.45, "date": "2026-10-06", "daily_change": 0.08},
            "US30Y": {"value": 4.70, "date": "2026-10-06", "daily_change": 0.06},
        },
    }
    monkeypatch.setattr(gold_workspace_service, "get_market_macro_latest", lambda: macro_legs)
    monkeypatch.setattr(gold_workspace_service, "get_spot_tickers", lambda: None)
    monkeypatch.setattr(
        gold_workspace_service,
        "_read_research",
        lambda: {
            "status": "available",
            "report_id": "r1",
            "run_id": "run1",
            "snapshot_id": "s1",
            "trade_date": "2026-10-07",
            "as_of": "2026-10-07T12:00:00Z",
            "summary": "Conclusion",
            "topic_analysis": [{"topic": "rates", "stance": "neutral"}],
        },
    )
    monkeypatch.setattr(gold_workspace_service, "_read_options", lambda: None)

    def load_commentary():
        calls["commentary"] += 1
        return {"headline": "test"}

    monkeypatch.setattr(gold_workspace_service, "get_market_commentary", load_commentary)

    slim = client.get("/api/gold/workspace?include_options=false&include_topics=false&include_commentary=false")
    assert slim.status_code == 200
    slim_data = slim.json()
    assert calls["commentary"] == 0
    assert slim_data["market_commentary"] is None
    assert slim_data["research"]["topics"] == []

    factors = {row["key"]: row for row in slim_data["factors"]}
    assert factors["YIELD_SPREAD_10Y_2Y"]["value"] == pytest.approx(0.35)
    assert factors["YIELD_SPREAD_10Y_2Y"]["change"] == pytest.approx(3.0)
    assert factors["YIELD_SPREAD_10Y_2Y"]["source"] == "fred"
    assert factors["YIELD_SPREAD_30Y_10Y"]["value"] == pytest.approx(0.25)
    assert factors["YIELD_SPREAD_30Y_10Y"]["change"] == pytest.approx(-2.0)

    # Explicit spread in DB takes precedence over leg derivation; mismatched dates do not fabricate spread
    mismatched = gold_workspace_service.build_gold_workspace(
        macro={
            "indicators": {
                "US02Y": {"value": 4.0, "date": "2026-10-05", "source": "fred"},
                "US10Y": {"value": 4.4, "date": "2026-10-06", "source": "fred"},
                "YIELD_SPREAD_30Y_10Y": {"value": 0.42, "date": "2026-10-06", "source": "fred"},
            }
        },
        quotes=None,
        research=None,
        now=datetime(2026, 10, 7, 13, 0, tzinfo=timezone.utc),
    )
    m_factors = {row["key"]: row for row in mismatched["factors"]}
    assert m_factors["YIELD_SPREAD_10Y_2Y"]["value"] is None
    assert m_factors["YIELD_SPREAD_30Y_10Y"]["value"] == 0.42


def test_event_flow_single_pass_status_warnings_and_calendar_impact_level(client, monkeypatch, tmp_path):
    monkeypatch.setattr(event_flow_service, "_PROJECT_ROOT", tmp_path)
    calls = {"overview": 0}
    original = event_flow_service.build_event_flow_overview

    def counting_overview():
        calls["overview"] += 1
        return original()

    monkeypatch.setattr(event_flow_service, "build_event_flow_overview", counting_overview)
    resp = client.get("/api/events/flow/overview?include_report_inputs=true")
    assert resp.status_code == 200
    payload = resp.json()
    assert calls["overview"] == 1
    assert "report_inputs" in payload
    assert payload["article_briefs_status"] == "unavailable"
    assert not any("mock 数据" in w for w in payload["warnings"])

    available = event_flow_service._finalize_event_flow_result(
        {"article_briefs": {"briefs": []}, "events": [], "source_refs": [], "warnings": []}
    )
    assert available["article_briefs_status"] == "available"

    now = datetime(2026, 11, 20, tzinfo=timezone.utc)
    assert _project_event({"star": 5, "event": "CPI"}, now=now)["impact_level"] == "high"
    assert _project_event({"star": 3, "event": "PMI"}, now=now)["impact_level"] == "medium"
    assert _project_event({"star": 2, "event": "Speech"}, now=now)["impact_level"] == "low"
    non_num = _project_event({"star": "N/A", "importance": "high", "event": "FOMC"}, now=now)
    assert (non_num["impact_level"], non_num["is_high_impact"]) == ("high", True)


def test_dashboard_overview_and_compact_summary_lightweight(client, monkeypatch):
    monkeypatch.setattr(dashboard_service, "get_options_snapshot", lambda *a, **kw: pytest.fail("heavy options read"))
    monkeypatch.setattr(dashboard_service, "get_macro_latest", lambda *a, **kw: pytest.fail("heavy macro read"))
    monkeypatch.setattr(
        dashboard_service, "get_dashboard_research_context", lambda *a, **kw: pytest.fail("heavy research read")
    )
    monkeypatch.setattr(
        dashboard_service, "build_market_regime_agent_summary", lambda: {"regime": "trend_tailwind"}
    )
    monkeypatch.setattr(
        dashboard_service,
        "get_live_strategy_latest",
        lambda: {"strategy_status": "ACTIVE", "update_reason": {"reason_code": "ok", "message": "正常", "related_level": None}},
    )
    monkeypatch.setattr(
        dashboard_service,
        "get_data_source_statuses",
        lambda: {"sources": [{"source_key": "cme", "status": "ok"}, {"source_key": "jin10", "status": "failed"}]},
    )
    monkeypatch.setattr(
        dashboard_service,
        "list_reports_index",
        lambda: {
            "reports": [
                {"type": "daily", "trade_date": f"2026-11-{10 + i:02d}", "run_id": f"r{i}", "available": True}
                for i in range(7)
            ]
        },
    )

    for path in ("/api/dashboard/overview", "/api/dashboard/summary?compact=true"):
        resp = client.get(path)
        assert resp.status_code == 200
        body = resp.json()
        assert body["risk_alerts"] == ["Data source jin10: failed"]
        assert len(body["latest_reports"]) <= 5
        assert body["regime"] == {
            "code": "trend_tailwind",
            "regime_short_label": "趋势顺风",
            "label_zh": "趋势顺风态",
        }
        assert body["live_strategy_gate"]["strategy_status"] == "ACTIVE"
