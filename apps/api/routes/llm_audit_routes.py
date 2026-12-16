"""Read-only LLM call audit routes."""

from __future__ import annotations

from datetime import date
import os
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy.orm import Session

from apps.api.local_access import is_local_request
from apps.api.schemas.llm_audit import LLMAuditDetail, LLMAuditListResponse
from apps.api.services.llm_audit_service import get_llm_audit_view, list_llm_audit_view
from apps.api.services.daily_pipeline_map import read_day_calls
from database.models.engine import get_db

router = APIRouter()


def require_audit_reader(
    request: Request,
    x_finance_audit_token: str | None = Header(default=None, alias="X-Finance-Audit-Token"),
) -> None:
    expected = os.getenv("FINANCE_AGENT_AUDIT_READER_TOKEN", "").strip()
    if not expected:
        if is_local_request(request):
            return
        raise HTTPException(
            status_code=503,
            detail="LLM audit access requires FINANCE_AGENT_AUDIT_READER_TOKEN for non-local clients",
        )
    if not x_finance_audit_token or not secrets.compare_digest(x_finance_audit_token.encode(), expected.encode()):
        raise HTTPException(status_code=403, detail="LLM audit reader permission required")


@router.get("/api/scheduler/day-calls")
def api_scheduler_day_calls(day: date, _audit_reader: None = Depends(require_audit_reader), db: Session = Depends(get_db)):
    """同日模型调用摘要。保留审计读权限，不返回消息、上下文或模型回答。"""
    return read_day_calls(db, day)


@router.get("/api/llm/audits", response_model=LLMAuditListResponse)
def api_llm_audits(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    status: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    caller: str | None = None,
    run_id: str | None = None,
    report_id: str | None = None,
    trade_date: date | None = None,
    _audit_reader: None = Depends(require_audit_reader),
    db: Session = Depends(get_db),
) -> LLMAuditListResponse:
    return list_llm_audit_view(
        db,
        limit=limit,
        offset=offset,
        status=status,
        provider=provider,
        model=model,
        caller=caller,
        run_id=run_id,
        report_id=report_id,
        trade_date=trade_date,
    )


@router.get("/api/llm/audits/{audit_id}", response_model=LLMAuditDetail)
def api_llm_audit_detail(
    audit_id: str,
    include_content: bool = Query(False),
    _audit_reader: None = Depends(require_audit_reader),
    db: Session = Depends(get_db),
) -> LLMAuditDetail:
    payload = get_llm_audit_view(db, audit_id, include_content=include_content)
    if payload is None:
        raise HTTPException(status_code=404, detail="LLM audit record not found")
    return payload
