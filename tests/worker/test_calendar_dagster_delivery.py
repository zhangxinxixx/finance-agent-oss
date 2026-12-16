"""Real news feature op -> committed calendar -> existing HTTP reader.

Inputs are synthetic DWD records in a migrated file database. No collectors,
LLM responses, persistence functions or business read models are replaced.
"""

from dataclasses import replace
from datetime import datetime, timedelta
import os
from uuid import uuid4

from alembic import command
from dagster import job, op, resource
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from apps.api.routes.event_flow_routes import router
from apps.worker.pipelines.news import NewsPipelineState
from dagster_finance.ops.news import news_feature_op
from database.migrations.runtime import build_alembic_config
from database.models.calendar_results import CalendarPublicationEvent, CalendarResult
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep
from tests.api.test_calendar_read_model import NOW, save_calendar
from tests.data_layer.test_news_warehouse_context import add_fact, item


EVALUATED_AT = NOW + timedelta(minutes=3)


class FeatureClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return EVALUATED_AT.astimezone(tz) if tz else EVALUATED_AT.replace(tzinfo=None)


@pytest.fixture
def delivery(tmp_path, monkeypatch):
    postgres_url = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    admin = None
    schema = f"calendar_delivery_{uuid4().hex}"
    if postgres_url:
        target = make_url(postgres_url)
        assert target.get_backend_name() == "postgresql" and target.host == "127.0.0.1"
        assert target.port not in {None, 5432, 55432}, "runtime databases are not test targets"
        admin = create_engine(target)
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        url = target.update_query_dict({"options": f"-csearch_path={schema}"}).render_as_string(hide_password=False)
    else:
        url = f"sqlite:///{tmp_path / 'calendar.sqlite'}"
    command.upgrade(build_alembic_config(url), "head")
    engine = create_engine(url)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    monkeypatch.setenv("FINANCE_AGENT_DISABLE_JIN10", "1")
    monkeypatch.setattr("apps.worker.pipelines.news.datetime", FeatureClock)
    monkeypatch.setattr("apps.api.services.page_calendar_read_model_service.datetime", FeatureClock)
    monkeypatch.setattr("database.models.engine.SessionLocal", sessionmaker(bind=engine))
    run_id = uuid4()
    raw = replace(
        item(payload={"start_date": "2026-11-05", "end_date": "2026-11-05"}),
        source_key="fomc_calendar", feed_key="fomc_meetings", event_type="fomc_meeting",
        duplicate_key="calendar:new", title="New committed FOMC schedule",
    )
    with Session(engine) as db:
        save_calendar(db, title="Old calendar")
        db.add(TaskRun(id=run_id, name="calendar-delivery", task_type="premarket",
                       status=TaskStatus.running, started_at=NOW + timedelta(minutes=1),
                       trade_date=NOW.date().isoformat()))
        db.flush()
        db.add(TaskStep(task_run_id=run_id, name="news_feature", status=StepStatus.running))
        add_fact(db, raw, run_id=str(run_id), version="b" * 64)
        db.commit()
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield engine, str(run_id), raw, client
    engine.dispose()
    if admin is not None:
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def execute_feature(engine, run_id, state, storage_root):
    @resource
    def db_session(_):
        with Session(engine) as db:
            yield db

    @op
    def input_state():
        return state

    @job(resource_defs={"db_session": db_session})
    def calendar_job():
        news_feature_op(input_state())

    return calendar_job.execute_in_process(
        run_id=run_id,
        run_config={"ops": {"news_feature_op": {"config": {"storage_root": str(storage_root)}}}},
        raise_on_error=False,
    )


def loaded_state(raw):
    return NewsPipelineState(
        retrieved_date=NOW.date().isoformat(), warehouse_status="loaded",
        warehouse_record_ids=[raw.duplicate_key], raw_items=[raw], new_items=[raw],
    )


@pytest.mark.skipif(not os.getenv("ANALYSIS_MEMORY_POSTGRES_URL"), reason="PostgreSQL task timestamp types")
@pytest.mark.parametrize("column_type", ["timestamp without time zone", "timestamp with time zone"])
def test_task_start_preserves_the_same_instant_for_calendar_and_warehouse(delivery, column_type):
    from apps.data_layer.warehouse_etl import producer_info
    from apps.worker.calendar_persistence import task_context

    engine, run_id, _, _ = delivery
    with Session(engine) as db:
        db.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
        # The isolated delivery schema can have the legacy column or the current ORM type.
        db.execute(text(f"ALTER TABLE task_runs ALTER COLUMN started_at TYPE {column_type}"))
        start = NOW + timedelta(minutes=1)
        db.execute(text("UPDATE task_runs SET started_at = :start WHERE id = :run_id"),
                   {"start": start, "run_id": run_id})
        assert task_context(db, run_id)["requested_at"] == start
        assert producer_info(db, run_id)["started_at"] == start


