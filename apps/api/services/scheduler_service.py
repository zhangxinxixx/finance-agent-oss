"""调度中心聚合服务。

组合 task_runs、data_source_status、cron_jobs、analysis_snapshots 等，提供统一的调度视图。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Sequence
from datetime import datetime, timezone, timedelta
from typing import Any, Literal, NamedTuple
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import Row, func, select, text, union_all
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload, with_expression

from apps.api.services.page_data_boundary import project_http_payload
from apps.api.services.source_service import get_data_source_statuses
from apps.api.services.task_service import build_task_step_response
from apps.runtime.state_machine import map_dagster_status_to_task_status
from database.models.analysis import AgentOutput
from database.models.execution import ExecutionEvent
from database.models.task import TaskRun, TaskStep
from database.queries.task_clock import task_instant


logger = logging.getLogger(__name__)
BEIJING = ZoneInfo("Asia/Shanghai")

_DAGSTER_SCHEDULES_QUERY = """
query SchedulerOverviewSchedules($repositorySelector: RepositorySelector!) {
  schedulesOrError(repositorySelector: $repositorySelector) {
    __typename
    ... on Schedules {
      results {
        name
        pipelineName
        cronSchedule
        executionTimezone
        scheduleState {
          status
          id
          runs(limit: 1) {
            runId
            status
            creationTime
          }
        }
        futureTicks(limit: 1) {
          results { timestamp }
        }
      }
    }
    ... on PythonError { message }
  }
}
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def _coerce_utc(value: Any) -> datetime | None:
    parsed = _parse_datetime(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


# ── Task Category Definitions ──

TASK_CATEGORIES = {
    "data_collection": {
        "label": "数据采集",
        "color": "#3b82f6",
        "description": "数据采集器：FRED、Fed、Treasury、DXY、COT、Technical",
        "pattern": ["macro", "fred", "fed", "treasury", "dxy", "cot", "technical", "positioning", "cme", "bulletin", "jin10"],
    },
    "data_parsing": {
        "label": "数据解析",
        "color": "#8b5cf6",
        "description": "解析器：CME PDF、宏观解析、期权解析",
        "pattern": ["parse", "parser"],
    },
    "flash_analysis": {
        "label": "快讯分析",
        "color": "#f97316",
        "description": "Jin10 快讯分析：重点消息 Agent 解析",
        "pattern": ["flash_analysis"],
    },
    "analysis": {
        "label": "分析任务",
        "color": "#f59e0b",
        "description": "Agent 分析：宏观分析、期权分析、新闻整理",
        "pattern": ["analysis", "agent", "macro_analysis", "options_analysis"],
    },
    "report": {
        "label": "报告生成",
        "color": "#10b981",
        "description": "报告产出：日报、策略卡片、可视化",
        "pattern": ["report", "dashboard", "visual", "card"],
    },
    "governance": {
        "label": "治理任务",
        "color": "#64748b",
        "description": "系统维护：知识库同步、数据清理、治理检查",
        "pattern": ["governance", "maintenance", "cleanup"],
    },
    "other": {
        "label": "其他",
        "color": "#94a3b8",
        "description": "未归类任务",
        "pattern": [],
    },
}

_DEFAULT_SOURCE_TASK_PATTERNS: dict[str, tuple[str, ...]] = {
    "macro": ("macro_collect", "macro_feature", "report_render"),
    "cme": ("cme_download", "cme_parse", "cme_ingest", "option_wall", "options_analysis"),
    "technical": ("technical", "jin10_refresh_jin10_quotes", "jin10_refresh_jin10_kline"),
    "positioning": ("positioning",),
    "reports": ("jin10_report", "report_analysis", "report_render"),
    "news": ("news_collect", "news_feature", "news_brief", "report_analysis"),
}

_SOURCE_TASK_PATTERNS: dict[str, tuple[str, ...]] = {
    "fred": ("fred", "macro_collect", "macro_feature", "report_render"),
    "openbb_macro": ("openbb", "macro_collect", "macro_feature", "report_render"),
    "fed": ("fed", "macro_collect", "macro_feature", "report_render"),
    "treasury": ("treasury", "macro_collect", "macro_feature", "report_render"),
    "dxy": ("dxy", "macro_collect", "macro_feature", "technical"),
    "cme_daily_bulletin": ("cme_download", "cme_parse", "bulletin"),
    "cme_options": ("cme_ingest", "option_wall", "options_analysis", "cme_options"),
    "technical_yahoo": ("technical", "jin10_refresh_jin10_quotes", "jin10_refresh_jin10_kline"),
    "positioning_cot": ("positioning", "cot"),
    "jin10_news": ("news_collect", "news_feature", "news_brief", "jin10_report", "report_analysis", "flash_article_analysis"),
    "jin10_flash": ("jin10_refresh_jin10_flash", "flash_article_analysis", "news_collect"),
    "jin10_mcp_flash": ("jin10_refresh_jin10_flash", "flash_article_analysis", "news_collect"),
    "jin10_mcp_calendar": ("jin10_refresh_jin10_calendar", "news_collect", "news_feature"),
    "jin10_mcp_market": ("jin10_refresh_jin10_quotes", "jin10_refresh_jin10_kline", "technical"),
    "jin10_xnews_public": ("jin10_report", "report_analysis", "news_feature"),
    "jin10_datacenter_reports": ("jin10_report", "report_analysis", "macro_feature"),
    "jin10_svip_reports": ("jin10_report", "report_analysis", "report_render"),
    "jin10_feishu": ("feishu", "news_collect", "news_feature", "news_brief", "flash_article_analysis"),
    "fed_rss": ("news_collect", "news_feature", "news_brief"),
    "bls_calendar": ("news_collect", "news_feature"),
    "bea_calendar": ("news_collect", "news_feature"),
    "eia_energy": ("news_collect", "news_feature"),
    "gdelt_news": ("news_collect", "news_feature", "news_brief"),
    "google_news_rss": ("news_collect", "news_feature", "news_brief"),
    "reuters_public_news": ("news_collect", "news_feature", "news_brief"),
}


_REPORT_TASK_NAMES = {
    "gold_macro_weekly": "黄金宏观周报",
    "market_risk_weekly": "市场风险周报",
    "gold_macro_daily_noon": "黄金宏观早报",
    "gold_macro_daily_manual": "黄金宏观日报 · 手动研究",
    "gold_close_review": "黄金收盘复盘",
    "gold_session_research": "日内综合研判",
}


def _classify_task(task_type: str | None) -> str:
    """根据 task_type 分类到标准类别。"""
    if not task_type:
        return "other"
    raw = task_type.lower()
    if raw in _REPORT_TASK_NAMES:
        return "report"
    for cat_key, cat_def in TASK_CATEGORIES.items():
        if cat_key == "other":
            continue
        for pattern in cat_def["pattern"]:
            if pattern in raw:
                return cat_key
    return "other"


# Logical UI nodes whose execution is recorded under another task or agent name.
_NODE_ALIASES = {
    "macro_agent": ("macro_liquidity_agent",),
    "cme_agent": ("cme_options_agent",),
    "coordinator": ("coordinator_agent",),
    "jin10_flash_source": ("jin10_refresh_jin10_flash",),
    "jin10_report_source": ("jin10_report",),
    "market_price_source": ("jin10_refresh_jin10_quotes", "jin10_refresh_jin10_kline"),
    "market_api_raw": ("jin10_refresh_jin10_quotes", "jin10_refresh_jin10_kline"),
    "macro_api_raw": ("macro_collect",),
    "cme_pdf_raw": ("cme_download",),
    "technical_feature": ("technical",),
    "positioning_feature": ("positioning",),
    "event_flow_feature": ("news_feature",),
    "daily_report": ("report_render", "report_render_agent"),
    "cme_bulletin_parse": ("cme_parse",),
    "cme_options_parse": ("cme_parse",),
    "cme_bulletin_source": ("cme_download",),
    "fred_source": ("fred", "macro_collect"),
    "fed_source": ("fed", "macro_collect"),
    "treasury_source": ("treasury", "macro_collect"),
    "dxy_source": ("dxy", "macro_collect"),
    "source_health_check": ("source_health_agent",),
    "mainline_attribution": ("event_attribution_agent",),
    "transmission_chain_detection": ("transmission_chain_agent",),
    "review_gate": ("review_gate_agent",),
    "gold_macro_overview": ("gold_macro_overview_agent",),
    "driver_decomposition": ("driver_decomposition_agent",),
}

# Presentation nodes can exist before the first corresponding execution.
_PRESENTATION_NODES = {
    "market_price_source",
    "jin10_flash_source",
    "jin10_report_source",
    "macro_api_raw",
    "market_api_raw",
    "cme_pdf_raw",
    "jin10_message_raw",
    "jin10_report_raw",
    "artifact_raw",
    "fred_parse",
    "treasury_parse",
    "dxy_parse",
    "jin10_flash_parse",
    "jin10_report_parse",
    "market_candle_parse",
    "real_rate_feature",
    "liquidity_feature",
    "positioning_feature",
    "technical_feature",
    "event_flow_feature",
    "oil_geopolitical_feature",
    "market_validation",
    "snapshot_merge",
    "risk_agent",
    "technical_agent",
    "positioning_agent",
    "news_agent",
    "market_odds_agent",
    "gold_mainline_agent",
    "verification_matrix",
    "conflict_check",
    "bias_confidence",
    "final_report_json",
    "strategy_card",
    "dashboard",
    "gold_mainlines_page",
    "oil_geopolitics_page",
    "processing_monitor",
    "market_monitor",
    "feishu_monitor",
    "source_trace",
}


class _NodeRecord(NamedTuple):
    created_at: datetime
    run_id: str
    output: Any = None


def _latest_node_records(db: Session, keys: set[str]):
    # Rank identifiers before loading payloads. Known infrequent tasks may
    # have dropped off the recent task list.
    def run_labels(column, *, step=False):
        stmt = select(column.label("key"), TaskRun.id.label("run_id"), TaskRun.created_at).where(column.in_(keys))
        return stmt.join(TaskStep, TaskStep.task_run_id == TaskRun.id) if step else stmt

    labels = union_all(
        run_labels(TaskRun.task_type),
        run_labels(TaskRun.name),
        run_labels(TaskStep.name, step=True),
        run_labels(TaskStep.stage, step=True),
        run_labels(TaskStep.task_kind, step=True),
    ).subquery()
    ranked = (
        select(
            labels,
            func.row_number()
            .over(partition_by=labels.c.key, order_by=(labels.c.created_at.desc(), labels.c.run_id.desc()))
            .label("rank"),
        )
        .where(labels.c.key.is_not(None))
        .subquery()
    )
    rows = db.execute(select(ranked.c.key, ranked.c.run_id, ranked.c.created_at).where(ranked.c.rank == 1))
    return list(rows)


def _node_bindings(db: Session, *, node_id: str | None = None, matrix=(), recent_runs=()) -> dict[str, dict]:
    aliases = {**_SOURCE_TASK_PATTERNS, **_NODE_ALIASES}
    for source in matrix:
        aliases.setdefault(source["source_key"], source["expected_task_types"])
    known = set(aliases) | set(TASK_CATEGORIES) | _PRESENTATION_NODES
    known.update(key for keys in aliases.values() for key in keys)
    task_types = set()
    if node_id is None or node_id in TASK_CATEGORIES:
        task_types.update(db.scalars(select(TaskRun.task_type).where(TaskRun.task_type.is_not(None)).distinct()))
        for category in TASK_CATEGORIES:
            aliases[category] = [key for key in task_types if _classify_task(key) == category]
    if node_id is None:
        keys = known | task_types
        for run in recent_runs:
            if not run.task_type:
                keys.add(run.name)
            keys.update(step.name for step in run.steps)
    else:
        keys = {node_id, *aliases.get(node_id, ())}
    raw_keys = keys | {f"{key}_op" for key in keys}
    records: dict[str, _NodeRecord] = {}

    def bind(key: str, candidate: _NodeRecord):
        previous = records.get(key)
        if previous is None or (candidate.created_at, candidate.output is not None, candidate.run_id) > (
            previous.created_at,
            previous.output is not None,
            previous.run_id,
        ):
            records[key] = candidate

    for key, run_id, timestamp in _latest_node_records(db, raw_keys):
        record = _NodeRecord(timestamp, str(run_id))
        bind(key, record)
        bind(key.removesuffix("_op"), record)

    ao = AgentOutput
    ranks = select(
        ao.id,
        func.row_number().over(partition_by=ao.agent_name, order_by=(ao.created_at.desc(), ao.id.desc())).label("rank"),
    )
    if node_id is not None and node_id != "analysis":
        ranks = ranks.where(ao.agent_name.in_(keys))
    latest = ranks.subquery()
    for output in db.execute(
        select(ao.id, ao.run_id, ao.agent_name, ao.status, ao.trade_date, ao.created_at)
        .join(latest, latest.c.id == ao.id)
        .where(latest.c.rank == 1)
    ):
        record = _NodeRecord(output.created_at, output.run_id, output)
        bind(output.agent_name, record)
        bind("analysis", record)

    direct = records.copy()
    for key, alternatives in aliases.items():
        for alternative in alternatives:
            if alternative in direct:
                bind(key, direct[alternative])

    keys = known | records.keys()
    if node_id is not None:
        keys = {node_id} & keys
    run_ids = {records[key].run_id for key in keys if key in records}
    runs = _node_run_details(db, run_ids)
    result = {}
    for key in sorted(keys):
        record = records.get(key)
        run_id = record.run_id if record else None
        output = record.output if record else None
        detail = {
            "node_id": key,
            "available": bool(record),
            "name": key,
            "task_type": key,
            "status": "unavailable",
            "trade_date": None,
            "started_at": None,
            "ended_at": None,
            "steps": [],
            "events": [],
            "progress": None,
            "error": None,
            "error_summary": None,
            **runs.get(run_id, {}),
            "run_id": run_id,
            "agent_output_id": None,
        }
        if output:
            detail.update(
                agent_output_id=output.id,
                name=output.agent_name,
                task_type=output.agent_name,
                status=output.status,
                trade_date=output.trade_date,
            )
        result[key] = detail
    return result


def _task_load_options(db: Session):
    return (
        with_expression(TaskRun.started_at, task_instant(db, TaskRun.started_at)),
        with_expression(TaskRun.ended_at, task_instant(db, TaskRun.ended_at)),
        selectinload(TaskRun.steps),
    )


def _node_run_details(db: Session, run_ids: set[str]) -> dict[str, dict]:
    ids = []
    for value in run_ids:
        try:
            ids.append(UUID(value))
        except ValueError:
            continue  # AgentOutput.run_id can also be a non-UUID pipeline ID.
    if not ids:
        return {}
    runs = db.scalars(select(TaskRun).where(TaskRun.id.in_(ids)).options(*_task_load_options(db))).all()
    events = {}
    for event in db.scalars(
        select(ExecutionEvent)
        .where(ExecutionEvent.run_id.in_(ids))
        .order_by(ExecutionEvent.created_at, ExecutionEvent.id)
    ):
        events.setdefault(str(event.run_id), []).append(
            {
                "id": str(event.id),
                "run_id": str(event.run_id),
                "task_id": str(event.task_id) if event.task_id else None,
                "event_type": event.event_type,
                "payload": json.loads(event.payload or "{}"),
                "created_at": event.created_at,
            }
        )
    run_details = {}
    for run in runs:
        key = str(run.id)
        steps = []
        for index, step in enumerate(
            sorted(run.steps, key=lambda s: (s.step_order is None, s.step_order, s.created_at, s.id))
        ):
            data = build_task_step_response(step, run=run).model_dump(mode="json")
            steps.append(
                {
                    **data,
                    "name": step.name,
                    "step_order": step.step_order if step.step_order is not None else index,
                    "finished_at": data["ended_at"],
                    "error": step.error,
                }
            )
        # Embedded timelines have the same page boundary as /api/runs/{id}/events.
        timeline = project_http_payload(f"/api/runs/{key}/events", {"events": events.get(key, [])})
        run_details[key] = project_http_payload(
            f"/api/runs/{key}",
            {
                **_serialize_run(run),
                "name": run.name,
                "error": run.error,
                "steps": steps,
                "events": timeline["events"],
            },
        )

    return run_details


def get_scheduler_node(db: Session, node_id: str) -> dict | None:
    key = node_id.removeprefix("step::").removeprefix("src::")
    detail = _node_bindings(db, node_id=key).get(key)
    if detail is None:
        for source in get_data_source_statuses()["sources"]:
            if source.get("source_key") == key:
                matrix = [{"source_key": key, "expected_task_types": _expected_task_patterns(source)}]
                return _node_bindings(db, node_id=key, matrix=matrix)[key]
    return detail


TaskStatusGroup = Literal["all", "success", "failed", "running", "pending"]
TaskSortField = Literal[
    "created_at", "name", "task_name", "task_type", "trade_date", "status",
    "started_at", "step_count", "duration_ms",
]
TaskSortDirection = Literal["asc", "desc"]
_TASK_GROUP = {
    status: group
    for group, statuses in {
        "success": ("success", "partial_success"),
        "failed": ("failed", "blocked", "stale", "degraded"),
        "running": ("running", "retrying"),
        "pending": ("pending", "queued"),
    }.items()
    for status in statuses
}


def _task_sort_value(row: Row, field: TaskSortField) -> str | int | float | datetime | None:
    if field == "duration_ms":
        start = _coerce_utc(row.started_at)
        end = _coerce_utc(row.ended_at)
        return (end - start).total_seconds() * 1000 if start and end and end >= start else None
    value = getattr(row, "name" if field == "task_name" else field)
    return value.casefold() if isinstance(value, str) else value


def get_scheduler_overview(
    db: Session,
    days: int = 7,
    limit: int = 50,
    offset: int = 0,
    status_group: TaskStatusGroup = "all",
    search: str = "",
    sort_by: TaskSortField = "created_at",
    sort_dir: TaskSortDirection = "desc",
    trade_date: str | None = None,
) -> dict[str, Any]:
    """返回调度中心全景视图。"""
    now = utc_now()
    since = now - timedelta(days=days)

    # Freeze the execution fields and step counts in one statement before aggregating or paging.
    window = db.execute(
        select(
            TaskRun.id, TaskRun.name, TaskRun.task_type, TaskRun.created_at, TaskRun.status,
            TaskRun.current_stage, TaskRun.trade_date,
            task_instant(db, TaskRun.started_at).label("started_at"),
            task_instant(db, TaskRun.ended_at).label("ended_at"),
            TaskRun.error_summary, TaskRun.progress, TaskRun.snapshot_id,
            func.count(TaskStep.id).label("step_count"),
        )
        .outerjoin(TaskStep, TaskStep.task_run_id == TaskRun.id)
        .where(TaskRun.created_at.between(since, now))
        .group_by(TaskRun.id)
        .order_by(TaskRun.created_at.desc(), TaskRun.id.desc())
    ).all()
    stats = _build_task_stats(window, now)
    category_stats = _build_category_stats(window)
    try:
        daily_summary = _build_daily_summary(window)
    except Exception as exc:
        logger.exception("Scheduler daily summary unavailable")
        if isinstance(exc, SQLAlchemyError):
            db.rollback()
        daily_summary = None

    # The DAG selects a business date, which can differ from the Beijing creation
    # date in daily_summary. Select before pagination, using the same read.
    matches = [row for row in window if row.trade_date == trade_date] if trade_date else window
    if status_group != "all":
        matches = [row for row in matches if _TASK_GROUP.get(row.status) == status_group]
    needle = search.strip().casefold()
    if needle:
        matches = [
            row for row in matches
            if any(needle in value.casefold() for value in (
                str(row.id), row.name, row.task_type or "", row.trade_date or "", _REPORT_TASK_NAMES.get(row.task_type, "")
            ))
        ]
    if (sort_by, sort_dir) != ("created_at", "desc"):
        descending = sort_dir == "desc"

        def sort_key(row: Row):
            value = _task_sort_value(row, sort_by)
            # Keep missing values last and preserve snapshot order for ties.
            return (value is not None if descending else value is None, value)

        matches = sorted(matches, key=sort_key, reverse=descending)
    runs = [_serialize_run(row, step_count=row.step_count) for row in matches[offset:offset + limit]]
    source_candidate_runs = (
        db.query(TaskRun)
        .options(*_task_load_options(db))
        .order_by(TaskRun.created_at.desc())
        .limit(max(limit * 8, 400))
        .all()
    )

    # 3. 数据源状态
    source_status = _get_data_source_status(db)

    # 4. Dagster 调度状态（活动调度唯一事实源）
    cron_jobs, cron_jobs_error = _get_dagster_schedule_status()

    # 5. 产出物摘要
    artifacts_summary = _get_artifacts_summary()

    # 7. 快讯持久化统计
    flash_stats = _get_flash_stats()
    input_source_matrix = _build_input_source_matrix(source_candidate_runs)
    input_source_summary = _summarize_input_source_matrix(input_source_matrix)

    missing_sections = []
    if stats is None:
        missing_sections.append("task_stats")
    if daily_summary is None:
        missing_sections.append("daily_summary")
    if source_status is None:
        missing_sections.append("data_sources")
    if artifacts_summary is None:
        missing_sections.append("artifacts")
    if flash_stats is None:
        missing_sections.append("flash_stats")

    return {
        "overview_source": "api",
        "data_completeness": "partial" if missing_sections else "complete",
        "missing_sections": missing_sections,
        "generated_at": now.isoformat(),
        "period_days": days,
        "summary": {
            "total_runs": stats["total"] if stats is not None else None,
            "returned_runs": len(runs),
            "today_runs": stats["today"] if stats is not None else None,
            "other_count": stats["other"] if stats is not None else None,
            "success_count": stats["success"] if stats is not None else None,
            "failed_count": stats["failed"] if stats is not None else None,
            "running_count": stats["running"] if stats is not None else None,
            "pending_count": stats["pending"] if stats is not None else None,
            "data_sources_ok": source_status["ok"] if source_status is not None else None,
            "data_sources_total": source_status["total"] if source_status is not None else None,
            "artifacts_today": artifacts_summary["today_count"] if artifacts_summary is not None else None,
            "flash_total": flash_stats.get("total", 0) if flash_stats is not None else None,
            "flash_key_events": flash_stats.get("key_events", 0) if flash_stats is not None else None,
            "flash_unanalyzed": flash_stats.get("unanalyzed_key_events", 0) if flash_stats is not None else None,
            "input_sources_connected": input_source_summary["connected"],
            "input_sources_data_only": input_source_summary["data_only"],
            "input_sources_waiting": input_source_summary["waiting"],
        },
        "task_runs": runs,
        "trade_dates": sorted({row.trade_date for row in window if row.trade_date}, reverse=True),
        "has_more": offset + len(runs) < len(matches),
        "offset": offset,
        "limit": limit,
        "filtered_total": len(matches),
        "node_bindings": _node_bindings(db, matrix=input_source_matrix, recent_runs=source_candidate_runs),
        "category_stats": category_stats,
        "daily_summary": daily_summary,
        "data_source_status": source_status,
        "cron_jobs": cron_jobs,
        "cron_jobs_source": "dagster",
        "cron_jobs_error": cron_jobs_error,
        "artifacts_summary": artifacts_summary,
        "flash_stats": flash_stats,
        "input_source_summary": input_source_summary,
        "input_source_matrix": input_source_matrix,
    }


def _build_task_stats(rows: Sequence[Row], now: datetime) -> dict[str, int]:
    stats = {"total": len(rows), "today": 0, "success": 0, "failed": 0, "running": 0, "pending": 0, "other": 0}
    today = now.astimezone(BEIJING).date()
    for row in rows:
        stats[_TASK_GROUP.get(row.status, "other")] += 1
        stats["today"] += _coerce_utc(row.created_at).astimezone(BEIJING).date() == today
    return stats


def _build_daily_summary(rows: Sequence[Row]) -> list[dict]:
    buckets: dict[str, dict[str, Any]] = {}
    for row in rows:
        day = _coerce_utc(row.created_at).astimezone(BEIJING).date().isoformat()
        bucket = buckets.setdefault(day, {"date": day, "total": 0, "success": 0, "failed": 0, "running": 0})
        bucket["total"] += 1
        group = _TASK_GROUP.get(row.status)
        if group in ("success", "failed", "running"):
            bucket[group] += 1
    return [buckets[day] for day in sorted(buckets, reverse=True)]


def _build_category_stats(rows: Sequence[Row]) -> dict[str, dict]:
    categories = {
        key: {**definition, "total": 0, "success": 0, "failed": 0}
        for key, definition in TASK_CATEGORIES.items()
    }
    for row in rows:
        bucket = categories[_classify_task(row.task_type)]
        bucket["total"] += 1
        group = _TASK_GROUP.get(row.status)
        if group in ("success", "failed"):
            bucket[group] += 1
    return categories


def _get_data_source_status(db: Session) -> dict | None:
    """从 data_source_status 表读取数据源健康度。"""
    try:
        with db.begin_nested():
            result = db.execute(
                text("SELECT status, COUNT(*) as cnt FROM data_source_status GROUP BY status")
            ).fetchall()
        status_map = {"ok": 0, "error": 0, "not_connected": 0, "total": 0}
        for row in result:
            status_str = str(row[0]) if row[0] else "unknown"
            cnt = int(row[1])
            status_map["total"] += cnt
            if status_str == "ok":
                status_map["ok"] += cnt
            elif status_str in ("error", "failed"):
                status_map["error"] += cnt
            elif status_str in ("not_connected", "unavailable"):
                status_map["not_connected"] += cnt
        return status_map
    except SQLAlchemyError:
        return None


def _dagster_timestamp_iso(value: Any) -> str | None:
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _get_dagster_schedule_status() -> tuple[list[dict[str, Any]], str | None]:
    """读取 Dagster schedule；失败时显式返回错误，不回退 Hermes 历史配置。"""
    dagster_url = os.getenv("DAGSTER_GRAPHQL_URL", "http://127.0.0.1:3333/graphql")
    variables = {
        "repositorySelector": {
            "repositoryName": os.getenv("DAGSTER_REPOSITORY_NAME", "__repository__"),
            "repositoryLocationName": os.getenv(
                "DAGSTER_REPOSITORY_LOCATION_NAME",
                "dagster_finance.definitions",
            ),
        }
    }
    try:
        response = httpx.post(
            dagster_url,
            json={"query": _DAGSTER_SCHEDULES_QUERY, "variables": variables},
            timeout=3.0,
        )
        response.raise_for_status()
        payload = response.json()
        graphql_errors = payload.get("errors") or []
        if graphql_errors:
            messages = [str(item.get("message") or "unknown GraphQL error") for item in graphql_errors]
            raise RuntimeError("; ".join(messages))

        result = (payload.get("data") or {}).get("schedulesOrError") or {}
        if result.get("__typename") != "Schedules":
            raise RuntimeError(str(result.get("message") or "Dagster schedules unavailable"))

        jobs: list[dict[str, Any]] = []
        for item in result.get("results") or []:
            state = item.get("scheduleState") or {}
            state_status = str(state.get("status") or "UNKNOWN").upper()
            enabled = state_status == "RUNNING"
            last_run = next(iter(state.get("runs") or []), {})
            future_tick = next(iter((item.get("futureTicks") or {}).get("results") or []), {})
            next_tick_at = _dagster_timestamp_iso(future_tick.get("timestamp"))
            cron_schedule = str(item.get("cronSchedule") or "")
            jobs.append(
                {
                    "job_id": str(item.get("name") or state.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "schedule": {
                        "kind": "cron",
                        "expr": cron_schedule,
                        "display": cron_schedule,
                    },
                    "enabled": enabled,
                    "last_run_at": _dagster_timestamp_iso(last_run.get("creationTime")),
                    "last_status": (
                        map_dagster_status_to_task_status(last_run.get("status"))
                        if last_run.get("status")
                        else None
                    ),
                    "next_run_at": next_tick_at if enabled else None,
                    "source": "dagster",
                    "status": state_status,
                    "pipeline_name": str(item.get("pipelineName") or ""),
                    "execution_timezone": item.get("executionTimezone"),
                    "next_tick_at": next_tick_at,
                }
            )
        return jobs, None
    except Exception as exc:
        return [], f"Dagster schedule query failed: {exc}"


def _get_artifacts_summary() -> dict | None:
    """获取产出物摘要。"""
    try:
        from pathlib import Path
        from apps.api.services._storage import _PROJECT_ROOT
        from apps.runtime.storage_paths import configured_storage_root
        storage = configured_storage_root() or _PROJECT_ROOT / "storage"
        if not storage.is_dir():
            return None
        today = utc_now().strftime("%Y-%m-%d")

        def count_files(dirpath: Path, pattern: str) -> int:
            import glob
            return len(glob.glob(str(dirpath / pattern), recursive=True))

        return {
            "today_count": count_files(storage / "raw" / "*" / today, "**/*"),
            "recent_outputs": _list_recent_outputs(storage),
        }
    except OSError:
        return None


def _get_flash_stats() -> dict[str, Any] | None:
    """获取 Jin10 快讯持久化统计。"""
    try:
        from database.models.engine import SessionLocal
        from apps.scheduler.flash_persistence import get_flash_stats
        with SessionLocal() as session:
            return get_flash_stats(session)
    except Exception:
        return None


def _list_recent_outputs(storage_dir) -> list[dict]:
    """列出最近的产出文件。"""
    import glob
    from pathlib import Path
    outputs = []
    for pattern in ["storage/outputs/**/*.md", "storage/outputs/**/*.json"]:
        files = glob.glob(str(storage_dir.parent / pattern), recursive=True)
        for f in sorted(files, reverse=True)[:10]:
            p = Path(f)
            try:
                mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
                outputs.append({
                    "path": f.replace(str(storage_dir.parent) + "/", ""),
                    "name": p.name,
                    "updated_at": mtime.isoformat(),
                    "size": p.stat().st_size,
                })
            except OSError:
                pass
    return outputs[:20]


def _serialize_run(run: TaskRun | Row, *, step_count: int | None = None) -> dict[str, Any]:
    """序列化 TaskRun 为前端可用的字典。"""
    return {
        "run_id": str(run.id),
        "task_name": run.name,
        "task_type": run.task_type or "unknown",
        "report_label": _REPORT_TASK_NAMES.get(run.task_type),
        "category": _classify_task(run.task_type),
        "status": run.status.value if hasattr(run.status, "value") else str(run.status),
        "current_stage": run.current_stage,
        "trade_date": run.trade_date,
        "started_at": _coerce_utc(run.started_at).astimezone(BEIJING).isoformat() if run.started_at else None,
        "ended_at": _coerce_utc(run.ended_at).astimezone(BEIJING).isoformat() if run.ended_at else None,
        "error_summary": run.error_summary,
        "progress": run.progress,
        "step_count": len(run.steps) if step_count is None else step_count,
        "snapshot_id": run.snapshot_id,
    }


def _task_match_text(run: TaskRun) -> str:
    parts = [
        run.task_type or "",
        run.name or "",
        run.current_stage or "",
    ]
    return " ".join(parts).lower()


def _step_match_text(run: TaskRun, step: Any) -> str:
    parts = [
        run.task_type or "",
        run.name or "",
        getattr(step, "name", "") or "",
        getattr(step, "stage", "") or "",
        getattr(step, "task_kind", "") or "",
    ]
    return " ".join(parts).lower()


def _matched_task_labels(run: TaskRun, expected_task_types: list[str]) -> list[str]:
    if not expected_task_types:
        return []

    matched_labels: list[str] = []
    run_haystack = _task_match_text(run)
    if any(pattern in run_haystack for pattern in expected_task_types):
        for candidate in (run.task_type, run.name, run.current_stage):
            label = str(candidate or "").strip()
            if label:
                matched_labels.append(label)
                break

    for step in run.steps or []:
        haystack = _step_match_text(run, step)
        if not any(pattern in haystack for pattern in expected_task_types):
            continue
        for candidate in (step.name, step.stage, step.task_kind):
            label = str(candidate or "").strip()
            if label and label not in matched_labels:
                matched_labels.append(label)
                break

    return matched_labels


def _expected_task_patterns(source: dict[str, Any]) -> tuple[str, ...]:
    source_key = str(source.get("source_key") or "")
    source_group = str(source.get("source_group") or "")
    explicit = _SOURCE_TASK_PATTERNS.get(source_key)
    if explicit:
        return explicit
    return _DEFAULT_SOURCE_TASK_PATTERNS.get(source_group, ())


def _source_latest_update_time(source: dict[str, Any]) -> str | None:
    metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
    latest_raw_ref = metadata.get("latest_raw_ref") if isinstance(metadata.get("latest_raw_ref"), dict) else {}
    candidates = [
        source.get("latest_raw_time"),
        source.get("latest_parsed_time"),
        metadata.get("latest_artifact_mtime"),
        latest_raw_ref.get("published_at"),
        metadata.get("latest_health_at"),
    ]
    parsed = [dt for dt in (_coerce_utc(value) for value in candidates) if dt is not None]
    if not parsed:
        return None
    latest = max(parsed)
    if latest.tzinfo is None:
        latest = latest.replace(tzinfo=timezone.utc)
    return latest.isoformat()


def _source_latest_artifact(source: dict[str, Any]) -> str | None:
    metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
    latest_raw_ref = metadata.get("latest_raw_ref") if isinstance(metadata.get("latest_raw_ref"), dict) else {}
    for candidate in (
        latest_raw_ref.get("path"),
        latest_raw_ref.get("file_path"),
        latest_raw_ref.get("url"),
        metadata.get("latest_raw_url"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    artifact_layers = metadata.get("artifact_layers")
    if isinstance(artifact_layers, list):
        for candidate in artifact_layers:
            if isinstance(candidate, str) and candidate.strip():
                return candidate
    return None


def _source_has_data_evidence(source: dict[str, Any], latest_update_time: str | None, latest_artifact: str | None) -> bool:
    return bool(
        source.get("raw_ingested")
        or source.get("parsed")
        or source.get("analysis_ready")
        or latest_update_time
        or latest_artifact
    )


def _build_input_source_matrix(candidate_runs: list[TaskRun]) -> list[dict[str, Any]]:
    source_payload = get_data_source_statuses()
    sources = source_payload.get("sources", [])
    matrix: list[dict[str, Any]] = []

    for source in sources:
        if not isinstance(source, dict):
            continue
        metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
        expected_task_types = list(_expected_task_patterns(source))
        matched_runs: list[tuple[TaskRun, list[str]]] = []
        for run in candidate_runs:
            matched_labels = _matched_task_labels(run, expected_task_types)
            if matched_labels:
                matched_runs.append((run, matched_labels))
        recent_task_types: list[str] = []
        for _, labels in matched_runs:
            for label in labels:
                if label and label not in recent_task_types:
                    recent_task_types.append(label)
                if len(recent_task_types) >= 4:
                    break
            if len(recent_task_types) >= 4:
                break

        latest_task = matched_runs[0][0] if matched_runs else None
        latest_update_time = _source_latest_update_time(source)
        latest_artifact = _source_latest_artifact(source)
        has_data_evidence = _source_has_data_evidence(source, latest_update_time, latest_artifact)
        currently_configured = bool(source.get("configured")) and str(source.get("status") or "") != "disabled"
        task_log_status = (
            "waiting"
            if not currently_configured
            else "connected"
            if latest_task
            else "data_only"
            if has_data_evidence
            else "waiting"
        )

        if not currently_configured and str(source.get("status") or "") == "disabled":
            task_log_label = "当前已禁用，保留历史任务与数据记录"
        elif not currently_configured:
            task_log_label = "当前未配置，保留历史任务与数据记录"
        elif task_log_status == "connected":
            task_log_label = "任务与日志已接入"
        elif task_log_status == "data_only":
            task_log_label = "仅数据接入，缺任务日志"
        else:
            task_log_label = "等待接入"

        notes_parts = [
            str(source.get("gating_reason") or "").strip(),
            str((metadata.get("runtime_control") or {}).get("reason") or "").strip(),
            str(metadata.get("notes") or "").strip(),
        ]
        notes = "；".join(part for part in notes_parts if part)

        matrix.append(
            {
                "source_key": source.get("source_key"),
                "source_label": metadata.get("frontend_label") or source.get("source_name") or source.get("source_key"),
                "source_name": source.get("source_name"),
                "source_group": source.get("source_group"),
                "source_type": source.get("source_type"),
                "access_method": source.get("access_method"),
                "status": source.get("status"),
                "health_state": source.get("health_state") or metadata.get("health_state"),
                "readiness_state": source.get("readiness_state"),
                "gate_state": source.get("gate_state"),
                "gating_reason": source.get("gating_reason"),
                "configured": bool(source.get("configured")),
                "raw_ingested": bool(source.get("raw_ingested")),
                "parsed": bool(source.get("parsed")),
                "analysis_ready": bool(source.get("analysis_ready")),
                "latest_update_time": latest_update_time,
                "latest_artifact": latest_artifact,
                "expected_task_types": expected_task_types,
                "recent_task_types": recent_task_types,
                "task_log_status": task_log_status,
                "task_log_label": task_log_label,
                "latest_task_run": _serialize_run(latest_task) if latest_task else None,
                "polling_strategy": metadata.get("polling_strategy"),
                "database_tables": metadata.get("database_tables"),
                "notes": notes or None,
            }
        )

    return matrix


def _summarize_input_source_matrix(matrix: list[dict[str, Any]]) -> dict[str, int]:
    summary = {"total": len(matrix), "connected": 0, "data_only": 0, "waiting": 0}
    for item in matrix:
        status = str(item.get("task_log_status") or "")
        if status in summary:
            summary[status] += 1
    return summary
