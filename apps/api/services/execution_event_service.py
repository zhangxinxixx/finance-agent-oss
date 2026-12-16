"""Execution Event Service (P0 Observability Layer)

Provides minimal APIs for:
- emitting execution events
- querying run event timelines

This layer is intentionally lightweight and does NOT replace TaskRun/TaskStep.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy.orm import Session

from apps.runtime.execution_event_bridge import emit_execution_event as emit_execution_event
from database.models.execution import ExecutionEvent


def list_run_events(db: Session, run_id: str) -> list[dict[str, Any]]:
    events = (
        db.query(ExecutionEvent)
        .filter(ExecutionEvent.run_id == uuid.UUID(run_id))
        .order_by(ExecutionEvent.created_at.asc())
        .all()
    )

    return [
        {
            "id": str(e.id),
            "run_id": str(e.run_id),
            "task_id": str(e.task_id) if e.task_id else None,
            "event_type": e.event_type,
            "payload": json.loads(e.payload) if e.payload else {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in events
    ]
