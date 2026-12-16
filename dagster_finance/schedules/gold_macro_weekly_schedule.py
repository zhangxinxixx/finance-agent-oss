"""Local weekly research at 12:10 Beijing time on Sundays."""

from dagster import DefaultScheduleStatus, RunRequest, SkipReason, schedule

from apps.runtime.storage_paths import configured_storage_root
from apps.worker.pipelines.gold_period_review import weekly_trade_date
from dagster_finance.jobs.gold_macro_weekly_job import gold_macro_weekly_job


@schedule(
    name="gold_macro_weekly_sunday",
    job=gold_macro_weekly_job,
    cron_schedule="10 12 * * 0",
    execution_timezone="Asia/Shanghai",
    default_status=DefaultScheduleStatus.STOPPED,
    description="黄金宏观周报 · 周日 12:10 核对中午新闻后生成，周一早报接续",
)
def gold_macro_weekly_sunday(context):
    at = context.scheduled_execution_time
    root = configured_storage_root()
    if root is None or at is None:
        return SkipReason("Weekly report requires a configured local storage root and a scheduled time")
    day = weekly_trade_date(at)
    return RunRequest(
        run_key=f"gold_macro_weekly:{day}",
        tags={"trade_date": str(day), "scheduled_for": at.isoformat()},
        run_config={
            "ops": {
                "gold_macro_weekly_op": {
                    "config": {
                        "storage_root": str(root),
                        "scheduled_for": at.isoformat(),
                    }
                }
            }
        },
    )
