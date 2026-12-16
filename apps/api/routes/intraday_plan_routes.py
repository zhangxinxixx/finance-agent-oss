"""Intraday plan ADS routes and the separate post-trade journal command."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from apps.api.schemas.intraday_plan import (
    IntradayAblationReportResponse,
    IntradayPlanByDayResponse,
    IntradayPlanLatestResponse,
    ManualJournalRequest,
    ManualJournalResponse,
)
from apps.api.services.intraday_plan_service import (
    get_intraday_ablation_report,
    get_intraday_plan_by_day,
    get_intraday_plan_latest,
    record_manual_journal_entry,
)
from database.models.engine import get_db

router = APIRouter(prefix="/api/intraday-plan", tags=["intraday-plan"])


def _read_session(db: Session = Depends(get_db)) -> Session:
    # Each HTTP read sees one committed batch and ledger, including when a
    # scheduled writer advances to the next slot between the SELECTs.
    if db.get_bind().dialect.name == "postgresql":
        db.connection(execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True})
    return db


@router.get("/latest", response_model=IntradayPlanLatestResponse)
def latest(asset: Literal["XAUUSD"] = "XAUUSD", db: Session = Depends(_read_session)):
    return get_intraday_plan_latest(db, asset=asset)


@router.get("/by-day", response_model=IntradayPlanByDayResponse)
def by_day(strategy_day: date, asset: Literal["XAUUSD"] = "XAUUSD", db: Session = Depends(_read_session)):
    return get_intraday_plan_by_day(db, asset=asset, strategy_day=strategy_day)


@router.get("/ablation-report", response_model=IntradayAblationReportResponse)
def ablation_report(asset: Literal["XAUUSD"] = "XAUUSD", days: int = Query(20, ge=1)):
    return get_intraday_ablation_report(asset=asset, days=days)


@router.post("/manual-journal", response_model=ManualJournalResponse)
def manual_journal(payload: ManualJournalRequest, db: Session = Depends(get_db)):
    entry = record_manual_journal_entry(db, opportunity_id=payload.opportunity_id, payload=payload)
    if entry is None:
        raise HTTPException(status_code=404, detail="simulated_position_not_found")
    return entry
