"""Read-only research views over XAU linear perpetual observations."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from apps.api.services.gold_perp_service import gold_orderflow, gold_perp_history, latest_gold_perp, manual_gold_reading
from database.models.engine import get_db

router = APIRouter(prefix="/api/market/gold-perp", tags=["Gold perpetuals"])


def _utc(value):
    if value.utcoffset() is None:
        raise HTTPException(422, "timestamp requires a timezone")
    return value.astimezone(UTC)


def _as_of(as_of: datetime | None = None):
    now = datetime.now(UTC)
    cutoff = _utc(as_of) if as_of else now
    if cutoff > now:
        raise HTTPException(422, "as_of cannot be in the future")
    return cutoff


def _end(end: datetime | None = None, cutoff=Depends(_as_of)):
    if end is None:
        return None
    end = _utc(end)
    if end > cutoff:
        raise HTTPException(422, "end cannot be after as_of")
    return end


@router.get("/latest")
def latest(db: Session = Depends(get_db), cutoff=Depends(_as_of)):
    return latest_gold_perp(db, cutoff)


@router.get("/coinglass")
def coinglass(db: Session = Depends(get_db), cutoff=Depends(_as_of)):
    return manual_gold_reading(db, cutoff, kind="coinglass_reference", task_type="gold_perp_coinglass_reference")


@router.get("/gate-flow")
def gate_flow(db: Session = Depends(get_db), cutoff=Depends(_as_of)):
    return manual_gold_reading(db, cutoff, kind="gate_flow_24h", task_type="gold_perp_gate_window")


@router.get("/history")
def history(series: Literal["kline", "oi", "funding", "trade", "orderbook", "liquidation"],
            limit: int = Query(60, ge=1, le=1000), end=Depends(_end),
            db: Session = Depends(get_db), cutoff=Depends(_as_of)):
    return gold_perp_history(db, series, end=end, limit=limit, as_of=cutoff)


@router.get("/orderflow")
def orderflow(interval: Literal["1m", "5m", "15m"] = "15m", limit: int = Query(96, ge=1, le=384),
              end=Depends(_end), db: Session = Depends(get_db), cutoff=Depends(_as_of)):
    return gold_orderflow(db, as_of=cutoff, end=end, minutes=int(interval[:-1]), limit=limit)
