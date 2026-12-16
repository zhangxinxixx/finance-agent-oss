from apps.renderer.markdown.gold_close import observed_close_markdown


def test_missing_daily_return_displays_only_dated_observations():
    report = {"publication_status": "degraded", "sections": [{"facts": [
        {"fact_id": "attribution.price_move", "value": "unavailable"},
        {"fact_id": "attribution.return_pct", "value": "0.0"},
        {"fact_id": "strategy.status", "value": "unavailable"},
    ]}]}
    close = {"decision_as_of": "2026-12-10T17:39:00Z", "current_feature": {
        "xauusd_spot": {"value": 3728.65604, "quality_status": "observe", "as_of": "2026-12-10T17:15:00Z",
                        "source_refs": [{"source": "twelvedata_xauusd_5m"}]},
        "real10y_direct": {"value": 2.81, "quality_status": "accepted", "freshness_status": "fresh", "as_of": "2026-12-09"},
    }, "options_regime": {"underlying_price_source": "pg62_futures_settlement",
                          "underlying_price": 3801.8, "trade_date": "2026-12-09"}}
    body = observed_close_markdown(report, close)
    for expected in ("12 月 11 日 01:15", "3,728.66", "Twelve Data", "2.81%", "3,801.80", "01:39", "观望"):
        assert expected in body
    assert "0.0%" not in body and "unavailable" not in body
    report["sections"][0]["facts"][0]["value"] = "flat"
    assert observed_close_markdown(report, close) is None
    report["publication_status"] = "accepted"
    assert observed_close_markdown(report, close) is None


def test_stale_quote_is_not_called_a_closing_price_or_a_trade():
    report = {"publication_status": "observe", "sections": [{"facts": [
        {"fact_id": "attribution.price_move", "value": "unavailable"},
        {"fact_id": "strategy.status", "value": "NO_TRADE"},
    ]}]}
    body = observed_close_markdown(report, {"decision_as_of": "2026-12-10T17:39:00Z", "current_feature": {
        "xauusd_spot": {"value": 3728.65, "quality_status": "observe", "freshness_status": "stale",
                        "as_of": "2026-12-10T17:15:00Z", "source_refs": []},
        "us30y": {"value": 5.31, "quality_status": "accepted", "freshness_status": "fresh", "as_of": "2026-12-09"},
    }})
    assert "已过时" in body and "5.31%" in body and "日涨跌幅留空" in body
    assert "收盘价" not in body and "0.0%" not in body
