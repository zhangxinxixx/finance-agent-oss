"""Immutable typed technical results and their publication events.

The technical result store is deliberately small and relational.  The worker
owns candle selection and indicator calculation; these tables only retain the
named values produced by that worker, the exact candle revisions used, and an
append-only publication event.  A GET reader must never calculate a technical
indicator or discover a file as a fallback.
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.cme_evidence import EvidenceUTCDateTime
from database.models.warehouse import CandleFact, LoadBatch


class TechnicalResultBase(DeclarativeBase):
    pass


def _uuid() -> str:
    return str(uuid4())


class TechnicalResult(TechnicalResultBase):
    """One immutable, named-column technical calculation."""

    __tablename__ = "technical_result"
    __table_args__ = (
        UniqueConstraint("identity_hash", name="uq_technical_result_identity"),
        Index("ix_technical_result_scope_date", "asset", "timeframe", "trade_date"),
        CheckConstraint("input_identity_status IN ('proven','unproven')", name="ck_technical_result_input_identity"),
        CheckConstraint("quality_status IN ('pass','fail','unknown')", name="ck_technical_result_quality"),
        CheckConstraint("source_status IN ('accepted','observe','blocked','unknown')", name="ck_technical_result_source_status"),
        CheckConstraint("status IN ('ready','failed','unavailable')", name="ck_technical_result_status"),
        CheckConstraint("timeframe = '1d'", name="ck_technical_result_timeframe"),
        CheckConstraint(
            "publishable = false OR (status='ready' AND quality_status='pass' AND input_identity_status='proven')",
            name="ck_technical_result_publishable",
        ),
        CheckConstraint("length(identity_hash)=64", name="ck_technical_result_identity_hash"),
        CheckConstraint("length(input_set_hash)=64", name="ck_technical_result_input_hash"),
        CheckConstraint("length(content_hash)=64", name="ck_technical_result_content_hash"),
    )

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    asset: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)
    instrument_type: Mapped[str] = mapped_column(String(64), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    observation_time: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    analysis_cutoff: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    research_snapshot_id: Mapped[str | None] = mapped_column(String(255), index=True)
    research_report_id: Mapped[str | None] = mapped_column(String(255), index=True)

    schema_version: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(128), nullable=False)
    input_set_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready")
    quality_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    quality_reason: Mapped[str | None] = mapped_column(Text)
    source_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    source_reason: Mapped[str | None] = mapped_column(Text)
    input_identity_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unproven")
    publishable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    input_known_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    persisted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)

    # Named financial outputs.  Null means unavailable; it is never coerced to
    # zero by a reader.
    reference_price: Mapped[float | None] = mapped_column(Numeric(38, 12))
    open: Mapped[float | None] = mapped_column(Numeric(38, 12))
    high: Mapped[float | None] = mapped_column(Numeric(38, 12))
    low: Mapped[float | None] = mapped_column(Numeric(38, 12))
    close: Mapped[float | None] = mapped_column(Numeric(38, 12))
    previous_close: Mapped[float | None] = mapped_column(Numeric(38, 12))
    daily_change: Mapped[float | None] = mapped_column(Numeric(38, 12))
    daily_range: Mapped[float | None] = mapped_column(Numeric(38, 12))
    ma20: Mapped[float | None] = mapped_column(Numeric(38, 12))
    ma50: Mapped[float | None] = mapped_column(Numeric(38, 12))
    rsi14: Mapped[float | None] = mapped_column(Numeric(38, 12))
    atr14: Mapped[float | None] = mapped_column(Numeric(38, 12))
    trend: Mapped[str] = mapped_column(String(16), nullable=False, default="neutral")
    volatility: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    indicator_method: Mapped[str] = mapped_column(Text, nullable=False)
    rsi14_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    atr14_note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    structure_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unavailable")
    structure_as_of: Mapped[date | None] = mapped_column(Date)
    structure_previous_date: Mapped[date | None] = mapped_column(Date)
    history_sessions: Mapped[int | None] = mapped_column(Integer)

    @property
    def id(self) -> str:
        return self.result_id


class TechnicalResultInput(TechnicalResultBase):
    """Exact immutable CandleFact revision bound to one result."""

    __tablename__ = "technical_result_input"
    __table_args__ = (
        UniqueConstraint("result_id", "role", "ordinal", name="uq_technical_result_input_order"),
        UniqueConstraint("result_id", "warehouse_fact_id", name="uq_technical_result_input_fact"),
        CheckConstraint("role IN ('current','history')", name="ck_technical_result_input_role"),
        CheckConstraint("ordinal >= 0", name="ck_technical_result_input_ordinal"),
        CheckConstraint("timeframe = '1d'", name="ck_technical_result_input_timeframe"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(
        ForeignKey(TechnicalResult.result_id, ondelete="RESTRICT"), index=True, nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    warehouse_fact_id: Mapped[int] = mapped_column(
        ForeignKey(CandleFact.id, ondelete="RESTRICT"), index=True, nullable=False
    )
    batch_id: Mapped[int | None] = mapped_column(ForeignKey(LoadBatch.id, ondelete="RESTRICT"))
    source_record_id: Mapped[str] = mapped_column(String(255), nullable=False)
    version_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    asset: Mapped[str] = mapped_column(String(32), nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    open_time: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    closed_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    available_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    open: Mapped[float] = mapped_column(Numeric(38, 12), nullable=False)
    high: Mapped[float] = mapped_column(Numeric(38, 12), nullable=False)
    low: Mapped[float] = mapped_column(Numeric(38, 12), nullable=False)
    close: Mapped[float] = mapped_column(Numeric(38, 12), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    source_reference: Mapped[str | None] = mapped_column(Text)
    raw_path: Mapped[str | None] = mapped_column(Text)
    source_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    instrument_type: Mapped[str] = mapped_column(String(64), nullable=False)


class TechnicalResultLevel(TechnicalResultBase):
    """Typed level rows emitted by the existing price-structure builder."""

    __tablename__ = "technical_result_level"
    __table_args__ = (
        UniqueConstraint("result_id", "ordinal", name="uq_technical_result_level_order"),
        CheckConstraint("ordinal >= 0", name="ck_technical_result_level_ordinal"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(
        ForeignKey(TechnicalResult.result_id, ondelete="RESTRICT"), index=True, nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[float] = mapped_column(Numeric(38, 12), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    level_date: Mapped[date] = mapped_column(Date, nullable=False)
    evaluation_date: Mapped[date] = mapped_column(Date, nullable=False)
    window_start: Mapped[date | None] = mapped_column(Date)
    window_end: Mapped[date | None] = mapped_column(Date)
    basis: Mapped[str] = mapped_column(String(128), nullable=False)
    formal_state_line: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class TechnicalPublication(TechnicalResultBase):
    """Append-only market/research publication event for one technical result."""

    __tablename__ = "technical_publication"
    __table_args__ = (
        CheckConstraint("channel IN ('market','research')", name="ck_technical_publication_channel"),
        CheckConstraint("status IN ('pending','ready','failed','unavailable')", name="ck_technical_publication_status"),
        CheckConstraint(
            "status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0",
            name="ck_technical_publication_failure_reason",
        ),
    )

    event_seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid, nullable=False)
    channel: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    asset: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), index=True, nullable=False)
    analysis_cutoff: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    status: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    result_id: Mapped[str | None] = mapped_column(
        ForeignKey(TechnicalResult.result_id, ondelete="RESTRICT"), index=True
    )
    research_snapshot_id: Mapped[str | None] = mapped_column(String(255), index=True)
    research_report_id: Mapped[str | None] = mapped_column(String(255), index=True)
    reason: Mapped[str | None] = mapped_column(Text)


TECHNICAL_RESULT_TABLES = tuple(TechnicalResultBase.metadata.sorted_tables)
TECHNICAL_RESULT_IMMUTABLE_TABLES = tuple(TechnicalResultBase.metadata.sorted_tables)


def ensure_technical_result_tables(bind_or_session) -> None:
    """Create only technical result tables on an isolated test/runtime bind."""

    from sqlalchemy.orm import Session as _Session

    bind = bind_or_session.get_bind() if isinstance(bind_or_session, _Session) else bind_or_session
    TechnicalResultBase.metadata.create_all(bind=bind, tables=list(TECHNICAL_RESULT_TABLES), checkfirst=True)
    if bind.dialect.name == "sqlite":
        with bind.begin() as connection:
            for table in TECHNICAL_RESULT_IMMUTABLE_TABLES:
                connection.exec_driver_sql(
                    f'CREATE TRIGGER IF NOT EXISTS "{table.name}_immutable_update" '
                    f'BEFORE UPDATE ON "{table.name}" '
                    "BEGIN SELECT RAISE(ABORT, 'typed technical results are immutable'); END"
                )
                connection.exec_driver_sql(
                    f'CREATE TRIGGER IF NOT EXISTS "{table.name}_immutable_delete" '
                    f'BEFORE DELETE ON "{table.name}" '
                    "BEGIN SELECT RAISE(ABORT, 'typed technical results are immutable'); END"
                )
