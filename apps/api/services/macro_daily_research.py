"""Project a registered, verified macro daily candidate for observation only."""
from __future__ import annotations

import hashlib
from pathlib import Path

from apps.api.services.gold_research_topics import verified_report_topics
from apps.api.services.research_identity import build_research_identity
from apps.api.services.research_trade_plan import project_research_trade_plan
from apps.output.final_report import verify_gold_macro_daily_bundle
from apps.runtime.storage_paths import configured_storage_root, project_artifact_path


def project_macro_daily_research(report, root: Path) -> dict:
    artifacts = list(report.artifacts)
    configured_root = configured_storage_root()
    allowed_roots = {(root / "storage").resolve()}
    if configured_root is not None:
        allowed_roots.add(configured_root)
    paths = [project_artifact_path(a.file_path, project_root=root).resolve(strict=True) for a in artifacts]
    names = {"final_report.md", "audit_report.md", "structured_report.json"}
    if (len(paths) != 3 or {p.name for p in paths} != names
            or len({p.parent for p in paths}) != 1
            or any(not any(p.is_relative_to(allowed) for allowed in allowed_roots) for p in paths)):
        raise ValueError("macro daily artifact location mismatch")
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    metadata = report.report_metadata or {}
    if hashes != metadata.get("artifact_sha256") or any(a.sha256 != hashes[p.name] for a, p in zip(artifacts, paths)):
        raise ValueError("macro daily registered hash mismatch")
    bundle = verify_gold_macro_daily_bundle(paths[0].parent)
    expected = {"run_id": report.run_id, "snapshot_id": report.snapshot_id,
                "asset": report.asset, "trade_date": report.trade_date.isoformat()}
    if (any(bundle.get(k) != v for k, v in expected.items())
            or any(bundle.get(k) != metadata.get(k) for k in ("input_sha256", "analysis_cutoff"))):
        raise ValueError("macro daily registry identity mismatch")
    snapshot = bundle["analysis_input"]
    coordinator = bundle["coordinator"]
    synthesis = coordinator.get("input_payload", {}).get("research_synthesis")
    narrative = next((s.get("body") for s in bundle["sections"]
                      if s.get("section_id") in {"model_research", "research_judgment"}), None)
    if not isinstance(narrative, str) or not narrative.strip():
        raise ValueError("macro daily narrative missing")
    reader = metadata.get("reader_markdown") or {}
    reader_body = (reader.get("markdown") if isinstance(reader, dict) and bundle.get("quality_eligible") is True
                   and reader.get("source_sha256") == hashes["final_report.md"] else None)
    identity = {"report_id": report.report_id, "run_id": report.run_id,
                "snapshot_id": report.snapshot_id, "trade_date": report.trade_date.isoformat(),
                "as_of": bundle["analysis_cutoff"]}
    return {
        **identity, "status": "available", "facts_status": "available",
        "authority": "observation_only", "publish_allowed": False, "execution_ready": False,
        "output_mode": "candidate", "review_status": "pending",
        "model_review_status": bundle["review_status"], "research_quality": bundle["research_quality"],
        "summary": reader_body if isinstance(reader_body, str) and reader_body.strip() else narrative,
        "bias": coordinator.get("bias"),
        "macro": (snapshot.get("macro") or {}).get("data"),
        "options": (snapshot.get("options") or {}).get("data"),
        "source_refs": bundle["source_refs"],
        "research_identity": build_research_identity(
            report_id=report.report_id, run_id=report.run_id, snapshot_id=report.snapshot_id,
            trade_date=report.trade_date.isoformat(), snapshot=snapshot, generated_at=report.created_at),
        "topic_analysis": verified_report_topics(synthesis=synthesis, narrative=narrative, identity=identity),
        "final_trade_plan": project_research_trade_plan(
            narrative=narrative, snapshot=snapshot, report_id=report.report_id,
            run_id=report.run_id, snapshot_id=report.snapshot_id, trade_date=report.trade_date.isoformat()),
        "key_levels": [], "price_anchor": {},
    }
