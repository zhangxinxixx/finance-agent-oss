"""Immutable typed macro results and exact DWD input bindings.

This metadata is intentionally separate from the runtime and warehouse bases.
The tables store already-computed macro outputs; they do not select facts or
perform financial calculations.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.cme_evidence import EvidenceUTCDateTime
from database.models.warehouse import MacroFact


class MacroResultBase(DeclarativeBase):
    pass


def _uuid() -> str:
    return str(uuid4())


class MacroResult(MacroResultBase):
    __tablename__ = "macro_result"
    __table_args__ = (
        UniqueConstraint("identity_hash", name="uq_macro_result_identity"),
        CheckConstraint("length(identity_hash)=64", name="ck_macro_result_identity_hash"),
        CheckConstraint("length(content_hash)=64", name="ck_macro_result_content_hash"),
        CheckConstraint("length(input_set_hash)=64", name="ck_macro_result_input_hash"),
        CheckConstraint(
            "input_identity_status IN ('proven','unproven')",
            name="ck_macro_result_input_identity",
        ),
        CheckConstraint(
            "quality_status IN ('pass','fail','unknown')",
            name="ck_macro_result_quality",
        ),
        CheckConstraint(
            "publishable = false OR (input_identity_status='proven' "
            "AND quality_status='pass' AND status='ready')",
            name="ck_macro_result_publishable_inputs",
        ),
    )

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    asset: Mapped[str] = mapped_column(String(32))
    trade_date: Mapped[date] = mapped_column(Date)
    analysis_cutoff: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    schema_version: Mapped[str] = mapped_column(String(128))
    rule_version: Mapped[str] = mapped_column(String(128))
    input_set_hash: Mapped[str] = mapped_column(String(64))
    identity_hash: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    quality_status: Mapped[str] = mapped_column(String(16))
    quality_reason: Mapped[str | None] = mapped_column(Text)
    input_identity_status: Mapped[str] = mapped_column(String(16))
    publishable: Mapped[bool] = mapped_column(Boolean, default=False)
    input_known_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    computed_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    persisted_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())

    @property
    def id(self) -> str:
        return self.result_id


class MacroResultAlias(MacroResultBase):
    """Append-only operational aliases; never a macro data version."""

    __tablename__ = "macro_result_alias"
    __table_args__ = (
        UniqueConstraint("alias_kind", "alias_value", name="uq_macro_result_alias_value"),
        UniqueConstraint("result_id", "alias_kind", "alias_value", name="uq_macro_result_alias"),
        CheckConstraint(
            "alias_kind IN ('run','feature','research')",
            name="ck_macro_result_alias_kind",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    alias_kind: Mapped[str] = mapped_column(String(16))
    alias_value: Mapped[str] = mapped_column(String(255))


class MacroOutputNode(MacroResultBase):
    """A typed output address used to enforce result-local input bindings."""

    __tablename__ = "macro_output_node"
    __table_args__ = (
        UniqueConstraint("result_id", "id", name="uq_macro_output_owner"),
        UniqueConstraint("result_id", "kind", "output_key", name="uq_macro_output_key"),
        CheckConstraint(
            "kind IN ('indicator','inflation','growth','conclusion')",
            name="ck_macro_output_kind",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    output_key: Mapped[str] = mapped_column(String(128))


class MacroResultInput(MacroResultBase):
    """Exact MacroFact revision selected by the caller for one output node."""

    __tablename__ = "macro_result_input"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "output_node_id"],
            [MacroOutputNode.result_id, MacroOutputNode.id],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "output_node_id", "role", "ordinal", name="uq_macro_input_order"),
        CheckConstraint("ordinal >= 0", name="ck_macro_input_ordinal"),
        CheckConstraint("length(version_sha256)=64", name="ck_macro_input_version"),
        CheckConstraint(
            "role IN ('current','previous','weekly','monthly','component')",
            name="ck_macro_input_role",
        ),
        CheckConstraint(
            "value_field IN ('value','previous_value')",
            name="ck_macro_input_value_field",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    output_node_id: Mapped[str] = mapped_column(String(36))
    role: Mapped[str] = mapped_column(String(32))
    ordinal: Mapped[int] = mapped_column(Integer)
    macro_fact_id: Mapped[int] = mapped_column(ForeignKey(MacroFact.id, ondelete="RESTRICT"), index=True)
    # ``value`` is the 0025-compatible default.  ``previous_value`` is only
    # meaningful for a growth/prior binding and identifies the prior field on
    # the same source revision, not an inferred historical observation.
    value_field: Mapped[str] = mapped_column(String(16), default="value")
    version_sha256: Mapped[str] = mapped_column(String(64))
    metric_symbol: Mapped[str] = mapped_column(String(128))
    source_key: Mapped[str] = mapped_column(String(128))
    observation_date: Mapped[date] = mapped_column(Date)
    reference_period: Mapped[str | None] = mapped_column(String(64))
    previous_reference_period: Mapped[str | None] = mapped_column(String(64))
    source_record_id: Mapped[str] = mapped_column(String(255))
    raw_artifact_id: Mapped[str | None] = mapped_column(String(255))
    source_url: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())


class MacroIndicatorResult(MacroResultBase):
    __tablename__ = "macro_indicator_result"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "output_node_id"],
            [MacroOutputNode.result_id, MacroOutputNode.id],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "id", name="uq_macro_indicator_owner"),
        UniqueConstraint("result_id", "symbol", name="uq_macro_indicator_symbol"),
        CheckConstraint(
            "symbol IN ('ON_RRP_USAGE','ON_RRP_AWARD_RATE','TGA','TGA_WEEKLY_AVERAGE',"
            "'RESERVES','WALCL','SOFR','EFFR','IORB','SOFR_MINUS_IORB','EFFR_MINUS_IORB',"
            "'US03M','US02Y','US05Y','US10Y','US30Y','REAL5Y','T10YIE','REAL10Y','REAL30Y',"
            "'BROAD_DOLLAR','BREAKEVEN_5Y','BREAKEVEN_10Y','FORWARD_5Y5Y','REAL_10Y',"
            "'YIELD_SPREAD_10Y_2Y','YIELD_SPREAD_2Y_3M','YIELD_SPREAD_30Y_10Y','DXY','HY_OAS',"
            "'WTI_SPOT','BRENT_SPOT','DIESEL_GULF_SPOT','GASOLINE_GULF_SPOT','VIX','CPI','PPI',"
            "'PPI_ALL_COMMODITIES','PCE','JOLTS','INITIAL_CLAIMS','ISM_MANUFACTURING','GDP_NOW')",
            name="ck_macro_indicator_symbol",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    output_node_id: Mapped[str] = mapped_column(String(36))
    symbol: Mapped[str] = mapped_column(String(64))
    date: Mapped[date] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    daily_change: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    weekly_change: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    monthly_change: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    unit: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(Text)
    direction_note: Mapped[str] = mapped_column(Text)
    derivation_version: Mapped[str | None] = mapped_column(String(128))
    previous_date: Mapped[date | None] = mapped_column(Date)
    previous_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    weekly_anchor_date: Mapped[date | None] = mapped_column(Date)
    weekly_anchor_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    monthly_anchor_date: Mapped[date | None] = mapped_column(Date)
    monthly_anchor_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))


class MacroIndicatorComponent(MacroResultBase):
    __tablename__ = "macro_indicator_component"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "indicator_id"],
            [MacroIndicatorResult.result_id, MacroIndicatorResult.id],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "indicator_id", "ordinal", name="uq_macro_component_order"),
        CheckConstraint("ordinal >= 0", name="ck_macro_component_ordinal"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    indicator_id: Mapped[str] = mapped_column(String(36))
    ordinal: Mapped[int] = mapped_column(Integer)
    source_symbol: Mapped[str] = mapped_column(String(128))
    date: Mapped[date] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(Numeric(38, 12))


class MacroInflationResult(MacroResultBase):
    __tablename__ = "macro_inflation_result"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "output_node_id"],
            [MacroOutputNode.result_id, MacroOutputNode.id],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "series_key", name="uq_macro_inflation_series"),
        CheckConstraint("adjustment IS NULL OR adjustment IN ('SA','NSA')", name="ck_macro_inflation_adjustment"),
        CheckConstraint(
            "series_key IN ('headline_cpi','core_cpi','headline_cpi_nsa','core_cpi_nsa',"
            "'headline_pce','core_pce','ppi_final_demand','energy','food','shelter','rent',"
            "'owners_equivalent_rent','core_goods','services_ex_energy')",
            name="ck_macro_inflation_series_key",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    output_node_id: Mapped[str] = mapped_column(String(36))
    series_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    symbol: Mapped[str] = mapped_column(String(64))
    observation_date: Mapped[date | None] = mapped_column(Date)
    level: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    adjustment: Mapped[str | None] = mapped_column(String(8))
    mom_pct: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    yoy_pct: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    yoy_basis: Mapped[str | None] = mapped_column(String(16))
    saar_3m_pct: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    saar_6m_pct: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    previous_saar_3m_pct: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    momentum: Mapped[str | None] = mapped_column(String(32))
    formula: Mapped[str | None] = mapped_column(Text)


class MacroInflationSummary(MacroResultBase):
    __tablename__ = "macro_inflation_summary"
    __table_args__ = (UniqueConstraint("result_id", name="uq_macro_inflation_summary"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    schema_version: Mapped[str] = mapped_column(String(128))
    as_of: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    inflation_type: Mapped[str | None] = mapped_column(String(64))


class MacroInflationAssessment(MacroResultBase):
    __tablename__ = "macro_inflation_assessment"
    __table_args__ = (
        UniqueConstraint("result_id", "assessment_kind", name="uq_macro_inflation_assessment"),
        CheckConstraint(
            "assessment_kind IN ('surprise','ppi_pce_mapping')",
            name="ck_macro_inflation_assessment_kind",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    assessment_kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)


class MacroInflationLimitation(MacroResultBase):
    __tablename__ = "macro_inflation_limitation"
    __table_args__ = (
        UniqueConstraint("result_id", "ordinal", name="uq_macro_inflation_limitation_order"),
        CheckConstraint("ordinal >= 0", name="ck_macro_inflation_limitation_ordinal"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    limitation: Mapped[str] = mapped_column(Text)


class MacroGrowthResult(MacroResultBase):
    __tablename__ = "macro_growth_result"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "output_node_id"],
            [MacroOutputNode.result_id, MacroOutputNode.id],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "symbol", name="uq_macro_growth_symbol"),
        CheckConstraint(
            "symbol IN ('GDP_NOW','ISM_MANUFACTURING','ISM_SERVICES','ISM_SERVICES_PRICES')",
            name="ck_macro_growth_symbol",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    output_node_id: Mapped[str] = mapped_column(String(36))
    symbol: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    unit: Mapped[str] = mapped_column(String(64))
    observation_date: Mapped[date | None] = mapped_column(Date)
    reference_period: Mapped[str | None] = mapped_column(String(64))
    previous_reference_period: Mapped[str | None] = mapped_column(String(64))
    previous_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    change: Mapped[Decimal | None] = mapped_column(Numeric(38, 12))
    release_date: Mapped[date | None] = mapped_column(Date)
    release_time: Mapped[str | None] = mapped_column(String(32))
    release_time_precision: Mapped[str | None] = mapped_column(String(32))
    source_key: Mapped[str | None] = mapped_column(String(128))
    collector_status: Mapped[str | None] = mapped_column(String(32))
    source_staleness: Mapped[str | None] = mapped_column(String(64))
    expected_freshness: Mapped[str | None] = mapped_column(String(64))
    expected_release_date: Mapped[date | None] = mapped_column(Date)
    expected_release_time: Mapped[str | None] = mapped_column(String(32))
    expected_release_timezone: Mapped[str | None] = mapped_column(String(64))
    actual_latest_date: Mapped[date | None] = mapped_column(Date)
    official_latest_date: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str | None] = mapped_column(String(128))
    source_url: Mapped[str | None] = mapped_column(Text)
    raw_path: Mapped[str | None] = mapped_column(Text)
    source_retrieved_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())


class MacroGrowthSummary(MacroResultBase):
    __tablename__ = "macro_growth_summary"
    __table_args__ = (UniqueConstraint("result_id", name="uq_macro_growth_summary"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    as_of: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32))


class MacroGrowthListItem(MacroResultBase):
    __tablename__ = "macro_growth_list_item"
    __table_args__ = (
        UniqueConstraint("result_id", "list_kind", "ordinal", name="uq_macro_growth_list_order"),
        CheckConstraint("list_kind IN ('unavailable','warning')", name="ck_macro_growth_list_kind"),
        CheckConstraint("ordinal >= 0", name="ck_macro_growth_list_ordinal"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    list_kind: Mapped[str] = mapped_column(String(16))
    ordinal: Mapped[int] = mapped_column(Integer)
    value: Mapped[str] = mapped_column(Text)


class MacroConclusionResult(MacroResultBase):
    __tablename__ = "macro_conclusion_result"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "output_node_id"],
            [MacroOutputNode.result_id, MacroOutputNode.id],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "id", name="uq_macro_conclusion_owner"),
        UniqueConstraint("result_id", name="uq_macro_conclusion_result"),
        CheckConstraint("legacy_audit = true", name="ck_macro_conclusion_legacy_only"),
        CheckConstraint("grants_current_eligibility = false", name="ck_macro_conclusion_no_eligibility"),
        CheckConstraint("grants_trading_permission = false", name="ck_macro_conclusion_no_trading"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    output_node_id: Mapped[str] = mapped_column(String(36))
    as_of: Mapped[date] = mapped_column(Date)
    bias: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(64))
    quantity_layer: Mapped[str] = mapped_column(String(64))
    price_layer: Mapped[str] = mapped_column(String(64))
    dollar_layer: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(Text)
    action_priority: Mapped[str] = mapped_column(Text)
    reasoning: Mapped[str] = mapped_column(Text)
    market_phase: Mapped[str] = mapped_column(String(64))
    legacy_audit: Mapped[bool] = mapped_column(Boolean, default=True)
    grants_current_eligibility: Mapped[bool] = mapped_column(Boolean, default=False)
    grants_trading_permission: Mapped[bool] = mapped_column(Boolean, default=False)


class MacroConclusionItem(MacroResultBase):
    __tablename__ = "macro_conclusion_item"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "conclusion_id"],
            [MacroConclusionResult.result_id, MacroConclusionResult.id],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "list_kind", "ordinal", name="uq_macro_conclusion_item_order"),
        CheckConstraint(
            "list_kind IN ('risk','trigger_upgrade','trigger_downgrade','no_go','missing')",
            name="ck_macro_conclusion_item_kind",
        ),
        CheckConstraint("ordinal >= 0", name="ck_macro_conclusion_item_ordinal"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    conclusion_id: Mapped[str] = mapped_column(String(36))
    list_kind: Mapped[str] = mapped_column(String(32))
    ordinal: Mapped[int] = mapped_column(Integer)
    value: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)


class MacroCompatibilityBranch(MacroResultBase):
    """Lossless compatibility payload for explicitly not-yet-typed domains."""

    __tablename__ = "macro_compatibility_branch"
    __table_args__ = (
        UniqueConstraint("result_id", "branch_key", name="uq_macro_compatibility_branch"),
        CheckConstraint(
            "branch_key IN ('employment','official_etf','cot','cot_reports')",
            name="ck_macro_compatibility_branch_key",
        ),
        CheckConstraint("migration_status='not_migrated'", name="ck_macro_compatibility_status"),
        CheckConstraint("authoritative_typed = false", name="ck_macro_compatibility_not_typed"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey(MacroResult.result_id, ondelete="RESTRICT"), index=True)
    branch_key: Mapped[str] = mapped_column(String(32))
    migration_status: Mapped[str] = mapped_column(String(32), default="not_migrated")
    authoritative_typed: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict] = mapped_column(JSON)


MACRO_RESULT_TABLES = tuple(MacroResultBase.metadata.sorted_tables)
