"""Task-observability helpers used by the premarket control-plane routes."""

from __future__ import annotations

import socket
from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel, field_validator
from sqlalchemy.engine import make_url

from apps.api.schemas.task_run import StepExecutionStatus
from apps.api.services.task_service import map_task_status_to_api, step_execution_status
from apps.premarket import sort_premarket_steps
from apps.runtime.state_machine import map_dagster_status_to_task_status
from apps.worker.error_policy import project_error_text, project_step_error_text
from database.models.engine import SessionLocal
from database.models.task import TaskRun, TaskStatus, TaskStep


class StepOut(BaseModel):
    id: str
    name: str
    status: str
    execution_status: StepExecutionStatus
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    step_order: int | None = None
    input_json: dict | None = None
    output_json: dict | None = None
    error_json: dict | None = None
    retryable: bool = True
    blocked_reason: str | None = None
    input_hash: str | None = None
    output_ref: str | None = None
    error_type: str | None = None
    retry_count: int = 0

    @field_validator("error", "error_type", "blocked_reason")
    @classmethod
    def _project_error(cls, value: str | None) -> str | None:
        return project_error_text(value)

    @field_validator("error_json")
    @classmethod
    def _project_error_json(cls, value: dict | None) -> dict | None:
        if value is None:
            return None
        result = {
            key: project_error_text(value[key])
            for key in ("exception_type", "error_type")
            if isinstance(value.get(key), str)
        }
        if isinstance(value.get("message"), str):
            result["message"] = project_step_error_text(None, value)
        return result

    @field_validator("output_json")
    @classmethod
    def _project_output_error(cls, value: dict | None) -> dict | None:
        if value is not None and isinstance(value.get("error"), str):
            return {**value, "error": project_error_text(value["error"])}
        return value


class TaskOut(BaseModel):
    id: str
    name: str
    status: str
    error: str | None = None
    trade_date: str | None = None
    created_at: datetime
    updated_at: datetime
    steps: list[StepOut] = []

    @field_validator("error")
    @classmethod
    def _project_error(cls, value: str | None) -> str | None:
        return project_error_text(value)


def database_reachable(timeout: float = 0.2) -> bool:
    try:
        bind = SessionLocal.kw.get("bind")
        if bind is None:
            return False
        url = make_url(str(bind.url))
        if not url.drivername.startswith("postgresql") or not url.host or not url.port:
            return True
        with socket.create_connection((url.host, int(url.port)), timeout=timeout):
            return True
    except OSError:
        return False
    except Exception:
        return True


def task_steps(task: TaskRun) -> list[StepOut]:
    return [step_to_out(step, run_status=task.status) for step in sort_premarket_steps(task.steps)]


def step_to_out(step: TaskStep, *, run_status: TaskStatus | None = None) -> StepOut:
    structured_error = _parse_json(step.error_json)
    return StepOut(
        id=str(step.id), name=step.name, status=step.status.value,
        execution_status=step_execution_status(map_task_status_to_api(step.status), run_status),
        error=project_step_error_text(step.error, structured_error, error_type=step.error_type),
        started_at=step.started_at, finished_at=step.finished_at, step_order=step.step_order,
        input_json=_parse_json(step.input_json), output_json=_parse_json(step.output_json), error_json=structured_error,
        retryable=bool(step.retryable), blocked_reason=step.blocked_reason, input_hash=step.input_hash,
        output_ref=step.output_ref, error_type=step.error_type, retry_count=step.retry_count or 0,
    )


def get_dagster_task_view(task_id: str, dagster_url: str) -> TaskOut | None:
    query = "query RunTaskView($runId: ID!) { runOrError(runId: $runId) { __typename ... on Run { runId status startTime endTime stepStats { stepKey status startTime endTime } } } }"
    response = httpx.post(dagster_url, json={"query": query, "variables": {"runId": task_id}}, timeout=10)
    response.raise_for_status()
    run = response.json().get("data", {}).get("runOrError", {})
    if run.get("__typename") != "Run":
        return None
    created_at = _timestamp(run.get("startTime")) or datetime.now(timezone.utc)
    updated_at = _timestamp(run.get("endTime")) or datetime.now(timezone.utc)
    run_status = map_dagster_status_to_task_status(run.get("status"))
    steps = []
    for index, item in enumerate(run.get("stepStats") or []):
        key = str(item.get("stepKey") or f"step_{index}")
        raw = item.get("status")
        status = {"SKIPPED": "skipped", "IN_PROGRESS": "running"}.get(raw) or map_dagster_status_to_task_status(raw)
        steps.append(StepOut(
            id=key, name=key.rsplit(".", 1)[-1], status=status,
            execution_status=step_execution_status(map_task_status_to_api(status), run_status),
            started_at=_timestamp(item.get("startTime")), finished_at=_timestamp(item.get("endTime")), step_order=index,
        ))
    return TaskOut(id=str(run.get("runId") or task_id), name="premarket", status=run_status,
                   created_at=created_at, updated_at=updated_at, steps=steps)


def _parse_json(raw: str | None) -> dict | None:
    if raw is None:
        return None
    try:
        import json
        return json.loads(raw)
    except Exception:
        return None


def _timestamp(value: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc) if value is not None else None
    except (TypeError, ValueError, OSError):
        return None
