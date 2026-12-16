from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from apps.api.services import scheduler_service
from apps.api.services.scheduler_service import get_scheduler_overview
from database.models.analysis import AgentOutput, ensure_analysis_tables
from database.models.execution import ensure_execution_tables
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep, ensure_task_tables


def _make_session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    ensure_task_tables(engine)
    ensure_analysis_tables(engine)
    ensure_execution_tables(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def _seed_run(
    session: Session,
    *,
    name: str,
    task_type: str,
    trade_date: str,
    status: TaskStatus = TaskStatus.success,
) -> TaskRun:
    run = TaskRun(
        name=name,
        task_type=task_type,
        status=status,
        current_stage="collector",
        progress=1.0,
        trade_date=trade_date,
        started_at=datetime(2026, 6, 18, 8, 0, tzinfo=UTC),
        ended_at=datetime(2026, 6, 18, 8, 5, tzinfo=UTC),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def _seed_step(
    session: Session,
    *,
    run: TaskRun,
    name: str,
    step_order: int,
    status: StepStatus = StepStatus.success,
) -> TaskStep:
    step = TaskStep(
        task_run_id=run.id,
        name=name,
        stage=name,
        task_kind=run.task_type,
        status=status,
        step_order=step_order,
    )
    session.add(step)
    session.commit()
    session.refresh(step)
    return step


class _FakeDagsterResponse:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


def test_dagster_schedule_projection_uses_runtime_state_and_future_ticks(monkeypatch) -> None:
    names = [
        "automation_event_sla",
        "automation_hourly",
        "automation_notification_retry",
        "automation_pre_analysis",
        "data_quality_monitor_daily",
        "premarket_daily",
        "xauusd_shadow_summary_daily",
    ]
    running = {
        "data_quality_monitor_daily",
        "premarket_daily",
        "xauusd_shadow_summary_daily",
    }
    results = []
    for index, name in enumerate(names):
        results.append(
            {
                "name": name,
                "pipelineName": f"{name}_job",
                "cronSchedule": "0 * * * *",
                "executionTimezone": "UTC",
                "scheduleState": {
                    "status": "RUNNING" if name in running else "STOPPED",
                    "id": f"state-{index}",
                    "runs": (
                        [
                            {
                                "runId": f"run-{index}",
                                "status": "SUCCESS",
                                "creationTime": 1_789_600_000.0,
                            }
                        ]
                        if name == "premarket_daily"
                        else []
                    ),
                },
                "futureTicks": {"results": [{"timestamp": 1_789_700_000.0 + index}]},
            }
        )

    request_json: dict = {}

    def fake_post(url: str, *, json: dict, timeout: float):
        assert url == "http://127.0.0.1:3333/graphql"
        assert timeout == 3.0
        request_json.update(json)
        return _FakeDagsterResponse(
            {"data": {"schedulesOrError": {"__typename": "Schedules", "results": results}}}
        )

    monkeypatch.delenv("DAGSTER_GRAPHQL_URL", raising=False)
    monkeypatch.setattr(scheduler_service.httpx, "post", fake_post)

    jobs, error = scheduler_service._get_dagster_schedule_status()

    assert error is None
    assert len(jobs) == 7
    assert {job["name"] for job in jobs if job["enabled"]} == running
    assert all(job["source"] == "dagster" for job in jobs)
    assert all(job["status"] in {"RUNNING", "STOPPED"} for job in jobs)
    assert all(job["next_tick_at"] for job in jobs)
    assert all(job["next_run_at"] for job in jobs if job["enabled"])
    assert all(job["next_run_at"] is None for job in jobs if not job["enabled"])
    premarket = next(job for job in jobs if job["name"] == "premarket_daily")
    assert premarket["last_status"] == "success"
    assert premarket["job_id"] == "premarket_daily"
    assert request_json["variables"]["repositorySelector"] == {
        "repositoryName": "__repository__",
        "repositoryLocationName": "dagster_finance.definitions",
    }


def test_dagster_schedule_projection_reports_failure_without_legacy_fallback(monkeypatch) -> None:
    def fail_post(*args, **kwargs):
        raise RuntimeError("dagster unavailable")

    monkeypatch.setattr(scheduler_service.httpx, "post", fail_post)

    jobs, error = scheduler_service._get_dagster_schedule_status()

    assert jobs == []
    assert error == "Dagster schedule query failed: dagster unavailable"


def test_scheduler_overview_includes_input_source_matrix_and_log_coverage(monkeypatch) -> None:
    session = _make_session()
    macro_run = _seed_run(
        session,
        name="Macro collect backfill",
        task_type="macro_collect",
        trade_date="2026-06-18",
    )

    monkeypatch.setattr(
        "apps.api.services.scheduler_service.get_data_source_statuses",
        lambda: {
            "sources": [
                {
                    "source_key": "fred",
                    "source_name": "FRED",
                    "source_group": "macro",
                    "source_type": "api",
                    "access_method": "fred_api",
                    "status": "ok",
                    "configured": True,
                    "raw_ingested": True,
                    "parsed": True,
                    "analysis_ready": True,
                    "health_state": "healthy",
                    "readiness_state": "ready",
                    "gate_state": "open",
                    "gating_reason": None,
                    "latest_raw_time": "2026-06-18T08:00:00+00:00",
                    "latest_parsed_time": "2026-06-18T08:04:00+00:00",
                    "metadata": {
                        "frontend_label": "FRED 官方宏观主源",
                        "latest_raw_ref": {
                            "path": "storage/raw/macro/fred/2026-06-18/fred.json",
                            "published_at": "2026-06-18T08:00:00+00:00",
                        },
                        "latest_artifact_mtime": "2026-06-18T08:04:00+00:00",
                        "polling_strategy": {"mode": "scheduled_batch", "cadence": "daily"},
                        "database_tables": ["data_source_status", "analysis_snapshots.macro"],
                    },
                },
                {
                    "source_key": "jin10_flash",
                    "source_name": "Jin10 Flash",
                    "source_group": "news",
                    "source_type": "api",
                    "access_method": "jin10_mcp_list_flash",
                    "status": "ok",
                    "configured": True,
                    "raw_ingested": True,
                    "parsed": False,
                    "analysis_ready": False,
                    "health_state": "healthy",
                    "readiness_state": "degraded",
                    "gate_state": "degraded",
                    "gating_reason": None,
                    "latest_raw_time": "2026-06-18T08:03:00+00:00",
                    "latest_parsed_time": None,
                    "metadata": {
                        "frontend_label": "Jin10 实时快讯",
                        "latest_raw_ref": {
                            "path": "storage/outputs/jin10/flash_cache.json",
                            "published_at": "2026-06-18T08:03:00+00:00",
                        },
                        "latest_artifact_mtime": "2026-06-18T08:03:00+00:00",
                        "notes": "高频缓存源",
                    },
                },
            ]
        },
    )
    monkeypatch.setattr("apps.api.services.scheduler_service._get_data_source_status", lambda db: {"ok": 2, "error": 0, "not_connected": 0, "total": 2})
    monkeypatch.setattr("apps.api.services.scheduler_service._get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr("apps.api.services.scheduler_service._get_artifacts_summary", lambda: {"today_count": 0, "recent_outputs": []})
    monkeypatch.setattr("apps.api.services.scheduler_service._get_flash_stats", lambda: {"total": 0, "key_events": 0, "unanalyzed_key_events": 0})

    payload = get_scheduler_overview(session, days=30, limit=20)
    assert payload["node_bindings"]["macro_collect"]["run_id"] == str(macro_run.id)
    assert payload["node_bindings"]["cme_parse"]["available"] is False

    assert payload["cron_jobs_source"] == "dagster"
    assert payload["cron_jobs_error"] is None
    assert payload["input_source_summary"] == {"total": 2, "connected": 1, "data_only": 1, "waiting": 0}
    assert payload["summary"]["input_sources_connected"] == 1
    assert payload["summary"]["input_sources_data_only"] == 1

    by_key = {item["source_key"]: item for item in payload["input_source_matrix"]}
    fred = by_key["fred"]
    assert fred["source_label"] == "FRED 官方宏观主源"
    assert fred["task_log_status"] == "connected"
    assert "macro_collect" in fred["expected_task_types"]
    assert fred["latest_task_run"]["run_id"] == str(macro_run.id)
    assert fred["recent_task_types"] == ["macro_collect"]

    flash = by_key["jin10_flash"]
    assert flash["task_log_status"] == "data_only"
    assert flash["latest_task_run"] is None
    assert flash["latest_artifact"] == "storage/outputs/jin10/flash_cache.json"


def test_scheduler_overview_matches_jin10_refresh_tasks_to_input_sources(monkeypatch) -> None:
    session = _make_session()
    flash_run = _seed_run(
        session,
        name="Jin10 快讯刷新",
        task_type="jin10_refresh_jin10_flash",
        trade_date="2026-06-18",
    )

    monkeypatch.setattr(
        "apps.api.services.scheduler_service.get_data_source_statuses",
        lambda: {
            "sources": [
                {
                    "source_key": "jin10_flash",
                    "source_name": "Jin10 Flash",
                    "source_group": "news",
                    "source_type": "api",
                    "access_method": "jin10_mcp_list_flash",
                    "status": "ok",
                    "configured": True,
                    "raw_ingested": True,
                    "parsed": False,
                    "analysis_ready": False,
                    "health_state": "healthy",
                    "readiness_state": "ready",
                    "gate_state": "open",
                    "gating_reason": None,
                    "latest_raw_time": "2026-06-18T08:00:00+00:00",
                    "latest_parsed_time": None,
                    "metadata": {"frontend_label": "Jin10 实时快讯"},
                }
            ]
        },
    )
    monkeypatch.setattr("apps.api.services.scheduler_service._get_data_source_status", lambda db: {"ok": 1, "error": 0, "not_connected": 0, "total": 1})
    monkeypatch.setattr("apps.api.services.scheduler_service._get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr("apps.api.services.scheduler_service._get_artifacts_summary", lambda: {"today_count": 0, "recent_outputs": []})
    monkeypatch.setattr("apps.api.services.scheduler_service._get_flash_stats", lambda: {"total": 0, "key_events": 0, "unanalyzed_key_events": 0})

    payload = get_scheduler_overview(session, days=30, limit=20)

    item = payload["input_source_matrix"][0]
    assert item["source_key"] == "jin10_flash"
    assert item["task_log_status"] == "connected"
    assert item["latest_task_run"]["run_id"] == str(flash_run.id)
    assert item["recent_task_types"] == ["jin10_refresh_jin10_flash"]


def test_input_source_matrix_current_disable_overrides_historical_success(monkeypatch) -> None:
    session = _make_session()
    flash_run = _seed_run(
        session,
        name="Jin10 快讯历史刷新",
        task_type="jin10_refresh_jin10_flash",
        trade_date="2026-06-18",
    )
    monkeypatch.setattr(
        "apps.api.services.scheduler_service.get_data_source_statuses",
        lambda: {
            "sources": [
                {
                    "source_key": "jin10_flash",
                    "source_name": "Jin10 Flash",
                    "source_group": "news",
                    "source_type": "api",
                    "access_method": "jin10_mcp_list_flash",
                    "status": "disabled",
                    "configured": False,
                    "raw_ingested": True,
                    "parsed": True,
                    "analysis_ready": False,
                    "health_state": "unavailable",
                    "readiness_state": "not_configured",
                    "gate_state": "closed",
                    "gating_reason": "not_configured",
                    "latest_raw_time": "2026-06-18T08:00:00+00:00",
                    "latest_parsed_time": "2026-06-18T08:01:00+00:00",
                    "metadata": {
                        "runtime_control": {
                            "enabled": False,
                            "reason": "disabled_by_settings: FINANCE_AGENT_DISABLE_JIN10",
                        },
                    },
                },
            ],
        },
    )

    matrix = scheduler_service._build_input_source_matrix([flash_run])

    assert len(matrix) == 1
    item = matrix[0]
    assert item["configured"] is False
    assert item["raw_ingested"] is True
    assert item["parsed"] is True
    assert item["analysis_ready"] is False
    assert item["status"] == "disabled"
    assert item["readiness_state"] == "not_configured"
    assert item["task_log_status"] == "waiting"
    assert item["task_log_label"] == "当前已禁用，保留历史任务与数据记录"
    assert item["latest_task_run"]["run_id"] == str(flash_run.id)
    assert item["recent_task_types"] == ["jin10_refresh_jin10_flash"]
    assert "FINANCE_AGENT_DISABLE_JIN10" in item["notes"]
    assert scheduler_service._summarize_input_source_matrix(matrix) == {
        "total": 1,
        "connected": 0,
        "data_only": 0,
        "waiting": 1,
    }


def test_scheduler_overview_matches_premarket_step_logs_to_news_sources(monkeypatch) -> None:
    session = _make_session()
    premarket_run = _seed_run(
        session,
        name="主流程运行",
        task_type="premarket",
        trade_date="2026-06-21",
        status=TaskStatus.degraded,
    )
    _seed_step(session, run=premarket_run, name="news_collect", step_order=0)
    _seed_step(session, run=premarket_run, name="news_feature", step_order=1)
    _seed_step(session, run=premarket_run, name="news_brief", step_order=2)

    monkeypatch.setattr(
        "apps.api.services.scheduler_service.get_data_source_statuses",
        lambda: {
            "sources": [
                {
                    "source_key": "gdelt_news",
                    "source_name": "GDELT News",
                    "source_group": "news",
                    "source_type": "api",
                    "access_method": "gdelt",
                    "status": "ok",
                    "configured": True,
                    "raw_ingested": True,
                    "parsed": True,
                    "analysis_ready": False,
                    "health_state": "healthy",
                    "readiness_state": "ready",
                    "gate_state": "open",
                    "gating_reason": None,
                    "latest_raw_time": "2026-06-21T08:03:00+00:00",
                    "latest_parsed_time": "2026-06-21T08:04:00+00:00",
                    "metadata": {"frontend_label": "GDELT 新闻流"},
                }
            ]
        },
    )
    monkeypatch.setattr("apps.api.services.scheduler_service._get_data_source_status", lambda db: {"ok": 1, "error": 0, "not_connected": 0, "total": 1})
    monkeypatch.setattr("apps.api.services.scheduler_service._get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr("apps.api.services.scheduler_service._get_artifacts_summary", lambda: {"today_count": 0, "recent_outputs": []})
    monkeypatch.setattr("apps.api.services.scheduler_service._get_flash_stats", lambda: {"total": 0, "key_events": 0, "unanalyzed_key_events": 0})

    payload = get_scheduler_overview(session, days=30, limit=20)

    item = payload["input_source_matrix"][0]
    assert item["source_key"] == "gdelt_news"
    assert item["task_log_status"] == "connected"
    assert item["latest_task_run"]["run_id"] == str(premarket_run.id)
    assert item["recent_task_types"] == ["news_collect", "news_feature", "news_brief"]


def test_scheduler_node_detail_and_uuid_routes():
    from datetime import date
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from apps.api.services.execution_event_service import emit_execution_event
    from database.models.engine import get_db

    session = _make_session()
    run = _seed_run(session, name="Premarket", task_type="premarket", trade_date="2026-06-18")
    step = _seed_step(session, run=run, name="cme_parse_op", step_order=1)
    emit_execution_event(
        session,
        run_id=str(run.id),
        task_id=str(step.id),
        event_type="step_success",
        payload={"message": "completed", "private_debug": "hidden"},
    )
    session.add(
        AgentOutput(
            id="output-1",
            agent_name="cme_options_agent",
            module="options",
            asset="XAUUSD",
            run_id=str(run.id),
            snapshot_id="snapshot-1",
            trade_date=date(2026, 6, 18),
            status="partial",
            bias="neutral",
            confidence=0.5,
            payload={},
            payload_sha256="hash",
        )
    )
    session.commit()
    app.dependency_overrides[get_db] = lambda: session
    try:
        client = TestClient(app)
        detail = client.get("/api/scheduler/nodes/cme_parse").json()
        assert detail["available"] and detail["run_id"] == str(run.id)
        assert detail["steps"][0]["name"] == "cme_parse_op"
        assert detail["events"][0]["task_id"] == str(step.id)
        assert detail["events"][0]["payload"] == {"message": "completed"}
        agent = client.get("/api/scheduler/nodes/cme_agent").json()
        assert (agent["agent_output_id"], agent["run_id"], agent["status"]) == ("output-1", str(run.id), "partial")
        assert client.get("/api/scheduler/nodes/macro_collect").json()["available"] is False
        assert client.get("/api/scheduler/nodes/no-such-node").status_code == 404
        assert client.get("/api/runs/cme_parse").status_code == 400
    finally:
        app.dependency_overrides.pop(get_db)
        session.close()

def test_rare_node_binds_latest_match_outside_recent_page(monkeypatch):
    session = _make_session()
    old = _seed_run(session, name="collect", task_type="macro_collect", trade_date="2026-06-15")
    latest = _seed_run(session, name="collect", task_type="macro_collect", trade_date="2026-06-16")
    old.created_at = datetime(2026, 6, 15, tzinfo=UTC)
    latest.created_at = datetime(2026, 6, 16, tzinfo=UTC)
    session.add_all([TaskRun(name="frequent collector", task_type="technical") for _ in range(401)])
    session.commit()
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    payload = get_scheduler_overview(session, limit=1)
    assert payload["task_runs"][0]["task_type"] == "technical"
    binding = payload["node_bindings"]["macro_collect"]
    assert binding["run_id"] == str(latest.id)
    assert scheduler_service.get_scheduler_node(session, "macro_collect") == binding


def test_overview_distinguishes_empty_and_unavailable_sections(tmp_path, monkeypatch):
    from sqlalchemy import text

    session = _make_session()
    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: {})
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(storage))
    complete = get_scheduler_overview(session)
    assert complete["overview_source"] == "api"
    assert complete["data_completeness"] == "complete"
    assert complete["missing_sections"] == []
    assert complete["summary"]["data_sources_total"] == complete["summary"]["artifacts_today"] == 0

    session.execute(text("DROP TABLE data_source_status"))
    storage.rmdir()
    partial = get_scheduler_overview(session)
    assert partial["overview_source"] == "api"
    assert partial["data_completeness"] == "partial"
    assert partial["missing_sections"] == ["data_sources", "artifacts"]
    assert partial["data_source_status"] is partial["artifacts_summary"] is None
    assert partial["summary"]["data_sources_total"] is partial["summary"]["artifacts_today"] is None
    assert partial["task_runs"] == []


def test_overview_counts_failed_runs_on_sqlite_and_marks_stats_missing_on_error(tmp_path, monkeypatch):
    from database.models.task import TaskStatus

    session = _make_session()
    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: {"total": 2, "key_events": 1, "unanalyzed_key_events": 0})
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(storage))

    failed = _seed_run(session, name="failed-run", task_type="macro_collect", trade_date="2026-06-16")
    failed.status = TaskStatus.failed
    ok = _seed_run(session, name="ok-run", task_type="macro_collect", trade_date="2026-06-16")
    ok.status = TaskStatus.success
    session.commit()

    overview = get_scheduler_overview(session)
    assert overview["data_completeness"] == "complete"
    assert overview["summary"]["failed_count"] == 1
    assert overview["summary"]["success_count"] == 1
    assert overview["daily_summary"][0]["failed"] == 1
    assert overview["daily_summary"][0]["success"] == 1

    monkeypatch.setattr(scheduler_service, "_build_task_stats", lambda *_a, **_k: None)
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: None)
    degraded = get_scheduler_overview(session)
    assert degraded["data_completeness"] == "partial"
    assert "task_stats" in degraded["missing_sections"]
    assert "flash_stats" in degraded["missing_sections"]
    assert degraded["summary"]["total_runs"] is None
    assert degraded["summary"]["returned_runs"] == 2
    assert degraded["summary"]["failed_count"] is None
    assert degraded["summary"]["success_count"] is None
    assert degraded["summary"]["flash_total"] is None


