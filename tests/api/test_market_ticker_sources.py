from datetime import UTC, datetime
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.services import market_service as service
from database.models.analysis import ensure_analysis_tables
from database.queries.market import upsert_market_candle
from tests.helpers.warehouse import materialize_candles


@pytest.mark.parametrize("prior_day,expected_change", [("2026-09-24", 10), ("2026-08-12", None)])
def test_gold_change_uses_prior_same_source_daily_close_not_neighbouring_bar(monkeypatch, prior_day, expected_change):
    from apps.data_layer.warehouse_etl import load_warehouse
    from database.queries.macro_observations import upsert_macro_observation

    factory = sessionmaker(bind=create_engine("sqlite:///:memory:"), expire_on_commit=False)
    with factory() as session:
        ensure_analysis_tables(session)
        for minute, price in ((0, 109), (5, 110)):
            upsert_market_candle(session, asset="XAUUSD", timeframe="5m", source="twelvedata_xauusd_5m",
                open_time=datetime(2026, 9, 25, 9, minute, tzinfo=UTC), open=price, high=price, low=price, close=price,
                source_ref={"retrieved_at": "2026-09-25T09:11:00Z"})
        materialize_candles(session)
        for source, day, value in (("twelvedata_xauusd_daily", prior_day, 100),
                                   ("twelvedata_xauusd_daily", "2026-09-25", 150),
                                   ("other_spot_vendor", "2026-09-24", 50)):
            upsert_macro_observation(session, {"source_key": source, "symbol": "XAUUSD",
                "observation_date": day, "value": value, "unit": "USD/oz", "frequency": "daily",
                "retrieved_at": "2026-09-26T00:00:00Z", "source_url": "https://example.test/daily",
                "raw_path": f"fixture/{source}-{day}.json"})
        assert load_warehouse(session, "macro", dry_run=False)["rejected"] == 0
        session.commit()
    monkeypatch.setattr(service.db_engine, "SessionLocal", factory)
    monkeypatch.setattr(service, "get_macro_latest", lambda: None)
    quote = service.get_market_tickers()["tickers"]["xauusd"]
    assert (quote["price"], quote["change_abs"], quote["change_pct"]) == (110, expected_change, expected_change)
    assert (quote["previous_close"], quote["previous_close_date"]) == ((100, prior_day) if expected_change is not None else (None, None))
    assert quote["price_time"] == "2026-09-25T09:10:00+00:00"
    if expected_change is not None:
        assert quote["comparison_basis"] == "provider_utc_daily_close"
    else:
        assert quote["comparison_reason"] == "same_source_previous_close_missing"
    from apps.api.services import gold_workspace_service as gold

    with monkeypatch.context() as guard:
        guard.setattr(service, "get_macro_latest", lambda: pytest.fail("spot quote re-read macro publication"))
        guard.setattr(gold, "get_market_macro_latest", lambda: {})
        guard.setattr(gold, "_read_research", lambda: {})
        workspace = gold.get_gold_workspace(include_options=False, include_commentary=False)
    assert workspace["price"]["value"] == quote["price"]
    assert workspace["price"]["retrieved_at"] == "2026-09-25T09:11:00+00:00"

    # At the open of the selected bar its close is not an observable spot quote.
    cutoff = datetime.fromisoformat(quote["time"])
    class ReadClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cutoff.astimezone(tz)

    monkeypatch.setattr(service, "datetime", ReadClock)
    assert "xauusd" not in service.get_market_tickers()["tickers"]


def test_disabled_jin10_uses_newest_spot_bar_and_never_gc(monkeypatch):
    factory = sessionmaker(bind=create_engine("sqlite:///:memory:"), expire_on_commit=False)
    with factory() as session:
        ensure_analysis_tables(session)
        for hour, timeframe, source, price in [
            (0, "1d", "twelvedata", 3700),
            (9, "5m", "twelvedata", 3710),
            (10, "5m", "yahoo_finance_gc_f", 3900),
        ]:
            upsert_market_candle(session, asset="XAUUSD", timeframe=timeframe,
                                 open_time=datetime(2026, 9, 25, hour, tzinfo=UTC),
                                 open=price, high=price, low=price, close=price, source=source)
        materialize_candles(session)
    monkeypatch.setenv("FINANCE_AGENT_DISABLE_JIN10", "true")
    monkeypatch.setattr(service, "_market_session_factory", lambda: factory)
    monkeypatch.setattr(service, "get_macro_latest", lambda: None)

    payload = service.get_market_tickers()

    assert payload["tickers"]["xauusd"]["price"] == 3710
    assert payload["tickers"]["xauusd"]["time"] == "2026-09-25T09:00:00+00:00"
    assert "jin10_news_only" in payload["sources"]


