"""Read-only evidence for run-scoped research and simulation eligibility."""

from typing import Literal

from .common import SchemaModel


class QualificationDecision(SchemaModel):
    status: Literal["allowed", "blocked", "unknown"] = "unknown"
    source: str | None = None
    reason: str


class RunQualification(SchemaModel):
    run_status: str = "unknown"
    stage_gate: QualificationDecision
    final_publication: QualificationDecision
    simulation: QualificationDecision
