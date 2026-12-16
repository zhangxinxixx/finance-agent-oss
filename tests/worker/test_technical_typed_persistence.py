from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from apps.features.technical.snapshot import build_technical_snapshot_from_candles
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.worker.technical_persistence import (
    build_technical_result_from_candles,
    load_closed_technical_candles,
    persist_and_publish_technical_result,
    persist_latest_technical_result,
    persist_technical_run_snapshot,
    persist_technical_result,
    publish_technical_result,
)
from apps.api.services.technical_service import TechnicalReadError, get_technical_latest
from apps.worker.runner import _persist_analysis_snapshot
from database.models.technical_results import (
    TechnicalPublication,
    TechnicalResult,
    ensure_technical_result_tables,
)
from database.models.warehouse import (
    AssetDimension,
    CandleFact,
    DateDimension,
    LoadBatch,
    SourceDimension,
    WarehouseBase,
)
from database.queries.technical_results import (
    TechnicalPublicationConflict,
    TechnicalResultConflict,
    read_technical_publication_document,
)


_CUTOFF = datetime(2026, 11, 2, 12, tzinfo=UTC)
_SOURCE = "canonical_xauusd_daily"


@pytest.fixture
def db() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    WarehouseBase.metadata.create_all(engine)
    ensure_technical_result_tables(engine)
    with Session(engine) as session:
        _seed_dimensions(session)
        yield session
    engine.dispose()


def _seed_dimensions(session: Session) -> None:
    session.add_all([
        SourceDimension(id=1, source_key=_SOURCE, source_type="market", name="synthetic DWD", url="https://example.invalid"),
        AssetDimension(id=1, code="XAUUSD"),
    ])
    session.flush()


def _rows(
    session: Session,
    *,
    count: int = 50,
    source: str = _SOURCE,
    asset: str = "XAUUSD",
    timeframe: str = "1d",
    quality_status: str = "accepted",
    available_at: datetime | None = None,
    provider_symbol: str | None = None,
    instrument_type: str | None = None,
):
    now = available_at or datetime(2026, 11, 1, 12, tzinfo=UTC)
    provider_symbol = provider_symbol or ("XAUUSD" if asset == "XAUUSD" else "GC=F")
    instrument_type = instrument_type or ("spot" if asset == "XAUUSD" else "futures_continuous_proxy")
    batch = LoadBatch(
        dataset="candles",
        source_cursor=f"synthetic-{source}-{count}",
        transform_version="test",
        status="success",
        audit_task_run_id="task-run",
        audit_task_step_id="technical",
    )
    session.add(batch)
    session.flush()
    result = []
    for index in range(count):
        opened = datetime(2026, 9, 12, tzinfo=UTC) + timedelta(days=index)
        date_key = int(opened.strftime("%Y%m%d"))
        if session.get(DateDimension, date_key) is None:
            session.add(DateDimension(
                date_key=date_key, date=opened.date(), year=opened.year,
                month=opened.month, day=opened.day, weekday=opened.weekday(),
            ))
            session.flush()
        record_id = f"{source}-{index}"
        digest = f"{index + 1 + (1000 if source != _SOURCE or asset != 'XAUUSD' else 0):064d}"
        fact = CandleFact(
            batch_id=batch.id,
            version_sha256=digest,
            source_record_id=record_id,
            asset_id=1,
            source_id=1,
            date_key=date_key,
            timeframe=timeframe,
            open_time=opened,
            open=100 + index,
            high=102 + index,
            low=99 + index,
            close=101 + index,
            retrieved_at=now,
            created_at=now,
            updated_at=now,
            provider="synthetic_dwd",
            provider_symbol=provider_symbol,
            provider_timeframe=timeframe,
            instrument_type=instrument_type,
            source_role="market_primary",
            source_url="https://example.invalid",
            source_reference="synthetic fixture",
            reference_status=quality_status,
            evidence_scope="test",
            source_tier="test",
            identity_guard="test",
            quality_status=quality_status,
        )
        session.add(fact)
        session.flush()
        result.append(SimpleNamespace(
            asset=asset,
            timeframe=timeframe,
            open_time=opened,
            open=100 + index,
            high=102 + index,
            low=99 + index,
            close=101 + index,
            source=source,
            source_ref={
                "provider_symbol": provider_symbol,
                "instrument_type": instrument_type,
                "quality_status": quality_status,
                "source_url": "https://example.invalid",
                "reference": "synthetic fixture",
                "retrieved_at": now,
            },
            raw_path="synthetic/technical/candles",
            retrieved_at=now,
            created_at=now,
            updated_at=now,
            warehouse_fact_id=fact.id,
            id=record_id,
            version_sha256=digest,
            batch_id=batch.id,
        ))
    return result


