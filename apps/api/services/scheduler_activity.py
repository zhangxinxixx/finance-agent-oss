"""Read current executions and recent results without starting jobs or changing task history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import os
import subprocess
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.services.scheduler_service import _REPORT_TASK_NAMES, _classify_task
from apps.monitoring.system_health import _systemctl, _systemd_time
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep
from database.queries.task_clock import task_instant

BEIJING = ZoneInfo("Asia/Shanghai")
# Same observation window as the system monitor. An older registry row alone
# cannot prove a process is still running.
_STALE = timedelta(minutes=45)
_ACTIVE = ("running", "queued")
_JOBS = {
    "premarket": ("盘前综合分析", "analysis"),
    "news_refresh": ("新闻与官方日历", "collection"),
    "news_feature_recovery": ("新闻事件补算", "processing"),
    "market_odds_refresh": ("市场预期采集", "collection"),
    "fedwatch_refresh": ("FedWatch 利率预期", "collection"),
    "daily_yields_refresh": ("美债收益率", "collection"),
    "gold_perp_ingestion": ("黄金永续行情", "collection"),
    "data_quality_monitor": ("数据质量巡检", "monitoring"),
    "intraday_plan_batch": ("日内分析与复盘", "analysis"),
    "gold_macro_daily": ("黄金宏观日报", "analysis"),
    "fomc_brief_watch": ("美联储公告检查", "monitoring"),
    "warehouse_load": ("数仓入库", "processing"),
    "startup_market": ("启动 · 黄金行情", "collection"),
    "startup_cme": ("启动 · CME 公报", "collection"),
    "startup_yields": ("启动 · 美债收益率", "collection"),
    "startup_news": ("启动 · 新闻与官方日历", "collection"),
    "startup_monitor": ("启动 · 数据巡检", "monitoring"),
    "macro_input_recovery": ("独立宏观研究输入核验", "processing"),
    **{key: (name, "analysis") for key, name in _REPORT_TASK_NAMES.items()},
}
_UNITS = {
    "finance-agent-market-refresh.service": ("黄金行情与盘中监控", "collection"),
    "finance-agent-market-history-recovery.service": ("黄金行情缺口检查", "collection"),
    "finance-agent-cme-refresh.service": ("CME 公报与结算", "collection"),
    "finance-agent-cme-options-report.service": ("CME 期权研究", "analysis"),
    "finance-agent-gold-session.service": ("日内研判条件检查", "analysis"),
    "finance-agent-gold-session-chart.service": ("日内图表更新", "processing"),
    "finance-agent-gold-daily-close@*.service": ("黄金日结检查", "analysis"),
    "finance-agent-system-monitor.service": ("系统健康巡检", "monitoring"),
    "warehouse-freshness.service": ("数仓时效巡检", "monitoring"),
    "source-health-snapshot.service": ("数据源巡检", "monitoring"),
}
_STAGES = {
    "polymarket_collect_feature_analyze": ("采集市场预期与分析", "collection"),
    "market_odds_refresh": ("更新市场预期", "collection"),
    "fedwatch_collect_normalize_factor": ("采集与加工利率预期", "collection"),
    "fedwatch_refresh": ("更新利率预期", "collection"),
    "cme_structure": ("核验结算与期权结构", "processing"),
    "treasury_rates": ("美国财政部收益率", "collection"),
    "fred": ("FRED 收益率", "collection"),
    "5min": ("5 分钟行情", "collection"),
    "15min": ("15 分钟行情", "collection"),
    "1h": ("1 小时行情", "collection"),
    "4h": ("4 小时行情", "collection"),
    "news_collect": ("采集新闻和日历", "collection"),
    "news_feature": ("提取事件与影响", "processing"),
    "news_brief": ("整理新闻简报", "analysis"),
    "cme_download": ("下载 CME 公报", "collection"),
    "cme_parse": ("解析 CME 公报", "processing"),
    "cme_ingest": ("CME 数据入库", "processing"),
    "option_wall": ("期权结构计算", "analysis"),
    "macro_collect": ("宏观数据采集", "collection"),
    "macro_feature": ("宏观指标加工", "processing"),
    "report_render": ("生成报告", "analysis"),
}
_QUERY = """
query SchedulerActivity($ids: [String], $match: Boolean!, $since: Float!) {
  active: runsOrError(filter:{statuses:[QUEUED,STARTING,STARTED,CANCELING,NOT_STARTED]}) {
    ... on Runs { results { ...execution stepStats {stepKey status} } }
  }
  known: runsOrError(filter:{runIds:$ids}) @include(if:$match) {
    ... on Runs { results { ...execution } }
  }
  recent: runsOrError(filter:{statuses:[SUCCESS,FAILURE,CANCELED],updatedAfter:$since},limit:12) {
    ... on Runs { results { ...execution } }
  }
}
fragment execution on Run { runId jobName status startTime endTime updateTime creationTime }
"""
_DAGSTER_STATUS = {
    "STARTED": "running", "CANCELING": "running", "STARTING": "queued", "QUEUED": "queued",
    "NOT_STARTED": "queued", "SUCCESS": "success", "FAILURE": "failed", "CANCELED": "canceled",
}
_DB_STATUS = {"pending": "queued", "degraded": "partial_success", "cancelled": "canceled", "stale": "unconfirmed"}


def _time(stamp):
    if stamp is None:
        return None
    if isinstance(stamp, (float, int)):
        stamp = datetime.fromtimestamp(stamp, UTC)
    if stamp.tzinfo is None:  # SQLite serializes the UTC application clock without an offset.
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(BEIJING).isoformat()


def _item(source, key, job, status, started, updated, ended, *, stage=None, detail=None):
    label, kind = job
    if stage:
        stage, kind = _STAGES.get(stage.removesuffix("_op"), (stage, kind))
    return dict(id=f"{source}:{key}", run_id=None if source == "systemd" else key, name=label,
                kind=kind, status=status, stage=stage, source=source, started_at=_time(started),
                updated_at=_time(updated), ended_at=_time(ended), detail=detail)


def _news_details(db, recent):
    ids = [r.id for r in recent if r.task_type in ("news_refresh", "startup_news")
           and r.status in (TaskStatus.partial_success, TaskStatus.degraded)]
    if not ids:
        return {}
    details = {}
    for uid, output in db.execute(select(TaskStep.task_run_id, TaskStep.output_json).where(
        TaskStep.task_run_id.in_(ids), TaskStep.name == "news_collect", TaskStep.output_json.is_not(None)
    )):
        # Only the compact source coverage is public. Error text and URLs can contain credentials.
        try:
            summary = json.loads(output)
        except json.JSONDecodeError:
            details[uid] = "采集回执无法解析"
            continue
        coverage = summary.get("news_collection") if isinstance(summary, dict) else None
        if not isinstance(coverage, dict) or not isinstance(coverage.get("source_statuses"), list):
            continue
        issues = []
        for row in coverage["source_statuses"]:
            if not isinstance(row, dict) or row.get("status") in ("success", "ok"):
                continue
            source = row.get("source_key")
            if isinstance(source, str) and source.replace("_", "").isalnum():
                state = "部分可用" if row.get("status") in ("partial", "partial_success") else "未取得完整数据"
                issues.append(f"{source} {state}")
        if issues:
            details[uid] = "、".join(issues)
    return details


def _dagster_parents(db, rows):
    # Only explicit worker bindings can join different scheduler and registry IDs.
    owners = [r.id for r in rows if r.task_type in {"market_odds_refresh", "fedwatch_refresh"}
              or (r.task_type or "").startswith("gold_perp_")]
    parents = {}
    if owners:
        for uid, raw in db.execute(select(TaskStep.task_run_id, TaskStep.input_json).where(
            TaskStep.task_run_id.in_(owners), TaskStep.input_json.is_not(None)
        )):
            try:
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("dagster_run_id"):
                    parents[uid] = str(UUID(str(data["dagster_run_id"])))
            except ValueError:
                # Keep the business task independent if its legacy binding is unreadable.
                continue
    return parents


def _database(db, start, now):
    run = TaskRun
    # Bind a UTC instant so SQLite does not silently strip the +08:00 offset.
    start = start.astimezone(UTC)
    columns = (run.id, run.task_type, run.name, run.status, run.created_at, run.updated_at,
               task_instant(db, run.started_at).label("started"), task_instant(db, run.ended_at).label("ended"))
    opened = db.execute(select(*columns).where(
        (run.status == TaskStatus.running) |
        ((run.status == TaskStatus.pending) & (run.updated_at >= start))
    )).all()
    steps = {}
    if opened:
        steps = dict(db.execute(select(TaskStep.task_run_id, TaskStep.name).where(
            TaskStep.task_run_id.in_([row.id for row in opened]), TaskStep.status == StepStatus.running
        ).order_by(TaskStep.step_order)).all())
    recent = db.execute(select(*columns).where(
        run.updated_at >= start, run.status.not_in((TaskStatus.running, TaskStatus.pending)),
        run.task_type.is_distinct_from("warehouse_load"),
    ).order_by(run.updated_at.desc(), run.id).limit(12)).all()
    details = _news_details(db, recent)
    parents = _dagster_parents(db, [*opened, *recent])
    results = {}
    for row in [*opened, *recent]:
        key = str(row.id)
        task = row.task_type or "task"
        kind = {"data_collection": "collection", "data_parsing": "processing", "analysis": "analysis",
                "flash_analysis": "analysis", "report": "analysis"}.get(_classify_task(task), "other")
        job = _JOBS.get(task, (task, kind))
        status = _DB_STATUS.get(row.status.value, row.status.value)
        detail = details.get(row.id)
        if status in _ACTIVE and _time(row.updated_at) < _time(now - _STALE):
            status, detail = "unconfirmed", "任务登记超过 45 分钟未更新，执行状态待核实"
        results[parents.get(row.id, key)] = _item(
            "database", key, job, status, row.started, row.updated_at, row.ended,
            stage=steps.get(row.id), detail=detail,
        )
    return results


def _dagster(tasks, start):
    ids = [key for key, row in tasks.items() if row["status"] in (*_ACTIVE, "unconfirmed")]
    response = httpx.post(os.getenv("DAGSTER_GRAPHQL_URL", "http://127.0.0.1:3333/graphql"),
                          json={"query": _QUERY, "variables": {"ids": ids, "match": bool(ids),
                                                              "since": start.timestamp()}},
                          timeout=3, trust_env=False)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("errors"):
        raise ValueError("incomplete Dagster activity")
    data = payload["data"]
    records = [*data["recent"]["results"], *(data["known"]["results"] if ids else []),
               *data["active"]["results"]]
    result = {}
    for row in records:
        key, job = row["runId"], row["jobName"].removesuffix("_job")
        status = _DAGSTER_STATUS[row["status"]]
        task = tasks.get(key)
        # These jobs create a separate business run. A successful scheduler
        # wrapper can contain a blocked report or a partial collection.
        if not task and status == "success" and job in {
            "market_odds_refresh", "gold_macro_daily", "gold_macro_weekly",
            "market_risk_weekly", "data_quality_monitor",
        }:
            continue
        # Job SUCCESS also covers business outcomes such as partial or blocked.
        if task and task["status"] not in (*_ACTIVE, "unconfirmed") and status == "success":
            continue
        stage = next((s["stepKey"] for s in row.get("stepStats", []) if s["status"] == "IN_PROGRESS"), None)
        detail = "正在取消" if row["status"] == "CANCELING" else None
        if task and status not in _ACTIVE and task["status"] in (*_ACTIVE, "unconfirmed"):
            detail = "调度器已结束，任务登记未同步"
        if task and key != task["run_id"]:
            detail = " · ".join(filter(None, (detail, f"业务运行号 {task['run_id']}")))
        item = _item("dagster", key, _JOBS.get(job, (job, "other")), status, row["startTime"],
                     row["updateTime"] or row["creationTime"], row["endTime"], stage=stage, detail=detail)
        if not stage and task and status in _ACTIVE:
            item.update(stage=task["stage"], kind=task["kind"])
        result[key] = item
    return result


def _systemd(start):
    output = _systemctl("show", "--no-pager", "-p",
                        "Id,LoadState,ActiveState,SubState,Result,ExecMainStartTimestamp,ExecMainExitTimestamp,"
                        "InvocationID,ExecMainStatus", *_UNITS)
    result = {}
    loaded = False
    for block in output.strip().split("\n\n"):
        row = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if row.get("LoadState") != "loaded":
            continue
        loaded = True
        unit = row["Id"]
        name = "finance-agent-gold-daily-close@*.service" if unit.startswith("finance-agent-gold-daily-close@") else unit
        began = _systemd_time(row.get("ExecMainStartTimestamp"))
        ended = _systemd_time(row.get("ExecMainExitTimestamp"))
        if row["ActiveState"] in ("active", "activating") and row["SubState"] in ("start", "running", "start-post"):
            status, ended = "running", None
        elif ended and ended >= start:
            status = "success" if row["Result"] == "success" else "failed"
            if status == "success" and row.get("ExecMainStatus") != "0":
                status = "partial_success"
        else:
            continue
        key = unit + ":" + row["InvocationID"]
        result[key] = _item("systemd", key, _UNITS[name], status, began, ended or began, ended)
    if not loaded:
        raise ValueError("no installed worker services")
    return result


def read_activity(db: Session, *, now: datetime | None = None) -> dict:
    now = (now or datetime.now(UTC)).astimezone(BEIJING)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    sources, rows = [], {}
    for source, probe, errors in (
        ("database", lambda: _database(db, start, now), (SQLAlchemyError,)),
        ("dagster", lambda: _dagster(rows, start), (httpx.HTTPError, KeyError, TypeError, ValueError)),
        ("systemd", lambda: _systemd(start), (OSError, subprocess.SubprocessError, KeyError, ValueError)),
    ):
        try:
            rows.update(probe())
        except errors:
            sources.append(dict(source=source, status="unavailable", reason="无法读取执行状态"))
        else:
            sources.append(dict(source=source, status="ok", reason=None))
    ok = sum(s["status"] == "ok" for s in sources)
    ordered = sorted(rows.values(), key=lambda r: r["ended_at"] or r["updated_at"] or "", reverse=True)
    current = [r for r in ordered if r["status"] in (*_ACTIVE, "unconfirmed")]
    recent = [r for r in ordered if r["status"] not in (*_ACTIVE, "unconfirmed") and
              (r["ended_at"] or r["updated_at"] or "") >= _time(start)]
    return dict(checked_at=now.isoformat(), timezone=BEIJING.key,
                status="ok" if ok == len(sources) else "partial" if ok else "unavailable",
                sources=sources, items=current + recent[:12])
