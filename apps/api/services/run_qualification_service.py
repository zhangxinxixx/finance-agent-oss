"""Project qualification using evidence bound to the run and frozen edition."""

from __future__ import annotations

import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.schemas.run_qualification import QualificationDecision, RunQualification
from apps.api.services import _storage
from apps.api.services.report_jin10_service import _read_optional_json
from apps.api.services.report_reading.authority import (
    _final_report_status_valid,
    _final_report_verified_for_read,
    _safe_final_report_path,
)
from apps.api.services.report_storage_service import _safe_model_rows, _safe_path_component
from apps.runtime.output_disposition import is_output_purged
from database.models.report import ReportArtifact, ReportItem
from database.models.task import TaskRun, TaskStatus

_UNSUCCESSFUL_TERMINAL_STATES = {
    TaskStatus.failed, TaskStatus.blocked, TaskStatus.cancelled, TaskStatus.stale,
    TaskStatus.partial_success, TaskStatus.degraded,
}


def qualification_runs(db: Session | None, run_ids: list[str]) -> dict[str, TaskRun]:
    if db is None:
        return {}
    identifiers = []
    for run_id in run_ids:
        try:
            identifiers.append(uuid.UUID(run_id))
        except ValueError:
            continue
    if not identifiers:
        return {}
    rows = _safe_model_rows(db, TaskRun, lambda: db.scalars(
        select(TaskRun).where(TaskRun.id.in_(identifiers))
    ).all())
    return {str(row.id): row for row in rows}


def _stage_gate(
    run_id: str, snapshot_id: str | None, trade_date: str | None,
) -> QualificationDecision:
    gate = None
    if (_safe_path_component(run_id) and _safe_path_component(trade_date)
            and snapshot_id and _storage.report_storage_trusted()):
        path = (
            _storage.report_storage_root() / "analysis" / "gold_mainlines"
            / trade_date / run_id / "quality_gate_result.json"
        )
        payload = _read_optional_json(path)
        if isinstance(payload, dict) and all(payload.get(key) == expected for key, expected in (
            ("run_id", run_id), ("snapshot_id", snapshot_id), ("trade_date", trade_date),
        )):
            gate = payload.get("quality_gate_decision")
    if isinstance(gate, dict) and isinstance(gate.get("publish_allowed"), bool):
        return QualificationDecision(
            status="allowed" if gate["publish_allowed"] else "blocked",
            source="quality_gate_result",
            reason="stage_gate_passed" if gate["publish_allowed"] else "stage_gate_blocked",
        )
    return QualificationDecision(reason="stage_gate_evidence_missing")


def _final_publication(db: Session, run: TaskRun) -> QualificationDecision:
    source = "report_registry"
    run_id = str(run.id)
    registered = _safe_model_rows(db, ReportItem, lambda: db.scalars(
        select(ReportItem).where(ReportItem.report_id.in_((
            f"final_report:{run_id}", f"observation_report:{run_id}",
        )), ReportItem.run_id == run_id, ReportItem.snapshot_id == run.snapshot_id,
            ReportItem.trade_date == run.trade_date)
    ).all())
    final = next((item for item in registered if item.report_id == f"final_report:{run_id}"), None)
    accepted = (
        final is not None
        and final.report_type == "final_report"
        and final.family in {"final_report", "final_report_markdown"}
        and (final.report_metadata or {}).get("publish_allowed") is True
    )
    withheld = any(
        (item.report_metadata or {}).get("publish_allowed") is False or is_output_purged(item)
        for item in registered
    )
    if withheld:
        return QualificationDecision(
            status="blocked", source=source,
            reason="conflicting_report_publications" if accepted else "publication_withheld",
        )
    if not accepted:
        return QualificationDecision(reason="final_publication_evidence_missing")
    if _final_report_status_valid(final):
        artifacts = _safe_model_rows(db, ReportArtifact, lambda: db.scalars(select(ReportArtifact).where(
            ReportArtifact.report_id == final.report_id,
            ReportArtifact.is_primary.is_(True),
            ReportArtifact.artifact_type == "analysis_md",
        )).all())
        for artifact in artifacts:
            if not is_output_purged(artifact) and _safe_final_report_path(artifact.file_path) is not None and (
                _final_report_verified_for_read(
                    db, run_id=run_id, snapshot_id=run.snapshot_id, path=artifact.file_path, digest=artifact.sha256,
                )
            ):
                return QualificationDecision(status="allowed", source=source, reason="verified_final_report")
    return QualificationDecision(status="blocked", source=source, reason="final_report_verification_failed")


def build_run_qualification(
    db: Session | None,
    *,
    run_id: str,
    snapshot_id: str | None,
    trade_date: str | None,
    run: TaskRun | None,
    publication_withheld: bool = False,
) -> RunQualification:
    same_run = run is not None and str(run.id) == run_id and run.trade_date == trade_date
    matches = same_run and run.snapshot_id == snapshot_id
    # A legacy archive may omit its snapshot ID while carrying the exact run
    # and date. Show that run's stage evidence without repairing the archive's
    # missing lineage or attributing final publication to it.
    stage_snapshot_id = run.snapshot_id if same_run and snapshot_id is None else snapshot_id
    stage = _stage_gate(run_id, stage_snapshot_id, trade_date)
    publication = QualificationDecision(reason="final_publication_evidence_missing")
    simulation = QualificationDecision(reason="simulation_authority_missing")
    run_status = run.status.value if run else "unknown"
    if run is not None and run.status in _UNSUCCESSFUL_TERMINAL_STATES:
        publication = QualificationDecision(status="blocked", source="task_run", reason="run_not_successful")
        simulation = QualificationDecision(status="blocked", source="task_run", reason="run_not_successful")
    elif publication_withheld:
        publication = QualificationDecision(status="blocked", source="report_detail", reason="publication_withheld")
    elif matches and snapshot_id and run.status == TaskStatus.success and db is not None:
        publication = _final_publication(db, run)
    return RunQualification(
        run_status=run_status, stage_gate=stage, final_publication=publication, simulation=simulation,
    )
