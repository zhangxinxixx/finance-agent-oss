"""Calendar writes against the real migration chain, including write-once triggers."""

from __future__ import annotations

import os
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from uuid import uuid4

from alembic import command
import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.calendar_results import (
    CalendarEvent,
    CalendarPublicationEvent,
    CalendarResult,
    CalendarSourceBinding,
)
from database.models.warehouse import SourceDimension
from database.models.warehouse_news import NewsItemContext
from database.queries.calendar_results import CalendarPersistenceError, persist_calendar_snapshot
from tests.data_layer.test_news_warehouse_context import add_fact, item


NOW = datetime(2026, 11, 3, 1, tzinfo=UTC)
TABLES = (CalendarResult, CalendarEvent, CalendarSourceBinding, CalendarPublicationEvent)


@pytest.fixture(params=("sqlite", "postgres"))
def store(request, tmp_path):
    admin = None
    schema = None
    if request.param == "postgres":
        supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
        if not supplied:
            pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL on isolated port 55449 required")
        url = make_url(supplied)
        if url.get_backend_name() != "postgresql" or url.port != 55449 or url.host not in {
            "localhost", "127.0.0.1", "::1",
        }:
            pytest.fail("calendar tests require local PostgreSQL port 55449; no other database is allowed")
        schema = f"calendar_insert_{uuid4().hex}"
        admin = create_engine(url, connect_args={"connect_timeout": 3})
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        url = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    else:
        url = make_url(f"sqlite:///{tmp_path / 'calendar.sqlite'}")

    engine = create_engine(url)
    if request.param == "sqlite":
        @event.listens_for(engine, "connect")
        def foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")

    try:
        command.upgrade(build_alembic_config(url.render_as_string(hide_password=False)), "head")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        yield engine
    finally:
        engine.dispose()
        if admin is not None:
            try:
                with admin.begin() as connection:
                    connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            finally:
                admin.dispose()


def _seed(engine):
    """Commit only independent DWD fixtures, leaving the calendar caller fresh."""
    raw = item(payload={"start_date": "2026-11-05", "end_date": "2026-11-05"})
    bindings = []
    with Session(engine) as session:
        for version in ("a" * 64, "b" * 64):
            fact = add_fact(session, raw, version=version)
            context = session.get(NewsItemContext, fact.id)
            bindings.append({
                "dwd_fact_id": fact.id,
                "dwd_context_id": context.news_fact_id,
                "version_sha256": fact.version_sha256,
                "context_sha256": context.context_sha256,
                "duplicate_key": fact.duplicate_key,
                "source_id": fact.source_id,
                "producer_run_id": fact.producer_run_id,
                "source_record_id": fact.source_record_id,
                "source_key": fact.source_key,
            })
        session.commit()
    payload = {
        "status": "available", "source_key": "official_calendar", "feed_key": "upcoming_events",
        "as_of": NOW.isoformat(), "window_start_date": "2026-11-03", "window_end_date": "2026-11-17",
        "horizon_days": 14, "time_precision": "day",
        "events": [{
            "event_id": raw.duplicate_key, "event_type": "fomc_meeting", "title": "FOMC meeting",
            "start_date": "2026-11-05", "end_date": "2026-11-05",
            "source_refs": [{"source_ref": "official:fomc"}],
        }],
    }
    return dict(
        payload=payload, source_bindings={raw.duplicate_key: bindings}, run_id="run-1",
        business_date=date(2026, 11, 3), request_id="calendar-request", requested_at=NOW,
    )


def _counts(session):
    return tuple(session.scalar(select(func.count()).select_from(table)) for table in TABLES)


