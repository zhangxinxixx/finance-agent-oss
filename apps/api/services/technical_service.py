"""Read-only technical result service backed only by the typed DB seam."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from typing import Any

from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.services._storage import _try_db_session
from database.queries.technical_results import (
    TechnicalPublicationConflict,
    TechnicalResultConflict,
    read_technical_publication_document,
)


class TechnicalReadError(RuntimeError):
    """Public-safe read failure with no SQL/path details."""

    _RETRYABLE = {"database_unavailable", "schema_not_ready"}

    def __init__(self, reason: str):
        self.reason = reason if reason in {
            "database_unavailable", "schema_not_ready", "publication_missing",
            "publication_pending", "publication_failed", "publication_unavailable",
            "identity_mismatch", "result_unavailable", "unsupported_timeframe",
        } else "publication_unavailable"
        self.status_code = 503 if self.reason in self._RETRYABLE else 409
        if self.reason == "publication_missing":
            self.status_code = 404
        if self.reason == "unsupported_timeframe":
            self.status_code = 422
        super().__init__(self.reason)

    def detail(self) -> dict[str, str]:
        return {"reason": self.reason}


@contextmanager
def _committed_reader(db: Session | None):
    """Use a committed independent Session even when a caller passes a Session."""

    if db is not None:
        bind = db.get_bind()
        session = Session(
            bind=bind.engine if isinstance(bind, Connection) else bind,
            autoflush=False,
        )
    else:
        session = _try_db_session()
    try:
        yield session
    finally:
        if session is not None:
            session.close()


def _date(value: str | date | None) -> date | None:
    if value is None or type(value) is date:
        return value if isinstance(value, date) else None
    if not isinstance(value, str):
        raise ValueError("date must use YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("date must use YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError("date must use YYYY-MM-DD")
    return parsed


def get_technical_latest(
    date_str: str | date | None = None,
    *,
    asset: str = "XAUUSD",
    timeframe: str = "1d",
    db: Session | None = None,
) -> dict[str, Any] | None:
    """Return the latest exact stored publication, with no computation/fallback."""

    if str(timeframe).strip().lower() != "1d":
        raise TechnicalReadError("unsupported_timeframe")
    try:
        with _committed_reader(db) as session:
            if session is None:
                raise TechnicalReadError("database_unavailable")
            payload = read_technical_publication_document(
                session,
                channel="market",
                asset=asset,
                timeframe=timeframe,
                trade_date=_date(date_str),
            )
            if payload is None:
                return None
            if payload.get("publication_status") == "pending":
                raise TechnicalReadError("publication_pending")
            if payload.get("publication_status") == "failed":
                raise TechnicalReadError("publication_failed")
            if payload.get("publication_status") == "unavailable":
                raise TechnicalReadError("publication_unavailable")
            if payload.get("status") != "ready" or payload.get("technical") is None:
                raise TechnicalReadError("result_unavailable")
            return payload
    except TechnicalReadError:
        raise
    except TechnicalPublicationConflict:
        raise TechnicalReadError("identity_mismatch") from None
    except TechnicalResultConflict:
        raise TechnicalReadError("identity_mismatch") from None
    except SQLAlchemyError:
        raise TechnicalReadError("database_unavailable") from None


def get_technical_result(
    result_id: str,
    *,
    db: Session | None = None,
) -> dict[str, Any] | None:
    """Read an exact result only when its stored identity validates."""

    try:
        with _committed_reader(db) as session:
            if session is None:
                raise TechnicalReadError("database_unavailable")
            from database.queries.technical_results import load_technical_result

            payload = load_technical_result(session, result_id)
            if payload is None:
                return None
            return payload
    except TechnicalResultConflict:
        raise TechnicalReadError("identity_mismatch") from None
    except SQLAlchemyError:
        raise TechnicalReadError("database_unavailable") from None


# Compatibility spelling used by API/data-service callers.
get_technical_snapshot_latest = get_technical_latest
