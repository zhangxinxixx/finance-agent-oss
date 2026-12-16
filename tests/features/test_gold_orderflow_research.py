from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from math import log
from statistics import correlation
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from apps.features.market.gold_orderflow_research import (
    MINUTE, WINDOW, lag_correlations, oi_changes, reference_returns, settled_funding, volume_deltas,
)
from database.models.gold_perp import GoldPerpBase, GoldPerpFunding, GoldPerpKline, GoldPerpOI
from database.models.warehouse import AssetDimension, CandleFact, SourceDimension, WarehouseBase
from scripts.analyze_gold_orderflow import main, read_only_session


T = datetime(2026, 7, 22, tzinfo=UTC)


def test_delta_requires_all_minutes_and_keeps_zero_volume_distinct_from_missing():
    rows = [(T + i * MINUTE, 10, 8) for i in range(45) if i != 15]
    rows = [(t, 0, 0) if t >= T + 2 * WINDOW else (t, v, b) for t, v, b in reversed(rows)]
    delta, fraction = volume_deltas(rows)
    assert delta == {T + WINDOW: 90, T + 3 * WINDOW: 0}
    assert fraction == {T + WINDOW: 0.6}
    with pytest.raises(ValueError, match="duplicate"):
        volume_deltas(rows + [rows[-1]])
    with pytest.raises(ValueError, match="volume"):
        volume_deltas([(T + i * MINUTE, 10, 11) for i in range(15)])


def test_reference_return_uses_first_open_last_close_and_all_components():
    rows = [(T + i * MINUTE, 100 + i, 101 + i) for i in (0, 5, 10, 15, 25, 30, 35, 40)]
    assert reference_returns(rows, 5) == {
        T + WINDOW: log(111 / 100), T + 3 * WINDOW: log(141 / 130),
    }
    with pytest.raises(ValueError, match="grid"):
        reference_returns([(T + 4 * MINUTE, 100, 110)], 5)
    with pytest.raises(ValueError, match="time zone"):
        reference_returns([(T.replace(tzinfo=None), 100, 110)], 15)


def test_oi_changes_require_observed_endpoints_and_funding_is_never_backdated_or_carried():
    assert oi_changes([(T + i * MINUTE, 100 + i) for i in (0, 5, 15, 45)]) == {T + WINDOW: 15}
    assert settled_funding([(T + WINDOW, 0.01), (T + WINDOW + timedelta(milliseconds=1), -0.02)]) == {
        T + WINDOW: 0.01, T + 2 * WINDOW: -0.02,
    }


def test_lag_direction_pairs_by_elapsed_time_across_gaps_and_reports_coverage():
    values = {T + i * WINDOW: v for i, v in enumerate((1, 3, 2, 8, 4, 7))}
    returns = {t + WINDOW: 2 * v for t, v in values.items()}
    del returns[T + 3 * WINDOW]
    returns[T + timedelta(days=3)] = 1000
    by_lag = {r["lag_minutes"]: r for r in lag_correlations(values, returns, min_pairs=3)}
    assert by_lag[15]["pearson_r"] == pytest.approx(1)
    assert by_lag[15]["pairs"] == 5
    assert by_lag[15]["last_feature_end_utc"] == (T + 5 * WINDOW).isoformat()
    assert by_lag[-15]["pairs"] == 3
    assert by_lag[-60]["unavailable_reason"] == "insufficient_pairs"
    same = lag_correlations(values, dict.fromkeys(values, 1), min_pairs=3)
    assert next(row for row in same if row["lag_minutes"] == 0)["unavailable_reason"] == "constant_series"
    empty = lag_correlations({}, returns)
    assert all(row["pairs"] == 0 and row["pearson_r"] is None for row in empty)


def test_lag_uses_utc_elapsed_time_across_new_york_autumn_clock_change():
    # 01:45 EDT + 15 real minutes is 01:00 EST.
    t = datetime(2026, 11, 1, 5, 45, tzinfo=UTC)
    feature = {t.astimezone(ZoneInfo("America/New_York")): 1}
    rows = lag_correlations(feature, {t + WINDOW: 2})
    assert next(row for row in rows if row["lag_minutes"] == 15)["pairs"] == 1


