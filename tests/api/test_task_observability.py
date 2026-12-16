"""P4-03 Task observability tests — step payload records and enriched status API."""

from __future__ import annotations

import json
import os
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.main import app
from apps.api.routes.execution_read_routes import router as run_router
from apps.api.routes.premarket_routes import router
from apps.api.services import premarket_task_service
from apps.api.services.page_data_boundary import PageDataBoundaryMiddleware
from apps.api.services.premarket_task_service import step_to_out, _parse_json
from apps.premarket import PREMARKET_STEP_ORDER
from database.models.engine import SessionLocal, get_db
from database.models.execution import ensure_execution_tables
from database.models.task import Base, StepStatus, TaskRun, TaskStatus, TaskStep

# ── DB-dependent tests require DATABASE_URL ────────────────────────────
requires_db = pytest.mark.skipif(
    os.getenv("FINANCE_AGENT_RUN_DB_TESTS") != "1",
    reason="set FINANCE_AGENT_RUN_DB_TESTS=1 to run legacy PostgreSQL task API tests",
)

client = TestClient(app)


# ── Unit: _parse_json ─────────────────────────────────────────────

def test_try_parse_json_valid():
    assert _parse_json('{"a": 1}') == {"a": 1}


def test_try_parse_json_none():
    assert _parse_json(None) is None


def test_try_parse_json_invalid():
    assert _parse_json("{bad json") is None


def test_try_parse_json_empty_object():
    assert _parse_json("{}") == {}


# ── Unit: step_to_out maps all fields ─────────────────────────────────

def test_step_to_out_includes_p4_03_fields():
    step = TaskStep(
        id=uuid.uuid4(),
        task_run_id=uuid.uuid4(),
        name="macro_collect",
        status=StepStatus.success,
        step_order=0,
        input_json='{"run_id": "r1"}',
        output_json='{"status": "success"}',
        error_json=None,
        retryable=True,
        blocked_reason=None,
    )
    out = step_to_out(step)
    assert out.id == str(step.id)
    assert out.step_order == 0
    assert out.input_json == {"run_id": "r1"}
    assert out.output_json == {"status": "success"}
    assert out.error_json is None
    assert out.retryable is True
    assert out.blocked_reason is None


def test_step_to_out_with_error_json():
    step = TaskStep(
        id=uuid.uuid4(),
        task_run_id=uuid.uuid4(),
        name="cme_download",
        status=StepStatus.failed,
        step_order=3,
        input_json=None,
        output_json=None,
        error_json='{"exception_type": "RuntimeError", "message": "boom"}',
        retryable=False,
        blocked_reason=None,
    )
    out = step_to_out(step)
    assert out.status == "failed"
    assert out.error_json == {"exception_type": "RuntimeError", "message": "boom"}
    assert out.retryable is False


def test_step_to_out_blocked():
    step = TaskStep(
        id=uuid.uuid4(),
        task_run_id=uuid.uuid4(),
        name="option_wall",
        status=StepStatus.blocked,
        step_order=5,
        input_json=None,
        output_json=None,
        error_json=None,
        retryable=False,
        blocked_reason="Upstream cme_parse failed",
    )
    out = step_to_out(step)
    assert out.status == "blocked"
    assert out.blocked_reason == "Upstream cme_parse failed"


# ── Integration: API returns enriched step payload ────────────────────

@pytest.mark.parametrize("run_status", [TaskStatus.failed, TaskStatus.running])
def test_task_and_run_reads_agree_on_step_execution(tmp_path, monkeypatch, run_status):
    engine = create_engine(f"sqlite:///{tmp_path / 'tasks.sqlite'}")
    Base.metadata.create_all(engine)
    ensure_execution_tables(engine)
    factory = sessionmaker(engine)
    active = run_status == TaskStatus.running
    expected = {
        "pending": "queued" if active else "unknown",
        "running": "running" if active else "unknown",
        "success": "success", "failed": "failed", "skipped": "skipped", "blocked": "needs_review",
    }
    with factory() as db:
        task = TaskRun(name="premarket", status=run_status, steps=[
            TaskStep(name=name, status=StepStatus(name), step_order=order)
            for order, name in enumerate(expected)
        ])
        db.add(task)
        db.commit()
        task_id = str(task.id)

    def session():
        with factory() as db:
            yield db

    monkeypatch.setattr(premarket_task_service, "database_reachable", lambda: True)
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.include_router(run_router)
    test_app.add_middleware(PageDataBoundaryMiddleware)
    test_app.dependency_overrides[get_db] = session
    with TestClient(test_app) as client:
        task_path = f"/api/tasks/{task_id}"
        run_path = f"/api/runs/{task_id}"
        task = client.get(task_path).json()
        run = client.get(run_path).json()
        assert task["id"] == run["run_id"] == run["task_id"] == task_id
        assert task["status"] == run["status"] == run_status.value
        if not active:
            assert run["current_stage"] is None
            assert run["progress"] is None
        for rows in (task["steps"], client.get(f"{task_path}/logs").json()):
            assert {s["name"]: s["execution_status"] for s in rows} == expected
            assert all(s["status"] == s["name"] for s in rows)
        step_ids = {s["name"]: s["id"] for s in task["steps"]}
        for rows in (run["steps"], client.get(f"{run_path}/steps").json()["steps"],
                     client.get(f"{run_path}/logs").json()["logs"]):
            assert {s["task_name"]: s["execution_status"] for s in rows} == expected
            assert {s["task_name"]: s["step_id"] for s in rows} == step_ids
            assert all(s["progress"] is None for s in rows if s["execution_status"] == "unknown")


