"""Read-only XAUUSD structure research, plus an explicit replay."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from apps.api.services.xauusd_structure_service import (
    XauusdStructureQueryError,
    enqueue_structure_replay,
    get_structure_job,
    latest_structure,
)
from database.models.engine import get_db

router = APIRouter()


class StructureReplayBody(BaseModel):
    source_family: str
    confirm: str
    interpret: bool = False
    event_id: str | None = None
    evidence_hash: str | None = None
    as_of: datetime | None = None


@router.get("/api/xauusd-structure/latest")
def api_xauusd_structure_latest(
    asset: str = Query(default="XAUUSD"),
    source_family: str = Query(default="twelvedata_xauusd"),
    as_of: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
):
    """Return the stored structure read model. This route does not scan or call a model."""

    try:
        return latest_structure(asset=asset, source_family=source_family, db=db, as_of=as_of)
    except XauusdStructureQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/xauusd-structure/jobs/{job_id}")
def api_xauusd_structure_job(job_id: str, db: Session = Depends(get_db)):
    """Return one stored replay job. This route does not scan or call a model."""

    payload = get_structure_job(job_id=job_id, db=db)
    if payload is None:
        raise HTTPException(status_code=404, detail="structure job not found")
    return payload


@router.post("/api/xauusd-structure/replay", status_code=202)
def api_xauusd_structure_replay(body: StructureReplayBody, db: Session = Depends(get_db)):
    """Accept a replay of bars that are already stored. Collection is not part of this route."""

    try:
        return enqueue_structure_replay(
            db,
            source_family=body.source_family,
            confirm=body.confirm,
            interpret=body.interpret,
            event_id=body.event_id,
            evidence_hash=body.evidence_hash,
            as_of=body.as_of,
        )
    except XauusdStructureQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
