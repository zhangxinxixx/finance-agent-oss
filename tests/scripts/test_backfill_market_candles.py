from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
import pytest

from scripts.backfill_market_candles import (
    DAILY_MARKET_INSTRUMENTS,
    should_warehouse_daily_candles,
    _local_daily_raw_candidates,
    _extract_jin10_kline_rows,
    _parse_openbb_intraday_payload,
    _parse_jin10_hourly_candles,
    _parse_jin10_hourly_candles_from_payloads,
    _parse_jin10_minute_candles,
    _parse_jin10_minute_candles_from_payloads,
    _parse_yahoo_daily_candles,
    _start_day_for_range,
    _target_minutes_to_batches,
    summarize_candles,
)


def test_parse_yahoo_daily_candles_extracts_valid_rows() -> None:
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1746403200, 1746489600],
                "indicators": {
                    "quote": [{
                        "open": [3300.0, 3310.0],
                        "high": [3320.0, 3330.0],
                        "low": [3290.0, 3305.0],
                        "close": [3315.0, 3324.0],
                        "volume": [100, 120],
                    }],
                },
            }],
        },
    }

    candles = _parse_yahoo_daily_candles(payload)

    assert len(candles) == 2
    assert candles[0]["open_time"] == datetime.fromtimestamp(1746403200, tz=UTC)
    assert candles[0]["close"] == 3315.0
    assert candles[1]["volume"] == 120.0


def test_parse_yahoo_daily_candles_skips_incomplete_rows() -> None:
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1746403200, 1746489600],
                "indicators": {
                    "quote": [{
                        "open": [3300.0, None],
                        "high": [3320.0, 3330.0],
                        "low": [3290.0, 3305.0],
                        "close": [3315.0, 3324.0],
                        "volume": [100, 120],
                    }],
                },
            }],
        },
    }

    candles = _parse_yahoo_daily_candles(payload)

    assert len(candles) == 1
    assert candles[0]["close"] == 3315.0


def test_daily_market_instruments_preserve_formal_provider_identities(tmp_path: Path) -> None:
    payload = {"chart": {"result": [{"timestamp": [1746403200], "indicators": {"quote": [{"open": [100.0], "high": [101.0], "low": [99.0], "close": [100.5], "volume": [10]}]}}]}}
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "fixtures" / "market.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")

    from scripts.backfill_market_candles import collect_daily_candles

    for asset, instrument in DAILY_MARKET_INSTRUMENTS.items():
        candles, _, source, source_ref = collect_daily_candles(storage_root=storage_root, asset=asset, input_json=str(input_json))
        assert len(candles) == 1
        assert source == instrument.source
        assert source_ref["provider_symbol"] == instrument.provider_symbol
        assert source_ref["openbb_symbol"] == instrument.openbb_symbol
        assert source_ref["source_url"] == instrument.source_url

    assert {"GC", "DXY", "VIX", "WTI", "BRENT"} == set(DAILY_MARKET_INSTRUMENTS)
    assert "USOIL" not in {item.provider_symbol for item in DAILY_MARKET_INSTRUMENTS.values()}


def test_local_daily_raw_candidates_preserve_gc_and_dxy_legacy_locations(tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    gc_legacy = storage_root / "raw" / "technical" / "yahoo" / "2026-08-03" / "GC=F-legacy.json"
    dxy_legacy = storage_root / "raw" / "macro" / "openbb_yfinance" / "2026-08-03" / "DX-Y.NYB-legacy.json"
    for path in (gc_legacy, dxy_legacy):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")

    assert gc_legacy in _local_daily_raw_candidates(storage_root, DAILY_MARKET_INSTRUMENTS["GC"])
    assert _local_daily_raw_candidates(storage_root, DAILY_MARKET_INSTRUMENTS["DXY"]) == [dxy_legacy]


def test_backfill_market_candles_supports_dxy_yahoo_payload(tmp_path: Path) -> None:
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1746403200, 1746489600],
                "indicators": {
                    "quote": [{
                        "open": [100.1, 100.4],
                        "high": [100.3, 100.8],
                        "low": [99.9, 100.2],
                        "close": [100.2, 100.7],
                        "volume": [None, None],
                    }],
                },
            }],
        },
    }
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "fixtures" / "dx-y-nyb-3mo-1d.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")
    db_path = tmp_path / "market-candles.db"

    from scripts.backfill_market_candles import main
    import sys

    argv = sys.argv[:]
    try:
        sys.argv = [
            "backfill_market_candles.py",
            "--asset",
            "DXY",
            "--database-url",
            f"sqlite:///{db_path}",
            "--storage-root",
            str(storage_root),
            "--input-json",
            str(input_json),
        ]
        main()
    finally:
        sys.argv = argv

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database.models.analysis import MarketCandle, ensure_analysis_tables

    engine = create_engine(f"sqlite:///{db_path}", echo=False)
    ensure_analysis_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    rows = session.query(MarketCandle).order_by(MarketCandle.open_time.asc()).all()
    assert len(rows) == 2
    assert rows[0].asset == "DXY"
    assert rows[0].timeframe == "1d"
    assert rows[1].close == 100.7


