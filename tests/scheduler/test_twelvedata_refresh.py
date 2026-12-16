from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.collectors.twelvedata import TwelveDataCandle, TwelveDataFetchResult
from apps.scheduler import twelvedata_refresh as scheduler
from database.models.analysis import DataSourceStatus, MarketCandle, ensure_analysis_tables
from database.queries.data_source_status import upsert_data_source_status
from database.queries.market import upsert_market_candle


def _factory():
    engine = create_engine("sqlite:///:memory:", echo=False)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        ensure_analysis_tables(session)
    return factory


def test_refresh_twelvedata_persists_closed_bars_and_records_fallback(monkeypatch, tmp_path):
    factory = _factory()
    with factory() as session:
        upsert_market_candle(
            session,
            asset="XAUUSD",
            timeframe="5m",
            open_time=datetime(2026, 7, 16, 12, 0, tzinfo=UTC),
            open=4200.0,
            high=4202.0,
            low=4199.0,
            close=4201.0,
            source="canonical_xauusd_5m",
        )
        session.commit()

    result = TwelveDataFetchResult(
        symbol="XAU/USD",
        provider_interval="5min",
        timeframe="5m",
        candles=(
            TwelveDataCandle(datetime(2026, 7, 16, 11, 55, tzinfo=UTC), 4198.0, 4200.0, 4197.0, 4199.0),
            TwelveDataCandle(datetime(2026, 7, 16, 12, 0, tzinfo=UTC), 4200.1, 4202.1, 4199.1, 4201.1),
            TwelveDataCandle(datetime(2026, 7, 16, 12, 5, tzinfo=UTC), 4201.1, 4203.0, 4200.0, 4202.0),
        ),
        retrieved_at=datetime(2026, 7, 16, 12, 6, 30, tzinfo=UTC),
        raw_path="raw/market/twelvedata/2026-07-16/XAU-USD-5min.json",
        http_status=200,
        credits_used=1,
        credits_left=799,
    )

    class FakeClient:
        def __init__(self, *, storage_root):
            assert storage_root == tmp_path

        def fetch_time_series(self, *, interval: str, outputsize: int):
            assert interval == "5min"
            assert outputsize == 10
            return result

    monkeypatch.setattr(scheduler, "SessionLocal", factory)
    monkeypatch.setattr(scheduler, "TwelveDataClient", FakeClient)

    summary = scheduler.refresh_twelvedata_xauusd(
        "5min",
        now=datetime(2026, 7, 16, 12, 6, 30, tzinfo=UTC),
        storage_root=tmp_path,
    )

    assert summary["status"] == "ok"
    assert "structure_research" not in summary
    assert summary["persisted"] == 2
    assert summary["fallback_count"] == 1
    assert summary["comparison"]["sample_count"] == 1
    assert (tmp_path / summary["diagnostics_path"]).exists()

    with factory() as session:
        rows = (
            session.query(MarketCandle)
            .filter_by(source="twelvedata_xauusd_5m")
            .order_by(MarketCandle.open_time.asc())
            .all()
        )
        status = session.query(DataSourceStatus).filter_by(source_key="twelvedata_xauusd").one()

    assert len(rows) == 2
    assert rows[0].source_ref["source_role"] == "fallback"
    assert rows[0].source_ref["quality_status"] == "accepted_fallback"
    assert rows[1].source_ref["source_role"] == "validation"
    assert rows[1].source_ref["quality_status"] == "accepted_validation"
    assert rows[1].volume is None
    assert status.status == "ok"
    assert status.source_metadata["normal_scheduled_requests_per_day"] == 414
    assert status.source_metadata["credit_headers_scope"] == "minute"
    assert status.source_metadata["intervals"]["5m"]["credits_left"] == 799


