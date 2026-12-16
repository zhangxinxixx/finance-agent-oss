"""Agent analysis read routes."""

from __future__ import annotations

from datetime import date as date_type
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func

from apps.api.services.agent_analysis_service import (
    build_agent_analysis_inspection,
    build_agent_analysis_response,
    empty_agent_analysis,
)

router = APIRouter()


@router.get("/api/agent-analysis")
def api_agent_analysis_by_date(
    date: str | None = None,
    run_id: str | None = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
):
    """按日期返回 agent 分析结果（省略 date 时返回最新交易日）。"""
    from database.models.analysis import AgentOutput
    from database.models.engine import SessionLocal

    with SessionLocal() as db:
        if date:
            try:
                target_date = date_type.fromisoformat(date)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Invalid date format: {date}")
        else:
            latest = db.query(func.max(AgentOutput.trade_date)).scalar()
            if not latest:
                return empty_agent_analysis()
            target_date = latest

        return build_agent_analysis_response(db, target_date, run_id=run_id, limit=limit)


@router.get("/api/agent-analysis/inspect")
def api_agent_analysis_inspect(
    date: str | None = None,
    run_id: str | None = None,
):
    """返回 Agent 分析的 prompt/input/output 只读检查视图。"""
    from database.models.analysis import AgentOutput
    from database.models.engine import SessionLocal

    with SessionLocal() as db:
        if date:
            try:
                target_date = date_type.fromisoformat(date)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Invalid date format: {date}")
        else:
            latest = db.query(func.max(AgentOutput.trade_date)).scalar()
            if not latest:
                return {
                    "trade_date": None,
                    "run_id": run_id,
                    "snapshot_id": None,
                    "agents": [],
                    "source": "agent_outputs",
                }
            target_date = latest

        return build_agent_analysis_inspection(db, target_date, run_id=run_id)
