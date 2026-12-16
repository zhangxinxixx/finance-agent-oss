"""Dagster entry points for deterministic intraday research and simulated fills."""

from datetime import datetime

from dagster import Config, job, op

from apps.worker.pipelines.intraday_candidate_monitor import monitor_intraday_candidates_on_bar_close
from apps.worker.pipelines.intraday_plan_pipeline import run_intraday_plan_batch


class BarCloseConfig(Config):
    as_of: str


class BatchConfig(BarCloseConfig):
    slot_code: str


@op(required_resource_keys={"db_session"})
def intraday_plan_batch_op(context, config: BatchConfig) -> str:
    db = context.resources.db_session
    with db.begin():
        batch = run_intraday_plan_batch(db, slot_code=config.slot_code, as_of=datetime.fromisoformat(config.as_of))
        return batch.batch_id


@op(required_resource_keys={"db_session"})
def intraday_candidate_monitor_op(context, config: BarCloseConfig) -> dict:
    db = context.resources.db_session
    with db.begin():
        return monitor_intraday_candidates_on_bar_close(db, as_of=datetime.fromisoformat(config.as_of))


@job
def intraday_plan_batch_job():
    intraday_plan_batch_op()


@job
def intraday_candidate_monitor_job():
    intraday_candidate_monitor_op()
