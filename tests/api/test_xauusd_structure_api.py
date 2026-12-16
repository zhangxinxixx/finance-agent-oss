"""Structure reads stay stored. Replay is explicit and does not call a model."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
os.environ["FINANCE_AGENT_DISABLE_BACKGROUND_JOBS"] = "1"

from apps.api import main as api_main
from apps.api.services import xauusd_structure_service as structure_service
from database.models.engine import get_db
from database.models.xauusd_structure import XauusdStructureEvent, XauusdStructureHead, XauusdStructureJob
from tests.analysis.strategy.test_xauusd_structure_job import AS_OF, _factory, _record, _seed


def _client(monkeypatch, factory):
    started = []
    monkeypatch.setattr(api_main, "_database_reachable", lambda: False)
    monkeypatch.setattr(structure_service, "start_structure_worker", lambda job_id: started.append(job_id))

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    api_main.app.dependency_overrides[get_db] = override
    return TestClient(api_main.app), started


def test_late_replay_of_older_bar_version_keeps_the_newer_market_evidence():
    factory = _factory()
    _seed(factory)
    _record(factory)
    with factory() as db:
        event = db.scalars(select(XauusdStructureEvent).where(XauusdStructureEvent.kind == "breakout_15m")).first()
        current_hash = event.evidence_hash
        original_receipt = event.event_close_time + timedelta(seconds=1)
        event.available_at = original_receipt + timedelta(seconds=1)
        earlier = {c.name: getattr(event, c.name) for c in event.__table__.columns if c.name not in {"id", "created_at"}}
        earlier.update(evidence_hash="0" * 64, evidence_version=event.evidence_version + 1, available_at=original_receipt)
        db.add(XauusdStructureEvent(**earlier))
        db.commit()

        def displayed_hash(stamp):
            read = structure_service.latest_structure(asset="XAUUSD", source_family=event.source_family, db=db, as_of=stamp)
            return next(item["evidence_hash"] for item in read["events"] if item["event_id"] == event.event_id)

        assert displayed_hash(None) == current_hash
        assert displayed_hash(original_receipt.replace(tzinfo=UTC)) == earlier["evidence_hash"]


def test_get_reads_stored_events_and_does_not_call_a_model(monkeypatch):
    def forbid_gateway():
        raise AssertionError("model call")

    monkeypatch.setattr("apps.llm.gateway.LLMGateway.from_env", forbid_gateway)
    factory = _factory()
    _seed(factory)
    recorded = _record(factory)
    assert recorded["interpreted"] == 0
    assert recorded["snapshot"]["structure_stance"] == "veto"
    assert recorded["snapshot"]["as_of"].startswith("2026-11-27T02:00:00")
    client, started = _client(monkeypatch, factory)
    try:
        response = client.get("/api/xauusd-structure/latest", params={"asset": "XAUUSD"})
        missing_job = client.get("/api/xauusd-structure/jobs/missing-job")
    finally:
        api_main.app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "xauusd_structure_read.v1"
    assert body["formal_qualification"] == "not_granted"
    assert body["entry_permission"] is False
    assert body["chart_boundary"]["same_source"] is False
    assert body["chart_boundary"]["same_clock"] is False
    assert body["chart_boundary"]["chart_symbol"] == "OANDA:XAUUSD"
    swings = [event["swing_price"] for event in body["events"] if event["kind"] == "breakout_15m"]
    assert any(abs(price - 3574.11) < 1e-6 for price in swings)
    assert any(
        event["kind"] == "confirmation_1h" and abs(event["swing_price"] - 3585.51) < 1e-6
        for event in body["events"]
    )
    assert all(event["entry_permission"] is False for event in body["events"])
    assert all(event["research"]["status"] == "missing" for event in body["events"])
    encoded = response.text
    assert "raw_path" not in encoded
    assert "prompt_messages" not in encoded
    assert started == []
    assert missing_job.status_code == 404
    primary = next(event for event in body["events"] if event["kind"] == "breakout_15m")
    assert primary["close_price"] is not None
    assert abs(primary["close_price"] - primary["swing_price"]) > 0
    assert body["eligibility"]["research"]["status"] == "not_granted"
    assert body["eligibility"]["formal_live_strategy"]["verifiable"] is False
    assert body["view"] == "current"
    assert body["historical_review"] is False
    assert body["structure_stance"] == "veto"
    fifteen = body["timeframes"]["15m"]
    assert abs(fifteen["latest_close_price"] - 3572.34) < 1e-6
    stance_event = next(event for event in body["events"] if event["event_id"] == fifteen["stance_event_id"])
    assert stance_event["kind"] == "failed_break_15m"
    assert stance_event["event_id"] != body["events"][0]["event_id"]
    closes = [event["event_close_time"] for event in body["events"]]
    assert closes == sorted(closes, reverse=True)


def test_replay_requires_the_confirm_token_and_stays_async(monkeypatch):
    factory = _factory()
    _seed(factory)
    _record(factory)
    client, started = _client(monkeypatch, factory)
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    try:
        rejected = client.post("/api/xauusd-structure/replay", json={
            "source_family": "twelvedata_xauusd",
            "confirm": "go",
            "interpret": True,
        })
        naive = client.post("/api/xauusd-structure/replay", json={
            "source_family": "twelvedata_xauusd",
            "confirm": "replay_stored_bars",
            "as_of": "2026-11-27T02:00:00",
        })
        ahead = client.post("/api/xauusd-structure/replay", json={
            "source_family": "twelvedata_xauusd",
            "confirm": "replay_stored_bars",
            "as_of": future,
        })
        accepted = client.post("/api/xauusd-structure/replay", json={
            "source_family": "twelvedata_xauusd",
            "confirm": "replay_stored_bars",
            "interpret": False,
            "as_of": AS_OF.isoformat(),
        })
        job = client.get(f"/api/xauusd-structure/jobs/{accepted.json()['job_id']}") if accepted.status_code == 202 else None
        other_asset = client.get("/api/xauusd-structure/latest", params={"asset": "GC"})
    finally:
        api_main.app.dependency_overrides.pop(get_db, None)

    assert rejected.status_code == 422
    assert naive.status_code == 422
    assert ahead.status_code == 422
    assert accepted.status_code == 202
    payload = accepted.json()
    assert payload["status"] == "accepted"
    assert payload["interpret"] is False
    assert payload["entry_permission"] is False
    assert payload["formal_qualification"] == "not_granted"
    assert started == [payload["job_id"]]
    assert job is not None and job.status_code == 200
    assert job.json()["job_id"] == payload["job_id"]
    assert "raw_path" not in accepted.text
    assert other_asset.status_code == 422


def test_interpret_requires_one_known_version_and_an_old_replay_does_not_rewind_the_head(monkeypatch):
    factory = _factory()
    _seed(factory)
    first = datetime(2026, 11, 27, 1, 31, 34, tzinfo=UTC)
    second = datetime(2026, 11, 27, 1, 46, 35, tzinfo=UTC)
    third = datetime(2026, 11, 27, 2, 1, 37, tzinfo=UTC)
    replay = datetime(2026, 11, 27, 1, 31, 35, tzinfo=UTC)
    _record(factory, as_of=first)
    _record(factory, as_of=second)
    _record(factory, as_of=third)
    _record(factory, as_of=replay)
    client, started = _client(monkeypatch, factory)
    try:
        current = client.get("/api/xauusd-structure/latest", params={"asset": "XAUUSD"})
        historical = client.get("/api/xauusd-structure/latest", params={"asset": "XAUUSD", "as_of": replay.isoformat()})
        bulk = client.post("/api/xauusd-structure/replay", json={
            "source_family": "twelvedata_xauusd",
            "confirm": "replay_stored_bars",
            "interpret": True,
        })
        unknown = client.post("/api/xauusd-structure/replay", json={
            "source_family": "twelvedata_xauusd",
            "confirm": "replay_stored_bars",
            "interpret": True,
            "event_id": "a" * 64,
            "evidence_hash": "b" * 64,
        })
    finally:
        api_main.app.dependency_overrides.pop(get_db, None)

    assert current.status_code == 200
    body = current.json()
    assert body["as_of"].startswith("2026-11-27T02:01:37")
    assert body["head_as_of"].startswith("2026-11-27T02:01:37")
    assert all(event["available_at"] <= body["as_of"] for event in body["events"])
    assert body["events"]
    assert body["events"][0]["kind"] == "confirmation_1h"
    assert body["events"][0]["available_at"] >= body["events"][-1]["available_at"]
    hour = [event for event in body["events"] if event["kind"] == "confirmation_1h"]
    assert hour
    assert hour[0]["close_price"] is not None
    assert abs(hour[0]["close_price"] - 3591.46) < 0.02
    assert historical.status_code == 200
    review = historical.json()
    assert review["historical_review"] is True
    assert review["view"] == "historical"
    assert review["as_of"].startswith("2026-11-27T01:31:35")
    assert review["head_as_of"].startswith("2026-11-27T02:01:37")
    assert all(event["available_at"] <= review["as_of"] for event in review["events"])
    assert all(event["event_close_time"] <= review["as_of"] for event in review["events"])
    assert not any(event["kind"] == "confirmation_1h" for event in review["events"])
    assert review["structure_stance"] == "unavailable"
    assert review["reason"] == "historical_head_not_frozen"
    assert review["stance"] == "wait"
    assert review["collection_current"] is False
    assert review["structure_stance"] != body["structure_stance"]
    assert review["higher_timeframe"].get("status") != "confirmed"
    assert review["higher_timeframe"].get("swing_price") is None
    assert review["background_4h"].get("trend") is None
    assert review["timeframes"]["15m"]["latest_close_price"] is None
    assert review["timeframes"]["4h"]["latest_close"] is None
    assert review["timeframes"]["4h"]["latest_close_price"] is None
    assert bulk.status_code == 422
    assert unknown.status_code == 422
    assert started == []


def test_historical_read_uses_a_saved_scan_and_not_a_later_head(monkeypatch):
    factory = _factory()
    _seed(factory)
    earlier = datetime(2026, 11, 27, 1, 46, 35, tzinfo=UTC)
    later = datetime(2026, 11, 27, 2, 1, 37, tzinfo=UTC)
    between = datetime(2026, 11, 27, 2, 0, 30, tzinfo=UTC)
    with factory() as session:
        job = XauusdStructureJob(
            schema_version="xauusd_structure_job.v1",
            source_family="twelvedata_xauusd",
            kind="replay",
            status="accepted",
            interpret=False,
            as_of=earlier,
        )
        session.add(job)
        session.commit()
        job_id = job.id
    from apps.worker.xauusd_structure_worker import run_structure_job

    run_structure_job(job_id, session_factory=factory)
    with factory() as session:
        stored_job = session.get(XauusdStructureJob, job_id)
        assert stored_job.status == "ok"
        assert stored_job.outcome["live_quote"] is False
        assert stored_job.outcome["snapshot"]["as_of"].startswith("2026-11-27T01:46:35")
        assert stored_job.outcome["snapshot"]["structure_stance"] == "wait"
    recorded = _record(factory, as_of=later)
    assert recorded["snapshot"]["structure_stance"] == "veto"
    with factory() as session:
        head = session.get(XauusdStructureHead, "twelvedata_xauusd")
        head.structure_stance = "follow_candidate"
        head.background_4h = {"status": "available", "trend": "future_leak"}
        head.higher_timeframe = {
            "status": "confirmed",
            "swing_price": 9999,
            "follows_15m": False,
            "bar_close_time": "2026-11-27T08:00:00+00:00",
        }
        frames = dict(head.timeframes or {})
        frames["4h"] = {
            **(frames.get("4h") or {}),
            "latest_close": "2026-11-27T08:00:00+00:00",
            "latest_close_price": 3841.87,
            "status": "available",
        }
        head.timeframes = frames
        session.commit()
    client, started = _client(monkeypatch, factory)
    try:
        exact = client.get("/api/xauusd-structure/latest", params={"asset": "XAUUSD", "as_of": later.isoformat()})
        saved = client.get("/api/xauusd-structure/latest", params={"asset": "XAUUSD", "as_of": earlier.isoformat()})
        unsaved = client.get("/api/xauusd-structure/latest", params={"asset": "XAUUSD", "as_of": between.isoformat()})
    finally:
        api_main.app.dependency_overrides.pop(get_db, None)

    assert exact.status_code == 200
    exact_body = exact.json()
    assert exact_body["historical_review"] is True
    assert exact_body["structure_stance"] == "follow_candidate"
    assert exact_body["higher_timeframe"]["swing_price"] == 9999
    assert exact_body["background_4h"]["trend"] == "future_leak"
    assert exact_body["timeframes"]["4h"]["latest_close_price"] == 3841.87
    assert exact_body["stance"] == "wait"
    assert exact_body["reason"] == "historical_review"
    assert exact_body["collection_current"] is False
    saved_body = saved.json()
    assert saved_body["structure_stance"] == "wait"
    assert saved_body["reason"] == "historical_review"
    assert saved_body["higher_timeframe"].get("swing_price") is None
    assert saved_body["background_4h"].get("trend") != "future_leak"
    assert saved_body["timeframes"]["4h"]["latest_close_price"] is None
    assert saved_body["collection_current"] is False
    unsaved_body = unsaved.json()
    assert unsaved_body["structure_stance"] == "unavailable"
    assert unsaved_body["reason"] == "historical_head_not_frozen"
    assert unsaved_body["higher_timeframe"].get("swing_price") is None
    assert unsaved_body["background_4h"].get("trend") != "future_leak"
    assert unsaved_body["timeframes"]["4h"]["latest_close"] is None
    assert unsaved_body["timeframes"]["4h"]["latest_close_price"] is None
    assert unsaved_body["events"]
    assert all(event["available_at"] <= unsaved_body["as_of"] for event in unsaved_body["events"])
    assert all(event["event_close_time"] <= unsaved_body["as_of"] for event in unsaved_body["events"])
    assert started == []


def test_service_module_does_not_import_the_gateway():
    source = open(structure_service.__file__, encoding="utf-8").read()
    assert "LLMGateway" not in source
    assert "chat_sync" not in source
    assert "project_structure" not in source
    with pytest.raises(structure_service.XauusdStructureQueryError):
        structure_service.latest_structure(asset="GC", source_family="twelvedata_xauusd", db=None)
