from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import SchemaModel


class MarketOddsEvidenceGroup(SchemaModel):
    group_key: str
    label: str
    items: list[dict[str, Any]] = Field(default_factory=list)


class MarketOddsAnalysisContext(SchemaModel):
    source: Literal["accepted_agent_analysis", "deterministic_fallback"]
    quality_status: Literal["accepted", "unavailable"]
    structure_summary: str
    gold_implication: str
    confirmation_variables: list[str] = Field(default_factory=list)


class MarketOddsEvidenceViewModel(SchemaModel):
    article_id: str
    report_id: str
    trade_date: str
    as_of: str
    source_kind: str = "jin10_external_market_odds"
    platform_id: str | None = None
    source_role: Literal["supplemental_source"] = "supplemental_source"
    source_verification_status: str
    extraction_status: str
    panel_count: int
    headline: str | None = None
    overview: str | None = None
    groups: list[MarketOddsEvidenceGroup] = Field(default_factory=list)
    domain_cards: list[dict[str, Any]] = Field(default_factory=list)
    traditional_references: list[dict[str, Any]] = Field(default_factory=list)
    interpretation: dict[str, Any] = Field(default_factory=dict)
    analysis_context: MarketOddsAnalysisContext
    internal_comparisons: list[dict[str, Any]] = Field(default_factory=list)
    evidence_items: list[dict[str, Any]] = Field(default_factory=list)
    quality_summary: dict[str, Any] = Field(default_factory=dict)
    latest_attempt: dict[str, Any] | None = None
    parser_version: str
    feature_schema_version: str


class MarketOddsSnapshotSummary(SchemaModel):
    trade_date: str
    article_id: str
    report_id: str
    as_of: str
    source_kind: str = "jin10_external_market_odds"
    headline: str | None = None
    source_verification_status: str
    extraction_status: str
    panel_count: int
    item_count: int
    accepted_item_count: int
    needs_review_item_count: int
    assets: list[str] = Field(default_factory=list)
    has_gold_silver: bool = False
    image_available_count: int = 0


class MarketOddsHistoryResponse(SchemaModel):
    items: list[MarketOddsSnapshotSummary] = Field(default_factory=list)
    count: int
