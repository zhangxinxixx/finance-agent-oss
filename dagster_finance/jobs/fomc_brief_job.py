"""FOMC meeting research publication, isolated from trading and notification jobs."""

from datetime import date, datetime
from pathlib import Path

from dagster import Config, job, op

from apps.runtime.storage_paths import configured_storage_root


class FomcBriefConfig(Config):
    meeting_date: str
    decision_at: str
    press_at: str
    calendar_url: str
    stage: str


@op(required_resource_keys={"db_session"})
def fomc_brief_op(context, config: FomcBriefConfig):
    from apps.worker.fomc_brief import publish_fomc_brief

    return publish_fomc_brief(
        session=context.resources.db_session, storage_root=configured_storage_root() or Path("storage"),
        meeting_date=date.fromisoformat(config.meeting_date), decision_at=datetime.fromisoformat(config.decision_at),
        press_at=datetime.fromisoformat(config.press_at), calendar_url=config.calendar_url,
        run_id=context.run_id, stage=config.stage,
    )


@job(tags={"pipeline": "fomc_brief", "type": "research"})
def fomc_brief_job():
    fomc_brief_op()
