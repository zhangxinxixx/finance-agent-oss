"""Real Dagster job, archived inputs, fake gateway. No collector or paid call."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

from dagster import DefaultScheduleStatus, build_schedule_context
import pytest
from sqlalchemy import select

from apps.output.gold_session_research import verified_period_bundle
from apps.worker.pipelines import gold_period_review as pipeline
from dagster_finance.jobs.gold_macro_weekly_job import gold_macro_weekly_job
from dagster_finance.schedules.gold_macro_weekly_schedule import gold_macro_weekly_sunday
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus
from tests.worker import test_gold_period_review as fixtures

harness = fixtures.harness
SUNDAY = datetime(2026, 12, 13, 4, 10, tzinfo=UTC)


def _clock(monkeypatch, at=SUNDAY):
    monkeypatch.setattr(pipeline, "datetime", type("Clock", (datetime,), {"now": staticmethod(lambda *_: at)}))
    monkeypatch.setattr(fixtures, "AS_OF", at)


def _news(db, at, status=TaskStatus.success, duration=4):
    task = TaskRun(
        name="news_refresh",
        task_type="news_refresh",
        status=status,
        trade_date="2026-12-13",
        created_at=at,
        updated_at=at + timedelta(minutes=duration),
        started_at=at,
        ended_at=at + timedelta(minutes=duration) if status != TaskStatus.running else None,
    )
    db.add(task)
    db.commit()
    return str(task.id)


def test_sunday_job_hands_one_verified_edition_to_monday(harness, monkeypatch, tmp_path):
    db, gateway = harness
    _clock(monkeypatch)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    assert gold_macro_weekly_sunday.cron_schedule == "10 12 * * 0"
    assert gold_macro_weekly_sunday.execution_timezone == "Asia/Shanghai"
    assert gold_macro_weekly_sunday.default_status == DefaultScheduleStatus.STOPPED
    (request,) = gold_macro_weekly_sunday.evaluate_tick(
        build_schedule_context(scheduled_execution_time=SUNDAY)
    ).run_requests
    assert request.run_key == "gold_macro_weekly:2026-12-11"
    news = _news(db, SUNDAY - timedelta(minutes=10))

    def execute():
        result = gold_macro_weekly_job.execute_in_process(run_config=request.run_config, resources={"db_session": db})
        return result.output_for_node("gold_macro_weekly_op")

    first = execute()
    assert first["status"] == "generated" and first["new_model_calls"] == 1
    weekly = db.get(ReportItem, first["report_id"])
    assert weekly.trade_date == fixtures.DAY
    assert verified_period_bundle(weekly, weekly.artifacts, tmp_path)
    assert not weekly.report_metadata["publish_allowed"] and not weekly.report_metadata["execution_ready"]
    root = Path(first["path"]).parent
    raw = json.loads((root / "frozen_inputs.json").read_text())
    assert raw["news_refresh"]["run_id"] == news and raw["news_refresh"]["status"] == "success"
    assert "周日午间新闻" in (root / "analysis.md").read_text()
    before = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    assert execute() == {"status": "already_registered", "report_id": first["report_id"], "new_model_calls": 0}
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()} == before
    assert gateway.chat_sync.call_count == 1
    assert len(db.scalars(select(ReportItem)).all()) == 1


def test_only_noon_news_counts_and_delay_never_spends_twice(harness, monkeypatch, tmp_path):
    db, gateway = harness
    _clock(monkeypatch)
    _news(db, SUNDAY - timedelta(hours=4))
    _news(db, SUNDAY - timedelta(minutes=10), TaskStatus.running)
    later = _news(db, SUNDAY - timedelta(minutes=9), TaskStatus.partial_success, duration=12)
    waiting = pipeline.run_weekly(db, tmp_path, scheduled_for=SUNDAY)
    assert waiting["status"] == "waiting_for_news" and waiting["new_model_calls"] == 0
    assert not db.scalar(select(TaskRun).where(TaskRun.task_type == "gold_macro_weekly"))
    gateway.chat_sync.assert_not_called()
    _clock(monkeypatch, SUNDAY + timedelta(minutes=5))
    result = pipeline.run_weekly(db, tmp_path, scheduled_for=SUNDAY)
    assert result["status"] == "generated"
    packet = json.loads((Path(result["path"]).parent / "frozen_inputs.json").read_text())
    assert packet["news_refresh"]["run_id"] == later
    assert packet["news_refresh"]["status"] == "partial_success"
    assert "部分完成" in Path(result["path"]).read_text()
    assert gateway.chat_sync.call_count == 1


def test_incomplete_noon_news_keeps_a_failed_task_and_no_report(harness, monkeypatch, tmp_path):
    db, gateway = harness
    _clock(monkeypatch, SUNDAY + timedelta(minutes=31))
    _news(db, SUNDAY - timedelta(minutes=10), TaskStatus.failed)
    with pytest.raises(ValueError, match="no completed"):
        pipeline.run_weekly(db, tmp_path, scheduled_for=SUNDAY)
    task = db.scalar(select(TaskRun).where(TaskRun.task_type == "gold_macro_weekly"))
    assert task.status == TaskStatus.failed and "no completed" in task.error_summary
    assert not db.scalar(select(ReportItem))
    gateway.chat_sync.assert_not_called()


def test_tick_cannot_register_existing_manual_draft(harness, monkeypatch, tmp_path):
    db, gateway = harness
    _clock(monkeypatch)
    pipeline.run(db, tmp_path, day=fixtures.DAY, cadence="weekly", action="draft")
    result = pipeline.run_weekly(db, tmp_path, scheduled_for=SUNDAY)
    assert result["status"] == "draft" and result["new_model_calls"] == 0
    assert not db.scalar(select(ReportItem)) and gateway.chat_sync.call_count == 1


@pytest.mark.parametrize("at", [SUNDAY - timedelta(days=1), SUNDAY.replace(minute=0), SUNDAY.replace(tzinfo=None)])
def test_wrong_slot_cannot_issue_report(at):
    with pytest.raises(ValueError):
        pipeline.weekly_trade_date(at)


def test_unverified_weekly_body_fails_before_registration(harness, monkeypatch, tmp_path):
    db, gateway = harness
    _clock(monkeypatch)
    _news(db, SUNDAY - timedelta(minutes=10))
    monkeypatch.setattr(fixtures, "body_for", lambda cadence: "## 未完成的草稿")
    with pytest.raises(ValueError, match="incomplete"):
        pipeline.run_weekly(db, tmp_path, scheduled_for=SUNDAY)
    assert not db.scalar(select(ReportItem))
    assert gateway.chat_sync.call_count == 1
    assert pipeline.run_weekly(db, tmp_path, scheduled_for=SUNDAY)["new_model_calls"] == 0
    assert gateway.chat_sync.call_count == 1
