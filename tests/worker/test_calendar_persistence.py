from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from apps.worker.calendar_persistence import persist_news_calendar
from database.models.calendar_results import CalendarPublicationEvent, CalendarResultBase
from database.models.task import TaskRun, TaskStatus
from database.queries.warehouse_news import list_warehouse_news_items
from tests.data_layer.test_news_warehouse_context import add_fact, item
from tests.helpers.warehouse import create_collection_schema


def test_worker_uses_task_start_for_publication_and_manual_job_has_no_authority():
    engine = create_engine("sqlite:///:memory:")
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    create_collection_schema(engine)
    CalendarResultBase.metadata.create_all(engine)
    with Session(engine) as db:
        run_id = uuid.uuid4()
        start = datetime(2026, 11, 3, 0, 30, tzinfo=UTC)
        db.add(TaskRun(
            id=run_id,
            name="premarket",
            task_type="premarket",
            status=TaskStatus.running,
            started_at=start,
            trade_date="2026-11-03",
        ))
        raw = item(payload={"start_date": "2026-11-05", "end_date": "2026-11-05"})
        add_fact(db, raw, run_id=str(run_id))
        bindings = {}
        list_warehouse_news_items(db, str(run_id), output_bindings=bindings)
        payload = {
            "status": "available", "source_key": "official_calendar", "feed_key": "upcoming_events",
            "as_of": "2026-11-03T01:00:00+00:00", "window_start_date": "2026-11-03",
            "window_end_date": "2026-11-17", "horizon_days": 14, "time_precision": "day",
            "events": [{"event_id": raw.duplicate_key, "event_type": "fomc_meeting", "title": "FOMC",
                        "start_date": "2026-11-05", "end_date": "2026-11-05",
                        "source_refs": [{"source_ref": raw.duplicate_key}]}],
        }
        outcome = persist_news_calendar(
            db, snapshot=payload, source_bindings=bindings, run_id=str(run_id), business_date="2026-11-03"
        )
        assert outcome is not None and outcome.status == "ready"
        publication = db.scalar(select(CalendarPublicationEvent))
        assert publication.requested_at == start
        assert persist_news_calendar(
            db, snapshot=payload, source_bindings=bindings, run_id="manual", business_date="2026-11-03"
        ) is None
