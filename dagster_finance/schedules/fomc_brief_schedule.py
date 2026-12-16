"""One run per confirmed FOMC milestone. Evaluating a tick only reads local clock evidence."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from dagster import DefaultScheduleStatus, RunRequest, SkipReason, schedule

from apps.collectors.news.fomc_announcement_times import confirmed_meetings
from apps.runtime.storage_paths import configured_storage_root
from dagster_finance.jobs.fomc_brief_job import fomc_brief_job


@schedule(name="fomc_brief_watch", job=fomc_brief_job, cron_schedule="*/5 * * * *",
          execution_timezone="UTC", default_status=DefaultScheduleStatus.STOPPED)
def fomc_brief_watch(context):
    scheduled = context.scheduled_execution_time
    if scheduled is None:
        return SkipReason("Missing schedule tick time")
    tick = scheduled.astimezone(UTC)
    for meeting in confirmed_meetings(configured_storage_root() or Path("storage"), tick):
        decision = datetime.fromisoformat(meeting["decision_at"])
        press = datetime.fromisoformat(meeting["press_at"])
        milestones = (
            ("preview", decision - timedelta(days=1)),
            ("final_preview", decision - timedelta(hours=1)),
            ("pricing_lock", decision - timedelta(minutes=5)),
            ("statement", decision),
            ("statement_check", decision + timedelta(minutes=5)),
            ("press_conference", press),
            ("press_check", press + timedelta(minutes=30)),
            ("reaction", press + timedelta(minutes=90)),
            ("transcript_check", press + timedelta(hours=6)),
            ("final_check", press + timedelta(days=1)),
        )
        for stage, due in milestones:
            if timedelta(0) <= tick - due < timedelta(minutes=5):
                config = {k: meeting[k] for k in ("meeting_date", "decision_at", "press_at", "calendar_url")}
                config["stage"] = stage
                return RunRequest(
                    run_key=f"fomc:{meeting['meeting_date']}:{stage}",
                    run_config={"ops": {"fomc_brief_op": {"config": config}}},
                    tags={"fomc/meeting_date": meeting["meeting_date"], "fomc/stage": stage},
                )
    return SkipReason("No confirmed FOMC milestone due")
