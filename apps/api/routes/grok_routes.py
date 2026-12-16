"""Read-only supplemental news and translation receipts."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.services.grok_alert_service import list_grok_alerts, list_pending_grok_translations
from database.models.engine import get_db

router = APIRouter()


@router.get("/api/news/grok/alerts")
def api_grok_alerts(
    limit: int = Query(30, ge=1, le=100),
    content_kind: Literal["event", "institutional_view"] | None = Query(None),
    db: Session = Depends(get_db),
):
    """返回按发布时间排序的 Grok 候选线索或机构观点。"""
    try:
        return {"alerts": list_grok_alerts(db, limit=limit, content_kind=content_kind)}
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Grok alert store unavailable") from exc


@router.get("/api/news/grok/translations/pending")
def api_pending_grok_translations(limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db)):
    """返回已有采集回执中仍待 Grok 补译的发布项。"""
    try:
        return {"pending": list_pending_grok_translations(db, limit=limit)}
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Grok translation store unavailable") from exc