def test_overview_window_counts_are_independent_of_detail_limit(monkeypatch):
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from database.models.engine import get_db

    now = datetime(2026, 6, 18, 12, tzinfo=UTC)
    since = now - timedelta(days=30)
    monkeypatch.setattr(scheduler_service, "utc_now", lambda: now)
    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: {})

    with _make_session() as session:
        rows = [(now, TaskStatus.success)] * 101 + [
            (since, TaskStatus.partial_success),
            (since, TaskStatus.degraded),
            (since, TaskStatus.running),
            (since, TaskStatus.pending),
            (since, TaskStatus.cancelled),
            (since - timedelta(microseconds=1), TaskStatus.failed),
            (now + timedelta(microseconds=1), TaskStatus.failed),
        ]
        session.add_all([
            TaskRun(name=f"window-{i}", task_type="technical", status=status, created_at=timestamp)
            for i, (timestamp, status) in enumerate(rows)
        ])
        session.commit()
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
        client = TestClient(app)
        for limit in (100, 200):
            response = client.get("/api/scheduler/overview", params={"days": 30, "limit": limit})
            assert response.status_code == 200
            payload = response.json()
            summary = payload["summary"]
            counts = [summary[f"{group}_count"] for group in ("success", "failed", "running", "pending", "other")]
            assert counts == [102, 1, 1, 1, 1]
            assert summary["total_runs"] == sum(counts) == 106
            assert summary["today_runs"] == 101
            assert summary["returned_runs"] == len(payload["task_runs"]) == min(limit, 106)
            assert all(run["status"] != "failed" for run in payload["task_runs"])
            assert sum(day["total"] for day in payload["daily_summary"]) == 106
            assert payload["category_stats"]["data_collection"]["total"] == 106
            assert payload["category_stats"]["data_collection"]["failed"] == summary["failed_count"]


