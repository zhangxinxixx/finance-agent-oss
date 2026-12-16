"""Typed contract for frozen, read-only research evidence collections."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BeforeValidator,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .common import ContractModel


NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
QualityStatus = Literal["passed", "partial", "failed", "unknown"]
EvidenceEligibility = Literal["eligible", "ineligible", "unknown", "unavailable", "historical", "expired"]
CollectionStatus = Literal["current", "historical", "expired", "invalidated", "unknown"]
ImpactLabel = Literal["bullish", "bearish", "mixed", "unknown"]
EffectiveImpactLabel = Literal["bullish", "bearish", "mixed", "unknown", "unavailable"]
PriceResponse = Literal["confirmed", "not_realized", "contradicted", "mixed", "unknown"]

_NUMERIC_TIMESTAMP = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


def _canonical_identity(value: Any) -> Any:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("identity_not_canonical")
    return value


CanonicalId = Annotated[str, BeforeValidator(_canonical_identity)]


def validate_timestamp_input(value: Any) -> Any:
    """Allow aware datetime/ISO inputs, never epochs or whitespace-normalized values."""

    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        if value != value.strip() or _NUMERIC_TIMESTAMP.fullmatch(value):
            raise ValueError("invalid_time_type")
        return value
    raise ValueError("invalid_time_type")


class ResearchEvidenceBinding(ContractModel):
    """Complete identity selected by a caller and stored by a producer."""

    run_id: CanonicalId
    snapshot_id: CanonicalId
    research_version: CanonicalId
    rule_version: CanonicalId
    scope: CanonicalId
    as_of: AwareDatetime
    valid_until: AwareDatetime

    _validate_time_input = field_validator("as_of", "valid_until", mode="before")(validate_timestamp_input)

    @model_validator(mode="after")
    def validate_window(self) -> "ResearchEvidenceBinding":
        if self.valid_until <= self.as_of:
            raise ValueError("binding_valid_until_not_after_as_of")
        return self


class ResearchEvidenceSourceRef(ContractModel):
    """A reference identity, not raw warehouse data or source verification."""

    reference_id: CanonicalId
    source_id: CanonicalId
    source_version: CanonicalId
    locator: NonEmptyText | None = None


class ResearchEvidenceItem(ContractModel):
    """One saved evidence record with independent source time axes."""

    evidence_id: CanonicalId
    source_id: CanonicalId
    source_version: CanonicalId
    observed_at: AwareDatetime | None = None
    observation_period: NonEmptyText | None = None
    published_at: AwareDatetime | None = None
    available_at: AwareDatetime | None = None
    ingested_at: AwareDatetime | None = None
    unit: NonEmptyText | None = None
    comparison_window: NonEmptyText | None = None
    applicable_horizons: list[CanonicalId] = Field(default_factory=list)
    quality_status: QualityStatus = "unknown"
    raw_quality_status: NonEmptyText | None = None
    eligibility: EvidenceEligibility = "unknown"
    missing_reason: NonEmptyText | None = None
    source_refs: list[ResearchEvidenceSourceRef] = Field(default_factory=list)

    _validate_time_input = field_validator("observed_at", "published_at", "available_at", "ingested_at", mode="before")(
        validate_timestamp_input
    )

    @model_validator(mode="after")
    def validate_local_ids(self) -> "ResearchEvidenceItem":
        if len(self.applicable_horizons) != len(set(self.applicable_horizons)):
            raise ValueError(f"duplicate_applicable_horizon:{self.evidence_id}")
        reference_ids = [ref.reference_id for ref in self.source_refs]
        if len(reference_ids) != len(set(reference_ids)):
            raise ValueError(f"duplicate_source_reference_id:{self.evidence_id}")
        return self


class ResearchEvidenceDependency(ContractModel):
    evidence_id: CanonicalId
    requirement: Literal["required", "optional"]


class ResearchConclusion(ContractModel):
    """A saved judgment; the projector never derives or rewrites its direction."""

    conclusion_id: CanonicalId
    judgment: NonEmptyText | None = None
    quality_status: QualityStatus = "unknown"
    raw_quality_status: NonEmptyText | None = None
    eligibility: EvidenceEligibility = "unknown"
    validity_status: CollectionStatus = "unknown"
    dependencies: list[ResearchEvidenceDependency] = Field(min_length=1)
    impact_label: ImpactLabel = "unknown"
    impact_horizon: CanonicalId
    impact_mechanism: NonEmptyText | None = None
    price_response: PriceResponse = "unknown"
    counterevidence: list[NonEmptyText] = Field(default_factory=list)
    next_verification: NonEmptyText | None = None

    @model_validator(mode="after")
    def validate_dependencies(self) -> "ResearchConclusion":
        seen: dict[str, str] = {}
        for dependency in self.dependencies:
            previous = seen.get(dependency.evidence_id)
            if previous is not None:
                kind = "conflicting" if previous != dependency.requirement else "duplicate"
                raise ValueError(f"{kind}_dependency_id:{self.conclusion_id}:{dependency.evidence_id}")
            seen[dependency.evidence_id] = dependency.requirement
        return self


class ResearchEvidenceCollectionV1(ContractModel):
    """Frozen producer output consumed only through an exact binding."""

    schema_version: Literal["research_evidence.v1"] = "research_evidence.v1"
    binding: ResearchEvidenceBinding
    status: CollectionStatus = "unknown"
    evidence: list[ResearchEvidenceItem] = Field(min_length=1)
    conclusions: list[ResearchConclusion] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_collection_ids(self) -> "ResearchEvidenceCollectionV1":
        evidence_ids = [item.evidence_id for item in self.evidence]
        if len(evidence_ids) != len(set(evidence_ids)):
            raise ValueError("duplicate_evidence_id")
        conclusion_ids = [item.conclusion_id for item in self.conclusions]
        if len(conclusion_ids) != len(set(conclusion_ids)):
            raise ValueError("duplicate_conclusion_id")

        references: dict[str, tuple[str, str, str | None]] = {}
        for item in self.evidence:
            for ref in item.source_refs:
                identity = (ref.source_id, ref.source_version, ref.locator)
                previous = references.get(ref.reference_id)
                if previous is not None and previous != identity:
                    raise ValueError(f"conflicting_source_reference_id:{ref.reference_id}")
                references[ref.reference_id] = identity
        return self


class ProjectedResearchConclusion(ContractModel):
    conclusion_id: str
    judgment: str | None = None
    quality_status: QualityStatus
    raw_quality_status: str | None = None
    stored_eligibility: EvidenceEligibility
    validity_status: CollectionStatus
    dependencies: list[ResearchEvidenceDependency]
    stored_impact_label: ImpactLabel
    effective_impact_label: EffectiveImpactLabel
    impact_horizon: str
    impact_mechanism: str | None = None
    price_response: PriceResponse
    counterevidence: list[str]
    next_verification: str | None = None
    display_eligible: bool
    block_reason_codes: list[str] = Field(default_factory=list)
    warning_reason_codes: list[str] = Field(default_factory=list)
    execution_allowed: Literal[False] = False


class ResearchEvidenceProjectionV1(ContractModel):
    """Fail-closed read projection; never source or execution approval."""

    schema_version: Literal["research_evidence_projection.v1"] = "research_evidence_projection.v1"
    status: Literal["available", "mismatched", "unavailable"]
    binding_status: Literal["matched", "mismatched", "unavailable"]
    selected_identity: ResearchEvidenceBinding | None = None
    evaluation_at: AwareDatetime | None = None
    collection_status: CollectionStatus | None = None
    reason_codes: list[str] = Field(default_factory=list)
    evidence: list[ResearchEvidenceItem] = Field(default_factory=list)
    conclusions: list[ProjectedResearchConclusion] = Field(default_factory=list)
    source_verification: Literal["not_performed"] = "not_performed"
    execution_allowed: Literal[False] = False
