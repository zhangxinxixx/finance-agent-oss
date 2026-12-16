"""Read archived macro reports, event follow-ups and weekly revisions."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from apps.api.schemas.common import (
    ArtifactType,
    DataStatus,
    ReportLifecycleStatus,
    WarningItem,
)
from apps.api.schemas.report import ReportDetail
from apps.api.services import _storage
from apps.api.services.report_jin10_service import _read_optional_json
from apps.api.services.report_reading.artifacts import (
    _artifact_schemas_from_paths,
    _find_run_dir,
    _load_structured_payload,
    _missing_files,
    _missing_standard_artifacts,
    _strip_report_type_prefix,
)
from apps.api.services.report_reading.common import _report_index_family, _report_index_title
from apps.renderer.contracts import (
    MacroEventFollowupStructuredPayload,
    WeeklyContextRevisionPayload,
)


def _legacy_macro_report_detail(report_id: str) -> ReportDetail | None:
    macro_id = _strip_report_type_prefix(report_id, "macro_report")
    base = _find_run_dir(_storage.report_storage_root() / "outputs" / "macro", macro_id)
    if base is None:
        date_dir = _storage.report_storage_root() / "outputs" / "macro" / macro_id
        if date_dir.is_dir() and _macro_report_md_path(date_dir) is not None:
            base = (macro_id, date_dir)
    if base is None:
        return None
    trade_date, run_dir = base
    report_md = _macro_report_md_path(run_dir)
    if report_md is None:
        return None
    artifacts = _artifact_schemas_from_paths(
        report_id=report_id,
        generated_at=None,
        path_specs=[
            (ArtifactType.analysis_md, report_md, True, "text/markdown"),
            (ArtifactType.structured_json, run_dir / "macro_snapshot.json", False, "application/json"),
            (ArtifactType.structured_json, run_dir / "macro_conclusion.json", False, "application/json"),
        ],
    )
    if not artifacts:
        return None
    return ReportDetail(
        run_id=macro_id if run_dir.name != trade_date else None,
        snapshot_id=None,
        data_status=DataStatus.partial if _missing_files(artifacts) else DataStatus.live,
        artifact_refs=artifacts,
        warnings=[],
        report_id=report_id,
        family="macro_report",
        title=f"XAUUSD 宏观分析报告（{trade_date}）",
        asset="XAUUSD",
        trade_date=trade_date,
        lifecycle_status=ReportLifecycleStatus.generated,
        artifacts=artifacts,
        structured_payload=_load_structured_payload(artifacts),
    )


def _legacy_macro_event_followup_detail(report_id: str) -> ReportDetail | None:
    followup_id = _strip_report_type_prefix(report_id, "macro_event_followup")
    followup_date: str | None = None
    followup_run_id = followup_id
    if ":" in followup_id:
        followup_date, followup_run_id = followup_id.split(":", 1)

    if followup_date:
        run_dir = (
            _storage.report_storage_root() / "outputs" / "macro_event_followup" / "XAUUSD" / followup_date / followup_run_id
        )
        base = (followup_date, run_dir) if run_dir.is_dir() else None
    else:
        base = _find_run_dir(_storage.report_storage_root() / "outputs" / "macro_event_followup" / "XAUUSD", followup_run_id)
    if base is None:
        return None
    trade_date, run_dir = base
    artifacts = _artifact_schemas_from_paths(
        report_id=report_id,
        generated_at=None,
        path_specs=[
            (ArtifactType.source_md, run_dir / "source.md", True, "text/markdown"),
            (ArtifactType.analysis_md, run_dir / "analysis.md", False, "text/markdown"),
            (ArtifactType.structured_json, run_dir / "report_structured.json", False, "application/json"),
        ],
    )
    if not artifacts:
        return None
    payload = _load_macro_event_followup_payload(run_dir)
    return ReportDetail(
        run_id=followup_run_id,
        snapshot_id=None,
        data_status=DataStatus.partial
        if _missing_standard_artifacts(artifacts) or _missing_files(artifacts)
        else DataStatus.live,
        artifact_refs=artifacts,
        warnings=[
            WarningItem(
                code="legacy-report-adapter", message="Legacy macro event follow-up report adapted to report detail"
            )
        ],
        report_id=report_id,
        family=_report_index_family("macro_event_followup"),
        title=_report_index_title("macro_event_followup", trade_date),
        asset="XAUUSD",
        trade_date=trade_date,
        lifecycle_status=ReportLifecycleStatus.generated,
        artifacts=artifacts,
        structured_payload=payload.model_dump(mode="json")
        if payload is not None
        else _load_structured_payload(artifacts),
    )


def _legacy_weekly_context_revision_detail(report_id: str) -> ReportDetail | None:
    revision_id = _strip_report_type_prefix(report_id, "weekly_context_revision")
    revision_date: str | None = None
    revision_run_id = revision_id
    if ":" in revision_id:
        revision_date, revision_run_id = revision_id.split(":", 1)

    if revision_date:
        run_dir = (
            _storage.report_storage_root()
            / "outputs"
            / "weekly_context_revision"
            / "XAUUSD"
            / revision_date
            / revision_run_id
        )
        base = (revision_date, run_dir) if run_dir.is_dir() else None
    else:
        base = _find_run_dir(
            _storage.report_storage_root() / "outputs" / "weekly_context_revision" / "XAUUSD",
            revision_run_id,
        )
    if base is None:
        return None
    trade_date, run_dir = base
    artifacts = _artifact_schemas_from_paths(
        report_id=report_id,
        generated_at=None,
        path_specs=[
            (ArtifactType.source_md, run_dir / "source.md", True, "text/markdown"),
            (ArtifactType.analysis_md, run_dir / "analysis.md", False, "text/markdown"),
            (ArtifactType.structured_json, run_dir / "report_structured.json", False, "application/json"),
        ],
    )
    if not artifacts:
        return None
    payload = _load_weekly_context_revision_payload(run_dir)
    observe_only = payload is None or not payload.publish_allowed
    warnings = [
        WarningItem(
            code="legacy-report-adapter",
            message="Legacy weekly context revision adapted to report detail",
        )
    ]
    if observe_only:
        warnings.append(
            WarningItem(
                code="weekly-revision-observe-only",
                message="Weekly context revision is observe-only and must not replace an accepted baseline report.",
            )
        )
    return ReportDetail(
        run_id=revision_run_id,
        snapshot_id=None,
        data_status=(DataStatus.partial if observe_only or _missing_files(artifacts) else DataStatus.live),
        artifact_refs=artifacts,
        warnings=warnings,
        report_id=report_id,
        family=_report_index_family("weekly_context_revision"),
        title=_report_index_title("weekly_context_revision", trade_date),
        asset="XAUUSD",
        trade_date=trade_date,
        lifecycle_status=ReportLifecycleStatus.generated,
        artifacts=artifacts,
        structured_payload=(
            payload.model_dump(mode="json") if payload is not None else _load_structured_payload(artifacts)
        ),
    )


def _macro_report_md_path(run_dir: Path) -> Path | None:
    full_report = run_dir / "macro_full_report.md"
    if full_report.exists():
        return full_report
    snapshot_report = run_dir / "macro_snapshot.md"
    if snapshot_report.exists():
        return snapshot_report
    return None


def _load_macro_event_followup_payload(run_dir: Path) -> MacroEventFollowupStructuredPayload | None:
    payload = _read_optional_json(run_dir / "report_structured.json")
    if not isinstance(payload, dict):
        return None
    try:
        return MacroEventFollowupStructuredPayload.model_validate(payload)
    except ValidationError:
        return None


def _load_weekly_context_revision_payload(run_dir: Path) -> WeeklyContextRevisionPayload | None:
    payload = _read_optional_json(run_dir / "report_structured.json")
    if not isinstance(payload, dict):
        return None
    try:
        return WeeklyContextRevisionPayload.model_validate(payload)
    except ValidationError:
        return None
