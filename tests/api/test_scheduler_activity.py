from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.main import app
from apps.api.services import scheduler_activity as activity
from database.models.engine import get_db
from database.models.task import TaskRun, TaskStatus, ensure_task_tables

NOW = datetime(2026, 12, 14, 16, 23, tzinfo=UTC)  # Beijing 00:23, December 15


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    ensure_task_tables(engine)
    monkeypatch.setattr(activity, "_systemctl", lambda *_: "Id=finance-agent-market-refresh.service\n"
                        "LoadState=loaded\nActiveState=inactive\nSubState=dead\nResult=success")
    with Session(engine) as session:
        yield session
    engine.dispose()


def register(db, status, minutes=1, kind="news_refresh"):
    at = NOW - timedelta(minutes=minutes)
    task = TaskRun(name=kind, task_type=kind, status=status, started_at=at, updated_at=at, created_at=at,
                   error_summary="private-diagnostic")
    db.add(task)
    db.commit()
    return str(task.id)


def execution(key, status, job="news_refresh_job"):
    at = (NOW - timedelta(minutes=2)).timestamp()
    return dict(runId=key, status=status, jobName=job, creationTime=at, startTime=at,
                updateTime=NOW.timestamp(), endTime=NOW.timestamp() if status in {"FAILURE", "SUCCESS"} else None)


def fixture_response(monkeypatch, *, active=(), known=(), recent=()):
    def post(url, **kw):
        assert "mutation" not in kw["json"]["query"]
        data = {"active": {"results": active}, "recent": {"results": recent}}
        if kw["json"]["variables"]["match"]:
            data["known"] = {"results": known}
        return httpx.Response(200, request=httpx.Request("POST", url), json={"data": data})
    monkeypatch.setattr(activity.httpx, "post", post)


def test_live_dagster_stage_wins_over_stale_task_without_duplicate(db, monkeypatch):
    uid = register(db, TaskStatus.running, minutes=80)
    record = execution(uid, "STARTED")
    record["stepStats"] = [{"stepKey": "news_feature_op", "status": "IN_PROGRESS"}]
    fixture_response(monkeypatch, active=[record], known=[execution(uid, "STARTED")])
    payload = activity.read_activity(db, now=NOW)
    assert payload["status"] == "ok" and payload["timezone"] == "Asia/Shanghai"
    [item] = payload["items"]
    assert (item["stage"], item["kind"], item["status"]) == ("提取事件与影响", "processing", "running")
    assert item["run_id"] == uid and item["started_at"] == "2026-12-15T00:21:00+08:00"
    assert "private-diagnostic" not in str(payload)


def test_orphan_is_not_running_and_business_result_survives_graphql_success(db, monkeypatch):
    orphan = register(db, TaskStatus.running, minutes=1460)
    idle = register(db, TaskStatus.running, minutes=70)
    pending = register(db, TaskStatus.pending)
    partial = register(db, TaskStatus.partial_success)
    blocked = register(db, TaskStatus.blocked, kind="gold_macro_daily_noon")
    fixture_response(monkeypatch, known=[execution(orphan, "FAILURE")], recent=[
        execution(partial, "SUCCESS"), execution(str(uuid4()), "SUCCESS", "gold_macro_daily_job"),
    ])
    items = activity.read_activity(db, now=NOW)["items"]
    assert {i["run_id"]: i["status"] for i in items} == {
        orphan: "failed", idle: "unconfirmed", pending: "queued", partial: "partial_success", blocked: "blocked",
    }
    assert len(list(db.scalars(select(TaskRun).where(TaskRun.status == TaskStatus.running)))) == 2


def test_oneshot_is_running_while_activating_and_installed_timer_is_not_work(db, monkeypatch):
    fixture_response(monkeypatch)
    def show(*args):
        assert args[0] == "show" and not any(arg.endswith(".timer") for arg in args)
        return ("Id=finance-agent-market-refresh.service\nLoadState=loaded\nActiveState=activating\n"
                "SubState=start\nResult=success\nExecMainStartTimestamp=Mon 2026-12-14 16:21:21 UTC\n"
                "ExecMainExitTimestamp=\nInvocationID=inv\n\nId=finance-agent-cme-refresh.service\n"
                "LoadState=loaded\nActiveState=inactive\nSubState=dead\nResult=success\n")
    monkeypatch.setattr(activity, "_systemctl", show)
    [item] = activity.read_activity(db, now=NOW)["items"]
    assert (item["kind"], item["status"], item["source"]) == ("collection", "running", "systemd")
    assert item["started_at"] == "2026-12-15T00:21:21+08:00" and item["ended_at"] is None


