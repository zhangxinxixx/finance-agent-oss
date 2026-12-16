"""DB-only read model for typed COT and official ETF results."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.services._storage import _try_db_session
from database.models.macro_serving import MacroPublication
from database.queries.flow_results import get_flow_result_history, get_latest_flow_result


class FlowReadError(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        self.status_code = 503 if reason in {"database_unavailable", "schema_not_ready"} else 409
        super().__init__(reason)


@contextmanager
def _reader(db=None):
    session = None
    try:
        if db is None:
            session = _try_db_session()
        else:
            # A caller may already have flushed an unpublished result.  Use
            # the engine even for Connection-bound sessions so the reader
            # cannot join (or poison on SQL errors) the caller's transaction.
            bind = db.get_bind()
            session = Session(bind=bind.engine if isinstance(bind, Connection) else bind, autoflush=False)
        if session is None:
            raise FlowReadError("database_unavailable")
        with session.no_autoflush:
            yield session
    except SQLAlchemyError as exc:
        raise FlowReadError("database_unavailable") from exc
    finally:
        if session is not None:
            session.close()


def get_latest_flow_view(
    db=None,
    *,
    flow_kind: str,
    as_of: str | datetime | None = None,
    publication_channel: str = "market",
    macro_result_id: str | None = None,
    research_snapshot_id: str | None = None,
    report_type: str | None = None,
) -> dict[str, Any]:
    """Read a typed result bound to an exact macro publication identity."""

    if flow_kind not in {"official_etf", "cot"}:
        raise FlowReadError("invalid_flow_kind")
    if flow_kind == "cot" and report_type not in {"futures_only", "combined"}:
        raise FlowReadError("cot_report_type_required")
    cutoff = _cutoff(as_of)
    with _reader(db) as session:
        # Always resolve the active publication first.  A caller-provided
        # result_id is only an assertion about that active event; it cannot
        # bypass a newer failed/unavailable publication or select history.
        publication = _latest_publication(
            session,
            channel=publication_channel,
            research_snapshot_id=research_snapshot_id,
            as_of=cutoff,
        )
        if publication is None:
            return _missing(flow_kind, cutoff, publication_channel, None, research_snapshot_id, "macro_publication_missing")
        if publication.status != "ready" or not publication.result_id:
            return _missing(flow_kind, cutoff, publication_channel, publication.result_id, research_snapshot_id, "macro_publication_not_ready")
        if research_snapshot_id is not None and publication.research_snapshot_id != research_snapshot_id:
            return _missing(flow_kind, cutoff, publication_channel, publication.result_id, publication.research_snapshot_id, "research_snapshot_not_active")
        if macro_result_id is not None and macro_result_id != publication.result_id:
            return _missing(flow_kind, cutoff, publication_channel, publication.result_id, research_snapshot_id, "macro_result_not_active")
        parent = publication.result_id

        result = get_latest_flow_result(
            session,
            flow_kind=flow_kind,
            as_of=cutoff,
            report_type=report_type,
            publication_channel=publication_channel,
            parent_macro_result_id=parent,
            parent_research_snapshot_id=research_snapshot_id,
            execution_run_id=publication.run_id,
        )
        if result is None:
            return _missing(flow_kind, cutoff, publication_channel, parent, research_snapshot_id, "flow_result_unavailable")
        result["page_layer"] = "ADS"
        result["evaluated_at"] = cutoff.isoformat()
        return result


def get_flow_history_view(db=None, *, flow_kind: str, limit: int = 30) -> dict[str, Any]:
    with _reader(db) as session:
        return {
            "schema_version": "flow_history_view.v1",
            "flow_kind": flow_kind,
            "items": get_flow_result_history(session, flow_kind=flow_kind, limit=limit),
            "page_layer": "ADS",
        }


def _latest_publication(session: Session, *, channel: str, research_snapshot_id: str | None, as_of: datetime):
    if channel not in {"market", "research"}:
        raise FlowReadError("invalid_publication_channel")
    conditions = [
        MacroPublication.channel == channel,
        MacroPublication.asset == "XAUUSD",
        MacroPublication.trade_date <= as_of.date(),
        MacroPublication.requested_at <= as_of,
        MacroPublication.analysis_cutoff <= as_of,
    ]
    if research_snapshot_id is not None and channel != "research":
        raise FlowReadError("research_parent_requires_research_channel")
    # The parent is selected from publication identity, not from dates.  A
    # latest failed publication therefore blocks older ready flow results.
    return session.scalar(select(MacroPublication).where(*conditions).order_by(
        MacroPublication.trade_date.desc(), MacroPublication.requested_at.desc(), MacroPublication.event_seq.desc(),
    ).limit(1))


def _cutoff(value: str | datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise FlowReadError("invalid_as_of") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise FlowReadError("invalid_as_of")
    parsed = parsed.astimezone(UTC)
    if parsed > datetime.now(UTC):
        raise FlowReadError("future_as_of")
    return parsed


def _missing(flow_kind: str, cutoff: datetime, channel: str, parent: str | None, research_snapshot_id: str | None, reason: str):
    return {
        "schema_version": "flow_result_view.v1",
        "flow_kind": flow_kind,
        "status": "unavailable",
        "reason": reason,
        "result_id": None,
        "parent_macro_result_id": parent,
        "publication_channel": channel,
        "parent_research_snapshot_id": research_snapshot_id,
        "evaluated_at": cutoff.isoformat(),
        "official_etf": None if flow_kind == "official_etf" else None,
        "cot": None if flow_kind == "cot" else None,
        "page_layer": "ADS",
    }


__all__ = ["FlowReadError", "get_latest_flow_view", "get_flow_history_view"]
