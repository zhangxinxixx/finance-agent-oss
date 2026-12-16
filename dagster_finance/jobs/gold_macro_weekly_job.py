"""One registered system research edition per Friday, after Sunday's noon news refresh."""

from datetime import datetime
from pathlib import Path

from dagster import Config, Failure, RetryRequested, job, op

from apps.worker.pipelines.gold_period_review import run_weekly
from dagster_finance.resources.db import DbSessionResource


class WeeklyConfig(Config):
    storage_root: str
    scheduled_for: str


@op(required_resource_keys={"db_session"})
def gold_macro_weekly_op(context, config: WeeklyConfig):
    result = run_weekly(
        context.resources.db_session,
        Path(config.storage_root),
        scheduled_for=datetime.fromisoformat(config.scheduled_for),
    )
    if result["status"] == "waiting_for_news":
        # The slow path only reads the news task. Generation is never retried.
        raise RetryRequested(max_retries=6, seconds_to_wait=300)
    context.add_output_metadata({k: result[k] for k in ("status", "report_id", "new_model_calls")})
    if result["status"] not in {"generated", "already_registered"}:
        raise Failure(f"Weekly report not registered: {result['status']}")
    return result


@job(
    resource_defs={"db_session": DbSessionResource()}, tags={"pipeline": "gold_macro_weekly", "publication": "research"}
)
def gold_macro_weekly_job():
    gold_macro_weekly_op()
