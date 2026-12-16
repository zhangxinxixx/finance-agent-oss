"""Read committed, precomputed CME observation documents without side effects."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.services.options_service import CmeOptionsReadError, _committed_reader
from database.queries.cme_observations import (
    CmeObservationReadError,
    list_cme_observation_dates,
    read_cme_observation_document,
)

_REPOSITORY_REASON_MAP = {
    "schema_not_ready": "schema_not_ready",
    "projection_not_ready": "document_not_ready",
    "source_conflict": "source_changed",
    "projection_incomplete": "document_invalid",
    "source_not_ready": "source_not_ready",
    "document_hash_mismatch": "document_hash_mismatch",
    "document_invalid": "document_invalid",
    "document_identity_mismatch": "document_identity_mismatch",
}


def _public_error(reason: str) -> CmeOptionsReadError:
    """Map repository-only states to the existing public-safe reason set."""
    return CmeOptionsReadError(_REPOSITORY_REASON_MAP.get(reason, "publication_blocked"))


def get_options_display_dates(db: Session | None = None) -> list[str]:
    """List stored/current observation candidates; availability is checked on GET."""
    try:
        with _committed_reader(db) as session:
            if session is None:
                raise CmeOptionsReadError("database_unavailable")
            return list_cme_observation_dates(session, product_code="OG", limit=20)
    except CmeObservationReadError as exc:
        raise _public_error(exc.reason) from None
    except SQLAlchemyError:
        raise CmeOptionsReadError("database_unavailable") from None


def get_options_display_snapshot(
    date_str: str | None = None, db: Session | None = None
) -> dict[str, Any] | None:
    """Return the exact saved observation body; never derive or repair it on GET."""
    try:
        with _committed_reader(db) as session:
            if session is None:
                raise CmeOptionsReadError("database_unavailable")
            document = read_cme_observation_document(
                session, trade_date=date_str, product_code="OG"
            )
            return document.content
    except CmeObservationReadError as exc:
        if exc.reason == "observation_missing":
            return None
        raise _public_error(exc.reason) from None
    except SQLAlchemyError:
        raise CmeOptionsReadError("database_unavailable") from None
