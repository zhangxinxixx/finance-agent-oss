"""SQLite ODS -> warehouse -> market-history read-model checks."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.services import market_history_service as service
from apps.data_layer.warehouse_etl import load_warehouse
from database.models.analysis import MacroObservation, MarketCandle, ensure_analysis_tables
from tests.helpers.warehouse import create_collection_schema, materialize_candles

AS_OF = datetime(2026, 10, 27, tzinfo=UTC)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", echo=False)
    ensure_analysis_tables(engine)
    create_collection_schema(engine)
    with sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    engine.dispose()


def add_macro(db, *, key, symbol, day, value, unit="percent", frequency="daily", quality="accepted", retrieved=AS_OF):
    db.add(MacroObservation(
        id=f"macro-{key}", source_key=key.split("-")[0], symbol=symbol,
        observation_date=day, value=value, unit=unit, frequency=frequency,
        source_url=f"https://example.test/{symbol}", raw_path=f"raw/{key}.json",
        retrieved_at=retrieved, source_refs=[{"quality_status": quality}] if quality is not None else [{}],
        observation_metadata={},
    ))


def add_candle(db, *, key, asset="XAUUSD", source="twelvedata_xauusd_daily", day=date(2026, 10, 20), value=4000.0,
               timeframe="1d", provider_timeframe="1d", quality="accepted", provider_symbol="XAU/USD",
               retrieved=AS_OF, instrument_type="composite_otc_spot_proxy", source_role="market_primary",
               provider="twelve_data"):
    db.add(MarketCandle(
        id=f"candle-{key}", asset=asset, timeframe=timeframe,
        open_time=datetime.combine(day, datetime.min.time(), tzinfo=UTC), open=value - 1,
        high=value + 2, low=value - 2, close=value, volume=None, source=source,
        raw_path=f"raw/{key}.json", created_at=retrieved, updated_at=retrieved,
        source_ref={"provider": provider, "provider_symbol": provider_symbol,
                    "provider_timeframe": provider_timeframe, "instrument_type": instrument_type,
                    "source_role": source_role, "status": "ok", "quality_status": quality,
                    "retrieved_at": retrieved.isoformat() if retrieved else None},
    ))


def materialize(db):
    db.flush()
    macro_result = load_warehouse(db, "macro", limit=1000, dry_run=False)
    db.commit()
    assert macro_result["rejected"] == 0
    materialize_candles(db)


def read(db, start=date(2026, 1, 1), end=AS_OF.date(), *, as_of=AS_OF, timeframe="1Y"):
    return service.read_market_history(db, start_date=start, end_date=end, as_of=as_of, timeframe=timeframe)


def test_ods_etl_reads_true_dates_and_supports_more_than_thirty_points(db):
    for i in range(40):
        day = date(2026, 1, 1) + timedelta(days=i)
        add_macro(db, key=f"fred-{i}", symbol="DGS10", day=day, value=4 + i / 100)
    add_macro(db, key="fred-real", symbol="DFII10", day=date(2026, 1, 31), value=2.1)
    add_candle(db, key="xau-1", day=date(2026, 1, 4), value=3900)
    db.commit()
    materialize(db)
    result = read(db)
    assert result["series_metadata"]["US10Y"]["valid_points"] == 40
    assert result["series_metadata"]["US10Y"]["actual_start"] == "2026-01-01"
    assert result["series_metadata"]["US10Y"]["actual_end"] == "2026-02-09"
    assert len(result["series"]) >= 40
    assert result["series_metadata"]["US10Y"]["expected_points"] is None
    assert result["series_metadata"]["US10Y"]["coverage_ratio"] is None


def test_one_zero_and_multiple_points_keep_raw_observations_but_qualify_only_valid(db):
    add_macro(db, key="fred-zero", symbol="DGS10", day=date(2026, 10, 20), value=0)
    add_macro(db, key="fred-one", symbol="DFII10", day=date(2026, 10, 20), value=2.1)
    add_macro(db, key="fred-unknown", symbol="T10YIE", day=date(2026, 10, 20), value=2.3, quality=None)
    add_macro(db, key="fred-bad-unit", symbol="DGS2", day=date(2026, 10, 20), value=210, unit="basis_points")
    db.commit()
    materialize(db)
    result = read(db, start=date(2026, 10, 20), end=date(2026, 10, 20), timeframe="1D")
    assert result["series"][0]["US10Y"] == 0
    assert result["series_metadata"]["US10Y"]["valid_points"] == 1
    assert result["series_metadata"]["T10YIE"]["valid_points"] == 0
    assert result["series_metadata"]["T10YIE"]["observations"][0]["value"] == 2.3
    assert result["series_metadata"]["T10YIE"]["observations"][0]["qualified"] is False
    assert result["series_metadata"]["US02Y"]["observations"][0]["reason"] == "unit_missing_or_mismatch"


def test_as_of_hides_future_and_unknown_revisions_and_does_not_use_snapshot_files(db, tmp_path, monkeypatch):
    add_macro(db, key="fred-known", symbol="DGS10", day=date(2026, 10, 20), value=4.2, retrieved=datetime(2026, 10, 21, tzinfo=UTC))
    db.commit()
    materialize(db)
    # Re-loading the same ODS grain with a future retrieved_at creates a new
    # typed fact revision.  A past read keeps the older evidence-bearing fact.
    known = db.get(MacroObservation, "macro-fred-known")
    known.value = 4.3
    known.retrieved_at = datetime(2026, 10, 28, tzinfo=UTC)
    db.commit()
    load_warehouse(db, "macro", limit=1000, dry_run=False)
    db.commit()
    result_future = read(db, start=date(2026, 10, 20), end=date(2026, 10, 20), as_of=datetime(2026, 10, 22, tzinfo=UTC), timeframe="1D")
    assert result_future["series_metadata"]["US10Y"]["observations"][0]["value"] == 4.2

    # An unknown later revision blocks fallback to the older fact.  It is
    # retained as a visible, unqualified gap rather than silently substituted.
    known.value = 4.4
    known.retrieved_at = None
    known.source_refs = [{}]
    db.commit()
    load_warehouse(db, "macro", limit=1000, dry_run=False)
    db.commit()
    result_unknown = read(db, start=date(2026, 10, 20), end=date(2026, 10, 20), as_of=datetime(2026, 10, 22, tzinfo=UTC), timeframe="1D")
    assert result_unknown["series_metadata"]["US10Y"]["valid_points"] == 0
    snapshot = tmp_path / "storage/features/macro/2026-10-22/macro_snapshot.json"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text('{"indicators":{"DGS10":{"value":999}}}', encoding="utf-8")
    monkeypatch.setattr(service, "_PROJECT_ROOT", tmp_path, raising=False)
    result = read(db, start=date(2026, 10, 20), end=date(2026, 10, 22), as_of=datetime(2026, 10, 22, tzinfo=UTC), timeframe="1W")
    assert all(item["value"] != 999 for item in result["series_metadata"]["US10Y"]["observations"])


def test_daily_spot_only_rejects_intraday_and_gc_conflict(db):
    add_candle(db, key="xau-daily", day=date(2026, 10, 20), value=4000, provider_timeframe="1d")
    add_candle(db, key="xau-hour", day=date(2026, 10, 21), value=4010, provider_timeframe="1h", timeframe="1d")
    add_candle(db, key="gc-conflict", asset="XAUUSD", source="yahoo_finance_gc_f", day=date(2026, 10, 22), value=4020, provider_symbol="GC=F")
    db.commit()
    materialize_candles(db, expected_rejected=1)
    result = read(db)
    assert result["field_coverage"]["XAUUSD"] == 1
    assert result["series"][0]["XAUUSD"] == 4000
    assert result["series"][0]["xauusd_ohlc"]["close"] == 4000
    assert result["series_metadata"]["XAUUSD"]["observations"][1]["reason"] == "provider_timeframe_not_daily"


def test_window_rejects_more_than_366_days(db):
    with pytest.raises(ValueError, match="366"):
        read(db, start=date(2025, 1, 1), end=date(2026, 1, 2))


def test_native_daily_spot_fallback_keeps_its_research_chart_qualification(db):
    for day, role in [(20, "validation_and_fallback"), (21, "market_primary")]:
        add_candle(db, key=str(day), day=date(2026, 10, day), quality="accepted_fallback",
                   provider_timeframe="1day", source_role=role)
    db.commit()
    materialize_candles(db)
    result = read(db)
    assert result["field_coverage"]["XAUUSD"] == 1
    assert result["series"][0]["xauusd_ohlc"]["close"] == 4000
    assert result["series"][1]["xauusd_ohlc"] is None


def test_candle_window_filters_in_sql_and_excludes_unclosed_bars(db):
    add_candle(db, key="before", day=date(2026, 9, 30), retrieved=datetime(2026, 10, 1, tzinfo=UTC))
    add_candle(db, key="within", day=date(2026, 10, 1), retrieved=datetime(2026, 10, 2, tzinfo=UTC))
    add_candle(db, key="open", day=date(2026, 10, 2), retrieved=datetime(2026, 10, 2, 1, tzinfo=UTC))
    db.commit()
    materialize(db)
    result = read(db, start=date(2026, 10, 1), end=date(2026, 10, 2), as_of=datetime(2026, 10, 2, 12, tzinfo=UTC))
    assert [row["date"] for row in result["series"]] == ["2026-10-01"]
    assert result["field_coverage"]["XAUUSD"] == 1


def test_spdr_and_broad_dollar_keep_source_and_unit_identity(db):
    add_macro(db, key="spdr_gld-tonnes", symbol="GLD_gold_holdings_tonnes", day=date(2026, 10, 20), value=1000, unit="tonnes")
    add_macro(db, key="spdr_gld-shares", symbol="GLD_shares_outstanding", day=date(2026, 10, 20), value=999, unit="shares")
    add_macro(db, key="fred-broad", symbol="DTWEXBGS", day=date(2026, 10, 20), value=119, unit="index")
    db.commit()
    materialize(db)
    result = read(db)
    assert result["series"][0]["GLD_HOLDINGS"] == 1000
    assert result["series"][0]["USD_BROAD"] == 119
    assert result["series"][0]["DXY"] is None
    assert result["series_metadata"]["GLD_HOLDINGS"]["observations"][0]["published_at"] is None


def test_empty_history_and_weekend_are_not_fabricated_zeroes(db):
    assert read(db)["series"] == []
    for index, day in enumerate([date(2026, 10, 23), date(2026, 10, 26)]):
        add_macro(db, key=f"fred-{index}", symbol="DFII10", day=day, value=-0.2)
    db.commit()
    materialize(db)
    result = read(db)
    assert len(result["series"]) == 2
    assert result["data_gaps"] == []
    assert result["series_metadata"]["REAL_10Y"]["expected_points"] is None
    assert result["series_metadata"]["REAL_10Y"]["line_eligible"] is False
    assert result["series"][0]["REAL_10Y"] == -0.2


def test_reader_issues_selects_only_and_returns_json_without_synthetic_dates(db):
    import json
    from sqlalchemy import event
    add_macro(db, key="fred-read", symbol="DGS10", day=date(2026, 10, 20), value=4.2)
    db.commit()
    materialize(db)
    sql = []
    def capture(_conn, _cursor, statement, _params, _context, _many):
        sql.append(statement.lstrip().split()[0].upper())
    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = read(db)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert sql and set(sql) == {"SELECT"}
    json.dumps(result, allow_nan=False)


def test_brent_ods_etl_retains_exact_benchmark_identity_and_raw_provenance(db):
    add_candle(db, key="brent", asset="BRENT", source="yahoo_finance_bz_f", value=80,
               provider_symbol="BZ=F", instrument_type="futures_benchmark", source_role="oil_primary",
               provider="yahoo_finance")
    db.commit()
    materialize_candles(db)
    result = read(db)
    assert result["series"][0]["BRENT"] == 80
    observation = result["series_metadata"]["BRENT"]["observations"][0]
    assert observation["provider_symbol"] == "BZ=F"
    assert observation["instrument_type"] == "futures_benchmark"
    assert observation["source_role"] == "oil_primary"
    assert observation["raw_ref"]["raw_path"] == "raw/brent.json"
    assert observation["warehouse_fact_id"] is not None
    assert len(observation["version_sha256"]) == 64
    assert observation["retrieved_at"] == AS_OF.isoformat()


def test_two_daily_boundaries_on_one_date_cannot_be_silently_overwritten(db):
    add_candle(db, key="dxy-one", asset="DXY", source="yahoo_finance_dx_y_nyb", provider_symbol="DX-Y.NYB", value=101)
    add_candle(db, key="dxy-two", asset="DXY", source="yahoo_finance_dx_y_nyb", provider_symbol="DX-Y.NYB", value=102)
    second = next(row for row in db.new if isinstance(row, MarketCandle) and row.id == "candle-dxy-two")
    second.open_time += timedelta(hours=12)
    db.commit()
    materialize(db)
    result = read(db)
    meta = result["series_metadata"]["DXY"]
    assert meta["observed_points"] == 1
    assert meta["valid_points"] == 0
    assert all(row["reason"] == "ambiguous_daily_bar_boundaries" for row in meta["observations"])
    assert result["series"][0]["DXY"] is None


def test_real_fred_collector_metadata_survives_worker_and_dwd(db, tmp_path):
    from apps.collectors.fred.collector import collect_fred_series_from_payload
    from apps.worker.pipelines.macro import persist_macro_points
    collected = collect_fred_series_from_payload(
        symbol="DGS10", payload={"observations": [
            {"date": "2026-10-20", "value": "4.2"},
            {"date": "2026-10-21", "value": "0"},
            {"date": "2026-02-31", "value": "9"},
            {"date": "2026-10-22", "value": "NaN"},
        ]}, retrieved_date="2026-10-26", storage_root=tmp_path,
        source_url="https://fred.stlouisfed.org/series/DGS10", retrieved_at=AS_OF.isoformat(),
    )
    persist_macro_points(db, storage_root=tmp_path, all_points=collected.points,
                         all_refs=collected.source_refs, run_id=None)
    result = read(db)
    meta = result["series_metadata"]["US10Y"]
    assert meta["valid_points"] == 2
    assert meta["native_frequency"] == "daily"
    assert [row["US10Y"] for row in result["series"]] == [4.2, 0]
    assert all(row["quality_status"] == "accepted" and row["unit"] == "%" for row in meta["observations"])
    assert all(row["published_at"] is None for row in meta["observations"])


def test_full_gld_disclosure_rows_survive_worker_not_only_latest(db, tmp_path):
    from apps.collectors.etf.official_gld import _holdings_points
    from apps.parsers.etf.official_gld import parse_gld_historical_archive
    from apps.worker.pipelines.macro import persist_macro_points
    from tests.collectors.test_official_gld import _xlsx, HOLDINGS_ROWS
    blob = _xlsx("US GLD Historical Archive", HOLDINGS_ROWS)
    path = tmp_path / "raw/gld.xlsx"
    path.parent.mkdir(parents=True)
    path.write_bytes(blob)
    history = parse_gld_historical_archive(blob, cutoff_date=date(2026, 9, 3))
    latest, previous = history.latest_pair()
    points = _holdings_points(history, latest, previous, history.weekly_anchor(), "raw/gld.xlsx", AS_OF.isoformat())
    persist_macro_points(db, storage_root=tmp_path, all_points=points, all_refs=[], run_id=None)
    result = read(db)
    meta = result["series_metadata"]["GLD_HOLDINGS"]
    assert meta["valid_points"] == len(history.rows) == 3
    assert [row["date"] for row in meta["observations"]] == ["2026-08-27", "2026-08-28", "2026-09-03"]
    assert meta["unit"] == "tonnes"
    assert meta["native_frequency"] == "daily_disclosure"
    assert result["series"][-1]["GLD_HOLDINGS"] == 1053.48
    assert not any(row["date"] == "2026-08-29" for row in result["series"])


def test_collector_metadata_cannot_overwrite_an_explicit_source_rejection(db, tmp_path):
    from apps.parsers.macro.models import MacroPoint
    from apps.worker.pipelines.macro import persist_macro_points
    point = MacroPoint("DGS10", "2026-10-20", 4.2, "fred", "https://fred.stlouisfed.org/series/DGS10",
                       AS_OF.isoformat(), "raw/fred.json", unit="%", frequency="daily", quality_status="accepted")
    persist_macro_points(db, storage_root=tmp_path, all_points=[point],
                         all_refs=[{"source": "fred", "symbol": "DGS10", "quality_status": "rejected"}], run_id=None)
    meta = read(db)["series_metadata"]["US10Y"]
    assert meta["valid_points"] == 0
    assert meta["observations"][0]["quality_status"] == "rejected"
