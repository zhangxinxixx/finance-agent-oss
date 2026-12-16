"""Additive CME parse evidence foundation; existing ingest/read paths are unchanged.

Evidence owns independent metadata. ForeignKey column objects explicitly resolve
the existing DWD and raw metadata without copying their facts or registering
evidence tables in the existing warehouse bootstrap helper.
The PostgreSQL migration installs write-once triggers for the evidence tables.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.cme import CmeRawFile
from database.models.warehouse import LoadBatch, UTCDateTime
from database.models.warehouse_sources import CmeOptionFact


class CmeEvidenceBase(DeclarativeBase):
    pass


FIELDS = ("outcry_volume", "globex_volume", "pnt_volume", "open_interest", "oi_change")
FIELD_SQL = "field_code IN ('outcry_volume','globex_volume','pnt_volume','open_interest','oi_change')"
PRESENCE_SQL = "presence IN ('present','missing','unparsed','ambiguous','skipped')"


class EvidenceUTCDateTime(UTCDateTime):
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("CME evidence timestamps require an aware datetime")
        return super().process_bind_param(value, dialect)


class EvidenceIdentity:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    created_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), default=lambda: datetime.now(UTC))


class CmeParseEvidence(EvidenceIdentity, CmeEvidenceBase):
    __tablename__ = "cme_parse_evidence"
    __table_args__ = (
        UniqueConstraint("raw_sha256", "edition_fingerprint", name="uq_cme_evidence_edition"),
        CheckConstraint("phase IN ('PRELIMINARY','FINAL')", name="ck_cme_evidence_phase"),
        CheckConstraint(
            "expected_rows >= 0 AND parsed_rows >= 0 AND skipped_rows >= 0 AND parsed_rows + skipped_rows = expected_rows",
            name="ck_cme_evidence_rows",
        ),
        CheckConstraint("page_start > 0 AND page_end >= page_start", name="ck_cme_evidence_pages"),
        CheckConstraint(
            "length(raw_sha256)=64 AND length(edition_fingerprint)=64 AND length(content_hash)=64",
            name="ck_cme_evidence_hashes",
        ),
    )
    # PG migration stamps top-level txid; excluded from business hash.
    bundle_transaction_id: Mapped[int | None] = mapped_column(BigInteger)
    source_raw_id: Mapped[str] = mapped_column(ForeignKey(CmeRawFile.id, ondelete="RESTRICT"), index=True)
    raw_sha256: Mapped[str] = mapped_column(String(64))
    edition_fingerprint: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(String(128))
    schema_version: Mapped[str] = mapped_column(String(128))
    config_version: Mapped[str] = mapped_column(String(128))
    product_code: Mapped[str] = mapped_column(String(16))
    trade_date: Mapped[date] = mapped_column(Date)
    report_date: Mapped[date] = mapped_column(Date)
    phase: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(64))
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    expected_rows: Mapped[int] = mapped_column(BigInteger)
    parsed_rows: Mapped[int] = mapped_column(BigInteger)
    skipped_rows: Mapped[int] = mapped_column(BigInteger)
    skip_reason: Mapped[str | None] = mapped_column(Text)
    parse_available_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


class CmeTotalObservation(EvidenceIdentity, CmeEvidenceBase):
    __tablename__ = "cme_total_observation"
    __table_args__ = (
        UniqueConstraint("evidence_id", "occurrence_ordinal", "field_code", name="uq_cme_total_occurrence"),
        UniqueConstraint("evidence_id", "id", name="uq_cme_total_evidence_id"),
        UniqueConstraint(
            "evidence_id", "id", "scope", "expiry", "side", "total_role", "field_code", name="uq_cme_total_group_id"
        ),
        CheckConstraint(FIELD_SQL, name="ck_cme_total_field"),
        CheckConstraint(PRESENCE_SQL, name="ck_cme_total_presence"),
        CheckConstraint(
            "(presence='present' AND observed_value IS NOT NULL) OR (presence<>'present' AND observed_value IS NULL)",
            name="ck_cme_total_value_presence",
        ),
        CheckConstraint("source_page > 0 AND occurrence_ordinal >= 0", name="ck_cme_total_location"),
        CheckConstraint("side IN ('CALL','PUT')", name="ck_cme_total_side"),
        CheckConstraint(
            "field_code='oi_change' OR observed_value IS NULL OR observed_value >= 0", name="ck_cme_total_nonnegative"
        ),
    )
    evidence_id: Mapped[str] = mapped_column(ForeignKey("cme_parse_evidence.id", ondelete="RESTRICT"), index=True)
    scope: Mapped[str] = mapped_column(String(64))
    expiry: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(8))
    total_role: Mapped[str] = mapped_column(String(32))
    source_page: Mapped[int] = mapped_column(Integer)
    row_locator: Mapped[str] = mapped_column(String(128))
    occurrence_ordinal: Mapped[int] = mapped_column(Integer)
    field_code: Mapped[str] = mapped_column(String(32))
    observed_value: Mapped[int | None] = mapped_column(BigInteger)
    presence: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(Text)


class CmeDetailFieldCoverage(EvidenceIdentity, CmeEvidenceBase):
    __tablename__ = "cme_detail_field_coverage"
    __table_args__ = (
        UniqueConstraint(
            "evidence_id", "scope", "source_page", "row_locator", "field_code", name="uq_cme_detail_coverage"
        ),
        CheckConstraint(FIELD_SQL, name="ck_cme_coverage_field"),
        CheckConstraint(PRESENCE_SQL, name="ck_cme_coverage_presence"),
        CheckConstraint(
            "(presence='present' AND observed_value IS NOT NULL) OR (presence<>'present' AND observed_value IS NULL)",
            name="ck_cme_coverage_value_presence",
        ),
        CheckConstraint("side IN ('CALL','PUT') AND strike >= 0 AND source_page > 0", name="ck_cme_coverage_contract"),
        CheckConstraint("included OR skip_reason IS NOT NULL", name="ck_cme_coverage_skip"),
    )
    evidence_id: Mapped[str] = mapped_column(ForeignKey("cme_parse_evidence.id", ondelete="RESTRICT"), index=True)
    scope: Mapped[str] = mapped_column(String(64))
    expiry: Mapped[str] = mapped_column(String(8))
    strike: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    side: Mapped[str] = mapped_column(String(8))
    source_page: Mapped[int] = mapped_column(Integer)
    row_locator: Mapped[str] = mapped_column(String(128))
    field_code: Mapped[str] = mapped_column(String(32))
    observed_value: Mapped[int | None] = mapped_column(BigInteger)
    presence: Mapped[str] = mapped_column(String(16))
    included: Mapped[bool] = mapped_column(Boolean)
    skip_reason: Mapped[str | None] = mapped_column(Text)


class CmeSelectedEvidenceBinding(EvidenceIdentity, CmeEvidenceBase):
    __tablename__ = "cme_selected_evidence_binding"
    __table_args__ = (
        UniqueConstraint(
            "selected_receipt_id", "selection_fingerprint", "evidence_id", name="uq_cme_selected_evidence"
        ),
        UniqueConstraint("id", "evidence_id", name="uq_cme_binding_evidence"),
        CheckConstraint("status IN ('matched','unknown','rejected')", name="ck_cme_binding_status"),
        CheckConstraint("fact_count >= 0 AND source_generation >= 0", name="ck_cme_binding_count"),
        CheckConstraint("length(selection_fingerprint)=64", name="ck_cme_binding_hash"),
    )
    evidence_id: Mapped[str] = mapped_column(ForeignKey("cme_parse_evidence.id", ondelete="RESTRICT"), index=True)
    selected_receipt_id: Mapped[int] = mapped_column(ForeignKey(LoadBatch.id, ondelete="RESTRICT"), index=True)
    selection_fingerprint: Mapped[str] = mapped_column(String(64))
    fact_count: Mapped[int] = mapped_column(BigInteger)
    source_generation: Mapped[int] = mapped_column(BigInteger)
    input_known_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)


class CmeSelectedEvidenceFact(CmeEvidenceBase):
    __tablename__ = "cme_selected_evidence_fact"
    __table_args__ = (
        UniqueConstraint("binding_id", "source_record_id", "version_sha256", name="uq_cme_binding_source_version"),
        UniqueConstraint("binding_id", "source_page", "row_locator", name="uq_cme_binding_row"),
    )
    binding_id: Mapped[str] = mapped_column(
        ForeignKey("cme_selected_evidence_binding.id", ondelete="RESTRICT"), primary_key=True
    )
    warehouse_fact_id: Mapped[int] = mapped_column(ForeignKey(CmeOptionFact.id, ondelete="RESTRICT"), primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey(LoadBatch.id, ondelete="RESTRICT"), index=True)
    source_record_id: Mapped[str] = mapped_column(String(255))
    version_sha256: Mapped[str] = mapped_column(String(64))
    source_page: Mapped[int] = mapped_column(Integer)
    row_locator: Mapped[str] = mapped_column(String(128))


class CmeTotalResolution(EvidenceIdentity, CmeEvidenceBase):
    """An immutable decision over all occurrences; never replaces raw TOTALs."""

    __tablename__ = "cme_total_resolution"
    __table_args__ = (
        UniqueConstraint(
            "evidence_id",
            "scope",
            "expiry",
            "side",
            "total_role",
            "field_code",
            "rule_version",
            name="uq_cme_total_resolution",
        ),
        UniqueConstraint("evidence_id", "id", name="uq_cme_resolution_evidence"),
        UniqueConstraint(
            "evidence_id",
            "id",
            "scope",
            "expiry",
            "side",
            "total_role",
            "field_code",
            name="uq_cme_resolution_group_id",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "selected_observation_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_observation.evidence_id",
                "cme_total_observation.id",
                "cme_total_observation.scope",
                "cme_total_observation.expiry",
                "cme_total_observation.side",
                "cme_total_observation.total_role",
                "cme_total_observation.field_code",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(FIELD_SQL, name="ck_cme_resolution_field"),
        CheckConstraint(
            "status IN ('single','identical_duplicate','missing','incomplete','conflict')",
            name="ck_cme_resolution_status",
        ),
        CheckConstraint(
            "candidate_count >= 0 AND distinct_value_count >= 0 AND distinct_value_count <= candidate_count",
            name="ck_cme_resolution_counts",
        ),
        CheckConstraint(
            "(status IN ('single','identical_duplicate') AND resolved_value IS NOT NULL AND selected_observation_id IS NOT NULL AND distinct_value_count=1) OR (status NOT IN ('single','identical_duplicate') AND resolved_value IS NULL AND selected_observation_id IS NULL)",
            name="ck_cme_resolution_value",
        ),
    )
    evidence_id: Mapped[str] = mapped_column(ForeignKey("cme_parse_evidence.id", ondelete="RESTRICT"), index=True)
    scope: Mapped[str] = mapped_column(String(64))
    expiry: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(8))
    total_role: Mapped[str] = mapped_column(String(32))
    field_code: Mapped[str] = mapped_column(String(32))
    rule_version: Mapped[str] = mapped_column(String(64))
    candidate_count: Mapped[int] = mapped_column(BigInteger)
    distinct_value_count: Mapped[int] = mapped_column(BigInteger)
    selected_observation_id: Mapped[str | None] = mapped_column(String(36))
    resolved_value: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)


class CmeTotalResolutionMember(CmeEvidenceBase):
    __tablename__ = "cme_total_resolution_member"
    __table_args__ = (
        ForeignKeyConstraint(
            ["evidence_id", "resolution_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_resolution.evidence_id",
                "cme_total_resolution.id",
                "cme_total_resolution.scope",
                "cme_total_resolution.expiry",
                "cme_total_resolution.side",
                "cme_total_resolution.total_role",
                "cme_total_resolution.field_code",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "observation_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_observation.evidence_id",
                "cme_total_observation.id",
                "cme_total_observation.scope",
                "cme_total_observation.expiry",
                "cme_total_observation.side",
                "cme_total_observation.total_role",
                "cme_total_observation.field_code",
            ],
            ondelete="RESTRICT",
        ),
    )
    resolution_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    observation_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scope: Mapped[str] = mapped_column(String(64))
    expiry: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(8))
    total_role: Mapped[str] = mapped_column(String(32))
    field_code: Mapped[str] = mapped_column(String(32))
    evidence_id: Mapped[str] = mapped_column(String(36), index=True)


class CmeDetailAggregate(EvidenceIdentity, CmeEvidenceBase):
    __tablename__ = "cme_detail_aggregate"
    __table_args__ = (
        UniqueConstraint("binding_id", "scope", "expiry", "side", "rule_version", name="uq_cme_detail_aggregate"),
        UniqueConstraint("binding_id", "id", "scope", "expiry", "side", name="uq_cme_aggregate_binding"),
        CheckConstraint("row_count >= 0", name="ck_cme_aggregate_rows"),
    )
    binding_id: Mapped[str] = mapped_column(
        ForeignKey("cme_selected_evidence_binding.id", ondelete="RESTRICT"), index=True
    )
    scope: Mapped[str] = mapped_column(String(64))
    expiry: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(8))
    rule_version: Mapped[str] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(BigInteger)
    outcry_volume: Mapped[int | None] = mapped_column(BigInteger)
    globex_volume: Mapped[int | None] = mapped_column(BigInteger)
    pnt_volume: Mapped[int | None] = mapped_column(BigInteger)
    open_interest: Mapped[int | None] = mapped_column(BigInteger)
    oi_change: Mapped[int | None] = mapped_column(BigInteger)


class CmeTotalCheck(EvidenceIdentity, CmeEvidenceBase):
    """Source-only check facts; result/validation ownership is a later slice."""

    __tablename__ = "cme_total_check"
    __table_args__ = (
        UniqueConstraint("aggregate_id", "field_code", name="uq_cme_total_check"),
        ForeignKeyConstraint(
            ["binding_id", "evidence_id"],
            ["cme_selected_evidence_binding.id", "cme_selected_evidence_binding.evidence_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["binding_id", "aggregate_id", "scope", "expiry", "side"],
            [
                "cme_detail_aggregate.binding_id",
                "cme_detail_aggregate.id",
                "cme_detail_aggregate.scope",
                "cme_detail_aggregate.expiry",
                "cme_detail_aggregate.side",
            ],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "resolution_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_resolution.evidence_id",
                "cme_total_resolution.id",
                "cme_total_resolution.scope",
                "cme_total_resolution.expiry",
                "cme_total_resolution.side",
                "cme_total_resolution.total_role",
                "cme_total_resolution.field_code",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint(FIELD_SQL, name="ck_cme_check_field"),
        CheckConstraint("tolerance=0", name="ck_cme_check_tolerance"),
        CheckConstraint("status IN ('pass','fail','unknown')", name="ck_cme_check_status"),
        CheckConstraint(
            "(status='unknown' AND diff IS NULL) OR (expected IS NOT NULL AND actual IS NOT NULL AND diff IS NOT NULL AND diff=actual-expected AND ((status='pass' AND diff=0) OR (status='fail' AND diff<>0)))",
            name="ck_cme_check_arithmetic",
        ),
    )
    binding_id: Mapped[str] = mapped_column(String(36), index=True)
    evidence_id: Mapped[str] = mapped_column(String(36), index=True)
    aggregate_id: Mapped[str] = mapped_column(String(36))
    scope: Mapped[str] = mapped_column(String(64))
    expiry: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(8))
    total_role: Mapped[str] = mapped_column(String(32))
    resolution_id: Mapped[str] = mapped_column(String(36))
    field_code: Mapped[str] = mapped_column(String(32))
    expected: Mapped[int | None] = mapped_column(BigInteger)
    actual: Mapped[int | None] = mapped_column(BigInteger)
    diff: Mapped[int | None] = mapped_column(BigInteger)
    tolerance: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)


class CmeSourceSelectionGuard(CmeEvidenceBase):
    """Locks match selector scope: report date and phase must not split the lock."""

    __tablename__ = "cme_source_selection_guard"
    __table_args__ = (
        CheckConstraint("source_generation >= 0", name="ck_cme_guard_generation"),
        CheckConstraint("status IN ('pending','ready','blocked')", name="ck_cme_guard_status"),
        CheckConstraint("selected_fingerprint IS NULL OR length(selected_fingerprint)=64", name="ck_cme_guard_hash"),
        CheckConstraint(
            "status<>'ready' OR (selected_report_date IS NOT NULL AND selected_fingerprint IS NOT NULL AND selected_receipt_id IS NOT NULL)",
            name="ck_cme_guard_ready",
        ),
    )
    product_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    source_generation: Mapped[int] = mapped_column(BigInteger, default=0)
    selected_report_date: Mapped[date | None] = mapped_column(Date)
    selected_receipt_id: Mapped[int | None] = mapped_column(ForeignKey(LoadBatch.id, ondelete="RESTRICT"))
    selected_fingerprint: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reason: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), default=lambda: datetime.now(UTC))


CME_IMMUTABLE_TABLES = tuple(
    model.__table__
    for model in (
        CmeParseEvidence,
        CmeTotalObservation,
        CmeDetailFieldCoverage,
        CmeSelectedEvidenceBinding,
        CmeSelectedEvidenceFact,
        CmeTotalResolution,
        CmeDetailAggregate,
        CmeTotalCheck,
        CmeTotalResolutionMember,
    )
)
CME_EVIDENCE_TABLES = (*CME_IMMUTABLE_TABLES, CmeSourceSelectionGuard.__table__)