def test_refresh_twelvedata_skips_request_after_minute_quota_exhaustion(monkeypatch, tmp_path):
    factory = _factory()
    with factory() as session:
        upsert_data_source_status(
            session,
            {
                "source_key": "twelvedata_xauusd",
                "source_name": "Twelve Data XAU/USD",
                "source_metadata": {
                    "intervals": {
                        "5m": {
                            "credits_left": 0,
                            "retrieved_at": "2026-07-16T12:16:05+00:00",
                        }
                    }
                },
            },
        )
        session.commit()
        assert scheduler._minute_quota_exhausted(
            session,
            datetime(2026, 7, 16, 12, 17, tzinfo=UTC),
        ) is False

    class UnexpectedClient:
        def __init__(self, **kwargs):
            raise AssertionError("provider request must be skipped")

    monkeypatch.setattr(scheduler, "SessionLocal", factory)
    monkeypatch.setattr(scheduler, "TwelveDataClient", UnexpectedClient)

    summary = scheduler.refresh_twelvedata_xauusd(
        "15min",
        now=datetime(2026, 7, 16, 12, 16, 30, tzinfo=UTC),
        storage_root=tmp_path,
    )

    assert summary["status"] == "minute_quota_exhausted"
    assert summary["persisted"] == 0


def test_dispatcher_runs_due_intervals_sequentially(monkeypatch, tmp_path):
    factory = _factory()
    calls: list[str] = []

    def fake_refresh(interval, **kwargs):
        calls.append(interval)
        return {"status": "ok", "interval": interval, "credits_left": 10 - len(calls)}

    monkeypatch.setattr(scheduler, "refresh_twelvedata_xauusd", fake_refresh)
    monkeypatch.setattr(scheduler, "SessionLocal", factory)

    summary = scheduler.refresh_due_twelvedata_xauusd(
        now=datetime(2026, 7, 16, 5, 1, 30, tzinfo=UTC),
        storage_root=tmp_path,
    )

    assert summary["status"] == "ok"
    assert calls == ["5min", "15min", "1h", "4h"]
    assert summary["executed_intervals"] == calls


def test_dispatcher_stops_remaining_due_intervals_when_minute_quota_is_exhausted(monkeypatch):
    factory = _factory()
    calls: list[str] = []

    def fake_refresh(interval, **kwargs):
        calls.append(interval)
        return {
            "status": "ok",
            "interval": interval,
            "credits_left": 0 if interval == "15min" else 5,
        }

    monkeypatch.setattr(scheduler, "refresh_twelvedata_xauusd", fake_refresh)
    monkeypatch.setattr(scheduler, "SessionLocal", factory)

    summary = scheduler.refresh_due_twelvedata_xauusd(
        now=datetime(2026, 7, 16, 5, 1, 30, tzinfo=UTC),
    )

    assert calls == ["5min", "15min"]
    assert summary["status"] == "partial"
    assert summary["stopped_reason"] == "minute_quota_exhausted"


def test_dispatcher_skips_requests_when_process_lock_is_busy(monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "refresh_twelvedata_xauusd",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("request must not run")),
    )
    assert scheduler._TWELVE_DATA_DISPATCH_PROCESS_LOCK.acquire(blocking=False) is True
    try:
        summary = scheduler.refresh_due_twelvedata_xauusd(
            now=datetime(2026, 7, 16, 5, 1, 30, tzinfo=UTC),
        )
    finally:
        scheduler._TWELVE_DATA_DISPATCH_PROCESS_LOCK.release()

    assert summary["status"] == "dispatch_busy"
    assert summary["executed_intervals"] == []


@pytest.mark.parametrize("clock", [
    "2026-10-23T21:01:30+00:00",  # Friday New York close
    "2026-10-24T12:01:30+00:00",  # Saturday
    "2026-10-25T21:56:30+00:00",  # Sunday before reopening
    "2026-10-26T21:01:30+00:00",  # Daily maintenance
])
def test_closed_session_skips_database_lock_and_provider(monkeypatch, clock):
    def unexpected(*args, **kwargs):
        raise AssertionError("closed sessions must not touch DB, lock, or provider")

    monkeypatch.setattr(scheduler, "SessionLocal", unexpected)
    monkeypatch.setattr(scheduler, "_twelvedata_dispatch_lock", unexpected)
    monkeypatch.setattr(scheduler, "refresh_twelvedata_xauusd", unexpected)
    summary = scheduler.refresh_due_twelvedata_xauusd(now=datetime.fromisoformat(clock))
    assert summary["status"] == "market_closed"
    assert summary["request_count"] == 0
    assert summary["executed_intervals"] == []


