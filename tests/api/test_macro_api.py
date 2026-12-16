"""Macro API contract tests over the typed publication boundary.

Only the two storage-path helpers retain filesystem coverage. Macro reads are
seeded through typed results, immutable documents, publication events, and a
real TaskRun identity; no legacy file, builder, or network fallback is used.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from apps.api.routes import macro_routes
from apps.api.services import macro_service
from database.migrations.runtime import build_alembic_config
from database.models.analysis import AnalysisSnapshot
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus, ensure_task_tables
from database.queries.analysis import upsert_analysis_snapshot
from database.queries.macro_results import bind_macro_result_alias
from database.queries.macro_serving import persist_macro_publication
from tests.database.test_macro_serving import _seed_result
from apps.api.services._storage import _latest_date_dir, _latest_run_file


NOW = datetime(2026, 10, 31, 12, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 'macro-api.sqlite'}"
    command.upgrade(build_alembic_config(url), "head")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    ensure_task_tables(engine)
    yield engine
    engine.dispose()


def _seed_published_market(store, *, report=True):
    """Return a ready typed market publication with a real TaskRun UUID."""

    run_id = uuid4()
    feature_id = f"feature:macro:macro_snapshot:2026-10-31:{run_id}"
    with Session(store, expire_on_commit=False) as session:
        task = TaskRun(
            id=run_id,
            name="premarket",
            task_type="premarket",
            status=TaskStatus.success,
            started_at=NOW,
            trade_date="2026-10-31",
        )
        session.add(task)
        session.flush()
        result = _seed_result(session)
        bind_macro_result_alias(session, result.result_id, kind="run", value=str(run_id))
        bind_macro_result_alias(session, result.result_id, kind="feature", value=feature_id)
        snapshot = deepcopy(session.info[f"legacy_snapshot:{result.result_id}"])
        snapshot["macro_result_id"] = result.result_id
        from database.queries.macro_serving import persist_macro_document
        persist_macro_document(
            session,
            result_id=result.result_id,
            document_kind="snapshot",
            body=snapshot,
            content_type="application/json",
            template_version="macro-serving.v1",
            generated_at=NOW,
        )
        if report:
            persist_macro_document(
                session,
                result_id=result.result_id,
                document_kind="full_report",
                body="# Synthetic macro report\n\nNot live research.",
                content_type="text/markdown",
                template_version=f"legacy_macro_report.v1:{run_id}",
                generated_at=NOW,
            )
        publication = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id=str(run_id),
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="ready",
            result_id=result.result_id,
            feature_snapshot_id=feature_id,
        )
        session.commit()
        return {
            "result_id": result.result_id,
            "run_id": str(run_id),
            "feature_id": feature_id,
            "publication_id": publication.id,
        }


def _seed_published_research(store, *, identity=None):
    if identity is None:
        identity = _seed_published_market(store)
    research_snapshot_id = f"research:{identity['run_id']}"
    research_report_id = f"final_report:{identity['run_id']}"
    with Session(store, expire_on_commit=False) as session:
        task = session.get(TaskRun, UUID(identity["run_id"]))
        task.snapshot_id = research_snapshot_id
        bind_macro_result_alias(session, identity["result_id"], kind="research", value=research_snapshot_id)
        bind_macro_result_alias(session, identity["result_id"], kind="research", value=research_report_id)
        upsert_analysis_snapshot(
            session,
            payload={
                "snapshot_id": research_snapshot_id,
                "asset": "XAUUSD",
                "trade_date": "2026-10-31",
                "run_id": identity["run_id"],
                "snapshot_time": NOW.isoformat(),
                "status": "success",
                "input_snapshot_ids": {
                    "macro_result": identity["result_id"],
                    "macro_feature": identity["feature_id"],
                },
                "source_refs": [],
                "macro": {"status": "available", "data": {"result_id": identity["result_id"]}},
                "payload": {
                    "input_snapshot_ids": {
                        "macro_result": identity["result_id"],
                        "macro_feature": identity["feature_id"],
                    },
                    "macro": {"status": "available", "data": {"result_id": identity["result_id"]}},
                },
            },
            artifact_path="synthetic/research-snapshot.json",
        )
        session.add(ReportItem(
            report_id=research_report_id,
            family="final_report_markdown",
            title="Synthetic final report",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id=identity["run_id"],
            snapshot_id=research_snapshot_id,
            data_status="available",
            lifecycle_status="published",
            created_at=NOW,
        ))
        persist_macro_publication(
            session,
            channel="research",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id=identity["run_id"],
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="ready",
            result_id=identity["result_id"],
            feature_snapshot_id=identity["feature_id"],
            research_snapshot_id=research_snapshot_id,
            research_report_id=research_report_id,
        )
        session.commit()
    return {**identity, "research_snapshot_id": research_snapshot_id, "research_report_id": research_report_id}


# ── still-valid storage path helpers ──


def _make_tree(root: Path, files: dict[str, str | None]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if content is not None:
            path.write_text(content, encoding="utf-8")


def test_latest_date_dir_empty(tmp_path: Path):
    assert _latest_date_dir(tmp_path) is None


def test_latest_date_dir_returns_newest(tmp_path: Path):
    for value in ("2026-05-10", "2026-05-14", "2026-05-07"):
        (tmp_path / value).mkdir()
    assert _latest_date_dir(tmp_path).name == "2026-05-14"


def test_latest_run_file_direct_fallback(tmp_path: Path):
    date_dir = tmp_path / "2026-05-07"
    date_dir.mkdir(parents=True)
    (date_dir / "macro_snapshot.json").write_text('{"a": 1}', encoding="utf-8")
    result = _latest_run_file(date_dir, "macro_snapshot.json")
    assert result is not None and result.parent == date_dir


def test_latest_run_file_picks_newest_run_id(tmp_path: Path):
    date_dir = tmp_path / "2026-05-14"
    _make_tree(date_dir, {"auto-20260513/macro_snapshot.json": "old", "auto-v2/macro_snapshot.json": "new"})
    result = _latest_run_file(date_dir, "macro_snapshot.json")
    assert result is not None and result.parent.name == "auto-v2"


def test_latest_run_file_run_id_beats_direct(tmp_path: Path):
    date_dir = tmp_path / "2026-05-14"
    _make_tree(date_dir, {"macro_snapshot.json": "direct", "auto-v2/macro_snapshot.json": "nested"})
    result = _latest_run_file(date_dir, "macro_snapshot.json")
    assert result is not None and result.read_text() == "nested"


def test_latest_run_file_missing(tmp_path: Path):
    date_dir = tmp_path / "empty"
    date_dir.mkdir()
    assert _latest_run_file(date_dir, "macro_snapshot.json") is None


# ── typed service and HTTP routes ──


def test_market_publication_and_liquidity_contract_over_http(tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from apps.api.main import app
    from apps.api.services.liquidity_read_model_service import get_liquidity_read_model
    from apps.features.macro.liquidity_projection import build_liquidity_projection
    from database.models import engine as db_engine
    from database.models.analysis import ensure_analysis_tables
    from database.models.macro_results import MacroResult, MacroResultBase
    from database.models.macro_serving import MacroServingBase
    from database.models.report import ensure_report_tables
    from database.models.warehouse import WarehouseBase
    from database.queries.macro_results import load_macro_result
    from database.queries.macro_serving import persist_liquidity_view

    engine = create_engine(f"sqlite:///{tmp_path / 'market.sqlite'}")
    for metadata in (WarehouseBase.metadata, MacroResultBase.metadata, MacroServingBase.metadata):
        metadata.create_all(engine)
    ensure_task_tables(engine)
    ensure_analysis_tables(engine)
    ensure_report_tables(engine)
    monkeypatch.setattr(db_engine, "SessionLocal", sessionmaker(engine))
    client = TestClient(app)
    macro_path = "/api/market/macro/latest"
    liquidity_path = "/api/market/macro/liquidity/latest"
    assert client.get(macro_path).status_code == 404
    empty = client.get(liquidity_path).json()
    assert (empty["status"], empty["reason"], empty["groups"]) == ("unavailable", "publication_missing", {})

    identity = _seed_published_market(engine)
    assert client.get("/api/macro/liquidity/latest").status_code == 404
    assert client.get("/api/macro/latest").status_code == 404
    with Session(engine) as session:
        fallback = get_liquidity_read_model(session, research_first=True)
        assert (fallback["reason"], fallback["channel"]) == ("liquidity_view_missing", "market")
        research_only = get_liquidity_read_model(session, channel="research")
        assert (research_only["reason"], research_only["channel"]) == ("publication_missing", "research")
    identity = _seed_published_research(engine, identity=identity)
    market = client.get(macro_path).json()
    assert market["source"] == "registered_macro_feature_snapshot"
    assert market["snapshot_id"] == identity["feature_id"]
    assert macro_service.get_macro_latest()["snapshot_id"] == identity["research_snapshot_id"]
    assert client.get(liquidity_path).json()["reason"] == "liquidity_view_missing"
    with Session(engine) as session:
        result = session.get(MacroResult, identity["result_id"])
        assert market["publishable"] is result.publishable
        assert market["quality_reason"] == result.quality_reason
        assert market["persisted_at"] == result.persisted_at.isoformat()
        persist_liquidity_view(session, result_id=result.result_id, generated_at=result.computed_at,
                               view=build_liquidity_projection(load_macro_result(session, result.result_id)))
        session.commit()
    liquidity = client.get(liquidity_path).json()
    assert liquidity["channel"] == "market" and liquidity["research_first"] is False
    assert liquidity["result_id"] == market["result_id"] and liquidity["snapshot_id"] == market["snapshot_id"]
    with Session(engine) as session:
        result = session.get(MacroResult, identity["result_id"])
        persist_macro_publication(session, channel="market", asset=result.asset, trade_date=result.trade_date,
                                  run_id=identity["run_id"], requested_at=NOW, analysis_cutoff=result.analysis_cutoff,
                                  result_id=result.result_id, status="ready")
        session.commit()
    missing_feature = client.get(macro_path)
    assert missing_feature.status_code == 409
    assert missing_feature.json()["detail"]["reason"] == "feature_snapshot_missing"
    engine.dispose()


def test_macro_latest_and_report_read_typed_publication_without_filesystem(store, monkeypatch):
    identity = _seed_published_market(store)
    from apps.api.main import app
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    monkeypatch.setattr(Path, "read_text", lambda *_args, **_kwargs: pytest.fail("GET must not read files"))

    latest = macro_service.get_market_macro_latest()
    assert latest["result_id"] == identity["result_id"]
    assert latest["macro_result_id"] == identity["result_id"]
    assert latest["run_id"] == identity["run_id"]
    assert latest["publication_status"] == "ready"
    assert latest["data_version"]["schema_version"] == "macro_result.v1"
    assert macro_service.get_macro_latest()["snapshot_id"] == identity["feature_id"]

    monkeypatch.setattr(macro_routes, "get_market_macro_latest", macro_service.get_market_macro_latest)
    client = TestClient(app)
    assert client.get("/api/market/macro/latest").status_code == 200
    assert client.get("/api/macro/report").status_code == 404
    report_md = macro_service.get_macro_report_md()
    assert report_md is not None and "Synthetic macro report" in report_md


def test_newer_failed_publication_masks_older_ready_without_fallback(store, monkeypatch):
    identity = _seed_published_market(store)
    newer_run = str(uuid4())
    with Session(store) as session:
        persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id=newer_run,
            requested_at=NOW + timedelta(seconds=1),
            analysis_cutoff=NOW + timedelta(seconds=1),
            status="failed",
            reason="synthetic producer failure",
        )
        session.commit()
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    with pytest.raises(macro_service.MacroReadError, match="publication_blocked"):
        macro_service.get_market_macro_latest()
    monkeypatch.setattr(macro_routes, "get_market_macro_latest", macro_service.get_market_macro_latest)
    from apps.api.main import app
    assert TestClient(app).get("/api/market/macro/latest").status_code == 409
    assert identity["run_id"] != newer_run


def test_market_macro_route_survives_newer_blocked_research(store, monkeypatch):
    identity = _seed_published_market(store)
    newer_run = str(uuid4())
    with Session(store) as session:
        upsert_analysis_snapshot(
            session,
            payload={
                "snapshot_id": f"blocked:{newer_run}",
                "asset": "XAUUSD",
                "trade_date": "2026-11-01",
                "run_id": newer_run,
                "status": "blocked",
                "input_snapshot_ids": {},
                "source_refs": [],
                "payload": {"input_validation": {"can_analyze": False}},
            },
            artifact_path="synthetic/blocked-research.json",
        )
        session.commit()
    monkeypatch.setattr(macro_routes, "get_market_macro_latest", macro_service.get_market_macro_latest)
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    from apps.api.main import app
    client = TestClient(app)
    with pytest.raises(macro_service.MacroReadError):
        macro_service.get_macro_latest()
    market = client.get("/api/market/macro/latest")
    assert market.status_code == 200
    assert market.json()["result_id"] == identity["result_id"]


def test_missing_report_is_independent_of_verified_snapshot(store, monkeypatch):
    identity = _seed_published_market(store, report=False)
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    assert macro_service.get_market_macro_latest()["result_id"] == identity["result_id"]
    assert macro_service.get_macro_report_md() is None


def test_research_latest_uses_exact_final_report_parent(store, monkeypatch):
    identity = _seed_published_research(store)
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    latest = macro_service.get_macro_latest()
    assert latest["source"] == "registered_research_snapshot"
    assert latest["snapshot_id"] == identity["research_snapshot_id"]
    assert latest["run_id"] == identity["run_id"]
    assert latest["facts_status"] == "available"


def test_research_parent_macro_result_mismatch_is_blocked(store, monkeypatch):
    identity = _seed_published_research(store)
    with Session(store) as session:
        snapshot = session.query(AnalysisSnapshot).filter_by(snapshot_id=identity["research_snapshot_id"]).one()
        snapshot.input_snapshot_ids = {"macro_result": "different-result"}
        snapshot.payload = {**snapshot.payload, "input_snapshot_ids": {"macro_result": "different-result"}}
        snapshot.payload_sha256 = hashlib.sha256(
            json.dumps(snapshot.payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        session.commit()
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    with pytest.raises(macro_service.MacroReadError, match="research_projection_missing"):
        macro_service.get_macro_latest()


def test_http_error_contracts_for_empty_schema_failure_and_invalid_date(store, monkeypatch):
    from apps.api.main import app
    client = TestClient(app)
    monkeypatch.setattr(macro_routes, "get_market_macro_latest", macro_service.get_market_macro_latest)
    monkeypatch.setattr(macro_service, "_try_db_session", lambda: Session(store, expire_on_commit=False))
    assert client.get("/api/market/macro/latest").status_code == 404
    with pytest.raises(ValueError):
        macro_service.get_macro_report_md("2026-10-99")

    from sqlalchemy.exc import OperationalError
    def unavailable():
        raise OperationalError("select", {}, RuntimeError("synthetic unavailable"))
    monkeypatch.setattr(macro_service, "_try_db_session", unavailable)
    assert client.get("/api/market/macro/latest").status_code == 503
