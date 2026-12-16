from datetime import UTC, date, datetime
from importlib import import_module
import json
from uuid import UUID

from dagster import DefaultScheduleStatus
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from apps.collectors.news.base import NewsCollectionResult
from apps.worker.pipelines import news
from dagster_finance.definitions import defs
from dagster_finance.jobs.news_refresh_job import news_refresh_job
from database.models.task import TaskRun, TaskStatus
from database.models.warehouse import LoadBatch
from database.migrations.runtime import run_database_migrations


@pytest.mark.parametrize("utc_hour", [16, 20, 0], ids=["shanghai-midnight", "shanghai-0400", "shanghai-0800"])
def test_off_by_default_independent_news_refresh(tmp_path, monkeypatch, utc_hour):
    instant = datetime(2026, 12, 14 if utc_hour else 15, utc_hour, tzinfo=UTC)
    business_date = date(2026, 12, 15)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(import_module("dagster_finance.jobs.news_refresh_job"), "datetime", Clock)
    monkeypatch.setattr(news, "datetime", Clock)
    schedule = defs.resolve_schedule_def("news_refresh_4h")
    assert schedule.job_name == news_refresh_job.name
    assert schedule.default_status == DefaultScheduleStatus.STOPPED
    assert schedule.execution_timezone == "Asia/Shanghai"
    assert schedule.cron_schedule == "0 */4 * * *"
    url = f"sqlite:///{tmp_path / 'news.db'}"
    engine = create_engine(url)
    run_database_migrations(url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("NEWS_WEB_SEARCH_FALLBACK_ENABLED", "false")
    monkeypatch.setenv("FINANCE_AGENT_DISABLE_JIN10", "1")
    called = []

    def collect(**kwargs):
        called.append("fixture")
        return NewsCollectionResult("fixture", "empty", [], [])

    def collectors(*, include_message_bridge):
        assert include_message_bridge is False
        return [("fixture", collect)]

    monkeypatch.setattr(news, "_collectors", collectors)
    config = {name: {"config": {"storage_root": str(tmp_path)}} for name in
              ("news_collect_op", "news_feature_op", "news_brief_op")}
    result = news_refresh_job.execute_in_process(run_config={"ops": config})
    assert result.success and called == ["fixture"]
    with Session(engine) as session:
        run = session.get(TaskRun, UUID(result.run_id))
        assert run.name == "news_refresh"
        assert run.trade_date == business_date.isoformat()
        assert run.status == TaskStatus.partial_success
        assert {step.name for step in run.steps} == news.NEWS_STEPS
        assert all(step.output_json for step in run.steps)
        feature = json.loads(next(step.output_json for step in run.steps if step.name == "news_feature"))
        assert feature["retrieved_date"] == run.trade_date
        assert "CALENDAR_TASK_DATE_MISMATCH" not in str(feature["official_calendar_persistence"])
        batches = session.scalars(select(LoadBatch).where(LoadBatch.dataset.in_(("news-events", "news-triggers"))))
        assert {(batch.dataset, batch.status, batch.producer_date) for batch in batches} == {
            ("news-events", "loaded", business_date), ("news-triggers", "loaded", business_date)
        }


def test_concurrent_checkpoint_updates_preserve_both_sources(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    start = Barrier(2)

    def update(key):
        start.wait(timeout=5)
        with news._collection_checkpoint_update(tmp_path) as state:
            state["sources"][key] = {"seen_duplicate_keys": [key]}

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, ["rss", "grok_bot"]))
    state = news._load_collection_checkpoints(tmp_path)
    assert set(state["sources"]) == {"rss", "grok_bot"}