@pytest.mark.parametrize("raw,summary,structured_message", [
    ("RuntimeError: Bearer test-credential at /home/service/internal.json "
     "postgresql://svc:secret@db.internal/tasks prompt: private-model-input",
     "RuntimeError: details redacted", None),
    ("RuntimeError: X-API-Key DUMMY", "上游响应超时", "上游响应超时"),
])
def test_task_reads_project_persisted_errors_on_both_routes(tmp_path, monkeypatch, raw, summary, structured_message):
    engine = create_engine(f"sqlite:///{tmp_path / 'tasks.sqlite'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory() as db:
        task = TaskRun(name="premarket", status=TaskStatus.failed, error=raw, error_summary=raw)
        db.add(task)
        db.flush()
        task_id = str(task.id)
        db.add(TaskStep(task_run_id=task.id, name="macro_collect", status=StepStatus.failed, error=raw,
                        error_type="network_timeout",
                        output_json=json.dumps({"status": "failed", "error": raw}),
                        error_json=json.dumps({"exception_type": "RuntimeError", "message": structured_message or raw, "traceback": raw})))
        db.commit()

    def session():
        with factory() as db:
            yield db

    monkeypatch.setattr(premarket_task_service, "database_reachable", lambda: True)
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.add_middleware(PageDataBoundaryMiddleware)
    test_app.dependency_overrides[get_db] = session
    with TestClient(test_app) as client:
        for prefix in ("/tasks", "/api/tasks"):
            response = client.get(f"{prefix}/{task_id}")
            assert response.status_code == 200
            assert response.json()["error"] == "RuntimeError: details redacted"
            logs = client.get(f"{prefix}/{task_id}/logs")
            assert logs.status_code == 200
            [step] = logs.json()
            assert step["error"] == summary
            assert step["error_type"] == "network_timeout"
            assert "DUMMY" not in logs.text
            if prefix == "/tasks":
                assert step["error_json"] == {"exception_type": "RuntimeError", "message": summary}
                assert step["output_json"] == {"status": "failed", "error": "RuntimeError: details redacted"}
            else:
                assert "error_json" not in step and "output_json" not in step


@pytest.fixture
def recorded_premarket_task():
    # These are read API checks. Launching a live Dagster job would couple them
    # to source readiness and could schedule real work from a test.
    with SessionLocal() as db:
        task = TaskRun(name="premarket", status=TaskStatus.failed, steps=[
            TaskStep(name=name, step_order=index, status=StepStatus.pending)
            for index, name in enumerate(PREMARKET_STEP_ORDER)
        ])
        db.add(task)
        db.flush()
        api = FastAPI()
        api.include_router(router)
        api.dependency_overrides[get_db] = lambda: db
        with TestClient(api) as reader:
            yield reader, str(task.id)


@requires_db
def test_get_task_includes_p4_03_fields(recorded_premarket_task):
    """Steps returned by GET /tasks/{id} include step_order and observability fields."""
    reader, task_id = recorded_premarket_task
    resp2 = reader.get(f"/tasks/{task_id}")
    assert resp2.status_code == 200
    body = resp2.json()
    steps = body["steps"]
    assert [step["name"] for step in steps] == list(PREMARKET_STEP_ORDER)

    # Every step should have the new P4-03 fields (defaults)
    for step in steps:
        assert step["status"] == "pending" and step["execution_status"] == "unknown"
        assert "step_order" in step
        assert "input_json" in step
        assert "output_json" in step
        assert "error_json" in step
        assert "retryable" in step
        assert "blocked_reason" in step
        assert step["retryable"] is True  # default


@requires_db
def test_get_task_logs_includes_p4_03_fields(recorded_premarket_task):
    """Steps returned by GET /tasks/{id}/logs include step_order and observability fields."""
    reader, task_id = recorded_premarket_task
    resp2 = reader.get(f"/tasks/{task_id}/logs")
    assert resp2.status_code == 200
    steps = resp2.json()
    assert [step["name"] for step in steps] == list(PREMARKET_STEP_ORDER)
    for step in steps:
        assert step["status"] == "pending" and step["execution_status"] == "unknown"
        assert "step_order" in step
        assert "input_json" in step
        assert "retryable" in step


@requires_db
def test_get_nonexistent_task_returns_404():
    resp = client.get(f"/tasks/{uuid.uuid4()}")
    assert resp.status_code == 404


@requires_db
def test_get_task_with_invalid_id_returns_400():
    resp = client.get("/tasks/not-a-uuid")
    assert resp.status_code == 400


# ── Enums: new status values exist ────────────────────────────────────

def test_task_status_includes_blocked_cancelled_stale():
    values = {e.value for e in TaskStatus}
    assert "blocked" in values
    assert "cancelled" in values
    assert "stale" in values
    # old values still present
    assert "pending" in values
    assert "running" in values
    assert "success" in values
    assert "failed" in values
    assert "partial_success" in values


def test_step_status_includes_blocked():
    values = {e.value for e in StepStatus}
    assert "blocked" in values
    assert "pending" in values
    assert "running" in values
    assert "success" in values
    assert "failed" in values
    assert "skipped" in values
