"""Resolve legacy report IDs and read archived final and CME report families."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.schemas.common import (
    ArtifactType,
    DataStatus,
    ReportLifecycleStatus,
    WarningItem,
)
from apps.api.schemas.report import ReportArtifact as ReportArtifactSchema
from apps.api.schemas.report import ReportDetail
from apps.api.services import _storage
from apps.api.services._storage import _iso
from apps.api.services._trace_refs import parse_source_refs
from apps.api.services.report_reading.artifacts import (
    _artifact_schema,
    _artifact_schemas_from_paths,
    _find_run_dir,
    _load_structured_payload,
    _missing_files,
    _strip_report_type_prefix,
)
from apps.api.services.report_reading.authority import (
    _legacy_report_candidate_ids,
    _safe_final_report_path,
    _structured_report_path,
)
from apps.api.services.report_reading.common import _normalize_snapshot_ids
from apps.api.services.report_reading.legacy_jin10 import _legacy_jin10_report_detail
from apps.api.services.report_reading.legacy_macro import (
    _legacy_macro_event_followup_detail,
    _legacy_macro_report_detail,
    _legacy_weekly_context_revision_detail,
)
from database.models.analysis import FinalAnalysisResult


def _build_legacy_report_detail(db: Session, report_id: str) -> ReportDetail | None:
    if report_id.startswith("cme-archive:"):
        return _legacy_cme_visual_detail(report_id)
    try:
        legacy_final = _find_legacy_final_report(db, report_id)
    except SQLAlchemyError:
        legacy_final = None
    if legacy_final is not None:
        return _legacy_final_report_detail(legacy_final)

    legacy_fs_final = _legacy_final_report_detail_from_filesystem(report_id)
    if legacy_fs_final is not None:
        return legacy_fs_final

    legacy_macro = _legacy_macro_report_detail(report_id)
    if legacy_macro is not None:
        return legacy_macro

    legacy_macro_followup = _legacy_macro_event_followup_detail(report_id)
    if legacy_macro_followup is not None:
        return legacy_macro_followup

    legacy_weekly_revision = _legacy_weekly_context_revision_detail(report_id)
    if legacy_weekly_revision is not None:
        return legacy_weekly_revision

    legacy_jin10 = _legacy_jin10_report_detail(report_id)
    if legacy_jin10 is not None:
        return legacy_jin10

    return _legacy_cme_visual_detail(report_id)


def _legacy_final_report_detail(row: FinalAnalysisResult) -> ReportDetail | None:
    artifacts: list[ReportArtifactSchema] = []
    if row.final_report_path:
        artifacts.append(
            _artifact_schema(
                artifact_id=f"{row.run_id}:final_report",
                artifact_type=ArtifactType.analysis_md,
                file_path=row.final_report_path,
                generated_at=row.updated_at or row.created_at,
                sha256=row.final_report_sha256,
                report_id=row.run_id,
                is_primary=True,
                content_type="text/markdown",
            )
        )
    structured_path = _structured_report_path(row.final_report_path)
    if structured_path:
        artifacts.append(
            _artifact_schema(
                artifact_id=f"{row.run_id}:structured_report",
                artifact_type=ArtifactType.structured_json,
                file_path=structured_path,
                generated_at=row.updated_at or row.created_at,
                report_id=row.run_id,
                content_type="application/json",
            )
        )
    if row.run_summary_path:
        artifacts.append(
            _artifact_schema(
                artifact_id=f"{row.run_id}:run_summary",
                artifact_type=ArtifactType.structured_json,
                file_path=row.run_summary_path,
                generated_at=row.updated_at or row.created_at,
                report_id=row.run_id,
                content_type="application/json",
            )
        )
    if not artifacts:
        return None

    return ReportDetail(
        run_id=row.run_id,
        snapshot_id=row.snapshot_id,
        data_status=DataStatus.partial,
        source_refs=parse_source_refs(row.source_refs),
        artifact_refs=artifacts,
        warnings=[
            WarningItem(
                code="legacy-report-adapter",
                message="Legacy FinalAnalysisResult adapted without full Phase 4 standard artifacts",
            )
        ],
        report_id=row.run_id,
        family="final_report",
        title=f"{row.asset or 'Unknown'} final report",
        asset=row.asset,
        trade_date=_iso(row.trade_date),
        lifecycle_status=ReportLifecycleStatus.generated,
        generated_at=row.updated_at or row.created_at,
        artifacts=artifacts,
        input_snapshot_ids=_normalize_snapshot_ids(row.input_snapshot_ids),
        structured_payload=_load_structured_payload(artifacts),
    )


def _legacy_final_report_detail_from_filesystem(report_id: str) -> ReportDetail | None:
    run_id = _strip_report_type_prefix(report_id, "final_report")
    if Path(run_id).name != run_id or run_id in {".", ".."}:
        return None
    base = _find_run_dir(_storage.report_storage_root() / "outputs" / "final_report" / "XAUUSD", run_id)
    if base is None:
        return None
    trade_date, run_dir = base
    if _safe_final_report_path(run_dir / "final_report.md") is None:
        return None
    artifacts = _artifact_schemas_from_paths(
        report_id=report_id,
        generated_at=None,
        path_specs=[
            (ArtifactType.analysis_md, run_dir / "final_report.md", True, "text/markdown"),
            (ArtifactType.structured_json, run_dir / "structured_report.json", False, "application/json"),
        ],
    )
    if not artifacts:
        return None
    return ReportDetail(
        run_id=run_id,
        snapshot_id=None,
        data_status=DataStatus.partial if _missing_files(artifacts) else DataStatus.live,
        artifact_refs=artifacts,
        warnings=[],
        report_id=report_id,
        family="final_report_markdown",
        title="XAUUSD 综合报告",
        asset="XAUUSD",
        trade_date=trade_date,
        lifecycle_status=ReportLifecycleStatus.generated,
        artifacts=artifacts,
        structured_payload=_load_structured_payload(artifacts),
    )


def _legacy_cme_visual_detail(report_id: str) -> ReportDetail | None:
    run_id = _strip_report_type_prefix(report_id, "cme-archive")
    base = _find_run_dir(_storage.report_storage_root() / "outputs" / "cme", run_id)
    if base is None:
        return None
    trade_date, run_dir = base
    artifacts = _artifact_schemas_from_paths(
        report_id=report_id,
        generated_at=None,
        path_specs=[
            (ArtifactType.analysis_md, run_dir / "options_analysis_agent_report.md", True, "text/markdown"),
            (ArtifactType.analysis_md, run_dir / "options_analysis.md", False, "text/markdown"),
            (ArtifactType.visual_html, run_dir / "options_visual_report.html", False, "text/html"),
            (ArtifactType.structured_json, run_dir / "options_visual_report.json", False, "application/json"),
            (ArtifactType.structured_json, run_dir / "options_analysis.json", False, "application/json"),
        ],
    )
    if not artifacts:
        return None
    return ReportDetail(
        run_id=run_id,
        snapshot_id=None,
        data_status=DataStatus.partial,
        artifact_refs=artifacts,
        warnings=[
            WarningItem(code="legacy-report-adapter", message="Legacy CME visual report adapted to report detail")
        ],
        report_id=report_id,
        family="cme_options_visual",
        title="CME options visual report",
        trade_date=trade_date,
        lifecycle_status=ReportLifecycleStatus.generated,
        artifacts=artifacts,
        structured_payload=_load_structured_payload(artifacts),
    )


def _find_legacy_final_report(db: Session, report_id: str) -> FinalAnalysisResult | None:
    direct = db.scalar(
        select(FinalAnalysisResult)
        .where(
            or_(
                FinalAnalysisResult.run_id == report_id,
                FinalAnalysisResult.snapshot_id == report_id,
            )
        )
        .order_by(FinalAnalysisResult.trade_date.desc(), FinalAnalysisResult.id.desc())
        .limit(1)
    )
    if direct is not None:
        return direct

    rows = db.scalars(
        select(FinalAnalysisResult).order_by(FinalAnalysisResult.trade_date.desc(), FinalAnalysisResult.id.desc())
    ).all()
    for row in rows:
        if report_id in _legacy_report_candidate_ids(row):
            return row
    return None
