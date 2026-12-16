"""Immutable macro documents and append-only publication observations.

Typed ``MacroResult`` rows remain the financial authority.  This module only
stores pre-generated documents and the publication events that make their
availability observable to read models; it does not render, calculate, or
select a result.
"""

from __future__ import annotations

from datetime import date, datetime
import json
from uuid import uuid4

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.cme_evidence import EvidenceUTCDateTime
from database.models.macro_results import MacroResult


class MacroServingBase(DeclarativeBase):
    pass


def _uuid() -> str:
    return str(uuid4())


class MacroServingDocument(MacroServingBase):
    """One immutable pre-generated JSON or Markdown document for a result."""

    __tablename__ = "macro_serving_document"
    __table_args__ = (
        UniqueConstraint(
            "result_id", "document_kind", "template_version",
            name="uq_macro_serving_document_identity",
        ),
        CheckConstraint(
            "length(document_kind)>0 AND length(template_version)>0 AND length(content_type)>0",
            name="ck_macro_serving_document_template",
        ),
        CheckConstraint(
            "length(content_sha256)=64 AND lower(content_sha256)=content_sha256",
            name="ck_macro_serving_document_hash",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(
        ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True
    )
    document_kind: Mapped[str] = mapped_column(String(64))
    # Keep the physical name compatible with existing serving documents.  The
    # requested ``body`` attribute below decodes JSON for callers.
    body_text: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(128))
    template_version: Mapped[str] = mapped_column(String(128))
    content_sha256: Mapped[str] = mapped_column(String(64))
    generated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())

    @property
    def body(self):
        if self.content_type.startswith("application/json"):
            return json.loads(self.body_text)
        return self.body_text

    @property
    def kind(self) -> str:
        return self.document_kind

    @property
    def content_hash(self) -> str:
        return self.content_sha256


class MacroPublication(MacroServingBase):
    """Append-only market/research publication event.

    The event is deliberately not a mutable head.  Readers choose the newest
    request first and then expose its status, so an older ready event can
    never hide a newer failed/unavailable attempt.
    """

    __tablename__ = "macro_publication"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('market','research')",
            name="ck_macro_publication_channel",
        ),
        CheckConstraint(
            "status IN ('pending','ready','failed','unavailable')",
            name="ck_macro_publication_status",
        ),
        CheckConstraint(
            "status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0",
            name="ck_macro_publication_failure_reason",
        ),
    )

    # DB sequence is the append order; the UUID remains the public immutable
    # event identity used by callers and audit payloads.
    event_seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid)
    channel: Mapped[str] = mapped_column(String(16), index=True)
    asset: Mapped[str] = mapped_column(String(32), index=True)
    trade_date: Mapped[date] = mapped_column(Date, index=True)
    # This is the stable TaskRun start/request identity supplied by the
    # caller.  It is never replaced with completion time.
    run_id: Mapped[str] = mapped_column(String(255), index=True)
    requested_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), index=True)
    analysis_cutoff: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    status: Mapped[str] = mapped_column(String(16), index=True)
    result_id: Mapped[str | None] = mapped_column(
        ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True
    )
    feature_snapshot_id: Mapped[str | None] = mapped_column(String(255), index=True)
    research_snapshot_id: Mapped[str | None] = mapped_column(String(255), index=True)
    research_report_id: Mapped[str | None] = mapped_column(String(255), index=True)
    reason: Mapped[str | None] = mapped_column(Text)


# Names used by callers that prefer an explicit event suffix.  They are
# aliases, not second tables or mutable projections.
MacroPublicationEvent = MacroPublication
MacroDocument = MacroServingDocument
MacroPublicationBase = MacroServingBase


MACRO_SERVING_TABLES = tuple(MacroServingBase.metadata.sorted_tables)
MACRO_SERVING_IMMUTABLE_TABLES = (
    MacroServingDocument.__table__,
    MacroPublication.__table__,
)
