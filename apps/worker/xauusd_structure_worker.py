"""Claim queued XAUUSD structure jobs and persist their results."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text, update

from apps.analysis.strategy.xauusd_structure_job import STALE_AFTER, interpret_stored_event, record_ingested_structure
from database.models.engine import SessionLocal
from database.models.xauusd_structure import XauusdStructureJob, XauusdStructureResearch

WORKER_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_xauusd_structure_worker.py"
_REASON = re.compile(r"^[A-Za-z0-9_]{1,80}$")
_DRAIN_PROCESS_LOCK = threading.Lock()
_DRAIN_ADVISORY_LOCK_ID = 420261128


def run_structure_job(job_id: str, *, session_factory=SessionLocal, gateway=None) -> dict[str, Any] | None:
    started = datetime.now(UTC)
    job_row = update(XauusdStructureJob).where(XauusdStructureJob.id == job_id)
    with session_factory() as db, db.begin():
        claim = db.execute(job_row.where(XauusdStructureJob.status == "accepted").values(status="running", started_at=started))
        if claim.rowcount != 1:
            return None
        job = db.get(XauusdStructureJob, job_id)
        family, interpret = job.source_family, job.interpret
        event_id, evidence_hash, as_of = job.event_id, job.evidence_hash, job.as_of
    try:
        if interpret:
            summary = interpret_stored_event(
                source_family=family, event_id=event_id, evidence_hash=evidence_hash,
                session_factory=session_factory, gateway=gateway, attempt_id=job_id,
            )
        else:
            if as_of is not None and as_of.tzinfo is None:
                as_of = as_of.replace(tzinfo=UTC)
            summary = record_ingested_structure(
                source=family, as_of=as_of or started, session_factory=session_factory,
                interpret=False, interpret_open_times=None,
            )
        status = summary["status"] if summary.get("status") in {"ok", "partial", "ignored"} else "failed"
        error = summary.get("reason")
    except Exception as exc:
        summary, status, error = {}, "failed", type(exc).__name__
    outcome = _job_outcome(summary, interpret=interpret, error=error)
    with session_factory() as db, db.begin():
        finished = db.execute(job_row.where(
            XauusdStructureJob.status == "running", XauusdStructureJob.started_at == started,
        ).values(status=status, error=error, outcome=outcome, finished_at=datetime.now(UTC)))
        if finished.rowcount != 1:
            return None
    return {"job_id": job_id, "status": status, "error": error, "outcome": outcome}


def recover_stale_structure_jobs(session_factory=SessionLocal, *, stale_after: timedelta = STALE_AFTER,
                                 now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    cutoff = now - stale_after
    with session_factory() as db, db.begin():
        reclaimed = db.scalars(update(XauusdStructureJob).where(
            XauusdStructureJob.status == "running",
            func.coalesce(XauusdStructureJob.started_at, XauusdStructureJob.created_at) <= cutoff,
        ).values(status="accepted", started_at=None).returning(XauusdStructureJob.id)).all()
        if reclaimed:
            # The note claim can be younger than the job claim. Release only
            # notes owned by these jobs before allowing a new attempt.
            db.execute(update(XauusdStructureResearch).where(
                XauusdStructureResearch.attempt_id.in_(reclaimed),
                XauusdStructureResearch.status == "running",
            ).values(status="failed", failure_reason="worker_interrupted", finished_at=now))
        return len(reclaimed)


@contextmanager
def _structure_drain_lock(session_factory=SessionLocal):
    if not _DRAIN_PROCESS_LOCK.acquire(blocking=False):
        yield False
        return
    advisory_session = None
    advisory_acquired = False
    try:
        advisory_session = session_factory()
        if advisory_session.get_bind().dialect.name == "postgresql":
            advisory_acquired = bool(
                advisory_session.execute(
                    text("SELECT pg_try_advisory_lock(:lock_id)"),
                    {"lock_id": _DRAIN_ADVISORY_LOCK_ID},
                ).scalar()
            )
            if not advisory_acquired:
                yield False
                return
        yield True
    finally:
        try:
            if advisory_session is not None:
                try:
                    if advisory_acquired:
                        advisory_session.execute(
                            text("SELECT pg_advisory_unlock(:lock_id)"),
                            {"lock_id": _DRAIN_ADVISORY_LOCK_ID},
                        )
                finally:
                    advisory_session.close()
        finally:
            _DRAIN_PROCESS_LOCK.release()


def has_dispatchable_structure_jobs(
    session_factory=SessionLocal,
    *,
    stale_after: timedelta = STALE_AFTER,
    now: datetime | None = None,
) -> bool:
    recover_stale_structure_jobs(session_factory, stale_after=stale_after, now=now)
    with session_factory() as db:
        return db.scalar(select(XauusdStructureJob.id).where(XauusdStructureJob.status == "accepted").limit(1)) is not None


def drain_structure_jobs(session_factory=SessionLocal, *, limit: int = 20,
                         stale_after: timedelta = STALE_AFTER, gateway=None) -> list[dict[str, Any]]:
    with _structure_drain_lock(session_factory) as acquired:
        if not acquired:
            return []
        recover_stale_structure_jobs(session_factory, stale_after=stale_after)
        with session_factory() as db:
            ids = db.scalars(select(XauusdStructureJob.id).where(XauusdStructureJob.status == "accepted")
                             .order_by(XauusdStructureJob.created_at, XauusdStructureJob.id).limit(max(limit, 0))).all()
        results = []
        for job_id in ids:
            result = run_structure_job(job_id, session_factory=session_factory, gateway=gateway)
            if result is not None:
                results.append(result)
        return results


def dispatch_structure_jobs(job_ids: Sequence[str] | None = None, *, database_url: str | None = None) -> bool:
    """Wake a detached FIFO consumer for the committed queue, including older pending work."""
    if job_ids is not None and not job_ids:
        return False
    args = [sys.executable, str(WORKER_SCRIPT), "--drain"]
    env = None
    if database_url is not None:
        env = dict(os.environ)
        env["DATABASE_URL"] = database_url
    subprocess.Popen(args, env=env, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)
    return True


def _job_outcome(summary: dict[str, Any], *, interpret: bool, error: str | None) -> dict[str, Any]:
    inserted = summary.get("inserted_events")
    interpreted = summary.get("interpreted")
    failed = summary.get("failed")
    body = {
        "stored_bars": not interpret,
        "live_quote": False,
        "inserted_events": inserted if isinstance(inserted, int) and not isinstance(inserted, bool) else None,
        "interpreted": interpreted if isinstance(interpreted, int) and not isinstance(interpreted, bool) else None,
        "failed": failed if isinstance(failed, int) and not isinstance(failed, bool) else None,
        "reason": error if isinstance(error, str) and _REASON.fullmatch(error) else None,
    }
    snapshot = summary.get("snapshot")
    if isinstance(snapshot, dict) and isinstance(snapshot.get("as_of"), str) and isinstance(snapshot.get("structure_stance"), str):
        body["snapshot"] = {
            "as_of": snapshot["as_of"],
            "structure_stance": snapshot["structure_stance"],
            "stance_event_id": snapshot.get("stance_event_id") if isinstance(snapshot.get("stance_event_id"), str) else None,
            "timeframes": snapshot.get("timeframes") if isinstance(snapshot.get("timeframes"), dict) else {},
            "higher_timeframe": snapshot.get("higher_timeframe") if isinstance(snapshot.get("higher_timeframe"), dict) else {"status": "unavailable"},
            "background_4h": snapshot.get("background_4h") if isinstance(snapshot.get("background_4h"), dict) else {"status": "unavailable"},
        }
    return body
