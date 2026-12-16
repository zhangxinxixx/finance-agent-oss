"""One audited research edition per period, independent of Gold Policy."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select

from apps.llm.audit import canonical_sha256, sanitize_audit_value
from apps.llm.gateway import LLMGateway
from apps.output.gold_session_research import verified_period_bundle
from apps.renderer.markdown.gold_period_review import prompt_for, render, source_refs
from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle
from apps.worker.gold_period_evidence import identity, model_input, prepare
from apps.worker.research_markdown import BJT, audited_generation, store_research_bundle
from database.models.report import ReportItem
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep


def messages(packet):
    return [
        dict(role="system", content=prompt_for(packet).read_text(encoding="utf-8")),
        dict(
            role="user",
            content=json.dumps(
                model_input(packet), ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
            ),
        ),
    ]


def _check_model(audit, binding):
    if (audit.model_resolved, audit.reasoning_effort_resolved) != (binding["model"], binding["reasoning_effort"]):
        raise ValueError("model audit differs from the selected report settings")


def _finish(db, task, step, stage, result):
    done = stage == "registered"
    task.current_stage = step.stage = stage
    task.status = TaskStatus.success if done else TaskStatus.blocked
    step.status = StepStatus.success if done else StepStatus.blocked
    step.blocked_reason = None if done else "awaiting_editorial_review"
    task.ended_at = step.finished_at = datetime.now(UTC)
    task.error_summary = step.error = None
    step.output_json = json.dumps(result, ensure_ascii=False)
    db.commit()
    return result


def weekly_trade_date(scheduled_for: datetime) -> date:
    if scheduled_for.utcoffset() is None:
        raise ValueError("weekly schedule requires an aware timestamp")
    slot = scheduled_for.astimezone(BJT)
    if slot.weekday() != 6 or slot.time() != time(12, 10):
        raise ValueError("expected Sunday 12:10 Asia/Shanghai")
    return slot.date() - timedelta(days=2)


def noon_news_receipt(db, slot, cutoff):
    """Use the actual completion revision. A previous refresh never stands in for noon."""
    start = slot.astimezone(BJT).replace(minute=0)
    row = db.scalar(
        select(TaskRun)
        .where(
            TaskRun.task_type == "news_refresh",
            TaskRun.trade_date == str(start.date()),
            TaskRun.created_at >= start.astimezone(UTC),
            TaskRun.created_at <= cutoff,
            TaskRun.status.in_((TaskStatus.success, TaskStatus.partial_success)),
            TaskRun.ended_at.is_not(None),
            TaskRun.updated_at <= cutoff,
        )
        .order_by(TaskRun.created_at.desc())
        .limit(1)
    )
    if row is None:
        return None
    # created_at / updated_at are timezone-aware on the live warehouse.
    completed = row.updated_at
    if completed.tzinfo is None:
        completed = completed.replace(tzinfo=UTC)
    return dict(run_id=str(row.id), status=row.status.value, available_at=completed.astimezone(BJT).isoformat())


def run_weekly(db, root, *, scheduled_for):
    day = weekly_trade_date(scheduled_for)
    return run(db, root, day=day, cadence="weekly", action="scheduled", scheduled_for=scheduled_for)


def run(
    db,
    root: Path,
    *,
    day: date,
    cadence: str,
    cutoff=None,
    notes=None,
    action="preview",
    edited=None,
    expected_model=None,
    expected_effort=None,
    scheduled_for=None,
    comparison=False,
):
    caller, run_id, rid = identity(day, cadence, comparison=comparison)
    root = root.resolve()
    scheduled = action == "scheduled"
    task_type = caller
    if comparison:
        if scheduled or notes or cutoff or scheduled_for:
            raise ValueError("comparison requires a separate, current system run")
        original = db.get(ReportItem, identity(day, cadence)[2])
        if not original or original.trade_date != day or not verified_period_bundle(original, original.artifacts, root):
            raise ValueError("comparison requires the original verified system weekly")
        task_type = "gold_macro_weekly_comparison"
    if scheduled:
        if (
            cadence != "weekly"
            or scheduled_for is None
            or weekly_trade_date(scheduled_for) != day
            or notes is not None
            or cutoff is not None
        ):
            raise ValueError("scheduled weekly requires the system news and market cutoff")
    if action not in {"preview", "draft", "register", "scheduled"} or (edited is not None and action != "register"):
        raise ValueError("choose preview, draft or register")
    if action == "register" and (notes or cutoff):
        raise ValueError("registration uses only the frozen observations")
    item = db.get(ReportItem, rid)
    if item is not None:
        if not verified_period_bundle(item, item.artifacts, root) or item.trade_date != day:
            raise ValueError("stored edition does not match its registered files")
        return dict(status="already_registered", report_id=rid, new_model_calls=0)
    task = db.get(TaskRun, run_id)
    checkpoint = root / "outputs" / "gold_period_checkpoints" / str(run_id) / "input.json"
    if action == "preview":
        if task:
            return dict(status=task.current_stage, report_id=rid, new_model_calls=0)
        packet = prepare(
            db, root, day=day, cadence=cadence, cutoff=cutoff or datetime.now(UTC), notes=notes, comparison=comparison
        )
        return dict(
            status="ready",
            report_id=rid,
            price=packet["price"]["sessions"][-1]["comparison"],
            sources=len(source_refs(packet)),
            research_cutoff=packet["research_cutoff"],
            new_model_calls=0,
        )

    generate = action == "draft" or scheduled
    if generate:
        if task:
            return dict(status=task.current_stage, report_id=rid, new_model_calls=0)
        if scheduled:
            cutoff = datetime.now(UTC)
            if cutoff < scheduled_for or cutoff.astimezone(BJT).date() != scheduled_for.astimezone(BJT).date():
                raise ValueError("scheduled weekly must run after its tick on the same Sunday")
            news = noon_news_receipt(db, scheduled_for, cutoff)
            if not news and cutoff - scheduled_for < timedelta(minutes=30):
                return dict(status="waiting_for_news", report_id=rid, new_model_calls=0)
        gateway = LLMGateway.for_report(db=db, stream=False, timeout=900)
        config = gateway.config.get_provider("cockpit")
        if (expected_model and expected_model != config.default_model) or (
            expected_effort and expected_effort != config.default_reasoning_effort
        ):
            raise ValueError("selected model does not match requested settings")
        binding = dict(
            model=config.default_model, reasoning_effort=config.default_reasoning_effort, root=str(root), report_id=rid
        )
        task = TaskRun(
            id=run_id,
            name=rid,
            task_type=task_type,
            status=TaskStatus.running,
            current_stage="prepare",
            started_at=datetime.now(UTC),
            trade_date=str(day),
            snapshot_id=rid,
        )
        step = TaskStep(
            task_run_id=run_id,
            name=caller,
            status=StepStatus.running,
            stage="prepare",
            started_at=task.started_at,
            input_json=json.dumps(binding),
            retryable=False,
            retry_count=0,
        )
        db.add_all([task, step])
        db.commit()  # The deterministic task primary key claims the only model call before any spend.
    else:
        if not task or task.snapshot_id != rid or task.task_type != task_type:
            raise ValueError("missing matching draft")
        step = db.scalar(
            select(TaskStep).where(TaskStep.task_run_id == run_id, TaskStep.name == caller).with_for_update()
        )
        binding = json.loads(step.input_json)
        if binding["root"] != str(root) or binding["report_id"] != rid or not binding.get("sha256"):
            raise ValueError("edition binding mismatch")
        gateway = None

    try:
        if generate:
            if scheduled and not news:
                raise ValueError("no completed Sunday noon news refresh")
            packet = prepare(
                db,
                root,
                day=day,
                cadence=cadence,
                cutoff=cutoff or datetime.now(UTC),
                notes=notes,
                comparison=comparison,
                refresh=scheduled or comparison,
            )
            if scheduled:
                packet.update(scheduled_for=scheduled_for.isoformat(), news_refresh=news)
            frozen = immutable_json_item(checkpoint, packet)
            write_immutable_artifact_bundle([frozen], storage_root=root)
            binding["sha256"] = sha256(frozen.content).hexdigest()
            step.input_json = json.dumps(binding)
            task.current_stage = step.stage = "generation"
            db.commit()
        else:
            raw = checkpoint.read_bytes()
            if sha256(raw).hexdigest() != binding["sha256"]:
                raise ValueError("frozen input hash mismatch")
            packet = json.loads(raw)
        audit = audited_generation(db, packet, gateway, caller=caller, prompt=messages(packet))
        _check_model(audit, binding)
        receipt = dict(
            report_id=rid,
            audit_id=audit.id,
            model=audit.model_resolved,
            reasoning_effort=audit.reasoning_effort_resolved,
            source_sha256=audit.response_sha256,
            publish_allowed=False,
            execution_ready=False,
        )
        if action == "draft":
            return _finish(db, task, step, "draft", {**receipt, "status": "draft", "new_model_calls": 1})

        title, markdown, summary = render(packet, audit, edited)
        metadata = dict(
            market_close=packet["market_close"],
            cadence=cadence,
            source_sha256=audit.response_sha256,
            evidence_sha256=canonical_sha256(packet),
            edited=edited is not None,
        )
        if comparison:
            metadata["comparison_of"] = packet["comparison_of"]
        result = store_research_bundle(
            db,
            root,
            packet,
            audit,
            caller=caller,
            family=f"{caller}_markdown",
            title=title,
            markdown=markdown,
            summary=summary,
            refs=source_refs(packet),
            metadata=metadata,
        )
        db.flush()
        registered = db.get(ReportItem, rid)
        if not verified_period_bundle(registered, registered.artifacts, root):
            raise ValueError("period archive failed integrity verification")
        return _finish(db, task, step, "registered", {**receipt, **result, "new_model_calls": int(scheduled)})
    except Exception as exc:
        db.rollback()
        task.status, step.status = TaskStatus.failed, StepStatus.failed
        task.error_summary = step.error = f"{type(exc).__name__}: {sanitize_audit_value(str(exc))}"
        task.current_stage = step.stage = f"{action}_failed"
        task.ended_at = step.finished_at = datetime.now(UTC)
        db.commit()
        raise
