"""Read the producer's date and start instant for warehouse and calendar lineage."""

from uuid import UUID

from sqlalchemy import DateTime, select
from sqlalchemy.orm import Session

from database.models.task import TaskRun


def task_instant(session: Session, column):
    if session.get_bind().dialect.name == "postgresql":
        # Older installations stored the wall clock in a timestamp without time zone.
        # Use the writer's DB session timezone, leaving timestamptz values unchanged.
        return column.cast(DateTime(timezone=True))
    return column


def get_task_clock(session: Session, task_id: UUID):
    started = task_instant(session, TaskRun.started_at)
    return session.execute(
        select(TaskRun.trade_date, started.label("started_at")).where(TaskRun.id == task_id)
    ).one_or_none()
