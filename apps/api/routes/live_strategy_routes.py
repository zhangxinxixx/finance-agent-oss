"""Read-only live strategy, accepted cards and calibration sample routes."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from apps.api.schemas.strategy import LiveStrategyLatestResponse, LiveStrategyRecomputePreviewResponse, StrategyAssetListResponse
from apps.api.services.live_strategy_recompute_service import (
    LiveStrategyRecomputePreviewQueryError,
    preview_live_strategy_recompute,
)
from apps.api.services.live_strategy_service import (
    LiveStrategyHistoryQueryError,
    LiveStrategyHistoryStorageError,
    get_live_strategy_history,
    get_live_strategy_latest,
)
from apps.api.services.report_strategy_service import (
    get_strategy_card,
    get_strategy_card_by_id,
    get_strategy_card_latest,
    get_strategy_card_read_model_latest,
    list_strategy_assets,
    list_strategy_cards,
)
from apps.api.services.session_strategy import get_session_strategy
from database.models.engine import get_db


router = APIRouter()


@router.get("/api/live-strategy/session-pa")
def api_session_strategy(report_id: str | None = Query(default=None, min_length=1), db: Session = Depends(get_db)):
    """Conditional research, independent of the executable strategy and ledger."""
    try:
        view = get_session_strategy(db, report_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="本期策略快照校验失败") from exc
    if report_id is not None and view is None:
        raise HTTPException(status_code=404, detail="本期没有可核验的短线策略")
    return view


@router.get("/api/live-strategy/latest", response_model=LiveStrategyLatestResponse)
def api_live_strategy_latest(
    asset: Literal["XAUUSD"] = Query(default="XAUUSD"),
    db: Session = Depends(get_db),
):
    """Return the deterministic, read-only XAUUSD live strategy ViewModel."""
    return get_live_strategy_latest(asset=asset, db=db, include_result_identity=True)


@router.get("/api/live-strategy/history")
def api_live_strategy_history(
    asset: str = Query(default="XAUUSD"),
    limit: int = Query(default=20),
):
    """Return immutable, read-only XAUUSD strategy versions, newest first."""
    try:
        return get_live_strategy_history(asset=asset, limit=limit)
    except LiveStrategyHistoryQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LiveStrategyHistoryStorageError as exc:
        raise HTTPException(status_code=500, detail="Live strategy history artifacts are invalid") from exc


@router.get(
    "/api/live-strategy/recompute-preview",
    response_model=LiveStrategyRecomputePreviewResponse,
)
def api_live_strategy_recompute_preview(
    event_id: str = Query(...),
    db: Session = Depends(get_db),
):
    """Preview an event-gated strategy recompute without persisting it."""
    try:
        return preview_live_strategy_recompute(event_id=event_id, db=db)
    except LiveStrategyRecomputePreviewQueryError as exc:
        raise HTTPException(status_code=422, detail="invalid event_id") from exc


@router.get("/api/strategy-card/latest")
def api_strategy_card_latest():
    """返回最新的 strategy_card.json + strategy_card.md。"""
    data = get_strategy_card_latest()
    if data is None:
        raise HTTPException(status_code=404, detail="Strategy card not found")
    return data


@router.get("/api/strategy-card")
def api_strategy_card(date: str, run_id: str):
    """按日期和 run_id 返回 strategy_card.json + strategy_card.md。"""
    data = get_strategy_card(date=date, run_id=run_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Strategy card not found")
    return data


@router.get("/api/strategy-cards")
def api_strategy_cards(asset: str = "XAUUSD", limit: int = 20):
    """返回策略卡摘要列表，按最新日期排序。"""
    return list_strategy_cards(asset=asset, limit=limit)


@router.get("/api/strategy-cards/assets", response_model=StrategyAssetListResponse)
def api_strategy_card_assets() -> StrategyAssetListResponse:
    """返回可用于策略校准的资产列表与样本规模。"""
    return list_strategy_assets()


@router.get("/api/strategy-cards/latest")
def api_strategy_cards_latest(asset: str = "XAUUSD"):
    """返回最新策略卡详情（复数 read model）。"""
    data = get_strategy_card_read_model_latest(asset=asset)
    if data is None:
        raise HTTPException(status_code=404, detail="Strategy card not found")
    return data


@router.get("/api/strategy-cards/{strategy_card_id}")
def api_strategy_card_detail(strategy_card_id: str, asset: str = "XAUUSD"):
    """按 strategy_card_id / run_id / snapshot_id 返回策略卡详情。"""
    data = get_strategy_card_by_id(strategy_card_id, asset=asset)
    if data is None:
        raise HTTPException(status_code=404, detail="Strategy card not found")
    return data
