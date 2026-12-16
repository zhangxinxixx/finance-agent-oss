"""Day selection, partial receipts and the model-audit boundary for the scheduler canvas."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.routes.llm_audit_routes import router as audit_router
from apps.api.routes.operations_routes import router
from apps.api.services import daily_pipeline_map as service
from apps.api.services.page_data_boundary import PageDataBoundaryMiddleware
from database.models.analysis import LLMCallAudit
from database.models.engine import get_db
from database.models.task import TaskRun, TaskStatus


def test_shanghai_day_includes_previous_us_day_and_dst():
    assert service.day_bounds(date(2026, 12, 12)) == (
        datetime(2026, 12, 11, 16, tzinfo=UTC),
        datetime(2026, 12, 12, 16, tzinfo=UTC),
    )
    assert service.beijing_slots("25 10 * * 1-5", "America/Chicago", date(2026, 12, 12)) == ["00:25"]
    assert service.beijing_slots("25 10 * * 1-5", "America/Chicago", date(2026, 7, 11)) == []
    assert service.beijing_slots("25 10 * * 1-5", "America/Chicago", date(2026, 7, 10)) == ["23:25"]
    assert service.beijing_slots("0 */4 * * *", "Asia/Shanghai", date(2026, 12, 12)) == [
        "00:00",
        "04:00",
        "08:00",
        "12:00",
        "16:00",
        "20:00",
    ]


def test_dagster_multiple_locations_and_exact_ids(monkeypatch):
    start, end = service.day_bounds(date(2026, 12, 12))

    def run(identity, at):
        return {
            "runId": identity,
            "jobName": "news",
            "status": "FAILURE",
            "creationTime": at.timestamp(),
            "tags": [
                {"key": "dagster/schedule_name", "value": "morning"},
                {"key": "ignored", "value": "do not expose"},
            ],
        }

    def read(*args, **kwargs):
        return service.httpx.Response(
            200,
            request=service.httpx.Request("POST", "http://localhost"),
            json={
                "data": {
                    "repositoriesOrError": {
                        "nodes": [
                            {
                                "location": {"name": name},
                                "schedules": [
                                    {
                                        "name": name,
                                        "executionTimezone": "UTC",
                                        "pipelineName": "news",
                                        "cronSchedule": "15 0 * * *",
                                        "scheduleState": {"status": "RUNNING"},
                                    }
                                ],
                                "sensors": [],
                            }
                            for name in ["main", "rates"]
                        ]
                    },
                    "runsOrError": {
                        "results": [
                            run("previous", start - timedelta(milliseconds=1)),
                            run("first", start),
                            run("next", end),
                        ]
                    },
                }
            },
        )

    monkeypatch.setattr(service.httpx, "post", read)
    day = service._dagster(date(2026, 12, 12))
    assert [row["location"] for row in day["clocks"]] == ["main", "rates"]
    assert day["runs"] == [
        {"run_id": "first", "job": "news", "schedule": "morning", "at": start.isoformat(), "status": "FAILURE"}
    ]
    assert "do not expose" not in str(day)


def test_database_day_survives_inventory_failure_and_protects_calls(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    TaskRun.__table__.create(engine)
    LLMCallAudit.__table__.create(engine)
    start, end = service.day_bounds(date(2026, 12, 12))
    identity = uuid4()

    def fail(*args):
        raise OSError("unavailable")

    monkeypatch.setattr(service, "_timers", fail)
    monkeypatch.setattr(service, "_dagster", lambda day: (_ for _ in ()).throw(ValueError("missing data")))
    monkeypatch.setenv("FINANCE_AGENT_AUDIT_READER_TOKEN", "test-reader")
    app = FastAPI()
    app.add_middleware(PageDataBoundaryMiddleware)
    app.include_router(router)
    app.include_router(audit_router)
    with Session(engine) as db:
        db.add(
            TaskRun(
                id=identity,
                name="manual",
                task_type="gold_macro_daily_manual",
                status=TaskStatus.success,
                created_at=start,
                trade_date="2026-12-11",
            )
        )
        db.add(TaskRun(id=uuid4(), name="other", task_type="news_refresh", status=TaskStatus.failed, created_at=end))
        for at in (start - timedelta(seconds=1), start, end):
            db.add(
                LLMCallAudit(
                    call_id=str(uuid4()),
                    status="success",
                    caller="macro_causal_reviewer",
                    created_at=at,
                    request_sha256="a" * 64,
                    run_id=str(identity),
                    model_requested="requested",
                    model_resolved="resolved",
                    request_messages=[{"content": "private prompt"}],
                    response_text="private response",
                )
            )
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            day = client.get("/api/scheduler/day-map?day=2026-12-12").json()
            assert day["unavailable"] == ["dagster", "timers"]
            assert [row["run_id"] for row in day["tasks"]] == [str(identity)]
            url = "/api/scheduler/day-calls?day=2026-12-12"
            assert client.get(url).status_code == 403
            response = client.get(url, headers={"X-Finance-Audit-Token": "test-reader"})
            assert response.status_code == 200
            assert "private" not in response.text and "request_messages" not in response.text
            (call,) = response.json()["calls"]
            assert call["run_id"] == str(identity)
            assert call["kind"] == "gold_macro_daily_manual"
            assert call["model"] == "resolved" and call["requested"] == "requested"