@pytest.mark.parametrize("missing_inputs", [False, True], ids=["not-loaded", "missing-record"])
def test_failed_feature_survives_session_close_and_replaces_old_calendar(delivery, tmp_path, missing_inputs):
    engine, run_id, raw, client = delivery
    state = loaded_state(raw) if missing_inputs else NewsPipelineState(warehouse_status="failed")
    if missing_inputs:
        state.warehouse_record_ids = ["missing-record"]
    reason = "DWD_NEWS_INPUTS_MISSING" if missing_inputs else "DWD_NEWS_INPUTS_NOT_LOADED"

    result = execute_feature(engine, run_id, state, tmp_path / "storage")

    assert not result.success
    assert reason in result.failure_data_for_node("news_feature_op").error.to_string()
    with Session(engine) as db:
        events = list(db.scalars(select(CalendarPublicationEvent).order_by(CalendarPublicationEvent.event_seq)))
        assert [row.status for row in events] == ["ready", "failed"]
        assert events[-1].run_id == run_id and reason in events[-1].reason
        assert events[-1].requested_at == NOW + timedelta(minutes=1)
    response = client.get("/api/events/calendar-summary")
    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    assert reason in response.json()["reason"]
    assert response.json()["events"] == []


def test_later_artifact_failure_rolls_back_calendar_before_recording_failure(delivery, tmp_path):
    engine, run_id, raw, client = delivery
    storage = tmp_path / "storage-is-a-file"
    storage.write_text("cannot create artifact directories here")

    result = execute_feature(engine, run_id, loaded_state(raw), storage)

    assert not result.success
    assert "NotADirectoryError" in result.failure_data_for_node("news_feature_op").error.to_string()
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(CalendarResult)) == 1
        assert list(db.scalars(select(CalendarPublicationEvent.status).order_by(CalendarPublicationEvent.event_seq))) == [
            "ready", "failed",
        ]
    assert client.get("/api/events/calendar-summary").json()["status"] == "unavailable"


def test_normal_feature_commits_new_calendar_and_registered_artifacts(delivery, tmp_path):
    engine, run_id, raw, client = delivery

    result = execute_feature(engine, run_id, loaded_state(raw), tmp_path / "storage")

    assert result.success
    response = client.get("/api/events/calendar-summary").json()
    assert response["status"] == "available"
    assert [row["title"] for row in response["events"]] == [raw.title]
    assert response["events"][0]["event_time"] is None
    assert response["events"][0]["actual"] is None
    with Session(engine) as db:
        step = db.scalar(select(TaskStep).where(TaskStep.name == "news_feature"))
        assert step.status == StepStatus.success and step.artifact_refs


def test_calendar_only_failure_keeps_independent_news_and_exposes_reason(delivery, tmp_path):
    engine, run_id, raw, client = delivery
    state = loaded_state(raw)
    state.retrieved_date = (NOW.date() + timedelta(days=1)).isoformat()

    result = execute_feature(engine, run_id, state, tmp_path / "storage")

    assert result.success
    assert state.calendar_persistence["status"] == "failed"
    assert "CALENDAR_TASK_DATE_MISMATCH" in state.calendar_persistence["reason"]
    response = client.get("/api/events/calendar-summary").json()
    assert response["status"] == "unavailable" and response["events"] == []
    assert "CALENDAR_TASK_DATE_MISMATCH" in response["reason"]
    with Session(engine) as db:
        step = db.scalar(select(TaskStep).where(TaskStep.name == "news_feature"))
        assert step.status == StepStatus.success and step.artifact_refs


def test_failure_record_error_is_reported_in_dagster(delivery, tmp_path):
    engine, run_id, _, _ = delivery
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text("""
                ALTER TABLE calendar_publication_event ADD CONSTRAINT test_calendar_failure_insert_rejected
                CHECK (status != 'failed')
            """))
        else:
            connection.execute(text("""
                CREATE TRIGGER reject_test_failure BEFORE INSERT ON calendar_publication_event
                WHEN NEW.status = 'failed'
                BEGIN SELECT RAISE(ABORT, 'test_calendar_failure_insert_rejected'); END
            """))

    result = execute_feature(engine, run_id, NewsPipelineState(warehouse_status="failed"), tmp_path / "storage")

    assert not result.success
    assert "test_calendar_failure_insert_rejected" in result.failure_data_for_node("news_feature_op").error.to_string()
