from datetime import UTC, date, datetime
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from apps.api.routes import macro_routes
from apps.api.services.liquidity_read_model_service import LiquidityReadError, get_liquidity_read_model
from apps.features.macro.liquidity_projection import build_liquidity_projection
from database.migrations.runtime import build_alembic_config
from database.models.task import ensure_task_tables
from database.queries.macro_results import load_macro_result
from database.queries.macro_serving import persist_liquidity_view, persist_macro_publication
from tests.api.test_macro_api import _seed_published_market


@pytest.fixture
def store(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 'liquidity-reader.sqlite'}"
    command.upgrade(build_alembic_config(url), "head")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    ensure_task_tables(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def postgres_reader_store():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL required for PG isolation")
    url = make_url(supplied)
    if url.port != 55449:
        pytest.skip("liquidity reader isolation requires dedicated PostgreSQL port 55449")
    schema = f"liquidity_reader_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    engine = create_engine(target)
    try:
        command.upgrade(build_alembic_config(target.render_as_string(hide_password=False)), "head")
        ensure_task_tables(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.dispose()


def test_market_reader_does_not_rebuild_view_for_old_result(store):
    _seed_published_market(store)
    with Session(store, expire_on_commit=False) as session:
        view = get_liquidity_read_model(session, research_first=False)
        assert view["status"] == "unavailable"
        assert view["reason"] == "liquidity_view_missing"
        assert view["groups"] == {}


def test_research_first_reader_keeps_unknown_interpretation_boundary(store):
    # This shape assertion documents the explicit unavailable contract used
    # when there is no registered publication at all.
    with Session(store) as session:
        view = get_liquidity_read_model(session, research_first=True)
        assert view["status"] == "unavailable"
        assert view["reason"] == "publication_missing"
        assert view["interpretation"]["status"] == "unknown"


def test_market_reader_returns_only_persisted_exact_view(store):
    identity = _seed_published_market(store)
    with Session(store, expire_on_commit=False) as session:
        typed = load_macro_result(session, identity["result_id"])
        persist_liquidity_view(
            session,
            result_id=identity["result_id"],
            view=build_liquidity_projection(typed),
            generated_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        )
        session.commit()
    with Session(store, expire_on_commit=False) as session:
        view = get_liquidity_read_model(session, research_first=False)
        assert view["result_id"] == identity["result_id"]
        assert view["channel"] == "market"
        assert view["status"] == "unavailable"


def test_research_preference_fallback_reports_actual_market_identity(store):
    identity = _seed_published_market(store)
    with Session(store, expire_on_commit=False) as session:
        typed = load_macro_result(session, identity["result_id"])
        persist_liquidity_view(
            session,
            result_id=identity["result_id"],
            view=build_liquidity_projection(typed),
            generated_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        )
        session.commit()
    with Session(store, expire_on_commit=False) as session:
        view = get_liquidity_read_model(session, research_first=True)
        assert view["research_first"] is True
        assert view["channel"] == "market"
        assert view["snapshot_id"] == identity["feature_id"]
        assert view["page_layer"] == "market"


def test_newer_failed_market_publication_blocks_older_ready_view(store):
    identity = _seed_published_market(store)
    with Session(store, expire_on_commit=False) as session:
        typed = load_macro_result(session, identity["result_id"])
        persist_liquidity_view(
            session,
            result_id=identity["result_id"],
            view=build_liquidity_projection(typed),
            generated_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        )
        persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="newer-failed-run",
            requested_at=datetime(2026, 10, 31, 13, tzinfo=UTC),
            analysis_cutoff=datetime(2026, 10, 31, 13, tzinfo=UTC),
            status="failed",
            reason="synthetic latest failure",
        )
        session.commit()
    with Session(store, expire_on_commit=False) as session:
        with pytest.raises(LiquidityReadError, match="publication_blocked"):
            get_liquidity_read_model(session, research_first=False)


def test_schema_not_ready_is_http_503(store, monkeypatch):
    from apps.api.services import liquidity_read_model_service

    def unavailable(*_args, **_kwargs):
        raise LiquidityReadError("schema_not_ready")

    monkeypatch.setattr(liquidity_read_model_service, "get_liquidity_read_model", unavailable)
    with Session(store) as session:
        with pytest.raises(HTTPException) as error:
            macro_routes._liquidity_view(session, research_first=False)
    assert error.value.status_code == 503
    assert error.value.detail == {"reason": "schema_not_ready"}


def test_connection_bound_caller_uncommitted_publication_is_not_visible(postgres_reader_store):
    identity = _seed_published_market(postgres_reader_store)
    with Session(postgres_reader_store, expire_on_commit=False) as session:
        typed = load_macro_result(session, identity["result_id"])
        persist_liquidity_view(
            session,
            result_id=identity["result_id"],
            view=build_liquidity_projection(typed),
            generated_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        )
        session.commit()

    connection = postgres_reader_store.connect()
    outer = connection.begin()
    writer = Session(bind=connection, expire_on_commit=False)
    try:
        persist_macro_publication(
            writer,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="uncommitted-liquidity-failure",
            requested_at=datetime(2026, 10, 31, 13, tzinfo=UTC),
            analysis_cutoff=datetime(2026, 10, 31, 13, tzinfo=UTC),
            status="failed",
            reason="uncommitted synthetic failure",
        )
        view = get_liquidity_read_model(writer, research_first=False)
        assert view["result_id"] == identity["result_id"]
        assert view["snapshot_id"] == identity["feature_id"]
        assert view["page_layer"] == "market"
    finally:
        writer.close()
        if connection.in_transaction():
            outer.rollback()
        connection.close()