def test_route_preserves_partial_state_and_never_exposes_error_content(db, monkeypatch):
    register(db, TaskStatus.running, kind="startup_yields")
    def unavailable(*a, **kw):
        raise httpx.ConnectError("do-not-expose")
    monkeypatch.setattr(activity.httpx, "post", unavailable)
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = TestClient(app).get("/api/scheduler/activity")
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "partial" and "do-not-expose" not in response.text
        assert payload["items"][0]["name"] == "启动 · 美债收益率"
        assert [s["source"] for s in payload["sources"] if s["status"] != "ok"] == ["dagster"]
    finally:
        app.dependency_overrides.pop(get_db)


def test_total_outage_is_not_a_confirmed_empty_queue(db, monkeypatch):
    def db_down(*a):
        raise OperationalError("private", None, RuntimeError())
    monkeypatch.setattr(activity, "_database", db_down)
    monkeypatch.setattr(activity, "_systemctl", lambda *_: "")
    monkeypatch.setattr(activity.httpx, "post", lambda url, **kw: httpx.Response(
        200, request=httpx.Request("POST", url), json={"errors": [{"message": "private"}]}
    ))
    result = activity.read_activity(db, now=NOW)
    assert result["status"] == "unavailable" and result["items"] == [] and "private" not in str(result)


def test_no_active_jobs_is_distinct_from_a_failed_probe(db, monkeypatch):
    fixture_response(monkeypatch)
    result = activity.read_activity(db, now=NOW)
    assert result["status"] == "ok" and result["items"] == []


def test_startup_source_labels_and_partial_news_diagnostics_are_bounded(db, monkeypatch):
    import json
    from database.models.task import StepStatus, TaskStep

    fixture_response(monkeypatch)
    news = register(db, TaskStatus.partial_success)
    register(db, TaskStatus.running, kind="startup_news")
    db.add(TaskStep(task_run_id=UUID(news), name="news_collect", status=StepStatus.success,
        output_json=json.dumps({"news_collection": {"source_statuses": [
            {"source_key": "fred_calendar", "status": "unavailable", "warnings": ["secret"]},
            {"source_key": "gdelt_news", "status": "partial"},
            {"source_key": "fed_rss", "status": "success"},
        ]}})))
    db.commit()
    live, done = activity.read_activity(db, now=NOW)["items"]
    assert live["name"] == "启动 · 新闻与官方日历"
    assert done["detail"] == "fred_calendar 未取得完整数据、gdelt_news 部分可用"
    assert "secret" not in str(done)


@pytest.mark.parametrize("feed", ["market_odds", "fedwatch"])
def test_live_worker_join_uses_actual_step_binding_only(feed, db, monkeypatch, tmp_path):
    from dagster_finance.jobs import fedwatch_job, market_odds_job

    job_id = str(uuid4())
    active = execution(job_id, "STARTED", f"{feed}_refresh_job")
    fixture_response(monkeypatch, active=[active], known=[active])
    unrelated = register(db, TaskStatus.running, kind=f"{feed}_refresh")
    seen = []

    def observe(session, **kwargs):
        observed = activity.read_activity(session, now=datetime.now(UTC))["items"]
        running = [row for row in observed if row["status"] == "running"]
        assert len(running) == 2
        job_item = next(r for r in running if r["source"] == "dagster")
        assert job_item["run_id"] == job_id and kwargs["run_id"] in job_item["detail"]
        assert job_item["kind"] == "collection" and job_item["stage"]
        seen.append(kwargs["run_id"])
        return {"status": "ok", "source_health": {"status": "fresh"}, "source_refs": []}

    db.get(TaskRun, UUID(unrelated)).updated_at = datetime.now(UTC)
    db.commit()
    if feed == "fedwatch":
        monkeypatch.setattr(fedwatch_job, "refresh_fedwatch", observe)
        result = fedwatch_job.run_fedwatch_refresh(db, storage_root=tmp_path, dagster_run_id=job_id)
    else:
        monkeypatch.setattr(market_odds_job, "refresh_polymarket_market_odds", observe)
        result = market_odds_job.run_market_odds_refresh(db, storage_root=tmp_path, dagster_run_id=job_id)
    assert seen == [result["task_run_id"]]
    assert unrelated not in seen
