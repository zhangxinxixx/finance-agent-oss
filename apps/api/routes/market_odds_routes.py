"""External market odds read routes."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from apps.api.schemas.market_odds_evidence import (
    MarketOddsEvidenceViewModel,
    MarketOddsHistoryResponse,
)
from apps.api.services import _storage
from apps.api.services.report_market_odds_service import (
    list_report_market_odds_history,
    load_latest_report_market_odds_view,
    load_report_market_odds_view,
)

router = APIRouter()

_PROJECT_ROOT = _storage._PROJECT_ROOT
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ARTICLE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _resolve_storage_root() -> Path:
    if _PROJECT_ROOT != _storage._PROJECT_ROOT:
        return (_PROJECT_ROOT / "storage").resolve()
    return _storage.report_storage_root()


@router.get("/api/market-odds/external/latest", response_model=MarketOddsEvidenceViewModel)
def api_latest_external_market_odds():
    """Return the latest Jin10 external-odds read model for first-level monitoring."""
    view = load_latest_report_market_odds_view(storage_root=_resolve_storage_root())
    if view is None:
        raise HTTPException(status_code=404, detail="External market odds evidence not found")
    return view


@router.get("/api/market-odds/external/history", response_model=MarketOddsHistoryResponse)
def api_external_market_odds_history(limit: int = Query(20, ge=1, le=50)):
    """Return available external market odds snapshots in reverse chronological order."""
    return list_report_market_odds_history(storage_root=_resolve_storage_root(), limit=limit)


@router.get("/api/market-odds/external/snapshot", response_model=MarketOddsEvidenceViewModel)
def api_external_market_odds_snapshot(
    trade_date: str = Query(..., description="YYYY-MM-DD trade date"),
    article_id: str = Query(..., description="Article or bundle identifier"),
):
    """Return a specific historical external market odds snapshot by trade_date and article_id."""
    if not _DATE_RE.fullmatch(trade_date) or not _ARTICLE_ID_RE.fullmatch(article_id) or ".." in article_id:
        raise HTTPException(status_code=422, detail="Invalid trade_date or article_id")
    view = load_report_market_odds_view(
        storage_root=_resolve_storage_root(),
        trade_date=trade_date,
        article_id=article_id,
    )
    if view is None:
        raise HTTPException(status_code=404, detail="External market odds snapshot not found")
    return view
