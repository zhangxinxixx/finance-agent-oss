"""Read stored XAUUSD structure research and accept a controlled replay.

A GET only reads rows that are already stored. It does not collect a quote
and it does not call a model. Replay and retry run after the request commits.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.analysis.strategy.xauusd_structure import KIND_LABELS, STANCE_LABELS, _DURATION, _FRESH_LIMIT
from apps.analysis.strategy.xauusd_structure_job import STALE_AFTER
from apps.scheduler.market_hours import xauusd_collection_is_open
from database.models.analysis import ensure_analysis_tables
from database.models.xauusd_structure import (
    XauusdStructureEvent,
    XauusdStructureHead,
    XauusdStructureJob,
    XauusdStructureResearch,
)

READ_SCHEMA = "xauusd_structure_read.v1"
JOB_SCHEMA = "xauusd_structure_job.v1"
DEFAULT_FAMILY = "twelvedata_xauusd"
CONFIRM_TOKEN = "replay_stored_bars"
QUALIFICATION_NOTE = (
    "这些结构事件是后台研究，不授予新的交易资格，也不改变 live_strategy.v1、日结方向、CME 坐标或正式门禁。"
)
_FAMILY = re.compile(r"^[a-z0-9_]+$")
_EVENT = re.compile(r"^[0-9a-f]{64}$")
_REASON = re.compile(r"^[A-Za-z0-9_]{1,80}$")
_TIMEFRAMES = ("15m", "1h", "4h")
EVENT_READ_LIMIT = 300


class XauusdStructureQueryError(ValueError):
    """The caller asked for a read or replay the service will not run."""


def latest_structure(*, asset: str, source_family: str, db: Session, as_of: datetime | None = None) -> dict[str, Any]:
    if asset != "XAUUSD":
        raise XauusdStructureQueryError("supports only XAUUSD")
    family = _family(source_family)
    requested = _future_as_of(as_of)
    historical = requested is not None
    try:
        head = db.get(XauusdStructureHead, family)
        if head is None:
            return _empty(family, "no_persisted_structure", historical=historical, requested=requested)
        cutoff = requested if historical else _aware(head.as_of)
        now = datetime.now(UTC)
        identities = _visible_event_ids(db, family, cutoff)
        historical_state = _stored_cutoff_state(db, head, cutoff) if historical else None
        if historical_state is not None:
            bound = None if historical_state.get("unavailable") else historical_state.get("stance_event_id")
            if bound and not _event_visible(db, family, bound, cutoff):
                bound = None
        else:
            bound = _bound_stance_event_id(db, family, head.timeframes or {}, cutoff)
        if bound and bound not in identities:
            identities.append(bound)
        events = db.scalars(
            select(XauusdStructureEvent).where(
                XauusdStructureEvent.source_family == family,
                XauusdStructureEvent.event_id.in_(identities),
                XauusdStructureEvent.available_at <= cutoff,
                XauusdStructureEvent.event_close_time <= cutoff,
            )
        ).all() if identities else []
        research_rows = db.scalars(
            select(XauusdStructureResearch).where(XauusdStructureResearch.event_id.in_(identities))
        ).all() if identities else []
    except SQLAlchemyError:
        return _empty(family, "structure_store_unavailable", historical=historical, requested=requested)
    research = {(row.event_id, row.evidence_hash): row for row in research_rows}
    presented = _present_head(
        head, db=db, now=now, historical=historical, cutoff=cutoff,
        stance_event_id=bound, historical_state=historical_state,
    )
    return {
        "schema_version": READ_SCHEMA,
        "asset": "XAUUSD",
        "source_family": family,
        "view": "historical" if historical else "current",
        "historical_review": historical,
        "collection_current": presented["collection_current"],
        "collection_window_open": xauusd_collection_is_open(now) if not historical and family == DEFAULT_FAMILY else None,
        "as_of": _iso(cutoff),
        "head_as_of": _iso(head.as_of),
        "scanned_at": _iso(head.scanned_at),
        "status": presented["status"],
        "freshness": presented["freshness"],
        "stance": presented["stance"],
        "stance_label": STANCE_LABELS.get(presented["stance"], presented["stance"]),
        "structure_stance": presented["structure_stance"],
        "structure_stance_label": STANCE_LABELS.get(presented["structure_stance"], presented["structure_stance"]),
        "reason": presented["reason"],
        "entry_permission": False,
        "formal_qualification": "not_granted",
        "qualification_note": QUALIFICATION_NOTE,
        "eligibility": _eligibility(),
        "timeframes": presented["timeframes"],
        "higher_timeframe": presented["higher_timeframe"],
        "background_4h": presented["background_4h"],
        "chart_boundary": _chart(family),
        "events": _timeline(events, research, cutoff=cutoff, historical=historical, now=now),
    }


def get_structure_job(*, job_id: str, db: Session) -> dict[str, Any] | None:
    try:
        row = db.get(XauusdStructureJob, job_id)
    except SQLAlchemyError:
        return None
    if row is None:
        return None
    return _job_payload(row)


def enqueue_structure_replay(
    db: Session,
    *,
    source_family: str,
    confirm: str,
    interpret: bool,
    event_id: str | None,
    as_of: datetime | None,
    evidence_hash: str | None = None,
) -> dict[str, Any]:
    if confirm != CONFIRM_TOKEN:
        raise XauusdStructureQueryError("confirm token required")
    family = _family(source_family)
    if event_id is not None and _EVENT.fullmatch(event_id) is None:
        raise XauusdStructureQueryError("invalid event_id")
    if evidence_hash is not None and _EVENT.fullmatch(evidence_hash) is None:
        raise XauusdStructureQueryError("invalid evidence_hash")
    version = None
    if interpret:
        if event_id is None or evidence_hash is None:
            raise XauusdStructureQueryError("interpret requires one event_id and one evidence_hash")
        ensure_analysis_tables(db)
        stored = db.scalar(
            select(XauusdStructureEvent).where(
                XauusdStructureEvent.source_family == family,
                XauusdStructureEvent.event_id == event_id,
                XauusdStructureEvent.evidence_hash == evidence_hash,
            )
        )
        if stored is None:
            raise XauusdStructureQueryError("unknown structure event")
        version = stored.evidence_version
    observed_at = _future_as_of(as_of)
    ensure_analysis_tables(db)
    job = XauusdStructureJob(
        schema_version=JOB_SCHEMA,
        source_family=family,
        kind="retry" if interpret else "replay",
        status="accepted",
        interpret=bool(interpret),
        event_id=event_id,
        evidence_hash=evidence_hash,
        evidence_version=version,
        as_of=observed_at,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    start_structure_worker(job.id)
    return _job_payload(job)


def start_structure_worker(job_id: str) -> bool:
    from apps.worker.xauusd_structure_worker import dispatch_structure_jobs

    return dispatch_structure_jobs([job_id])


def _visible_event_ids(db: Session, family: str, cutoff: datetime) -> list[str]:
    """Keep the newest closes. ``available_at`` only decides whether a row is visible."""

    ranked = (
        select(
            XauusdStructureEvent.event_id.label("event_id"),
            XauusdStructureEvent.event_close_time.label("event_close_time"),
            func.row_number().over(
                partition_by=XauusdStructureEvent.event_id,
                order_by=(
                    XauusdStructureEvent.available_at.desc(),
                    XauusdStructureEvent.evidence_version.desc(),
                    XauusdStructureEvent.event_close_time.desc(),
                    XauusdStructureEvent.id.asc(),
                ),
            ).label("version_rank"),
        )
        .where(
            XauusdStructureEvent.source_family == family,
            XauusdStructureEvent.available_at <= cutoff,
            XauusdStructureEvent.event_close_time <= cutoff,
        )
        .subquery()
    )
    chosen = (
        select(ranked.c.event_id)
        .where(ranked.c.version_rank == 1)
        .order_by(ranked.c.event_close_time.desc(), ranked.c.event_id.asc())
        .limit(EVENT_READ_LIMIT)
    )
    return list(db.scalars(chosen).all())


def _bound_stance_event_id(db: Session, family: str, frames: dict, cutoff: datetime) -> str | None:
    """Return the stored 15m stance event only when that same row is already visible."""

    frame = frames.get("15m") if isinstance(frames, dict) else None
    raw = frame.get("stance_event_id") if isinstance(frame, dict) else None
    if not isinstance(raw, str) or _EVENT.fullmatch(raw) is None:
        return None
    found = db.scalar(
        select(XauusdStructureEvent.event_id).where(
            XauusdStructureEvent.source_family == family,
            XauusdStructureEvent.event_id == raw,
            XauusdStructureEvent.available_at <= cutoff,
            XauusdStructureEvent.event_close_time <= cutoff,
        )
    )
    return raw if found else None


def _event_visible(db: Session, family: str, event_id: str, cutoff: datetime) -> bool:
    if _EVENT.fullmatch(event_id or "") is None:
        return False
    found = db.scalar(
        select(XauusdStructureEvent.event_id).where(
            XauusdStructureEvent.source_family == family,
            XauusdStructureEvent.event_id == event_id,
            XauusdStructureEvent.available_at <= cutoff,
            XauusdStructureEvent.event_close_time <= cutoff,
        )
    )
    return found is not None


def _stored_cutoff_state(db: Session, head: XauusdStructureHead, cutoff: datetime) -> dict[str, Any]:
    """Use a head or replay snapshot saved at this exact cutoff. Do not project bars."""

    if _same_instant(head.as_of, cutoff):
        return _state_from_head(head)
    snapshot = _job_snapshot(db, head.source_family, cutoff)
    if snapshot is None:
        return {"unavailable": True}
    return snapshot


def _same_instant(left: datetime, right: datetime) -> bool:
    return _aware(left) == _aware(right)


def _state_from_head(head: XauusdStructureHead) -> dict[str, Any]:
    frames = head.timeframes if isinstance(head.timeframes, dict) else {}
    fifteen = frames.get("15m") if isinstance(frames.get("15m"), dict) else {}
    raw = fifteen.get("stance_event_id") if isinstance(fifteen, dict) else None
    return {
        "unavailable": False,
        "structure_stance": head.structure_stance or "unavailable",
        "stance_event_id": raw if isinstance(raw, str) and _EVENT.fullmatch(raw) else None,
        "timeframes": frames,
        "higher_timeframe": head.higher_timeframe if isinstance(head.higher_timeframe, dict) else {"status": "unavailable"},
        "background_4h": head.background_4h if isinstance(head.background_4h, dict) else {"status": "unavailable"},
    }


def _job_snapshot(db: Session, family: str, cutoff: datetime) -> dict[str, Any] | None:
    rows = db.scalars(
        select(XauusdStructureJob).where(
            XauusdStructureJob.source_family == family,
            XauusdStructureJob.interpret.is_(False),
            XauusdStructureJob.status.in_(("ok", "partial", "completed")),
            XauusdStructureJob.as_of == _aware(cutoff),
        ).order_by(XauusdStructureJob.finished_at.desc(), XauusdStructureJob.created_at.desc())
    ).all()
    for row in rows:
        state = _state_from_outcome(getattr(row, "outcome", None), cutoff)
        if state is not None:
            return state
    return None


def _state_from_outcome(outcome: Any, cutoff: datetime) -> dict[str, Any] | None:
    if not isinstance(outcome, dict):
        return None
    raw = outcome.get("snapshot")
    if not isinstance(raw, dict):
        return None
    stamped = _parse_iso(raw.get("as_of"))
    if stamped is None or stamped != _aware(cutoff):
        return None
    stance = raw.get("structure_stance")
    if not isinstance(stance, str) or not stance or len(stance) > 32:
        return None
    frames = raw.get("timeframes") if isinstance(raw.get("timeframes"), dict) else {}
    fifteen = frames.get("15m") if isinstance(frames.get("15m"), dict) else {}
    event_id = fifteen.get("stance_event_id") if isinstance(fifteen, dict) else raw.get("stance_event_id")
    if not isinstance(event_id, str) or _EVENT.fullmatch(event_id) is None:
        event_id = raw.get("stance_event_id")
    if not isinstance(event_id, str) or _EVENT.fullmatch(event_id) is None:
        event_id = None
    higher = raw.get("higher_timeframe") if isinstance(raw.get("higher_timeframe"), dict) else {"status": "unavailable", "follows_15m": False}
    background = raw.get("background_4h") if isinstance(raw.get("background_4h"), dict) else {"status": "unavailable"}
    return {
        "unavailable": False,
        "structure_stance": stance,
        "stance_event_id": event_id,
        "timeframes": frames,
        "higher_timeframe": higher,
        "background_4h": background,
    }


def _present_head(
    head: XauusdStructureHead,
    *,
    db: Session,
    now: datetime,
    historical: bool,
    cutoff: datetime,
    stance_event_id: str | None,
    historical_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if historical:
        return _present_historical(head, historical_state, stance_event_id)
    frames = _present_frames(
        db, head.source_family, head.timeframes or {}, historical=False, cutoff=cutoff, now=now,
    )
    if isinstance(frames.get("15m"), dict):
        frames["15m"] = {**frames["15m"], "stance_event_id": stance_event_id}
    latest = _parse_iso((frames.get("15m") or {}).get("latest_close"))
    if latest is None:
        freshness, stance, reason, status = "missing", "wait", "market_missing", "missing"
        current = False
    elif now - latest <= _FRESH_LIMIT:
        freshness, stance, reason, status = "fresh", head.stance, head.reason, head.status
        current = True
    else:
        freshness, stance, reason, status = "stale", "wait", "market_stale", "stale"
        current = False
    return {
        "collection_current": current,
        "freshness": freshness,
        "stance": stance,
        "reason": reason,
        "status": status,
        "structure_stance": head.structure_stance,
        "timeframes": frames or _frames(head.source_family),
        "higher_timeframe": dict(head.higher_timeframe or {"status": "missing", "follows_15m": False}),
        "background_4h": dict(head.background_4h or {"status": "missing"}),
    }


def _present_historical(
    head: XauusdStructureHead,
    state: dict[str, Any] | None,
    stance_event_id: str | None,
) -> dict[str, Any]:
    """A historical read shows a stored snapshot. It does not borrow a later head."""

    if not state or state.get("unavailable"):
        frames = _frames(head.source_family)
        for frame in frames.values():
            frame["status"] = "unavailable"
            frame["freshness"] = "historical"
            frame["latest_close"] = None
            frame["latest_close_price"] = None
        frames["15m"]["stance_event_id"] = None
        return {
            "collection_current": False,
            "freshness": "historical",
            "stance": "wait",
            "reason": "historical_head_not_frozen",
            "status": "unavailable",
            "structure_stance": "unavailable",
            "timeframes": frames,
            "higher_timeframe": {"status": "unavailable", "follows_15m": False},
            "background_4h": {"status": "unavailable", "reason": "historical_head_not_frozen"},
        }
    frames = {
        key: {**frame, "freshness": "historical"} if isinstance(frame, dict) else frame
        for key, frame in (state.get("timeframes") or _frames(head.source_family)).items()
    }
    if isinstance(frames.get("15m"), dict):
        frames["15m"] = {**frames["15m"], "stance_event_id": stance_event_id}
    return {
        "collection_current": False,
        "freshness": "historical",
        "stance": "wait",
        "reason": "historical_review",
        "status": "historical",
        "structure_stance": state.get("structure_stance") or "unavailable",
        "timeframes": frames,
        "higher_timeframe": dict(state.get("higher_timeframe") or {"status": "unavailable", "follows_15m": False}),
        "background_4h": dict(state.get("background_4h") or {"status": "unavailable"}),
    }


def _present_frames(
    db: Session, family: str, stored: dict, *, historical: bool, cutoff: datetime, now: datetime,
) -> dict[str, Any]:
    frames = {}
    for timeframe, frame in stored.items():
        if not isinstance(frame, dict):
            continue
        latest = _parse_iso(frame.get("latest_close"))
        hidden = historical and latest is not None and latest > cutoff
        price = _finite_price(frame.get("latest_close_price"))
        if latest is not None and not hidden and "latest_close_price" not in frame and frame.get("source") == f"{family}_{timeframe}":
            price = _latest_close_price(db, family=family, timeframe=timeframe, latest_close=latest, cutoff=cutoff, source=frame["source"])
        if hidden:
            frames[timeframe] = {
                **frame, "status": "missing", "freshness": "historical",
                "latest_close": None, "latest_close_price": None, "bar_count": 0,
            }
            continue
        if historical:
            frames[timeframe] = {**frame, "freshness": "historical", "latest_close_price": price}
            continue
        if latest is None:
            frames[timeframe] = {**frame, "status": "missing", "freshness": "missing", "latest_close_price": None}
            continue
        limit = _DURATION.get(timeframe, timedelta(minutes=15)) + timedelta(seconds=75)
        frames[timeframe] = {
            **frame,
            "status": "available",
            "freshness": "fresh" if now - latest <= limit else "stale",
            "latest_close_price": price,
        }
    return frames


def _latest_close_price(
    db: Session,
    *,
    family: str,
    timeframe: str,
    latest_close: datetime,
    cutoff: datetime,
    source: str | None,
) -> float | None:
    """Close of the same bar version that produced ``latest_close``. Unreadable stays null."""

    duration = _DURATION.get(timeframe)
    if duration is None:
        return None
    open_time = latest_close - duration
    try:
        from apps.analysis.strategy.xauusd_structure_job import _accepted_spot
        from database.queries.warehouse_read import list_completed_warehouse_candles

        rows = list_completed_warehouse_candles(
            db,
            asset="XAUUSD",
            timeframe=timeframe,
            as_of=cutoff,
            bar_duration=duration,
            limit=5,
            source=source or f"{family}_{timeframe}",
            start_time=open_time,
            end_time=open_time + duration,
        )
    except SQLAlchemyError:
        return None
    matched = [row for row in rows if _aware(row.open_time) == _aware(open_time) and _accepted_spot(row)]
    if len(matched) != 1:
        return None
    return _finite_price(matched[0].close)


def _timeline(
    events: list[XauusdStructureEvent],
    research: dict[tuple[str, str], XauusdStructureResearch],
    *,
    cutoff: datetime,
    historical: bool,
    now: datetime,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[XauusdStructureEvent]] = {}
    for row in events:
        if _aware(row.available_at) > cutoff or _aware(row.event_close_time) > cutoff:
            continue
        grouped.setdefault(row.event_id, []).append(row)
    items = []
    for event_id, versions in grouped.items():
        versions = sorted(versions, key=lambda item: item.evidence_version)
        # An older warehouse revision may be saved by a replay after a newer one.
        primary = max(versions, key=lambda item: (_aware(item.available_at), item.evidence_version))
        items.append({
            "event_id": primary.event_id,
            "kind": primary.kind,
            "kind_label": KIND_LABELS.get(primary.kind, primary.kind),
            "direction": primary.direction,
            "timeframe": primary.timeframe,
            "lineage": primary.lineage,
            "swing_price": primary.swing_price,
            "close_price": _close_price(primary.evidence),
            "swing_open_time": _iso(primary.swing_open_time),
            "event_open_time": _iso(primary.event_open_time),
            "event_close_time": _iso(primary.event_close_time),
            "available_at": _iso(primary.available_at),
            "source": primary.source,
            "evidence_hash": primary.evidence_hash,
            "evidence_version": primary.evidence_version,
            "trigger_basis": primary.trigger_basis,
            "reversal_conditions": list(primary.reversal_conditions or []),
            "entry_permission": False,
            "formal_qualification": "not_granted",
            "research": _research(
                research.get((primary.event_id, primary.evidence_hash)),
                historical=historical, cutoff=cutoff, now=now,
            ),
            "evidence_versions": [
                {
                    "evidence_hash": item.evidence_hash,
                    "evidence_version": item.evidence_version,
                    "available_at": _iso(item.available_at),
                    "research": _research(
                        research.get((item.event_id, item.evidence_hash)),
                        historical=historical, cutoff=cutoff, now=now,
                    ),
                }
                for item in versions
            ],
        })
    items.sort(key=lambda item: item["event_id"])
    items.sort(key=lambda item: item["event_close_time"] or "", reverse=True)
    return items


def _close_price(evidence: Any) -> float | None:
    """Project the primary evidence bar close. Invalid values stay null."""

    bar = evidence.get("bar") if isinstance(evidence, dict) else None
    if not isinstance(bar, dict):
        return None
    return _finite_price(bar.get("close"))


def _finite_price(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in {float("inf"), float("-inf")}:
        return None
    return number


def _research(
    row: XauusdStructureResearch | None,
    *,
    historical: bool = False,
    cutoff: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    clock = now or datetime.now(UTC)
    if row is None:
        return _research_body(status="missing", retryable=not historical)
    status = row.status
    interpretation = row.interpretation
    reason = row.failure_reason
    finished = row.finished_at
    if historical and cutoff is not None:
        finished_at = _aware(finished) if finished is not None else None
        if finished_at is None or finished_at > cutoff:
            return _research_body(status="not_yet_available", retryable=False)
    elif status == "running" and row.requested_at is not None and clock - _aware(row.requested_at) >= STALE_AFTER:
        status = "failed"
        reason = "interpretation_stalled"
        interpretation = None
    retryable = (not historical) and status in {"failed", "missing"}
    return _research_body(
        status=status,
        model=row.model,
        provider=row.provider,
        prompt_version=row.prompt_version,
        interpretation=interpretation,
        failure_reason=reason,
        requested_at=_iso(row.requested_at),
        finished_at=_iso(finished),
        context=_context(row.context),
        retryable=retryable,
    )


def _research_body(
    *,
    status: str,
    retryable: bool,
    model: str | None = None,
    provider: str | None = None,
    prompt_version: str | None = None,
    interpretation: str | None = None,
    failure_reason: str | None = None,
    requested_at: str | None = None,
    finished_at: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "model": model,
        "provider": provider,
        "prompt_version": prompt_version,
        "interpretation": interpretation,
        "failure_reason": failure_reason,
        "requested_at": requested_at,
        "finished_at": finished_at,
        "formal_qualification": "not_granted",
        "entry_permission": False,
        "retryable": retryable,
        "context": context if context is not None else _context(None),
    }


def _context(payload: dict | None) -> dict[str, Any]:
    body = payload or {}
    return {
        "macro": _snapshot(body.get("macro")),
        "cme": _snapshot(body.get("cme")),
        "funding": _funding(body.get("funding")),
        "model_explanation": {
            "role": "model_inference",
            "status": (body.get("model_explanation") or {}).get("status") if isinstance(body.get("model_explanation"), dict) else "missing",
        },
        "formal_qualification": {
            "role": "formal_gate",
            "status": "not_granted",
            "entry_permission": False,
        },
    }


_UNVERIFIABLE = {"failed", "unknown", "blocked", "rejected", "invalid", "error"}


def _snapshot(block: Any) -> dict[str, Any]:
    if not isinstance(block, dict):
        return {
            "role": "verifiable_snapshot", "status": "missing", "reason": "context_not_recorded",
            "verifiable": False,
        }
    kept = {
        "role": block.get("role") or "verifiable_snapshot",
        "status": block.get("status") or "missing",
        "reason": block.get("reason"),
        "snapshot_id": block.get("snapshot_id"),
        "persisted_at": block.get("persisted_at"),
        "available_at": block.get("available_at"),
        "analysis_cutoff": block.get("analysis_cutoff"),
        "quality_status": block.get("quality_status"),
        "schema_version": block.get("schema_version"),
        "product_code": block.get("product_code"),
        "trade_date": block.get("trade_date"),
        "projection_status": block.get("projection_status"),
        "result_status": block.get("result_status"),
    }
    public = {key: value for key, value in kept.items() if value is not None or key in {"role", "status", "reason"}}
    public["verifiable"] = _verifiable(public)
    if public["status"] == "available" and not public["verifiable"]:
        public["availability"] = "available"
        public["status"] = "not_verifiable"
        quality = public.get("quality_status") or public.get("result_status") or "missing"
        product = public.get("product_code")
        note = f"quality={quality}"
        if product:
            note = f"{note}; product_code={product}"
        public["reason"] = note if not public.get("reason") else f"{public['reason']}; {note}"
    return public


def _verifiable(block: dict[str, Any], items: list | None = None) -> bool:
    if block.get("status") != "available":
        return False
    if str(block.get("product_code") or "").upper() == "GC":
        return False
    quality = block.get("quality_status")
    if quality is None:
        quality = block.get("result_status")
    if quality is None or str(quality).strip().lower() in _UNVERIFIABLE:
        return False
    for item in items or []:
        if not isinstance(item, dict):
            continue
        item_status = str(item.get("result_status") or item.get("quality_status") or "").strip().lower()
        if not item_status or item_status in _UNVERIFIABLE:
            return False
    return True


def _funding(block: Any) -> dict[str, Any]:
    base = _snapshot(block)
    items = block.get("items") if isinstance(block, dict) else None
    if not isinstance(items, list):
        return base
    public = []
    for item in items:
        if not isinstance(item, dict):
            continue
        public.append({
            "kind": item.get("kind"),
            "snapshot_id": item.get("snapshot_id"),
            "flow_kind": item.get("flow_kind"),
            "result_status": item.get("result_status"),
            "as_of": item.get("as_of"),
            "persisted_at": item.get("persisted_at"),
            "exchange": item.get("exchange"),
            "symbol": item.get("symbol"),
            "event_time": item.get("event_time"),
            "retrieved_at": item.get("retrieved_at"),
            "funding_rate": item.get("funding_rate"),
            "unit": item.get("unit"),
        })
    base["items"] = [{key: value for key, value in item.items() if value is not None} for item in public]
    original = block if isinstance(block, dict) else {}
    base["verifiable"] = _verifiable({**original, "status": original.get("status") or base.get("status")}, base["items"])
    if base.get("status") == "available" and not base["verifiable"]:
        base["availability"] = "available"
        base["status"] = "not_verifiable"
    return base


def _job_payload(row: XauusdStructureJob) -> dict[str, Any]:
    status = row.status
    error = row.error
    finished = row.finished_at
    started = row.started_at
    if status == "running" and started is not None and datetime.now(UTC) - _aware(started) >= STALE_AFTER:
        status = "failed"
        error = "interpretation_stalled"
        finished = finished or datetime.now(UTC)
    return {
        "schema_version": JOB_SCHEMA,
        "job_id": row.id,
        "source_family": row.source_family,
        "kind": row.kind,
        "status": status,
        "interpret": bool(row.interpret),
        "event_id": row.event_id,
        "evidence_hash": row.evidence_hash,
        "evidence_version": row.evidence_version,
        "as_of": _iso(row.as_of),
        "error": error,
        "created_at": _iso(row.created_at),
        "started_at": _iso(started),
        "finished_at": _iso(finished),
        "notice": _job_notice(status, interpret=bool(row.interpret), error=error, outcome=getattr(row, "outcome", None)),
        "inserted_events": _outcome_count(getattr(row, "outcome", None), "inserted_events"),
        "live_quote": False,
        "entry_permission": False,
        "formal_qualification": "not_granted",
    }


def _outcome_count(outcome: Any, key: str) -> int | None:
    if not isinstance(outcome, dict):
        return None
    value = outcome.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _job_notice(status: str, *, interpret: bool, error: str | None, outcome: Any) -> str:
    reason = error if isinstance(error, str) and _REASON.fullmatch(error) else "未说明"
    quiet = "没有拉取实时价格。"
    inserted = _outcome_count(outcome, "inserted_events")
    if interpret:
        if status in {"accepted", "running"}:
            return f"正在解读这一条已存证据版本。{quiet}"
        if status in {"ok", "completed"}:
            return f"这一条已存证据版本的解读已完成。{quiet}"
        if status == "ignored" and error == "interpretation_in_progress":
            return "该证据版本已有解读任务在运行。"
        if status == "partial":
            return f"这一条解读未完成：{reason}。{quiet}"
        return f"这一条解读失败：{reason}。{quiet}"
    if status in {"accepted", "running"}:
        return f"正在重算已存 K 线。{quiet}"
    if status in {"ok", "completed"}:
        if inserted is None:
            return f"已重算已存 K 线，旧任务未记录新增数量。{quiet}"
        if inserted > 0:
            return f"已重算已存 K 线，新增 {inserted} 条事件证据记录。{quiet}"
        return f"重算已存 K 线，没有新的结构事件。{quiet}"
    if status == "partial":
        return f"重算已存 K 线只完成了一部分：{reason}。{quiet}"
    if status == "ignored":
        return f"没有重算：{reason}。{quiet}"
    return f"重算已存 K 线失败：{reason}。{quiet}"


def _empty(family: str, reason: str, *, historical: bool = False, requested: datetime | None = None) -> dict[str, Any]:
    return {
        "schema_version": READ_SCHEMA,
        "asset": "XAUUSD",
        "source_family": family,
        "view": "historical" if historical else "current",
        "historical_review": historical,
        "collection_current": False,
        "as_of": _iso(requested),
        "head_as_of": None,
        "scanned_at": None,
        "status": "missing",
        "freshness": "missing",
        "stance": "wait",
        "stance_label": STANCE_LABELS["wait"],
        "structure_stance": "wait",
        "structure_stance_label": STANCE_LABELS["wait"],
        "reason": reason,
        "entry_permission": False,
        "formal_qualification": "not_granted",
        "qualification_note": QUALIFICATION_NOTE,
        "eligibility": _eligibility(),
        "timeframes": _frames(family),
        "higher_timeframe": {"status": "missing", "follows_15m": False},
        "background_4h": {"status": "missing"},
        "chart_boundary": _chart(family),
        "events": [],
    }


def _frames(family: str) -> dict[str, Any]:
    return {
        timeframe: {
            "timeframe": timeframe,
            "status": "missing",
            "freshness": "missing",
            "source": f"{family}_{timeframe}",
            "latest_close": None,
            "latest_close_price": None,
            "bar_count": 0,
            **({"stance_event_id": None} if timeframe == "15m" else {}),
        }
        for timeframe in _TIMEFRAMES
    }


def _chart(family: str) -> dict[str, Any]:
    return {
        "chart_symbol": "OANDA:XAUUSD",
        "chart_provider": "TradingView",
        "system_source_family": family,
        "same_source": False,
        "same_clock": False,
        "note": "TradingView 的 OANDA:XAUUSD 与系统入库行情来源不同、时点不同。本视图不授予交易资格。",
    }


def _family(source_family: str) -> str:
    if _FAMILY.fullmatch(source_family or "") is None:
        raise XauusdStructureQueryError("invalid source_family")
    return source_family


def _future_as_of(as_of: datetime | None) -> datetime | None:
    if as_of is None:
        return None
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise XauusdStructureQueryError("as_of must be timezone-aware")
    observed = as_of.astimezone(UTC)
    if observed > datetime.now(UTC):
        raise XauusdStructureQueryError("as_of cannot be in the future")
    return observed


def _eligibility() -> dict[str, Any]:
    return {
        "research": {
            "status": "not_granted",
            "entry_permission": False,
            "reason": "structure_research_is_not_a_trade_qualification",
        },
        "formal_live_strategy": {
            "status": "separate_gate",
            "verifiable": False,
            "reason": "live_strategy is not decided by this read model",
        },
    }


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return _aware(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _aware(parsed)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    stamped = value if value.tzinfo is not None and value.utcoffset() is not None else value.replace(tzinfo=UTC)
    return stamped.astimezone(UTC).isoformat()
