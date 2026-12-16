from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MarketOddsEvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    panel_id: str
    asset: str
    event_type: Literal["price_level", "policy_outcome", "event_outcome"]
    predicate: str
    direction: Literal["up", "down", "neutral", "event"]
    target_value: float | str
    target_unit: str
    horizon_start: str
    horizon_end: str
    timezone: str = "Asia/Shanghai"
    probability: float = Field(ge=0.0, le=1.0)
    probability_raw: str
    probability_semantics: str
    outcome_label: str
    extraction_confidence: float = Field(ge=0.0, le=1.0)
    extraction_status: Literal["accepted", "needs_review", "rejected"]
    validation_flags: list[str] = Field(default_factory=list)
    anchor_kind: Literal["figure", "json", "legacy"] = "legacy"
    anchor_status: Literal["anchored", "unproven", "legacy_unverified"] = "legacy_unverified"
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_locator: str | None = None
    source_path: str | None = None
    source_url: str | None = None
    source_ref: str | None = None
    quote_observed_at: str | None = None
    page_no: int | None = Field(default=None, ge=1)
    figure_id: str | None = None
    bbox: list[int] | None = None
    ocr_text: str
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def accepted_items_are_anchored(self) -> "MarketOddsEvidenceItem":
        if self.anchor_kind == "json":
            if self.page_no is not None or self.figure_id is not None or self.bbox is not None:
                raise ValueError("JSON evidence cannot claim figure coordinates")
            if not self.source_locator or not re.fullmatch(r"/items/\d+/odds/\d+", self.source_locator):
                raise ValueError("JSON evidence requires an odds JSON Pointer")
            if self.anchor_status == "anchored" and not (
                self.source_sha256 and (self.source_path or self.source_url or self.source_ref)
            ):
                raise ValueError("anchored JSON evidence requires byte hash and source identity")
        elif self.anchor_kind == "legacy" and self.anchor_status != "legacy_unverified":
            raise ValueError("legacy anchors remain unverified")
        elif self.anchor_kind == "figure" and self.anchor_status == "anchored" and not (
            self.page_no and self.figure_id
        ):
            raise ValueError("figure evidence requires page and figure identity")
        if self.extraction_status == "accepted" and (
            not self.asset
            or not self.horizon_end
            or not self.ocr_text
            or (self.anchor_kind != "legacy" and self.anchor_status != "anchored")
            or (self.anchor_kind != "json" and (self.page_no is None or not self.figure_id))
        ):
            raise ValueError("accepted market odds evidence must be semantically complete and anchored")
        if self.bbox is not None and len(self.bbox) != 4:
            raise ValueError("bbox must contain four coordinates")
        return self


class MarketOddsDiagnostic(BaseModel):
    """Audit-only rejection; deliberately has no drawable probability."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    raw_input: str
    source_locator: str | None = None
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    figure_id: str | None = None
    page_no: int | None = None


class Jin10MarketOddsEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0", "1.1"] = "1.0"
    feature_id: str
    article_id: str
    report_id: str
    report_type: Literal["market_observation"] = "market_observation"
    published_at: str
    generated_at: str
    source_kind: Literal["jin10_external_market_odds"] = "jin10_external_market_odds"
    data_category: Literal["external_opinion"] = "external_opinion"
    provider_role: Literal["supplemental_source"] = "supplemental_source"
    source_verification_status: Literal["single_source", "multi_source_supported", "conflicted"] = "single_source"
    extraction_status: Literal["accepted", "needs_review", "rejected"]
    parser_version: str
    panel_count: int = Field(ge=0)
    items: list[MarketOddsEvidenceItem] = Field(default_factory=list)
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    diagnostics: list[MarketOddsDiagnostic] = Field(default_factory=list)

    @model_validator(mode="after")
    def panel_count_matches_items(self) -> "Jin10MarketOddsEvidence":
        actual = len({item.panel_id for item in self.items if item.extraction_status != "rejected"})
        if self.panel_count != actual:
            raise ValueError("panel_count must match distinct non-rejected panel ids")
        return self
