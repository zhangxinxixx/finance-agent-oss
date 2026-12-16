"""Pure validation and read projection for saved research evidence."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from apps.api.schemas.research_evidence import (
    ProjectedResearchConclusion,
    ResearchConclusion,
    ResearchEvidenceBinding,
    ResearchEvidenceCollectionV1,
    ResearchEvidenceItem,
    ResearchEvidenceProjectionV1,
    validate_timestamp_input,
)


_BINDING_FIELDS = (
    "run_id",
    "snapshot_id",
    "research_version",
    "rule_version",
    "scope",
    "as_of",
    "valid_until",
)
_AWARE_DATETIME = TypeAdapter(AwareDatetime)


def _unavailable(*, reasons: list[str], selected=None) -> dict[str, Any]:
    return ResearchEvidenceProjectionV1(
        status="unavailable",
        binding_status="unavailable",
        selected_identity=selected,
        reason_codes=reasons,
    ).model_dump(mode="json")


def _validation_reasons(error: ValidationError, *, prefix: str) -> list[str]:
    reasons: list[str] = []
    for item in error.errors(include_url=False):
        location = ".".join(str(part) for part in item["loc"]) or "root"
        error_type = str(item["type"])
        message = str(item["msg"]).removeprefix("Value error, ")
        if "timezone" in message.casefold() or error_type == "timezone_aware":
            detail = "invalid_or_naive_time"
        elif error_type == "value_error" and message:
            detail = message
        else:
            detail = error_type
        reasons.append(f"{prefix}:{location}:{detail}")
    return list(dict.fromkeys(reasons))


def _parse_evaluation_at(value: Any) -> tuple[datetime | None, list[str]]:
    if value is None:
        return None, ["evaluation_at_missing"]
    try:
        checked = validate_timestamp_input(value)
        return _AWARE_DATETIME.validate_python(checked), []
    except (ValueError, ValidationError) as error:
        if isinstance(error, ValidationError):
            details = _validation_reasons(error, prefix="evaluation_at_invalid")
            return None, details
        return None, [f"evaluation_at_invalid:{error}"]


def _binding_mismatches(stored: ResearchEvidenceBinding, selected: ResearchEvidenceBinding) -> list[str]:
    return [
        f"binding_{field}_mismatch" for field in _BINDING_FIELDS if getattr(stored, field) != getattr(selected, field)
    ]


def _evidence_reasons(
    item: ResearchEvidenceItem,
    *,
    horizon: str,
    as_of: datetime,
    evaluation_at: datetime | None,
) -> list[str]:
    reasons: list[str] = []
    prefix = f"evidence_{item.evidence_id}"
    if item.quality_status != "passed":
        reasons.append(f"{prefix}_quality_{item.quality_status}")
    if item.eligibility != "eligible":
        reasons.append(f"{prefix}_eligibility_{item.eligibility}")
    if not item.source_refs:
        reasons.append(f"{prefix}_source_refs_missing")
    elif not any(
        ref.source_id == item.source_id and ref.source_version == item.source_version for ref in item.source_refs
    ):
        reasons.append(f"{prefix}_source_identity_unreferenced")
    if item.observed_at is None and item.observation_period is None:
        reasons.append(f"{prefix}_observation_missing")
    if item.available_at is None:
        reasons.append(f"{prefix}_available_at_missing")
    elif item.available_at > as_of:
        reasons.append(f"{prefix}_available_after_as_of")
    if item.observed_at is not None and item.observed_at > as_of:
        reasons.append(f"{prefix}_observed_after_as_of")
    if item.published_at is not None and item.published_at > as_of:
        reasons.append(f"{prefix}_published_after_as_of")
    if item.ingested_at is not None and evaluation_at is not None and item.ingested_at > evaluation_at:
        reasons.append(f"{prefix}_ingested_after_evaluation")
    if horizon not in item.applicable_horizons:
        reasons.append(f"{prefix}_horizon_mismatch")
    return reasons


def _project_conclusion(
    conclusion: ResearchConclusion,
    *,
    collection: ResearchEvidenceCollectionV1,
    evidence_by_id: dict[str, ResearchEvidenceItem],
    evaluation_at: datetime | None,
    evaluation_reasons: list[str],
) -> ProjectedResearchConclusion:
    blocks = list(evaluation_reasons)
    warnings: list[str] = []
    if collection.status != "current":
        blocks.append(f"collection_{collection.status}")
    if evaluation_at is not None:
        if evaluation_at < collection.binding.as_of:
            blocks.append("evaluation_before_as_of")
        if evaluation_at >= collection.binding.valid_until:
            blocks.append("collection_expired_at_evaluation")
    if conclusion.validity_status != "current":
        blocks.append(f"conclusion_{conclusion.validity_status}")
    if conclusion.quality_status != "passed":
        blocks.append(f"conclusion_quality_{conclusion.quality_status}")
    if conclusion.eligibility != "eligible":
        blocks.append(f"conclusion_eligibility_{conclusion.eligibility}")
    if conclusion.impact_label == "unknown":
        blocks.append("impact_label_unknown")
    if not any(dep.requirement == "required" for dep in conclusion.dependencies):
        blocks.append("required_evidence_dependency_missing")

    for dependency in conclusion.dependencies:
        evidence = evidence_by_id.get(dependency.evidence_id)
        reasons = (
            [f"evidence_{dependency.evidence_id}_missing"]
            if evidence is None
            else _evidence_reasons(
                evidence,
                horizon=conclusion.impact_horizon,
                as_of=collection.binding.as_of,
                evaluation_at=evaluation_at,
            )
        )
        (blocks if dependency.requirement == "required" else warnings).extend(reasons)

    blocks = list(dict.fromkeys(blocks))
    warnings = list(dict.fromkeys(warnings))
    display_eligible = not blocks
    return ProjectedResearchConclusion(
        conclusion_id=conclusion.conclusion_id,
        judgment=conclusion.judgment,
        quality_status=conclusion.quality_status,
        raw_quality_status=conclusion.raw_quality_status,
        stored_eligibility=conclusion.eligibility,
        validity_status=conclusion.validity_status,
        dependencies=conclusion.dependencies,
        stored_impact_label=conclusion.impact_label,
        effective_impact_label=(conclusion.impact_label if display_eligible else "unavailable"),
        impact_horizon=conclusion.impact_horizon,
        impact_mechanism=conclusion.impact_mechanism,
        price_response=conclusion.price_response,
        counterevidence=conclusion.counterevidence,
        next_verification=conclusion.next_verification,
        display_eligible=display_eligible,
        block_reason_codes=blocks,
        warning_reason_codes=warnings,
    )


def project_research_evidence(
    saved_collection: Any, *, selected_identity: Any, evaluation_at: Any = None
) -> dict[str, Any]:
    """Project one saved collection using only caller-supplied identity and time."""

    try:
        selected = ResearchEvidenceBinding.model_validate(selected_identity)
    except ValidationError as error:
        return _unavailable(reasons=_validation_reasons(error, prefix="selected_identity_invalid"))

    if not isinstance(saved_collection, (dict, ResearchEvidenceCollectionV1)):
        return _unavailable(reasons=["source_contract_unavailable"], selected=selected)
    if isinstance(saved_collection, dict):
        version = saved_collection.get("schema_version")
        if version is None:
            return _unavailable(reasons=["schema_version_missing"], selected=selected)
        if version != "research_evidence.v1":
            return _unavailable(reasons=[f"unsupported_schema_version:{version}"], selected=selected)

    try:
        collection = ResearchEvidenceCollectionV1.model_validate(saved_collection)
    except ValidationError as error:
        return _unavailable(
            reasons=_validation_reasons(error, prefix="collection_invalid"),
            selected=selected,
        )

    mismatches = _binding_mismatches(collection.binding, selected)
    if mismatches:
        return ResearchEvidenceProjectionV1(
            status="mismatched",
            binding_status="mismatched",
            selected_identity=selected,
            reason_codes=mismatches,
        ).model_dump(mode="json")

    parsed_evaluation_at, evaluation_reasons = _parse_evaluation_at(evaluation_at)
    evidence_by_id = {item.evidence_id: item for item in collection.evidence}
    conclusions = [
        _project_conclusion(
            conclusion,
            collection=collection,
            evidence_by_id=evidence_by_id,
            evaluation_at=parsed_evaluation_at,
            evaluation_reasons=evaluation_reasons,
        )
        for conclusion in collection.conclusions
    ]
    reasons = [] if collection.status == "current" else [f"collection_{collection.status}"]
    return ResearchEvidenceProjectionV1(
        status="available",
        binding_status="matched",
        selected_identity=selected,
        evaluation_at=parsed_evaluation_at,
        collection_status=collection.status,
        reason_codes=reasons,
        evidence=collection.evidence,
        conclusions=conclusions,
    ).model_dump(mode="json")