def test_explicit_catch_up_fetches_all_intervals_once_outside_session(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "SessionLocal", _factory())

    def refresh(interval, **kwargs):
        calls.append((interval, kwargs["outputsize"]))
        return {"status": "ok", "interval": interval, "credits_left": 10}

    monkeypatch.setattr(scheduler, "refresh_twelvedata_xauusd", refresh)
    summary = scheduler.refresh_due_twelvedata_xauusd(
        now=datetime(2026, 10, 25, 5, 34, tzinfo=UTC), catch_up=True, outputsize=200,
    )
    assert summary["status"] == "ok"
    assert calls == [(interval, 200) for interval in scheduler.TWELVE_DATA_DISPATCH_ORDER]


def test_dispatcher_exposes_collection_failure(monkeypatch):
    monkeypatch.setattr(scheduler, "SessionLocal", _factory())
    monkeypatch.setattr(scheduler, "refresh_twelvedata_xauusd", lambda interval, **kwargs: {
        "interval": interval, "status": "error",
    })
    summary = scheduler.refresh_due_twelvedata_xauusd(now=datetime(2026, 10, 26, 12, 6, 30, tzinfo=UTC))
    assert summary["status"] == "partial"


def _closed_15m_client(storage_root):
    result = TwelveDataFetchResult(
        symbol="XAU/USD",
        provider_interval="15min",
        timeframe="15m",
        candles=(
            TwelveDataCandle(datetime(2026, 7, 16, 12, 0, tzinfo=UTC), 3300.0, 3302.0, 3299.0, 3301.0),
            TwelveDataCandle(datetime(2026, 7, 16, 12, 15, tzinfo=UTC), 3301.0, 3303.0, 3300.0, 3302.0),
        ),
        retrieved_at=datetime(2026, 7, 16, 12, 20, tzinfo=UTC),
        raw_path="raw/market/twelvedata/2026-07-16/XAU-USD-15min.json",
        http_status=200,
        credits_used=1,
        credits_left=790,
    )

    class FakeClient:
        def __init__(self, *, storage_root):
            assert storage_root

        def fetch_time_series(self, *, interval: str, outputsize: int):
            assert interval == "15min"
            assert outputsize == 10
            return result

    return FakeClient


def test_15m_refresh_records_structure_without_constructing_a_gateway(monkeypatch, tmp_path):
    factory = _factory()
    from database.models.warehouse import WarehouseBase

    WarehouseBase.metadata.create_all(factory.kw["bind"])
    monkeypatch.setattr(scheduler, "SessionLocal", factory)
    monkeypatch.setattr(scheduler, "TwelveDataClient", _closed_15m_client(tmp_path))

    def forbid_gateway():
        raise AssertionError("gateway")

    monkeypatch.setattr("apps.llm.gateway.LLMGateway.from_env", forbid_gateway)
    summary = scheduler.refresh_twelvedata_xauusd(
        "15min",
        now=datetime(2026, 7, 16, 12, 20, tzinfo=UTC),
        storage_root=tmp_path,
    )

    assert summary["status"] == "ok"
    assert summary["persisted"] == 1
    assert summary["structure_research"]["status"] == "ok"
    assert summary["structure_research"]["entry_permission"] is False
    assert summary["structure_research"]["interpreted"] == 0
    assert summary["structure_research"]["formal_qualification"] == "not_granted"
    with factory() as session:
        from database.models.xauusd_structure import XauusdStructureHead

        head = session.get(XauusdStructureHead, "twelvedata_xauusd")
        status = session.query(DataSourceStatus).filter_by(source_key="twelvedata_xauusd").one()
    assert head is not None
    assert head.entry_permission is False
    assert status.status == "ok"