def test_backfill_market_candles_supports_dxy_openbb_payload(tmp_path: Path, capsys) -> None:
    payload = {
        "symbol": "DX-Y.NYB",
        "source": "openbb_yfinance",
        "retrieved_date": "2026-05-30",
        "interval": "1d",
        "latest": [
            {"date": "2026-05-26", "open": 99.08, "high": 99.26, "low": 98.97, "close": 99.21, "volume": 0},
            {"date": "2026-05-27", "open": 99.27, "high": 99.54, "low": 98.95, "close": 99.02, "volume": 0},
            {"date": "2026-05-29", "open": 99.00, "high": 99.19, "low": 98.75, "close": 98.91, "volume": 0},
            {"open": 99.00, "high": 99.19, "low": 98.75, "close": 98.91, "volume": 0},
            {"date": "2026-05-30", "open": 99.00, "high": 99.19, "low": 98.75, "close": 98.91, "volume": 0},
        ],
    }
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "macro" / "yahoo_finance_dx_y_nyb" / "2026-05-30" / "DX-Y.NYB-081523123456-deadbeef.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")
    db_path = tmp_path / "market-candles.db"

    from scripts.backfill_market_candles import main
    import sys

    argv = sys.argv[:]
    try:
        sys.argv = [
            "backfill_market_candles.py",
            "--asset",
            "DXY",
            "--database-url",
            f"sqlite:///{db_path}",
            "--storage-root",
            str(storage_root),
            "--input-json",
            str(input_json),
        ]
        main()
    finally:
        sys.argv = argv

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database.models.analysis import MarketCandle, ensure_analysis_tables

    engine = create_engine(f"sqlite:///{db_path}", echo=False)
    ensure_analysis_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    rows = session.query(MarketCandle).order_by(MarketCandle.open_time.asc()).all()
    assert len(rows) == 3
    assert rows[0].asset == "DXY"
    assert rows[0].source_ref["retrieved_at"] == "2026-05-30T08:15:23.123456+00:00"
    assert json.loads(capsys.readouterr().out)["warehouse"]["error_code"] == "DWH_SCHEMA_MISSING"
    assert rows[0].close == 99.21
    assert rows[2].close == 98.91


def test_daily_warehouse_gate_accepts_oil_identity_without_a_quality_stamp() -> None:
    brent = DAILY_MARKET_INSTRUMENTS["BRENT"]
    oil_ref = {
        "provider_symbol": brent.provider_symbol,
        "instrument_type": brent.instrument_type,
        "source_role": brent.source_role,
    }
    assert should_warehouse_daily_candles("BRENT", brent.source, oil_ref) is True
    assert "quality_status" not in oil_ref
    wti = DAILY_MARKET_INSTRUMENTS["WTI"]
    assert should_warehouse_daily_candles("WTI", wti.source, {
        "provider_symbol": wti.provider_symbol,
        "instrument_type": wti.instrument_type,
        "source_role": wti.source_role,
    }) is True
    assert should_warehouse_daily_candles("BRENT", brent.source, {
        "provider_symbol": "BZ=F",
        "instrument_type": "futures_benchmark",
    }) is False
    assert should_warehouse_daily_candles("DXY", DAILY_MARKET_INSTRUMENTS["DXY"].source, oil_ref) is False
    assert should_warehouse_daily_candles("DXY", DAILY_MARKET_INSTRUMENTS["DXY"].source, {"quality_status": "accepted"}) is True
    assert should_warehouse_daily_candles("GC", DAILY_MARKET_INSTRUMENTS["GC"].source, {
        "provider_symbol": "GC=F",
        "instrument_type": "futures_continuous_proxy",
        "source_role": "market_primary",
    }) is False