@pytest.mark.parametrize("snapshot", [None, {"status": "unavailable"}, {"indicators": {"DXY": {"value": 101}}}])
def test_overview_uses_one_macro_read_per_request_including_missing_data(monkeypatch, snapshot):
    reads = []

    def latest():
        reads.append(snapshot)
        return snapshot

    monkeypatch.setattr(service, "get_macro_latest", latest)
    monkeypatch.setattr(service, "get_spot_tickers", lambda: {"tickers": {}, "sources": []})
    monkeypatch.setattr(service, "build_market_monitor_overview", lambda tickers, macro, **_: (tickers, macro))
    for attempt in (1, 2):
        tickers, macro = service.get_market_monitor_overview()
        assert len(reads) == attempt
        assert macro == (snapshot or {})
        assert tickers["tickers"].get("dxy", {}).get("value") == macro.get("indicators", {}).get("DXY", {}).get("value")


def test_monitor_uses_observation_dates_instead_of_refresh_date(monkeypatch):
    monkeypatch.setattr(service, "get_market_tickers", lambda *, macro: {
        "generated_at": "2026-09-28T15:00:00+00:00", "tickers": {
            "xauusd": {"price": 3710, "time": "2026-09-25T09:00:00+00:00", "source": "twelvedata"}
        }
    })
    monkeypatch.setattr(service, "get_macro_latest", lambda: {
        "as_of": "2026-09-28", "indicators": {"US10Y": {"value": 4.1, "date": "2026-09-24"}}
    })
    monkeypatch.setattr(service, "build_market_regime_agent_summary", lambda: None)

    overview = service.get_market_monitor_overview()
    metrics = {row["key"]: row for row in overview["metrics"]}

    assert metrics["XAUUSD"]["latest_date"] == "2026-09-25"
    assert metrics["US10Y"]["latest_date"] == "2026-09-24"
    assert metrics["SOFR"]["latest_date"] is None
    assert metrics["SOFR"]["status"] == "unavailable"
    assert overview["latest_date"] == "2026-09-25"
    monkeypatch.setattr(service, "get_market_tickers", lambda *, macro: {
        "generated_at": "2026-09-28T15:00:00+00:00", "tickers": {}})
    monkeypatch.setattr(service, "get_macro_latest", lambda: {"as_of": "2026-09-28", "indicators": {}})
    assert service.get_market_monitor_overview()["latest_date"] is None


def test_monitor_projects_cot_and_gld_with_their_own_report_dates(monkeypatch):
    monkeypatch.setattr(service, "get_market_tickers", lambda *, macro: {"tickers": {}})
    monkeypatch.setattr(service, "_latest_market_candle", lambda **kwargs: None)
    monkeypatch.setattr(service, "build_market_regime_agent_summary", lambda: None)
    monkeypatch.setattr(service, "get_macro_latest", lambda: {
        "as_of": "2026-09-28", "snapshot_id": "registered-funds", "indicators": {},
        "cot_reports": {"futures_only": {
            "report_date": "2026-09-22", "freshness_status": "fresh",
            "managed_money": {"latest": {"net": 127389}, "delta": {"net": -5727}},
            "source_refs": [{"reference": "https://www.cftc.gov/"}],
        }},
        "official_etf": {"gold_holdings_tonnes": 1054.55, "gold_holdings_tonnes_reported_on": "2026-09-25",
                         "gold_holdings_tonnes_weekly_delta": -2.57,
                         "source_refs": [{"source_url": "https://www.spdrgoldshares.com/"}]},
    })

    metrics = {row["key"]: row for row in service.get_market_monitor_overview()["metrics"]}

    assert metrics["COT_GOLD_NET"]["latest_value"] == 127389
    assert metrics["COT_GOLD_NET"]["latest_date"] == "2026-09-22"
    assert metrics["GLD_HOLDINGS"]["latest_value"] == 1054.55
    assert metrics["GLD_HOLDINGS"]["latest_date"] == "2026-09-25"
    assert metrics["GLD_HOLDINGS"]["status"] == "info"
    assert metrics["GLD_HOLDINGS"]["snapshot_id"] == "registered-funds"
