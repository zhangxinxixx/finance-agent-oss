"""Publication, purge and execution checks shared by report index and detail."""

from __future__ import annotations

import json
import uuid
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Any, Iterable, NamedTuple

from sqlalchemy import or_, select
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.schemas.common import (
    ArtifactType,
    DataStatus,
    ReportLifecycleStatus,
    ReviewStatus,
    WarningItem,
)
from apps.api.schemas.report import ReportDetail
from apps.api.services import _storage
from apps.api.services.report_jin10_service import _read_optional_json
from apps.api.services.report_reading.artifacts import _resolve_report_path
from apps.api.services.report_reading.common import _merge_warning_items
from apps.runtime.output_disposition import OUTPUT_CLEANUP_KEY, is_output_purged
from apps.runtime.storage_paths import project_artifact_path
from database.models.analysis import AgentOutput, AnalysisSnapshot, FinalAnalysisResult
from database.models.report import ReportArtifact as ReportArtifactModel
from database.models.report import ReportItem
from database.models.task import TaskRun
from database.models.task import TaskStatus as TaskRunStatus


def _is_report_read_purged(db: Session, report_id: str) -> bool:
    """Check all persisted report aliases before any legacy filesystem fallback."""
    aliases = {str(report_id)}
    for prefix in ("final_report:", "strategy_card:"):
        if str(report_id).startswith(prefix):
            aliases.add(str(report_id)[len(prefix) :])
    try:
        report_rows = list(
            db.scalars(
                select(ReportItem).where(
                    or_(
                        ReportItem.report_id.in_(aliases),
                        ReportItem.run_id.in_(aliases),
                        ReportItem.snapshot_id.in_(aliases),
                    )
                )
            )
        )
        if any(
            is_output_purged(row)
            or str(row.lifecycle_status or "").lower() == "purged"
            for row in report_rows
        ):
            return True
        if any(is_output_purged(artifact) for row in report_rows for artifact in (row.artifacts or [])):
            return True

        all_report_rows = db.scalars(select(ReportItem)).all()
        for row in all_report_rows:
            row_purged = (
                is_output_purged(row)
                or str(row.lifecycle_status or "").lower() == "purged"
            )
            purged_artifacts = [artifact for artifact in (row.artifacts or []) if is_output_purged(artifact)]
            if not row_purged and not purged_artifacts:
                continue
            identities = {str(row.report_id), str(row.run_id or ""), str(row.snapshot_id or "")}
            identities.update(
                candidate
                for artifact in (row.artifacts or []) if row_purged or artifact in purged_artifacts
                for candidate in _path_candidate_ids(artifact.file_path)
            )
            if str(report_id) in identities:
                return True

        final_rows = list(
            db.execute(
                select(
                    FinalAnalysisResult.run_id,
                    FinalAnalysisResult.snapshot_id,
                    FinalAnalysisResult.payload[OUTPUT_CLEANUP_KEY].label("output_cleanup"),
                ).where(
                    or_(
                        FinalAnalysisResult.run_id.in_(aliases),
                        FinalAnalysisResult.snapshot_id.in_(aliases),
                    )
                )
            ).mappings()
        )
        if any(is_output_purged(row) for row in final_rows):
            return True

        # Legacy detail URLs also use a file path, basename, or parent run
        # directory as the report id.  Resolve those aliases before allowing
        # the filesystem adapter to open a residual tombstoned file.
        all_final_rows = db.execute(
            select(
                FinalAnalysisResult.run_id,
                FinalAnalysisResult.snapshot_id,
                FinalAnalysisResult.final_report_path,
                FinalAnalysisResult.run_summary_path,
                FinalAnalysisResult.payload[OUTPUT_CLEANUP_KEY].label("output_cleanup"),
            )
        ).mappings()
        return any(
            is_output_purged(row) and str(report_id) in _legacy_report_candidate_ids(row)
            for row in all_final_rows
        )
    except SQLAlchemyError:
        return False


def _historical_final_report_fields() -> dict[str, Any]:
    return {
        "output_mode": "historical",
        "authority": "historical_only",
        "publish_allowed": False,
        "data_status": "partial",
        "lifecycle_status": "needs_review",
        "review_status": "needs_review",
    }


def _safe_final_report_path(file_path: str | Path) -> Path | None:
    """Final reports may only read regular files within this storage root."""
    try:
        path = Path(file_path)
        path = project_artifact_path(path, project_root=_storage._PROJECT_ROOT).resolve(strict=True)
        if path.is_relative_to(_storage.report_storage_root()) and path.is_file():
            if not {"observation_report", "observation_strategy_card"}.intersection(path.parts):
                return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _final_report_verified_for_read(db: Session, **kwargs: Any) -> bool:
    try:
        return _verified_final_report(db, **kwargs)
    except SQLAlchemyError:
        # Missing tables/old schemas remove formal eligibility, never readability.
        return False