def test_real_builder_to_typed_store_publication_and_read(db: Session) -> None:
    _rows(db)
    selected = load_closed_technical_candles(db, analysis_cutoff=_CUTOFF, limit=100, source=_SOURCE)
    assert len(selected) == 50
    result, publication = persist_latest_technical_result(
        db,
        analysis_cutoff=_CUTOFF,
        trade_date="2026-10-31",
        run_id="task-run-technical-1",
    )
    db.commit()

    payload = read_technical_publication_document(db)
    assert publication.status == "ready"
    assert result.publishable is True
    assert payload is not None
    assert payload["status"] == "ready"
    assert payload["input_identity_status"] == "proven"
    assert payload["technical"]["ma20"] == 140.5
    assert payload["technical"]["ma50"] == 125.5
    assert payload["technical"]["rsi14"] == 100.0
    assert payload["technical"]["levels"]
    assert payload["inputs"][-1]["role"] == "current"
    assert payload["data_version"]["rule_version"] == "technical_snapshot.v1"
    service_payload = get_technical_latest(asset="XAUUSD", timeframe="1d", db=db)
    assert service_payload["result_id"] == result.result_id
    assert service_payload["publication_status"] == "ready"

    with pytest.raises(TechnicalReadError, match="unsupported_timeframe"):
        get_technical_latest(asset="XAUUSD", timeframe="5m", db=db)


def test_exact_scope_and_pit_gates_reject_wrong_asset_timeframe_source_or_future(db: Session) -> None:
    rows = _rows(db)
    with pytest.raises(ValueError, match="XAUUSD"):
        build_technical_result_from_candles(rows, analysis_cutoff=_CUTOFF, asset="GC")
    with pytest.raises(ValueError, match="timeframe"):
        build_technical_result_from_candles(rows, analysis_cutoff=_CUTOFF, timeframe="5m")
    with pytest.raises(ValueError, match="asset/timeframe scope"):
        build_technical_result_from_candles(_rows(db, asset="GC", source="gc_continuous"), analysis_cutoff=_CUTOFF)
    future = list(rows)
    future[-1].open_time = datetime(2026, 11, 2, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="future or incomplete"):
        build_technical_result_from_candles(future, analysis_cutoff=_CUTOFF)


def test_observe_source_is_readable_but_not_publishable_authority(db: Session) -> None:
    rows = _rows(db, quality_status="observe")
    result, publication = persist_and_publish_technical_result(
        db,
        candles=rows,
        analysis_cutoff=_CUTOFF,
        trade_date="2026-10-31",
        run_id="task-run-observe",
    )
    assert result.status == "ready"
    assert result.publishable is False
    assert publication.status == "ready"


