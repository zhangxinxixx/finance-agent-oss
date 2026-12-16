from dagster import DefaultScheduleStatus, schedule

from apps.runtime.storage_paths import configured_storage_root
from dagster_finance.jobs.news_refresh_job import news_refresh_job


@schedule(name="news_refresh_4h", job=news_refresh_job, cron_schedule="0 */4 * * *",
          execution_timezone="Asia/Shanghai", default_status=DefaultScheduleStatus.STOPPED)
def news_refresh_4h():
    root = configured_storage_root()
    if root is None:
        return {}
    return {"ops": {name: {"config": {"storage_root": str(root)}} for name in
                    ("news_collect_op", "news_feature_op", "news_brief_op")}}
