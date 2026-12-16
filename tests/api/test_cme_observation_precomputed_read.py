"""CME observation HTTP reads only committed, producer-built documents."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from apps.api.main import app
from apps.api.services import options_observation_service as service
from apps.api.services.options_service import CmeOptionsReadError
from apps.api.services.page_data_boundary import project_http_payload
from apps.data_layer.cme_evidence_ingestion import refresh_cme_source_scopes
from database.migrations.runtime import build_alembic_config
from database.models.cme import CmeParseRun
from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_observations import CmeObservationDocument, CmeObservationVersion
from database.models.engine import get_db
from database.queries.cme_evidence import persist_parse_evidence
from database.queries.cme_observations import CmeObservationReadError
from tests.database.test_cme_evidence_foundation import TRADE, seed
from tests.helpers.cme_observations import _seed_rows, _session


TEMPLATE = "cme_options_observation.v1"


def _stored_document(session: Session, trade_date: date = date(2026, 7, 15)):
    version = session.scalar(select(CmeObservationVersion).where(
        CmeObservationVersion.trade_date == trade_date,
        CmeObservationVersion.projection_status == "available",
    ))
    assert version is not None
    document = session.get(CmeObservationDocument, (version.id, TEMPLATE))
    assert document is not None
    return version, document


def _rewrite_body(session: Session, document: CmeObservationDocument, body: dict) -> None:
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"))
    document.body_text = encoded
    document.content_sha256 = hashlib.sha256(encoded.encode()).hexdigest()
    session.commit()


def test_sqlite_service_returns_exact_stored_document_using_selects_only():
    with _session() as caller:
        _seed_rows(caller)
        version, document = _stored_document(caller)
        stored = json.loads(document.body_text)
        identities = (version.id, version.content_hash, document.content_sha256)
        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement.lower())

        event.listen(caller.get_bind(), "before_cursor_execute", capture)
        try:
            assert service.get_options_display_snapshot("2026-07-15", db=caller) == stored
            assert service.get_options_display_dates(db=caller)[:2] == ["2026-07-15", "2026-07-14"]
        finally:
            event.remove(caller.get_bind(), "before_cursor_execute", capture)

        version_after, document_after = _stored_document(caller)
        assert identities == (version_after.id, version_after.content_hash, document_after.content_sha256)
        sql = "\n".join(statements)
        assert statements
        assert not any(token in sql for token in ("insert into", "update ", "delete from"))
        assert "dwh_fact_cme_option" not in sql and "cme_option_rows" not in sql


def test_sqlite_preserves_zero_missing_and_observation_only_qualification():
    with _session() as missing:
        _seed_rows(missing, missing_open_interest=True)
        body = service.get_options_display_snapshot("2026-07-15", db=missing)
        group = next(item for item in body["observed_open_interest"]
                     if item["expiry"] == "AUG26" and item["side"] == "CALL")
        assert group == {"expiry": "AUG26", "side": "CALL", "contracts": 2, "open_interest": None}
        assert body["analysis"] is None and body["parameters"] == {}
        assert body["gex"]["netgex_aggregate"]["net_gex"] is None
        assert body["wall_scores"] == [] and body["observation_only"] is True

    with _session() as zero:
        _seed_rows(zero, zero_open_interest=True)
        body = service.get_options_display_snapshot("2026-07-15", db=zero)
        group = next(item for item in body["observed_open_interest"]
                     if item["expiry"] == "AUG26" and item["side"] == "CALL")
        assert group["open_interest"] == 0


def test_explicit_trade_date_does_not_query_by_distinct_report_date():
    with _session() as session:
        _seed_rows(session)
        version, document = _stored_document(session)
        actual_report_date = date(2026, 7, 16)
        version.report_date = actual_report_date
        guard = session.get(CmeSourceSelectionGuard, ("OG", date(2026, 7, 15)))
        guard.selected_report_date = actual_report_date
        body = json.loads(document.body_text)
        body["data_source"]["report_date"] = actual_report_date.isoformat()
        for ref in body["selected_source_refs"]:
            ref["report_date"] = actual_report_date.isoformat()
        _rewrite_body(session, document, body)

        result = service.get_options_display_snapshot("2026-07-15", db=session)
        assert result["trade_date"] == "2026-07-15"
        assert result["data_source"]["report_date"] == "2026-07-16"
        assert service.get_options_display_snapshot("2026-07-16", db=session) is None


@pytest.mark.parametrize("repository_reason,public_reason,status", [
    ("projection_not_ready", "document_not_ready", 503),
    ("schema_not_ready", "schema_not_ready", 503),
    ("source_conflict", "source_changed", 409),
    ("projection_incomplete", "document_invalid", 409),
    ("document_hash_mismatch", "document_hash_mismatch", 409),
    ("document_identity_mismatch", "document_identity_mismatch", 409),
    ("private sql /path", "publication_blocked", 409),
])
def test_repository_reasons_map_to_existing_safe_contract(
    monkeypatch, repository_reason, public_reason, status
):
    with _session() as session:
        _seed_rows(session)

        def blocked(*_args, **_kwargs):
            raise CmeObservationReadError(repository_reason)

        monkeypatch.setattr(service, "read_cme_observation_document", blocked)
        with pytest.raises(CmeOptionsReadError) as error:
            service.get_options_display_snapshot(db=session)
        assert (error.value.reason, error.value.status_code) == (public_reason, status)
        assert "private" not in error.value.detail()["message"]


def test_missing_guard_is_none_but_missing_document_and_database_failure_are_not_missing(monkeypatch):
    with _session() as session:
        _seed_rows(session)
        assert service.get_options_display_snapshot("2000-01-01", db=session) is None
        _version, document = _stored_document(session)
        session.delete(document)
        session.commit()
        with pytest.raises(CmeOptionsReadError) as missing:
            service.get_options_display_snapshot("2026-07-15", db=session)
        assert (missing.value.reason, missing.value.status_code) == ("document_not_ready", 503)

        failure = OperationalError(
            "SELECT secret FROM /private/path", {}, Exception("postgresql://user:secret@host/db")
        )
        monkeypatch.setattr(
            service, "read_cme_observation_document",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(failure),
        )
        with pytest.raises(CmeOptionsReadError) as unavailable:
            service.get_options_display_snapshot(db=session)
        assert (unavailable.value.reason, unavailable.value.status_code) == ("database_unavailable", 503)
        assert "secret" not in unavailable.value.detail()["message"]


@pytest.mark.parametrize("defect,reason", [
    ("hash", "document_hash_mismatch"),
    ("identity", "document_identity_mismatch"),
    ("body", "document_invalid"),
])
def test_sqlite_real_stored_document_defects_fail_closed(defect, reason):
    with _session() as session:
        _seed_rows(session)
        _version, document = _stored_document(session)
        if defect == "hash":
            document.body_text += " "
            session.commit()
        elif defect == "identity":
            body = json.loads(document.body_text)
            body["snapshot_id"] = "wrong-version"
            _rewrite_body(session, document, body)
        else:
            document.body_text = "not-json"
            document.content_sha256 = hashlib.sha256(document.body_text.encode()).hexdigest()
            session.commit()
        with pytest.raises(CmeOptionsReadError) as error:
            service.get_options_display_snapshot("2026-07-15", db=session)
        assert (error.value.reason, error.value.status_code) == (reason, 409)


@pytest.fixture
def isolated_postgres():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL required; no application .env")
    from alembic import command

    url = make_url(supplied)
    assert url.get_backend_name() == "postgresql"
    schema = "cme_observation_api_" + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    engine = create_engine(target)
    try:
        command.upgrade(build_alembic_config(target.render_as_string(hide_password=False)), "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def _produce_postgres_document(engine) -> None:
    with Session(engine) as session, session.begin():
        raw, _batch, fact, header, totals, coverage = seed(session, suffix="a")
        fact.raw_path = "fixture.pdf"
        evidence = persist_parse_evidence(
            session, header=header, totals=totals, coverage=coverage
        )
        session.add(CmeParseRun(
            raw_file_id=raw.id,
            status="FINAL",
            detail_rows_count=1,
            notes_json=json.dumps({"parse_evidence_edition": evidence.edition_fingerprint}),
            created_at=datetime.now(UTC),
        ))
        session.flush()
        summary = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]
        assert summary["observation_status"] == "available"


def _test_client(engine):
    def dependency():
        with Session(engine) as session:
            yield session

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = dependency
    return previous


def _restore_dependency(previous):
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


def test_postgres_http_returns_public_projection_and_executes_selects_only(
    isolated_postgres, monkeypatch
):
    engine = isolated_postgres
    _produce_postgres_document(engine)
    with Session(engine) as session:
        version_count = session.scalar(select(func.count()).select_from(CmeObservationVersion))
        document_count = session.scalar(select(func.count()).select_from(CmeObservationDocument))
        document = session.scalar(select(CmeObservationDocument))
        stored = json.loads(document.body_text)
    expected = project_http_payload("/api/options/observations", stored)
    expected.update(
        active_expiries=["NOV26"], active_observed_open_interest=expected["observed_open_interest"],
        expiry_selection={"selected_expiries": ["NOV26"], "all_expiry_count": 1, "hidden_expiry_count": 0,
                          "policy": "nearest_two_plus_10pct_oi_share_cap_3"},
    )
    assert stored["selected_source_refs"][0]["raw_path"] == "fixture.pdf"
    assert "raw_path" not in expected["selected_source_refs"][0]

    def forbidden(*_args, **_kwargs):
        raise AssertionError("observation GET must not read facts/files or invoke a producer")

    monkeypatch.setattr("database.queries.warehouse_cme.get_cme_option_rows", forbidden)
    monkeypatch.setattr("apps.data_layer.cme_evidence_ingestion.refresh_cme_source_scopes", forbidden)
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    previous = _test_client(engine)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with TestClient(app) as client, monkeypatch.context() as files:
            files.setattr(Path, "read_text", forbidden)
            files.setattr(Path, "read_bytes", forbidden)
            response = client.get(f"/api/options/observations?date={TRADE.isoformat()}")
            assert response.status_code == 200, response.text
            assert response.json() == expected
            assert "fixture.pdf" not in response.text
            dates = client.get("/api/options/observation-dates")
            assert dates.status_code == 200 and dates.json() == {"dates": [TRADE.isoformat()]}
            missing = client.get("/api/options/observations?date=2000-01-01")
            assert missing.status_code == 404
            assert missing.json()["detail"]["reason"] == "observation_missing"
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        _restore_dependency(previous)

    assert statements and all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    assert not any("dwh_fact_cme_option" in statement.lower() for statement in statements)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CmeObservationVersion)) == version_count
        assert session.scalar(select(func.count()).select_from(CmeObservationDocument)) == document_count


@pytest.mark.parametrize("bind_connection", [False, True])
def test_postgres_reader_hides_uncommitted_new_guard_and_preserves_caller_transaction(
    isolated_postgres, bind_connection
):
    engine = isolated_postgres
    _produce_postgres_document(engine)
    future_trade = TRADE + timedelta(days=1)
    with engine.connect() as connection:
        bind = connection if bind_connection else engine
        with Session(bind=bind) as caller:
            committed_guard = caller.get(CmeSourceSelectionGuard, ("OG", TRADE))
            future_fingerprint = "f" * 64
            caller.add(CmeSourceSelectionGuard(
                product_code="OG",
                trade_date=future_trade,
                source_generation=1,
                selected_report_date=future_trade,
                selected_receipt_id=committed_guard.selected_receipt_id,
                selected_fingerprint=future_fingerprint,
                status="blocked",
                reason="bad newest source",
                updated_at=datetime.now(UTC),
            ))
            future_version = CmeObservationVersion(
                id=str(uuid4()),
                schema_version=TEMPLATE,
                snapshot_id=f"uncommitted:{future_trade.isoformat()}",
                product_code="OG",
                trade_date=future_trade,
                report_date=future_trade,
                source_phase="FINAL",
                source_generation=1,
                source_fingerprint=future_fingerprint,
                selection_fingerprint=None,
                projection_status="unavailable",
                guard_status="blocked",
                reason="bad newest source",
                selected_receipt_id=None,
                binding_id=None,
                evidence_id=None,
                source_raw_id=None,
                raw_sha256=None,
                source_url=None,
                retrieved_at=None,
                available_at=None,
                persisted_at=datetime.now(UTC),
                row_count=0,
                group_count=0,
                content_hash="e" * 64,
            )
            caller.add(future_version)
            caller.flush()
            dirty = CmeObservationVersion(id=str(uuid4()))
            caller.add(dirty)

            result = service.get_options_display_snapshot(db=caller)
            assert result["trade_date"] == TRADE.isoformat()
            assert dirty in caller.new and caller.in_transaction()
            with caller.no_autoflush:
                assert caller.get(CmeSourceSelectionGuard, ("OG", future_trade)) is not None
                assert caller.get(CmeObservationVersion, future_version.id) is future_version
            caller.expunge(dirty)
            caller.rollback()


@pytest.mark.parametrize("repository_reason,reason,status", [
    ("document_hash_mismatch", "document_hash_mismatch", 409),
    ("document_identity_mismatch", "document_identity_mismatch", 409),
    ("document_invalid", "document_invalid", 409),
    ("projection_not_ready", "document_not_ready", 503),
])
def test_postgres_http_document_failures_are_safe(
    isolated_postgres, monkeypatch, repository_reason, reason, status
):
    engine = isolated_postgres
    _produce_postgres_document(engine)

    def blocked(*_args, **_kwargs):
        raise CmeObservationReadError(repository_reason)

    monkeypatch.setattr(service, "read_cme_observation_document", blocked)

    previous = _test_client(engine)
    try:
        with TestClient(app) as client:
            response = client.get(f"/api/options/observations?date={TRADE.isoformat()}")
            assert response.status_code == status
            assert response.json()["detail"]["reason"] == reason
            assert response.json()["detail"]["message"]
    finally:
        _restore_dependency(previous)


def test_postgres_http_bad_current_source_does_not_fall_back(isolated_postgres):
    engine = isolated_postgres
    _produce_postgres_document(engine)
    future_trade = TRADE + timedelta(days=1)
    with Session(engine) as session, session.begin():
        session.add(CmeSourceSelectionGuard(
            product_code="OG",
            trade_date=future_trade,
            source_generation=1,
            selected_report_date=future_trade,
            selected_receipt_id=None,
            selected_fingerprint=None,
            status="blocked",
            reason="bad newest source",
            updated_at=datetime.now(UTC),
        ))
    previous = _test_client(engine)
    try:
        with TestClient(app) as client:
            response = client.get("/api/options/observations")
            assert response.status_code == 409
            assert response.json()["detail"]["reason"] == "source_not_ready"
            dates = client.get("/api/options/observation-dates")
            assert dates.status_code == 200
            assert dates.json()["dates"] == [future_trade.isoformat(), TRADE.isoformat()]
    finally:
        _restore_dependency(previous)


def test_postgres_empty_dates_and_safe_database_failures(isolated_postgres, monkeypatch):
    engine = isolated_postgres
    previous = _test_client(engine)
    try:
        with TestClient(app) as client:
            assert client.get("/api/options/observation-dates").json() == {"dates": []}

            failure = OperationalError(
                "SELECT secret FROM /private/path", {}, Exception("postgresql://user:secret@host/db")
            )
            monkeypatch.setattr(
                service, "read_cme_observation_document",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(failure),
            )
            observation = client.get("/api/options/observations")
            assert observation.status_code == 503
            assert observation.json()["detail"]["reason"] == "database_unavailable"
            assert all(value not in observation.text for value in ("SELECT", "secret", "/private", "postgresql"))

            monkeypatch.setattr(
                service, "list_cme_observation_dates",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(failure),
            )
            dates = client.get("/api/options/observation-dates")
            assert dates.status_code == 503
            assert dates.json()["detail"]["reason"] == "database_unavailable"
    finally:
        _restore_dependency(previous)
