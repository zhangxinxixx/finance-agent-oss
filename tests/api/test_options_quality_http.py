"""Real PostgreSQL producer followed by the registered quality HTTP route."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from apps.api.main import app
from apps.worker.pipelines.cme import run_cme_step
from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_observations import CmeObservationVersion
from database.models.cme_results import CmeResultVersion
from database.models.engine import get_db
from tests.worker.test_cme_persistence import ingest, pg as pg_fixture


pg = pg_fixture


def _override(caller):
    previous = app.dependency_overrides.get(get_db)

    def get_test_db():
        yield caller

    app.dependency_overrides[get_db] = get_test_db
    return previous


def _restore(previous):
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


def test_quality_route_reads_real_stored_metadata_select_only_and_isolated(
    pg, monkeypatch, tmp_path
):
    engine, _config = pg
    with Session(engine, expire_on_commit=False) as producer:
        state = ingest(producer, monkeypatch, tmp_path)
        produced = run_cme_step(
            "option_wall", state, db=producer, storage_root=tmp_path,
            run_id="quality-http",
        )
        result_id = produced["persistence"]["result_id"]
        observation = producer.scalar(
            select(CmeObservationVersion).order_by(CmeObservationVersion.persisted_at.desc())
        )
        producer.commit()
        # The real producer can legitimately persist partial data; preserve
        # and verify its exact committed status instead of promoting it.
        committed_result_status = producer.get(CmeResultVersion, result_id).status
        trade_date = state.snapshot_dict["trade_date"]
        observation_id = observation.snapshot_id

    def forbidden(*_args, **_kwargs):
        raise AssertionError("quality GET must not read facts/files or run producers/reconciliation")

    monkeypatch.setattr("database.queries.warehouse_cme.get_cme_option_rows", forbidden)
    monkeypatch.setattr("database.queries.cme_evidence.reconcile_binding", forbidden)
    statements: list[str] = []

    def exercise(caller: Session, label: str, identity_hash: str):
        # The mutable guard proves the endpoint cannot see a caller's flushed,
        # uncommitted state. A valid pending result proves it cannot autoflush
        # the caller while resolving its own independent committed session.
        guard = caller.get(CmeSourceSelectionGuard, ("OG", date.fromisoformat(trade_date)))
        guard.status = "blocked"
        guard.selected_fingerprint = "9" * 64
        guard.reason = f"caller-uncommitted-{label}"
        caller.flush([guard])
        committed = caller.get(CmeResultVersion, result_id)
        values = {
            column.name: getattr(committed, column.name)
            for column in CmeResultVersion.__table__.columns
        }
        values.update(
            id=f"quality-pending-{label}",
            identity_hash=identity_hash,
            content_hash=identity_hash,
        )
        pending = CmeResultVersion(**values)
        caller.add(pending)

        request_statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _many):
            request_statements.append(statement)

        previous = _override(caller)
        event.listen(engine, "before_cursor_execute", capture)
        try:
            with TestClient(app) as client, monkeypatch.context() as files:
                files.setattr(Path, "read_text", forbidden)
                files.setattr(Path, "read_bytes", forbidden)
                research = client.get("/api/options/quality", params={
                    "date": trade_date,
                    "snapshot_id": result_id,
                    "record_kind": "research",
                })
                assert research.status_code == 200, research.text
                body = research.json()
                assert body["snapshot_id"] == result_id
                assert body["model"]["status"] == committed_result_status
                assert body["execution_permission"] is False
                assert body["current_eligibility"] == "not_evaluated"
                assert body["total"]["checks"]
                assert body["selected_oi_scope"] == {
                    "expiries": ["DEC26"], "bulletin_oi": 2400,
                    "research_oi": 2400, "outside_band_oi": None,
                }
                conventions = body["model"]["recorded_conventions"]
                assert "black76_rows" in conventions
                assert conventions["gamma_flip_label"] == "Selected Expiry Window Proxy Gamma Flip"
                assert "/private/" not in research.text and "raw_path" not in research.text

                observed = client.get("/api/options/quality", params={
                    "date": trade_date,
                    "snapshot_id": observation_id,
                    "record_kind": "observation",
                })
                assert observed.status_code == 200, observed.text
                assert observed.json()["model"]["availability"] == "not_provided"
                assert observed.json()["selected_oi_scope"] is None

                mismatch = client.get("/api/options/quality", params={
                    "date": trade_date,
                    "snapshot_id": "wrong-snapshot",
                    "record_kind": "research",
                })
                assert mismatch.status_code == 409
                assert mismatch.json()["detail"]["reason"] == "result_identity_mismatch"
                assert client.get("/api/options/quality").status_code == 422
                assert client.get("/api/options/quality", params={
                    "date": "not-a-date", "snapshot_id": result_id,
                    "record_kind": "research",
                }).status_code == 422
                assert client.get("/api/options/quality", params={
                    "date": trade_date, "snapshot_id": result_id,
                    "record_kind": "other",
                }).status_code == 422
        finally:
            event.remove(engine, "before_cursor_execute", capture)
            _restore(previous)

        assert guard.status == "blocked"
        assert guard.selected_fingerprint == "9" * 64
        assert guard.reason == f"caller-uncommitted-{label}"
        assert pending in caller.new
        assert caller.in_transaction()
        assert request_statements
        statements.extend(request_statements)
        caller.rollback()

    # Exercise both branches of _committed_reader: an ordinary Session bind and
    # a Session bound to an externally managed Connection.
    with Session(engine, expire_on_commit=False) as caller:
        exercise(caller, "session", "7" * 64)
    with engine.connect() as connection, Session(connection, expire_on_commit=False) as caller:
        exercise(caller, "connection", "8" * 64)

    assert statements
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    assert not any("dwh_fact_cme_option" in statement.lower() for statement in statements)
