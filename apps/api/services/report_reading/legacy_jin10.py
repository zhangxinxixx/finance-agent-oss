"""Project archived Jin10 daily and weekly report bundles."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from apps.api.schemas.common import (
    ArtifactType,
    DataStatus,
    ReportLifecycleStatus,
    ReviewStatus,
    WarningItem,
)
from apps.api.schemas.report import ReportDetail
from apps.api.services import _storage
from apps.api.services._trace_refs import dedupe_source_refs, parse_source_refs
from apps.api.services.report_jin10_service import (
    _jin10_quality_blocks_content,
    _jin10_report_status,
    _normalize_jin10_quality_audit,
    _read_optional_json,
)
from apps.api.services.report_reading.artifacts import (
    _artifact_schemas_from_paths,
    _find_run_dir,
    _missing_files,
    _missing_standard_artifacts,
)
from apps.api.services.report_reading.common import _report_index_title


def _legacy_jin10_report_detail(report_id: str) -> ReportDetail | None:
    base = _find_run_dir(_storage.report_storage_root() / "outputs" / "jin10", report_id)
    if base is None:
        return None
    trade_date, run_dir = base
    artifacts = _artifact_schemas_from_paths(
        report_id=report_id,
        generated_at=None,
        path_specs=[
            (ArtifactType.analysis_md, run_dir / "agent_analysis_report.md", False, "text/markdown"),
            (ArtifactType.visual_html, run_dir / "daily_analysis.html", False, "text/html"),
            (ArtifactType.structured_json, run_dir / "agent_analysis_report.json", False, "application/json"),
            (ArtifactType.structured_json, run_dir / "daily_analysis.json", False, "application/json"),
        ],
    )
    if not artifacts:
        return None
    agent_payload = _read_optional_json(run_dir / "agent_analysis_report.json") or {}
    daily_payload = _read_optional_json(run_dir / "daily_analysis.json") or {}
    family = str(daily_payload.get("family") or "").strip() or "jin10_daily_visual"
    if family in {
        "jin10_positioning_report",
        "jin10_technical_levels_report",
        "jin10_oil_report",
        "jin10_fx_report",
        "jin10_market_observation_report",
    }:
        resolved_family = family
        resolved_title = (
            str(agent_payload.get("title") or daily_payload.get("title") or "").strip()
            or _report_index_title(family, trade_date)
        )
    elif family == "jin10_weekly_visual" or str(daily_payload.get("report_type") or "").lower() == "weekly":
        resolved_family = "jin10_weekly_visual"
        resolved_title = (
            str(agent_payload.get("title") or daily_payload.get("title") or "").strip()
            or "Jin10 weekly report"
        )
    else:
        resolved_family = "jin10_daily_visual"
        resolved_title = (
            str(agent_payload.get("title") or daily_payload.get("title") or "").strip()
            or "Jin10 daily report"
        )
    structured_payload = _build_legacy_jin10_structured_payload(run_dir, agent_payload, daily_payload)
    resolved_title = str((structured_payload or {}).get("title") or resolved_title)
    quality_audit = _normalize_jin10_quality_audit(structured_payload, agent_payload, daily_payload)
    quality_needs_review = quality_audit is None or _jin10_report_status(quality_audit) != "ready"
    quality_blocks_content = _jin10_quality_blocks_content(quality_audit)
    warnings = [WarningItem(code="legacy-report-adapter", message="Legacy Jin10 bundle adapted to report detail")]
    if quality_needs_review:
        reason_codes = ", ".join((quality_audit or {}).get("reason_codes") or []) or "quality_audit_failed"
        warnings.append(
            WarningItem(
                code="jin10-quality-gate-blocked" if quality_blocks_content else "jin10-quality-audit-needs-review",
                message=(
                    "Jin10 报告未提取到足够正文或图表证据，降级分析稿已停止展示"
                    if quality_blocks_content
                    else "Jin10 报告未通过质量审计，需要人工复核"
                ),
                field="structured_payload.quality_audit",
                hint=f"quality reason codes: {reason_codes}",
            )
        )

    trace = (structured_payload or {}).get("_generation_trace") or {}
    chart_review = (trace.get("quality_audit") or {}).get("semantic_review_status") == "needs_review"
    asset_review = (trace.get("asset_audit") or {}).get("status") in {"missing_assets", "needs_review"}
    if chart_review:
        warnings.append(WarningItem(code="jin10-chart-text-needs-review", message="图表文字校验需要复核"))
    if asset_review:
        warnings.append(WarningItem(code="jin10-chart-assets-needs-review", message="图表资源校验需要复核"))
    needs_review = quality_needs_review or chart_review or asset_review

    return ReportDetail(
        run_id=report_id,
        snapshot_id=None,
        data_status=(
            DataStatus.unavailable
            if quality_blocks_content
            else DataStatus.partial
            if needs_review or _missing_standard_artifacts(artifacts) or _missing_files(artifacts)
            else DataStatus.live
        ),
        artifact_refs=artifacts,
        warnings=warnings,
        report_id=report_id,
        family=resolved_family,
        title=resolved_title,
        trade_date=trade_date,
        lifecycle_status=ReportLifecycleStatus.needs_review if needs_review else ReportLifecycleStatus.generated,
        review_status=ReviewStatus.pending if needs_review else ReviewStatus.not_required,
        artifacts=artifacts,
        source_refs=dedupe_source_refs([
            *parse_source_refs(agent_payload.get("source_refs")),
            *parse_source_refs(daily_payload.get("source_refs")),
            *parse_source_refs((structured_payload or {}).get("source_refs")),
        ]),
        structured_payload=structured_payload,
        report_identity=_jin10_report_identity(daily_payload, agent_payload),
    )


def _jin10_report_identity(*payloads: dict[str, Any]) -> dict[str, Any] | None:
    for payload in payloads:
        identity = payload.get("report_identity") if isinstance(payload, dict) else None
        if isinstance(identity, dict) and identity:
            return dict(identity)
    return None


def _build_legacy_jin10_structured_payload(
    run_dir: Path, agent_payload: dict[str, Any], daily_payload: dict[str, Any],
) -> dict[str, Any] | None:
    payload = dict(daily_payload)
    for key in (
        "title",
        "analysis_summary",
        "scenario_paths",
        "trading_implications",
        "quality_audit",
        "source_refs",
        "report_identity",
        "generated_at",
    ):
        if key in agent_payload:
            payload[key] = agent_payload[key]
    if not payload:
        return None
    from apps.api.services.page_jin10_report_service import load_page_jin10_quality

    quality = load_page_jin10_quality(
        project_root=_storage._PROJECT_ROOT, date=run_dir.parent.name, run_id=run_dir.name,
        agent_payload=agent_payload, daily_payload=daily_payload,
    )
    if quality:
        payload["_generation_trace"] = quality.get("trace")
        payload["quality_audit"] = quality.get("quality_audit")
        payload.setdefault("title", quality.get("source_title"))
        payload["source_refs"] = [*(payload.get("source_refs") or []), *(quality.get("source_refs") or [])]
    return payload
