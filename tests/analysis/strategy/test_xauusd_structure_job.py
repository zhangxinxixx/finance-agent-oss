"""Stored structure scans stay idempotent and do not call a model unless asked."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from apps.analysis.strategy.xauusd_structure_context import capture_context
from apps.analysis.strategy.xauusd_structure_job import record_ingested_structure
from database.models.analysis import MarketCandle, ensure_analysis_tables
from database.models.warehouse import AssetDimension, CandleFact, DateDimension, LoadBatch, SourceDimension, WarehouseBase
from database.models.xauusd_structure import XauusdStructureEvent, XauusdStructureJob, XauusdStructureResearch
from tests.analysis.strategy.test_xauusd_structure import _apply, _grid

AS_OF = datetime(2026, 11, 27, 2, 0, tzinfo=UTC)
BREAK_OPEN = datetime(2026, 11, 27, 1, 15, tzinfo=UTC)
FAMILY = "twelvedata_xauusd"


def _factory(path=None):
    if path is None:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    else:
        engine = create_engine(
            f"sqlite:///{path}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
    WarehouseBase.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        ensure_analysis_tables(session)
        session.commit()
    return factory


def _acceptance_bars():
    start = datetime(2026, 11, 26, 20, 0, tzinfo=UTC)
    step = timedelta(minutes=15)
    bars = _grid(start, step, 23, 3500)
    _apply(bars, start, step, [
        (datetime(2026, 11, 26, 20, 30, tzinfo=UTC), 3520, 3498, 3508),
        (datetime(2026, 11, 26, 21, 15, tzinfo=UTC), 3524, 3510, 3522),
        (datetime(2026, 11, 26, 23, 45, tzinfo=UTC), 3566, 3558, 3562),
        (datetime(2026, 11, 27, 0, 0, tzinfo=UTC), 3568, 3560, 3564),
        (datetime(2026, 11, 27, 0, 15, tzinfo=UTC), 3574.11, 3564, 3570),
        (datetime(2026, 11, 27, 0, 30, tzinfo=UTC), 3570, 3562, 3566),
        (datetime(2026, 11, 27, 0, 45, tzinfo=UTC), 3568, 3560, 3564),
        (datetime(2026, 11, 27, 1, 0, tzinfo=UTC), 3572, 3566, 3570),
        (datetime(2026, 11, 27, 1, 15, tzinfo=UTC), 3578, 3571, 3576.48),
        (datetime(2026, 11, 27, 1, 30, tzinfo=UTC), 3576, 3571, 3572.34),
    ])
    hour_start = datetime(2026, 11, 26, 18, 0, tzinfo=UTC)
    hourly = _grid(hour_start, timedelta(hours=1), 8, 3560)
    _apply(hourly, hour_start, timedelta(hours=1), [
        (datetime(2026, 11, 26, 20, 0, tzinfo=UTC), 3570, 3554, 3564),
        (datetime(2026, 11, 26, 21, 0, tzinfo=UTC), 3578, 3560, 3572),
        (datetime(2026, 11, 26, 22, 0, tzinfo=UTC), 3585.51, 3568, 3576),
        (datetime(2026, 11, 26, 23, 0, tzinfo=UTC), 3580, 3566, 3574),
        (datetime(2026, 11, 27, 0, 0, tzinfo=UTC), 3578, 3564, 3580),
        (datetime(2026, 11, 27, 1, 0, tzinfo=UTC), 3594, 3576, 3591.46),
    ])
    return bars, hourly


def _insert(factory, bars, timeframe, source, created_at, **overrides):
    twelvedata = str(source).startswith("twelvedata")
    role = overrides.get("source_role", "validation" if twelvedata else "market_primary")
    quality = overrides.get("quality_status", "accepted_validation" if twelvedata else "accepted")
    with factory() as session:
        asset = session.scalar(select(AssetDimension).where(AssetDimension.code == overrides.get("asset", "XAUUSD")))
        if asset is None:
            asset = AssetDimension(code=overrides.get("asset", "XAUUSD"))
            session.add(asset)
            session.flush()
        source_row = session.scalar(select(SourceDimension).where(SourceDimension.source_key == source))
        if source_row is None:
            source_row = SourceDimension(source_key=source)
            session.add(source_row)
            session.flush()
        batch = LoadBatch(
            dataset="candles",
            source_cursor=f"{source}-{created_at.isoformat()}-{uuid4().hex}",
            load_time=created_at,
            transform_version="test",
            processed=len(bars),
            inserted=len(bars),
            skipped=0,
            rejected=0,
            status="loaded",
            audit_task_run_id=str(uuid4()),
            audit_task_step_id=str(uuid4()),
        )
        session.add(batch)
        session.flush()
        for bar in bars:
            day = bar["open_time"].date()
            key = int(day.strftime("%Y%m%d"))
            if session.get(DateDimension, key) is None:
                session.add(DateDimension(
                    date_key=key, date=day, year=day.year, month=day.month, day=day.day, weekday=day.weekday(),
                ))
                session.flush()
            identity = json.dumps({
                "source": source,
                "timeframe": timeframe,
                "open_time": bar["open_time"].isoformat(),
                "open": bar["open"],
                "high": bar["high"],
                "low": bar["low"],
                "close": bar["close"],
                "available_at": created_at.isoformat(),
                "quality": quality,
                "role": role,
            }, sort_keys=True)
            session.add(CandleFact(
                batch_id=batch.id,
                version_sha256=sha256(identity.encode()).hexdigest(),
                source_record_id=f"{source}-{timeframe}-{bar['open_time'].isoformat()}-{sha256(identity.encode()).hexdigest()[:12]}",
                asset_id=asset.id,
                source_id=source_row.id,
                date_key=key,
                timeframe=timeframe,
                open_time=bar["open_time"],
                open=bar["open"],
                high=bar["high"],
                low=bar["low"],
                close=bar["close"],
                retrieved_at=created_at,
                created_at=created_at,
                updated_at=created_at,
                provider=overrides.get("provider", "twelve_data" if twelvedata else "other"),
                provider_symbol=overrides.get("provider_symbol", "XAU/USD"),
                provider_timeframe=timeframe,
                instrument_type=overrides.get("instrument_type", "composite_otc_spot_proxy"),
                source_role=role,
                quality_status=quality,
                raw_path=f"raw/{source}/{bar['open_time'].isoformat()}.json",
            ))
            existing_market = session.scalar(
                select(MarketCandle).where(
                    MarketCandle.asset == "XAUUSD",
                    MarketCandle.timeframe == timeframe,
                    MarketCandle.open_time == bar["open_time"],
                    MarketCandle.source == source,
                )
            )
            if existing_market is None:
                session.add(MarketCandle(
                    asset="XAUUSD",
                    timeframe=timeframe,
                    open_time=bar["open_time"],
                    open=bar["open"],
                    high=overrides.get("market_high", bar["high"]),
                    low=bar["low"],
                    close=overrides.get("market_close", bar["close"]),
                    source=source,
                    created_at=overrides.get("market_created_at", created_at),
                ))
        session.commit()


def _seed(factory, created_at=AS_OF, source_15m=f"{FAMILY}_15m", source_1h=f"{FAMILY}_1h"):
    bars, hourly = _acceptance_bars()
    _insert(factory, bars, "15m", source_15m, created_at)
    _insert(factory, hourly, "1h", source_1h, created_at)
    return bars, hourly


def _record(factory, **overrides):
    payload = {
        "source": f"{FAMILY}_15m",
        "as_of": AS_OF,
        "session_factory": factory,
        "interpret": False,
    }
    payload.update(overrides)
    return record_ingested_structure(**payload)


def _rows(factory):
    with factory() as session:
        return session.scalars(select(XauusdStructureEvent)).all()


def _note(text_value="这是对原事件的模型解释，不授予资格。"):
    return json.dumps({
        "interpretation": text_value,
        "entry_permission": False,
        "formal_qualification": "not_granted",
    })


class _Gateway:
    def __init__(self, content=None, error=None):
        self.calls = 0
        self.content = content if content is not None else _note()
        self.error = error
        self.kwargs = None

    def chat_sync(self, messages, **kwargs):
        self.calls += 1
        self.kwargs = kwargs
        self.messages = messages
        if self.error is not None:
            raise self.error
        return SimpleNamespace(content=self.content, model="fake-model", provider="fake", audit_id="audit-1")


def test_bars_ingested_after_the_scan_and_other_sources_stay_out():
    factory = _factory()
    bars, hourly = _acceptance_bars()
    _insert(factory, bars, "15m", f"{FAMILY}_15m", AS_OF + timedelta(minutes=5), market_high=9999, market_created_at=AS_OF - timedelta(days=1))
    _insert(factory, hourly, "1h", "other_feed_1h", AS_OF)
    hidden = _record(factory)
    assert hidden["inserted_events"] == 0
    assert _rows(factory) == []

    with factory() as session:
        for fact in session.scalars(select(CandleFact).join(SourceDimension, CandleFact.source_id == SourceDimension.id).where(SourceDimension.source_key == f"{FAMILY}_15m")).all():
            fact.retrieved_at = AS_OF
            fact.created_at = AS_OF
            fact.updated_at = AS_OF
        session.commit()
    own = _record(factory)
    assert own["status"] == "ok"
    assert own["entry_permission"] is False
    stored = _rows(factory)
    assert stored
    assert {row.source_family for row in stored} == {FAMILY}
    assert any(row.kind == "breakout_15m" and row.swing_price == 3574.11 for row in stored)
    assert any(row.kind == "failed_break_15m" and row.timeframe == "15m" for row in stored)
    assert not any(row.kind == "confirmation_1h" for row in stored)
    assert all(row.entry_permission is False for row in stored)

    other = _record(factory, source="other_feed_1h")
    assert other["inserted_events"] >= 1
    confirmations = [row for row in _rows(factory) if row.kind == "confirmation_1h"]
    assert confirmations
    assert {row.source_family for row in confirmations} == {"other_feed"}
    assert {row.swing_price for row in confirmations} == {3585.51}


def test_repeat_scan_is_idempotent_until_the_evidence_changes():
    factory = _factory()
    _seed(factory)
    first = _record(factory)
    second = _record(factory)
    assert first["inserted_events"] > 0
    assert second["inserted_events"] == 0
    rows = [row for row in _rows(factory) if row.kind == "breakout_15m" and row.swing_price == 3574.11]
    assert len(rows) == 1
    original_id = rows[0].event_id
    original_hash = rows[0].evidence_hash

    with factory() as session:
        candle = session.scalar(
            select(MarketCandle).where(
                MarketCandle.timeframe == "15m",
                MarketCandle.open_time == BREAK_OPEN,
                MarketCandle.source == f"{FAMILY}_15m",
            )
        )
        candle.close = 3577.2
        candle.high = 3578
        session.commit()
    unchanged = _record(factory)
    assert unchanged["inserted_events"] == 0
    revised = next(bar for bar in _acceptance_bars()[0] if bar["open_time"] == BREAK_OPEN)
    revised = {**revised, "close": 3577.2, "high": 3578}
    _insert(factory, [revised], "15m", f"{FAMILY}_15m", AS_OF + timedelta(seconds=1))
    still_hidden = _record(factory, as_of=AS_OF)
    assert still_hidden["inserted_events"] == 0
    third = _record(factory, as_of=AS_OF + timedelta(seconds=1))
    assert third["inserted_events"] >= 1
    versions = [row for row in _rows(factory) if row.event_id == original_id]
    assert len(versions) == 2
    assert original_hash in {row.evidence_hash for row in versions}
    assert len({row.evidence_hash for row in versions}) == 2
    assert sorted(row.evidence_version for row in versions) == [1, 2]


def test_gateway_runs_once_and_a_late_retry_stays_on_the_original_event(monkeypatch):
    monkeypatch.setattr("apps.llm.gateway.LLMGateway.from_env", lambda: (_ for _ in ()).throw(AssertionError("gateway")))
    factory = _factory()
    _seed(factory)
    missing = _record(factory, interpret=True, interpret_open_times={BREAK_OPEN})
    assert missing["status"] == "partial"
    assert missing["reason"] == "gateway_unavailable"
    assert missing["interpreted"] == 0
    with factory() as session:
        missing_row = session.scalars(select(XauusdStructureResearch)).one()
    assert missing_row.status == "failed"
    assert missing_row.failure_reason == "gateway_unavailable"
    assert missing_row.finished_at is not None

    gateway = _Gateway()
    done = _record(factory, interpret=True, interpret_open_times={BREAK_OPEN}, gateway=gateway)
    assert done["interpreted"] == 1
    assert gateway.calls == 1
    assert gateway.kwargs["json_mode"] is True
    assert gateway.kwargs["audit_context"]["caller"] == "xauusd_structure_research"
    assert "不得授予交易资格" in gateway.messages[0]["content"]
    again = _record(factory, interpret=True, interpret_open_times={BREAK_OPEN}, gateway=gateway)
    assert again["interpreted"] == 0
    assert gateway.calls == 1

    with factory() as session:
        research = session.scalars(select(XauusdStructureResearch)).one()
        event = session.scalar(
            select(XauusdStructureEvent).where(XauusdStructureEvent.evidence_hash == research.evidence_hash)
        )
    assert research.status == "completed"
    assert research.bound_event_id == event.event_id
    assert research.model == "fake-model"
    assert research.finished_at is not None
    assert research.formal_qualification == "not_granted"
    assert research.entry_permission is False
    assert research.context["model_explanation"]["role"] == "model_inference"
    assert research.context["formal_qualification"]["status"] == "not_granted"
    assert research.context["macro"]["status"] == "missing"

    failing = _Gateway(error=RuntimeError("sk-secret-token"))
    other = _factory()
    _seed(other)
    failed = _record(other, interpret=True, interpret_open_times={BREAK_OPEN}, gateway=failing)
    assert failed["failed"] == 1
    with other() as session:
        failed_row = session.scalars(select(XauusdStructureResearch)).one()
        failed_event_id = failed_row.event_id
    assert failed_row.status == "failed"
    assert failed_row.failure_reason == "RuntimeError"
    assert failed_row.interpretation is None
    assert "sk-secret" not in (failed_row.failure_reason or "")
    assert failing.calls == 1

    with other() as session:
        session.query(MarketCandle).delete()
        session.commit()
    recovered = _Gateway()
    late = _record(other, interpret=False, retry_event_id=failed_event_id, gateway=recovered)
    assert late["interpreted"] == 1
    assert recovered.calls == 1
    with other() as session:
        rows = session.scalars(select(XauusdStructureResearch)).all()
    assert len(rows) == 1
    assert rows[0].event_id == failed_event_id
    assert rows[0].bound_event_id == failed_event_id
    assert rows[0].status == "completed"
    assert rows[0].finished_at is not None


def test_rejected_model_output_is_stored_as_a_safe_reason():
    factory = _factory()
    _seed(factory)
    gateway = _Gateway(content=json.dumps({
        "interpretation": "可以进场",
        "entry_permission": True,
        "formal_qualification": "granted",
    }))
    result = _record(factory, interpret=True, interpret_open_times={BREAK_OPEN}, gateway=gateway)
    assert result["failed"] == 1
    with factory() as session:
        row = session.scalars(select(XauusdStructureResearch)).one()
    assert row.failure_reason == "model_claimed_permission"
    assert row.interpretation is None
    assert row.formal_qualification == "not_granted"


def test_context_keeps_a_macro_snapshot_from_before_the_event_and_ignores_a_later_one():
    factory = _factory()
    _seed(factory)
    with factory() as session:
        session.execute(text(
            """
            CREATE TABLE macro_result (
                result_id TEXT PRIMARY KEY,
                asset TEXT,
                status TEXT,
                quality_status TEXT,
                schema_version TEXT,
                analysis_cutoff TEXT,
                persisted_at TEXT
            )
            """
        ))
        session.execute(text(
            """
            INSERT INTO macro_result
            (result_id, asset, status, quality_status, schema_version, analysis_cutoff, persisted_at)
            VALUES
            ('early', 'XAUUSD', 'ready', 'pass', 'macro.v1', :early, :early),
            ('late', 'XAUUSD', 'ready', 'pass', 'macro.v1', :late, :late),
            ('other', 'EURUSD', 'ready', 'pass', 'macro.v1', :early, :early)
            """
        ), {
            "early": datetime(2026, 11, 27, 1, 0, tzinfo=UTC),
            "late": datetime(2026, 11, 27, 3, 0, tzinfo=UTC),
        })
        session.commit()
        context = capture_context(session, AS_OF)
    assert context["macro"]["status"] == "available"
    assert context["macro"]["snapshot_id"] == "early"
    assert context["macro"]["role"] == "verifiable_snapshot"
    assert context["cme"]["status"] == "missing"
    assert context["cme"]["reason"] == "snapshot_store_unavailable"
    assert context["funding"]["status"] == "missing"
    assert context["funding"]["reason"] == "snapshot_store_unavailable"
    assert context["formal_qualification"]["entry_permission"] is False

    gateway = _Gateway()
    _record(factory, interpret=True, interpret_open_times={BREAK_OPEN}, gateway=gateway)
    with factory() as session:
        stored = session.scalars(select(XauusdStructureResearch)).one()
    assert stored.context["macro"]["snapshot_id"] == "early"
    assert stored.context["cme"]["status"] == "missing"
    assert "source_url" not in json.dumps(stored.context)


def test_two_writers_keep_one_row_per_evidence_hash(tmp_path):
    factory = _factory(tmp_path / "structure.sqlite")
    _seed(factory)
    barrier = threading.Barrier(2)
    errors = []

    def run():
        barrier.wait(timeout=5)
        try:
            _record(factory)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run), threading.Thread(target=run)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    with factory() as session:
        duplicates = session.execute(
            select(XauusdStructureEvent.event_id, XauusdStructureEvent.evidence_hash, func.count())
            .group_by(XauusdStructureEvent.event_id, XauusdStructureEvent.evidence_hash)
            .having(func.count() > 1)
        ).all()
    assert duplicates == []
    assert _rows(factory)


def test_five_minute_and_unnamed_sources_do_not_scan():
    factory = _factory()
    ignored = _record(factory, source=f"{FAMILY}_5m")
    assert ignored["status"] == "ignored"
    assert ignored["reason"] == "timeframe_not_in_structure_set"
    invalid = _record(factory, source="Bad Source")
    assert invalid["reason"] == "source_family_required"
    assert _rows(factory) == []


def test_point_in_time_keeps_the_high_known_at_the_cutoff_and_ignores_market_candles():
    factory = _factory()
    bars, hourly = _acceptance_bars()
    event_open = datetime(2026, 11, 27, 1, 15, tzinfo=UTC)
    for bar in bars:
        if bar["open_time"] == event_open:
            bar["high"] = 3576.94093
    early = datetime(2026, 11, 27, 1, 31, 33, tzinfo=UTC)
    cutoff = datetime(2026, 11, 27, 1, 31, 34, tzinfo=UTC)
    for bar in bars:
        available = early if bar["open_time"] == event_open else bar["open_time"] + timedelta(minutes=15, seconds=34)
        if available <= cutoff:
            _insert(factory, [bar], "15m", f"{FAMILY}_15m", available, market_high=3578.94093, market_created_at=datetime(2026, 11, 27, 1, tzinfo=UTC))
    for bar in hourly:
        available = bar["open_time"] + timedelta(hours=1, seconds=34)
        if available <= cutoff:
            _insert(factory, [bar], "1h", f"{FAMILY}_1h", available)
    revised = next(bar for bar in bars if bar["open_time"] == event_open)
    _insert(factory, [{**revised, "high": 3578.94093}], "15m", f"{FAMILY}_15m", datetime(2026, 11, 27, 4, 22, tzinfo=UTC))
    recorded = _record(factory, as_of=cutoff)
    assert recorded["inserted_events"] >= 1
    matched = [
        row for row in _rows(factory)
        if row.kind == "breakout_15m" and row.event_open_time.replace(tzinfo=UTC) == event_open
    ]
    assert matched
    assert abs(matched[0].evidence["bar"]["high"] - 3576.94093) < 1e-4
    assert matched[0].evidence["bar"]["version_sha256"]
    assert abs(matched[0].evidence["bar"]["close"] - 3576.48) < 1e-2


def test_rejected_or_unknown_revision_and_a_small_limit_do_not_hide_an_older_good_bar(monkeypatch):
    factory = _factory()
    source = f"{FAMILY}_15m"
    old = datetime(2026, 11, 27, 0, 0, tzinfo=UTC)
    mid = datetime(2026, 11, 27, 0, 15, tzinfo=UTC)
    late = datetime(2026, 11, 27, 0, 30, tzinfo=UTC)
    cutoff = datetime(2026, 11, 27, 1, 0, tzinfo=UTC)
    def bar(opened, high):
        return {"open_time": opened, "open": 1, "high": high, "low": 1, "close": 1}
    _insert(factory, [bar(old, 10)], "15m", source, datetime(2026, 11, 27, 0, 20, tzinfo=UTC))
    _insert(factory, [bar(mid, 20)], "15m", source, datetime(2026, 11, 27, 2, tzinfo=UTC))
    _insert(factory, [bar(late, 30)], "15m", source, datetime(2026, 11, 27, 3, tzinfo=UTC))
    monkeypatch.setattr("apps.analysis.strategy.xauusd_structure_job.BAR_LIMIT", 2)
    from apps.analysis.strategy.xauusd_structure_job import _load_bars

    with factory() as session:
        visible = _load_bars(session, source, "15m", cutoff)
    assert [row.open_time for row in visible] == [old]

    _insert(factory, [bar(old, 11)], "15m", source, datetime(2026, 11, 27, 0, 40, tzinfo=UTC), quality_status="rejected")
    with factory() as session:
        after_rejection = _load_bars(session, source, "15m", cutoff)
        before_rejection = _load_bars(session, source, "15m", datetime(2026, 11, 27, 0, 30, tzinfo=UTC))
    assert old not in [row.open_time for row in after_rejection]
    assert any(abs(row.high - 10) < 1e-6 for row in before_rejection)

    _insert(factory, [bar(mid, 99)], "15m", source, datetime(2026, 11, 27, 0, 16, tzinfo=UTC), provider_symbol="GC=F", instrument_type="futures_continuous_proxy", source_role="market_primary")
    with factory() as session:
        blocked = _load_bars(session, source, "15m", datetime(2026, 11, 27, 0, 30, tzinfo=UTC))
    assert all(abs(row.high - 99) > 1 for row in blocked)


def test_missing_warehouse_schema_is_not_replaced_by_market_candles():
    from sqlalchemy.exc import OperationalError

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        ensure_analysis_tables(session)
        session.add(MarketCandle(
            asset="XAUUSD", timeframe="15m", open_time=BREAK_OPEN, open=1, high=3578.94093, low=1, close=1,
            source=f"{FAMILY}_15m", created_at=BREAK_OPEN,
        ))
        session.commit()
    try:
        _record(factory)
    except OperationalError:
        return
    raise AssertionError("missing warehouse schema must surface")


def test_automatic_scan_queues_only_the_new_active_change_and_does_not_call_a_model(monkeypatch):
    started = []
    monkeypatch.setattr("apps.api.services.xauusd_structure_service.start_structure_worker", lambda job_id: started.append(job_id))
    monkeypatch.setattr("apps.llm.gateway.LLMGateway.from_env", lambda: (_ for _ in ()).throw(AssertionError("gateway")))
    factory = _factory()
    _seed(factory)
    quiet = _record(factory, interpret=False, interpret_open_times={BREAK_OPEN})
    assert quiet["interpreted"] == 0
    assert quiet["interpretation_candidates"]
    assert all(item["event_id"] and item["evidence_hash"] for item in quiet["interpretation_candidates"])
    from apps.analysis.strategy.xauusd_structure_job import queue_new_interpretations

    queued = queue_new_interpretations(factory, FAMILY, quiet["interpretation_candidates"])
    assert queued
    assert started == []
    again = queue_new_interpretations(factory, FAMILY, quiet["interpretation_candidates"])
    assert again == []
    with factory() as session:
        assert session.scalars(select(XauusdStructureResearch)).all() == []


def test_followup_only_ingest_queues_the_failure_and_bad_model_reply_is_a_failed_job():
    from apps.analysis.strategy.xauusd_structure_job import interpret_stored_event

    factory = _factory()
    _seed(factory)
    scan = _record(factory, interpret=False, interpret_open_times={BREAK_OPEN + timedelta(minutes=15)})
    candidates = {item["event_id"] for item in scan["interpretation_candidates"]}
    failed_break = next(row for row in _rows(factory) if row.kind == "failed_break_15m" and row.swing_price == 3574.11)
    assert failed_break.event_id in candidates
    result = interpret_stored_event(
        session_factory=factory, source_family=FAMILY, event_id=failed_break.event_id,
        evidence_hash=failed_break.evidence_hash, gateway=_Gateway(content="bad reply"),
    )
    assert result["status"] == "failed"
    assert result["reason"] == "model_output_not_json"


def test_claim_and_recover_stale_structure_jobs(tmp_path, monkeypatch):
    from apps.worker import xauusd_structure_worker as worker
    factory = _factory(tmp_path / "jobs.db")
    now = datetime.now(UTC)
    with factory.begin() as db:
        for job_id, started in (("fresh", now), ("old", now - timedelta(hours=1)), ("abandoned", None)):
            db.add(XauusdStructureJob(id=job_id, schema_version="v1", source_family=FAMILY,
                                      kind="replay", status="running", interpret=False,
                                      created_at=now - timedelta(days=1), started_at=started))
    calls = []

    def scan(**kwargs):
        calls.append(kwargs["source"])
        # Another consumer can see the commit while the first consumer is running.
        assert worker.run_structure_job(active_id, session_factory=factory) is None
        return {"status": "ok"}

    monkeypatch.setattr(worker, "record_ingested_structure", scan)
    assert worker.run_structure_job("fresh", session_factory=factory) is None
    assert worker.recover_stale_structure_jobs(factory, now=now) == 2
    active_id = "abandoned"
    result = worker.drain_structure_jobs(factory, limit=1)
    assert [row["job_id"] for row in result] == [active_id]
    assert result[0]["status"] == "ok"
    assert worker.run_structure_job(active_id, session_factory=factory) is None
    active_id = "old"
    assert worker.run_structure_job(active_id, session_factory=factory)["status"] == "ok"
    assert calls == [FAMILY, FAMILY]


def test_detached_structure_worker_finishes_after_producer_exits(tmp_path):
    import os
    import subprocess
    import sys
    import time
    from textwrap import dedent

    path = tmp_path / "detached.db"
    factory = _factory(path)
    _seed(factory)
    producer = dedent("""
        import os
        from sqlalchemy import text
        from apps.worker.xauusd_structure_worker import dispatch_structure_jobs
        from database.models.engine import SessionLocal
        from database.models.xauusd_structure import XauusdStructureJob

        with SessionLocal.begin() as db:
            db.add(XauusdStructureJob(id="detached", schema_version="v1", source_family="twelvedata_xauusd",
                                      kind="replay", status="accepted", interpret=False))
        # Hold the write lock until process death. The worker can only claim afterwards.
        lock = SessionLocal()
        lock.execute(text("BEGIN IMMEDIATE"))
        assert dispatch_structure_jobs(["detached"], database_url=os.environ["DATABASE_URL"])
        os._exit(0)
    """)
    process = subprocess.run([sys.executable, "-c", producer], timeout=20,
                             env={**os.environ, "DATABASE_URL": f"sqlite:///{path}"})
    assert process.returncode == 0
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with factory() as db:
            job = db.get(XauusdStructureJob, "detached")
            if job.finished_at:
                assert job.status == "ok"
                assert job.outcome["stored_bars"] and not job.outcome["live_quote"]
                return
        time.sleep(0.05)
    raise AssertionError("detached worker did not finish")


def test_drain_retries_abandoned_note_with_younger_research_claim(tmp_path):
    from apps.analysis.strategy.xauusd_structure_job import queue_new_interpretations, _claim
    from apps.worker.xauusd_structure_worker import drain_structure_jobs
    factory = _factory(tmp_path / "abandoned.db")
    _seed(factory)
    scan = _record(factory, interpret_open_times={BREAK_OPEN})
    job_id, = queue_new_interpretations(factory, FAMILY, scan["interpretation_candidates"][:1])
    with factory.begin() as db:
        job = db.get(XauusdStructureJob, job_id)
        job.status = "running"
        job.started_at = datetime.now(UTC) - timedelta(minutes=16)
        event = db.scalar(select(XauusdStructureEvent).where(XauusdStructureEvent.evidence_hash == job.evidence_hash))
        assert _claim(db, event, retry=True, attempt_id=job_id) is not None
    gateway = _Gateway()
    result, = drain_structure_jobs(factory, gateway=gateway)
    assert result["status"] == "ok" and gateway.calls == 1
    with factory() as db:
        assert db.scalar(select(XauusdStructureResearch.status)) == "completed"


def test_dispatch_structure_jobs_passes_database_url_via_env_not_argv(monkeypatch):
    from apps.worker import xauusd_structure_worker

    captured: dict[str, object] = {}

    def fake_popen(args, **kwargs):
        captured["args"] = list(args)
        captured["env"] = kwargs.get("env")
        return object()

    monkeypatch.setattr(xauusd_structure_worker.subprocess, "Popen", fake_popen)
    secret_dsn = "postgresql://user:supersecret@localhost:5432/finance"
    assert xauusd_structure_worker.dispatch_structure_jobs(["job-1"], database_url=secret_dsn) is True
    assert secret_dsn not in captured["args"]
    assert "--database-url" not in captured["args"]
    assert captured["env"]["DATABASE_URL"] == secret_dsn
