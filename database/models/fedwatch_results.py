"""Immutable, typed FedWatch factor results.

The existing ``fedwatch_factor`` row is retained as compatibility history.  The
tables in this module are the authoritative result read model: every numeric
factor value that can affect an interpretation has a named column at its
business grain.  JSON columns are limited to source references, warnings and
other ordered/non-numeric diagnostics.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class FedWatchResultBase(DeclarativeBase):
    """Independent metadata for the append-only result store."""


def _uuid() -> str:
    return str(uuid4())


class FedWatchResult(FedWatchResultBase):
    """One deterministic factor evaluation bound to exact typed inputs."""

    __tablename__ = "fedwatch_result"
    __table_args__ = (
        UniqueConstraint("semantic_identity_hash", name="uq_fedwatch_result_semantic_identity"),
        CheckConstraint("length(input_set_hash)=64", name="ck_fedwatch_result_input_hash"),
        CheckConstraint("length(semantic_identity_hash)=64", name="ck_fedwatch_result_identity_hash"),
        CheckConstraint("length(content_hash)=64", name="ck_fedwatch_result_content_hash"),
        CheckConstraint(
            "input_identity_status IN ('proven', 'unproven')",
            name="ck_fedwatch_result_input_identity",
        ),
        CheckConstraint(
            "research_publishability IN ('publishable', 'blocked', 'unknown')",
            name="ck_fedwatch_result_research_publishability",
        ),
        CheckConstraint(
            "strategy_eligibility IN ('eligible', 'blocked', 'unknown')",
            name="ck_fedwatch_result_strategy_eligibility",
        ),
    )

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    source_snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    source_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    persisted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(128), nullable=False)
    factor_version: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(128), nullable=False)
    input_set_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    semantic_identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input_identity_status: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_health_status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_health_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_health_actionable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    allowed_staleness_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    research_publishability: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    strategy_eligibility: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    strategy_eligibility_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    factor_metadata: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    meetings: Mapped[list["FedWatchResultMeeting"]] = relationship(
        back_populates="result", cascade="all, delete-orphan", order_by="FedWatchResultMeeting.ordinal"
    )
    distributions: Mapped[list["FedWatchResultDistribution"]] = relationship(
        back_populates="result", cascade="all, delete-orphan", order_by="FedWatchResultDistribution.ordinal"
    )
    comparisons: Mapped[list["FedWatchResultComparison"]] = relationship(
        back_populates="result", cascade="all, delete-orphan", order_by="FedWatchResultComparison.ordinal"
    )
    inputs: Mapped[list["FedWatchResultInput"]] = relationship(
        back_populates="result", cascade="all, delete-orphan", order_by="FedWatchResultInput.ordinal"
    )
    aliases: Mapped[list["FedWatchResultAlias"]] = relationship(
        back_populates="result", cascade="all, delete-orphan"
    )
    target: Mapped["FedWatchResultTarget | None"] = relationship(
        back_populates="result", cascade="all, delete-orphan", uselist=False
    )
    quality: Mapped["FedWatchResultQuality | None"] = relationship(
        back_populates="result", cascade="all, delete-orphan", uselist=False
    )
    coverage: Mapped["FedWatchResultCoverage | None"] = relationship(
        back_populates="result", cascade="all, delete-orphan", uselist=False
    )
    horizons: Mapped[list["FedWatchResultHorizon"]] = relationship(
        back_populates="result", cascade="all, delete-orphan", order_by="FedWatchResultHorizon.horizon_key"
    )
    repricing: Mapped["FedWatchResultRepricing | None"] = relationship(
        back_populates="result", cascade="all, delete-orphan", uselist=False
    )
    confirmation: Mapped["FedWatchResultConfirmation | None"] = relationship(
        back_populates="result", cascade="all, delete-orphan", uselist=False
    )


class FedWatchResultAlias(FedWatchResultBase):
    """Operational execution alias; never a semantic result identity."""

    __tablename__ = "fedwatch_result_alias"
    __table_args__ = (
        UniqueConstraint("alias_kind", "alias_value", name="uq_fedwatch_result_alias_value"),
        UniqueConstraint("result_id", "alias_kind", "alias_value", name="uq_fedwatch_result_alias"),
        CheckConstraint("alias_kind IN ('run', 'feature', 'research')", name="ck_fedwatch_result_alias_kind"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    alias_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    alias_value: Mapped[str] = mapped_column(String(255), nullable=False)
    result: Mapped[FedWatchResult] = relationship(back_populates="aliases")


class FedWatchResultInput(FedWatchResultBase):
    """One exact typed DWD input revision used by a result."""

    __tablename__ = "fedwatch_result_input"
    __table_args__ = (
        UniqueConstraint("result_id", "input_kind", "dwd_table", "dwd_record_id", name="uq_fedwatch_result_input"),
        UniqueConstraint("result_id", "ordinal", name="uq_fedwatch_result_input_order"),
        CheckConstraint("ordinal >= 0", name="ck_fedwatch_result_input_ordinal"),
        CheckConstraint(
            "input_kind IN ('raw_snapshot', 'dwd_context', 'dwd_probability', 'dwd_futures', 'dwd_evidence', 'target')",
            name="ck_fedwatch_result_input_kind",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    input_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    dwd_table: Mapped[str] = mapped_column(String(128), nullable=False)
    dwd_record_id: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="factor")
    source_snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)
    version_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_ref: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    result: Mapped[FedWatchResult] = relationship(back_populates="inputs")


class FedWatchResultMeeting(FedWatchResultBase):
    """One future meeting's current distribution and deterministic expectation."""

    __tablename__ = "fedwatch_result_meeting"
    __table_args__ = (
        UniqueConstraint("result_id", "meeting_date", name="uq_fedwatch_result_meeting_date"),
        UniqueConstraint("result_id", "ordinal", name="uq_fedwatch_result_meeting_order"),
        CheckConstraint("ordinal >= 0", name="ck_fedwatch_result_meeting_ordinal"),
        CheckConstraint("input_probability_mass >= 0", name="ck_fedwatch_result_meeting_probability_mass"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    meeting_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    contract_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    input_probability_mass: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    normalization_applied: Mapped[bool] = mapped_column(Boolean, nullable=False)
    expected_rate_pct: Mapped[Decimal] = mapped_column(Numeric(38, 12), nullable=False)
    implied_target_midpoint_expected_rate: Mapped[Decimal] = mapped_column(Numeric(38, 12), nullable=False)
    expected_change_bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    equivalent_cumulative_25bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    expected_cuts_25bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    expected_hikes_25bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    prob_below_current_target: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    prob_at_current_target: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    prob_above_current_target: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    cut_probability: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    hold_probability: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    hike_probability: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    result: Mapped[FedWatchResult] = relationship(back_populates="meetings")
    distributions: Mapped[list["FedWatchResultDistribution"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="FedWatchResultDistribution.ordinal"
    )
    comparisons: Mapped[list["FedWatchResultComparison"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="FedWatchResultComparison.ordinal"
    )


class FedWatchResultDistribution(FedWatchResultBase):
    """One normalized probability bin for a meeting and comparison window."""

    __tablename__ = "fedwatch_result_distribution"
    __table_args__ = (
        UniqueConstraint(
            "result_id", "meeting_id", "comparison_window", "target_low", "target_high",
            name="uq_fedwatch_result_distribution_bin",
        ),
        UniqueConstraint("result_id", "meeting_id", "comparison_window", "ordinal", name="uq_fedwatch_result_distribution_order"),
        CheckConstraint("comparison_window IN ('current', '1d', '1w', '1m')", name="ck_fedwatch_result_distribution_window"),
        CheckConstraint("ordinal >= 0", name="ck_fedwatch_result_distribution_ordinal"),
        CheckConstraint("target_low < target_high", name="ck_fedwatch_result_distribution_range"),
        CheckConstraint("probability >= 0 AND probability <= 1", name="ck_fedwatch_result_distribution_probability"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    meeting_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result_meeting.id", ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    comparison_window: Mapped[str] = mapped_column(String(16), nullable=False)
    source_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    target_low: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    target_high: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    probability: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    policy_classification: Mapped[str | None] = mapped_column(String(16), nullable=True)
    result: Mapped[FedWatchResult] = relationship(back_populates="distributions")
    meeting: Mapped[FedWatchResultMeeting] = relationship(back_populates="distributions")


class FedWatchResultComparison(FedWatchResultBase):
    """A named comparison window for one meeting."""

    __tablename__ = "fedwatch_result_comparison"
    __table_args__ = (
        UniqueConstraint("result_id", "meeting_id", "comparison_window", name="uq_fedwatch_result_comparison_window"),
        UniqueConstraint("result_id", "meeting_id", "ordinal", name="uq_fedwatch_result_comparison_order"),
        CheckConstraint("comparison_window IN ('1d', '1w', '1m')", name="ck_fedwatch_result_comparison_window"),
        CheckConstraint("ordinal >= 0", name="ck_fedwatch_result_comparison_ordinal"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    meeting_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result_meeting.id", ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    comparison_window: Mapped[str] = mapped_column(String(16), nullable=False)
    current_source_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    comparison_source_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    elapsed_calendar_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    elapsed_seconds: Mapped[Decimal] = mapped_column(Numeric(20, 3), nullable=False)
    expected_rate_delta_bp: Mapped[Decimal] = mapped_column(Numeric(38, 12), nullable=False)
    cut_probability_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    hold_probability_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    hike_probability_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    prob_below_current_target_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    prob_at_current_target_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    prob_above_current_target_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    expected_change_delta_bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    target_comparison_basis: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[FedWatchResult] = relationship(back_populates="comparisons")
    meeting: Mapped[FedWatchResultMeeting] = relationship(back_populates="comparisons")
    bin_deltas: Mapped[list["FedWatchResultComparisonBin"]] = relationship(
        back_populates="comparison", cascade="all, delete-orphan", order_by="FedWatchResultComparisonBin.ordinal"
    )


class FedWatchResultComparisonBin(FedWatchResultBase):
    """A named probability delta for one target range in a comparison."""

    __tablename__ = "fedwatch_result_comparison_bin"
    __table_args__ = (
        UniqueConstraint("comparison_id", "target_low", "target_high", name="uq_fedwatch_result_comparison_bin"),
        UniqueConstraint("comparison_id", "ordinal", name="uq_fedwatch_result_comparison_bin_order"),
        CheckConstraint("ordinal >= 0", name="ck_fedwatch_result_comparison_bin_ordinal"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    comparison_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result_comparison.id", ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    target_low: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    target_high: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    delta_pp: Mapped[Decimal] = mapped_column(Numeric(38, 12), nullable=False)
    comparison: Mapped[FedWatchResultComparison] = relationship(back_populates="bin_deltas")


class FedWatchResultTarget(FedWatchResultBase):
    """Official target-range input used for target-relative fields."""

    __tablename__ = "fedwatch_result_target"
    __table_args__ = (UniqueConstraint("result_id", name="uq_fedwatch_result_target"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    lower: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    upper: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    midpoint: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    rate_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    timestamp_precision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    availability_convention: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    result: Mapped[FedWatchResult] = relationship(back_populates="target")


class FedWatchResultQuality(FedWatchResultBase):
    """Completeness and archive-evidence summary; independent from age."""

    __tablename__ = "fedwatch_result_quality"
    __table_args__ = (UniqueConstraint("result_id", name="uq_fedwatch_result_quality"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    quality_status: Mapped[str] = mapped_column(String(64), nullable=False)
    meeting_count: Mapped[int] = mapped_column(Integer, nullable=False)
    probability_row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    comparison_current_count: Mapped[int] = mapped_column(Integer, nullable=False)
    comparison_1d_count: Mapped[int] = mapped_column(Integer, nullable=False)
    comparison_1w_count: Mapped[int] = mapped_column(Integer, nullable=False)
    comparison_1m_count: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_response_count: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_capture_count: Mapped[int] = mapped_column(Integer, nullable=False)
    available_tab_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    captured_tab_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    all_meeting_tabs_captured: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    raw_hash_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    hash_verification_scope: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    missing: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    result: Mapped[FedWatchResult] = relationship(back_populates="quality")


class FedWatchResultCoverage(FedWatchResultBase):
    """Path coverage statuses and selected next/year-end meeting addresses."""

    __tablename__ = "fedwatch_result_coverage"
    __table_args__ = (UniqueConstraint("result_id", name="uq_fedwatch_result_coverage"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    next_meeting_status: Mapped[str] = mapped_column(String(16), nullable=False)
    next_two_status: Mapped[str] = mapped_column(String(16), nullable=False)
    next_three_status: Mapped[str] = mapped_column(String(16), nullable=False)
    year_end_status: Mapped[str] = mapped_column(String(64), nullable=False)
    horizon12m_status: Mapped[str] = mapped_column(String(16), nullable=False)
    next_meeting_id: Mapped[str | None] = mapped_column(ForeignKey("fedwatch_result_meeting.id", ondelete="RESTRICT"), nullable=True)
    year_end_meeting_id: Mapped[str | None] = mapped_column(ForeignKey("fedwatch_result_meeting.id", ondelete="RESTRICT"), nullable=True)
    probability_semantics: Mapped[str] = mapped_column(Text, nullable=False)
    expected_rate_definition: Mapped[str] = mapped_column(Text, nullable=False)
    meeting_action_status: Mapped[str] = mapped_column(String(32), nullable=False)
    meeting_action_reason: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[FedWatchResult] = relationship(back_populates="coverage")
    next_meeting: Mapped[FedWatchResultMeeting | None] = relationship(
        foreign_keys=[next_meeting_id]
    )
    year_end_meeting: Mapped[FedWatchResultMeeting | None] = relationship(
        foreign_keys=[year_end_meeting_id]
    )


class FedWatchResultHorizon(FedWatchResultBase):
    """Selected scheduled meeting for a named horizon."""

    __tablename__ = "fedwatch_result_horizon"
    __table_args__ = (UniqueConstraint("result_id", "horizon_key", name="uq_fedwatch_result_horizon"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    horizon_key: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    selected_meeting_id: Mapped[str | None] = mapped_column(ForeignKey("fedwatch_result_meeting.id", ondelete="RESTRICT"), nullable=True)
    selected_meeting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    gap_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    selection_basis: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[FedWatchResult] = relationship(back_populates="horizons")
    selected_meeting: Mapped[FedWatchResultMeeting | None] = relationship(
        foreign_keys=[selected_meeting_id]
    )


class FedWatchResultRepricing(FedWatchResultBase):
    """Versioned deterministic repricing summary."""

    __tablename__ = "fedwatch_result_repricing"
    __table_args__ = (UniqueConstraint("result_id", name="uq_fedwatch_result_repricing"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    direction: Mapped[str | None] = mapped_column(String(16), nullable=True)
    strength: Mapped[str | None] = mapped_column(String(16), nullable=True)
    score: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    score_scale: Mapped[str | None] = mapped_column(String(64), nullable=True)
    meeting_focus: Mapped[date | None] = mapped_column(Date, nullable=True)
    focus_horizon: Mapped[str | None] = mapped_column(String(32), nullable=True)
    path_pattern: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conflicting_evidence: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rule_version: Mapped[str] = mapped_column(String(128), nullable=False)
    confirmation_included_in_score: Mapped[bool] = mapped_column(Boolean, nullable=False)
    delta_1d_bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    delta_1w_bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    delta_1m_bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    interpretation: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[FedWatchResult] = relationship(back_populates="repricing")
    drivers: Mapped[list["FedWatchResultRepricingDriver"]] = relationship(
        back_populates="repricing", cascade="all, delete-orphan", order_by="FedWatchResultRepricingDriver.ordinal"
    )


class FedWatchResultRepricingDriver(FedWatchResultBase):
    """One comparison window contributing diagnostic repricing evidence."""

    __tablename__ = "fedwatch_result_repricing_driver"
    __table_args__ = (UniqueConstraint("repricing_id", "ordinal", name="uq_fedwatch_result_driver_order"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    repricing_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result_repricing.id", ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    horizon: Mapped[str] = mapped_column(String(32), nullable=False)
    meeting_date: Mapped[date] = mapped_column(Date, nullable=False)
    comparison_window: Mapped[str] = mapped_column(String(16), nullable=False)
    current_source_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    comparison_source_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expected_rate_delta_bp: Mapped[Decimal] = mapped_column(Numeric(38, 12), nullable=False)
    expected_change_delta_bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    cut_probability_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    hold_probability_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    hike_probability_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    prob_below_current_target_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    prob_at_current_target_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    prob_above_current_target_delta_pp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    weight: Mapped[Decimal] = mapped_column(Numeric(20, 12), nullable=False)
    result: Mapped[FedWatchResult] = relationship()
    repricing: Mapped[FedWatchResultRepricing] = relationship(back_populates="drivers")


class FedWatchResultConfirmation(FedWatchResultBase):
    """Non-scoring confirmation source summary."""

    __tablename__ = "fedwatch_result_confirmation"
    __table_args__ = (UniqueConstraint("result_id", name="uq_fedwatch_result_confirmation"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    included_in_repricing_score: Mapped[bool] = mapped_column(Boolean, nullable=False)
    result: Mapped[FedWatchResult] = relationship(back_populates="confirmation")
    items: Mapped[list["FedWatchResultConfirmationItem"]] = relationship(
        back_populates="confirmation", cascade="all, delete-orphan", order_by="FedWatchResultConfirmationItem.ordinal"
    )


class FedWatchResultConfirmationItem(FedWatchResultBase):
    __tablename__ = "fedwatch_result_confirmation_item"
    __table_args__ = (UniqueConstraint("confirmation_id", "canonical_key", name="uq_fedwatch_result_confirmation_item"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    result_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result.result_id", ondelete="RESTRICT"), index=True)
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("fedwatch_result_confirmation.id", ondelete="RESTRICT"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    canonical_key: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    age_seconds: Mapped[Decimal | None] = mapped_column(Numeric(20, 3), nullable=True)
    change_bp: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    change_pct: Mapped[Decimal | None] = mapped_column(Numeric(38, 12), nullable=True)
    signal: Mapped[str | None] = mapped_column(String(16), nullable=True)
    aligned_with_repricing: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    window_aligned: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    comparison_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    included_in_repricing_score: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_refs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    confirmation: Mapped[FedWatchResultConfirmation] = relationship(back_populates="items")


FEDWATCH_RESULT_TABLES = tuple(FedWatchResultBase.metadata.sorted_tables)


def ensure_fedwatch_result_tables(bind_or_session) -> None:
    """Create only typed FedWatch result tables on an isolated bind."""

    from sqlalchemy.orm import Session as _Session

    bind = bind_or_session.get_bind() if isinstance(bind_or_session, _Session) else bind_or_session
    FedWatchResultBase.metadata.create_all(bind=bind, tables=list(FEDWATCH_RESULT_TABLES), checkfirst=True)
    if bind.dialect.name == "sqlite":
        # Isolated test/runtime helpers should preserve the same append-only
        # contract as the Alembic revision.  ``IF NOT EXISTS`` keeps repeated
        # helper calls idempotent; PostgreSQL uses the migration trigger.
        with bind.begin() as connection:
            for table in FEDWATCH_RESULT_TABLES:
                connection.exec_driver_sql(
                    f'CREATE TRIGGER IF NOT EXISTS "{table.name}_immutable_update" '
                    f'BEFORE UPDATE ON "{table.name}" '
                    "BEGIN SELECT RAISE(ABORT, 'typed FedWatch results are immutable'); END"
                )
                connection.exec_driver_sql(
                    f'CREATE TRIGGER IF NOT EXISTS "{table.name}_immutable_delete" '
                    f'BEFORE DELETE ON "{table.name}" '
                    "BEGIN SELECT RAISE(ABORT, 'typed FedWatch results are immutable'); END"
                )


# Compatibility spelling for callers that use the product name without the
# capital-W boundary.
FedwatchResult = FedWatchResult
FedWatchTypedResult = FedWatchResult
FedwatchTypedResult = FedWatchResult
FedwatchResultInput = FedWatchResultInput
FedwatchResultMeeting = FedWatchResultMeeting
FedwatchResultDistribution = FedWatchResultDistribution
FedwatchResultComparison = FedWatchResultComparison
FedwatchResultRepricing = FedWatchResultRepricing
