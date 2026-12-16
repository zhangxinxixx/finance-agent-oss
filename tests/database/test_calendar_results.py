from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from database.models.calendar_results import CalendarPublicationEvent, CalendarResult, CalendarResultBase
from database.queries.calendar_results import (
    CalendarPersistenceError,
    append_calendar_publication_failure,
    get_latest_calendar_read_model,
    persist_calendar_publication,
    persist_calendar_snapshot,
)
from database.queries.warehouse_news import list_warehouse_news_items
from tests.data_layer.test_news_warehouse_context import add_fact, item
from tests.helpers.warehouse import create_collection_schema


NOW = datetime(2026, 11, 3, 1, 0, tzinfo=UTC)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    create_collection_schema(engine)
    CalendarResultBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _calendar_payload(duplicate_key: str, *, title: str = "FOMC meeting", start: str = "2026-11-05"):
    return {
        "status": "available",
        "source_key": "official_calendar",
        "feed_key": "upcoming_events",
        "as_of": NOW.isoformat(),
        "window_start_date": "2026-11-03",
        "window_end_date": "2026-11-17",
        "horizon_days": 14,
        "time_precision": "day",
        "events": [{
            "event_id": duplicate_key,
            "event_type": "fomc_meeting",
            "title": title,
            "start_date": start,
            "end_date": start,
            "date_text": "November 5",
            "is_sep": False,
            "event_status": "scheduled",
            "verification_status": "official_confirmed",
            "time_precision": "day",
            "time_status": "unavailable",
            "source_refs": [{"source_ref": duplicate_key}],
        }],
    }


def _source(db):
    raw = item(payload={"start_date": "2026-11-05", "end_date": "2026-11-05", "source_url": "https://example.test"})
    add_fact(db, raw, run_id="run-1")
    bindings = {}
    list_warehouse_news_items(db, "run-1", output_bindings=bindings)
    return raw, bindings


def test_persist_validates_exact_dwd_binding_and_preserves_date_only(db):
    raw, bindings = _source(db)
    outcome = persist_calendar_snapshot(
        db,
        payload=_calendar_payload(raw.duplicate_key),
        source_bindings=bindings,
        run_id="run-1",
        business_date=date(2026, 11, 3),
        request_id="request-1",
        requested_at=NOW,
    )
    assert outcome.status == "ready"
    assert outcome.event_seq == 1
    db.commit()

    view = get_latest_calendar_read_model(db, business_date=date(2026, 11, 3), now=NOW)
    event_row = view["events"][0]
    assert event_row["event_time"] is None
    assert event_row["timezone"] is None
    assert event_row["time_precision"] == "day"
    assert view["source_refs"][0]["version_sha256"] == bindings[raw.duplicate_key]["version_sha256"]


def test_replay_is_idempotent_but_changed_content_conflicts(db):
    raw, bindings = _source(db)
    kwargs = dict(
        payload=_calendar_payload(raw.duplicate_key),
        source_bindings=bindings,
        run_id="run-1",
        business_date=date(2026, 11, 3),
        request_id="request-1",
        requested_at=NOW,
    )
    first = persist_calendar_snapshot(db, **kwargs)
    replay = persist_calendar_snapshot(db, **kwargs)
    assert replay.replayed is True
    assert replay.event_seq == first.event_seq
    assert len(db.scalars(select(CalendarResult)).all()) == 1
    with pytest.raises(CalendarPersistenceError, match="IDENTITY_CONFLICT"):
        persist_calendar_snapshot(db, **{**kwargs, "payload": _calendar_payload(raw.duplicate_key, title="Changed")})


def test_latest_failed_request_does_not_fall_back_to_ready(db):
    raw, bindings = _source(db)
    persist_calendar_snapshot(
        db,
        payload=_calendar_payload(raw.duplicate_key),
        source_bindings=bindings,
        run_id="run-1",
        business_date=date(2026, 11, 3),
        request_id="request-ready",
        requested_at=NOW,
    )
    append_calendar_publication_failure(
        db,
        business_date=date(2026, 11, 3),
        run_id="run-2",
        request_id="request-failed",
        requested_at=NOW.replace(hour=2),
        reason="DWD_NEWS_QUALITY_BLOCKED",
    )
    current = get_latest_calendar_read_model(db, business_date=date(2026, 11, 3), now=NOW)
    assert current["status"] == "unavailable"
    assert current["reason"] == "DWD_NEWS_QUALITY_BLOCKED"


def test_clock_correction_reorders_only_identical_calendar_receipts(db):
    raw, bindings = _source(db)
    wrong = NOW + timedelta(hours=8)
    original = persist_calendar_snapshot(
        db, payload=_calendar_payload(raw.duplicate_key), source_bindings=bindings,
        run_id="early", request_id="early", business_date=NOW.date(), requested_at=wrong,
    )
    failed = append_calendar_publication_failure(
        db, business_date=NOW.date(), run_id="later", request_id="later",
        requested_at=NOW + timedelta(hours=1), reason="DWD_NEWS_QUALITY_BLOCKED",
    )
    assert get_latest_calendar_read_model(db)["publication_event_seq"] == original.event_seq
    fixed = persist_calendar_publication(
        db, business_date=NOW.date(), run_id="early", request_id="early", requested_at=NOW,
        status="ready", result_id=original.result_id, identity_hash=original.identity_hash,
        content_hash=original.content_hash,
    )
    db.commit()
    assert db.get(CalendarPublicationEvent, original.event_seq).requested_at == wrong
    assert get_latest_calendar_read_model(db, request_id="early")["publication_event_seq"] == fixed.event_seq
    current = get_latest_calendar_read_model(db)
    assert current["publication_event_seq"] == failed.event_seq
    assert current["status"] == "unavailable" and current["events"] == []


def test_repeated_request_with_different_outcome_keeps_newer_failure(db):
    raw, bindings = _source(db)
    failed = append_calendar_publication_failure(
        db, business_date=NOW.date(), run_id="one", request_id="attempt",
        requested_at=NOW + timedelta(hours=1), reason="DWD_NEWS_QUALITY_BLOCKED",
    )
    persist_calendar_snapshot(
        db, payload=_calendar_payload(raw.duplicate_key), source_bindings=bindings,
        run_id="one", request_id="attempt", business_date=NOW.date(), requested_at=NOW,
    )
    assert get_latest_calendar_read_model(db)["publication_event_seq"] == failed.event_seq


def test_missing_or_mismatched_binding_is_rejected(db):
    raw, bindings = _source(db)
    wrong = {raw.duplicate_key: {**bindings[raw.duplicate_key], "version_sha256": "b" * 64}}
    with pytest.raises(CalendarPersistenceError, match="VERSION_MISMATCH"):
        persist_calendar_snapshot(
            db,
            payload=_calendar_payload(raw.duplicate_key),
            source_bindings=wrong,
            run_id="run-1",
            business_date=date(2026, 11, 3),
            request_id="request-1",
            requested_at=NOW,
        )
