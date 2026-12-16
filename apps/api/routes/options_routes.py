"""Options routes extracted from the main FastAPI entrypoint."""

from __future__ import annotations

from datetime import date as CalendarDate
from functools import wraps
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from apps.api.services.options_service import (
    CmeOptionsReadError,
    get_options_report_md,
    get_options_decision,
    get_options_snapshot,
    get_options_snapshot_with_observation,
    get_options_visual_report_html,
    list_options_report_dates,
)
from apps.api.services.options_observation_service import (
    get_options_display_snapshot,
    get_options_display_dates,
)
from database.models.engine import get_db
from apps.api.services.options_expiry_projection import with_active_expiries
from apps.api.services.options_chain_service import get_options_chain
from apps.api.services.options_quality_service import get_options_quality_context
from apps.api.schemas.cme_quality import CmeQualityContextV1
from database.queries.warehouse_cme import WarehouseCmeReadError

router = APIRouter()


_NOT_FOUND = {"reason": "publication_missing", "message": "未找到已发布的 CME 文档。"}


def _read_errors(handler):
    @wraps(handler)
    def read(*args, **kwargs):
        try:
            return handler(*args, **kwargs)
        except CmeOptionsReadError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from None
        except WarehouseCmeReadError:
            error = CmeOptionsReadError("source_not_ready")
            raise HTTPException(status_code=error.status_code, detail=error.detail()) from None
    return read


def _date_text(value: CalendarDate | str | None) -> str | None:
    # FastAPI validates calendar dates; keep service callers' ISO-string API.
    return value.isoformat() if isinstance(value, CalendarDate) else value


@router.get("/api/options/snapshot")
@_read_errors
def api_options_snapshot(date: CalendarDate | None = None, db: Session = Depends(get_db),
                         include_observation_fallback: bool = False):
    """返回 CME 期权分析 JSON snapshot。不传 date 则返回最新。"""
    date_str = _date_text(date)
    reader = get_options_snapshot_with_observation if include_observation_fallback else get_options_snapshot
    data = reader(date_str, db=db)
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return with_active_expiries(data)


@router.get("/api/options/chain")
@_read_errors
def api_options_chain(
    date: CalendarDate | None = None,
    expiry: str | None = None,
    side: Literal["ALL", "CALL", "PUT"] = "ALL",
    strike_min: int | None = None,
    strike_max: int | None = None,
    sort_by: Literal["strike", "total_oi", "delta_oi", "volume", "wall_score", "gex"] = "strike",
    sort_dir: Literal["asc", "desc"] = "asc",
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    include_observation_fallback: bool = False,
    db: Session = Depends(get_db),
):
    """Read merged strikes in the displayed bulletin's active expiry window."""
    if strike_min is not None and strike_max is not None and strike_min > strike_max:
        raise HTTPException(status_code=422, detail="strike_min must not exceed strike_max")
    data = get_options_chain(_date_text(date), expiry=expiry, side=side, strike_min=strike_min,
                             strike_max=strike_max, sort_by=sort_by, sort_dir=sort_dir,
                             page=page, limit=limit, db=db, include_observation_fallback=include_observation_fallback)
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return data


@router.get("/api/options/decision")
@_read_errors
def api_options_decision(
    date: CalendarDate | None = None,
    lookback_days: int = Query(default=5, ge=1, le=20),
    db: Session = Depends(get_db),
):
    """Return the stable, read-only CME options decision ViewModel."""
    data = get_options_decision(
        _date_text(date),
        lookback_days=lookback_days,
        db=db,
        allow_archived_parse=False,
    )
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return data


@router.get("/api/options/report")
@_read_errors
def api_options_report(date: CalendarDate | None = None, db: Session = Depends(get_db)):
    """返回 CME 期权分析 Markdown 报告原文。"""
    md = get_options_report_md(_date_text(date), db=db)
    if md is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return {"content": md, "format": "markdown"}


@router.get("/api/options/dates")
@_read_errors
def api_options_dates(db: Session = Depends(get_db)):
    """列出近30天登记的发布候选日期；具体可用性由读取接口核验。"""
    return {"dates": list_options_report_dates(db=db)}


@router.get("/api/options/visual-report/latest")
@_read_errors
def api_options_visual_report_latest(db: Session = Depends(get_db)):
    """返回最新 CME visual report HTML。"""
    data = get_options_visual_report_html(db=db)
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return data


@router.get("/api/options/visual-report")
@_read_errors
def api_options_visual_report(date: CalendarDate | None = None, run_id: str | None = None, db: Session = Depends(get_db)):
    """按日期/run_id 返回 CME visual report HTML。"""
    data = get_options_visual_report_html(_date_text(date), run_id, db=db)
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return data


@router.get("/api/options/observations")
@_read_errors
def api_options_observations(date: CalendarDate | None = None, db: Session = Depends(get_db)):
    """Read typed observations independently of research publication eligibility."""
    data = get_options_display_snapshot(_date_text(date), db=db)
    if data is None:
        raise HTTPException(status_code=404, detail={"reason": "observation_missing", "message": "未找到 CME 公告观测。"})
    return with_active_expiries(data)


@router.get("/api/options/observation-dates")
@_read_errors
def api_options_observation_dates(db: Session = Depends(get_db)):
    return {"dates": get_options_display_dates(db=db)}


@router.get("/api/options/quality", response_model=CmeQualityContextV1)
@_read_errors
def api_options_quality(
    date: CalendarDate,
    snapshot_id: str = Query(min_length=1),
    record_kind: Literal["research", "observation"] = Query(),
    db: Session = Depends(get_db),
):
    """Return saved quality metadata for the exact snapshot already displayed."""
    data = get_options_quality_context(
        date.isoformat(), snapshot_id, record_kind, db=db
    )
    if data is None:
        reason = "publication_missing" if record_kind == "research" else "observation_missing"
        message = ("未找到已发布的 CME 文档。" if record_kind == "research"
                   else "未找到 CME 公告观测。")
        raise HTTPException(status_code=404, detail={"reason": reason, "message": message})
    return data
