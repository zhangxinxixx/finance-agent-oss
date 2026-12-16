"""Market monitor ADS routes."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database.models.engine import get_db
from apps.api.services.market_funds_structure_service import get_market_funds_summary, get_market_structure_summary
from apps.api.services.market_service import (
    get_market_monitor_history,
    get_market_monitor_overview,
)

router = APIRouter()


@router.get("/api/market/monitor")
def api_market_monitor():
    """返回市场监控页只读聚合视图。"""
    return get_market_monitor_overview()


@router.get("/api/market/monitor/history")
def api_market_monitor_history(limit: int = 30, timeframe: str = "1M", *,
                               start_date: date | None = None, end_date: date | None = None,
                               as_of: datetime | None = None, resolution: str = "native"):
    """30D/90D are inclusive calendar days; 1M/3M retain calendar-month bounds.

    Daily history uses observation dates; limit bounds legacy intraday bars only.
    """
    window = {key: value for key, value in {"start_date": start_date, "end_date": end_date,
                                           "as_of": as_of}.items() if value is not None}
    if resolution != "native":
        window["resolution"] = resolution
    try:
        return get_market_monitor_history(limit=limit, timeframe=timeframe, **window)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/market/candles")
def api_market_candles(asset: str = "XAUUSD", timeframe: str = "5m", limit: int = 500):
    """返回统一 K 线 read model，包含覆盖率、缺口和来源追踪。"""
    from apps.api.services.market_candle_service import get_market_candles

    return get_market_candles(asset=asset, timeframe=timeframe, limit=limit)


@router.get("/api/market/funds/summary")
def api_market_funds_summary(db: Session = Depends(get_db)):
    return get_market_funds_summary(db=db)


@router.get("/api/market/structure/summary")
def api_market_structure_summary():
    return get_market_structure_summary()
