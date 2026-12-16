"""Immutable, typed COT and official ETF result storage.

The flow builders remain the financial authority.  These tables only persist
the already computed, named values and the exact input identities selected by
the producer.  In particular, ``total_net_assets_usd`` is an ETF level, not a
flow, and COT report types are never coalesced.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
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

from database.models.cme_evidence import EvidenceUTCDateTime


class FlowResultBase(DeclarativeBase):
    """Migration-owned metadata for the 4C result store."""


def _uuid() -> str:
    return str(uuid4())


class FlowResult(FlowResultBase):
    """One immutable version of a COT or official ETF computation."""

    __tablename__ = "flow_result"
    __table_args__ = (
        UniqueConstraint("semantic_identity_hash", name="uq_flow_result_semantic_identity"),
        CheckConstraint(
            "flow_kind IN ('official_etf', 'cot')",
            name="ck_flow_result_kind",
        ),
        CheckConstraint(
            "publication_channel IN ('market', 'research')",
            name="ck_flow_result_channel",
        ),
        CheckConstraint(
            "input_identity_status IN ('proven', 'unproven')",
            name="ck_flow_result_input_identity",
        ),
        CheckConstraint(
            "status IN ('ready', 'partial', 'unavailable', 'failed')",
            name="ck_flow_result_status",
        ),
        CheckConstraint(
            "research_publishability IN ('publishable', 'blocked', 'unknown')",
            name="ck_flow_result_research_publishability",
        ),
        CheckConstraint(
            "strategy_eligibility IN ('eligible', 'blocked', 'unknown')",
            name="ck_flow_result_strategy_eligibility",
        ),
        CheckConstraint("length(input_set_hash)=64", name="ck_flow_result_input_hash"),
        CheckConstraint("length(semantic_identity_hash)=64", name="ck_flow_result_identity_hash"),
        CheckConstraint("length(content_hash)=64", name="ck_flow_result_content_hash"),
        Index("ix_flow_result_kind_as_of", "flow_kind", "observation_date", "as_of"),
        Index("ix_flow_result_parent_identity", "parent_macro_result_id", "publication_channel"),
        Index("ix_flow_result_parent_research", "parent_research_snapshot_id"),
    )

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    flow_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    asset: Mapped[str] = mapped_column(String(32), nullable=False, default="XAUUSD")
    semantic_key: Mapped[str] = mapped_column(String(128), nullable=False)
    instrument_scope: Mapped[str] = mapped_column(String(64), nullable=False)
    report_type: Mapped[str | None] = mapped_column(String(32))
    frequency: Mapped[str | None] = mapped_column(String(32))
    observation_date: Mapped[date | None] = mapped_column(Date)
    as_of: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    report_date: Mapped[date | None] = mapped_column(Date)
    previous_report_date: Mapped[date | None] = mapped_column(Date)

    # A flow result is allowed to be computed for a market or research
    # projection, but those identities are explicit and never inferred by
    # joining on a trade/observation date.
    parent_macro_result_id: Mapped[str | None] = mapped_column(String(36), index=True)
    publication_channel: Mapped[str] = mapped_column(String(16), nullable=False, default="market")
    parent_research_snapshot_id: Mapped[str | None] = mapped_column(String(255), index=True)

    schema_version: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(128), nullable=False)
    producer_version: Mapped[str | None] = mapped_column(String(128))
    input_set_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    semantic_identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input_identity_status: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    source_health_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    research_publishability: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    strategy_eligibility: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    source_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    result_metadata: Mapped[dict] = mapped_column("metadata", JSON, nullable=False, default=dict)
    computed_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    input_known_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    persisted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    execution_run_id: Mapped[str | None] = mapped_column(String(255))

    @property
    def id(self) -> str:
        return self.result_id


class FlowResultAlias(FlowResultBase):
    """Operational aliases, deliberately excluded from result identity."""

    __tablename__ = "flow_result_alias"
    __table_args__ = (
        UniqueConstraint("alias_kind", "alias_value", name="uq_flow_result_alias_value"),
        UniqueConstraint("result_id", "alias_kind", "alias_value", name="uq_flow_result_alias"),
        CheckConstraint(
            "alias_kind IN ('run', 'feature', 'research', 'publication')",
            name="ck_flow_result_alias_kind",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(FlowResult.result_id, ondelete="RESTRICT"), index=True)
    alias_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    alias_value: Mapped[str] = mapped_column(String(255), nullable=False)


class FlowResultAttempt(FlowResultBase):
    """Append-only execution outcome used to invalidate stale typed results."""

    __tablename__ = "flow_result_attempt"
    __table_args__ = (
        CheckConstraint("flow_kind IN ('official_etf', 'cot')", name="ck_flow_attempt_kind"),
        CheckConstraint("publication_channel IN ('market', 'research')", name="ck_flow_attempt_channel"),
        CheckConstraint("status IN ('ready', 'unavailable', 'failed')", name="ck_flow_attempt_status"),
        CheckConstraint("status <> 'ready' OR result_id IS NOT NULL", name="ck_flow_attempt_ready_result"),
        Index("ix_flow_attempt_parent_latest", "flow_kind", "parent_macro_result_id", "publication_channel", "attempted_at"),
        Index("ix_flow_attempt_run", "execution_run_id", "flow_kind", "report_type"),
    )

    attempt_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    flow_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    semantic_key: Mapped[str] = mapped_column(String(128), nullable=False)
    report_type: Mapped[str | None] = mapped_column(String(32))
    parent_macro_result_id: Mapped[str | None] = mapped_column(String(36), index=True)
    publication_channel: Mapped[str] = mapped_column(String(16), nullable=False, default="market")
    parent_research_snapshot_id: Mapped[str | None] = mapped_column(String(255), index=True)
    execution_run_id: Mapped[str | None] = mapped_column(String(255), index=True)
    result_id: Mapped[str | None] = mapped_column(ForeignKey(FlowResult.result_id, ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    attempted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)


class FlowResultInput(FlowResultBase):
    """Exact source binding selected by a flow computation.

    ``macro_fact_id`` is intentionally not a database FK: the warehouse
    metadata is maintained by another declarative base and isolated result
    tests must be able to create the result store alone.  The pair of source
    record identity and version hash is still required for a proven result;
    producers may use the warehouse fact id as the exact record identity.
    """

    __tablename__ = "flow_result_input"
    __table_args__ = (
        UniqueConstraint("result_id", "ordinal", name="uq_flow_result_input_order"),
        UniqueConstraint("result_id", "input_key", name="uq_flow_result_input_key"),
        CheckConstraint("ordinal >= 0", name="ck_flow_result_input_ordinal"),
        CheckConstraint(
            "binding_status IN ('proven', 'unproven', 'rejected')",
            name="ck_flow_result_input_binding",
        ),
        CheckConstraint("length(version_sha256) = 64 OR version_sha256 IS NULL", name="ck_flow_result_input_version"),
        CheckConstraint("value_field IN ('value', 'previous_value')", name="ck_flow_result_input_value_field"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(FlowResult.result_id, ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    input_key: Mapped[str] = mapped_column(String(255), nullable=False)
    input_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False, default="component")
    source_table: Mapped[str | None] = mapped_column(String(128))
    source_record_id: Mapped[str | None] = mapped_column(String(255))
    macro_fact_id: Mapped[int | None] = mapped_column(Integer, index=True)
    source_snapshot_id: Mapped[str | None] = mapped_column(String(255))
    version_sha256: Mapped[str | None] = mapped_column(String(64))
    raw_sha256: Mapped[str | None] = mapped_column(String(64))
    value_field: Mapped[str] = mapped_column(String(16), nullable=False, default="value")
    selected_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    observed_date: Mapped[date | None] = mapped_column(Date)
    report_date: Mapped[date | None] = mapped_column(Date)
    retrieved_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    source_as_of: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    source_url: Mapped[str | None] = mapped_column(Text)
    raw_path: Mapped[str | None] = mapped_column(Text)
    binding_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unproven")
    source_ref: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class FlowETFObservation(FlowResultBase):
    """Named official ETF levels and computed deltas for one result."""

    __tablename__ = "flow_etf_observation"
    __table_args__ = (
        UniqueConstraint("result_id", name="uq_flow_etf_result"),
        CheckConstraint("result_id IS NOT NULL", name="ck_flow_etf_result"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(FlowResult.result_id, ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(128), nullable=False)
    fund_name: Mapped[str] = mapped_column(String(255), nullable=False)
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    fund_scope: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    date_alignment: Mapped[str] = mapped_column(String(64), nullable=False)
    shares_outstanding: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    shares_delta: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    shares_reported_on: Mapped[date | None] = mapped_column(Date)
    shares_previous_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    shares_previous_reported_on: Mapped[date | None] = mapped_column(Date)
    shares_weekly_anchor_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    shares_weekly_anchor_date: Mapped[date | None] = mapped_column(Date)
    shares_weekly_delta: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_tonnes: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_tonnes_delta: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_tonnes_reported_on: Mapped[date | None] = mapped_column(Date)
    gold_holdings_tonnes_previous_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_tonnes_previous_reported_on: Mapped[date | None] = mapped_column(Date)
    gold_holdings_tonnes_weekly_anchor_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_tonnes_weekly_anchor_date: Mapped[date | None] = mapped_column(Date)
    gold_holdings_tonnes_weekly_delta: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_ounces: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_ounces_delta: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_ounces_previous_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    gold_holdings_ounces_previous_reported_on: Mapped[date | None] = mapped_column(Date)
    nav_per_share: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    nav_reported_on: Mapped[date | None] = mapped_column(Date)
    total_net_assets_usd: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    total_net_assets_reported_on: Mapped[date | None] = mapped_column(Date)
    total_net_asset_value_usd: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    total_net_asset_value_reported_on: Mapped[date | None] = mapped_column(Date)
    single_fund_holdings_change_tonnes: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    single_fund_holdings_change_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(64), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(64), nullable=False)
    source_tier: Mapped[str] = mapped_column(String(64), nullable=False)
    missing_data: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class FlowCOTReport(FlowResultBase):
    """COT report-level dates, status and open-interest values."""

    __tablename__ = "flow_cot_report"
    __table_args__ = (
        UniqueConstraint("result_id", "report_type", name="uq_flow_cot_report_type"),
        UniqueConstraint("result_id", "id", name="uq_flow_cot_report_owner"),
        CheckConstraint("report_type IN ('futures_only', 'combined')", name="ck_flow_cot_report_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(FlowResult.result_id, ondelete="RESTRICT"), index=True)
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    readiness: Mapped[str] = mapped_column(String(16), nullable=False)
    freshness_status: Mapped[str] = mapped_column(String(16), nullable=False)
    quality_status: Mapped[str] = mapped_column(String(16), nullable=False)
    alignment_status: Mapped[str] = mapped_column(String(16), nullable=False)
    report_date: Mapped[date | None] = mapped_column(Date)
    previous_report_date: Mapped[date | None] = mapped_column(Date)
    open_interest_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    open_interest_previous: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    open_interest_delta: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    open_interest_unit: Mapped[str] = mapped_column(String(32), nullable=False, default="contracts")
    reason_codes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class FlowCOTGroup(FlowResultBase):
    """Participant long/short/net at the report/group grain."""

    __tablename__ = "flow_cot_group"
    __table_args__ = (
        UniqueConstraint("report_id", "group_name", name="uq_flow_cot_group_name"),
        CheckConstraint(
            "group_name IN ('managed_money', 'producer_merchant', 'swap_dealers', 'other_reportables')",
            name="ck_flow_cot_group_name",
        ),
        ForeignKeyConstraint(
            ["result_id", "report_id"],
            ["flow_cot_report.result_id", "flow_cot_report.id"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(FlowResult.result_id, ondelete="RESTRICT"), index=True)
    report_id: Mapped[str] = mapped_column(String(36), index=True)
    group_name: Mapped[str] = mapped_column(String(32), nullable=False)
    latest_long: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    latest_short: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    latest_net: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    previous_long: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    previous_short: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    previous_net: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    delta_long: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    delta_short: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    delta_net: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    unit: Mapped[str] = mapped_column(String(32), nullable=False, default="contracts")


class FlowCOTDiagnostic(FlowResultBase):
    """Bounded nonnumeric diagnostics retained without an EAV financial blob."""

    __tablename__ = "flow_cot_diagnostic"
    __table_args__ = (
        UniqueConstraint("result_id", "ordinal", name="uq_flow_cot_diagnostic_order"),
        CheckConstraint("ordinal >= 0", name="ck_flow_cot_diagnostic_ordinal"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(FlowResult.result_id, ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    report_type: Mapped[str | None] = mapped_column(String(32))
    group_name: Mapped[str | None] = mapped_column(String(32))
    diagnostic_code: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    classification: Mapped[str | None] = mapped_column(String(64))
    classification_status: Mapped[str | None] = mapped_column(String(32))
    window_key: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    limitation: Mapped[str | None] = mapped_column(Text)
    source_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


FLOW_RESULT_TABLES = tuple(FlowResultBase.metadata.sorted_tables)


def ensure_flow_result_tables(bind_or_session) -> None:
    """Create the isolated result store and install append-only guards."""

    from sqlalchemy.orm import Session

    bind = bind_or_session.get_bind() if isinstance(bind_or_session, Session) else bind_or_session
    FlowResultBase.metadata.create_all(bind=bind, tables=list(FLOW_RESULT_TABLES), checkfirst=True)
    if bind.dialect.name == "sqlite":
        with bind.begin() as connection:
            for table in FLOW_RESULT_TABLES:
                connection.exec_driver_sql(
                    f'CREATE TRIGGER IF NOT EXISTS "{table.name}_immutable_update" '
                    f'BEFORE UPDATE ON "{table.name}" '
                    "BEGIN SELECT RAISE(ABORT, 'typed flow results are immutable'); END"
                )
                connection.exec_driver_sql(
                    f'CREATE TRIGGER IF NOT EXISTS "{table.name}_immutable_delete" '
                    f'BEFORE DELETE ON "{table.name}" '
                    "BEGIN SELECT RAISE(ABORT, 'typed flow results are immutable'); END"
                )


# Public spelling aliases used by producer and API code.
FlowETFResult = FlowETFObservation
FlowAttempt = FlowResultAttempt
FlowCotReport = FlowCOTReport
FlowCotGroup = FlowCOTGroup
FlowCotDiagnostic = FlowCOTDiagnostic
