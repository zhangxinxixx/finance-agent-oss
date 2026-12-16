"""Background bridge from the news calendar builder to typed DB publication.

The bridge receives the builder output and exact DWD bindings captured during
the point-in-time warehouse read.  It never collects, reads artifacts,
recomputes values, or commits the caller's transaction.  Manual/unbound
feature jobs may still write their existing artifacts, but do not create a
current publication authority.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from database.queries.calendar_results import (
    CalendarPersistenceOutcome,
    persist_calendar_snapshot as _persist_calendar_snapshot,
)
from database.queries.task_clock import get_task_clock


def task_context(session: Session | None, run_id: str | None) -> dict[str, Any] | None:
    """Return real task request ordering only for a dated, started TaskRun."""

    if not isinstance(session, Session) or not run_id:
        return None
    try:
        identity = UUID(str(run_id))
    except (TypeError, ValueError, AttributeError):
        return None
    task = get_task_clock(session, identity)
    if task is None or task.started_at is None or not task.trade_date:
        return None
    started = task.started_at
    if started.tzinfo is None or started.utcoffset() is None:
        started = started.replace(tzinfo=UTC)
    try:
        trade_date = date.fromisoformat(str(task.trade_date))
    except ValueError:
        return None
    return {
        "run_id": str(identity),
        "request_id": str(identity),
        "requested_at": started.astimezone(UTC),
        "business_date": trade_date,
    }


def persist_news_calendar(
    session: Session,
    *,
    snapshot: Mapping[str, Any],
    source_bindings: Mapping[str, Mapping[str, Any] | list[Mapping[str, Any]]] | None,
    run_id: str | None,
    business_date: date | str,
    request_id: str | None = None,
    requested_at: datetime | str | None = None,
) -> CalendarPersistenceOutcome | None:
    """Stage a typed calendar result when the caller is bound to a real task."""

    context = task_context(session, run_id)
    if context is None:
        return None
    if str(context["business_date"]) != str(business_date):
        # A task's real business date is authoritative; do not let an
        # artifact/manual date become current through a mismatched alias.
        from database.queries.calendar_results import CalendarPersistenceError

        raise CalendarPersistenceError("CALENDAR_TASK_DATE_MISMATCH")
    return _persist_calendar_snapshot(
        session,
        payload=snapshot,
        source_bindings=source_bindings,
        run_id=context["run_id"],
        business_date=context["business_date"],
        request_id=request_id or context["request_id"],
        # TaskRun.started_at is the request-order clock.  A feature artifact's
        # completion time must never reorder current publications.
        requested_at=context["requested_at"],
        publish=True,
    )
