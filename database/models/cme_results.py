"""Immutable CME analysis results on independent migration-owned metadata."""

from __future__ import annotations
import hashlib as _hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from database.models.cme_evidence import EvidenceUTCDateTime, CmeSelectedEvidenceBinding, CmeTotalCheck
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import CmeOptionFact

from database.models.cme_result_shapes import (  # re-export validation contracts
    CME_RESULT_SCHEMAS as CME_RESULT_SCHEMAS, CME_LEGACY_CONTINUOUS_FIELDS as CME_LEGACY_CONTINUOUS_FIELDS,
    CME_EXPIRY_SOURCE_LEGACY_NODE as CME_EXPIRY_SOURCE_LEGACY_NODE, CME_EXPIRY_SOURCE_MAP_NODE as CME_EXPIRY_SOURCE_MAP_NODE,
    STRUCTURE_LAYOUT, DECISION_LAYOUT, EXPIRY_LAYOUT, EXPOSURE_LAYOUT,
    NORMALIZED_LAYOUT, STRIKE_LAYOUT, WALL_LAYOUT, DECISION_EXPIRY_LAYOUT, column_name,
)

class CmeResultBase(DeclarativeBase):
    pass


class CmeResultVersion(CmeResultBase):
    __tablename__ = "cme_result_version"
    # The optional 0041 column is only loaded explicitly. Ordinary 0039
    # reads and inserts must be able to use this mapper during rollout.
    __mapper_args__ = {"eager_defaults": False}
    __table_args__ = (
        UniqueConstraint("identity_hash", name="uq_cme_result_identity"),
        CheckConstraint("result_kind IN ('cme_options_structure','cme_options_decision')", name="ck_cme_result_kind"),
        CheckConstraint("quality_status IN ('pass','fail','unknown')", name="ck_cme_result_quality"),
        CheckConstraint(
            "(result_kind='cme_options_structure' AND structure_result_id IS NULL AND lookback_days IS NULL) OR (result_kind='cme_options_decision' AND structure_result_id IS NOT NULL AND lookback_days BETWEEN 1 AND 20 AND mode='report_only' AND price_input_version='NONE')",
            name="ck_cme_result_variant",
        ),
        Index("ix_cme_result_scope_date", "product_code", "trade_date", "result_kind"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    result_kind: Mapped[str] = mapped_column(String(32))
    namespace: Mapped[str] = mapped_column(String(32), default="cme")
    asset: Mapped[str] = mapped_column(String(32), default="XAUUSD")
    domain: Mapped[str] = mapped_column(String(32), default="options")
    business_date: Mapped[date] = mapped_column(Date)
    variant_key: Mapped[str] = mapped_column(String(64), default="NONE")
    product_code: Mapped[str] = mapped_column(String(16))
    trade_date: Mapped[date] = mapped_column(Date)
    structure_result_id: Mapped[str | None] = mapped_column(
        ForeignKey("cme_result_version.id", ondelete="RESTRICT"), index=True
    )
    previous_structure_result_id: Mapped[str | None] = mapped_column(
        ForeignKey("cme_result_version.id", ondelete="RESTRICT"), index=True
    )
    input_owner_result_id: Mapped[str | None] = mapped_column(
        ForeignKey("cme_result_version.id", ondelete="RESTRICT", name="fk_cme_result_input_owner"),
        deferred=True,
        server_default=FetchedValue(),
        index=True,
    )
    lookback_days: Mapped[int | None] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(String(16), default="report_only")
    price_input_version: Mapped[str] = mapped_column(String(64), default="NONE")
    identity_hash: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    input_set_hash: Mapped[str] = mapped_column(String(64))
    history_input_set_hash: Mapped[str | None] = mapped_column(String(64))
    parameter_hash: Mapped[str] = mapped_column(String(64))
    schema_version: Mapped[str] = mapped_column(String(64))
    algorithm_version: Mapped[str] = mapped_column(String(128))
    quality_status: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32))
    source_phase: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    created_transaction_id: Mapped[int | None] = mapped_column(BigInteger)
    computed_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    input_known_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    persisted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), default=lambda: datetime.now(UTC))

    @property
    def result_id(self):
        return self.id


