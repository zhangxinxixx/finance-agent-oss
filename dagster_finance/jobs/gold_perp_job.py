"""Official exchange feeds and an on-demand CoinGlass reference snapshot."""

from datetime import date
from pathlib import Path
from typing import Literal

from dagster import Config, Failure, ScheduleDefinition, job, op, schedule
from pydantic import Field

from apps.runtime.storage_paths import configured_storage_root
from apps.worker.gold_perp import collect_gold_perp


class GoldPerpConfig(Config):
    source: Literal["binance", "bybit", "coinglass"] = "binance"
    storage_root: str | None = None
    archive_date: str | None = None
    duration_seconds: int = Field(default=3600, gt=0)
    include_history: bool = True


@op(required_resource_keys={"db_session"})
def gold_perp_capture(context, config: GoldPerpConfig):
    root = Path(config.storage_root) if config.storage_root else configured_storage_root() or Path("storage")
    result = collect_gold_perp(
        context.resources.db_session, source=config.source, storage_root=root, dagster_run_id=context.run_id,
        duration_seconds=config.duration_seconds, include_history=config.include_history,
        archive_date=date.fromisoformat(config.archive_date) if config.archive_date else None,
    )
    if result["errors"]:
        raise Failure(description=" | ".join(result["errors"]), metadata={"task_run_id": result["task_run_id"]})
    return result


@job(description="Collect XAUUSDT venue facts or capture a CoinGlass comparison", tags={"pipeline": "gold_perp"})
def gold_perp_ingestion_job():
    gold_perp_capture()


@schedule(job=gold_perp_ingestion_job, cron_schedule="* * * * *", execution_timezone="UTC")
def binance_gold_perp_1m(context):
    return {"ops": {"gold_perp_capture": {"config": {
        "source": "binance", "include_history": context.scheduled_execution_time.minute % 5 == 0,
    }}}}


bybit_gold_perp_hourly = ScheduleDefinition(
    job=gold_perp_ingestion_job, name="bybit_gold_perp_hourly", cron_schedule="0 * * * *", execution_timezone="UTC",
    run_config={"ops": {"gold_perp_capture": {"config": {"source": "bybit", "duration_seconds": 3600}}}},
)
