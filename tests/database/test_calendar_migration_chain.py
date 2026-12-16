"""Real Alembic chain/transaction checks; never substitute metadata.create_all."""

from __future__ import annotations

import os
from collections import defaultdict
from uuid import uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from apps.api.services.page_calendar_read_model_service import get_calendar_summary
from database.migrations.runtime import build_alembic_config
from database.models.calendar_results import (
    CalendarEvent,
    CalendarPublicationEvent,
    CalendarResult,
    CalendarResultBase,
    CalendarSourceBinding,
)
from database.models.fedwatch_results import FedWatchResultBase
from database.models.flow_results import FlowResultAttempt, FlowResultBase
from database.models.macro_results import MacroResultBase
from database.models.technical_results import TechnicalPublication, TechnicalResultBase
from database.models.warehouse_news import NewsItemContext
from database.queries.calendar_results import append_calendar_publication_pending
from tests.api.test_calendar_read_model import DAY, NOW, save_calendar
from tests.data_layer.test_news_warehouse_context import add_fact, item


HEAD = "20261103_0030"
PARENT = "20261103_0027"
CALENDAR = set(CalendarResultBase.metadata.tables)
FLOW = set(FlowResultBase.metadata.tables)
TECHNICAL = set(TechnicalResultBase.metadata.tables)
UPSTREAM = set(MacroResultBase.metadata.tables) | set(FedWatchResultBase.metadata.tables)
ALL_TYPED = UPSTREAM | FLOW | TECHNICAL | CALENDAR


@pytest.fixture(params=["sqlite", "postgresql"])
def migration_store(request, tmp_path):
    admin = None
    schema = None
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'migration.sqlite'}"
        engine = create_engine(url)
        event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    else:
        supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
        if not supplied:
            pytest.skip("ANALYSIS_MEMORY_POSTGRES_URL absent; optional isolated PG chain not run")
        base = make_url(supplied)
        # This task only authorizes the parent's independent test instance.
        if base.get_backend_name() != "postgresql" or base.port != 55449 or base.host not in {"127.0.0.1", "localhost", "::1"}:
            pytest.fail("optional PostgreSQL must be the independent localhost:55449 instance")
        schema = f"calendar_chain_{uuid4().hex}"
        admin = create_engine(base)
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        target = base.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
        url = target.render_as_string(hide_password=False)
        engine = create_engine(target)
    try:
        yield engine, build_alembic_config(url)
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin.dispose()


def _versions(engine):
    with engine.connect() as connection:
        return set(connection.scalars(text("SELECT version_num FROM alembic_version")))


def _triggers(engine):
    guards = defaultdict(set)
    with engine.connect() as connection:
        if engine.dialect.name == "sqlite":
            for table, sql in connection.execute(text("SELECT tbl_name, sql FROM sqlite_master WHERE type='trigger'")):
                for operation in ("UPDATE", "DELETE"):
                    if f"BEFORE {operation}" in sql.upper():
                        guards[table].add(operation)
        else:
            for table, operation in connection.execute(text(
                "SELECT event_object_table, event_manipulation FROM information_schema.triggers "
                "WHERE trigger_schema = current_schema()"
            )):
                guards[table].add(operation)
    return dict(guards)


def test_actual_upgrade_dependencies_domain_tables_and_empty_roundtrip(migration_store):
    engine, config = migration_store
    script = ScriptDirectory.from_config(config)
    assert script.get_revision(HEAD).down_revision == "20261103_0029"
    assert script.get_revision("20261103_0029").down_revision == "20261103_0028"
    assert script.get_revision("20261103_0028").down_revision == PARENT
    command.upgrade(config, PARENT)
    baseline = set(inspect(engine).get_table_names())
    assert UPSTREAM <= baseline
    assert not (FLOW | TECHNICAL | CALENDAR) & baseline
    for revision, added in (("20261103_0028", FLOW), ("20261103_0029", TECHNICAL), (HEAD, CALENDAR)):
        before = set(inspect(engine).get_table_names())
        command.upgrade(config, revision)
        assert set(inspect(engine).get_table_names()) - before == added
        assert _versions(engine) == {revision}
    inspector = inspect(engine)
    assert ALL_TYPED <= set(inspector.get_table_names())
    for metadata in (FlowResultBase.metadata, TechnicalResultBase.metadata, CalendarResultBase.metadata):
        for name, table in metadata.tables.items():
            assert {col["name"] for col in inspector.get_columns(name)} == set(table.columns.keys())
    guards = _triggers(engine)
    assert all(guards[name] == {"UPDATE", "DELETE"} for name in ALL_TYPED)
    command.downgrade(config, PARENT)
    assert set(inspect(engine).get_table_names()) == baseline
    assert _versions(engine) == {PARENT}
    command.upgrade(config, HEAD)
    assert ALL_TYPED <= set(inspect(engine).get_table_names())
    assert _triggers(engine) == guards


