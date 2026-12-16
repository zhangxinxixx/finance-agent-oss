"""Sunday 12:30 in Shanghai, with one deterministic key per Friday."""

from dagster import DefaultScheduleStatus, RunRequest, SkipReason, schedule

from apps.worker.pipelines.market_risk_scheduled import trade_date
from dagster_finance.jobs.market_risk_weekly_job import market_risk_weekly_job


@schedule(
    name="market_risk_weekly_sunday",
    job=market_risk_weekly_job,
    cron_schedule="30 12 * * 0",
    execution_timezone="Asia/Shanghai",
    default_status=DefaultScheduleStatus.STOPPED,
    description="市场风险周报 · 周日北京时间 12:30 更新政策与流动性证据，生成当周研究稿",
)
def market_risk_weekly_sunday(context):
    slot = context.scheduled_execution_time
    if slot is None:
        return SkipReason("Weekly market risk requires a scheduled time")
    day = trade_date(slot)
    return RunRequest(
        run_key=f"market_risk_weekly:{day}",
        tags={"trade_date": str(day), "scheduled_for": slot.isoformat()},
        run_config={"ops": {"market_risk_weekly_op": {"config": {"scheduled_for": slot.isoformat()}}}},
    )
