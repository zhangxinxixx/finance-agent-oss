"""Persisted XAUUSD structure research. These rows do not grant trade permission."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, Text, UniqueConstraint, false, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.analysis import JSONB_COMPAT


class XauusdStructureBase(DeclarativeBase):
    """Dedicated declarative base for XAUUSD structure tables managed by 0037+."""


def _id() -> str:
    return str(uuid.uuid4())


class XauusdStructureEvent(XauusdStructureBase):
    """One evidence version of one causal structure event."""

    __tablename__ = "xauusd_structure_events"
    __table_args__ = (
        UniqueConstraint("event_id", "evidence_hash", name="uq_xauusd_structure_event_evidence"),
        Index("ix_xauusd_structure_event_family_time", "source_family", "available_at"),
        Index("ix_xauusd_structure_event_identity", "event_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_version: Mapped[int] = mapped_column(Integer, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_family: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    lineage: Mapped[str] = mapped_column(String(32), nullable=False)
    swing_open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_close_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    swing_price: Mapped[float] = mapped_column(Float, nullable=False)
    trigger_basis: Mapped[str] = mapped_column(Text, nullable=False)
    reversal_conditions: Mapped[list] = mapped_column(JSONB_COMPAT, nullable=False)
    evidence: Mapped[dict] = mapped_column(JSONB_COMPAT, nullable=False)
    entry_permission: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now(), nullable=False
    )


class XauusdStructureResearch(XauusdStructureBase):
    """Model note bound to the original event and one evidence hash."""

    __tablename__ = "xauusd_structure_research"
    __table_args__ = (
        UniqueConstraint("event_id", "evidence_hash", name="uq_xauusd_structure_research_evidence"),
        Index("ix_xauusd_structure_research_event", "event_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    bound_event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    interpretation: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    context: Mapped[dict] = mapped_column(JSONB_COMPAT, nullable=False)
    formal_qualification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_granted", server_default="not_granted"
    )
    entry_permission: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    audit_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class XauusdStructureHead(XauusdStructureBase):
    """Latest stored scan for one same-source spot family."""

    __tablename__ = "xauusd_structure_heads"

    source_family: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    scanned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    stance: Mapped[str] = mapped_column(String(32), nullable=False)
    structure_stance: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    latest_15m_close: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    higher_timeframe: Mapped[dict] = mapped_column(JSONB_COMPAT, nullable=False)
    background_4h: Mapped[dict] = mapped_column(JSONB_COMPAT, nullable=False)
    timeframes: Mapped[dict] = mapped_column(JSONB_COMPAT, nullable=False)
    entry_permission: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    formal_qualification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_granted", server_default="not_granted"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class XauusdStructureJob(XauusdStructureBase):
    """Accepted replay or retry. A read does not create one."""

    __tablename__ = "xauusd_structure_jobs"
    __table_args__ = (Index("ix_xauusd_structure_job_family", "source_family", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_family: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    interpret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[dict | None] = mapped_column(JSONB_COMPAT, nullable=True)
