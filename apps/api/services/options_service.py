"""Read precomputed, published CME responses; never calculate on a request.

The background worker owns source reads, financial calculations, rendering and
materialization. An unavailable database/publication/document stays unavailable.
Legacy files are not an alternate authority for these public consumers.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from apps.analysis.options.decision import without_aggregate_gamma
from apps.analysis.options.expiry_comparison import has_expiry_gex
from apps.analysis.options.persistence import with_decision_read_fields
from apps.analysis.options.snapshot import read_snapshot_gex_aggregate, with_snapshot_read_fields
from apps.api.services._storage import _PROJECT_ROOT as _PROJECT_ROOT, _try_db_session
from database.queries.cme_readmodel import (
    CmeReadModelUnavailable, list_cme_published_dates, read_cme_published_document,
)
from database.read_model_trace import trace_call


_RETRYABLE = {"database_unavailable", "schema_not_ready", "document_not_ready"}
_PUBLIC_REASONS = _RETRYABLE | {
    "publication_missing", "publication_blocked", "page_bundle_incomplete", "page_bundle_unpaired",
    "publication_chain_unproven", "publication_scope_mismatch", "publication_time_unproven",
    "result_quality_blocked", "run_not_current", "active_barrier", "source_changed", "source_not_ready",
    "source_binding_missing", "document_hash_mismatch", "document_invalid", "document_identity_mismatch",
    "body_identity_mismatch", "result_identity_mismatch", "selected_expiry_gex_unavailable",
}


class CmeOptionsReadError(RuntimeError):
    """Public-safe failure; never retain SQL, DB messages, paths or credentials."""

    def __init__(self, reason: str | None):
        self.observation_fallback_allowed = reason in {
            "active_barrier", "publication_blocked", "result_quality_blocked", "run_not_current", "document_not_ready",
        }
        self.reason = reason if reason in _PUBLIC_REASONS else "publication_blocked"
        self.status_code = 503 if self.reason in _RETRYABLE else 409
        self.message = ("CME 数据服务暂未就绪，请稍后重试。" if self.status_code == 503
                        else "CME 已发布结果当前被阻断，不能提供该文档。")
        if self.reason == "selected_expiry_gex_unavailable":
            self.message = "CME 所选到期月 GEX 或 Gamma Flip 已不可用，冻结报告暂停提供。"
        super().__init__(self.message)

    def detail(self):
        return {"reason": self.reason, "message": self.message}

    def unavailable(self):
        return {"status": "unavailable", **self.detail()}


@contextmanager
def _committed_reader(db: Session | None):
    # A missing migration must not poison a task's shared transaction, and a
    # read must never flush that task's pending writes. Publication is committed
    # authority, so an independent session is intentional.
    if db is not None:
        bind = db.get_bind()
        # A caller may be bound to an externally managed Connection. Reusing
        # it would expose its uncommitted writes and share PostgreSQL's failed
        # transaction state; a separate Session alone is insufficient.
        session = Session(bind=bind.engine if isinstance(bind, Connection) else bind, autoflush=False)
    else:
        session = _try_db_session()
    try:
        if session is not None:
            with session.no_autoflush:
                yield session
        else:
            yield None
    finally:
        if session is not None:
            session.close()


def _document(kind, date_str=None, *, db=None, lookback_days=5, run_id=None):
    try:
        with _committed_reader(db) as session:
            if session is None:
                raise CmeOptionsReadError("database_unavailable")
            value = read_cme_published_document(session, kind=kind, trade_date=date_str,
                lookback_days=lookback_days, run_id=run_id)
            if value.status == "missing" and value.reason == "publication_missing":
                return None
            if value.status != "available":
                raise CmeOptionsReadError(value.reason)
            if value.content is None or (kind in {"markdown", "html"} and not isinstance(value.content, str)):
                raise CmeOptionsReadError("document_invalid")
            return value
    except CmeReadModelUnavailable as exc:
        raise CmeOptionsReadError(exc.reason) from None
    except SQLAlchemyError:
        # Do not expose SQL/connection details or repair anything on a read.
        raise CmeOptionsReadError("database_unavailable") from None


def _json_content(document):
    if isinstance(document.content, dict):
        return document.content
    try:
        value = json.loads(document.content)
    except (ValueError, TypeError):
        raise CmeOptionsReadError("document_invalid") from None
    if not isinstance(value, dict):
        raise CmeOptionsReadError("document_invalid")
    return value


@trace_call("options.snapshot")
def get_options_snapshot(date_str: str | None = None, db: Session | None = None) -> dict[str, Any] | None:
    document = _document("snapshot", date_str, db=db)
    if document is None:
        return None
    value = with_snapshot_read_fields(_json_content(document))
    result_id = document.result_id
    # Quality is keyed by the publication result. A different content id must not be sent.
    if isinstance(result_id, str) and result_id and value.get("snapshot_id") == result_id:
        value["quality_snapshot_id"] = result_id
    return value


def with_observation_fallback(research, date_str, *, db):
    from apps.api.services.options_observation_service import get_options_display_dates, get_options_display_snapshot

    if research is not None:
        if date_str is not None:
            return research
        dates = get_options_display_dates(db=db)
        if not dates or dates[0] <= research["trade_date"]:
            return research
        date_str = dates[0]
    observation = get_options_display_snapshot(date_str, db=db)
    if observation is None:
        return research
    return {**observation, "record_kind": "observation"}


def get_options_snapshot_with_observation(date_str, *, db):
    try:
        research = get_options_snapshot(date_str, db=db)
    except CmeOptionsReadError as error:
        if not error.observation_fallback_allowed:
            raise
        try:
            observation = with_observation_fallback(None, date_str, db=db)
        except CmeOptionsReadError as observation_error:
            raise error from observation_error
        if observation is None:
            raise
        return observation
    return with_observation_fallback(research, date_str, db=db)


@trace_call("options.decision")
def get_options_decision(date_str: str | None = None, *, lookback_days: int = 5,
                         db: Session | None = None, allow_archived_parse: bool = False) -> dict[str, Any] | None:
    """Read the persisted variant; the legacy archive flag grants no fallback."""
    document = _document("decision", date_str, db=db, lookback_days=lookback_days)
    if document is None:
        return None
    value = _json_content(document)
    gamma = value.get("gamma_summary") or {}
    if (gamma.get("net_gex") is not None or gamma.get("gamma_zero") is not None or gamma.get("flip_band")
            or gamma.get("regime") not in (None, "unavailable")
            or (value.get("gamma_profile") or {}).get("net_gex_values")
            or has_expiry_gex(value.get("expiry_comparison") or {})):
        snapshot = _document("snapshot", document.trade_date, db=db, run_id=document.run_id)
        if snapshot is None or snapshot.result_id != document.structure_result_id:
            raise CmeOptionsReadError("page_bundle_unpaired")
        if read_snapshot_gex_aggregate(_json_content(snapshot))["net_gex"] is None or gamma.get("net_gex") is None:
            value = without_aggregate_gamma(value)
    return with_decision_read_fields(value)


def _report_document(kind, date_str, *, db, run_id=None):
    """Release the immutable report body only with its paired GEX evidence."""
    document = _document(kind, date_str, db=db, run_id=run_id)
    if document is None:
        return None
    try:
        paired = _document("snapshot", document.trade_date, db=db, run_id=document.run_id)
    except CmeOptionsReadError as error:
        if error.reason == "document_not_ready":
            raise CmeOptionsReadError("page_bundle_unpaired") from None
        raise
    if paired is None or paired.result_id != document.structure_result_id:
        raise CmeOptionsReadError("page_bundle_unpaired")
    snapshot = _json_content(paired)
    aggregate = read_snapshot_gex_aggregate(snapshot)
    stored = (snapshot.get("gex") or {}).get("netgex_aggregate") or {}
    if (aggregate["net_gex"] is None
            or (stored.get("gamma_zero") or {}).get("price") != (aggregate.get("gamma_zero") or {}).get("price")):
        raise CmeOptionsReadError("selected_expiry_gex_unavailable")
    return document


def get_options_report_md(date_str: str | None = None, *, db: Session | None = None) -> str | None:
    document = _report_document("markdown", date_str, db=db)
    return document.content if document is not None else None


def get_options_visual_report_html(date_str: str | None = None, run_id: str | None = None,
                                   *, db: Session | None = None) -> dict[str, Any] | None:
    document = _report_document("html", date_str, db=db, run_id=run_id)
    if document is None:
        return None
    return {"trade_date": str(document.trade_date), "run_id": document.run_id,
            "content": document.content, "format": "html",
            "path": f"database://cme_serving_document/{document.result_id}/html"}


def list_options_report_dates(*, db: Session | None = None) -> list[str]:
    try:
        with _committed_reader(db) as session:
            if session is None:
                raise CmeOptionsReadError("database_unavailable")
            return list_cme_published_dates(session)
    except CmeReadModelUnavailable as exc:
        raise CmeOptionsReadError(exc.reason) from None
    except SQLAlchemyError:
        raise CmeOptionsReadError("database_unavailable") from None
