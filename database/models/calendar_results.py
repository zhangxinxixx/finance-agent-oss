"""Immutable typed official-calendar results and append-only publication events.

The calendar result store is intentionally independent from the warehouse
metadata.  A result records the exact DWD fact/context identifiers selected by
the news feature step, while the query layer validates those identifiers
against ``NewsItemFact``/``NewsItemContext`` before writing.  The model does
not collect sources, infer release values, or read feature files.
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.analysis import JSONB_COMPAT
from database.models.cme_evidence import EvidenceUTCDateTime


class CalendarResultBase(DeclarativeBase):
    """Migration-owned metadata for typed calendar results."""


def _uuid() -> str:
    return str(uuid4())


class CalendarResult(CalendarResultBase):
    """One immutable builder output and its schedule window."""

    __tablename__ = "calendar_result"
    __table_args__ = (
        UniqueConstraint("identity_hash", name="uq_calendar_result_identity"),
        CheckConstraint("length(identity_hash)=64", name="ck_calendar_result_identity_hash"),
        CheckConstraint("length(content_hash)=64", name="ck_calendar_result_content_hash"),
        CheckConstraint(
            "status IN ('ready','empty','unknown','unavailable','failed')",
            name="ck_calendar_result_status",
        ),
        CheckConstraint(
            "horizon_days >= 0 AND event_count >= 0 AND source_binding_count >= 0",
            name="ck_calendar_result_counts",
        ),
        CheckConstraint(
            "time_precision IN ('day','datetime','unknown')",
            name="ck_calendar_result_time_precision",
        ),
    )

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    run_id: Mapped[str] = mapped_column(String(255), index=True)
    requested_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), index=True)
    as_of: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), index=True)
    schema_version: Mapped[str] = mapped_column(String(128))
    rule_version: Mapped[str] = mapped_column(String(128))
    source_key: Mapped[str] = mapped_column(String(128))
    feed_key: Mapped[str] = mapped_column(String(128))
    source_keys: Mapped[list] = mapped_column(JSONB_COMPAT, nullable=False, default=list)
    source_refs: Mapped[list] = mapped_column(JSONB_COMPAT, nullable=False, default=list)
    window_start_date: Mapped[date] = mapped_column(Date)
    window_end_date: Mapped[date] = mapped_column(Date)
    horizon_days: Mapped[int] = mapped_column(Integer)
    time_precision: Mapped[str] = mapped_column(String(16), default="day")
    status: Mapped[str] = mapped_column(String(16), index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    event_count: Mapped[int] = mapped_column(Integer, default=0)
    source_binding_count: Mapped[int] = mapped_column(Integer, default=0)
    identity_hash: Mapped[str] = mapped_column(String(64), index=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    persisted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


class CalendarEvent(CalendarResultBase):
    """One named, date-precise schedule event under a result."""

    __tablename__ = "calendar_event"
    __table_args__ = (
        UniqueConstraint("result_id", "event_id", name="uq_calendar_event_identity"),
        UniqueConstraint("result_id", "id", name="uq_calendar_event_owner"),
        CheckConstraint("length(event_id)>0 AND length(title)>0", name="ck_calendar_event_identity"),
        CheckConstraint("length(content_hash)=64", name="ck_calendar_event_content_hash"),
        CheckConstraint(
            "time_precision IN ('day','datetime','unknown')",
            name="ck_calendar_event_time_precision",
        ),
        CheckConstraint(
            "time_status IN ('available','unavailable','unknown')",
            name="ck_calendar_event_time_status",
        ),
        CheckConstraint("event_status IN ('scheduled','cancelled','unknown')", name="ck_calendar_event_status"),
        Index("ix_calendar_event_window", "start_date", "end_date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(
        ForeignKey("calendar_result.result_id", ondelete="RESTRICT"), index=True
    )
    event_id: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(Text)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    date_text: Mapped[str | None] = mapped_column(Text)
    is_sep: Mapped[bool] = mapped_column(Boolean, default=False)
    event_status: Mapped[str] = mapped_column(String(16), default="scheduled")
    verification_status: Mapped[str] = mapped_column(String(64))
    time_precision: Mapped[str] = mapped_column(String(16), default="day")
    time_status: Mapped[str] = mapped_column(String(16), default="unavailable")
    event_time: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    timezone: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))


class CalendarSourceBinding(CalendarResultBase):
    """Exact DWD fact/context lineage for one calendar event."""

    __tablename__ = "calendar_source_binding"
    __table_args__ = (
        UniqueConstraint(
            "result_id", "event_id", "dwd_fact_id", "version_sha256",
            name="uq_calendar_source_binding_version",
        ),
        CheckConstraint("dwd_fact_id > 0 AND dwd_context_id > 0", name="ck_calendar_source_binding_ids"),
        CheckConstraint("source_id > 0 AND producer_run_id > 0", name="ck_calendar_source_binding_parents"),
        CheckConstraint(
            "length(version_sha256)=64 AND length(context_sha256)=64",
            name="ck_calendar_source_binding_hashes",
        ),
        CheckConstraint("length(binding_hash)=64", name="ck_calendar_source_binding_hash"),
        ForeignKeyConstraint(
            ["result_id", "event_id"],
            ["calendar_event.result_id", "calendar_event.id"],
            ondelete="RESTRICT",
        ),
        Index("ix_calendar_source_binding_fact", "dwd_fact_id", "version_sha256"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(
        ForeignKey("calendar_result.result_id", ondelete="RESTRICT"), index=True
    )
    event_id: Mapped[str] = mapped_column(String(36), index=True)
    source_ref: Mapped[str] = mapped_column(String(255))
    dwd_fact_id: Mapped[int] = mapped_column(Integer)
    dwd_context_id: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[int] = mapped_column(Integer)
    producer_run_id: Mapped[int] = mapped_column(Integer)
    duplicate_key: Mapped[str] = mapped_column(String(255), index=True)
    source_record_id: Mapped[str] = mapped_column(String(255))
    version_sha256: Mapped[str] = mapped_column(String(64))
    context_sha256: Mapped[str] = mapped_column(String(64))
    source_key: Mapped[str] = mapped_column(String(128))
    source_type: Mapped[str] = mapped_column(String(64))
    feed_key: Mapped[str] = mapped_column(String(128))
    source_url: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)
    raw_path: Mapped[str | None] = mapped_column(Text)
    parsed_path: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    binding_hash: Mapped[str] = mapped_column(String(64))


class CalendarPublicationEvent(CalendarResultBase):
    """Append-only publication observation for the current business date."""

    __tablename__ = "calendar_publication_event"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','ready','failed','unavailable')",
            name="ck_calendar_publication_status",
        ),
        CheckConstraint(
            "status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0",
            name="ck_calendar_publication_failure_reason",
        ),
        CheckConstraint(
            "status <> 'ready' OR result_id IS NOT NULL",
            name="ck_calendar_publication_ready_result",
        ),
        CheckConstraint(
            "(identity_hash IS NULL OR length(identity_hash)=64) AND "
            "(content_hash IS NULL OR length(content_hash)=64)",
            name="ck_calendar_publication_hashes",
        ),
        Index("ix_calendar_publication_current", "business_date", "requested_at", "event_seq"),
    )

    event_seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    request_id: Mapped[str] = mapped_column(String(255), index=True)
    run_id: Mapped[str] = mapped_column(String(255), index=True)
    requested_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    result_id: Mapped[str | None] = mapped_column(
        ForeignKey("calendar_result.result_id", ondelete="RESTRICT"), index=True
    )
    identity_hash: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)


CALENDAR_RESULT_TABLES = tuple(CalendarResultBase.metadata.sorted_tables)
CALENDAR_RESULT_IMMUTABLE_TABLES = (
    CalendarResult.__table__,
    CalendarEvent.__table__,
    CalendarSourceBinding.__table__,
    CalendarPublicationEvent.__table__,
)


def ensure_calendar_result_tables(bind_or_session) -> None:
    """Create isolated test tables; production uses Alembic migration 0030."""

    from sqlalchemy.orm import Session

    bind = bind_or_session.get_bind() if isinstance(bind_or_session, Session) else bind_or_session
    CalendarResultBase.metadata.create_all(bind=bind, checkfirst=True)