def test_migrated_calendar_exact_source_rows_and_all_immutable_guards(migration_store):
    engine, config = migration_store
    command.upgrade(config, HEAD)
    with Session(engine) as db:
        _seed_final_calendar_rows(db)
        db.commit()
        result = get_calendar_summary(session=db, now=NOW)
        assert result["status"] == "available" and result["events"][0]["title"] == "FOMC meeting"
        # A known publication timestamp cannot fill a missing source timestamp.
        assert result["generated_at"] == NOW.isoformat()
        assert result["events"][0]["source_refs"][0].get("retrieved_at") is None
    for name in sorted(CALENDAR):
        table = CalendarResultBase.metadata.tables[name]
        pk = next(iter(table.primary_key.columns)).name
        with engine.connect() as connection:
            assert connection.scalar(text(f'SELECT count(*) FROM "{name}"')) == 1
        for statement in (f'UPDATE "{name}" SET "{pk}" = "{pk}"', f'DELETE FROM "{name}"'):
            with pytest.raises(IntegrityError, match="immutable"):
                with engine.begin() as connection:
                    connection.execute(text(statement))
        with engine.connect() as connection:
            assert connection.scalar(text(f'SELECT count(*) FROM "{name}"')) == 1


def test_real_producer_can_persist_through_migrated_immutable_schema(migration_store):
    """The producer must insert final counts before flushing immutable rows."""
    engine, config = migration_store
    command.upgrade(config, HEAD)
    with Session(engine) as db:
        save_calendar(db)
        db.commit()
        assert get_calendar_summary(session=db, now=NOW)["status"] == "available"


def _seed_final_calendar_rows(db):
    """Synthetic final rows for independent read/DDL checks, not producer proof.

    Use only INSERTs with the final counts and real fixture DWD identities.
    The production DAO is separately exercised by the integration gate above.
    """
    raw = item(payload={"start_date": DAY.isoformat(), "end_date": DAY.isoformat()})
    fact = add_fact(db, raw)
    context = db.get(NewsItemContext, fact.id)
    result_id, event_id = str(uuid4()), str(uuid4())
    fingerprint = "a" * 64
    db.add(CalendarResult(
        result_id=result_id, business_date=DAY, run_id="fixture", requested_at=NOW, as_of=NOW,
        schema_version="fixture.v1", rule_version="fixture.v1", source_key="official_calendar",
        feed_key="upcoming_events", source_keys=[fact.source_key], source_refs=[],
        window_start_date=DAY, window_end_date=DAY, horizon_days=0, time_precision="day",
        status="ready", event_count=1, source_binding_count=1,
        identity_hash=fingerprint, content_hash=fingerprint, persisted_at=NOW,
    ))
    db.flush()
    db.add(CalendarEvent(
        id=event_id, result_id=result_id, event_id=fact.duplicate_key, event_type="fomc_meeting",
        title="FOMC meeting", start_date=DAY, end_date=DAY, is_sep=False, event_status="scheduled",
        verification_status="official_confirmed", time_precision="day", time_status="unavailable",
        content_hash=fingerprint,
    ))
    db.flush()
    db.add(CalendarSourceBinding(
        id=str(uuid4()), result_id=result_id, event_id=event_id, source_ref=fact.duplicate_key,
        dwd_fact_id=fact.id, dwd_context_id=context.news_fact_id, source_id=fact.source_id,
        producer_run_id=fact.producer_run_id, duplicate_key=fact.duplicate_key,
        source_record_id=fact.source_record_id, version_sha256=fact.version_sha256,
        context_sha256=context.context_sha256, source_key=fact.source_key, source_type=fact.source_type,
        feed_key=fact.feed_key, source_url=fact.url, reference=fact.url,
        raw_path=fact.raw_path, parsed_path=fact.parsed_path, retrieved_at=None, binding_hash=fingerprint,
    ))
    db.flush()
    db.add(CalendarPublicationEvent(
        id=str(uuid4()), business_date=DAY, request_id="fixture", run_id="fixture", requested_at=NOW,
        status="ready", result_id=result_id, identity_hash=fingerprint, content_hash=fingerprint,
    ))
    db.flush()