def test_scheduler_api_finds_older_failure_by_page_group_and_search(monkeypatch):
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from database.models.engine import get_db

    now = datetime(2026, 6, 18, 0, 1, tzinfo=UTC)
    monkeypatch.setattr(scheduler_service, "utc_now", lambda: now)
    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: {})
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    with _make_session() as session:
        old = TaskRun(name="A-old", task_type="technical", status=TaskStatus.failed, trade_date="2026-06-16",
                      created_at=now - timedelta(minutes=2))
        session.add(old)
        session.add_all(TaskRun(name=f"B-{i:02}", status=TaskStatus.success, created_at=now) for i in range(100))
        session.commit()
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
        client = TestClient(app)

        def read(**params):
            response = client.get("/api/scheduler/overview", params={"days": 30, "limit": 100, **params})
            assert response.status_code == 200
            return response.json()

        first = read()
        assert (first["offset"], first["limit"], first["filtered_total"], first["has_more"]) == (0, 100, 101, True)
        # Both 23:59 and 00:01 UTC fall on the same Beijing day.
        assert first["summary"]["today_runs"] == 101
        assert len(first["task_runs"]) == 100
        assert first["trade_dates"] == ["2026-06-16"]
        assert read(trade_date="2026-06-17")["task_runs"] == []
        for params, total in [({"offset": 100}, 101), ({"status_group": "failed"}, 1), ({"search": "A-OLD"}, 1),
                              ({"trade_date": "2026-06-16"}, 1), ({"search": str(old.id)}, 1)]:
            result = read(**params)
            assert result["summary"]["total_runs"] == 101
            assert result["summary"]["failed_count"] == 1
            assert result["filtered_total"] == total
            assert result["offset"] == params.get("offset", 0)
            assert not result["has_more"]
            assert [row["run_id"] for row in result["task_runs"]] == [str(old.id)]

        for sort_by in ("name", "task_name"):
            first_by_name = read(sort_by=sort_by, sort_dir="asc")
            second_by_name = read(sort_by=sort_by, sort_dir="asc", offset=100)
            assert [row["task_name"] for row in first_by_name["task_runs"]] == ["A-old", *[f"B-{i:02}" for i in range(99)]]
            assert [row["task_name"] for row in second_by_name["task_runs"]] == ["B-99"]
            assert read(sort_by=sort_by, sort_dir="desc")["task_runs"][0]["task_name"] == "B-99"
        assert read(sort_by="duration_ms", sort_dir="asc")["task_runs"] == first["task_runs"]

        for invalid in [{"offset": -1}, {"status_group": "unknown"}, {"sort_by": "unknown"}, {"sort_dir": "up"}]:
            assert client.get("/api/scheduler/overview", params=invalid).status_code == 422