def test_oil_archive_stamp_records_capture_time_without_quality_status(tmp_path: Path) -> None:
    from scripts.backfill_market_candles import collect_daily_candles

    payload = {
        "symbol": "BZ=F",
        "interval": "1d",
        "latest": [
            {"date": "2026-11-24", "open": 91.1, "high": 92.0, "low": 90.5, "close": 91.8, "volume": 1000},
        ],
    }
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "macro" / "yahoo_finance_bz_f" / "2026-11-26" / "BZ=F-081523123456-deadbeef.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")

    candles, _raw_path, source, source_ref = collect_daily_candles(
        storage_root=storage_root,
        asset="BRENT",
        input_json=str(input_json),
    )
    assert source == "yahoo_finance_bz_f"
    assert len(candles) == 1
    assert candles[0]["close"] == 91.8
    assert source_ref["retrieved_at"] == "2026-11-26T08:15:23.123456+00:00"
    assert source_ref["provider_timeframe"] == "1d"
    assert source_ref["quality_status"] == "accepted"
    assert source_ref["source_role"] == "oil_primary"


def test_backfill_brent_warehouses_benchmark_identity_without_quality_stamp(tmp_path: Path, capsys) -> None:
    payload = {
        "symbol": "BZ=F",
        "source": "openbb_yfinance",
        "retrieved_date": "2026-11-25",
        "interval": "1d",
        "latest": [
            {"date": "2026-11-24", "open": 91.1, "high": 92.0, "low": 90.5, "close": 91.8, "volume": 1000},
            {"date": "2026-11-25", "open": 91.8, "high": 92.4, "low": 91.2, "close": 91.9, "volume": 1100},
        ],
    }
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "fixtures" / "bz-f-1d.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")
    db_path = tmp_path / "market-candles.db"

    from scripts.backfill_market_candles import main
    import sys

    argv = sys.argv[:]
    try:
        sys.argv = [
            "backfill_market_candles.py",
            "--asset",
            "BRENT",
            "--database-url",
            f"sqlite:///{db_path}",
            "--storage-root",
            str(storage_root),
            "--input-json",
            str(input_json),
        ]
        main()
    finally:
        sys.argv = argv

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database.models.analysis import MarketCandle, ensure_analysis_tables

    engine = create_engine(f"sqlite:///{db_path}", echo=False)
    ensure_analysis_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    rows = session.query(MarketCandle).order_by(MarketCandle.open_time.asc()).all()
    assert len(rows) == 2
    assert rows[0].asset == "BRENT"
    assert rows[0].source == "yahoo_finance_bz_f"
    assert rows[0].source_ref["provider_symbol"] == "BZ=F"
    assert rows[0].source_ref["instrument_type"] == "futures_benchmark"
    assert rows[0].source_ref["source_role"] == "oil_primary"
    assert "quality_status" not in rows[0].source_ref
    assert rows[1].close == 91.9
    assert json.loads(capsys.readouterr().out)["warehouse"]["error_code"] == "DWH_SCHEMA_MISSING"


