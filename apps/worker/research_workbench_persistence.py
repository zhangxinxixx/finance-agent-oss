"""Project one actual composite delivery and save it through the shared store.

No research, file reads, clock, model calls or publication decisions live here.
The store owns immutable retry and TaskRun validation; this sink additionally
proves the exact registered renderer and selected synthesis consumed here.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from typing import Any

from sqlalchemy import select

from apps.contracts.research_evidence import ResearchEvidenceCollectionV1
from apps.contracts.research_identity import ResearchIdentityV1
from apps.contracts.research_workbench import FACTOR_REGISTRY, WorkbenchSections
from apps.worker.db_persistence import agent_output_content
from apps.worker.research_workbench_views import build_research_workbench_views
from database.models.analysis import AgentOutput, AnalysisSnapshot
from database.queries.analysis import _sha256_hex

PRODUCER_VERSION = "research_workbench_producer.v2"
SCHEMA_VERSION = "research_workbench_result.v1"
_FACTORS = {row[0] for row in FACTOR_REGISTRY}
# Exact series identity only. GLD shares and broad dollar are deliberately not
# mapped to holdings tonnes and DXY, respectively.
_SYMBOL_FACTORS = {
    "REAL_10Y": "real", "DXY_DAILY_PROXY": "usd", "DGS10": "curve",
    "US02Y": "curve", "US03M": "curve", "T10YIE": "compensation",
    "DTWEXBGS": "broad-dollar", "HY_OAS": "credit", "SOFR": "funding-price",
    "EFFR": "funding-price", "IORB": "funding-price", "WRESBAL": "funding-quantity",
    "WTI_SPOT": "oil", "BRENT_SPOT": "oil", "XAUUSD_DAILY": "price-response",
}


class ResearchWorkbenchProducerError(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _texts(value):
    return [item for item in value if _text(item)] if isinstance(value, list) else []


def _join(value):
    return "\n".join(_texts(value)) or None


def _source(outputs):
    selected = outputs.get("selected_coordinator")
    if selected is None or not hasattr(selected, "model_dump"):
        raise ResearchWorkbenchProducerError("selected_coordinator_missing")
    return selected


def _view(snapshot, stored, *, view_id="current", label="当前研究"):
    """Validate only explicitly stored identity/evidence and factor bindings."""
    identity = stored.get("research_identity")
    if identity is not None:
        identity = ResearchIdentityV1.model_validate(identity).model_dump(mode="json")
        if (identity["snapshot_id"], identity["run_id"], identity["trade_date"]) != (
                snapshot["snapshot_id"], snapshot["run_id"], snapshot["trade_date"]):
            raise ResearchWorkbenchProducerError("research_identity_mismatch")
    evidence = stored.get("research_evidence")
    if evidence is not None:
        evidence = ResearchEvidenceCollectionV1.model_validate(evidence).model_dump(mode="json")
        binding = evidence["binding"]
        if (binding["snapshot_id"], binding["run_id"]) != (snapshot["snapshot_id"], snapshot["run_id"]):
            raise ResearchWorkbenchProducerError("research_evidence_mismatch")
    mapping = stored.get("factor_conclusion_ids", {})
    conclusions = {c["conclusion_id"] for c in evidence["conclusions"]} if evidence else set()
    if not isinstance(mapping, dict) or any(k not in _FACTORS or v not in conclusions for k, v in mapping.items()):
        raise ResearchWorkbenchProducerError("factor_conclusion_binding_invalid")
    focus = stored.get("focus_factor_ids", [])
    if not isinstance(focus, list) or any(not isinstance(k, str) or k not in _FACTORS for k in focus):
        raise ResearchWorkbenchProducerError("focus_factor_invalid")
    if not _text(view_id) or view_id != view_id.strip() or not _text(label):
        raise ResearchWorkbenchProducerError("view_identity_invalid")
    result = {"view_id": view_id, "label": label,
        "sections": WorkbenchSections.model_validate(stored.get("sections", {})).model_dump(mode="json"),
        "focus_factor_ids": list(dict.fromkeys(focus)), "factor_conclusion_ids": dict(mapping),
        "research_identity": identity, "research_evidence": evidence}
    for key in ("horizon_key", "horizon_label", "scenario_key", "scenario_label"):
        value = stored.get(key)
        if value is not None and not _text(value):
            raise ResearchWorkbenchProducerError("view_metadata_invalid")
        result[key] = value
    return result


def _adjudicated_counters(assessment):
    adjudication = assessment.get("adjudication") or {}
    if "counter_factor_ids" not in adjudication:
        return list(dict.fromkeys(_texts(assessment.get("counterevidence")))), []
    factors = {factor["factor_id"]: factor for factor in adjudication["factors"]}
    counters, refs = [], []
    for factor_id in adjudication["counter_factor_ids"]:
        factor = factors[factor_id]
        factor_refs = factor.get("source_refs") or []
        sources = list(dict.fromkeys(
            ref.get("reference") or ref["source"] for ref in factor_refs
            if ref.get("reference") or ref.get("source")
        ))
        line = f"{factor_id} · {factor['rationale']}"
        if sources:
            line += f"（来源 {'、'.join(sources)}）"
        counters.append(line)
        for ref in factor_refs:
            if ref not in refs:
                refs.append(ref)
    return counters, deepcopy(refs)


def _sections(snapshot, selected, assessment):
    workflow = snapshot.get("gold_workflow") or {}
    forward = (workflow.get("macro_causal") or {}).get("forward_reasoning") or {}
    chains = deepcopy(forward.get("chains") or [])
    synthesis = (selected.input_payload or {}).get("research_synthesis") or {}
    # Mirror the renderer's quality gate: rejected draft prose is never revived.
    analysis = synthesis.get("analysis") or {}
    if synthesis.get("quality_gate_version") and synthesis.get("quality_eligible") is not True:
        analysis = {}
    counter, counter_refs = _adjudicated_counters(assessment)
    limitations = list(dict.fromkeys(_texts(assessment.get("limitations")) + _texts(analysis.get("state_limitations"))))
    sections = {
        "causal_chain": chains,
        "cross_asset_response": deepcopy(forward.get("observations")) or None,
        "daily_comparison": deepcopy(workflow.get("daily_comparisons")) or [
            deepcopy(row) for row in (snapshot.get("daily_research") or {}).get("passport") or []
            if row.get("previous_date") or row.get("weekly_anchor_date")] or None,
        "counterevidence": counter,
        "source_references": counter_refs,
        "reassessment_paths": deepcopy(assessment.get("scenarios") or []),
        "summary": {
            "title": _text(analysis.get("independent_assessment")) or _text(analysis.get("dominant_factor"))
                or _text(assessment.get("summary")) or _text(selected.summary),
            "mechanism": _text(analysis.get("market_move_explanation")) or _join(assessment.get("drivers")),
            "change": _text(analysis.get("convergence_transition")) or _join(analysis.get("convergence_transition")),
            "counterevidence": _join(counter), "gap": _join(limitations),
            "next_verification": _text(analysis.get("what_would_change_my_mind"))
                or _join(analysis.get("what_would_change_my_mind")) or _join(selected.watchlist),
        },
        "focus_summaries": [],
        "competing_explanations": [{"label": _text(chain.get("competing_explanation")),
            "evidence": _text(chain.get("evidence")), "counterevidence": _text(chain.get("counterevidence")),
            "next_verification": _join([chain.get("next_observation"), chain.get("falsification")]),
            "status": _text(chain.get("status"))}
            for chain in chains],
    }
    sections["competing_explanations"].extend(
        {"label": "模型反证", "counterevidence": statement, "status": "独立研判"}
        for statement in dict.fromkeys(_texts(analysis.get("counter_evidence")))
    )
    # These are source facts, with original units/window, not conclusion receipts.
    for row in (snapshot.get("daily_research") or {}).get("passport") or []:
        factor = _SYMBOL_FACTORS.get(row.get("symbol"))
        if not factor or row.get("value") is None or not row.get("source_refs") or row.get("status") != "fresh":
            continue
        sections["focus_summaries"].append({"id": row["symbol"], "label": row.get("label") or row["symbol"],
            "factor_id": factor, "identity": row["symbol"],
            "fact_summary": f"{row['value']} {row.get('unit') or ''}".rstrip(),
            "window": row.get("observation_date")})
    return sections


def project_research_workbench(snapshot: dict[str, Any], composite_outputs: dict[str, Any]) -> dict[str, Any]:
    """Pure projection of this run's selected outputs, never recompute research."""
    if composite_outputs.get("diagnostic_result"):
        reasons = composite_outputs.get("diagnostic_reason_codes") or ["research_generation_blocked"]
        return {"schema_version": SCHEMA_VERSION, "default_view_id": "current", "status": "blocked",
            "views": [_view(snapshot, {"sections": {"summary": {"gap": _join(reasons)}}})],
            "fulltext": None, "reason_codes": list(reasons), "execution_allowed": False}
    selected = _source(composite_outputs)
    if selected.snapshot_id != snapshot.get("snapshot_id"):
        raise ResearchWorkbenchProducerError("selected_snapshot_mismatch")
    assessment = composite_outputs.get("research_assessment")
    if not isinstance(assessment, dict):
        raise ResearchWorkbenchProducerError("research_assessment_missing")
    markdown = composite_outputs.get("markdown")
    if not _text(markdown):
        raise ResearchWorkbenchProducerError("report_markdown_missing")
    stored = (selected.input_payload or {}).get("research_workbench") or {}
    if not isinstance(stored, dict):
        raise ResearchWorkbenchProducerError("saved_workbench_invalid")
    current = {**stored, "sections": {**_sections(snapshot, selected, assessment), **stored.get("sections", {})}}
    if "focus_factor_ids" not in stored:
        current["focus_factor_ids"] = list(dict.fromkeys(
            item["factor_id"] for item in current["sections"]["focus_summaries"]))
    chart, readings = build_research_workbench_views(snapshot, selected, assessment,
        (composite_outputs.get("agents") or {}).get("report_render_agent"))
    if chart is not None:
        # Preserve existing prose/records while supplying the saved-series shape
        # already consumed by the chart reader. Explicit producer charts win.
        existing = current["sections"].get("daily_comparison")
        if not isinstance(existing, dict) or not existing.get("series"):
            current["sections"]["daily_comparison"] = {**chart, "saved_comparison": deepcopy(existing)}
    views = [_view(snapshot, current)]
    for item in stored.get("views", []):
        views.append(_view(snapshot, item, view_id=item["view_id"], label=item["label"]))
    for item in readings:
        views.append(_view(snapshot, item, view_id=item["view_id"], label=item["label"]))
    if not 1 <= len(views) <= 16 or len({v["view_id"] for v in views}) != len(views):
        raise ResearchWorkbenchProducerError("view_identity_invalid")
    reasons = []
    for field in ("research_identity", "research_evidence"):
        if any(v[field] is None for v in views):
            reasons.append(f"{field}_not_saved")
    if composite_outputs.get("structured_report") is None:
        reasons.append("structured_report_not_saved")
    if not any(v["sections"]["causal_chain"] for v in views):
        reasons.append("causal_chain_not_saved")
    if not any(v["sections"]["cross_asset_response"] for v in views):
        reasons.append("cross_asset_response_not_saved")
    return {"schema_version": SCHEMA_VERSION, "default_view_id": "current",
        "status": "partial" if reasons else "ready", "views": views,
        "fulltext": {"title": _text((composite_outputs.get("structured_report") or {}).get("title")) or "综合研究报告", "markdown": markdown,
            "content_hash": sha256(markdown.encode("utf-8")).hexdigest()},
        "reason_codes": reasons, "execution_allowed": False}