@pytest.mark.parametrize("failure", [SQLAlchemyError, RuntimeError])
def test_scheduler_window_is_immutable_after_new_write_and_daily_failure(monkeypatch, failure):
    from fastapi.testclient import TestClient
    from unittest.mock import patch
    from apps.api.main import app
    from database.models.engine import get_db

    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: {})
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    monkeypatch.setattr(scheduler_service, "_get_artifacts_summary", lambda: {"today_count": 0})
    with _make_session() as session:
        created_at = datetime.now(UTC) - timedelta(minutes=1)
        session.add(TaskRun(name="original", status=TaskStatus.success, created_at=created_at))
        session.commit()
        build_stats = scheduler_service._build_task_stats

        def insert_between_reads(rows, now):
            with Session(session.get_bind()) as writer:
                writer.add(TaskRun(name="late", status=TaskStatus.failed, created_at=created_at))
                writer.commit()
            return build_stats(rows, now)

        with monkeypatch.context() as staged:
            staged.setattr(scheduler_service, "_build_task_stats", insert_between_reads)
            snapshot = get_scheduler_overview(session)
        assert snapshot["summary"]["total_runs"] == snapshot["filtered_total"] == 1
        assert [row["task_name"] for row in snapshot["task_runs"]] == ["original"]
        assert snapshot["daily_summary"][0]["total"] == snapshot["category_stats"]["other"]["total"] == 1

        def fail_daily(_rows):
            raise failure("daily summary unavailable")

        monkeypatch.setattr(scheduler_service, "_build_daily_summary", fail_daily)
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
        with patch.object(session, "rollback", wraps=session.rollback) as rollback:
            response = TestClient(app).get("/api/scheduler/overview")
            assert rollback.call_count == int(failure is SQLAlchemyError)
        assert response.status_code == 200
        partial = response.json()
        assert partial["summary"]["total_runs"] == len(partial["task_runs"]) == 2
        assert partial["category_stats"]["other"]["total"] == 2
        assert partial["daily_summary"] is None
        assert partial["data_completeness"] == "partial"
        assert partial["missing_sections"] == ["daily_summary"]