def test_backfill_market_candles_offline_import(tmp_path: Path) -> None:
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1746403200, 1746489600],
                "indicators": {
                    "quote": [{
                        "open": [3300.0, 3310.0],
                        "high": [3320.0, 3330.0],
                        "low": [3290.0, 3305.0],
                        "close": [3315.0, 3324.0],
                        "volume": [100, 120],
                    }],
                },
            }],
        },
    }
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "fixtures" / "gc-f-3mo-1d.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")
    db_path = tmp_path / "market-candles.db"

    from scripts.backfill_market_candles import main
    import sys

    argv = sys.argv[:]
    try:
        sys.argv = [
            "backfill_market_candles.py",
            "--database-url",
            f"sqlite:///{db_path}",
            "--storage-root",
            str(storage_root),
            "--input-json",
            str(input_json),
        ]
        main()
    finally:
        sys.argv = argv

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database.models.analysis import MarketCandle, ensure_analysis_tables

    engine = create_engine(f"sqlite:///{db_path}", echo=False)
    ensure_analysis_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    rows = session.query(MarketCandle).order_by(MarketCandle.open_time.asc()).all()
    assert len(rows) == 2
    assert rows[0].asset == "GC"
    assert rows[0].timeframe == "1d"
    assert rows[0].source_ref["provider_symbol"] == "GC=F"
    assert rows[0].source_ref["instrument_type"] == "futures_continuous_proxy"
    assert rows[1].close == 3324.0


def test_backfill_market_candles_dry_run_outputs_coverage_without_db_write(tmp_path: Path, capsys) -> None:
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1746403200, 1746489600, 1747008000],
                "indicators": {
                    "quote": [{
                        "open": [3300.0, 3310.0, 3320.0],
                        "high": [3320.0, 3330.0, 3340.0],
                        "low": [3290.0, 3305.0, 3315.0],
                        "close": [3315.0, 3324.0, 3333.0],
                        "volume": [100, 120, 130],
                    }],
                },
            }],
        },
    }
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "fixtures" / "gc-f-1y-1d.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")
    db_path = tmp_path / "market-candles.db"

    from scripts.backfill_market_candles import main
    import sys

    argv = sys.argv[:]
    try:
        sys.argv = [
            "backfill_market_candles.py",
            "--database-url",
            f"sqlite:///{db_path}",
            "--storage-root",
            str(storage_root),
            "--input-json",
            str(input_json),
            "--dry-run",
            "--range",
            "1y",
        ]
        main()
    finally:
        sys.argv = argv

    output = json.loads(capsys.readouterr().out)
    assert output["dry_run"] is True
    assert output["scanned"] == 3
    assert output["imported"] == 0
    assert output["first_time"] == datetime.fromtimestamp(1746403200, tz=UTC).isoformat()
    assert output["last_time"] == datetime.fromtimestamp(1747008000, tz=UTC).isoformat()
    assert output["gap_count"] == 1
    assert db_path.exists() is False


