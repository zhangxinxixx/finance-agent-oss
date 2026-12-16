"""Production routes against independent SQLite DWD facts; no runtime storage."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from apps.api.routes.market_monitor_routes import router
from apps.api.services import market_candle_service, market_history_service, market_service
from apps.api.services.market_history_window import history_window
from database.models.warehouse import (
    AssetDimension, CandleFact, DateDimension, LoadBatch, SourceDimension, WarehouseBase,
)

AS_OF = datetime(2026, 10, 27, 12, tzinfo=UTC)


@pytest.fixture
def warehouse(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    # Deliberately no ODS/analysis tables: GET must consume only DWD facts.
    WarehouseBase.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(market_service, "_market_session_factory", lambda: factory)
    monkeypatch.setattr(market_candle_service, "_market_session_factory", lambda: factory)
    with factory() as session:
        session.add(LoadBatch(
            id=1, dataset="candles", source_cursor="test", transform_version="test",
            audit_task_run_id="test", audit_task_step_id="test", status="success",
        ))
        session.commit()
    yield engine, factory
    engine.dispose()


@pytest.fixture
def client():
    # Same router as the production app; no lifespan, service startup or server.
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def candle(session, *, day=date(2026, 10, 20), asset="BRENT", source="yahoo_finance_bz_f",
           symbol="BZ=F", instrument="futures_benchmark", role="oil_primary", value=80,
           available=AS_OF, quality="accepted", hour=0, provider_timeframe="1d"):
    asset_dim = session.scalar(select(AssetDimension).where(AssetDimension.code == asset))
    source_dim = session.scalar(select(SourceDimension).where(SourceDimension.source_key == source))
    date_key = int(day.strftime("%Y%m%d"))
    if asset_dim is None:
        asset_dim = AssetDimension(code=asset)
        session.add(asset_dim)
    if source_dim is None:
        source_dim = SourceDimension(source_key=source)
        session.add(source_dim)
    if session.get(DateDimension, date_key) is None:
        session.add(DateDimension(date_key=date_key, date=day, year=day.year,
                                  month=day.month, day=day.day, weekday=day.weekday()))
    session.flush()
    count = len(list(session.scalars(select(CandleFact.id))))
    fact = CandleFact(
        asset_id=asset_dim.id, source_id=source_dim.id, date_key=date_key, timeframe="1d",
        open_time=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=hour),
        open=value - 1, high=value + 2, low=value - 2, close=value,
        retrieved_at=available, created_at=available, updated_at=available,
        provider="yahoo_finance", provider_symbol=symbol, instrument_type=instrument,
        source_role=role, provider_timeframe=provider_timeframe, quality_status=quality,
        version_sha256=f"{count + 1:064x}", source_record_id=f"test-{count}", batch_id=1,
        raw_path=f"raw/test-{count}.json",
    )
    session.add(fact)
    session.flush()
    return fact


def history(client, **params):
    return client.get("/api/market/monitor/history", params={
        "timeframe": "30D", "end_date": AS_OF.date().isoformat(), "as_of": AS_OF.isoformat(), **params,
    })


@pytest.mark.parametrize("end", [date(2024, 3, 31), date(2024, 2, 29), date(2025, 3, 1), date(2026, 1, 1)])
@pytest.mark.parametrize("timeframe,days", [("30D", 30), ("90D", 90)])
def test_exact_day_windows_across_months_leap_year_and_year_boundary(end, timeframe, days):
    start, actual_end, _ = history_window(timeframe=timeframe, end_date=end, now=AS_OF)
    assert actual_end == end
    assert start == end - timedelta(days=days - 1)
    assert (actual_end - start).days + 1 == days


@pytest.mark.parametrize("period,start", [("1M", date(2024, 3, 1)), ("3M", date(2024, 1, 1))])
def test_legacy_month_windows_and_explicit_custom_start_are_unchanged(period, start):
    assert history_window(timeframe=period, end_date=date(2024, 3, 31), now=AS_OF)[:2] == (start, date(2024, 3, 31))
    assert history_window(timeframe=period, start_date=date(2024, 3, 10), end_date=date(2024, 3, 31), now=AS_OF)[0] == date(2024, 3, 10)


@pytest.mark.parametrize("timeframe,days", [("30D", 30), ("90D", 90)])
def test_api_queries_exact_inclusive_days_without_limit_sampling(warehouse, client, timeframe, days):
    _, factory = warehouse
    end = date(2024, 3, 31)
    start = end - timedelta(days=days - 1)
    with factory() as session:
        for offset in range(-1, days + 1):
            candle(session, day=start + timedelta(days=offset))
        session.commit()
    response = history(client, timeframe=timeframe, end_date=end.isoformat(), limit=1)
    assert response.status_code == 200
    data = response.json()
    assert data["window"]["start_date"] == start.isoformat()
    assert data["window"]["end_date"] == end.isoformat()
    assert len(data["series"]) == days
    assert data["series"][0]["date"] == start.isoformat()
    assert data["series"][-1]["date"] == end.isoformat()
    assert all(row["BRENT"] == 80 for row in data["series"])
    assert data["series_metadata"]["BRENT"]["valid_points"] == days
    # Explicit matching bounds are accepted; a contradictory start is rejected.
    assert history(client, timeframe=timeframe, end_date=end.isoformat(), start_date=start.isoformat()).status_code == 200


@pytest.mark.parametrize("timeframe", ["30D", "90D"])
def test_fixed_window_override_rejected_before_database_access(monkeypatch, client, timeframe):
    def forbidden():
        pytest.fail("invalid windows must not access a database")
    monkeypatch.setattr(market_service, "_market_session_factory", forbidden)
    assert history(client, timeframe=timeframe, start_date="2026-10-01").status_code == 422


def test_brent_has_independent_identity_unit_quality_and_pit_provenance(warehouse, client):
    _, factory = warehouse
    with factory() as session:
        fact = candle(session)
        fact_id, version = fact.id, fact.version_sha256
        candle(session, asset="DXY", source="yahoo_finance_dx_y_nyb", symbol="DX-Y.NYB", instrument="index", role="market_primary", value=100)
        candle(session, asset="XAUUSD", source="twelvedata_xauusd_daily", symbol="XAU/USD", instrument="composite_otc_spot_proxy", role="market_primary", value=4000)
        session.commit()
    data = history(client).json()
    assert data["series"][0]["BRENT"] == 80
    assert data["series"][0]["XAUUSD"] == 4000
    assert data["series"][0]["DXY"] == 100
    assert data["available_fields"][:2] == ["XAUUSD", "DXY"]
    metadata = data["series_metadata"]
    assert [metadata[key]["unit"] for key in ("XAUUSD", "DXY", "BRENT")] == ["USD/oz", "index", "USD/barrel"]
    brent = metadata["BRENT"]
    assert brent["source"] == "yahoo_finance_bz_f"
    assert brent["instrument_type"] == "futures_benchmark"
    assert brent["provider_symbol"] == "BZ=F"
    assert brent["source_role"] == "oil_primary"
    point = brent["observations"][0]
    assert point["warehouse_fact_id"] == fact_id
    assert point["version_sha256"] == version
    assert point["raw_ref"]["raw_path"] == "raw/test-0.json"
    assert point["quality_status"] == "accepted"
    assert point["unit"] == "USD/barrel"
    assert point["open_time"] == "2026-10-20T00:00:00+00:00"
    assert point["closed_at"] == "2026-10-21T00:00:00+00:00"
    assert point["retrieved_at"] == point["available_at"] == AS_OF.isoformat()
    assert point["published_at"] is None
    assert point["pit_publication_time_known"] is False
    assert brent["coverage_ratio"] is brent["expected_points"] is None
    assert brent["line_eligible"] is False


@pytest.mark.parametrize("wrong", [
    {"source": "yahoo_finance_cl_f", "symbol": "CL=F"},
    {"source": "fred", "symbol": "DCOILBRENTEU", "instrument": "spot"},
    {"source": "fred", "symbol": "BZ=F"},  # Generic oil_primary passes general policy, not this reader.
    {"source": "yahoo_finance_gc_f", "symbol": "GC=F"},
    {"symbol": "USOIL"}, {"symbol": "CL=F"}, {"symbol": "GC=F"}, {"symbol": None},
    {"instrument": "spot"}, {"instrument": "futures_continuous_proxy"}, {"instrument": None},
    {"role": "market_primary"}, {"role": "validation"}, {"role": None},
    {"asset": "WTI"}, {"asset": "GC"},
])
def test_mislabelled_or_incomplete_brent_identity_is_not_a_price(warehouse, client, wrong):
    _, factory = warehouse
    with factory() as session:
        candle(session, **wrong)
        session.commit()
    data = history(client).json()
    assert data["series_metadata"]["BRENT"]["valid_points"] == 0
    assert data["series_metadata"]["BRENT"]["source"] is None
    assert all(row["BRENT"] is None for row in data["series"])


@pytest.mark.parametrize("quality", ["unknown", "observe", "blocked", "rejected"])
def test_unqualified_brent_observation_remains_visible_but_price_is_null(warehouse, client, quality):
    _, factory = warehouse
    with factory() as session:
        candle(session, quality=quality)
        session.commit()
    data = history(client).json()
    assert data["series"][0]["BRENT"] is None
    point = data["series_metadata"]["BRENT"]["observations"][0]
    assert point["value"] == 80
    assert point["qualified"] is False
    assert point["reason"] == f"quality_{quality}"


def test_brent_ambiguous_daily_boundaries_cannot_silently_overwrite(warehouse, client):
    _, factory = warehouse
    with factory() as session:
        candle(session)
        candle(session, hour=12, value=81)
        session.commit()
    data = history(client).json()
    assert data["series"][0]["BRENT"] is None
    meta = data["series_metadata"]["BRENT"]
    assert meta["valid_points"] == 0
    assert meta["rejection_reasons"] == {"ambiguous_daily_bar_boundaries": 2}


@pytest.mark.parametrize("options", [
    {"day": AS_OF.date()},  # Still open at the noon cutoff.
    {"day": AS_OF.date() + timedelta(days=1)},
    {"available": AS_OF + timedelta(seconds=1)},
    {"available": None},
])
def test_unclosed_future_or_unknown_availability_cannot_become_brent_history(warehouse, client, options):
    _, factory = warehouse
    with factory() as session:
        candle(session, **options)
        session.commit()
    data = history(client).json()
    assert data["series"] == []
    assert data["field_coverage"]["BRENT"] == 0
    assert data["series_metadata"]["BRENT"]["actual_end"] is None


def test_brent_source_revisions_keep_only_pit_eligible_fact_and_block_unknown_revision(warehouse, client):
    _, factory = warehouse
    with factory() as session:
        old = candle(session, available=AS_OF - timedelta(days=1), value=80)
        old_id = old.id
        candle(session, available=AS_OF + timedelta(days=1), value=81)
        session.commit()
    meta = history(client).json()["series_metadata"]["BRENT"]
    assert meta["valid_points"] == 1
    assert meta["observations"][0]["warehouse_fact_id"] == old_id
    with factory() as session:
        candle(session, available=None, value=82)
        session.commit()
    assert history(client).json()["field_coverage"]["BRENT"] == 0


@pytest.mark.parametrize("field", ["retrieved_at", "created_at", "updated_at"])
def test_latest_source_timestamp_controls_brent_availability(warehouse, client, field):
    _, factory = warehouse
    with factory() as session:
        fact = candle(session, available=AS_OF - timedelta(days=1))
        setattr(fact, field, AS_OF + timedelta(seconds=1))
        session.commit()
    assert history(client).json()["field_coverage"]["BRENT"] == 0


@pytest.mark.parametrize("seconds,expected", [(-1, 0), (0, 1)])
def test_brent_is_closed_exactly_at_inclusive_day_boundary(warehouse, client, seconds, expected):
    _, factory = warehouse
    close = datetime(2026, 10, 27, tzinfo=UTC)
    with factory() as session:
        candle(session, day=date(2026, 10, 26), available=close - timedelta(hours=1))
        session.commit()
    cutoff = close + timedelta(seconds=seconds)
    data = history(client, as_of=cutoff.isoformat(), end_date=cutoff.date().isoformat()).json()
    assert data["field_coverage"]["BRENT"] == expected


def test_missing_brent_leaves_independent_gold_dollar_fields_and_no_synthetic_dates(warehouse, client):
    _, factory = warehouse
    with factory() as session:
        for day in (date(2026, 10, 23), date(2026, 10, 26)):
            candle(session, day=day, asset="DXY", source="yahoo_finance_dx_y_nyb", symbol="DX-Y.NYB", value=100)
        session.commit()
    data = history(client).json()
    assert [row["date"] for row in data["series"]] == ["2026-10-23", "2026-10-26"]
    assert all(row["BRENT"] is None and row["DXY"] == 100 for row in data["series"])
    assert data["field_coverage"]["BRENT"] == 0
    assert data["series_metadata"]["BRENT"]["coverage_ratio"] is None
    assert data["series_metadata"]["BRENT"]["line_eligible"] is False


@pytest.mark.parametrize("path", [
    "/api/market/monitor/history?timeframe=30D&as_of=2026-10-27T12:00:00Z",
    "/api/market/monitor/history?timeframe=90D&as_of=2026-10-27T12:00:00Z",
    "/api/market/monitor/history?timeframe=5M",
    "/api/market/monitor/history?timeframe=15M",
    "/api/market/candles?asset=XAUUSD&timeframe=5m",
    "/api/market/candles?asset=XAUUSD&timeframe=15m",
    "/api/market/candles?asset=DXY&timeframe=1D",
    "/api/market/monitor",
])
def test_real_get_executes_select_only_without_schema_repair(warehouse, monkeypatch, path):
    from apps.api.main import app
    engine, factory = warehouse
    with factory() as session:
        candle(session)
        for index in range(3):
            fact = candle(session, asset="XAUUSD", source="twelvedata_xauusd_5m", symbol="XAU/USD",
                          instrument="composite_otc_spot_proxy", role="market_primary", value=4000 + index,
                          provider_timeframe="5m")
            fact.timeframe = "5m"
            fact.open_time += timedelta(minutes=index * 5)
        session.commit()
    # Independent macro/agent read models are outside this task; isolate them.
    monkeypatch.setattr(market_service, "get_macro_latest", lambda: {})
    monkeypatch.setattr(market_service, "build_market_regime_agent_summary", lambda: None)
    statements = []
    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement.lstrip().split()[0].upper())
    tables_before = inspect(engine).get_table_names()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = TestClient(app).get(path)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    assert statements and set(statements) == {"SELECT"}, statements
    assert inspect(engine).get_table_names() == tables_before


@pytest.mark.parametrize("path,status", [
    ("/api/market/monitor/history?timeframe=30D", 500),
    ("/api/market/monitor/history?timeframe=90D", 500),
    ("/api/market/monitor/history?timeframe=5M", 500),
    ("/api/market/candles", 500),
    ("/api/market/monitor", 200),
])
def test_absent_schema_does_not_create_or_rebuild_it(monkeypatch, path, status):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(market_service, "_market_session_factory", lambda: sessionmaker(engine))
    monkeypatch.setattr(market_candle_service, "_market_session_factory", lambda: sessionmaker(engine))
    monkeypatch.setattr(market_service, "get_macro_latest", lambda: {})
    monkeypatch.setattr(market_service, "build_market_regime_agent_summary", lambda: None)
    app = FastAPI()
    app.include_router(router)
    statements = []
    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement.lstrip().split()[0].upper())
    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = TestClient(app, raise_server_exceptions=False).get(path)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == status
    assert statements and set(statements) == {"SELECT"}
    assert inspect(engine).get_table_names() == []
    engine.dispose()


def test_direct_reader_cannot_bypass_exact_window_size(warehouse):
    _, factory = warehouse
    with factory() as session, pytest.raises(ValueError, match="exactly 30"):
        market_history_service.read_market_history(
            session, start_date=date(2026, 10, 1), end_date=date(2026, 10, 27),
            as_of=AS_OF, timeframe="30D",
        )


@pytest.mark.parametrize("asset,timeframe", [
    ("XAUUSD", "5m"), ("XAUUSD", "15m"), ("XAUUSD", "1D"), ("DXY", "1D"),
    ("DXY", "5m"), ("GC", "1D"), ("BRENT", "5m"),
])
def test_candle_route_reuses_original_unified_entry(warehouse, client, asset, timeframe):
    _, factory = warehouse
    with factory() as session:
        for index in range(3):
            fact = candle(session, asset="XAUUSD", source="twelvedata_xauusd_5m", symbol="XAU/USD",
                          instrument="composite_otc_spot_proxy", role="market_primary", value=4000 + index,
                          provider_timeframe="5m")
            fact.timeframe = "5m"
            fact.open_time += timedelta(minutes=index * 5)
        candle(session, asset="DXY", source="yahoo_finance_dx_y_nyb", symbol="DX-Y.NYB",
               instrument="index", role="market_primary", value=100)
        session.commit()
        expected = market_candle_service.get_market_candles(asset=asset, timeframe=timeframe, limit=10, session=session)
    response = client.get("/api/market/candles", params={"asset": asset, "timeframe": timeframe, "limit": 10})
    assert response.status_code == 200
    assert response.json() == expected


@pytest.mark.parametrize("timeframe", ["5m", "15m"])
def test_intraday_history_reuses_unified_candles_and_caller_session(warehouse, monkeypatch, timeframe):
    _, factory = warehouse
    with factory() as session:
        for index in range(3):
            fact = candle(session, asset="XAUUSD", source="twelvedata_xauusd_5m", symbol="XAU/USD",
                          instrument="composite_otc_spot_proxy", role="market_primary", value=4000 + index,
                          provider_timeframe="5m")
            fact.timeframe = "5m"
            fact.open_time += timedelta(minutes=index * 5)
        session.commit()

        def forbidden(*_args, **_kwargs):
            pytest.fail("the reader must leave the caller's session and transaction under caller control")

        with monkeypatch.context() as patch:
            patch.setattr(market_candle_service, "_market_session_factory", forbidden)
            for method in ("commit", "rollback", "close"):
                patch.setattr(session, method, forbidden)
            payload = market_history_service.read_intraday_history(session, timeframe=timeframe.upper(), limit=10)
            assert session.in_transaction()
        assert payload["provider"] == "twelve_data"
        assert payload["available_points"] == (3 if timeframe == "5m" else 1)
        assert payload["series"][-1]["XAUUSD"] == 4002
        assert payload["source_timeframe"] == "5m"
