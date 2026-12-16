"""Refresh news independently, with its own task and artifact lineage."""

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from dagster import EnvVar, Nothing, Out, job, op

from apps.premarket import materialize_premarket_task_steps
from apps.runtime.state_machine import transition_task_run
from apps.worker.pipelines.news import NEWS_STEPS, NewsPipelineState
from database.models.task import TaskRun, TaskStatus
from dagster_finance.ops.news import news_init_op, news_collect_op, news_feature_op, news_brief_op
from dagster_finance.ops.task_run_lifecycle import premarket_task_run_failure_hook
from dagster_finance.resources.db import DbSessionResource


@op(required_resource_keys={"db_session"}, out=Out(Nothing))
def news_refresh_start(context):
    db = context.resources.db_session
    run_id = UUID(context.run_id)
    run = db.get(TaskRun, run_id)
    if run is None:
        run = TaskRun(id=run_id, name="news_refresh", task_type="news_refresh", status=TaskStatus.pending,
                      trade_date=datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat())
        run.steps = [step for step in materialize_premarket_task_steps(run_id) if step.name in NEWS_STEPS]
        db.add(run)
        db.flush()
        transition_task_run(db, run, TaskStatus.running, source="dagster", reason="news_refresh_started")
        db.commit()


@op(required_resource_keys={"db_session"})
def news_refresh_complete(context, state: NewsPipelineState):
    db = context.resources.db_session
    run = db.get(TaskRun, UUID(context.run_id))
    partial = any(row.get("status") == "partial_success" for row in state.step_summaries.values())
    status = TaskStatus.partial_success if partial else TaskStatus.success
    transition_task_run(db, run, status, source="dagster", reason="news_refresh_completed", progress=1.0)
    db.commit()


@job(name="news_refresh_job", resource_defs={"db_session": DbSessionResource(database_url=EnvVar("DATABASE_URL"))},
     hooks={premarket_task_run_failure_hook})
def news_refresh_job():
    state = news_init_op(task_run_ready=news_refresh_start())
    news_refresh_complete(news_brief_op(news_feature_op(news_collect_op(state))))
