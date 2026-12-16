"""Immutable typed CME observation projections produced with source guards."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.cme import CmeRawFile
from database.models.cme_evidence import (
    CmeParseEvidence,
    CmeSelectedEvidenceBinding,
    EvidenceUTCDateTime,
)
from database.models.warehouse import LoadBatch


class CmeObservationBase(DeclarativeBase):
    pass


class CmeObservationVersion(CmeObservationBase):
    """One immutable projection for one semantic source-guard generation."""

    __tablename__ = "cme_observation_version"
    __table_args__ = (
        UniqueConstraint(
            "product_code", "trade_date", "source_generation", "source_fingerprint",
            name="uq_cme_observation_source_version",
        ),
        UniqueConstraint("snapshot_id", name="uq_cme_observation_snapshot"),
        CheckConstraint("schema_version='cme_options_observation.v1'", name="ck_cme_observation_schema"),
        CheckConstraint("source_generation >= 0", name="ck_cme_observation_generation"),
        CheckConstraint("length(source_fingerprint)=64", name="ck_cme_observation_source_hash"),
        CheckConstraint("length(content_hash)=64", name="ck_cme_observation_content_hash"),
        CheckConstraint("projection_status IN ('available','unavailable')", name="ck_cme_observation_status"),
        CheckConstraint("guard_status IN ('pending','ready','blocked')", name="ck_cme_observation_guard_status"),
        CheckConstraint("source_phase IS NULL OR source_phase IN ('PRELIMINARY','FINAL')",
                        name="ck_cme_observation_phase"),
        CheckConstraint("row_count >= 0 AND group_count >= 0", name="ck_cme_observation_counts"),
        CheckConstraint("binding_id IS NULL OR evidence_id IS NOT NULL",
                        name="ck_cme_observation_binding_evidence"),
        CheckConstraint(
            "(projection_status='available' AND report_date IS NOT NULL AND source_phase IS NOT NULL "
            "AND selection_fingerprint IS NOT NULL AND selected_receipt_id IS NOT NULL "
            "AND source_raw_id IS NOT NULL AND raw_sha256 IS NOT NULL AND retrieved_at IS NOT NULL "
            "AND available_at IS NOT NULL AND row_count > 0 AND group_count > 0) "
            "OR (projection_status='unavailable' AND row_count=0 AND group_count=0)",
            name="ck_cme_observation_availability",
        ),
        Index("ix_cme_observation_scope_date", "product_code", "trade_date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[str] = mapped_column(String(255))
    product_code: Mapped[str] = mapped_column(String(16))
    trade_date: Mapped[date] = mapped_column(Date)
    report_date: Mapped[date | None] = mapped_column(Date)
    source_phase: Mapped[str | None] = mapped_column(String(16))
    source_generation: Mapped[int] = mapped_column(BigInteger)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    selection_fingerprint: Mapped[str | None] = mapped_column(String(64))
    projection_status: Mapped[str] = mapped_column(String(16))
    guard_status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(128))
    selected_receipt_id: Mapped[int | None] = mapped_column(ForeignKey(LoadBatch.id, ondelete="RESTRICT"))
    binding_id: Mapped[str | None] = mapped_column(
        ForeignKey(CmeSelectedEvidenceBinding.id, ondelete="RESTRICT")
    )
    evidence_id: Mapped[str | None] = mapped_column(ForeignKey(CmeParseEvidence.id, ondelete="RESTRICT"))
    source_raw_id: Mapped[str | None] = mapped_column(ForeignKey(CmeRawFile.id, ondelete="RESTRICT"))
    raw_sha256: Mapped[str | None] = mapped_column(String(64))
    source_url: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    available_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    persisted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    row_count: Mapped[int] = mapped_column(BigInteger)
    group_count: Mapped[int] = mapped_column(BigInteger)
    content_hash: Mapped[str] = mapped_column(String(64))


class CmeObservationOpenInterest(CmeObservationBase):
    """Typed expiry/side contract count and nullable open-interest aggregate."""

    __tablename__ = "cme_observation_open_interest"
    __table_args__ = (
        UniqueConstraint("version_id", "expiry", "side", name="uq_cme_observation_oi_group"),
        UniqueConstraint("version_id", "expiry_ordinal", "side", name="uq_cme_observation_oi_order"),
        CheckConstraint("side IN ('CALL','PUT')", name="ck_cme_observation_oi_side"),
        CheckConstraint(
            "expiry_ordinal >= 0 AND contract_count > 0 AND missing_open_interest_count >= 0 "
            "AND missing_open_interest_count <= contract_count",
            name="ck_cme_observation_oi_counts",
        ),
        CheckConstraint(
            "(missing_open_interest_count=0 AND open_interest IS NOT NULL AND open_interest >= 0) "
            "OR (missing_open_interest_count>0 AND open_interest IS NULL)",
            name="ck_cme_observation_oi_missing",
        ),
    )

    version_id: Mapped[str] = mapped_column(
        ForeignKey(CmeObservationVersion.id, ondelete="RESTRICT"), primary_key=True
    )
    expiry: Mapped[str] = mapped_column(String(8), primary_key=True)
    side: Mapped[str] = mapped_column(String(8), primary_key=True)
    expiry_ordinal: Mapped[int] = mapped_column(BigInteger)
    contract_count: Mapped[int] = mapped_column(BigInteger)
    missing_open_interest_count: Mapped[int] = mapped_column(BigInteger)
    open_interest: Mapped[int | None] = mapped_column(BigInteger)


class CmeObservationDocument(CmeObservationBase):
    """Immutable prepared HTTP representation derived from one typed version."""

    __tablename__ = "cme_observation_document"
    __table_args__ = (
        UniqueConstraint(
            "version_id", "template_version", name="uq_cme_observation_document_identity"
        ),
        CheckConstraint(
            "length(template_version)>0 AND length(content_type)>0",
            name="ck_cme_observation_document_template",
        ),
        CheckConstraint(
            "content_type='application/json'",
            name="ck_cme_observation_document_content_type",
        ),
        CheckConstraint(
            "length(content_sha256)=64 AND lower(content_sha256)=content_sha256",
            name="ck_cme_observation_document_hash",
        ),
    )

    version_id: Mapped[str] = mapped_column(
        ForeignKey(CmeObservationVersion.id, ondelete="RESTRICT"), primary_key=True
    )
    template_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(128))
    body_text: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    generated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    persisted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


CME_OBSERVATION_TYPED_TABLES = (
    CmeObservationVersion.__table__,
    CmeObservationOpenInterest.__table__,
)

CME_OBSERVATION_TABLES = (*CME_OBSERVATION_TYPED_TABLES, CmeObservationDocument.__table__)
