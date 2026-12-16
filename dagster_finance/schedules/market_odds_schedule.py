"""Configurable Polymarket market-odds refresh schedule (worker-deduplicated)."""

from __future__ import annotations

from datetime import UTC

from dagster import RunRequest, SkipReason, schedule

from apps.worker.market_odds import market_odds_settings
from dagster_finance.jobs.market_odds_job import market_odds_refresh_job


@schedule(
    job=market_odds_refresh_job,
    cron_schedule="15 * * * *",
    execution_timezone="UTC",
    name="market_odds_polymarket",
    description="Refresh primary-source Polymarket gold-macro market odds on configured interval",
)
def market_odds_polymarket_schedule(context):
    at = context.scheduled_execution_time
    if at is None:
        return SkipReason("scheduled_execution_time_missing")
    interval_minutes = market_odds_settings()["poll_interval_minutes"]
    interval_hours = max(1, interval_minutes // 60)
    if at.astimezone(UTC).hour % interval_hours != 0:
        return SkipReason("market_odds_interval_not_due")
    tick = at.astimezone(UTC).isoformat()
    return RunRequest(
        run_key=f"market_odds:{tick}",
        run_config={"ops": {"market_odds_refresh_op": {"config": {"scheduled_for": tick}}}},
        tags={"source": "polymarket", "pipeline": "market_odds"},
    )
