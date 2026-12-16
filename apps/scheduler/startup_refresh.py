"""Run each due input independently once, recording the existing task lifecycle."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from apps.collectors.twelvedata import TwelveDataQuotaError
from apps.runtime.state_machine import derive_task_run_status, transition_task_run, transition_task_step
from apps.scheduler import startup_sources as sources
from apps.scheduler.collection_lock import collection_lock
from database.models.engine import SessionLocal
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep
from database.queries.task_clock import task_instant

TASKS = {"market": "日内行情", "cme": "CME 公告", "news": "新闻和日历", "yields": "美债收益率",
         "fedwatch": "FedWatch", "market_odds": "市场预期", "monitor": "系统监控"}
FEEDS = {"fedwatch", "market_odds"}
SOURCE = "startup_refresh"


def _plan(db, job, root, now):
    if job == "monitor":
        plan = sources.plan_monitor(root, now)
    elif job == "market":
        plan = sources.plan_market(db, now, root)
    elif job == "cme":
        plan = sources.plan_cme(db, now, root)
    elif job in FEEDS:
        plan = sources.plan_feed(db, job, root, now)
    else:
        plan = {"news": sources.plan_news, "yields": sources.plan_yields}[job](db, now)
    if plan["status"] != "due":
        return plan
    # A restart loop must not repeatedly spend quota on the same unresolved input.
    recent = db.scalar(select(TaskRun.id).where(
        TaskRun.task_type == (f"{job}_refresh" if job in FEEDS else f"startup_{job}"),
        task_instant(db, TaskRun.started_at).between(now - timedelta(minutes=5), now),
        TaskRun.status.in_((TaskStatus.failed, TaskStatus.degraded, TaskStatus.blocked, TaskStatus.partial_success, TaskStatus.stale)),
    ).limit(1))
    return {"status": "cooldown", "previous_run": str(recent)} if recent else plan


def _news_step(db, root, run_id, name, state):
    from apps.worker.news_artifact_registration import persist_dagster_news_summary
    from apps.worker.pipelines.news import record_calendar_publication_failure, run_news_step

    try:
        summary = run_news_step(name, state, storage_root=root, run_id=run_id, db_session=db)
        if summary["status"] not in {"success", "partial_success"}:
            raise RuntimeError("news_step_failed")
        if name == "news_collect" and (summary["warehouse"]["status"] != "loaded"
                                      or not summary["collected_raw_news_item_count"]):
            raise RuntimeError("news_not_loaded")
        persist_dagster_news_summary(db, run_id=run_id, summary=summary, storage_root=root)
    except Exception as exc:
        db.rollback()
        if name == "news_feature":
            record_calendar_publication_failure(state, db_session=db, run_id=run_id, reason=type(exc).__name__)
            db.commit()
        raise
    partial = summary["status"] == "partial_success"
    if name == "news_feature":
        partial |= summary["official_calendar_persistence"].get("status") != "ready"
        partial |= any(value["status"] != "loaded" for value in summary["warehouse"].values())
    return {"status": "partial" if partial else "ok"}


def _execute(db, job, root, now, plan):
    targets = plan["targets"]
    news_state = None
    if job == "news":
        from apps.worker.pipelines.news import NewsPipelineState, _web_search_fallback_enabled

        if _web_search_fallback_enabled() or os.getenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED") == "1":
            raise ValueError("startup_news_requires_models_off")
        news_state = NewsPipelineState(standalone_refresh=True)
    run = TaskRun(name=f"启动补采 · {TASKS[job]}", task_type=f"startup_{job}", status=TaskStatus.pending,
                  trade_date=now.astimezone(sources.BEIJING).date().isoformat())
    run.steps = [TaskStep(name=name, step_order=i, status=StepStatus.pending, retryable=False,
                          stage="feature" if name == "news_feature" else "collect",
                          input_json=json.dumps({"target": target}))
                 for i, (name, target) in enumerate(targets.items(), start=1)]
    db.add(run)
    db.flush()
    run_id = str(run.id)
    transition_task_run(db, run, TaskStatus.running, source=SOURCE)
    results = {}
    stop = None
    for step in list(run.steps):
        name = step.name
        if job == "market" and len(results) >= plan["request_limit"]:
            stop = "quota_exhausted"
        blocked = stop or plan.get("deferred", {}).get(name)
        if blocked:
            transition_task_step(db, step, StepStatus.blocked, source=SOURCE, blocked_reason=blocked)
            results[name] = {"status": blocked}
            continue
        run.current_stage = name
        transition_task_step(db, step, StepStatus.running, source=SOURCE)
        db.commit()  # Visible to readers before any provider request, outside the write transaction.
        try:
            if job == "news":
                outcome = _news_step(db, root, run_id, name, news_state)
            elif job == "market":
                outcome = sources.collect_bar(root, name, targets[name], run_id)
                if outcome.get("credits_left") == 0:
                    stop = "quota_exhausted"
            elif job == "cme":
                outcome = sources.collect_cme(root, name, targets[name], now)
            elif job == "yields":
                outcome = sources.collect_yields(root, name, targets[name], now, run_id)
            else:
                outcome = sources.collect_monitor(root, now)
        except Exception as exc:
            db.rollback()
            error = type(exc).__name__
            transition_task_step(db, step, StepStatus.failed, source=SOURCE, error_message=error)
            outcome = {"status": "failed", "error": error}
            if job == "news":
                stop = "collection_failed"
            elif isinstance(exc, TwelveDataQuotaError):
                stop = "quota_exhausted"
        else:
            if job != "news":  # The news manifest writer completes its step in this same transaction.
                step.output_json = json.dumps(outcome)
                if outcome["status"] == "ok":
                    transition_task_step(db, step, StepStatus.success, source=SOURCE)
                else:
                    transition_task_step(db, step, StepStatus.blocked, source=SOURCE, blocked_reason=outcome["status"])
        results[name] = outcome
        db.commit()
    errors = [f"{name}: {row.get('error', row['status'])}" for name, row in results.items() if row["status"] != "ok"]
    states = {step.status for step in run.steps}
    # A rejected first request followed by blocked dependants produced no usable data.
    if StepStatus.failed in states and StepStatus.success not in states:
        status = TaskStatus.failed
    else:
        status = derive_task_run_status(states, has_partial_signal=bool(errors))
    run.current_stage = None
    transition_task_run(db, run, status, source=SOURCE, progress=1, error_message=", ".join(errors) or None)
    db.commit()
    return {"status": status.value, "run_id": run_id, "steps": results}


def _run(job, root, now, apply):
    lock = nullcontext(True)
    if apply:
        if job == "market":
            lock = sources.market._twelvedata_dispatch_lock()
        elif job in {"cme", "yields"}:
            lock = collection_lock(root, {"cme": "cme_collection", "yields": "daily_yields"}[job])
    with lock as acquired:
        if not acquired:
            return {"status": "in_flight"}
        with SessionLocal() as db:
            plan = _plan(db, job, root, now)
            if not apply or plan["status"] != "due":
                return plan
            if job in FEEDS:
                return sources.run_feed(db, job, root)
            return _execute(db, job, root, now, plan)


def startup_refresh(root: Path, *, apply: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    if now.utcoffset() is None:
        raise ValueError("startup clock requires a timezone")
    now = now.astimezone(UTC)
    with collection_lock(root, SOURCE) if apply else nullcontext(True) as acquired:
        if not acquired:
            return {"status": "in_flight"}
        if apply:
            # Only the unique holder can own startup runs. Never touch Dagster or unrelated tasks.
            with SessionLocal.begin() as db:
                for run in db.scalars(select(TaskRun).where(
                    TaskRun.task_type.in_([f"startup_{key}" for key in TASKS]), TaskRun.status == TaskStatus.running,
                )):
                    for step in run.steps:
                        if step.status in {StepStatus.pending, StepStatus.running}:
                            transition_task_step(db, step, StepStatus.failed, source=SOURCE, error_message="interrupted")
                    transition_task_run(db, run, TaskStatus.stale, source=SOURCE, error_message="interrupted")
        jobs = {}
        with ThreadPoolExecutor(max_workers=len(TASKS)) as pool:
            pending = {pool.submit(_run, job, root, now, apply): job for job in TASKS}
            for future in as_completed(pending):
                name = pending[future]
                try:
                    jobs[name] = future.result()
                except Exception as exc:
                    jobs[name] = {"status": "failed", "error": type(exc).__name__}
        errors = {"failed", "partial_success", "blocked", "quota_exhausted", "cooldown", "calendar_unavailable",
                  "unconfirmed"}
        incomplete = sum(row["status"] in errors for row in jobs.values())
        status = "failed" if incomplete == len(jobs) else "partial" if incomplete else "complete" if apply else "preview"
        return {"status": status, "at": now.astimezone(sources.BEIJING).isoformat(), "jobs": jobs}
