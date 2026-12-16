"""Database-only liquidity read model service.

The service selects an already registered publication and then reads the
immutable ``liquidity_view`` document for that exact ``MacroResult``.  It
never rebuilds a projection, reads a report file, or falls back to a prior
result when the newest publication/view is unavailable.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from apps.api.services import macro_service
from database.models.macro_results import MacroResult
from database.queries.macro_serving import (
    MacroServingError,
    read_liquidity_view,
    read_macro_publication,
)


class LiquidityReadError(ValueError):
    """Stable service error translated by the HTTP route."""

    def __init__(self, reason: str):
        self.reason = reason
        self.status_code = 503 if reason in {"database_unavailable", "schema_not_ready"} else 409
        super().__init__(reason)


def _unavailable(*, reason: str, channel: str, research_first: bool) -> dict[str, Any]:
    return {
        "schema_version": "liquidity_read_model.v1",
        "view_version": "liquidity_view.v1",
        "status": "unavailable",
        "reason": reason,
        "channel": channel,
        "research_first": research_first,
        "result_id": None,
        "snapshot_id": None,
        "trade_date": None,
        "groups": {},
        "source_refs": [],
        "interpretation": {"status": "unknown", "reason": reason},
    }


def _repository(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except MacroServingError as exc:
        if exc.reason in {"document_missing", "publication_missing", "result_missing"}:
            return None
        raise LiquidityReadError(exc.reason) from None


def _select_publication(
    session: Session,
    *,
    research_first: bool,
    channel: str | None = None,
    research_snapshot_id: str | None = None,
    run_id: str | None = None,
    trade_date: date | None = None,
):
    """Select the newest eligible parent, preserving current-failure blocks."""

    if channel is not None and channel not in {"market", "research"}:
        raise LiquidityReadError("invalid_channel")
    selected_channel = channel or ("research" if research_first else "market")
    if research_snapshot_id and selected_channel != "research":
        raise LiquidityReadError("ambiguous_parent")
    if research_snapshot_id and run_id:
        raise LiquidityReadError("ambiguous_parent")
    if research_snapshot_id or run_id or trade_date is not None:
        publication = _repository(
            read_macro_publication,
            session,
            channel=selected_channel,
            asset="XAUUSD",
            research_snapshot_id=research_snapshot_id,
            run_id=run_id,
            trade_date=trade_date,
        )
        if publication is None:
            return None
        if publication.status != "ready":
            raise LiquidityReadError("publication_blocked")
        return publication

    if selected_channel == "research":
        try:
            research = macro_service._registered_research(session)
        except macro_service.MacroReadError as exc:
            # A newer failed/unfinished research attempt is itself the latest
            # identity.  Do not silently fall back to market or an older view.
            raise LiquidityReadError(exc.reason) from None
        if research is not None or channel == "research":
            return research
    try:
        publication = _repository(
            read_macro_publication,
            session,
            channel="market",
            asset="XAUUSD",
        )
    except macro_service.MacroReadError as exc:
        raise LiquidityReadError(exc.reason) from None
    if publication is None:
        return None
    if publication.status != "ready":
        raise LiquidityReadError("publication_blocked")
    return publication


def _read_liquidity_from_session(
    session: Session,
    *,
    research_first: bool = True,
    channel: str | None = None,
    research_snapshot_id: str | None = None,
    run_id: str | None = None,
    trade_date: date | None = None,
) -> dict[str, Any]:
    """Return research-first or market-only liquidity evidence.

    A result that predates this view contract is returned as explicit
    ``unavailable`` rather than being projected at read time.
    """

    if channel is not None:
        research_first = channel == "research"
    response_channel = channel or ("research" if research_first else "market")
    if isinstance(trade_date, datetime):
        raise LiquidityReadError("invalid_trade_date")
    publication = _select_publication(
        session,
        research_first=research_first,
        channel=channel,
        research_snapshot_id=research_snapshot_id,
        run_id=run_id,
        trade_date=trade_date,
    )
    if publication is None:
        return _unavailable(reason="publication_missing", channel=response_channel, research_first=research_first)
    response_channel = publication.channel
    if publication.status != "ready":
        return _unavailable(reason="publication_blocked", channel=response_channel, research_first=research_first)
    if not publication.result_id:
        return _unavailable(reason="result_missing", channel=response_channel, research_first=research_first)

    body = _repository(read_liquidity_view, session, result_id=publication.result_id)
    if body is None:
        return _unavailable(reason="liquidity_view_missing", channel=response_channel, research_first=research_first)
    result = session.get(MacroResult, publication.result_id)
    if result is None:
        return _unavailable(reason="result_missing", channel=response_channel, research_first=research_first)
    payload = deepcopy(body)
    payload.update(
        {
            "schema_version": "liquidity_read_model.v1",
            "view_version": body.get("view_version", "liquidity_view.v1"),
            "channel": publication.channel,
            "research_first": research_first,
            "asset": publication.asset,
            "trade_date": publication.trade_date.isoformat() if isinstance(publication.trade_date, date) else None,
            "run_id": publication.run_id,
            "requested_at": publication.requested_at.isoformat() if publication.requested_at else None,
            "analysis_cutoff": result.analysis_cutoff.isoformat() if result.analysis_cutoff else None,
            "publication_status": publication.status,
            "publication_id": publication.id,
            "snapshot_id": publication.research_snapshot_id if publication.channel == "research" else publication.feature_snapshot_id,
            "research_snapshot_id": publication.research_snapshot_id,
            "feature_snapshot_id": publication.feature_snapshot_id,
            "result_status": result.status,
            "result_quality_status": result.quality_status,
            "result_quality_reason": result.quality_reason,
            "input_identity_status": result.input_identity_status,
            "data_version": {
                "schema_version": result.schema_version,
                "rule_version": result.rule_version,
                "input_set_hash": result.input_set_hash,
                "content_hash": result.content_hash,
            },
            "page_layer": "research" if publication.channel == "research" else "market",
        }
    )
    return payload


def get_liquidity_read_model(
    db: Session | None = None,
    *,
    research_first: bool = True,
    channel: str | None = None,
    research_snapshot_id: str | None = None,
    run_id: str | None = None,
    trade_date: date | None = None,
) -> dict[str, Any]:
    """Read a committed liquidity view through an independent DB session.

    ``db`` is only the source of the bind.  The caller's Session/Connection is
    never flushed, committed, rolled back, or closed; this prevents an API
    read from observing uncommitted publication attempts in its caller.
    """

    try:
        with macro_service._reader(db) as session:
            return _read_liquidity_from_session(
                session,
                research_first=research_first,
                channel=channel,
                research_snapshot_id=research_snapshot_id,
                run_id=run_id,
                trade_date=trade_date,
            )
    except LiquidityReadError:
        raise
    except macro_service.MacroReadError as exc:
        raise LiquidityReadError(exc.reason) from None
    except Exception as exc:
        from sqlalchemy.exc import SQLAlchemyError

        if isinstance(exc, SQLAlchemyError):
            raise LiquidityReadError("database_unavailable") from None
        raise


__all__ = ["LiquidityReadError", "get_liquidity_read_model"]
