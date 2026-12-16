"""Typed macro read-model integrity and no-legacy-fallback coverage."""

from __future__ import annotations

import os
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from apps.api.routes import macro_routes
from apps.api.services import macro_service
from database.migrations.runtime import build_alembic_config
from database.models.task import ensure_task_tables
from database.queries.macro_serving import persist_macro_publication
from tests.api.test_macro_api import _seed_published_market, _seed_published_research


NOW = datetime(2026, 10, 31, 12, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 'macro-read.sqlite'}"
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
        pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL required for optional PG isolation")
    url = make_url(supplied)
    if url.port != 55449:
        pytest.skip("macro reader isolation requires dedicated PostgreSQL port 55449")
    schema = f"macro_reader_{uuid4().hex}"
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


def _patch_reader(monkeypatch: pytest.MonkeyPatch, store):
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    monkeypatch.setattr(macro_routes, "get_market_macro_latest", macro_service.get_market_macro_latest)


def test_typed_latest_never_reads_legacy_files_or_builders(store, monkeypatch):
    identity = _seed_published_market(store)
    _patch_reader(monkeypatch, store)
    monkeypatch.setattr(Path, "read_text", lambda *_args, **_kwargs: pytest.fail("typed GET read a file"))
    monkeypatch.setattr(macro_service, "_PROJECT_ROOT", Path("/definitely/not/a-runtime-root"))
    result = macro_service.get_macro_latest()
    assert result["result_id"] == identity["result_id"]
    assert result["snapshot_id"] == identity["feature_id"]
    assert result["source"] == "registered_macro_feature_snapshot"


def test_indicator_sources_follow_exact_result_inputs_without_mutating_document(store, monkeypatch):
    from database.queries.macro_serving import read_macro_document

    identity = _seed_published_market(store)
    _patch_reader(monkeypatch, store)
    with Session(store) as session:
        original = read_macro_document(session, result_id=identity["result_id"], document_kind="snapshot")
        before = json.dumps(original.body, sort_keys=True)
    result = macro_service.get_market_macro_latest()
    nominal = result["indicators"]["US10Y"]["source_refs"]
    assert len(nominal) == 1
    assert nominal[0]["symbol"] == "DGS10"
    assert nominal[0]["observation_date"] == "2026-10-31"
    assert nominal[0]["source"] == "fred"
    assert nominal[0]["source_url"]
    assert len(nominal[0]["version_sha256"]) == 64
    components = result["indicators"]["REAL_10Y"]["source_refs"]
    assert {ref["symbol"] for ref in components} == {"DGS10", "T10YIE"}
    assert {ref["role"] for ref in components} == {"component"}
    assert {ref["observation_date"] for ref in components} == {"2026-10-31"}
    with Session(store) as session:
        unchanged = read_macro_document(session, result_id=identity["result_id"], document_kind="snapshot")
        assert json.dumps(unchanged.body, sort_keys=True) == before


def test_tampered_typed_document_does_not_fallback_to_old_ready(store, monkeypatch):
    _seed_published_market(store)
    from database.queries import macro_serving

    def tampered_reader(session, **kwargs):
        raise macro_serving.MacroServingError("document_hash_mismatch", "synthetic tampered document")

    monkeypatch.setattr(macro_serving, "read_macro_document", tampered_reader)
    _patch_reader(monkeypatch, store)
    with pytest.raises(macro_service.MacroReadError, match="document_hash_mismatch"):
        macro_service.get_macro_latest()


def test_research_identity_requires_exact_final_parent_and_typed_hash(store, monkeypatch):
    identity = _seed_published_research(store)
    _patch_reader(monkeypatch, store)
    result = macro_service.get_macro_latest()
    assert result["source"] == "registered_research_snapshot"
    assert result["snapshot_id"] == identity["research_snapshot_id"]
    assert result["facts_status"] == "available"


def test_database_unavailable_is_503_and_does_not_use_legacy_readers(store, monkeypatch):
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: None)
    monkeypatch.setattr(macro_routes, "get_market_macro_latest", macro_service.get_market_macro_latest)
    from apps.api.main import app
    response = TestClient(app).get("/api/market/macro/latest")
    assert response.status_code == 503


def test_manual_undated_task_does_not_create_current_publication():
    # Production behavior is covered by the worker chain test; retain this
    # direct contract assertion without constructing a filesystem artifact.
    from apps.worker.pipelines.macro_persistence import task_context
    from database.models.task import TaskRun, TaskStatus

    engine = create_engine("sqlite://")
    ensure_task_tables(engine)
    with Session(engine) as session:
        run = TaskRun(name="premarket", status=TaskStatus.success)
        session.add(run)
        session.flush()
        assert task_context(session, str(run.id)) is None
    engine.dispose()


def test_postgres_reader_isolation_preserves_caller_transaction(postgres_reader_store):
    identity = _seed_published_market(postgres_reader_store)
    connection = postgres_reader_store.connect()
    outer = connection.begin()
    try:
        writer = Session(bind=connection, expire_on_commit=False)
        persist_macro_publication(
            writer,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id=f"uncommitted-{uuid4()}",
            requested_at=NOW + timedelta(seconds=1),
            analysis_cutoff=NOW + timedelta(seconds=1),
            status="failed",
            reason="synthetic uncommitted failure",
        )
        assert connection.in_transaction()
        with Session(postgres_reader_store, expire_on_commit=False) as observer:
            assert macro_service.get_market_macro_latest(db=observer)["result_id"] == identity["result_id"]
        writer.close()
        outer.rollback()
    finally:
        if connection.in_transaction():
            outer.rollback()
        connection.close()
    with Session(postgres_reader_store, expire_on_commit=False) as observer:
        assert macro_service.get_market_macro_latest(db=observer)["result_id"] == identity["result_id"]