def test_existing_runner_snapshot_seam_materializes_technical_result_and_api_read(
    db: Session,
    tmp_path,
    monkeypatch,
) -> None:
    _rows(db, available_at=datetime(2026, 10, 31, 12, tzinfo=UTC))
    import apps.runtime.source_controls as source_controls
    import apps.analysis.snapshots.research_previous as research_previous

    monkeypatch.setattr(source_controls, "jin10_disabled", lambda: True)
    monkeypatch.setattr(
        research_previous,
        "load_previous_research",
        lambda *_args, **_kwargs: {"status": "unavailable", "reason": "test"},
    )
    macro_state = SimpleNamespace(
        snapshot_dict=None,
        all_source_refs=[],
        warehouse_points=[],
        step_summaries={},
    )
    cme_state = SimpleNamespace(snapshot_dict=None)
    path, snapshot = _persist_analysis_snapshot(
        tmp_path,
        "runner-technical-1",
        macro_state,
        cme_state,
        analysis_context_date="2026-10-31",
        db_session=db,
        run_time=_CUTOFF,
    )
    assert path.exists()
    assert "technical_result" in snapshot["input_snapshot_ids"], macro_state.step_summaries
    result_id = snapshot["input_snapshot_ids"]["technical_result"]
    assert snapshot["technical_result_id"] == result_id
    db.commit()
    payload = read_technical_publication_document(db)
    assert payload is not None
    assert payload["publication_status"] == "ready"
    assert payload["result_id"] == result_id
    assert get_technical_latest(db=db)["result_id"] == result_id


def test_worker_missing_candles_emits_unavailable_and_api_does_not_fallback(db: Session) -> None:
    result, publication = persist_technical_run_snapshot(
        db,
        analysis_cutoff=_CUTOFF,
        trade_date="2026-10-31",
        run_id="worker-missing",
    )
    db.commit()
    assert result is None
    assert publication.status == "unavailable"
    payload = read_technical_publication_document(db)
    assert payload is not None
    assert payload["publication_status"] == "unavailable"
    with pytest.raises(TechnicalReadError, match="publication_unavailable"):
        get_technical_latest(db=db)


def test_worker_current_source_identity_failure_emits_failed_publication(db: Session) -> None:
    _rows(
        db,
        available_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        provider_symbol="GC=F",
        instrument_type="futures_continuous_proxy",
    )
    result, publication = persist_technical_run_snapshot(
        db,
        analysis_cutoff=_CUTOFF,
        trade_date="2026-10-31",
        run_id="worker-current-failed",
    )
    db.commit()
    assert result is None
    assert publication.status == "failed"
    with pytest.raises(TechnicalReadError, match="publication_failed"):
        get_technical_latest(db=db)


def test_replay_is_idempotent_but_new_rule_or_content_conflicts(db: Session) -> None:
    rows = _rows(db)
    first = persist_technical_result(db, candles=rows, analysis_cutoff=_CUTOFF, trade_date="2026-10-31")
    replay = persist_technical_result(db, candles=rows, analysis_cutoff=_CUTOFF, trade_date="2026-10-31")
    assert replay.result_id == first.result_id
    changed = build_technical_result_from_candles(rows, analysis_cutoff=_CUTOFF, trade_date="2026-10-31", rule_version="technical_snapshot.v2")
    new_rule = persist_technical_result(db, build=changed)
    assert new_rule.result_id != first.result_id
    bad = dict(changed.header)
    bad["result_id"] = first.result_id
    with pytest.raises(TechnicalResultConflict):
        persist_technical_result(db, build=type(changed)(header=bad, output={**changed.output, "ma20": 999}, inputs=changed.inputs, levels=changed.levels))


def test_result_and_publication_are_immutable_and_latest_failure_blocks_old_ready(db: Session) -> None:
    rows = _rows(db)
    result, _ = persist_and_publish_technical_result(db, candles=rows, analysis_cutoff=_CUTOFF, trade_date="2026-10-31", run_id="run-ready")
    db.commit()
    with pytest.raises(IntegrityError):
        db.execute(TechnicalResult.__table__.update().where(TechnicalResult.result_id == result.result_id).values(ma20=0))
    with pytest.raises(IntegrityError):
        db.execute(TechnicalPublication.__table__.delete().where(TechnicalPublication.result_id == result.result_id))
    publish_technical_result(
        db,
        result_id=None,  # type: ignore[arg-type]
        status="failed",
        trade_date=result.trade_date,
        run_id="run-failed",
        analysis_cutoff=_CUTOFF,
        reason="synthetic latest failure",
    )
    db.commit()
    latest = read_technical_publication_document(db)
    assert latest is not None
    assert latest["publication_status"] == "failed"
    assert "technical" not in latest
    with pytest.raises(TechnicalReadError, match="publication_failed"):
        get_technical_latest(db=db)


