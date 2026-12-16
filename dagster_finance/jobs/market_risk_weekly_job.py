"""The system's weekly market-risk research job. No trading or external delivery."""

from datetime import datetime

from dagster import Config, Failure, job, op

from apps.runtime.storage_paths import configured_storage_root
from dagster_finance.resources.db import DbSessionResource


class MarketRiskWeek(Config):
    scheduled_for: str


@op(required_resource_keys={"db_session"})
def market_risk_weekly_op(context, config: MarketRiskWeek):
    from apps.worker.pipelines.market_risk_scheduled import run_scheduled

    root = configured_storage_root()
    if not root or not root.is_dir():
        raise Failure("Market risk weekly needs the configured system storage root")
    result = run_scheduled(
        context.resources.db_session,
        root,
        scheduled_for=datetime.fromisoformat(config.scheduled_for),
        dagster_run_id=context.run_id,
    )
    if result["status"] not in {"generated", "already_registered"}:
        raise Failure(f"Market risk weekly not registered: {result['status']}")
    context.add_output_metadata(
        {
            "status": result["status"],
            "report_id": result["report_id"],
            "run_id": result["run_id"],
            "quality": result["quality"]["status"],
            "input_sha256": result["input_sha256"],
            "publish_allowed": result["publish_allowed"],
            "model_calls": 0,
        }
    )
    return result


@job(
    resource_defs={"db_session": DbSessionResource()},
    tags={"pipeline": "market_risk_weekly", "publication": "research"},
)
def market_risk_weekly_job():
    market_risk_weekly_op()
