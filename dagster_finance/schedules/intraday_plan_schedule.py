"""DST-aware canary schedules and a read-only sensor for committed spot bars."""

from datetime import UTC, datetime

from dagster import DefaultScheduleStatus, DefaultSensorStatus, RunRequest, SensorDefinition, SkipReason, schedule

from apps.analysis.strategy.intraday_v1.clock_and_day import evaluate_event_window
from apps.event_sla.sla_orchestrator import read_intraday_major_events
from apps.worker.pipelines.intraday_candidate_monitor import PERIODS, db_utc, spot_source
from database.queries.market import list_completed_market_candles
from dagster_finance.jobs.intraday_plan_job import intraday_candidate_monitor_job, intraday_plan_batch_job


def _batch_request(context, slot):
    tick = context.scheduled_execution_time.astimezone(UTC).isoformat()
    return RunRequest(
        run_key=f"intraday:{slot}:{tick}",
        run_config={"ops": {"intraday_plan_batch_op": {"config": {"slot_code": slot, "as_of": tick}}}},
    )


@schedule(
    job=intraday_plan_batch_job,
    cron_schedule="30 8 * * 1-5",
    execution_timezone="Asia/Shanghai",
    default_status=DefaultScheduleStatus.STOPPED,
)
def intraday_asia_open_schedule(context):
    return _batch_request(context, "ASIA_OPEN")


@schedule(
    job=intraday_plan_batch_job,
    cron_schedule="25 0 * * 1-5",
    execution_timezone="America/Chicago",
    default_status=DefaultScheduleStatus.STOPPED,
)
def intraday_europe_pre_schedule(context):
    return _batch_request(context, "EUROPE_PRE")


@schedule(
    job=intraday_plan_batch_job,
    cron_schedule="0 20 * * 1-5",
    execution_timezone="Asia/Shanghai",
    default_status=DefaultScheduleStatus.STOPPED,
    required_resource_keys={"db_session"},
)
def intraday_ny_pre_schedule(context):
    cutoff = context.scheduled_execution_time.astimezone(UTC)
    if evaluate_event_window(cutoff, read_intraday_major_events(context.resources.db_session, cutoff)).new_entry_paused:
        return SkipReason("US major event pre-warning window is active")
    return _batch_request(context, "NY_PRE")


@schedule(
    job=intraday_plan_batch_job,
    cron_schedule="25 10 * * 1-5",
    execution_timezone="America/Chicago",
    default_status=DefaultScheduleStatus.STOPPED,
)
def intraday_ny_morning_review_schedule(context):
    return _batch_request(context, "NY_MORNING_REVIEW")


def _committed_bar_request(context):
    now = datetime.now(UTC)
    # Ingestion commits the market_candles row and its DWD revision together.
    # Poll the index here; only the launched worker needs the history.
    versions = []
    for frame in ("5m", "15m"):
        rows = list_completed_market_candles(
            context.resources.db_session,
            asset="XAUUSD",
            timeframe=frame,
            as_of=now,
            source=spot_source(frame),
            bar_duration=PERIODS[frame],
            limit=1,
        )
        if rows:
            row = rows[0]
            versions.append(f"{frame}/{row.id}/{db_utc(row.updated_at).isoformat()}")
    key = "|".join(versions)
    if not key or key == context.cursor:
        return SkipReason("No newly committed closed 5m/15m candle")
    context.update_cursor(key)
    return RunRequest(
        run_key=key, run_config={"ops": {"intraday_candidate_monitor_op": {"config": {"as_of": now.isoformat()}}}}
    )


intraday_bar_close_sensor = SensorDefinition(
    name="intraday_bar_close_sensor",
    evaluation_fn=_committed_bar_request,
    job=intraday_candidate_monitor_job,
    minimum_interval_seconds=30,
    default_status=DefaultSensorStatus.STOPPED,
    required_resource_keys={"db_session"},
)
