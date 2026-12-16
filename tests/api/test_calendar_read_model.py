from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import SingletonThreadPool, StaticPool

from apps.api.services.page_calendar_read_model_service import get_calendar_summary
from database.models.calendar_results import CalendarPublicationEvent, CalendarResultBase
from database.queries.calendar_results import (
    append_calendar_publication_pending,
    persist_calendar_publication,
    persist_calendar_snapshot,
)
from database.queries.warehouse_news import list_warehouse_news_items
from tests.data_layer.test_news_warehouse_context import add_fact, item
from tests.helpers.warehouse import create_collection_schema


NOW = datetime(2026, 11, 3, 1, tzinfo=UTC)
DAY = NOW.date()
SOURCE_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"


@pytest.fixture
def calendar_db(tmp_path):
    # A file database gives reader and writer genuinely separate connections.
    engine = create_engine(f"sqlite:///{tmp_path / 'calendar.sqlite'}")
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    create_collection_schema(engine)
    CalendarResultBase.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            yield db
    finally:
        engine.dispose()


def save_calendar(
    db, *, business_date=DAY, requested_at=NOW, as_of=NOW,
    request_id="request-1", start="2026-11-05", title="FOMC meeting", event_fields=None,
):
    """Produce typed rows using an exact NewsItemFact + NewsItemContext binding.

    Deliberately does not commit: each test owns its publication transaction.
    """
    raw = item(title=title, payload={"start_date": start, "end_date": start, "source_url": SOURCE_URL})
    add_fact(db, raw, run_id=request_id, version=sha256(request_id.encode()).hexdigest())
    bindings = {}
    list_warehouse_news_items(db, request_id, output_bindings=bindings)
    return persist_calendar_snapshot(
        db,
        payload={
            "status": "available", "source_key": "official_calendar", "feed_key": "upcoming_events",
            "as_of": as_of.isoformat() if as_of is not None else None,
            "window_start_date": business_date.isoformat(),
            "window_end_date": (business_date + timedelta(days=14)).isoformat(),
            "horizon_days": 14, "time_precision": "day",
            "events": [{
                "event_id": raw.duplicate_key, "event_type": "fomc_meeting", "title": title,
                "start_date": start, "end_date": start, "event_status": "scheduled",
                "verification_status": "official_confirmed",
                "source_refs": [{"source_ref": raw.duplicate_key}],
                **(event_fields or {}),
            }],
            "source_refs": [{"source": "fomc_calendar", "raw_path": raw.raw_path, "parsed_path": raw.parsed_path}],
        },
        source_bindings=bindings, run_id=request_id, business_date=business_date,
        request_id=request_id, requested_at=requested_at,
    )


def test_db_only_page_reader_keeps_date_only_pending_and_ignores_files(calendar_db, tmp_path, monkeypatch):
    save_calendar(calendar_db, start="2026-11-01", title="Past scheduled meeting")
    calendar_db.commit()

    def forbidden(*args, **kwargs):
        raise AssertionError("calendar GET attempted artifact I/O")

    monkeypatch.setattr("pathlib.Path.open", forbidden)
    monkeypatch.setattr("pathlib.Path.read_text", forbidden)
    monkeypatch.setattr("pathlib.Path.glob", forbidden)
    result = get_calendar_summary(session=calendar_db, project_root=tmp_path, now=NOW)
    assert result["status"] == "available"
    row = result["events"][0]
    assert row["release_state"] == "pending"
    assert row["pub_time"] is None and row["event_time"] is None and row["timezone"] is None
    assert row["time_precision"] == "day" and row["time_status"] == "unavailable"
    assert row["actual"] is None and row["consensus"] is None and row["previous"] is None
    assert result["stats"]["released"] == 0


def test_day_precision_never_exposes_a_midnight_clock(calendar_db):
    save_calendar(calendar_db, event_fields={
        "event_time": "2026-11-05T00:00:00+00:00", "timezone": "UTC", "time_precision": "day",
    })
    calendar_db.commit()
    row = get_calendar_summary(session=calendar_db, now=NOW)["events"][0]
    assert row["pub_time"] is None and row["event_time"] is None and row["timezone"] is None


def test_reader_does_not_autoflush_or_touch_pending_caller_state(calendar_db):
    save_calendar(calendar_db)
    calendar_db.commit()
    pending = CalendarPublicationEvent(
        id="pending-in-caller", business_date=DAY, request_id="pending", run_id="pending",
        requested_at=NOW + timedelta(hours=1), status="pending",
    )
    calendar_db.add(pending)
    transaction = calendar_db.get_transaction()
    result = get_calendar_summary(session=calendar_db, now=NOW)
    assert result["status"] == "available"
    assert pending in calendar_db.new and pending.event_seq is None
    assert calendar_db.get_transaction() is transaction and transaction.is_active
    calendar_db.commit()
    assert get_calendar_summary(session=calendar_db, now=NOW)["status"] == "unavailable"


