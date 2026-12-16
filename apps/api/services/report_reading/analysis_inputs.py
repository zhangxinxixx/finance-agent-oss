"""Resolve deterministic inputs and agent outputs for one readable report."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.schemas.common import ArtifactType, DataStatus, WarningItem
from apps.api.schemas.report import (
    ReportAnalysisAgentOutput,
    ReportAnalysisInputs,
    ReportDetail,
    ReportDeterministicInput,
)
from apps.api.schemas.source_trace import ArtifactRef, SnapshotRef
from apps.api.services._report_lineage import resolve_report_lineage_context
from apps.api.services._storage import _iso
from apps.api.services._trace_refs import (
    coerce_artifact_type,
    dedupe_artifact_refs,
    dedupe_source_refs,
    parse_source_refs,
)
from apps.api.services.agent_output_service import build_agent_output_summary
from apps.api.services.llm_audit_service import build_report_llm_audit_view
from apps.api.services.report_reading.common import (
    _merge_warning_items,
    _normalize_snapshot_ids,
)
from apps.api.services.report_reading.detail import get_report_detail
from apps.runtime.output_disposition import is_output_purged
from database.models.analysis import AgentOutput, AnalysisSnapshot


def get_report_analysis_inputs(db: Session, report_id: str) -> ReportAnalysisInputs | None:
    detail = get_report_detail(db, report_id)
    if detail is None:
        return None

    lineage = resolve_report_lineage_context(
        db,
        report_id=detail.report_id,
        report_run_id=detail.run_id,
        report_snapshot_id=detail.snapshot_id,
    )
    snapshot = lineage.snapshot
    detail_input_snapshot_ids = _normalize_snapshot_ids(detail.input_snapshot_ids)
    agent_rows, used_run_id_lineage_fallback = _list_report_agent_outputs(db, detail, snapshot=snapshot)
    all_agent_outputs = [_build_report_agent_output(row) for row in agent_rows]
    fact_reviews = [
        item for item in all_agent_outputs if item.registry_id == "fact_review_agent" or item.role == "review_agent"
    ]
    synthesis_outputs = [
        item for item in all_agent_outputs if item.registry_id == "synthesis_agent" or item.role == "synthesis_agent"
    ]
    agent_outputs = [
        item
        for item in all_agent_outputs
        if item.registry_id not in {"fact_review_agent", "synthesis_agent"}
        and item.role not in {"review_agent", "synthesis_agent"}
    ]

    warnings = _merge_warning_items(detail.warnings, lineage.warnings)
    deterministic_inputs: list[ReportDeterministicInput] = []
    if snapshot is not None:
        deterministic_inputs.append(_build_analysis_snapshot_input(snapshot))
        deterministic_inputs.extend(
            _build_input_snapshot_items(db, snapshot.input_snapshot_ids, run_id=snapshot.run_id)
        )
    elif detail_input_snapshot_ids:
        deterministic_inputs.extend(_build_input_snapshot_items(db, detail_input_snapshot_ids, run_id=detail.run_id))
    elif agent_rows:
        deterministic_inputs.extend(_build_agent_fallback_inputs(agent_rows))
        warnings.append(
            WarningItem(
                code="analysis-inputs-agent-fallback",
                message="No analysis snapshot found; deterministic inputs derived from persisted agent inputs",
            )
        )
    else:
        warnings.append(
            WarningItem(
                code="analysis-inputs-unavailable",
                message="No analysis snapshot or persisted agent inputs found for this report",
            )
        )

    if not agent_outputs:
        warnings.append(
            WarningItem(
                code="agent-outputs-unavailable",
                message="No persisted agent_outputs found for this report",
                hint="需重跑对应报告 Agent 才能在报告详情中展示分析输入链。",
            )
        )
    elif used_run_id_lineage_fallback:
        warnings.append(
            WarningItem(
                code="agent-outputs-lineage-fallback",
                message="Some agent outputs were matched by run_id because snapshot-aligned rows were unavailable",
                hint="报告血缘仍可展示，但应优先补齐与报告 snapshot_id 一致的 agent output 行。",
            )
        )

    source_refs = dedupe_source_refs(
        [
            *detail.source_refs,
            *[source for item in deterministic_inputs for source in item.source_refs],
            *[source for item in all_agent_outputs for source in item.source_refs],
        ]
    )
    artifact_refs = dedupe_artifact_refs(
        [
            *detail.artifacts,
            *[artifact for item in deterministic_inputs for artifact in item.artifact_refs],
            *[artifact for item in all_agent_outputs for artifact in item.artifact_refs],
        ]
    )

    data_status = detail.data_status
    if (not deterministic_inputs or not agent_outputs) and data_status == DataStatus.live:
        data_status = DataStatus.partial

    return ReportAnalysisInputs(
        report_id=detail.report_id,
        family=detail.family,
        title=detail.title,
        asset=detail.asset,
        trade_date=detail.trade_date,
        run_id=lineage.resolved_run_id,
        snapshot_id=lineage.resolved_snapshot_id,
        data_status=data_status,
        source_refs=source_refs,
        artifact_refs=artifact_refs,
        warnings=warnings,
        deterministic_inputs=deterministic_inputs,
        agent_outputs=agent_outputs,
        fact_reviews=fact_reviews,
        synthesis_outputs=synthesis_outputs,
    )


def _list_report_agent_outputs(
    db: Session,
    detail: ReportDetail,
    *,
    snapshot: AnalysisSnapshot | None,
) -> tuple[list[AgentOutput], bool]:
    snapshot_id = snapshot.snapshot_id if snapshot is not None else detail.snapshot_id
    if snapshot_id:
        snapshot_rows = list(
            db.scalars(
                select(AgentOutput)
                .where(AgentOutput.snapshot_id == snapshot_id)
                .order_by(AgentOutput.created_at.desc(), AgentOutput.agent_name.asc())
            )
        )
    else:
        snapshot_rows = []
    candidate_run_ids = [value for value in {detail.run_id, detail.report_id} if value]
    latest_by_agent: dict[str, AgentOutput] = {}
    for row in snapshot_rows:
        if row.agent_name not in latest_by_agent:
            latest_by_agent[row.agent_name] = row

    used_run_id_lineage_fallback = False
    if candidate_run_ids and not (detail.family == "macro_report" and str(snapshot_id).startswith("feature:macro:")):
        fallback_rows = list(
            db.scalars(
                select(AgentOutput)
                .where(AgentOutput.run_id.in_(candidate_run_ids))
                .order_by(AgentOutput.created_at.desc(), AgentOutput.agent_name.asc())
            )
        )
        for row in fallback_rows:
            if row.agent_name in latest_by_agent:
                continue
            latest_by_agent[row.agent_name] = row
            if snapshot_id and row.snapshot_id != snapshot_id:
                used_run_id_lineage_fallback = True

    return list(latest_by_agent.values()), used_run_id_lineage_fallback


def _build_report_agent_output(row: AgentOutput) -> ReportAnalysisAgentOutput:
    summary = build_agent_output_summary(row)
    return ReportAnalysisAgentOutput(
        agent_output_id=summary["agent_output_id"],
        registry_id=summary["registry_id"],
        agent_name=summary["agent_name"],
        display_name=summary["display_name"],
        role=summary["role"],
        module=summary["module"],
        version=summary["version"],
        run_id=summary["run_id"],
        snapshot_id=summary["snapshot_id"],
        status=summary["status"],
        bias=summary["bias"],
        confidence=float(summary["confidence"] or 0.0),
        summary=summary["summary"],
        summary_zh=summary["summary_zh"],
        key_findings=[str(item) for item in summary["key_findings"]],
        risk_points=[str(item) for item in summary["risk_points"]],
        watchlist=[str(item) for item in summary["watchlist"]],
        invalid_conditions=[str(item) for item in summary["invalid_conditions"]],
        source_refs=parse_source_refs(summary["source_refs"]),
        artifact_refs=_normalize_agent_artifact_refs(
            summary["artifact_refs"], agent_output_id=summary["agent_output_id"]
        ),
        claims=summary["claims"],
        claim_reviews=summary["claim_reviews"],
        claim_count=int(summary["claim_count"]),
        fact_review_status=summary["fact_review_status"],
        prompt_version=summary["prompt_version"],
        generated_by=summary["generated_by"],
        llm_model=summary["llm_model"],
        llm_audit=build_report_llm_audit_view(row),
        created_at=row.created_at,
    )


def _build_analysis_snapshot_input(snapshot: AnalysisSnapshot) -> ReportDeterministicInput:
    sections = _snapshot_sections(snapshot.payload)
    source_refs = parse_source_refs(snapshot.source_refs)
    snapshot_ref = SnapshotRef(
        snapshot_id=snapshot.snapshot_id,
        snapshot_type="analysis",
        data_date=_iso(snapshot.trade_date),
        run_id=snapshot.run_id,
        data_status=_map_data_status(snapshot.status),
        created_at=snapshot.created_at,
        input_snapshot_ids=_normalize_snapshot_ids(snapshot.input_snapshot_ids),
    )
    artifact_refs = [
        ArtifactRef(
            artifact_id=f"{snapshot.snapshot_id}:snapshot",
            artifact_type=ArtifactType.feature_json,
            file_path=snapshot.artifact_path,
            generated_at=snapshot.created_at,
            sha256=snapshot.payload_sha256,
        )
    ]
    return ReportDeterministicInput(
        input_id=f"analysis:{snapshot.snapshot_id}",
        input_type="analysis_snapshot",
        title="分析快照",
        data_status=_map_data_status(snapshot.status),
        snapshot=snapshot_ref,
        sections=sections,
        source_refs=source_refs,
        artifact_refs=artifact_refs,
        payload={"input_snapshot_ids": snapshot.input_snapshot_ids or {}},
    )


def _build_input_snapshot_items(
    db: Session,
    raw_input_snapshot_ids: Any,
    *,
    run_id: str | None,
) -> list[ReportDeterministicInput]:
    items: list[ReportDeterministicInput] = []
    for snapshot_id in _normalize_snapshot_ids(raw_input_snapshot_ids):
        snapshot = db.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.snapshot_id == snapshot_id))
        if snapshot is not None:
            snapshot_ref = SnapshotRef(
                snapshot_id=snapshot.snapshot_id,
                snapshot_type="analysis",
                data_date=_iso(snapshot.trade_date),
                run_id=snapshot.run_id,
                data_status=_map_data_status(snapshot.status),
                created_at=snapshot.created_at,
                input_snapshot_ids=_normalize_snapshot_ids(snapshot.input_snapshot_ids),
            )
            sections = _snapshot_sections(snapshot.payload)
            source_refs = parse_source_refs(snapshot.source_refs)
            artifact_refs = [
                ArtifactRef(
                    artifact_id=f"{snapshot.snapshot_id}:snapshot",
                    artifact_type=ArtifactType.feature_json,
                    file_path=snapshot.artifact_path,
                    generated_at=snapshot.created_at,
                    sha256=snapshot.payload_sha256,
                )
            ]
            payload = {"input_snapshot_ids": snapshot.input_snapshot_ids or {}}
            data_status = _map_data_status(snapshot.status)
        else:
            snapshot_ref = SnapshotRef(
                snapshot_id=snapshot_id,
                snapshot_type="input",
                run_id=run_id,
                data_status=DataStatus.partial,
            )
            sections = []
            source_refs = []
            artifact_refs = []
            payload = None
            data_status = DataStatus.partial
        items.append(
            ReportDeterministicInput(
                input_id=f"input:{snapshot_id}",
                input_type="input_snapshot",
                title=f"输入快照 {snapshot_id}",
                data_status=data_status,
                snapshot=snapshot_ref,
                sections=sections,
                source_refs=source_refs,
                artifact_refs=artifact_refs,
                payload=payload,
            )
        )
    return items


def _build_agent_fallback_inputs(agent_rows: list[AgentOutput]) -> list[ReportDeterministicInput]:
    items: list[ReportDeterministicInput] = []
    for row in agent_rows:
        if is_output_purged(row):
            continue
        payload = row.payload or {}
        input_payload = payload.get("input_payload")
        if not input_payload and not row.input_snapshot_ids and not row.source_refs:
            continue
        summary = build_agent_output_summary(row)
        items.append(
            ReportDeterministicInput(
                input_id=f"agent:{row.id}:input",
                input_type="agent_input_payload",
                title=f"{summary['display_name']} 输入",
                data_status=_map_data_status(row.status),
                snapshot=SnapshotRef(
                    snapshot_id=row.snapshot_id,
                    snapshot_type="agent_input",
                    data_date=_iso(row.trade_date),
                    run_id=row.run_id,
                    data_status=_map_data_status(row.status),
                    created_at=row.created_at,
                    input_snapshot_ids=_normalize_snapshot_ids(row.input_snapshot_ids),
                ),
                sections=sorted(input_payload.keys()) if isinstance(input_payload, dict) else [],
                source_refs=parse_source_refs(row.source_refs),
                artifact_refs=[],
                payload=input_payload if isinstance(input_payload, dict) else None,
            )
        )
    return items


def _snapshot_sections(payload: Any) -> list[str]:
    if not isinstance(payload, dict):
        return []
    sections: list[str] = []
    for key, value in payload.items():
        if key in {"snapshot_id", "trade_date", "asset", "run_id", "status"}:
            continue
        if isinstance(value, (dict, list)) and value:
            sections.append(str(key))
    return sorted(sections)


def _normalize_agent_artifact_refs(raw_refs: Any, *, agent_output_id: str) -> list[ArtifactRef]:
    if not isinstance(raw_refs, list):
        return []
    artifacts: list[ArtifactRef] = []
    for index, item in enumerate(raw_refs, start=1):
        if isinstance(item, str):
            file_path = item
            artifact_type = coerce_artifact_type(None, file_path)
        elif isinstance(item, dict):
            file_path = item.get("file_path") or item.get("artifact_path") or item.get("path")
            if not file_path:
                continue
            artifact_type = coerce_artifact_type(item.get("artifact_type"), str(file_path))
        else:
            continue
        artifacts.append(
            ArtifactRef(
                artifact_id=f"{agent_output_id}:artifact:{index}",
                artifact_type=artifact_type,
                file_path=str(file_path),
            )
        )
    return dedupe_artifact_refs(artifacts)


def _map_data_status(raw_status: Any) -> DataStatus:
    if raw_status is None:
        return DataStatus.partial
    try:
        return DataStatus(str(raw_status))
    except ValueError:
        pass

    raw = str(raw_status).lower()
    if raw in {"success", "ok", "available", "generated"}:
        return DataStatus.live
    if raw in {"partial", "partial_success", "degraded"}:
        return DataStatus.partial
    if raw in {"stale"}:
        return DataStatus.stale
    if raw in {"fallback"}:
        return DataStatus.fallback
    if raw in {"mock"}:
        return DataStatus.mock
    if raw in {"manual_required", "needs_review"}:
        return DataStatus.manual_required
    if raw in {"failed", "error", "missing", "unavailable"}:
        return DataStatus.unavailable
    return DataStatus.partial
