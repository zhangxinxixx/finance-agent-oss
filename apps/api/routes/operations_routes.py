"""Operations overview routes extracted from the main FastAPI entrypoint."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from apps.api.services.dashboard_service import get_dashboard_overview, get_dashboard_summary
from apps.api.services.daily_pipeline_map import read_pipeline_day
from apps.api.services.scheduler_activity import read_activity
from apps.api.services.task_service import list_recent_tasks
from apps.api.services.scheduler_service import (
    TaskSortDirection,
    TaskSortField,
    TaskStatusGroup,
    get_scheduler_node,
    get_scheduler_overview,
)
from database.models.engine import get_db

router = APIRouter()


@router.get("/api/tasks")
def api_tasks(limit: int = 20):
    """列出最近的任务。"""
    return {"tasks": list_recent_tasks(min(limit, 100))}


@router.get("/api/scheduler/activity")
def api_scheduler_activity(db: Session = Depends(get_db)):
    """Read execution records independently of whether a schedule is enabled."""
    return read_activity(db)


@router.get("/api/scheduler/overview")
def api_scheduler_overview(
    days: int = 7,
    limit: Annotated[int, Query(ge=0)] = 50,
    db: Session = Depends(get_db),
    offset: Annotated[int, Query(ge=0)] = 0,
    status_group: TaskStatusGroup = "all",
    search: str = "",
    sort_by: TaskSortField = "created_at",
    sort_dir: TaskSortDirection = "desc",
    trade_date: date | None = None,
):
    """调度中心全景视图，任务运行在过滤和排序后分页。"""
    return get_scheduler_overview(
        db, days=min(days, 90), limit=min(limit, 200), offset=offset, status_group=status_group, search=search,
        sort_by=sort_by, sort_dir=sort_dir, trade_date=trade_date.isoformat() if trade_date else None,
    )


@router.get("/api/scheduler/day-map")
def api_scheduler_day_map(day: date, db: Session = Depends(get_db)):
    """按北京时间查询执行记录，调度配置单列当前观测时点。"""
    return read_pipeline_day(db, day)


@router.get("/api/scheduler/nodes/{node_id}")
def api_scheduler_node(node_id: str, db: Session = Depends(get_db)):
    detail = get_scheduler_node(db, node_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Scheduler node not found")
    return detail


@router.post("/api/scheduler/run-all-collectors", deprecated=True, responses={410: {"description": "旧采集入口已停用"}})
def api_run_all_collectors():
    """旧线程采集入口的兼容响应；采集统一由正式任务流程执行。"""
    raise HTTPException(status_code=410, detail={
        "code": "manual_collection_retired",
        "message": "旧批量采集入口已停用，请通过正式盘前流程创建可追溯的采集任务。",
        "preflight_url": "/api/tasks/premarket/preflight",
        "run_url": "/api/tasks/premarket",
    })


@router.get("/api/dashboard/overview")
def api_dashboard_overview(include_live_context: bool = True):
    """返回首页所需的风险、报告、市场阶段和策略状态。"""
    return get_dashboard_overview(include_live_context=include_live_context)


@router.get("/api/dashboard/summary")
def api_dashboard_summary(compact: bool = False):
    """返回 Dashboard 聚合摘要。"""
    return get_dashboard_overview() if compact else get_dashboard_summary()
