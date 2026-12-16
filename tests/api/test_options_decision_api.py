"""Read prepared publication documents; HTTP never analyzes or repairs inputs.

The real PG readmodel suite covers ordering, twenty-variant pairing and PIT.
These consumers verify response bodies, identities, query validation and the
absence of the former filesystem/warehouse computation fallbacks.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api import main as api_main
from apps.api.routes import options_routes
from apps.api.services import options_service
from database.models.engine import get_db
from database.queries.cme_readmodel import CmePublishedDocument


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def client(db):
    def dependency():
        yield db
    original = api_main.app.dependency_overrides.get(get_db)
    api_main.app.dependency_overrides[get_db] = dependency
    try:
        yield TestClient(api_main.app)
    finally:
        if original is None:
            api_main.app.dependency_overrides.pop(get_db, None)
        else:
            api_main.app.dependency_overrides[get_db] = original


def _document(body, *, status="available", reason=None):
    return CmePublishedDocument(
        status, reason=reason, trade_date=date(2026, 7, 15), result_id="published-result",
        structure_result_id="published-structure", content=body, run_id="producer-run")


def test_decision_and_snapshot_routes_return_stored_bodies_without_live_compute(client, monkeypatch):
    calls = []
    snapshot = {"snapshot_id": "published-structure", "trade_date": "2026-07-15",
                "data_source": {"status": "FINAL", "expiries": ["AUG26", "SEP26"]}}
    decision = {
        "schema_version": "cme_options_decision.v1", "status": "partial",
        "meta": {"structure_result_id": "published-structure", "lookback_days": 5},
        "price_context": {"live_p0": None, "basis_status": "unvalidated"},
        "gamma_summary": {"regime": "unavailable"},
        "intraday_strategy": {"status": "unavailable", "long_setup": None},
        "oi_summary": {"total": {"current": 328499, "previous": 327456, "delta": 1043}},
    }

    def read(session, **kwargs):
        calls.append(kwargs)
        return _document(snapshot if kwargs["kind"] == "snapshot" else decision)

    monkeypatch.setattr(options_service, "read_cme_published_document", read)
    projected_snapshot = {
        **snapshot, "active_expiries": ["AUG26", "SEP26"],
        "expiry_selection": {
            "selected_expiries": ["AUG26", "SEP26"], "all_expiry_count": 2, "hidden_expiry_count": 0,
            "policy": "nearest_two_plus_10pct_oi_share_cap_3",
        },
    }
    for path, expected in (("snapshot", projected_snapshot), ("decision", decision)):
        response = client.get(f"/api/options/{path}?date=2026-07-15")
        assert response.status_code == 200 and response.json() == expected
    assert [(c["kind"], c["trade_date"], c["lookback_days"]) for c in calls] == [
        ("snapshot", "2026-07-15", 5), ("decision", "2026-07-15", 5)]
    assert all(c["run_id"] is None for c in calls)


@pytest.mark.parametrize(("second_net", "paired"), [(None, True), (-42, True), (-42, False)])
def test_historical_decision_checks_its_published_structure_before_exposing_gamma(client, monkeypatch, second_net, paired):
    complete = second_net is not None
    total = 0 if complete else 42
    snapshot = {
        "data_source": {"expiries": ["AUG26", "SEP26"]},
        "gex": {
            "netgex_aggregate": {"net_gex": total},
            "by_expiry": {"AUG26": {"summary": {"net_gex": 42}}, "SEP26": {"summary": {"net_gex": second_net}}},
        },
    }
    stored = {
        "status": "available",
        "gamma_summary": {"net_gex": total, "gamma_zero": 4200, "regime": "positive_gamma"},
        "gamma_profile": {"price_grid": [4100, 4300], "net_gex_values": [-1, 1]},
        "structure_summary": {"state": "gc_report_trend", "net_gex": total, "gamma_zero": 4200},
        "key_levels": [{"role": "gamma_flip"}, {"role": "primary_support"}],
        "scenario_paths": [{"path_id": "bullish_acceptance"}],
        "presentation": {"overview": {"aggregate": {"text": "positive_gamma"}}},
    }
    original = deepcopy(stored)
    calls = []

    def read(_session, **kwargs):
        calls.append(kwargs)
        if kwargs["kind"] == "snapshot":
            return replace(_document(snapshot), result_id="published-structure" if paired else "different-structure")
        return _document(stored)

    monkeypatch.setattr(options_service, "read_cme_published_document", read)
    response = client.get("/api/options/decision?date=2026-07-15")
    assert calls[1]["trade_date"] == date(2026, 7, 15)
    assert calls[1]["run_id"] == "producer-run"
    if not paired:
        assert response.status_code == 409
        assert response.json()["detail"]["reason"] == "page_bundle_unpaired"
        return
    assert response.status_code == 200
    decision = response.json()
    if complete:
        assert decision == stored
    else:
        assert decision["gamma_summary"]["net_gex"] is None
        assert decision["gamma_summary"]["gamma_zero"] is None
        assert decision["gamma_summary"]["regime"] == "unavailable"
        assert decision["gamma_profile"]["net_gex_values"] == []
        assert decision["structure_summary"]["state"] == "unavailable"
        assert decision["key_levels"] == [{"role": "primary_support"}]
        assert decision["scenario_paths"] == []
        assert decision["presentation"] is None
    assert stored == original


def test_expiry_gex_alone_requires_aggregate_evidence_but_keeps_independent_iv(client, monkeypatch):
    stored = {"expiry_comparison": {"status": "partial", "items": [
        {"expiry": "AUG26", "net_gex_current": 0, "net_gex_previous": 5, "net_gex_change": -5, "atm_iv_change_pp": 0},
        {"expiry": "SEP26", "net_gex_current": 10},
    ]}}

    def read(_session, **kwargs):
        if kwargs["kind"] == "snapshot":
            return replace(_document({}), result_id="published-structure")
        return _document(stored)

    monkeypatch.setattr(options_service, "read_cme_published_document", read)
    response = client.get("/api/options/decision?date=2026-07-15")
    assert response.status_code == 200
    comparison = response.json()["expiry_comparison"]
    assert comparison["reason"] == "selected_expiry_gex_unavailable"
    assert comparison["items"] == [{"expiry": "AUG26", "net_gex_current": None, "net_gex_previous": None,
                                    "net_gex_change": None, "atm_iv_change_pp": 0}]
    assert stored["expiry_comparison"]["items"][0]["net_gex_previous"] == 5


@pytest.mark.parametrize("lookback", [1, 5, 20])
def test_explicit_historical_date_selects_materialized_variant_without_recalculation(client, monkeypatch, lookback):
    calls = []
    payload = {"status": "partial", "meta": {"lookback_days": lookback, "current_trade_date": "2020-01-02"}}
    def read(session, **kwargs):
        calls.append(kwargs)
        return _document(payload)
    monkeypatch.setattr(options_service, "read_cme_published_document", read)
    response = client.get(f"/api/options/decision?date=2020-01-02&lookback_days={lookback}")
    assert response.status_code == 200 and response.json() == payload
    assert calls[0]["trade_date"] == "2020-01-02" and calls[0]["lookback_days"] == lookback


@pytest.mark.parametrize("lookback", ["0", "21", "invalid"])
def test_invalid_lookback_is_422_before_reading_documents(client, monkeypatch, lookback):
    def forbidden(*args, **kwargs):
        raise AssertionError("invalid query must not read or compute")
    monkeypatch.setattr(options_service, "read_cme_published_document", forbidden)
    assert client.get(f"/api/options/decision?lookback_days={lookback}").status_code == 422


def test_existing_materialized_unavailable_decision_remains_200(client, monkeypatch):
    payload = {"schema_version": "cme_options_decision.v1", "status": "unavailable",
               "meta": {"structure_result_id": "published-structure", "lookback_days": 5}}
    monkeypatch.setattr(options_service, "read_cme_published_document", lambda *args, **kwargs: _document(payload))
    response = client.get("/api/options/decision?date=2026-07-15")
    assert response.status_code == 200 and response.json() == payload


@pytest.mark.parametrize("status,reason,code", [
    ("missing", "publication_missing", 404), ("blocked", "document_not_ready", 503),
    ("blocked", "page_bundle_incomplete", 409), ("blocked", "active_barrier", 409),
])
def test_absent_or_unqualified_projection_keeps_status_without_files_or_reconstruction(client, monkeypatch, status, reason, code):
    monkeypatch.setattr(options_service, "read_cme_published_document", lambda *args, **kwargs: _document(
        None, status=status, reason=reason))
    with monkeypatch.context() as guard:
        def forbidden(*args, **kwargs):
            raise AssertionError("a read request must not repair, compute or read legacy files")
        guard.setattr(Path, "read_text", forbidden)
        guard.setattr(Path, "read_bytes", forbidden)
        guard.setattr("apps.analysis.options.persistence.get_structure_result", forbidden)
        guard.setattr("apps.analysis.options.decision.build_options_decision", forbidden)
        response = client.get("/api/options/decision?date=2026-07-15")
    assert response.status_code == code
    assert response.json()["detail"]["reason"] == reason


@pytest.mark.parametrize("archive_flag", [False, True])
def test_files_and_archived_parse_are_ignored_when_database_has_no_projection(db, monkeypatch, tmp_path, archive_flag):
    for name in (
        "features/cme/2026-07-15/run-z/options_analysis.json",
        "outputs/cme/2026-07-15/run-a/options_analysis.json",
        "parsed/cme/2026-07-15/parse/cme_parse_result.json",
        "parsed/cme/2026-07-15/OG_ALL_detail_20260715_FINAL.json",
        "features/snapshots/XAUUSD/2026-07-16/research/premarket_snapshot.json",
    ):
        path = tmp_path / "storage" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"trade_date":"2026-07-15","status":"available","file_decoy":true}')
    monkeypatch.setattr(options_service, "_PROJECT_ROOT", tmp_path)
    statements = []
    def capture(_connection, _cursor, sql, *_args):
        statements.append(sql)
    event.listen(db.get_bind(), "before_cursor_execute", capture)
    try:
        with monkeypatch.context() as guard:
            def forbidden(*args, **kwargs):
                raise AssertionError("legacy files cannot supply a missing publication")
            guard.setattr(Path, "read_text", forbidden)
            guard.setattr(Path, "read_bytes", forbidden)
            with pytest.raises(options_service.CmeOptionsReadError) as read_error:
                options_service.get_options_decision("2026-07-15", db=db, allow_archived_parse=archive_flag)
            assert read_error.value.reason == "schema_not_ready"
            with pytest.raises(HTTPException) as exc:
                options_routes.api_options_snapshot(date="2026-07-15", db=db)
            assert exc.value.status_code == 503
            assert exc.value.detail["reason"] == "schema_not_ready"
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)
    assert statements and all(sql.lstrip().upper().startswith("SELECT") for sql in statements)


def test_each_request_rereads_current_publication_without_uuid_ranking_or_cache(db, monkeypatch):
    prepared = [_document({"snapshot_id": "new-head", "run_id": "aaa"}),
                _document({"snapshot_id": "next-head", "run_id": "zzz"})]
    calls = []
    def read(session, **kwargs):
        calls.append(kwargs)
        return prepared.pop(0)
    monkeypatch.setattr(options_service, "read_cme_published_document", read)
    assert options_service.get_options_snapshot(db=db)["snapshot_id"] == "new-head"
    assert options_service.get_options_snapshot(db=db)["snapshot_id"] == "next-head"
    assert len(calls) == 2 and all(c["trade_date"] is None for c in calls)


def test_database_failure_has_no_file_fallback(db, monkeypatch):
    def offline(*args, **kwargs):
        raise OperationalError("isolated failure", {}, Exception("offline"))
    monkeypatch.setattr(options_service, "read_cme_published_document", offline)
    with pytest.raises(options_service.CmeOptionsReadError) as exc:
        options_service.get_options_decision(db=db)
    assert exc.value.reason == "database_unavailable" and exc.value.status_code == 503


def test_dates_route_preserves_empty_list_and_registered_candidate_contract(client, monkeypatch):
    monkeypatch.setattr(options_service, "list_cme_published_dates", lambda db: [])
    assert client.get("/api/options/dates").json() == {"dates": []}
    monkeypatch.setattr(options_service, "list_cme_published_dates", lambda db: ["2026-07-15"])
    assert client.get("/api/options/dates").json() == {"dates": ["2026-07-15"]}
