"""Scheduler entrypoint for daily source-health snapshots."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from apps.api.services.source_service import persist_data_source_health_snapshot
from database.models.analysis import ensure_analysis_tables
from database.models.engine import SessionLocal


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def record_daily_source_health_snapshot(
    *,
    session_factory: Callable[[], Any] = SessionLocal,
    snapshot_date: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist today's source-health snapshot from the current data-source read model."""
    today = _utc_now().date().isoformat()
    day = snapshot_date or (str(payload["snapshot_date"]) if payload is not None else today)
    if day != today and payload is None:
        raise ValueError("non-current snapshots require date-bound evidence")
    with session_factory() as session, session.begin():
        ensure_analysis_tables(session)
        return persist_data_source_health_snapshot(session, date=day, payload=payload)