def test_structure_scan_failure_does_not_change_the_candle_refresh(monkeypatch, tmp_path):
    factory = _factory()
    monkeypatch.setattr(scheduler, "SessionLocal", factory)
    monkeypatch.setattr(scheduler, "TwelveDataClient", _closed_15m_client(tmp_path))

    def explode(**kwargs):
        raise RuntimeError("scan broke")

    monkeypatch.setattr(
        "apps.analysis.strategy.xauusd_structure_job.record_ingested_structure",
        explode,
    )
    summary = scheduler.refresh_twelvedata_xauusd(
        "15min",
        now=datetime(2026, 7, 16, 12, 20, tzinfo=UTC),
        storage_root=tmp_path,
    )

    assert summary["status"] == "ok"
    assert summary["persisted"] == 1
    assert summary["structure_research"]["status"] == "failed"
    assert summary["structure_research"]["reason"] == "structure_scan_failed"
    assert summary["structure_research"]["entry_permission"] is False
    with factory() as session:
        rows = session.query(MarketCandle).filter_by(source="twelvedata_xauusd_15m").all()
        status = session.query(DataSourceStatus).filter_by(source_key="twelvedata_xauusd").one()
    assert len(rows) == 1
    assert status.status == "ok"


def test_structure_dispatch_failure_preserves_accepted_ids(monkeypatch):
    from apps.analysis.strategy import xauusd_structure_job
    from apps.worker import xauusd_structure_worker

    monkeypatch.setattr(xauusd_structure_job, "record_ingested_structure", lambda **kw: {"status": "ok"})
    monkeypatch.setattr(xauusd_structure_job, "queue_new_interpretations", lambda *args: ["queued"])

    def fail_dispatch(ids):
        assert ids == ["queued"]
        raise OSError("cannot start process")

    monkeypatch.setattr(xauusd_structure_worker, "dispatch_structure_jobs", fail_dispatch)
    result = scheduler._record_structure_after_commit(source="test", open_times=[])
    assert result == {"status": "ok", "queued_interpretations": ["queued"], "dispatch_error": "OSError"}


def test_structure_after_commit_recovers_and_dispatches_stale_job_without_new_enqueue(monkeypatch):
    from datetime import timedelta
    from apps.analysis.strategy import xauusd_structure_job
    from apps.worker import xauusd_structure_worker
    from database.models.xauusd_structure import XauusdStructureJob

    factory = _factory()
    monkeypatch.setattr(scheduler, "SessionLocal", factory)
    with factory() as session, session.begin():
        stale_job = XauusdStructureJob(
            id="stale-job-1",
            schema_version="xauusd_structure_job.v1",
            source_family="twelvedata_xauusd",
            kind="interpret",
            status="running",
            interpret=True,
            started_at=datetime.now(UTC) - timedelta(hours=1),
        )
        session.add(stale_job)

    dispatched: list[object] = []
    monkeypatch.setattr(xauusd_structure_job, "record_ingested_structure", lambda **kw: {"status": "ok"})
    monkeypatch.setattr(xauusd_structure_job, "queue_new_interpretations", lambda *args: [])
    monkeypatch.setattr(xauusd_structure_worker, "dispatch_structure_jobs", lambda ids=None: dispatched.append(ids) or True)

    result = scheduler._record_structure_after_commit(source="twelvedata_xauusd_15m", open_times=[])
    assert result == {"status": "ok", "queued_interpretations": []}
    assert dispatched == [None]
    with factory() as session:
        refreshed = session.get(XauusdStructureJob, "stale-job-1")
        assert refreshed is not None
        assert refreshed.status == "accepted"
        assert refreshed.started_at is None