def test_cli_reads_independent_databases_respects_revisions_identity_and_endpoints(tmp_path, monkeypatch, capsys):
    orderflow = create_engine(f"sqlite:///{tmp_path / 'orderflow.db'}")
    reference = create_engine(f"sqlite:///{tmp_path / 'reference.db'}")
    GoldPerpBase.metadata.create_all(orderflow)
    WarehouseBase.metadata.create_all(reference)
    end = T + 4 * WINDOW
    cutoff = end + WINDOW
    receipt = dict(
        exchange="binance", symbol="XAUUSDT", retrieved_at=end, source_url="https://data.binance.vision/archive.zip",
        raw_path="fixture.zip", run_id="fixture", capture_mode="archive",
    )
    candle = dict(open=100, high=100, low=100, close=100, volume=10, quote_volume=1000,
                  taker_buy_quote_volume=100, trade_count=2)
    with Session(orderflow) as s, s.begin():
        for i in range(60):
            s.add(GoldPerpKline(fact_id=f"k{i}", event_time=T + i * MINUTE,
                                taker_buy_volume=i // 15 + 2, **candle, **receipt))
        for label, received, buys in (("revision", end + MINUTE, 9), ("late_revision", cutoff + MINUTE, 0)):
            s.add(GoldPerpKline(fact_id=label, event_time=T, taker_buy_volume=buys, **candle,
                                **dict(receipt, retrieved_at=received)))
        for i in (0, 15, 45, 60):
            s.add(GoldPerpOI(fact_id=f"o{i}", event_time=T + i * MINUTE, interval="5m",
                             open_interest=100 + i, **receipt))
        s.add(GoldPerpOI(fact_id="live", event_time=T + 2 * WINDOW, interval="instant",
                         open_interest=300, **receipt))
        for label, event in (("start", T), ("end", end)):
            s.add(GoldPerpFunding(fact_id=label, event_time=event, funding_rate=0.0001, **receipt))
    with Session(reference) as s, s.begin():
        s.add(AssetDimension(id=1, code="XAUUSD"))
        s.add(SourceDimension(id=1, source_key="twelvedata_xauusd_15m"))
        for i in range(4):
            event = T + i * WINDOW
            s.add(CandleFact(
                asset_id=1, source_id=1, date_key=20260722, timeframe="15m", open_time=event,
                open=100, high=105, low=100, close=101 + i, version_sha256=f"v{i}", source_record_id=f"s{i}",
                batch_id=1, retrieved_at=event + WINDOW, provider_symbol="GC=F" if i == 2 else "XAU/USD",
                provider_timeframe="15min", instrument_type="composite_otc_spot_proxy", source_role="fallback",
                quality_status="accepted_fallback",
            ))
    monkeypatch.setenv("ORDERFLOW_DB_URL", str(orderflow.url))
    monkeypatch.setenv("REFERENCE_DB_URL", str(reference.url))
    assert main(["--start", T.isoformat(), "--end", end.isoformat(), "--as-of", cutoff.isoformat(),
                 "--min-pairs", "3"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["inputs"]["1m_klines"]["event_coverage"]["count"] == 60
    assert report["inputs"]["1m_klines"]["source_hosts"] == ["data.binance.vision"]
    assert report["feature_ends"]["delta_fraction"]["count"] == 4
    assert report["feature_ends"]["oi_change_base"]["count"] == 2
    assert report["feature_ends"]["settled_funding_fraction"]["count"] == 1
    assert report["feature_ends"]["settled_funding_fraction"]["first_utc"] == end.isoformat()
    xau = report["references"]["XAUUSD"]
    assert xau["candidate_candles"] == 4 and xau["eligible_opens"]["count"] == 3
    result = next(r for r in xau["correlations"]["delta_base"] if r["lag_minutes"] == 0)
    assert result["pairs"] == 3
    # Eligible XAU bars are 0, 1 and 3; the first window incorporates one corrected buy quantity.
    assert result["pearson_r"] == pytest.approx(correlation([-76, -60, 0], [log(1.01), log(1.02), log(1.04)]))
    assert report["references"]["GC"]["return_ends"]["count"] == 0
    assert report["references"]["GC"]["unavailable_reason"]


def test_sqlite_reader_cannot_create_or_modify_a_database(tmp_path):
    missing = tmp_path / "missing.db"
    with pytest.raises(ValueError, match="read failed"):
        with read_only_session(f"sqlite:///{missing}", "orderflow"):
            pass
    assert not missing.exists()
    existing = tmp_path / "existing.db"
    with create_engine(f"sqlite:///{existing}").begin() as c:
        c.execute(text("CREATE TABLE sample(x int)"))
    with pytest.raises(ValueError, match="read failed"):
        with read_only_session(f"sqlite:///{existing}", "reference") as session:
            session.execute(text("INSERT INTO sample VALUES (1)"))
