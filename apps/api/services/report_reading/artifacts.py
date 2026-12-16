"""Locate, validate and read report artifacts for registry and archive readers."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

from apps.api.schemas.common import ArtifactType, WarningItem
from apps.api.schemas.report import ReportArtifact as ReportArtifactSchema
from apps.api.services import _storage
from apps.api.services import report_jin10_service as _jin10
from apps.api.services._trace_refs import coerce_artifact_type
from apps.api.services.report_reading.common import _parse_report_timestamp
from apps.output.gold_session_research import PERIOD_FAMILIES
from apps.runtime.storage_paths import project_artifact_path
from database.models.report import ReportArtifact as ReportArtifactModel

_STANDARD_ARTIFACT_TYPES = {
    ArtifactType.source_md,
    ArtifactType.analysis_md,
    ArtifactType.visual_html,
    ArtifactType.structured_json,
}


_FINAL_REPORT_MARKDOWN_ARTIFACT_TYPES = {
    ArtifactType.analysis_md,
    ArtifactType.structured_json,
}


_OBSERVATION_REPORT_MARKDOWN_ARTIFACT_TYPES = {
    ArtifactType.analysis_md,
    ArtifactType.structured_json,
}


_OBSERVATION_STRATEGY_CARD_ARTIFACT_TYPES = {
    ArtifactType.structured_json,
}


def _page_report_artifact_allowed(artifact: ReportArtifactSchema | None) -> bool:
    if artifact is None:
        return False
    raw_path = Path(artifact.file_path)
    leaf = raw_path.name.lower()
    if leaf.startswith("raw") or "raw_article" in leaf or raw_path.suffix.lower() in {
        ".pdf",
        ".csv",
        ".xlsx",
        ".xls",
        ".zip",
        ".parquet",
    }:
        return False
    resolved = _resolve_report_path(raw_path)
    return resolved is not None and _is_page_report_path(resolved)


def _is_page_report_path(resolved: Path) -> bool:
    root = _storage.report_storage_root()
    return any(resolved.is_relative_to(root / layer) for layer in ("outputs", "features", "analysis", "reports"))


def _build_artifact_payload(artifact: ReportArtifactSchema | None, *, report_id: str) -> dict[str, Any] | None:
    if not _page_report_artifact_allowed(artifact):
        return None
    assert artifact is not None
    path = _resolve_report_path(artifact.file_path)
    if path is None or not path.exists():
        return None
    try:
        if artifact.artifact_type == ArtifactType.structured_json:
            raw = path.read_bytes()
            if artifact.sha256 and sha256(raw).hexdigest() != artifact.sha256:
                return None
            content = json.loads(raw.decode("utf-8"))
        else:
            content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    payload = {
        "report_id": report_id,
        "artifact_id": artifact.artifact_id,
        "artifact_type": artifact.artifact_type.value,
        "content_type": artifact.content_type,
        "path": artifact.file_path,
        "content": content,
    }
    if artifact.artifact_type in {ArtifactType.source_md, ArtifactType.analysis_md}:
        payload["asset_base_url"] = f"/api/reports/{report_id}/asset/{artifact.artifact_type.value}/"
    return payload


def _artifact_schemas_from_paths(
    *,
    report_id: str,
    generated_at,
    path_specs: list[tuple[ArtifactType, Path, bool, str]],
) -> list[ReportArtifactSchema]:
    artifacts: list[ReportArtifactSchema] = []
    seen: set[tuple[str, str]] = set()
    for artifact_type, path, is_primary, content_type in path_specs:
        resolved = _resolve_report_path(path)
        if resolved is None or not resolved.exists():
            continue
        try:
            rel = str(resolved.relative_to(_storage._PROJECT_ROOT))
        except ValueError:
            rel = str(resolved)
        key = (artifact_type.value, rel)
        if key in seen:
            continue
        seen.add(key)
        artifacts.append(
            _artifact_schema(
                artifact_id=f"{report_id}:{path.name}",
                artifact_type=artifact_type,
                file_path=rel,
                generated_at=generated_at,
                report_id=report_id,
                is_primary=is_primary,
                content_type=content_type,
            )
        )
    return artifacts


def _pick_report_artifact(
    artifacts: list[ReportArtifactSchema], artifact_type: ArtifactType
) -> ReportArtifactSchema | None:
    for artifact in sorted(artifacts, key=lambda item: not item.is_primary):
        if artifact.artifact_type == artifact_type:
            return artifact
    return None


def _pick_legacy_analysis_artifact(artifacts: list[ReportArtifactSchema]) -> ReportArtifactSchema | None:
    for artifact in artifacts:
        if artifact.artifact_type != ArtifactType.analysis_md:
            continue
        if artifact.file_path.endswith("final_report.md"):
            return artifact
    return _pick_report_artifact(artifacts, ArtifactType.analysis_md)


def _to_report_artifact_schema(artifact: ReportArtifactModel) -> ReportArtifactSchema:
    return _artifact_schema(
        artifact_id=artifact.artifact_id,
        artifact_type=coerce_artifact_type(artifact.artifact_type, artifact.file_path),
        file_path=artifact.file_path,
        generated_at=_parse_report_timestamp(artifact.generated_at or artifact.updated_at or artifact.created_at),
        sha256=artifact.sha256,
        report_id=artifact.report_id,
        is_primary=artifact.is_primary,
        content_type=artifact.content_type,
    )


def _artifact_schema(
    *,
    artifact_id: str,
    artifact_type: ArtifactType,
    file_path: str,
    generated_at,
    sha256: str | None = None,
    report_id: str | None = None,
    is_primary: bool = False,
    content_type: str | None = None,
) -> ReportArtifactSchema:
    # Registries may use absolute paths; expose the same validated storage
    # identity to the page projector without rejecting legitimate report bundles.
    path = _resolve_report_path(file_path)
    if path is not None and path.is_relative_to(_storage.report_storage_root()):
        file_path = "storage/" + path.relative_to(_storage.report_storage_root()).as_posix()
    return ReportArtifactSchema(
        artifact_id=artifact_id,
        artifact_type=artifact_type,
        file_path=file_path,
        generated_at=generated_at,
        sha256=sha256,
        report_id=report_id,
        is_primary=is_primary,
        content_type=content_type,
    )


def _missing_standard_artifacts(
    artifacts: list[ReportArtifactSchema], *, family: str | None = None
) -> bool:
    present = {artifact.artifact_type for artifact in artifacts}
    required = {
        "macro_report": _FINAL_REPORT_MARKDOWN_ARTIFACT_TYPES,
        "final_report_markdown": _FINAL_REPORT_MARKDOWN_ARTIFACT_TYPES,
        "gold_macro_daily_markdown": _FINAL_REPORT_MARKDOWN_ARTIFACT_TYPES,
        "gold_session_research_markdown": _FINAL_REPORT_MARKDOWN_ARTIFACT_TYPES,
        **dict.fromkeys(PERIOD_FAMILIES, _FINAL_REPORT_MARKDOWN_ARTIFACT_TYPES),
        "observation_report_markdown": _OBSERVATION_REPORT_MARKDOWN_ARTIFACT_TYPES,
        "observation_strategy_card": _OBSERVATION_STRATEGY_CARD_ARTIFACT_TYPES,
        "market_commentary_markdown": {ArtifactType.source_md, ArtifactType.analysis_md, ArtifactType.structured_json},
        "cme_options_research_markdown": {ArtifactType.analysis_md, ArtifactType.structured_json},
        "market_risk_weekly_markdown": {ArtifactType.analysis_md, ArtifactType.structured_json},
        "cme": {ArtifactType.analysis_md, ArtifactType.visual_html, ArtifactType.structured_json, ArtifactType.feature_json},
    }.get(family, _STANDARD_ARTIFACT_TYPES)
    return not required.issubset(present)


def _missing_files(artifacts: list[ReportArtifactSchema]) -> bool:
    return any(
        (path := _resolve_report_path(artifact.file_path)) is None or not path.exists() for artifact in artifacts
    )


def _missing_file_warnings(artifacts: list[ReportArtifactSchema]) -> list[WarningItem]:
    warnings: list[WarningItem] = []
    for artifact in artifacts:
        path = _resolve_report_path(artifact.file_path)
        if path is not None and path.exists():
            continue
        warnings.append(
            WarningItem(
                code="report-artifact-missing-file",
                message=f"Registered report artifact file is missing: {artifact.file_path}",
                field=artifact.file_path,
            )
        )
    return warnings


def _structured_artifact(
    artifacts: list[ReportArtifactSchema], *, evidence: bool = False,
) -> ReportArtifactSchema | None:
    """Choose a registered document by role, independent of insertion order."""
    documents = [(Path(a.file_path.replace("\\", "/")).name.lower(), a)
                 for a in artifacts if a.artifact_type == ArtifactType.structured_json]
    primary = "evidence.json" if evidence else "report_structured.json"
    for name in (primary, "structured_report.json", "options_analysis.json", "macro_conclusion.json"):
        matches = [doc for filename, doc in documents if filename == name]
        if matches:
            return matches[0] if len(matches) == 1 else None
    if len(documents) == 1 and not documents[0][0].startswith("validation_"):
        return documents[0][1]
    return None


def _load_structured_payload(artifacts: list[ReportArtifactSchema]) -> dict | None:
    artifact = _structured_artifact(artifacts)
    if artifact is None:
        return None
    result = _build_artifact_payload(artifact, report_id=artifact.report_id)
    payload = result["content"] if result else None
    return payload if isinstance(payload, dict) else None


def _find_run_dir(base: Path, report_id: str) -> tuple[str, Path] | None:
    if not base.exists():
        return None
    for date_dir in sorted((item for item in base.iterdir() if item.is_dir()), reverse=True):
        run_dir = date_dir / report_id
        if run_dir.is_dir():
            return date_dir.name, run_dir
    return None


def _strip_report_type_prefix(report_id: str, report_type: str) -> str:
    prefix = f"{report_type}:"
    return report_id[len(prefix) :] if report_id.startswith(prefix) else report_id


def _resolve_report_path(file_path: str | Path) -> Path | None:
    raw_path = Path(file_path)
    if "://" in str(raw_path):
        return None
    try:
        candidate = project_artifact_path(raw_path, project_root=_storage._PROJECT_ROOT)
        resolved = candidate.resolve()
        allowed_roots = [
            _storage.report_storage_root(),
            _jin10._JIN10_EXTERNAL_ROOT.resolve(),
        ]
    except (ValueError, OSError, RuntimeError):
        return None
    return resolved if any(resolved.is_relative_to(root) for root in allowed_roots) else None


def _resolve_report_asset_path(file_path: str | Path, asset_path: str) -> Path | None:
    artifact_path = _resolve_report_path(file_path)
    if artifact_path is None:
        return None
    try:
        if not _is_page_report_path(artifact_path):
            return None
        candidate = (artifact_path.parent / asset_path).resolve()
        parent = artifact_path.parent.resolve()
    except OSError:
        return None
    allowed_suffixes = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js", ".woff", ".woff2", ".ttf"}
    if (
        not candidate.is_relative_to(parent)
        or not candidate.exists()
        or not candidate.is_file()
        or candidate.suffix.lower() not in allowed_suffixes
    ):
        return None
    if candidate.suffix.lower() == ".svg" and candidate.name.startswith("gold-factors-"):
        if candidate.name != f"gold-factors-{sha256(candidate.read_bytes()).hexdigest()}.svg":
            return None
    return candidate