def _registered_source(db, snapshot, snapshot_row, ao, role):
    expected = agent_output_content(snapshot, ao)
    row = db.scalar(select(AgentOutput).where(
        AgentOutput.snapshot_id == snapshot["snapshot_id"], AgentOutput.run_id == snapshot["run_id"],
        AgentOutput.agent_name == ao.agent_name, AgentOutput.module == ao.module, AgentOutput.version == ao.version))
    if row is None:
        raise ResearchWorkbenchProducerError(f"{role}_not_registered")
    if (row.analysis_snapshot_db_id != snapshot_row.id or row.asset != snapshot_row.asset
            or row.trade_date != snapshot_row.trade_date or row.payload != expected
            or row.payload_sha256 != _sha256_hex(expected)):
        raise ResearchWorkbenchProducerError(f"{role}_content_mismatch")
    if row.payload.get("output_cleanup", {}).get("status") == "purged":
        raise ResearchWorkbenchProducerError(f"{role}_purged")
    return {"role": role, "agent_output_id": row.id, "agent_name": row.agent_name,
        "module": row.module, "version": row.version, "payload_sha256": row.payload_sha256}


def db_persist_research_workbench(db, snapshot, composite_outputs):
    """Flush through the shared save function; caller owns commit/rollback.

    Diagnostics have no research body and are explicitly blocked, not saved as
    empty ready results. Missing stores/sources raise with a durable reason for
    the runner's step summary. No schema creation or fallback fake store.
    """
    payload = project_research_workbench(snapshot, composite_outputs)
    if payload["status"] == "blocked":
        return {"status": "blocked", "result_id": None, "reason_codes": payload["reason_codes"]}
    selected = _source(composite_outputs)
    renderer = (composite_outputs.get("agents") or {}).get("report_render_agent")
    if renderer is None or renderer.module != "report_render" or renderer.snapshot_id != snapshot.get("snapshot_id"):
        raise ResearchWorkbenchProducerError("report_renderer_missing")
    expected = {"selected_coordinator": {key: getattr(selected, key)
        for key in ("snapshot_id", "agent_name", "module", "version")},
        "research_assessment": composite_outputs["research_assessment"],
        "markdown": composite_outputs["markdown"], "produced_at": composite_outputs.get("produced_at")}
    if (renderer.input_payload or {}).get("research_workbench_source") != expected or (
            renderer.input_payload or {}).get("structured_report") != composite_outputs.get("structured_report"):
        raise ResearchWorkbenchProducerError("renderer_source_mismatch")
    snapshot_row = db.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.snapshot_id == snapshot["snapshot_id"],
        AnalysisSnapshot.run_id == snapshot["run_id"]))
    if snapshot_row is None:
        raise ResearchWorkbenchProducerError("snapshot_not_registered")
    if snapshot_row.payload != snapshot or snapshot_row.payload_sha256 != _sha256_hex(snapshot):
        raise ResearchWorkbenchProducerError("snapshot_content_mismatch")
    bindings = [_registered_source(db, snapshot, snapshot_row, selected, "selected_coordinator"),
        _registered_source(db, snapshot, snapshot_row, renderer, "report_renderer")]
    produced_at = datetime.fromisoformat(composite_outputs.get("produced_at") or "")
    if produced_at.tzinfo is None or produced_at.utcoffset() is None:
        raise ResearchWorkbenchProducerError("produced_at_invalid")
    try:
        from database.queries.research_workbench_results import save_research_workbench_result
    except ImportError as exc:
        raise ResearchWorkbenchProducerError("research_workbench_store_unavailable") from exc
    row = save_research_workbench_result(db, snapshot_id=snapshot["snapshot_id"], run_id=snapshot["run_id"],
        payload=payload, producer_version=PRODUCER_VERSION, produced_at=produced_at, source_bindings=bindings)
    return {"status": payload["status"], "result_id": row.result_id, "reason_codes": payload["reason_codes"]}
