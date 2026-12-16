"""Additive DB-only reading contract; no publication or execution authority."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from apps.contracts.research_workbench import (
    FACTOR_REGISTRY as FACTOR_REGISTRY,
    WorkbenchCompetingExplanation as WorkbenchCompetingExplanation,
    WorkbenchFocusSummary as WorkbenchFocusSummary,
    WorkbenchSections,
    WorkbenchSummary as WorkbenchSummary,
)

from .common import SchemaModel
from .research_evidence import ResearchEvidenceProjectionV1
from .research_identity import ResearchIdentityV1


class MacroDailyModelDraft(SchemaModel):
    task_id: str
    trade_date: str
    as_of: str
    model: str | None
    body_markdown: str
    review_issues: list[str]
    method_markdown: str | None
    review_status: Literal["needs_revision"]
    publish_allowed: Literal[False]


class WorkbenchFact(SchemaModel):
    key: str
    label: str
    kind: Literal["observation", "input_reference"] | None = "observation"
    value: float | str | None = None
    unit: str | None = None
    observed_date: str | None = None
    observed_at: str | None = None
    source_id: str | None = None
    source_version: str | None = None
    quality_status: str = "unknown"
    missing_reason: str | None = None
    source_path: str | None = None
    source_payload_hash: str | None = None
    # Exact archived observation, including its missingness and source times.
    reported_record: dict[str, Any] | None = None


class WorkbenchFactor(SchemaModel):
    id: str
    label: str
    group: str
    status: Literal["available", "partial", "unknown"] = "unknown"
    facts: list[WorkbenchFact] = Field(default_factory=list)
    conclusion_id: str | None = None
    impact_label: Literal["bullish", "bearish", "mixed", "unknown"] = "unknown"
    impact_horizon: str | None = None
    mechanism: str | None = None
    price_response: str | None = None
    counterevidence: list[str] = Field(default_factory=list)
    next_verification: str | None = None
    consumption_status: Literal["proven", "mirror", "unknown"] = "unknown"


class WorkbenchIdentity(SchemaModel):
    snapshot_id: str
    run_id: str
    content_hash: str
    result_id: str | None = None
    view_id: str | None = None
    as_of: str | None = None
    research_identity: ResearchIdentityV1 | None = None


class WorkbenchView(SchemaModel):
    view_id: str
    label: str
    horizon_key: str | None
    horizon_label: str | None
    scenario_key: str | None
    scenario_label: str | None


class WorkbenchFulltextMetadata(SchemaModel):
    available: bool
    content_hash: str | None = None
    title: str | None = None


class WorkbenchDelivery(SchemaModel):
    result_id: str
    content_hash: str
    default_view_id: str
    selected_view_id: str
    views: list[WorkbenchView]
    fulltext: WorkbenchFulltextMetadata


class WorkbenchVersion(SchemaModel):
    result_id: str
    snapshot_id: str
    run_id: str
    content_hash: str
    trade_date: str
    as_of: str
    produced_at: str
    label: str
    default_view_id: str
    views: list[WorkbenchView]
    fulltext_available: bool


class ResearchWorkbenchVersionsV1(SchemaModel):
    schema_version: Literal["research_workbench_versions.v1"] = "research_workbench_versions.v1"
    status: Literal["available", "partial", "unavailable"] = "unavailable"
    generated_at: str
    items: list[WorkbenchVersion] = Field(default_factory=list)
    reason_codes: list[str] = Field(default_factory=list)
    execution_allowed: Literal[False] = False


class WorkbenchFulltextIdentity(SchemaModel):
    result_id: str
    view_id: str
    # Missing results cannot supply a verified snapshot/run/hash. Never invent them.
    snapshot_id: str | None = None
    run_id: str | None = None
    content_hash: str | None = None


class ResearchWorkbenchFulltextV1(SchemaModel):
    schema_version: Literal["research_workbench_fulltext.v1"] = "research_workbench_fulltext.v1"
    status: Literal["available", "unavailable"] = "unavailable"
    identity: WorkbenchFulltextIdentity
    title: str | None = None
    markdown: str | None = None
    content_hash: str | None = None
    execution_allowed: Literal[False] = False


class LegacyWorkbenchAgent(SchemaModel):
    id: str
    agent_name: str
    module: str
    version: str
    payload_hash: str


class LegacyWorkbenchNarrative(SchemaModel):
    title: Literal["存档研究正文"] = "存档研究正文"
    markdown: str
    content_hash: str
    source_agent_id: str
    source_payload_hash: str


class LegacyWorkbenchSource(SchemaModel):
    kind: Literal["legacy_snapshot_agent"] = "legacy_snapshot_agent"
    snapshot_payload_hash: str
    agents: list[LegacyWorkbenchAgent]
    report_id: str | None
    snapshot_status: str
    output_mode: str | None
    publish_allowed: Literal[False] = False
    narrative: LegacyWorkbenchNarrative | None
    unmapped_passport: list[dict[str, Any]] = Field(default_factory=list)
    reason_codes: list[str] = Field(default_factory=list)


class ResearchWorkbenchV1(SchemaModel):
    schema_version: Literal["research_workbench.v1"] = "research_workbench.v1"
    mode: Literal["observation", "frozen_research"]
    status: Literal["available", "partial", "unavailable", "mismatched"]
    generated_at: str
    identity: WorkbenchIdentity | None = None
    delivery: WorkbenchDelivery | None = None
    legacy_source: LegacyWorkbenchSource | None = None
    factors: list[WorkbenchFactor]
    focus_factor_ids: list[str] = Field(default_factory=list)
    sections: WorkbenchSections = Field(default_factory=WorkbenchSections)
    evidence_projection: ResearchEvidenceProjectionV1 | None = None
    reason_codes: list[str] = Field(default_factory=list)
    execution_allowed: Literal[False] = False
