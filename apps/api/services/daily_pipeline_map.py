"""Read-only schedule inventory and execution receipts for the Beijing-day canvas."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import json
import os
import subprocess
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.analysis import LLMCallAudit
from database.models.task import TaskRun

_BEIJING = ZoneInfo("Asia/Shanghai")
_DISCOVERY = """
query DayMap($after: Float!, $before: Float!, $limit: Int!) {
  repositoriesOrError {
    ... on RepositoryConnection { nodes {
      location { name }
      schedules { name cronSchedule executionTimezone pipelineName scheduleState { status } }
      sensors { name sensorState { status } }
    } }
  }
  runsOrError(filter:{createdAfter:$after,createdBefore:$before},limit:$limit) {
    ... on Runs { results { runId jobName creationTime status tags {key value} } }
  }
}
"""
_DAGSTER_LIMIT = 1000


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=_BEIJING).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


def beijing_slots(expression: str, zone: str | None, day: date) -> list[str]:
    """Evaluate the live cron in its own time zone, including previous-day US ticks."""
    from dagster._utils.schedules import schedule_execution_time_iterator

    start, end = day_bounds(day)
    labels = []
    for tick in schedule_execution_time_iterator(start.timestamp(), expression, zone):
        if tick >= end:
            break
        labels.append(tick.astimezone(_BEIJING).strftime("%H:%M"))
    return labels


def _dagster(day: date) -> dict:
    start, end = day_bounds(day)
    # createdAfter is exclusive. Include the boundary second and enforce [start,end) here.
    response = httpx.post(
        os.getenv("DAGSTER_GRAPHQL_URL", "http://127.0.0.1:3333/graphql"),
        json={
            "query": _DISCOVERY,
            "variables": {
                "after": start.timestamp() - 1,
                "before": end.timestamp(),
                "limit": _DAGSTER_LIMIT + 1,
            },
        },
        timeout=5,
    )
    response.raise_for_status()
    result = response.json()
    data = result.get("data") or {}
    repos = (data.get("repositoriesOrError") or {}).get("nodes")
    runs = (data.get("runsOrError") or {}).get("results")
    if result.get("errors") or repos is None or runs is None:
        raise ValueError("incomplete Dagster response")
    clocks = []
    for repo in repos:
        location = repo["location"]["name"]
        for row in repo["schedules"]:
            clocks.append(
                dict(
                    name=row["name"],
                    location=location,
                    job=row["pipelineName"],
                    timezone=row["executionTimezone"],
                    expression=row["cronSchedule"],
                    slots=beijing_slots(row["cronSchedule"], row["executionTimezone"], day)
                    if row["scheduleState"]["status"] == "RUNNING"
                    else [],
                    status=row["scheduleState"]["status"],
                )
            )
        for row in repo["sensors"]:
            clocks.append(
                dict(
                    name=row["name"],
                    location=location,
                    job=None,
                    timezone=None,
                    expression="sensor",
                    slots=[],
                    status=row["sensorState"]["status"],
                )
            )
    receipts = []
    for row in runs[:_DAGSTER_LIMIT]:
        instant = datetime.fromtimestamp(row["creationTime"], timezone.utc)
        if start <= instant < end:
            name = next((tag["value"] for tag in row["tags"] if tag["key"] == "dagster/schedule_name"), None)
            receipts.append(
                dict(
                    run_id=row["runId"], job=row["jobName"], schedule=name, at=instant.isoformat(), status=row["status"]
                )
            )
    return dict(clocks=clocks, runs=receipts, truncated=len(runs) > _DAGSTER_LIMIT)


def _timers() -> list[dict]:
    # Only project-owned clocks. Never return service commands or environment values.
    def read(*args: str) -> str:
        return subprocess.run(
            ["systemctl", "--user", "--no-pager", *args], check=True, capture_output=True, text=True, timeout=4
        ).stdout

    listed = json.loads(read("list-timers", "--all", "--output=json"))
    units = {
        r["unit"]: r
        for r in listed
        if r["unit"].startswith("finance-agent-")
        or r["unit"] in {"warehouse-freshness.timer", "source-health-snapshot.timer"}
    }
    if not units:
        return []
    output = read("show", "-p", "Id,ActiveState,SubState,TimersCalendar,TimersMonotonic", *units)
    timers = []
    for block in output.strip().split("\n\n"):
        rows = [line.split("=", 1) for line in block.splitlines() if "=" in line]
        values = dict(rows)
        unit = values["Id"]
        expressions = [
            value.split(" ; ", 1)[0].partition("=")[2]
            for key, value in rows
            if key in {"TimersCalendar", "TimersMonotonic"} and value
        ]

        def instant(field: str) -> str | None:
            us = units[unit].get(field)
            return datetime.fromtimestamp(us / 1_000_000, timezone.utc).isoformat() if us else None

        timers.append(
            dict(
                name=unit,
                status=values["ActiveState"],
                state=values["SubState"],
                expressions=expressions,
                last_at=instant("last"),
                next_at=instant("next"),
            )
        )
    return timers


def read_pipeline_day(db: Session, day: date) -> dict:
    start, end = day_bounds(day)
    # created_at is timezone-aware in both the scheduler and task registry.
    rows = db.execute(
        select(TaskRun.id, TaskRun.task_type, TaskRun.name, TaskRun.status, TaskRun.trade_date, TaskRun.created_at)
        .where(TaskRun.created_at >= start, TaskRun.created_at < end)
        .order_by(TaskRun.created_at.desc(), TaskRun.id)
    )
    tasks = [
        dict(
            run_id=str(r.id),
            kind=r.task_type,
            status=r.status.value,
            name=r.name if r.name.startswith("warehouse:") else r.task_type,
            business_day=r.trade_date,
            at=r.created_at.isoformat(),
        )
        for r in rows
    ]
    missing = []
    try:
        dagster = _dagster(day)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        dagster = None
        missing.append("dagster")
    try:
        timers = _timers()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        timers = None
        missing.append("timers")
    return dict(
        day=day.isoformat(),
        checked_at=datetime.now(timezone.utc).isoformat(),
        tasks=tasks,
        dagster=dagster,
        timers=timers,
        unavailable=missing,
    )


def read_day_calls(db: Session, day: date) -> dict:
    """Calls are assigned by recorded instant. Never join by date, provider or approximate time."""
    start, end = day_bounds(day)
    a = LLMCallAudit
    rows = db.execute(
        select(
            a.id,
            a.run_id,
            a.caller,
            a.model_resolved,
            a.model_requested,
            a.provider_resolved,
            a.reasoning_effort_resolved,
            a.status,
            a.created_at,
            a.trade_date,
            a.request_sha256,
        )
        .where(a.created_at >= start, a.created_at < end)
        .order_by(a.created_at.desc(), a.id)
    ).all()
    # Callers may also supply non-UUID identifiers. Do not cast arbitrary input in SQL or
    # scan the entire task history to find them. Only the canonical run ID is a match.
    identities = set()
    for row in rows:
        if row.run_id:
            try:
                identities.add(UUID(row.run_id))
            except ValueError:
                continue
    tasks = (
        {
            str(key): kind
            for key, kind in db.execute(select(TaskRun.id, TaskRun.task_type).where(TaskRun.id.in_(identities)))
        }
        if identities
        else {}
    )
    return {
        "day": day.isoformat(),
        "calls": [
            dict(
                audit_id=r.id,
                run_id=r.run_id,
                kind=tasks.get(r.run_id),
                caller=r.caller,
                model=r.model_resolved,
                requested=r.model_requested,
                provider=r.provider_resolved,
                effort=r.reasoning_effort_resolved,
                status=r.status,
                at=r.created_at.isoformat(),
                business_day=r.trade_date,
                request_sha256=r.request_sha256,
            )
            for r in rows
        ],
    }
