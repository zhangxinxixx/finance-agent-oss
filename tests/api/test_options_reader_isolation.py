"""Connection-bound caller isolation and calendar validation at the HTTP edge."""

import os
from datetime import date
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.routes import options_routes
from apps.api.services import options_service
from database.models.cme_results import CmeResultVersion
from database.models.engine import get_db
from database.queries.cme_readmodel import CmePublishedDocument


@pytest.fixture
def isolated_postgres():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit isolated PostgreSQL URL required")
    url = make_url(supplied)
    assert url.get_backend_name() == "postgresql"
    schema = "options_reader_" + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'CREATE TABLE "{schema}".reader_probe (value integer PRIMARY KEY)'))
    engine = create_engine(url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.mark.parametrize("bind_connection", [True, False])
def test_reader_sees_only_committed_data_without_flushing_or_ending_caller(isolated_postgres, monkeypatch, bind_connection):
    engine = isolated_postgres
    seen_pids = []
    def read(session, **kwargs):
        seen_pids.append(session.scalar(text("SELECT pg_backend_pid()")))
        values = list(session.scalars(text("SELECT value FROM reader_probe ORDER BY value")))
        return CmePublishedDocument("available", content={"values": values})
    monkeypatch.setattr(options_service, "read_cme_published_document", read)
    with engine.connect() as connection:
        with Session(bind=connection if bind_connection else engine) as caller:
            caller.execute(text("INSERT INTO reader_probe VALUES (7)"))
            caller_pid = caller.scalar(text("SELECT pg_backend_pid()"))
            pending = CmeResultVersion(id=str(uuid4()))  # invalid if accidentally flushed
            caller.add(pending)
            assert options_service.get_options_snapshot(db=caller) == {"values": []}
            assert seen_pids[-1] != caller_pid
            assert pending in caller.new and caller.in_transaction()
            with caller.no_autoflush:
                assert caller.scalar(text("SELECT value FROM reader_probe")) == 7
            caller.expunge(pending)
            caller.commit()
            assert options_service.get_options_snapshot(db=caller) == {"values": [7]}


def test_reader_missing_relation_does_not_abort_connection_bound_caller(isolated_postgres, monkeypatch):
    engine = isolated_postgres
    def missing_after_catalog_check(session, **kwargs):
        # A relation can disappear between catalog inspection and its SELECT.
        return session.execute(text("SELECT * FROM missing_serving_relation"))
    monkeypatch.setattr(options_service, "read_cme_published_document", missing_after_catalog_check)
    with engine.connect() as connection, connection.begin():
        with Session(bind=connection) as caller:
            caller.execute(text("INSERT INTO reader_probe VALUES (9)"))
            with pytest.raises(options_service.CmeOptionsReadError) as exc:
                options_service.get_options_snapshot(db=caller)
            assert exc.value.status_code == 503 and exc.value.reason == "database_unavailable"
            assert connection.in_transaction()
            assert caller.scalar(text("SELECT value FROM reader_probe")) == 9
            assert caller.scalar(text("SELECT 1")) == 1


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    app = FastAPI()
    app.include_router(options_routes.router)
    def dependency():
        with Session(engine) as session:
            yield session
    app.dependency_overrides[get_db] = dependency
    with TestClient(app) as instance:
        yield instance
    engine.dispose()


@pytest.mark.parametrize("path", ["snapshot", "decision", "report", "visual-report"])
@pytest.mark.parametrize("invalid", ["not-a-date", "2026-02-30", "2026-13-01"])
def test_invalid_calendar_date_returns_422_before_any_document_read(client, monkeypatch, path, invalid):
    def forbidden(*args, **kwargs):
        raise AssertionError("invalid date must not reach the reader")
    for name in ("get_options_snapshot", "get_options_decision", "get_options_report_md", "get_options_visual_report_html"):
        monkeypatch.setattr(options_routes, name, forbidden)
    assert client.get(f"/api/options/{path}", params={"date": invalid}).status_code == 422


@pytest.mark.parametrize("path", ["snapshot", "decision", "report", "visual-report"])
def test_valid_historical_date_preserves_iso_string_service_contract(client, monkeypatch, path):
    calls = []
    def document(value, *args, **kwargs):
        calls.append(value)
        return "# historical" if path == "report" else {"trade_date": value}
    for name in ("get_options_snapshot", "get_options_decision", "get_options_report_md", "get_options_visual_report_html"):
        monkeypatch.setattr(options_routes, name, document)
    response = client.get(f"/api/options/{path}?date=2000-02-29")
    assert response.status_code == 200
    assert calls == [date(2000, 2, 29).isoformat()]