def _verified_final_report(db, *, run_id, snapshot_id, path, digest):
    """Existing files alone do not establish completed, sourced research."""
    try:
        run = db.get(TaskRun, uuid.UUID(str(run_id)))
        if run is None or run.status != TaskRunStatus.success or run.snapshot_id != snapshot_id:
            return False
        registered = db.scalar(
            select(ReportItem)
            .where(
                ReportItem.run_id == run_id,
                ReportItem.snapshot_id == snapshot_id,
                or_(ReportItem.report_type == "final_report", ReportItem.family == "final_report_markdown"),
            )
            .order_by(ReportItem.updated_at.desc())
            .limit(1)
        )
        if registered is not None and not _final_report_status_valid(registered):
            return False
        snapshot = db.scalar(
            select(AnalysisSnapshot).where(
                AnalysisSnapshot.run_id == run_id,
                AnalysisSnapshot.snapshot_id == snapshot_id,
            )
        )
        if snapshot is None or snapshot.status != "success":
            return False
        root = _storage.report_storage_root()
        path = Path(path)
        path = project_artifact_path(path, project_root=_storage._PROJECT_ROOT).resolve(strict=True)
        if not path.is_relative_to(root) or not digest or sha256(path.read_bytes()).hexdigest() != digest:
            return False
        from apps.api.services.dashboard_research_service import _read_registered_json

        payload = _read_registered_json(snapshot.artifact_path, _storage._PROJECT_ROOT)
        if payload != snapshot.payload or sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest() != snapshot.payload_sha256:
            return False
        if payload.get("run_id") != run_id or payload.get("snapshot_id") != snapshot_id:
            return False
        from apps.analysis.snapshots.input_validation import research_enabled, research_report_rejection_reasons

        if research_enabled(payload):
            coordinator = db.scalar(
                select(AgentOutput).where(
                    AgentOutput.run_id == run_id,
                    AgentOutput.snapshot_id == snapshot_id,
                    AgentOutput.agent_name == "coordinator_agent",
                )
            )
            return not research_report_rejection_reasons(payload, coordinator.payload if coordinator else None, stop_on_failure=True)
        return True
    except (ValueError, TypeError, OSError, KeyError):
        return False


def _final_report_status_valid(item):
    return item.data_status in {"live", "available"} and item.lifecycle_status in {
        "generated",
        "snapshot_bound",
        "published",
        "exported",
    }


def _enforce_final_report_read_authority(db: Session, detail: ReportDetail) -> ReportDetail:
    if detail.family not in {"final_report", "final_report_markdown"}:
        return detail
    verified = any(
        artifact.artifact_type == ArtifactType.analysis_md
        and _safe_final_report_path(artifact.file_path) is not None
        and _final_report_verified_for_read(
            db, run_id=detail.run_id, snapshot_id=detail.snapshot_id,
            path=artifact.file_path, digest=artifact.sha256,
        )
        for artifact in detail.artifacts
    )
    if verified:
        return detail
    return detail.model_copy(update={
        "data_status": DataStatus.partial,
        "authority": "historical_only",
        "output_mode": "historical",
        "publish_allowed": False,
        "lifecycle_status": ReportLifecycleStatus.needs_review,
        "review_status": ReviewStatus.pending,
        "warnings": _merge_warning_items(detail.warnings, [WarningItem(
            code="historical-final-report-unverified",
            message="历史综合报告仅供回看，未通过当前研究完整性与来源校验，不能作为当前正式结论或交易依据。",
        )]),
    })


def _non_authoritative_premarket_run_ids(db: Session, run_ids: Iterable[str | None]) -> set[str]:
    parsed_ids: dict[uuid.UUID, str] = {}
    for run_id in run_ids:
        if not run_id:
            continue
        try:
            parsed_ids[uuid.UUID(str(run_id))] = str(run_id)
        except ValueError:
            continue
    if not parsed_ids:
        return set()

    try:
        rows = db.scalars(select(TaskRun).where(TaskRun.id.in_(parsed_ids))).all()
    except (OperationalError, ProgrammingError):
        return set()
    return {str(row.id) for row in rows if row.name == "premarket" and row.status != TaskRunStatus.success}


def _load_non_authoritative_premarket_run_ids(run_ids: Iterable[str | None]) -> set[str]:
    db = _storage._try_db_session()
    if db is None:
        return set()
    try:
        return _non_authoritative_premarket_run_ids(db, run_ids)
    finally:
        db.close()