def _seed_guard_row(db, domain):
    if domain == "calendar":
        _seed_final_calendar_rows(db)
    elif domain == "technical":
        db.add(TechnicalPublication(
            id=str(uuid4()), channel="market", asset="XAUUSD", timeframe="1d", trade_date=DAY,
            run_id="fixture", requested_at=NOW, analysis_cutoff=NOW, status="pending",
        ))
    else:
        db.add(FlowResultAttempt(
            attempt_id=str(uuid4()), flow_kind="cot", semantic_key="fixture", publication_channel="market",
            status="failed", reason="fixture_failure", attempted_at=NOW,
        ))
    db.commit()


@pytest.mark.parametrize("domain,pattern,populated", [
    ("calendar", "calendar_results_downgrade_refused_populated", "calendar_result"),
    ("technical", "refusing to downgrade populated typed technical results", "technical_publication"),
    ("flow", "refusing destructive downgrade of populated 0028 flow result tables", "flow_result_attempt"),
])
def test_populated_downgrade_refusal_rolls_back_entire_chain(migration_store, domain, pattern, populated):
    engine, config = migration_store
    command.upgrade(config, HEAD)
    with Session(engine) as db:
        _seed_guard_row(db, domain)
    names = set(inspect(engine).get_table_names())
    guards = _triggers(engine)
    # For flow, 0030 AND 0029 first drop their empty tables. The later 0028
    # refusal must roll back those DDLs as well as the Alembic version changes.
    with pytest.raises(RuntimeError, match=pattern):
        command.downgrade(config, PARENT)
    assert set(inspect(engine).get_table_names()) == names
    assert _versions(engine) == {HEAD}
    assert _triggers(engine) == guards
    with engine.connect() as connection:
        assert connection.scalar(text(f'SELECT count(*) FROM "{populated}"')) == 1
    # The restored calendar schema is usable, not merely present in the catalog.
    with Session(engine) as db:
        append_calendar_publication_pending(db, business_date=DAY, run_id="after-refusal",
                                            request_id="after-refusal", requested_at=NOW)
        db.commit()


def test_migrated_reader_connection_isolation_and_sql_failure(migration_store, monkeypatch):
    engine, config = migration_store
    command.upgrade(config, HEAD)
    with Session(engine) as db:
        _seed_final_calendar_rows(db)
        db.commit()
    with engine.connect() as connection:
        with Session(connection) as caller:
            append_calendar_publication_pending(caller, business_date=DAY, run_id="uncommitted",
                                                request_id="uncommitted", requested_at=NOW)
            transaction = caller.get_transaction()
            assert get_calendar_summary(session=caller, now=NOW)["status"] == "available"
            # A real SQL error aborts PostgreSQL's transaction; it must belong
            # only to the reader, leaving the caller's pending insert usable.
            with monkeypatch.context() as patch:
                def fail(reader, **kwargs):
                    assert reader is not caller and reader.autoflush is False
                    reader.execute(text("SELECT * FROM nonexistent_calendar_test_table"))
                patch.setattr("database.queries.calendar_results.get_latest_calendar_read_model", fail)
                result = get_calendar_summary(session=caller, now=NOW)
            assert result["status"] == "unavailable" and result["reason"] == "dws_calendar_unavailable"
            assert caller.get_transaction() is transaction and transaction.is_active
            assert caller.scalar(text("SELECT 1")) == 1
            caller.commit()
    with Session(engine) as db:
        assert db.scalar(select(TechnicalPublication)) is None
        assert get_calendar_summary(session=db, now=NOW)["status"] == "unavailable"
