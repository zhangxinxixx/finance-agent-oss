"""Typed CME attempts, publication ledger and asynchronous export coordination.

This metadata is deliberately independent of DWD, result and Gold authorities.
Only Alembic installs PostgreSQL ledger immutability; create_all is not migration.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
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

from database.models.cme_evidence import CmeSourceSelectionGuard, EvidenceUTCDateTime
from database.models.cme_results import CmeResultVersion
from database.models.report import ReportArtifact


class CmePublicationBase(DeclarativeBase):
    pass


class PublicationScope:
    namespace: Mapped[str] = mapped_column(String(32))
    asset: Mapped[str] = mapped_column(String(32))
    domain: Mapped[str] = mapped_column(String(64))
    product_code: Mapped[str] = mapped_column(String(16))
    result_kind: Mapped[str] = mapped_column(String(64))
    business_date: Mapped[date] = mapped_column(Date)
    variant_key: Mapped[str] = mapped_column(String(64))


SCOPE_COLUMNS = ("namespace", "asset", "domain", "product_code", "result_kind", "business_date", "variant_key")


class CmeAttemptHead(PublicationScope, CmePublicationBase):
    __tablename__ = "cme_attempt_head"
    __table_args__ = (
        UniqueConstraint(*SCOPE_COLUMNS, name="uq_cme_attempt_scope"),
        CheckConstraint(
            "next_attempt_seq >= 0 AND latest_attempt_seq >= 0 AND latest_attempt_seq <= next_attempt_seq",
            name="ck_cme_attempt_head_seq",
        ),
        ForeignKeyConstraint(
            ["scope_key", "latest_attempt_id"],
            ["cme_analysis_attempt.scope_key", "cme_analysis_attempt.id"],
            name="fk_cme_attempt_head_latest",
            use_alter=True,
            ondelete="RESTRICT",
        ),
    )
    scope_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    next_attempt_seq: Mapped[int] = mapped_column(BigInteger)
    latest_attempt_id: Mapped[str | None] = mapped_column(String(36))
    latest_attempt_seq: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


class CmeAnalysisAttempt(CmePublicationBase):
    __tablename__ = "cme_analysis_attempt"
    __table_args__ = (
        UniqueConstraint("producer", "request_key", name="uq_cme_attempt_request"),
        UniqueConstraint("scope_key", "attempt_seq", name="uq_cme_attempt_seq"),
        UniqueConstraint("scope_key", "id", name="uq_cme_attempt_scope_id"),
        CheckConstraint("attempt_seq > 0", name="ck_cme_attempt_seq"),
        CheckConstraint(
            "status IN ('running','succeeded','failed','conflict','cancelled')", name="ck_cme_attempt_status"
        ),
        CheckConstraint(
            "(status='running' AND finished_at IS NULL) OR (status<>'running' AND finished_at IS NOT NULL)",
            name="ck_cme_attempt_finished",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scope_key: Mapped[str] = mapped_column(ForeignKey("cme_attempt_head.scope_key", ondelete="RESTRICT"), index=True)
    attempt_seq: Mapped[int] = mapped_column(BigInteger)
    producer: Mapped[str] = mapped_column(String(128))
    request_key: Mapped[str] = mapped_column(String(255))
    run_id: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    input_set_hash: Mapped[str | None] = mapped_column(String(64))
    source_fingerprint: Mapped[str | None] = mapped_column(String(64))
    result_id: Mapped[str | None] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), index=True)
    error_code: Mapped[str | None] = mapped_column(String(128))
    conflict_content_hash: Mapped[str | None] = mapped_column(String(64))


class CmePublicationHead(PublicationScope, CmePublicationBase):
    __tablename__ = "cme_publication_head"
    __table_args__ = (
        UniqueConstraint(*SCOPE_COLUMNS, "audience", "selector_policy", name="uq_cme_publication_full_key"),
        CheckConstraint("generation >= 0", name="ck_cme_publication_generation"),
        ForeignKeyConstraint(
            ["head_key", "latest_event_id"],
            ["cme_publication_event.head_key", "cme_publication_event.id"],
            name="fk_cme_publication_latest",
            use_alter=True,
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["head_key", "active_barrier_id"],
            ["cme_publication_event.head_key", "cme_publication_event.id"],
            name="fk_cme_publication_barrier",
            use_alter=True,
            ondelete="RESTRICT",
        ),
    )
    head_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    audience: Mapped[str] = mapped_column(String(64))
    selector_policy: Mapped[str] = mapped_column(String(128))
    generation: Mapped[int] = mapped_column(BigInteger)
    effective_result_id: Mapped[str | None] = mapped_column(
        ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), index=True
    )
    latest_event_id: Mapped[str | None] = mapped_column(String(36))
    active_barrier_id: Mapped[str | None] = mapped_column(String(36))
    updated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


class CmePublicationEvent(CmePublicationBase):
    __tablename__ = "cme_publication_event"
    __table_args__ = (
        UniqueConstraint("head_key", "generation", name="uq_cme_publication_event_generation"),
        UniqueConstraint("head_key", "request_key", name="uq_cme_publication_intent"),
        UniqueConstraint("head_key", "id", name="uq_cme_publication_event_key_id"),
        UniqueConstraint("id", "event_hash", "generation", name="uq_cme_event_visibility_identity"),
        CheckConstraint(
            "action<>'publish' OR (result_id IS NOT NULL AND effective_result_id IS NOT NULL AND effective_result_id=result_id AND active_barrier_id IS NULL)",
            name="ck_cme_event_published",
        ),
        CheckConstraint(
            "action NOT IN ('block','revoke') OR (effective_result_id IS NULL AND active_barrier_id IS NOT NULL AND active_barrier_id=id)",
            name="ck_cme_event_barrier",
        ),
        CheckConstraint("generation > 0 AND expected_generation = generation - 1", name="ck_cme_event_generation"),
        CheckConstraint("action IN ('publish','hold','block','revoke','clear')", name="ck_cme_event_action"),
        CheckConstraint(
            "qualification IN ('accepted','observe','rejected','not_applicable')", name="ck_cme_event_qualification"
        ),
        ForeignKeyConstraint(
            ["head_key", "predecessor_event_id"],
            ["cme_publication_event.head_key", "cme_publication_event.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["head_key", "target_barrier_id"],
            ["cme_publication_event.head_key", "cme_publication_event.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["head_key", "active_barrier_id"],
            ["cme_publication_event.head_key", "cme_publication_event.id"],
            ondelete="RESTRICT",
        ),
        Index("ix_cme_publication_event_time", "head_key", "published_at", "generation"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ledger_transaction_id: Mapped[int | None] = mapped_column(BigInteger)
    head_key: Mapped[str] = mapped_column(ForeignKey("cme_publication_head.head_key", ondelete="RESTRICT"), index=True)
    generation: Mapped[int] = mapped_column(BigInteger)
    expected_generation: Mapped[int] = mapped_column(BigInteger)
    request_key: Mapped[str] = mapped_column(String(255))
    intent_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(16))
    result_id: Mapped[str | None] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), index=True)
    effective_result_id: Mapped[str | None] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"))
    predecessor_event_id: Mapped[str | None] = mapped_column(String(36))
    target_barrier_id: Mapped[str | None] = mapped_column(String(36))
    active_barrier_id: Mapped[str | None] = mapped_column(String(36))
    qualification: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    clear_reason: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


class CmePublicationSource(CmePublicationBase):
    __tablename__ = "cme_publication_source"
    __table_args__ = (
        ForeignKeyConstraint(
            ["product_code", "trade_date"],
            [CmeSourceSelectionGuard.product_code, CmeSourceSelectionGuard.trade_date],
            ondelete="RESTRICT",
        ),
        CheckConstraint("source_generation >= 0 AND length(source_fingerprint)=64", name="ck_cme_publication_source"),
    )
    event_id: Mapped[str] = mapped_column(ForeignKey("cme_publication_event.id", ondelete="RESTRICT"), primary_key=True)
    product_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    source_generation: Mapped[int] = mapped_column(BigInteger)
    source_fingerprint: Mapped[str] = mapped_column(String(64))


class CmePublicationVisibility(CmePublicationBase):
    __tablename__ = "cme_publication_visibility"
    __table_args__ = (
        Index("ix_cme_visibility_observed", "observed_committed_at"),
        ForeignKeyConstraint(
            ["event_id", "event_hash", "generation"],
            ["cme_publication_event.id", "cme_publication_event.event_hash", "cme_publication_event.generation"],
            ondelete="RESTRICT",
        ),
    )
    event_id: Mapped[str] = mapped_column(ForeignKey("cme_publication_event.id", ondelete="RESTRICT"), primary_key=True)
    observed_committed_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    event_hash: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(BigInteger)
    observer_version: Mapped[str] = mapped_column(String(128))


class CmeExportJob(CmePublicationBase):
    __tablename__ = "cme_export_job"
    __table_args__ = (
        UniqueConstraint("result_id", "format", "template_version", name="uq_cme_export_job"),
        CheckConstraint("status IN ('pending','processing','succeeded','failed')", name="ck_cme_export_status"),
        CheckConstraint("attempt_count >= 0", name="ck_cme_export_attempts"),
        Index("ix_cme_export_due", "status", "next_retry_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    result_id: Mapped[str] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), index=True)
    format: Mapped[str] = mapped_column(String(32))
    template_version: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))
    attempt_count: Mapped[int] = mapped_column(Integer)
    claim_token: Mapped[str | None] = mapped_column(String(36))
    lease_expires_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    next_retry_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    error_code: Mapped[str | None] = mapped_column(String(128))
    artifact_id: Mapped[str | None] = mapped_column(ForeignKey(ReportArtifact.artifact_id, ondelete="RESTRICT"))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


CME_PUBLICATION_TABLES = tuple(
    model.__table__
    for model in (
        CmeAttemptHead,
        CmeAnalysisAttempt,
        CmePublicationHead,
        CmePublicationEvent,
        CmePublicationSource,
        CmePublicationVisibility,
        CmeExportJob,
    )
)
CME_PUBLICATION_IMMUTABLE_TABLES = (
    CmePublicationEvent.__table__,
    CmePublicationSource.__table__,
    CmePublicationVisibility.__table__,
)