class CmeResultInput(CmeResultBase):
    __tablename__ = "cme_result_input"
    __table_args__ = (
        UniqueConstraint("result_id", "role", "ordinal", name="uq_cme_result_input_order"),
        UniqueConstraint("result_id", "id", name="uq_cme_result_input_owner"),
        UniqueConstraint("result_id", "role", "warehouse_fact_id", name="uq_cme_result_input_fact"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    result_id: Mapped[str] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), index=True)
    role: Mapped[str] = mapped_column(String(32))
    ordinal: Mapped[int] = mapped_column(Integer)
    warehouse_fact_id: Mapped[int] = mapped_column(ForeignKey(CmeOptionFact.id, ondelete="RESTRICT"), index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey(LoadBatch.id, ondelete="RESTRICT"), index=True)
    source_record_id: Mapped[str] = mapped_column(String(512))
    version_sha256: Mapped[str] = mapped_column(String(64))
    source_raw_id: Mapped[str] = mapped_column(String(36))
    raw_sha256: Mapped[str] = mapped_column(String(64))
    product_code: Mapped[str] = mapped_column(String(16))
    trade_date: Mapped[date] = mapped_column(Date)
    report_date: Mapped[date] = mapped_column(Date)
    phase: Mapped[str] = mapped_column(String(16))
    input_known_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    source_url: Mapped[str | None] = mapped_column(Text)
    raw_path: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[int | None] = mapped_column(Integer)
    producer_run_id: Mapped[int | None] = mapped_column(Integer)
    source_generation: Mapped[int | None] = mapped_column(BigInteger)
    selection_fingerprint: Mapped[str | None] = mapped_column(String(64))
    binding_status: Mapped[str | None] = mapped_column(String(32))
    guard_fingerprint: Mapped[str | None] = mapped_column(String(64))
    binding_id: Mapped[str | None] = mapped_column(
        ForeignKey(CmeSelectedEvidenceBinding.id, ondelete="RESTRICT"), index=True
    )


class CmeResultCheckRef(CmeResultBase):
    __tablename__ = "cme_result_check_ref"
    __table_args__ = (UniqueConstraint("result_id", "total_check_id", name="uq_cme_result_total_ref"),)
    result_id: Mapped[str] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), primary_key=True)
    total_check_id: Mapped[str] = mapped_column(ForeignKey(CmeTotalCheck.id, ondelete="RESTRICT"), primary_key=True)


class CmeResultValidation(CmeResultBase):
    __tablename__ = "cme_result_validation"
    __table_args__ = (
        UniqueConstraint("result_id", "check_code", "subject_key", name="uq_cme_result_validation"),
        CheckConstraint(
            "outcome IN ('pass','fail','unknown','not_applicable')", name="ck_cme_result_validation_outcome"
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    result_id: Mapped[str] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), index=True)
    check_code: Mapped[str] = mapped_column(String(64))
    subject_key: Mapped[str] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(16))
    expected: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    actual: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    tolerance: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    reason: Mapped[str | None] = mapped_column(Text)





def _scalar_columns(name, kind):
    if kind == "numeric_or_label":
        return {
            name + "_numeric": mapped_column(Numeric(24, 12), nullable=True),
            name + "_label": mapped_column(Text, nullable=True),
        }
    sql_type = {
        "text": Text, "date": Date, "timestamp": EvidenceUTCDateTime,
        "int": BigInteger, "bool": Boolean,
        "price": lambda: Numeric(24, 8), "ratio": lambda: Numeric(24, 12),
        "gamma": lambda: Numeric(38, 18), "exposure": lambda: Numeric(38, 12),
    }[kind]
    return {name: mapped_column(sql_type(), nullable=True)}


def _entity(table, layout, *, root=False, extra=None, constraints=(), parent="cme_result_structure"):
    attrs = {
        "__tablename__": table,
        "id": mapped_column(String(36), primary_key=True, default=lambda: str(uuid4())),
        "result_id": mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), nullable=False, index=True),
        # v1: residual fields plus a list of present column paths. Numeric values
        # are never duplicated in this document. Empty/null/absent stay distinct.
        "document": mapped_column(JSON, nullable=False),
    }
    rules = [UniqueConstraint("result_id", "id", name="uq_" + table + "_owner"), *constraints]
    if root:
        rules.append(UniqueConstraint("result_id", name="uq_" + table + "_root"))
    else:
        attrs["parent_id"] = mapped_column(String(36), nullable=False)
        rules.append(ForeignKeyConstraint(
            ["result_id", "parent_id"],
            [parent + ".result_id", parent + ".id"], ondelete="RESTRICT"))
    attrs.update(extra or {})
    for path, spec in layout.items():
        attrs.update(_scalar_columns(column_name(path), spec["kind"]))
    attrs["__table_args__"] = tuple(rules)
    return type("Cme" + "".join(p.title() for p in table.removeprefix("cme_result_").split("_")),
                (CmeResultBase,), attrs)