def test_backfill_market_candles_repair_gaps_dry_run_reads_existing_db_only(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "market-candles.db"
    database_url = f"sqlite:///{db_path}"

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database.models.analysis import MarketCandle, ensure_analysis_tables
    from database.queries.market import upsert_market_candle

    engine = create_engine(database_url, echo=False)
    ensure_analysis_tables(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    base_time = datetime(2026, 7, 1, 0, 0, tzinfo=UTC)
    with factory() as session:
        for minute in (0, 1, 10):
            upsert_market_candle(
                session,
                asset="XAUUSD",
                timeframe="1m",
                open_time=base_time.replace(minute=minute),
                open=3300.0 + minute,
                high=3301.0 + minute,
                low=3299.0 + minute,
                close=3300.5 + minute,
                source="twelvedata_xauusd_1m",
            )
        session.commit()

    from scripts.backfill_market_candles import main
    import sys

    argv = sys.argv[:]
    try:
        sys.argv = [
            "backfill_market_candles.py",
            "--asset",
            "XAUUSD",
            "--timeframe",
            "1m",
            "--database-url",
            database_url,
            "--dry-run",
            "--repair-gaps",
        ]
        main()
    finally:
        sys.argv = argv

    output = json.loads(capsys.readouterr().out)
    assert output["dry_run"] is True
    assert output["repair_gaps"] is True
    assert output["scanned"] == 0
    assert output["gap_count"] == 1
    assert output["max_gap_seconds"] == 540
    assert output["gap_ranges"] == [{
        "from": "2026-07-01T00:01:00+00:00",
        "to": "2026-07-01T00:10:00+00:00",
        "gap_seconds": 540,
    }]

    with factory() as session:
        assert session.query(MarketCandle).count() == 3


def test_target_minutes_derives_jin10_batches() -> None:
    assert _target_minutes_to_batches(1) == 1
    assert _target_minutes_to_batches(100) == 1
    assert _target_minutes_to_batches(101) == 2
    assert _target_minutes_to_batches(3000) == 30


def test_start_day_for_range_supports_daily_history_windows() -> None:
    end_day = datetime(2026, 7, 6, tzinfo=UTC).date()

    assert _start_day_for_range(end_day, "1y").isoformat() == "2025-07-06"
    assert _start_day_for_range(end_day, "2y").isoformat() == "2024-07-06"
    assert _start_day_for_range(end_day, "5d").isoformat() == "2026-07-01"
    assert _start_day_for_range(end_day, "ytd").isoformat() == "2026-01-01"


def test_summarize_candles_reports_gap_bounds() -> None:
    candles = [
        {"open_time": datetime(2026, 7, 1, 0, 0, tzinfo=UTC)},
        {"open_time": datetime(2026, 7, 1, 0, 1, tzinfo=UTC)},
        {"open_time": datetime(2026, 7, 1, 0, 10, tzinfo=UTC)},
    ]

    summary = summarize_candles(candles, timeframe="1m")

    assert summary["first_time"] == "2026-07-01T00:00:00+00:00"
    assert summary["last_time"] == "2026-07-01T00:10:00+00:00"
    assert summary["gap_count"] == 1
    assert summary["max_gap_seconds"] == 540


def test_parse_jin10_hourly_candles_aggregates_minute_rows() -> None:
    payload = {
        "data": {
            "code": "XAUUSD",
            "klines": [
                {"time": 1749002400, "open": "3360.0", "high": "3362.0", "low": "3359.0", "close": "3361.0", "volume": 10},
                {"time": 1749002460, "open": "3361.0", "high": "3364.0", "low": "3360.5", "close": "3363.0", "volume": 12},
                {"time": 1749006000, "open": "3363.0", "high": "3365.0", "low": "3362.0", "close": "3364.5", "volume": 8},
            ],
        },
    }

    candles = _parse_jin10_hourly_candles(payload)

    assert len(candles) == 2
    assert candles[0]["open"] == 3360.0
    assert candles[0]["high"] == 3364.0
    assert candles[0]["low"] == 3359.0
    assert candles[0]["close"] == 3363.0
    assert candles[0]["volume"] == 22.0


def test_parse_jin10_minute_candles_preserves_mcp_minute_rows() -> None:
    payload = {
        "data": {
            "code": "XAUUSD",
            "klines": [
                {"time": 1749002400, "open": "3360.0", "high": "3362.0", "low": "3359.0", "close": "3361.0", "volume": 10},
                {"time": 1749002460, "open": "3361.0", "high": "3364.0", "low": "3360.5", "close": "3363.0", "volume": 12},
            ],
        },
    }

    candles = _parse_jin10_minute_candles(payload)

    assert len(candles) == 2
    assert candles[0]["open_time"] == datetime.fromtimestamp(1749002400, tz=UTC)
    assert candles[0]["open"] == 3360.0
    assert candles[1]["open_time"] == datetime.fromtimestamp(1749002460, tz=UTC)
    assert candles[1]["close"] == 3363.0


def test_parse_jin10_hourly_candles_from_payloads_merges_batches_without_duplicates() -> None:
    payload_a = {
        "data": {
            "klines": [
                {"time": 1749002400, "open": "3360.0", "high": "3362.0", "low": "3359.0", "close": "3361.0", "volume": 10},
                {"time": 1749002460, "open": "3361.0", "high": "3364.0", "low": "3360.5", "close": "3363.0", "volume": 12},
            ]
        }
    }
    payload_b = {
        "data": {
            "klines": [
                {"time": 1749002460, "open": "3361.0", "high": "3364.0", "low": "3360.5", "close": "3363.0", "volume": 12},
                {"time": 1749006000, "open": "3363.0", "high": "3365.0", "low": "3362.0", "close": "3364.5", "volume": 8},
            ]
        }
    }

    candles = _parse_jin10_hourly_candles_from_payloads([payload_a, payload_b])

    assert len(candles) == 2
    assert candles[0]["open"] == 3360.0
    assert candles[0]["close"] == 3363.0
    assert candles[1]["close"] == 3364.5


def test_parse_jin10_minute_candles_from_payloads_merges_without_hourly_aggregation() -> None:
    payload_a = {
        "data": {
            "klines": [
                {"time": 1749002400, "open": "3360.0", "high": "3362.0", "low": "3359.0", "close": "3361.0", "volume": 10},
                {"time": 1749002460, "open": "3361.0", "high": "3364.0", "low": "3360.5", "close": "3363.0", "volume": 12},
            ]
        }
    }
    payload_b = {
        "data": {
            "klines": [
                {"time": 1749002460, "open": "3361.0", "high": "3364.0", "low": "3360.5", "close": "3363.0", "volume": 12},
                {"time": 1749002520, "open": "3363.0", "high": "3365.0", "low": "3362.0", "close": "3364.5", "volume": 8},
            ]
        }
    }

    candles = _parse_jin10_minute_candles_from_payloads([payload_a, payload_b])

    assert len(candles) == 3
    assert candles[0]["open_time"] == datetime.fromtimestamp(1749002400, tz=UTC)
    assert candles[1]["open_time"] == datetime.fromtimestamp(1749002460, tz=UTC)
    assert candles[2]["open_time"] == datetime.fromtimestamp(1749002520, tz=UTC)


def test_extract_jin10_kline_rows_supports_klines_list_data_shapes() -> None:
    payloads = [
        {"data": {"klines": [{"time": 1}, {"time": 2}]}},
        {"data": {"list": [{"time": 3}]}},
        {"data": {"data": [{"time": 4}]}},
    ]

    assert [row["time"] for row in _extract_jin10_kline_rows(payloads[0])] == [1, 2]
    assert [row["time"] for row in _extract_jin10_kline_rows(payloads[1])] == [3]
    assert [row["time"] for row in _extract_jin10_kline_rows(payloads[2])] == [4]


def test_parse_openbb_intraday_payload_preserves_full_hourly_history() -> None:
    payload = {
        "source": "openbb_yfinance",
        "interval": "60m",
        "latest": [
            {"date": "2026-03-01T00:00:00+00:00", "open": 2860.0, "high": 2865.0, "low": 2858.0, "close": 2862.0, "volume": 10},
            {"date": "2026-06-01T00:00:00+00:00", "open": 3340.0, "high": 3350.0, "low": 3335.0, "close": 3348.0, "volume": 18},
        ],
    }

    candles = _parse_openbb_intraday_payload(payload)

    assert len(candles) == 2
    assert candles[0]["open_time"] == datetime.fromisoformat("2026-03-01T00:00:00+00:00")
    assert candles[1]["close"] == 3348.0


def test_backfill_market_candles_rejects_jin10_1m_write_before_opening_database(tmp_path: Path) -> None:
    payload = {
        "data": {
            "code": "XAUUSD",
            "klines": [
                {"time": 1749002400, "open": "3360.0", "high": "3362.0", "low": "3359.0", "close": "3361.0", "volume": 10},
                {"time": 1749002460, "open": "3361.0", "high": "3364.0", "low": "3360.5", "close": "3363.0", "volume": 12},
            ],
        },
    }
    storage_root = tmp_path / "storage"
    input_json = storage_root / "raw" / "macro" / "jin10_mcp" / "2026-06-05" / "kline_XAUUSD-test.json"
    input_json.parent.mkdir(parents=True, exist_ok=True)
    input_json.write_text(json.dumps(payload), encoding="utf-8")
    db_path = tmp_path / "market-candles.db"

    from scripts.backfill_market_candles import main
    import sys

    argv = sys.argv[:]
    try:
        sys.argv = [
            "backfill_market_candles.py",
            "--asset",
            "XAUUSD",
            "--timeframe",
            "1m",
            "--database-url",
            f"sqlite:///{db_path}",
            "--storage-root",
            str(storage_root),
            "--input-json",
            str(input_json),
        ]
        with pytest.raises(SystemExit, match="jin10_numeric_source_forbidden"):
            main()
    finally:
        sys.argv = argv

    assert not db_path.exists()
    assert json.loads(input_json.read_text()) == payload