def _enforce_task_run_report_authority(db: Session, detail: ReportDetail) -> ReportDetail:
    if detail.family != "macro_report":
        return detail
    task_blocked = detail.run_id in _non_authoritative_premarket_run_ids(db, [detail.run_id])
    publish_allowed = _gold_publish_allowed(detail.trade_date, detail.run_id)
    quality_blocked = publish_allowed is False
    lineage_blocked = publish_allowed is True and (
        detail.snapshot_id != f"XAUUSD:{detail.trade_date}:{detail.run_id}" or not detail.source_refs or not detail.input_snapshot_ids
    )

    if not task_blocked and not quality_blocked and not lineage_blocked:
        return detail
    if task_blocked:
        code = "upstream-task-not-successful"
        message = "The premarket task did not complete successfully; this intermediate report is not authoritative."
    elif quality_blocked:
        code = "quality-gate-blocked"
        message = "The Gold analysis QualityGate blocked publication; this intermediate report is not authoritative."
    else:
        code = "macro-lineage-unavailable"
        message = (
            "The accepted macro report lacks a validated canonical snapshot or source lineage; it is not authoritative."
        )
    return detail.model_copy(
        update={
            "data_status": DataStatus.unavailable,
            "lifecycle_status": ReportLifecycleStatus.needs_review,
            "warnings": _merge_warning_items(
                detail.warnings,
                [
                    WarningItem(
                        code=code,
                        message=message,
                    )
                ],
            ),
        }
    )


def _gold_publish_allowed(trade_date: str | None, run_id: str | None) -> bool | None:
    if not trade_date or not run_id:
        return None
    payload = _read_optional_json(
        _storage.report_storage_root() / "analysis" / "gold_mainlines" / trade_date / run_id / "quality_gate_result.json"
    )
    value = payload.get("publish_allowed") if isinstance(payload, dict) else None
    return value if isinstance(value, bool) else None


def _legacy_report_candidate_ids(row: FinalAnalysisResult) -> set[str]:
    ids = {row.run_id}
    if row.snapshot_id:
        ids.add(row.snapshot_id)
    for file_path in (row.final_report_path, _structured_report_path(row.final_report_path), row.run_summary_path):
        if not file_path:
            continue
        ids.update(_path_candidate_ids(file_path))
    return ids


def _path_candidate_ids(raw_path: str) -> set[str]:
    path = Path(raw_path)
    ids = {raw_path, path.name, path.stem}
    if path.parent.name:
        ids.add(path.parent.name)
    return ids


def _structured_report_path(final_report_path: str | None) -> str | None:
    if not final_report_path:
        return None
    return str(Path(final_report_path).with_name("structured_report.json"))


class _MacroDailyBinding(NamedTuple):
    snapshot_id: str
    run_id: str
    asset: str
    trade_date: str
    input_sha256: str
    analysis_cutoff: str
    audit_id: str | None
    reviewed_schedule: str | None


# The verifier is a pure function of these three files. Keep only its small
# identity projection. Registry state and on-disk hashes are read on every call.
_bundle_proofs: dict[tuple[str, str, str], _MacroDailyBinding] = {}
_bundle_proofs_lock = Lock()


def _verified_macro_daily_binding(item: ReportItem, artifacts: list[ReportArtifactModel]) -> _MacroDailyBinding | None:
    """Read only the registered candidate and verify every byte before exposure."""
    from hashlib import sha256

    from apps.output.final_report import verify_gold_macro_daily_bytes

    try:
        paths = [_resolve_report_path(a.file_path) for a in artifacts]
        if (len(paths) != 3 or any(p is None or not p.is_file() for p in paths)
                or {p.name for p in paths} != {'final_report.md', 'audit_report.md', 'structured_report.json'}
                or len({p.parent for p in paths}) != 1):
            return None
        files = {p.name: p.read_bytes() for p in paths}
        hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
        if any(a.sha256 != hashes[p.name] for a, p in zip(artifacts, paths)):
            return None
        metadata = item.report_metadata or {}
        if hashes != metadata.get("artifact_sha256"):
            return None
        key = (hashes["structured_report.json"], hashes["final_report.md"], hashes["audit_report.md"])
        with _bundle_proofs_lock:
            proof = _bundle_proofs.get(key)
        if proof is None:
            payload = verify_gold_macro_daily_bytes(files)
            proof = _MacroDailyBinding(payload["snapshot_id"], payload["run_id"], payload["asset"],
                                      payload["trade_date"], payload["input_sha256"], payload["analysis_cutoff"],
                                      payload["coordinator"].get("llm_audit_id"),
                                      payload.get("delivery_mode") if payload.get("delivery_mode") in {"scheduled_morning", "scheduled_noon"}
                                      and payload.get("generation_status") == "success"
                                      and payload.get("review_status") == "pass"
                                      and payload.get("quality_eligible") is True else None)
            with _bundle_proofs_lock:
                if len(_bundle_proofs) >= 64 and key not in _bundle_proofs:
                    del _bundle_proofs[next(iter(_bundle_proofs))]
                _bundle_proofs[key] = proof
        if (proof.snapshot_id == item.snapshot_id and proof.run_id == item.run_id and proof.asset == item.asset
                and proof.trade_date == item.trade_date.isoformat()
                and proof.input_sha256 == metadata.get("input_sha256")
                and proof.analysis_cutoff == metadata.get("analysis_cutoff")):
            return proof
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _macro_daily_bundle_readable(item: ReportItem, artifacts: list[ReportArtifactModel]) -> bool:
    return _verified_macro_daily_binding(item, artifacts) is not None