CmeStructure = _entity("cme_result_structure", STRUCTURE_LAYOUT, root=True)
CmeDecision = _entity("cme_result_decision", DECISION_LAYOUT, root=True)
CmeExpiry = _entity("cme_result_expiry", EXPIRY_LAYOUT, extra={
    "expiry_label": mapped_column(String(256), nullable=False),
    "selected_ordinal": mapped_column(Integer),
}, constraints=(
    UniqueConstraint("result_id", "expiry_label", name="uq_cme_expiry_label"),
    UniqueConstraint("result_id", "selected_ordinal", name="uq_cme_expiry_selected_order"),
    CheckConstraint("selected_ordinal IS NULL OR selected_ordinal >= 0", name="ck_cme_expiry_order"),
))

CmeDecisionExpiry = _entity("cme_result_decision_expiry", DECISION_EXPIRY_LAYOUT,
    parent="cme_result_decision", extra={"expiry_label": mapped_column(String(256), nullable=False)},
    constraints=(UniqueConstraint("result_id", "expiry_label", name="uq_cme_decision_expiry_label"),))

# normalize_option_rows aggregates duplicate source rows, supplies missing counts,
# signs put delta and records quality flags. DWD cannot reproduce that immutable
# result by projection. Retain its output (not another raw source copy), sharing
# contract coordinates with Black-76 exposure in the SAME row. No second full
# normalized DTO list is stored in the structure document or exposure document.
CONTRACT_LAYOUT = dict(EXPOSURE_LAYOUT)
CONTRACT_LAYOUT.update({(("normalized", *p) if p[0] not in {"trade_date", "expiry", "strike", "option_type"} else p): s
                        for p, s in NORMALIZED_LAYOUT.items()})
CmeContract = _entity("cme_result_contract", CONTRACT_LAYOUT, extra={
    "normalized_ordinal": mapped_column(Integer),
    "exposure_ordinal": mapped_column(Integer),
}, constraints=(
    UniqueConstraint("result_id", "normalized_ordinal", name="uq_cme_contract_normalized_order"),
    UniqueConstraint("result_id", "exposure_ordinal", name="uq_cme_contract_exposure_order"),
    CheckConstraint("normalized_ordinal IS NOT NULL OR exposure_ordinal IS NOT NULL", name="ck_cme_contract_membership"),
    CheckConstraint("normalized_ordinal IS NULL OR normalized_ordinal >= 0", name="ck_cme_contract_normalized_order"),
    CheckConstraint("exposure_ordinal IS NULL OR exposure_ordinal >= 0", name="ck_cme_contract_exposure_order"),
))
CmeStrike = _entity("cme_result_strike", STRIKE_LAYOUT, extra={
    "ordinal": mapped_column(Integer, nullable=False),
}, constraints=(UniqueConstraint("result_id", "ordinal", name="uq_cme_strike_order"),))
CmeWall = _entity("cme_result_wall", WALL_LAYOUT, extra={
    "family": mapped_column(String(32), nullable=False),
    "ordinal": mapped_column(Integer, nullable=False),
}, constraints=(
    UniqueConstraint("result_id", "family", "ordinal", name="uq_cme_wall_order"),
    CheckConstraint("family IN ('walls','full_chain_walls','scored_walls','full_chain_scored_walls')", name="ck_cme_wall_family"),
))
# Compatibility names for the few existing physical-field probes. Validation
# shapes no longer imply a model, and unrelated nodes have no physical table.
CME_RESULT_NODE_MODELS = {
    "structure": CmeStructure, "decision": CmeDecision,
    "structure__exposures": CmeContract, "structure__normalized_rows": CmeContract,
    "structure__strike_metrics": CmeStrike,
}


class CmeExposureInput(CmeResultBase):
    """Each contract exposure belongs to exactly this result's normalized inputs."""
    __tablename__ = "cme_result_exposure_input"
    __table_args__ = (
        ForeignKeyConstraint(["result_id", "exposure_id"],
                             [CmeContract.result_id, CmeContract.id], ondelete="RESTRICT"),
        ForeignKeyConstraint(["result_id", "input_id"],
                             [CmeResultInput.result_id, CmeResultInput.id], ondelete="RESTRICT"),
    )
    result_id: Mapped[str] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"), primary_key=True)
    exposure_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    input_id: Mapped[str] = mapped_column(String(36), primary_key=True)


for _table in CmeResultBase.metadata.tables.values():
    for _item in (*_table.indexes, *_table.constraints):
        if _item.name and len(_item.name) > 60:
            _long = str(_item.name)
            _item.name = _long[:44] + "_" + _hashlib.sha256(_long.encode()).hexdigest()[:14]
CME_RESULT_TABLES = tuple(CmeResultBase.metadata.sorted_tables)