@pytest.mark.parametrize("duplicates", (False, True))
def test_nonempty_initial_insert_has_final_validated_count_and_exact_hashes(store, duplicates):
    kwargs = _seed(store)
    key = kwargs["payload"]["events"][0]["event_id"]
    expected = deepcopy(kwargs["source_bindings"][key])
    if duplicates:
        kwargs["source_bindings"][key] += deepcopy(expected)
        # Alias spelling and omitted optional hashes still identify the same DWD version.
        kwargs["source_bindings"]["official:fomc"] = {
            "fact_id": expected[0]["dwd_fact_id"], "context_id": expected[0]["dwd_context_id"],
        }
    statements = []

    def record(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement.lstrip().upper())

    event.listen(store, "before_cursor_execute", record)
    try:
        with Session(store) as session:
            outcome = persist_calendar_snapshot(session, **kwargs)
            assert outcome.status == "ready"
            header = session.get(CalendarResult, outcome.result_id)
            rows = session.scalars(select(CalendarSourceBinding).order_by(CalendarSourceBinding.dwd_fact_id)).all()
            assert header.event_count == 1
            assert header.source_binding_count == len(rows) == 2
            assert _counts(session) == (1, 1, 2, 1)
            for row, supplied in zip(rows, expected, strict=True):
                for field, value in supplied.items():
                    assert getattr(row, field) == value
                exact = {
                    "fact_id": row.dwd_fact_id, "context_id": row.dwd_context_id,
                    **{field: getattr(row, field) for field in (
                        "source_id", "producer_run_id", "duplicate_key", "source_record_id",
                        "version_sha256", "context_sha256", "source_key", "source_type", "feed_key",
                        "source_url", "reference", "raw_path", "parsed_path", "source_ref",
                    )},
                    "retrieved_at": row.retrieved_at.isoformat(),
                }
                encoded = json.dumps(exact, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                assert row.binding_hash == sha256(encoded.encode()).hexdigest()
            session.commit()
        with Session(store) as session:
            assert _counts(session) == (1, 1, 2, 1)
    finally:
        event.remove(store, "before_cursor_execute", record)
    assert not any(statement.startswith("UPDATE CALENDAR_") for statement in statements)


def test_replay_and_identity_conflict_leave_original_intact(store):
    kwargs = _seed(store)
    with Session(store) as session:
        first = persist_calendar_snapshot(session, **kwargs)
        replay = persist_calendar_snapshot(session, **kwargs)
        assert replay.replayed and replay.result_id == first.result_id and replay.event_seq == first.event_seq
        changed = deepcopy(kwargs)
        changed["payload"]["events"][0]["title"] = "Changed content"
        with pytest.raises(CalendarPersistenceError, match="CALENDAR_RESULT_IDENTITY_CONFLICT"):
            persist_calendar_snapshot(session, **changed)
        assert _counts(session) == (1, 1, 2, 1)
        assert session.get(CalendarResult, first.result_id).content_hash == first.content_hash
        session.commit()


@pytest.mark.parametrize("candidate", ("replacement", "duplicate", "source_ref_duplicate"))
@pytest.mark.parametrize(("field", "value", "reason"), (
    ("source_id", 999999, "SOURCE_ID_MISMATCH"),
    ("producer_run_id", 999999, "PRODUCER_MISMATCH"),
    ("source_record_id", "wrong-record", "RECORD_ID_MISMATCH"),
    ("source_key", "wrong-source", "SOURCE_KEY_MISMATCH"),
    ("dwd_fact_id", 999999, "DWD_MISSING"),
    ("dwd_context_id", "other", "PARENT_MISMATCH"),
    ("duplicate_key", "wrong-event", "DUPLICATE_KEY_MISMATCH"),
    ("version_sha256", "c" * 64, "VERSION_MISMATCH"),
    ("context_sha256", "c" * 64, "CONTEXT_VERSION_MISMATCH"),
))
def test_committed_replay_validates_every_binding_and_preserves_caller(store, candidate, field, value, reason):
    kwargs = _seed(store)
    with Session(store) as session:
        first = persist_calendar_snapshot(session, **kwargs)
        session.commit()

    invalid = deepcopy(kwargs)
    key = kwargs["payload"]["events"][0]["event_id"]
    # Use a different exact context for the second fact, not a missing context.
    if value == "other":
        value = kwargs["source_bindings"][key][0]["dwd_context_id"]
    bad = {**invalid["source_bindings"][key][1], field: value}
    if candidate == "replacement":
        invalid["source_bindings"][key][1] = bad
    elif candidate == "duplicate":
        invalid["source_bindings"][key].append(bad)
    else:
        invalid["source_bindings"]["official:fomc"] = bad

    def stored_rows(session):
        # Compare every stored column, including all publication/provenance data.
        return tuple(
            session.execute(select(*model.__table__.columns).order_by(*model.__table__.primary_key)).all()
            for model in TABLES
        )

    with Session(store) as session:
        original = stored_rows(session)
        marker = SourceDimension(source_key="replay-caller-kept", source_type="fixture")
        session.add(marker)
        for publish in (False, True):
            for request_id in (kwargs["request_id"], "rejected-replay-request"):
                with pytest.raises(CalendarPersistenceError, match=reason):
                    persist_calendar_snapshot(session, **{**invalid, "request_id": request_id}, publish=publish)
                assert session.is_active and _counts(session) == (1, 1, 2, 1)
                assert stored_rows(session) == original
                assert session.get(SourceDimension, marker.id) is marker

        replay = persist_calendar_snapshot(session, **kwargs)
        assert replay.replayed and replay.result_id == first.result_id and replay.event_seq == first.event_seq
        assert stored_rows(session) == original
        session.add(SourceDimension(source_key="replay-caller-continued", source_type="fixture"))
        session.commit()

    with Session(store) as session:
        assert stored_rows(session) == original
        for source_key in ("replay-caller-kept", "replay-caller-continued"):
            assert session.scalar(select(SourceDimension).where(SourceDimension.source_key == source_key))


@pytest.mark.parametrize(("field", "value", "reason"), (
    (None, None, "BINDING_MISSING"),
    ("dwd_fact_id", 999999, "DWD_MISSING"),
    ("dwd_context_id", "other", "PARENT_MISMATCH"),
    ("duplicate_key", "wrong-event", "DUPLICATE_KEY_MISMATCH"),
    ("version_sha256", "c" * 64, "VERSION_MISMATCH"),
    ("context_sha256", "c" * 64, "CONTEXT_VERSION_MISMATCH"),
    ("source_id", 999999, "SOURCE_ID_MISMATCH"),
    ("producer_run_id", 999999, "PRODUCER_MISMATCH"),
    ("source_record_id", "wrong-record", "RECORD_ID_MISMATCH"),
))
def test_invalid_binding_rolls_back_only_snapshot_and_caller_can_continue(store, field, value, reason):
    kwargs = _seed(store)
    invalid = deepcopy(kwargs)
    key = kwargs["payload"]["events"][0]["event_id"]
    if field is None:
        invalid["source_bindings"] = {}
    else:
        if value == "other":
            value = invalid["source_bindings"][key][0]["dwd_context_id"]
        invalid["source_bindings"][key][1][field] = value
    with Session(store) as session:
        # begin_nested flushes pending caller work; failure must preserve it.
        marker = SourceDimension(source_key="caller-kept", source_type="fixture")
        session.add(marker)
        with pytest.raises(CalendarPersistenceError, match=reason):
            persist_calendar_snapshot(session, **invalid)
        assert session.is_active and _counts(session) == (0, 0, 0, 0)
        assert session.get(SourceDimension, marker.id) is marker
        assert persist_calendar_snapshot(session, **kwargs).status == "ready"
        session.commit()
    with Session(store) as session:
        assert session.scalar(select(SourceDimension).where(SourceDimension.source_key == "caller-kept"))
        assert _counts(session) == (1, 1, 2, 1)


def test_invalid_duplicate_cannot_hide_behind_valid_binding(store):
    kwargs = _seed(store)
    key = kwargs["payload"]["events"][0]["event_id"]
    duplicate = {**kwargs["source_bindings"][key][0], "source_id": 999999}
    kwargs["source_bindings"][key].append(duplicate)
    with Session(store) as session:
        with pytest.raises(CalendarPersistenceError, match="SOURCE_ID_MISMATCH"):
            persist_calendar_snapshot(session, **kwargs)
        assert _counts(session) == (0, 0, 0, 0)


@pytest.mark.parametrize("pending_caller_write", (False, True))
@pytest.mark.parametrize("publish", (False, True))
def test_caller_rollback_removes_complete_snapshot(store, pending_caller_write, publish):
    kwargs = _seed(store)
    with Session(store) as session:
        if pending_caller_write:
            session.add(SourceDimension(source_key="caller-rollback", source_type="fixture"))
        outcome = persist_calendar_snapshot(session, **kwargs, publish=publish)
        assert outcome.authorized is publish
        assert _counts(session) == (1, 1, 2, int(publish))
        session.rollback()
    with Session(store) as session:
        assert _counts(session) == (0, 0, 0, 0)
        assert session.scalar(select(SourceDimension).where(SourceDimension.source_key == "caller-rollback")) is None


def test_caller_savepoint_remains_caller_owned(store):
    kwargs = _seed(store)
    with Session(store) as session:
        marker = SourceDimension(source_key="outside-caller-savepoint", source_type="fixture")
        session.add(marker)
        session.flush()
        caller_savepoint = session.begin_nested()
        persist_calendar_snapshot(session, **kwargs)
        assert caller_savepoint.is_active
        caller_savepoint.rollback()
        assert _counts(session) == (0, 0, 0, 0)
        assert session.get(SourceDimension, marker.id) is marker
        session.commit()
    with Session(store) as session:
        assert _counts(session) == (0, 0, 0, 0)
        assert session.scalar(select(SourceDimension).where(
            SourceDimension.source_key == "outside-caller-savepoint"
        ))


def test_each_event_requires_its_own_exact_binding(store):
    kwargs = _seed(store)
    extra = deepcopy(kwargs["payload"]["events"][0])
    extra["event_id"] = "missing-event"
    kwargs["payload"]["events"].append(extra)
    with Session(store) as session:
        with pytest.raises(CalendarPersistenceError, match="CALENDAR_SOURCE_BINDING_MISSING"):
            persist_calendar_snapshot(session, **kwargs)
        assert _counts(session) == (0, 0, 0, 0)


def test_header_counts_bindings_across_multiple_events(store):
    kwargs = _seed(store)
    extra = deepcopy(kwargs["payload"]["events"][0])
    extra["event_id"] = "second-event"
    kwargs["payload"]["events"].append(extra)
    with Session(store) as session:
        raw = item(payload={"start_date": "2026-11-05", "end_date": "2026-11-05"})
        raw = replace(raw, duplicate_key=extra["event_id"])
        fact = add_fact(session, raw)
        kwargs["source_bindings"][extra["event_id"]] = {"fact_id": fact.id, "context_id": fact.id}
        outcome = persist_calendar_snapshot(session, **kwargs)
        header = session.get(CalendarResult, outcome.result_id)
        assert header.event_count == 2 and header.source_binding_count == 3
        assert _counts(session) == (1, 2, 3, 1)
        session.commit()


def test_late_database_failure_rolls_back_snapshot_not_caller(store, monkeypatch):
    import database.queries.calendar_results as queries

    kwargs = _seed(store)
    # Force a publication UUID conflict after the result, events and bindings were flushed.
    repeated = uuid4()
    with Session(store) as session:
        session.add(CalendarPublicationEvent(
            id=str(repeated), business_date=date(2026, 11, 3), request_id="earlier", run_id="earlier",
            requested_at=NOW, status="pending",
        ))
        session.flush()
        identifiers = iter([uuid4() for _ in range(4)] + [repeated])
        monkeypatch.setattr(queries, "uuid4", lambda: next(identifiers))
        with pytest.raises(IntegrityError):
            persist_calendar_snapshot(session, **kwargs)
        assert session.is_active and _counts(session) == (0, 0, 0, 1)
        monkeypatch.setattr(queries, "uuid4", uuid4)
        persist_calendar_snapshot(session, **kwargs)
        assert _counts(session) == (1, 1, 2, 2)
        session.commit()


def test_direct_updates_and_deletes_still_rejected_for_every_calendar_table(store):
    kwargs = _seed(store)
    with Session(store) as session:
        persist_calendar_snapshot(session, **kwargs)
        session.commit()
    for model in TABLES:
        table = model.__tablename__
        for statement in (f"UPDATE {table} SET run_id=run_id" if model in {CalendarResult, CalendarPublicationEvent}
                          else f"UPDATE {table} SET result_id=result_id", f"DELETE FROM {table}"):
            with pytest.raises(DBAPIError, match="typed calendar results are immutable"):
                with store.begin() as connection:
                    connection.execute(text(statement))
    with Session(store) as session:
        assert _counts(session) == (1, 1, 2, 1)


def test_empty_snapshot_has_zero_bindings_without_updates(store):
    kwargs = _seed(store)
    kwargs["payload"]["events"] = []
    kwargs["source_bindings"] = {}
    with Session(store) as session:
        outcome = persist_calendar_snapshot(session, **kwargs)
        assert session.get(CalendarResult, outcome.result_id).source_binding_count == 0
        assert _counts(session) == (1, 0, 0, 1)
        session.commit()