@pytest.mark.parametrize("connection_bound", [False, True], ids=["engine-bind", "connection-bind"])
def test_reader_sees_only_committed_publications_without_rolling_back_writer(calendar_db, connection_bound):
    save_calendar(calendar_db, title="Committed schedule")
    calendar_db.commit()
    engine = calendar_db.get_bind()
    with engine.connect() as connection:
        with Session(connection if connection_bound else engine) as caller:
            save_calendar(caller, request_id="uncommitted", requested_at=NOW + timedelta(hours=1), title="Uncommitted schedule")
            transaction = caller.get_transaction()
            assert caller.scalar(select(func.count()).select_from(CalendarPublicationEvent)) == 2
            result = get_calendar_summary(session=caller, now=NOW)
            assert result["events"][0]["title"] == "Committed schedule"
            assert caller.get_transaction() is transaction and transaction.is_active
            assert caller.scalar(select(func.count()).select_from(CalendarPublicationEvent)) == 2
            caller.commit()
    assert get_calendar_summary(session=calendar_db, now=NOW)["events"][0]["title"] == "Uncommitted schedule"


def test_reader_sql_failure_does_not_poison_or_close_caller(calendar_db, monkeypatch):
    save_calendar(calendar_db)
    calendar_db.commit()
    append_calendar_publication_pending(
        calendar_db, business_date=DAY, run_id="pending", request_id="pending", requested_at=NOW + timedelta(hours=1),
    )
    transaction = calendar_db.get_transaction()
    readers = []

    def fail(reader, **kwargs):
        readers.append(reader)
        assert reader is not calendar_db and reader.autoflush is False
        reader.execute(text("SELECT * FROM nonexistent_calendar_test_table"))

    monkeypatch.setattr("database.queries.calendar_results.get_latest_calendar_read_model", fail)
    result = get_calendar_summary(session=calendar_db, now=NOW)
    assert result["status"] == "unavailable" and result["reason"] == "dws_calendar_unavailable"
    assert calendar_db.get_transaction() is transaction and transaction.is_active
    assert readers[0].in_transaction() is False
    calendar_db.commit()
    with Session(calendar_db.get_bind()) as check:
        assert check.scalar(select(func.count()).select_from(CalendarPublicationEvent)) == 2


@pytest.mark.parametrize("status", ["failed", "pending", "unavailable"])
def test_latest_bad_publication_wins_by_request_time_then_event_seq(calendar_db, status):
    save_calendar(calendar_db, request_id="ready")
    persist_calendar_publication(
        calendar_db, business_date=DAY, run_id="newer", request_id="newer", requested_at=NOW + timedelta(hours=1),
        reason=None if status == "pending" else "quality_gate_failed", status=status,
    )
    # Later insertion for an older request cannot displace the newer request.
    save_calendar(calendar_db, request_id="late-old", requested_at=NOW - timedelta(hours=1))
    calendar_db.commit()
    latest = get_calendar_summary(session=calendar_db, now=NOW)
    assert latest["status"] == "unavailable" and latest["events"] == []
    assert latest["reason"] == ("calendar_publication_unavailable" if status == "pending" else "quality_gate_failed")
    assert get_calendar_summary(session=calendar_db, request_id="ready", now=NOW)["status"] == "available"
    # Same requested_at: later event_seq must win over the bad publication.
    save_calendar(calendar_db, request_id="same-time-ready", requested_at=NOW + timedelta(hours=1))
    calendar_db.commit()
    assert get_calendar_summary(session=calendar_db, now=NOW)["status"] == "available"


def test_default_business_date_is_latest_persisted_not_wall_clock_or_request_time(calendar_db):
    save_calendar(calendar_db)
    save_calendar(calendar_db, business_date=DAY - timedelta(days=1), request_id="older-day-late-request",
                  requested_at=NOW + timedelta(hours=3), title="Older business date")
    calendar_db.commit()
    result = get_calendar_summary(session=calendar_db, now=NOW + timedelta(days=1))
    assert result["status"] == "available" and result["events"][0]["title"] == "FOMC meeting"
    explicit = get_calendar_summary(session=calendar_db, business_date=DAY - timedelta(days=1), now=NOW)
    assert explicit["events"][0]["title"] == "Older business date"


def test_missing_schema_is_read_only_and_does_not_repair_it(tmp_path):
    from sqlalchemy import inspect

    engine = create_engine(f"sqlite:///{tmp_path / 'empty.sqlite'}")
    try:
        with Session(engine) as caller:
            result = get_calendar_summary(session=caller, now=NOW)
            assert result["status"] == "unavailable" and result["reason"] == "dws_calendar_unavailable"
            assert inspect(engine).get_table_names() == []
            assert caller.scalar(text("SELECT 1")) == 1
    finally:
        engine.dispose()


@pytest.mark.parametrize("pool_class", [SingletonThreadPool, StaticPool])
@pytest.mark.parametrize("connection_bound", [False, True])
def test_shared_sqlite_connection_fails_closed_without_reading_or_rolling_back_caller(pool_class, connection_bound):
    engine = create_engine("sqlite:///:memory:", poolclass=pool_class)
    create_collection_schema(engine)
    CalendarResultBase.metadata.create_all(engine)
    try:
        with engine.connect() as connection:
            with Session(connection if connection_bound else engine) as caller:
                save_calendar(caller)
                result = get_calendar_summary(session=caller, now=NOW)
                assert result["status"] == "unavailable" and result["reason"] == "dws_calendar_unavailable"
                assert result["events"] == []
                assert caller.scalar(select(func.count()).select_from(CalendarPublicationEvent)) == 1
                caller.commit()
                assert get_calendar_summary(session=caller, now=NOW)["status"] == "available"
    finally:
        engine.dispose()
