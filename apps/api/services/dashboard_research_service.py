"""Read the latest registered research report without granting state authority."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, date
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select

from apps.api.services._storage import _PROJECT_ROOT, _try_db_session
from apps.api.services.research_trade_plan import project_research_trade_plan, report_conclusion
from apps.api.services.research_identity import build_research_identity, project_research_levels
from apps.api.services.gold_research_topics import verified_report_topics
from apps.worker.error_policy import project_error_text
from database.models.analysis import AnalysisSnapshot, AgentOutput
from database.models.report import ReportItem
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep
from database.queries.macro_daily_drafts import read_macro_daily_model_draft

logger = logging.getLogger(__name__)


def _read_registered_json(path: str, root: Path, sha256: str | None = None) -> dict:
    from apps.runtime.storage_paths import project_artifact_path
    candidate = project_artifact_path(path, project_root=root)
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(project_artifact_path("storage", project_root=root).resolve()):
        raise ValueError("research artifact outside storage")
    data = resolved.read_bytes()
    if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("research artifact hash mismatch")
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ValueError("research artifact is not an object")
    return payload


def project_registered_report(db, report: ReportItem, root: Path | None = None) -> dict[str, Any]:
    """Verify one registry entry and project only the inputs recorded for its run."""
    root = _PROJECT_ROOT if root is None else root
    if report.data_status not in {"live", "available", "partial"} or report.lifecycle_status in {"blocked", "failed", "draft", "archived"}:
        return {"status": "unavailable", "reason": "research_record_unavailable", "run_id": report.run_id}
    if report.family == "gold_macro_daily_markdown":
        from apps.api.services.macro_daily_research import project_macro_daily_research
        return {**project_macro_daily_research(report, root), "data_status": report.data_status}
    run = db.get(TaskRun, UUID(str(report.run_id)))
    if (run is None or run.status != TaskStatus.success or run.name != "premarket"
            or run.task_type != "premarket" or run.trade_date != report.trade_date.isoformat()):
        raise ValueError("research run not complete")
    snapshot = db.scalar(select(AnalysisSnapshot).where(
        AnalysisSnapshot.snapshot_id == report.snapshot_id,
        AnalysisSnapshot.run_id == report.run_id,
        AnalysisSnapshot.asset == "XAUUSD",
        AnalysisSnapshot.trade_date == report.trade_date,
    ))
    if snapshot is None or snapshot.status != "success" or run.snapshot_id != snapshot.snapshot_id:
        raise ValueError("research snapshot identity mismatch")
    payload = _read_registered_json(snapshot.artifact_path, root)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if payload != snapshot.payload or digest != snapshot.payload_sha256:
        raise ValueError("research snapshot payload mismatch")
    if payload.get("run_id") != report.run_id or payload.get("snapshot_id") != report.snapshot_id:
        raise ValueError("research payload identity mismatch")
    from apps.analysis.snapshots.input_validation import prepare_analysis_inputs, research_enabled, research_report_rejection_reasons
    validated_payload = prepare_analysis_inputs(payload)
    validation = validated_payload.get("input_validation") or {}
    if validation.get("can_analyze") is False:
        return {"status": "unavailable", "reason": "input_validation_blocked", "run_id": report.run_id,
                "snapshot_id": report.snapshot_id, "reason_codes": validation.get("reason_codes", [])}
    coordinator = db.scalar(select(AgentOutput).where(AgentOutput.run_id == report.run_id,
        AgentOutput.snapshot_id == report.snapshot_id, AgentOutput.agent_name == "coordinator_agent"))
    if research_enabled(payload):
        reasons = research_report_rejection_reasons(payload, coordinator.payload if coordinator else None)
        if reasons:
            return {"status": "unavailable", "reason": "research_generation_failed", "reason_codes": reasons,
                    "run_id": report.run_id, "snapshot_id": report.snapshot_id}
    artifacts = [a for a in report.artifacts if a.artifact_type == "structured_json"]
    if len(artifacts) != 1 or not artifacts[0].sha256:
        raise ValueError("registered research report missing or ambiguous")
    structured = _read_registered_json(artifacts[0].file_path, root, artifacts[0].sha256)
    version = structured.get("version") or {}
    metadata = artifacts[0].artifact_metadata or {}
    expected = {"run_id": report.run_id, "snapshot_id": report.snapshot_id}
    if any(version.get(k) != v or metadata.get(k) != v for k, v in expected.items()):
        raise ValueError("registered report identity mismatch")
    if version.get("trade_date") != report.trade_date.isoformat():
        raise ValueError("registered report date mismatch")
    # Facts become readable only after all snapshot and report checks above.
    # Narrative availability grants no additional strategy or state authority.
    facts = {
        "facts_status": "available",
        "macro": (validated_payload.get("macro") or {}).get("data"),
        "options": (validated_payload.get("options") or {}).get("data"),
        "source_refs": payload.get("source_refs") or [],
    }
    narrative = next((s.get("body") for s in structured.get("sections", [])
                      if isinstance(s, dict) and s.get("section_id") in {"model_research", "research_judgment"}), None)
    missing_narrative = {
        "status": "unavailable", "reason": "research_narrative_unavailable",
        "authority": "observation_only", "publish_allowed": False,
        "report_id": report.report_id, "run_id": report.run_id,
        "snapshot_id": report.snapshot_id, "trade_date": report.trade_date.isoformat(),
        "as_of": payload.get("snapshot_time"),
        **facts,
    }
    if not isinstance(narrative, str) or not narrative.strip():
        return missing_narrative
    workflow = payload.get("gold_workflow") or {}
    synthesis = (structured.get("research_synthesis") or {})
    outputs = version.get("source_agent_outputs") or []
    if any("rule_fallback" in (a.get("data_quality") or []) or a.get("research_synthesis_status") in {"rule_fallback", "failed", "blocked"} or
           (a.get("input_payload") or {}).get("research_synthesis", {}).get("status") in {"rule_fallback", "failed", "blocked"}
           for a in outputs) or synthesis.get("status") in {"rule_fallback", "failed", "blocked"}:
        return {"status": "unavailable", "reason": "research_generation_failed", "run_id": report.run_id}
    if not research_enabled(payload) and not any(
            a.get("status") == "success" and a.get("research_synthesis_status") == "success" for a in outputs):
        return {"status": "unavailable", "reason": "research_generation_unverified", "run_id": report.run_id}

    # Headings alone are not research. Check for prose without changing the
    # registered body: headings, Markdown and trailing risks remain readable.
    prose = re.sub(r"(?m)^[^\n]+\n[ \t]*(?:=+|-+)[ \t]*$", "", narrative)
    if not any(line.strip() and not re.fullmatch(r"#{1,6}(?:\s+.*)?", line.strip())
               for line in prose.splitlines()):
        return missing_narrative
    # The renderer records only the selected coordinator, including accepted
    # corrective outputs. Read that frozen choice, not a default neutral view.
    selected = [a for a in outputs if a.get("agent_name") in {
        "coordinator_agent", "fallback_synthesis_agent", "report_observation_projection",
    }]
    if len(selected) != 1:
        raise ValueError("registered report must identify one rendered coordinator")
    agent = selected[0]
    coordinator_payload = coordinator.payload if coordinator and isinstance(coordinator.payload, dict) else {}
    coordinator_input = coordinator_payload.get("input_payload")
    coordinator_synthesis = coordinator_input.get("research_synthesis") if isinstance(coordinator_input, dict) else None
    topic_analysis = verified_report_topics(
        synthesis=coordinator_synthesis, narrative=narrative,
        identity={"report_id": report.report_id, "run_id": report.run_id, "snapshot_id": report.snapshot_id,
                  "trade_date": report.trade_date.isoformat(), "as_of": payload.get("snapshot_time")})
    identity = build_research_identity(
        report_id=report.report_id, run_id=report.run_id, snapshot_id=report.snapshot_id,
        trade_date=report.trade_date.isoformat(), snapshot=payload, generated_at=report.created_at)
    return {
        "status": "available", "data_status": report.data_status, "authority": "observation_only", "publish_allowed": False,
        "report_id": report.report_id, "run_id": report.run_id, "snapshot_id": report.snapshot_id,
        "trade_date": report.trade_date.isoformat(), "as_of": payload.get("snapshot_time"),
        "summary": narrative, "bias": agent["bias"],
        "research_identity": identity,
        "topic_analysis": topic_analysis,
        "final_trade_plan": project_research_trade_plan(
            narrative=narrative, snapshot=payload, report_id=report.report_id,
            run_id=report.run_id, snapshot_id=report.snapshot_id,
            trade_date=report.trade_date.isoformat()),
        "confidence": agent["confidence"],
        "risks": [], "invalid_conditions": [],
        **facts,
        "price_anchor": workflow.get("price_anchor") or {},
        "key_levels": project_research_levels(workflow.get("key_levels"), identity),
        "execution": {k: (workflow.get("execution") or {}).get(k)
                      for k in ("flat", "long", "short", "event_rule")},
        "state": {k: (workflow.get("state") or {}).get(k)
                  for k in ("accepted_state", "candidate_state", "transition_status")},
    }


def _latest_task_reason(db, task: TaskRun) -> str:
    if task.status not in {TaskStatus.blocked, TaskStatus.failed}:
        return "research_not_completed"
    if task.error_summary == "research_not_eligible" and task.task_type in {"gold_macro_daily_manual", "gold_macro_daily_noon"}:
        recorded = db.scalar(select(TaskStep.output_json).where(
            TaskStep.task_run_id == task.id, TaskStep.name.in_(("macro_daily_manual", "macro_daily_noon")),
            TaskStep.output_ref == "review_attempt_started",
        ))
        if recorded:
            try:
                outcome = json.loads(recorded)
            except json.JSONDecodeError:
                outcome = None
            if isinstance(outcome, dict) and "research_review_not_accepted" in (outcome.get("quality_reasons") or []):
                return "research_draft_needs_revision"
    return "research_generation_failed"


def _verified_revision_copy(db, task: TaskRun) -> bytes | None:
    """Read the editorial attachment recorded for this exact rejected draft."""
    from apps.runtime.storage_paths import project_artifact_path

    steps = db.execute(select(TaskStep.output_ref, TaskStep.output_json).where(
        TaskStep.task_run_id == task.id, TaskStep.name == "macro_daily_revision_copy",
        TaskStep.status == StepStatus.success,
    ).limit(2)).all()
    if len(steps) != 1 or not task.trade_date:
        return None
    step = steps[0]
    try:
        receipt = json.loads(step.output_json or "null")
        day = date.fromisoformat(task.trade_date).isoformat()
    except ValueError:
        return None
    relative = Path("evaluation") / "gold_macro_daily" / day / str(task.id) / "review.pdf"
    if step.output_ref != relative.as_posix() or not isinstance(receipt, dict) or receipt.get("review_status") != "pending":
        return None
    root = project_artifact_path("storage", project_root=_PROJECT_ROOT).resolve()
    path = root / relative
    if path.resolve() != path:
        return None
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return None
    return content if hashlib.sha256(content).hexdigest() == receipt.get("sha256") else None


def get_macro_daily_revision_copy(db, task_id: UUID) -> bytes | None:
    task = db.get(TaskRun, task_id)
    if task is None or _latest_task_reason(db, task) != "research_draft_needs_revision":
        return None
    return _verified_revision_copy(db, task)


def get_macro_daily_model_draft(db, task_id: UUID, *, metadata_only=False):
    task = db.get(TaskRun, task_id)
    if task is None or _latest_task_reason(db, task) != "research_draft_needs_revision":
        return None
    draft = read_macro_daily_model_draft(db, task, include_method=not metadata_only)
    return bool(draft) if metadata_only else draft


def get_dashboard_research_context(*, include_historical: bool = False, include_macro_candidates: bool = False) -> dict[str, Any] | None:
    """Fail closed on the latest item; never quietly replace a broken report with an older one."""
    try:
        db = _try_db_session()
        if db is None:
            return {"status": "unavailable", "reason": "research_database_unavailable"}
        with db:
            families = ["observation_report_markdown", "final_report_markdown"]
            # Replaying a past morning is not a new attempt at today's research.
            # A failed replay can have a snapshot but no registered report.
            replay_task = (TaskRun.task_type == "gold_macro_daily_manual") & TaskRun.name.startswith(
                "gold_macro_daily:reanalysis:", autoescape=True,
            )
            replay_report = (ReportItem.family == "gold_macro_daily_markdown") & (
                ReportItem.report_metadata["historical_replay"].as_boolean().is_(True)
            )
            replay_snapshots = select(ReportItem.snapshot_id).where(
                replay_report, ReportItem.snapshot_id.is_not(None),
            ).union(select(TaskRun.snapshot_id).where(replay_task, TaskRun.snapshot_id.is_not(None)))
            if include_macro_candidates:
                families.append("gold_macro_daily_markdown")
            report = db.scalar(select(ReportItem).where(
                ReportItem.family.in_(families), ReportItem.asset == "XAUUSD", ~replay_report,
            ).order_by(ReportItem.trade_date.desc(), ReportItem.created_at.desc()).limit(1))
            run_kind = (TaskRun.name == "premarket") & (TaskRun.task_type == "premarket")
            if include_macro_candidates:
                run_kind |= (TaskRun.task_type.in_(("gold_macro_daily_manual", "gold_macro_daily_noon"))
                             & ~replay_task & or_(TaskRun.snapshot_id.is_(None), TaskRun.snapshot_id.not_in(replay_snapshots)))
            run_query = select(TaskRun).where(run_kind)
            if report is not None:
                run_query = run_query.where(TaskRun.created_at >= report.created_at)
            latest_run = db.scalar(run_query.order_by(TaskRun.created_at.desc()).limit(1))
            result = None
            if latest_run is not None and latest_run.status != TaskStatus.success:
                updated = latest_run.updated_at
                result = {"status": "unavailable", "run_id": str(latest_run.id),
                    "trade_date": latest_run.trade_date, "run_status": latest_run.status.value,
                    "reason": _latest_task_reason(db, latest_run),
                    "reason_detail": project_error_text(latest_run.error_summary),
                    "attempted_at": (updated if updated.tzinfo else updated.replace(tzinfo=UTC)).isoformat()}
                if result["reason"] == "research_draft_needs_revision":
                    draft = read_macro_daily_model_draft(db, latest_run, include_method=False)
                    result["has_model_draft"] = draft is not None
                    if draft is not None:
                        result["draft_preview"] = {
                            "task_id": draft["task_id"], "trade_date": draft["trade_date"],
                            "conclusion": report_conclusion(draft["body_markdown"]),
                            "review_comments": [issue for issue in draft["review_issues"] if "一句话结论" in issue],
                        }
            latest = None
            if result is None:
                latest = db.execute(select(
                    AnalysisSnapshot.trade_date, AnalysisSnapshot.created_at, AnalysisSnapshot.run_id,
                    AnalysisSnapshot.snapshot_id, AnalysisSnapshot.payload["input_validation"].label("validation"),
                ).where(AnalysisSnapshot.asset == "XAUUSD", AnalysisSnapshot.snapshot_id.not_in(replay_snapshots)).order_by(
                    AnalysisSnapshot.trade_date.desc(), AnalysisSnapshot.created_at.desc()).limit(1)).first()
            if latest is not None and latest.validation:
                validation = latest.validation
                newer = report is None or latest.trade_date > report.trade_date or (
                    latest.trade_date == report.trade_date and latest.run_id != report.run_id and
                    latest.created_at.replace(tzinfo=None) >= report.created_at.replace(tzinfo=None))
                if newer:
                    result = {"status": "unavailable", "reason": "input_validation_blocked" if not validation.get("can_analyze") else "research_not_completed",
                        "trade_date": latest.trade_date.isoformat(), "run_id": latest.run_id,
                        "snapshot_id": latest.snapshot_id, "reason_codes": validation.get("reason_codes", [])}
            if result is not None:
                # A failed pre-snapshot run must not promote an old report to latest.
                if include_historical and report is not None:
                    try:
                        historical = project_registered_report(db, report)
                        if historical.get("status") == "available":
                            result["historical_research"] = {**historical, "historical_only": True}
                    except (ValueError, TypeError, OSError, KeyError):
                        logger.warning("Historical report failed verification: %s", report.report_id, exc_info=True)
                return result
            if report is None:
                return None
            try:
                return project_registered_report(db, report)
            except (ValueError, TypeError, OSError, KeyError):
                return {"status": "unavailable", "reason": "research_identity_or_artifact_unverified",
                        "run_id": report.run_id, "authority": "observation_only"}
    except Exception:
        logger.warning("Dashboard research projection unavailable", extra={"degraded": True})
        return {"status": "unavailable", "reason": "research_projection_unavailable"}
