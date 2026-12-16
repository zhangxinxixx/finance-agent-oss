"""Runtime bridge for Execution Observability (P0).

This module is intentionally lightweight and imported by worker/runtime code.
It isolates DB event emission from business logic and never lets observability
failures break the business pipeline.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from database.models.execution import ExecutionEvent

logger = logging.getLogger(__name__)


def emit_execution_event(
    db: Session,
    *,
    run_id: str,
    task_id: str | None = None,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> ExecutionEvent:
    event = ExecutionEvent(
        id=uuid.uuid4(),
        run_id=uuid.UUID(run_id),
        task_id=uuid.UUID(task_id) if task_id else None,
        event_type=event_type,
        payload=json.dumps(payload or {}, ensure_ascii=False),
        created_at=datetime.now(timezone.utc),
    )
    db.add(event)
    db.flush()
    return event


def _emit_optional_event(db, run_id, task_id, event_type, payload):
    # begin_nested() flushes pending business changes first. Business errors
    # belong to the caller and must propagate outside the optional write.
    db.flush()
    try:
        connection = db.connection()
        if connection.dialect.name == "sqlite":
            driver_connection = getattr(connection.connection, "driver_connection", None)
            if driver_connection is None:
                raise RuntimeError("sqlite_driver_connection_unavailable")
            if not driver_connection.in_transaction:
                # sqlite3 legacy transaction mode otherwise commits an outermost SAVEPOINT on RELEASE.
                connection.exec_driver_sql("BEGIN")
        with db.begin_nested():
            emit_execution_event(db, run_id=run_id, task_id=task_id, event_type=event_type, payload=payload)
    except Exception as exc:
        context = dict(run_id=run_id, task_id=task_id, event_type=event_type, error_type=type(exc).__name__)
        db.info.setdefault("execution_event_failures", []).append(context)
        logger.warning("Execution event write failed: %s", context, extra=context)


def emit_run_event(
    db: Session,
    run_id: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> None:
    """Emit a run-scoped event (best-effort)."""
    _emit_optional_event(db, run_id, None, event_type, payload)


def emit_task_event(
    db: Session,
    run_id: str,
    task_id: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> None:
    """Emit a task/step-scoped event (best-effort)."""
    _emit_optional_event(db, run_id, task_id, event_type, payload)