def test_weekly_report_can_be_found_by_chinese_name_without_losing_the_run_identity(monkeypatch):
    now = datetime(2026, 12, 13, 6, tzinfo=UTC)
    monkeypatch.setattr(scheduler_service, "utc_now", lambda: now)
    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: {})
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    with _make_session() as session:
        session.add(TaskRun(name="gold_macro_weekly:weekly-run", task_type="gold_macro_weekly",
                            status=TaskStatus.success, trade_date="2026-12-11", created_at=now))
        session.add(TaskRun(name="macro_collect", task_type="macro_collect", status=TaskStatus.success,
                            trade_date="2026-12-11", created_at=now))
        session.commit()
        result = get_scheduler_overview(session, search="周报")
        row, = result["task_runs"]
        assert row["category"] == "report" and row["report_label"] == "黄金宏观周报"
        assert row["task_name"] == "gold_macro_weekly:weekly-run" and row["task_type"] == "gold_macro_weekly"
        assert result["category_stats"]["data_collection"]["total"] == 1
        assert result["category_stats"]["report"]["total"] == 1


def test_run_totals_and_daily_rows_share_beijing_midnight(monkeypatch):
    now = datetime(2026, 12, 14, 16, 1, tzinfo=UTC)
    monkeypatch.setattr(scheduler_service, "utc_now", lambda: now)
    monkeypatch.setattr(scheduler_service, "_get_dagster_schedule_status", lambda: ([], None))
    monkeypatch.setattr(scheduler_service, "_get_flash_stats", lambda: {})
    monkeypatch.setattr(scheduler_service, "get_data_source_statuses", lambda: {"sources": []})
    with _make_session() as db:
        for offset in (1, 2):
            at = now - timedelta(minutes=offset)
            db.add(TaskRun(name="startup", status=TaskStatus.success, task_type="startup_market",
                           started_at=at, ended_at=at + timedelta(seconds=1), created_at=at))
        db.commit()
        info = get_scheduler_overview(db)
        assert info["summary"]["today_runs"] == 1
        assert [r["date"] for r in info["daily_summary"]] == ["2026-12-15", "2026-12-14"]
        assert info["task_runs"][0]["started_at"] == "2026-12-15T00:00:00+08:00"