def test_late_old_ready_event_cannot_replace_newer_failed_attempt(db: Session) -> None:
    rows = _rows(db)
    first, _ = persist_and_publish_technical_result(
        db,
        candles=rows,
        analysis_cutoff=_CUTOFF,
        trade_date="2026-10-31",
        run_id="run-ready-old",
        requested_at=_CUTOFF - timedelta(hours=2),
    )
    publish_technical_result(
        db,
        result_id=None,  # type: ignore[arg-type]
        status="failed",
        trade_date=first.trade_date,
        run_id="run-failed-new",
        requested_at=_CUTOFF,
        analysis_cutoff=_CUTOFF,
        reason="newer failed attempt",
    )
    late_build = build_technical_result_from_candles(
        rows,
        analysis_cutoff=_CUTOFF,
        trade_date="2026-10-31",
        rule_version="technical_snapshot.late-replay",
    )
    late = persist_technical_result(db, build=late_build)
    publish_technical_result(
        db,
        result_id=late.result_id,
        trade_date=late.trade_date,
        run_id="run-ready-late",
        requested_at=_CUTOFF - timedelta(hours=1),
        analysis_cutoff=_CUTOFF,
    )
    db.commit()
    latest = read_technical_publication_document(db)
    assert latest is not None
    assert latest["publication_status"] == "failed"


def test_failed_ready_publication_requires_exact_result(db: Session) -> None:
    rows = _rows(db)
    result = persist_technical_result(db, candles=rows, analysis_cutoff=_CUTOFF, trade_date="2026-10-31")
    with pytest.raises(TechnicalPublicationConflict):
        publish_technical_result(
            db,
            result_id=result.result_id,
            asset="GC",
            trade_date=result.trade_date,
            run_id="run-not-publishable",
            analysis_cutoff=_CUTOFF,
        )


def test_research_publication_requires_exact_parent_identity(db: Session) -> None:
    rows = _rows(db)
    build = build_technical_result_from_candles(
        rows,
        analysis_cutoff=_CUTOFF,
        trade_date="2026-10-31",
        research_snapshot_id="snapshot-exact",
        research_report_id="report-exact",
    )
    result = persist_technical_result(db, build=build)
    with pytest.raises(TechnicalPublicationConflict):
        publish_technical_result(
            db,
            result_id=result.result_id,
            channel="research",
            trade_date=result.trade_date,
            run_id="research-run",
            analysis_cutoff=_CUTOFF,
            research_snapshot_id="snapshot-other",
            research_report_id="report-exact",
        )
    event = publish_technical_result(
        db,
        result_id=result.result_id,
        channel="research",
        trade_date=result.trade_date,
        run_id="research-run",
        analysis_cutoff=_CUTOFF,
        research_snapshot_id="snapshot-exact",
        research_report_id="report-exact",
    )
    assert event.status == "ready"


@pytest.mark.parametrize("open_time", ["2026-11-03T99:00:00Z", "2026-11-03-not-a-time"])
def test_technical_builder_rejects_invalid_timestamp_with_valid_date_prefix(open_time):
    with pytest.raises(ValueError, match="open_time must have an ISO date"):
        build_technical_snapshot_from_candles([
            {"open_time": open_time, "open": 100, "high": 102, "low": 99, "close": 101},
        ])


@pytest.mark.parametrize("open_time", ["2026-11-03", "2026-11-03T00:00:00Z", datetime(2026, 11, 3, tzinfo=UTC)])
def test_technical_builder_preserves_valid_candle_date(open_time):
    result = build_technical_snapshot_from_candles([
        {"open_time": open_time, "open": 100, "high": 102, "low": 99, "close": 101},
    ])
    assert result["observation_date"] == "2026-11-03"
    assert result["current_open_time"] == open_time
