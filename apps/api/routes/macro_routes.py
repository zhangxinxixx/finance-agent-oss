"""Market macro ADS routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.services.macro_service import MacroReadError, get_market_macro_latest
from database.models.engine import get_db

router = APIRouter()


@router.get("/api/market/macro/latest")
def api_market_macro_latest():
    """独立市场宏观发布；不借用研究报告身份。"""
    try:
        data = get_market_macro_latest()
    except MacroReadError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"reason": exc.reason}) from None
    if data is None:
        raise HTTPException(status_code=404, detail="Macro snapshot not found")
    return data


def _liquidity_view(db: Session, *, research_first: bool):
    from apps.api.services.liquidity_read_model_service import (
        LiquidityReadError,
        get_liquidity_read_model,
    )

    try:
        return get_liquidity_read_model(db, research_first=research_first)
    except LiquidityReadError as exc:
        status_code = exc.status_code
        raise HTTPException(status_code=status_code, detail={"reason": exc.reason}) from None
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail={"reason": "database_unavailable"}) from None


@router.get("/api/market/macro/liquidity/latest")
def api_market_macro_liquidity_latest(db: Session = Depends(get_db)):
    """市场宏观流动性观察；不借用研究报告身份。"""

    return _liquidity_view(db, research_first=False)
