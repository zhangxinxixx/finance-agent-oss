"""Record structure events from spot bars that are already closed and stored.

A scan never collects a quote and never places an order. Model notes are
written only for events selected by the caller. A repeated call with the same
evidence is a no-op, including when two writers race.
"""

from __future__ import annotations

import json
import re
from uuid import NAMESPACE_URL, uuid5
from datetime import UTC, datetime, timedelta
from typing import Any, Mapping

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.orm import Session

from apps.analysis.strategy.xauusd_structure import (
    KIND_LABELS,
    _DURATION,
    event_rule,
    project_structure,
)
from apps.analysis.strategy.xauusd_structure_context import capture_context
from database.models.analysis import ensure_analysis_tables
from database.models.xauusd_structure import (
    XauusdStructureEvent,
    XauusdStructureHead,
    XauusdStructureJob,
    XauusdStructureResearch,
)

BAR_LIMIT = 1500
MAX_INTERPRETATIONS = 20
STALE_AFTER = timedelta(minutes=15)
PROMPT_VERSION = "xauusd_structure_note.v1"
RESEARCH_SCHEMA = "xauusd_structure_research.v1"
HEAD_SCHEMA = "xauusd_structure_head.v1"
_TIMEFRAMES = ("15m", "1h", "4h")
_EVENT_ID = re.compile(r"^[0-9a-f]{64}$")
_DROPPED_QUALITY = {"invalid", "rejected", "quarantined", "failed", "unknown", "blocked"}
_SAFE_REASONS = {
    "model_output_not_json",
    "model_output_not_object",
    "model_claimed_permission",
    "model_claimed_qualification",
    "model_interpretation_missing",
    "gateway_unavailable",
}


def source_family_of(source: str) -> tuple[str, str] | None:
    for timeframe in (*_TIMEFRAMES, "5m"):
        suffix = f"_{timeframe}"
        if source.endswith(suffix) and source[:-len(suffix)]:
            return source[:-len(suffix)], timeframe
    return None


def record_ingested_structure(
    *,
    source: str,
    as_of: datetime,
    session_factory,
    interpret: bool = True,
    interpret_open_times: set[datetime] | None = None,
    retry_event_id: str | None = None,
    gateway=None,
) -> dict[str, Any]:
    parsed = source_family_of(source) if source else None
    if parsed is None:
        family = _family_name(source)
        if family is None:
            return {"status": "ignored", "reason": "source_family_required", "entry_permission": False}
        timeframe = None
    else:
        family, timeframe = parsed
    if timeframe == "5m":
        return {"status": "ignored", "reason": "timeframe_not_in_structure_set", "entry_permission": False}
    observed_at = _utc(as_of)
    with session_factory() as session:
        ensure_analysis_tables(session)
        stored = {item: _load_bars(session, f"{family}_{item}", item, observed_at) for item in _TIMEFRAMES}
        projection = project_structure(
            bars_15m=_prices(stored["15m"]),
            bars_1h=_prices(stored["1h"]),
            bars_4h=_prices(stored["4h"]),
            as_of=observed_at,
            source_family=family,
        )
        events = projection["events"]
        if timeframe and interpret_open_times is not None and not interpret and not retry_event_id:
            # Each ingestion acknowledges bars of one interval. An hour and a
            # 15-minute bar can share an open time but close 45 minutes apart.
            events = [event for event in events if event["timeframe"] == timeframe]
        inserted = _persist_events(session, events, stored)
        _upsert_head(session, family, observed_at, projection, stored)
        snapshot = _observation_snapshot(observed_at, projection, stored, family)
        session.commit()
    candidates = _new_candidates(
        events,
        inserted,
        interpret=interpret,
        interpret_open_times=interpret_open_times,
        retry_event_id=retry_event_id,
    )
    pending = _candidates(
        projection["events"],
        interpret=interpret,
        interpret_open_times=interpret_open_times,
        retry_event_id=retry_event_id,
    )
    if retry_event_id and not pending:
        pending = _stored_retry_events(session_factory, family, retry_event_id, evidence_hash=None)
    interpreted = 0
    failed = 0
    skipped = 0
    if pending:
        active_gateway = gateway if gateway is not None else _build_gateway()
        if active_gateway is None:
            for event in pending[:MAX_INTERPRETATIONS]:
                _store_gateway_failure(session_factory, event)
            return _summary(
                family, inserted=len(inserted), interpreted=0,
                failed=min(len(pending), MAX_INTERPRETATIONS),
                skipped=max(0, len(pending) - MAX_INTERPRETATIONS),
                reason="gateway_unavailable",
                snapshot=snapshot,
            )
        for event in pending[:MAX_INTERPRETATIONS]:
            outcome = _interpret_event(
                session_factory, event, gateway=active_gateway, retry=bool(interpret or retry_event_id),
            )
            if outcome == "completed":
                interpreted += 1
            elif outcome == "failed":
                failed += 1
            else:
                skipped += 1
        skipped += max(0, len(pending) - MAX_INTERPRETATIONS)
    return _summary(
        family, inserted=len(inserted), interpreted=interpreted, failed=failed, skipped=skipped,
        candidates=candidates,
        snapshot=snapshot,
    )


def interpret_stored_event(
    *,
    source_family: str,
    event_id: str,
    evidence_hash: str,
    session_factory,
    gateway=None,
    attempt_id: str | None = None,
) -> dict[str, Any]:
    """Interpret one stored evidence version. This does not rescan bars or move the head."""

    family = _family_name(source_family)
    if family is None or not event_id or not evidence_hash:
        return {"status": "failed", "reason": "unknown_event", "entry_permission": False, "formal_qualification": "not_granted"}
    with session_factory() as session:
        ensure_analysis_tables(session)
        row = session.scalar(
            select(XauusdStructureEvent).where(
                XauusdStructureEvent.source_family == family,
                XauusdStructureEvent.event_id == event_id,
                XauusdStructureEvent.evidence_hash == evidence_hash,
            )
        )
        if row is None:
            return {
                "status": "failed", "reason": "unknown_event", "source_family": family,
                "entry_permission": False, "formal_qualification": "not_granted",
            }
        event = {
            "event_id": row.event_id,
            "evidence_hash": row.evidence_hash,
            "evidence": row.evidence,
            "event_open_time": row.event_open_time,
            "kind": row.kind,
            "timeframe": row.timeframe,
        }
    active_gateway = gateway if gateway is not None else _build_gateway()
    if active_gateway is None:
        _store_gateway_failure(session_factory, event)
    else:
        outcome = _interpret_event(
            session_factory, event, gateway=active_gateway, retry=True, attempt_id=attempt_id,
        )
        if outcome == "completed":
            return _summary(family, inserted=0, interpreted=1, failed=0, skipped=0)
    # A lost claim or a concurrent retry can finish differently from this call.
    # Report the note actually stored for this version to the job consumer.
    with session_factory() as session:
        note = session.execute(select(XauusdStructureResearch.status, XauusdStructureResearch.failure_reason).where(
            XauusdStructureResearch.event_id == event_id, XauusdStructureResearch.evidence_hash == evidence_hash,
        )).one_or_none()
    if note and note.status == "completed":
        return _summary(family, inserted=0, interpreted=0, failed=0, skipped=1)
    if note and note.status == "running":
        return {**_summary(family, inserted=0, interpreted=0, failed=0, skipped=1),
                "status": "ignored", "reason": "interpretation_in_progress"}
    reason = note.failure_reason if note and note.failure_reason else "interpretation_unavailable"
    return {**_summary(family, inserted=0, interpreted=0, failed=1, skipped=0, reason=reason), "status": "failed"}


def queue_new_interpretations(session_factory, source_family: str, candidates: list[dict[str, Any]]) -> list[str]:
    """Enqueue one background note per new evidence version. Does not call a model or join the worker."""

    family = _family_name(source_family)
    if family is None or not candidates:
        return []
    job_ids: list[str] = []
    with session_factory() as session:
        ensure_analysis_tables(session)
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
        for candidate in candidates:
            event_id = candidate.get("event_id")
            evidence_hash = candidate.get("evidence_hash")
            if not event_id or not evidence_hash:
                continue
            existing = session.scalar(
                select(XauusdStructureResearch.id).where(
                    XauusdStructureResearch.event_id == event_id,
                    XauusdStructureResearch.evidence_hash == evidence_hash,
                )
            )
            in_flight = session.scalar(
                select(XauusdStructureJob.id).where(
                    XauusdStructureJob.event_id == event_id,
                    XauusdStructureJob.evidence_hash == evidence_hash,
                    XauusdStructureJob.status.in_(("accepted", "running")),
                )
            )
            if existing is not None or in_flight is not None:
                continue
            # Use the primary key to deduplicate simultaneous automatic enqueues.
            job_id = str(uuid5(NAMESPACE_URL, f"xauusd-structure:{event_id}:{evidence_hash}"))
            statement = insert(XauusdStructureJob).values(
                id=job_id, schema_version="xauusd_structure_job.v1", source_family=family,
                kind="interpret", status="accepted", interpret=True, event_id=event_id,
                evidence_hash=evidence_hash, evidence_version=candidate.get("evidence_version"),
            ).on_conflict_do_nothing(index_elements=["id"])
            if session.execute(statement).rowcount == 1:
                job_ids.append(job_id)
        session.commit()
    return job_ids


def _family_name(source: str) -> str | None:
    text = source.strip()
    if text and all(character.isalnum() or character == "_" for character in text):
        return text
    return None


def _candidates(events, *, interpret: bool, interpret_open_times, retry_event_id: str | None):
    if not interpret and not retry_event_id:
        return []
    opens = None if interpret_open_times is None else {_utc(item) for item in interpret_open_times}
    chosen = []
    for event in events:
        if retry_event_id and event["event_id"] != retry_event_id:
            continue
        if opens is not None and _utc(event["event_open_time"]) not in opens and event["event_id"] != retry_event_id:
            continue
        chosen.append(event)
    if retry_event_id:
        return [event for event in chosen if event["event_id"] == retry_event_id]
    return chosen


def _new_candidates(events, inserted, *, interpret: bool, interpret_open_times, retry_event_id: str | None):
    """Queue only a newly stored active change. A model call and a replay do not schedule more."""

    if interpret or retry_event_id or interpret_open_times is None:
        return []
    inserted_by_hash = {item["evidence_hash"]: item for item in inserted}
    chosen = []
    for event in _active_changes(events, interpret_open_times):
        stored = inserted_by_hash.get(event["evidence_hash"])
        if stored is None:
            continue
        chosen.append({
            "event_id": event["event_id"],
            "evidence_hash": event["evidence_hash"],
            "evidence_version": stored["evidence_version"],
        })
    return chosen


def _active_changes(events, interpret_open_times) -> list[dict[str, Any]]:
    opens = {_utc(item) for item in interpret_open_times}
    if not opens:
        return []
    last_open = max(opens)
    breakouts = [
        event for event in events
        if event["kind"] == "breakout_15m" and _utc(event["event_open_time"]) <= last_open
    ]
    # The failed/reclaimed close commonly arrives on a later collection than the original break.
    latest_swing = _utc(breakouts[-1]["swing_open_time"]) if breakouts else None
    chosen = []
    for event in events:
        if _utc(event["event_open_time"]) not in opens:
            continue
        if event["kind"] == "confirmation_1h" or (
            latest_swing is not None and _utc(event["swing_open_time"]) == latest_swing
        ):
            chosen.append(event)
    return chosen


def _persist_events(session: Session, events: list[dict[str, Any]], stored: Mapping[str, list]) -> list[dict[str, Any]]:
    inserted: list[dict[str, Any]] = []
    located = {
        (row.timeframe, _loose_utc(row.open_time)): row
        for rows in stored.values()
        for row in rows
    }
    for event in events:
        bar = located.get((event["timeframe"], _utc(event["event_open_time"])))
        if bar is None or event["evidence"]["entry_permission"] is not False:
            continue
        rule = event_rule(event["evidence"])
        available_at = _utc(event["available_at"])
        version = (session.scalar(
            select(func.count()).select_from(XauusdStructureEvent).where(
                XauusdStructureEvent.event_id == event["event_id"]
            )
        ) or 0) + 1
        row = XauusdStructureEvent(
            event_id=event["event_id"],
            evidence_hash=event["evidence_hash"],
            evidence_version=int(version),
            schema_version=event["evidence"]["schema_version"],
            source_family=event["evidence"]["source_family"],
            source=bar.source,
            kind=event["kind"],
            direction=event["direction"],
            timeframe=event["timeframe"],
            lineage=event["evidence"]["lineage"],
            swing_open_time=_utc(event["swing_open_time"]),
            event_open_time=_utc(event["event_open_time"]),
            event_close_time=_utc(event["event_close_time"]),
            available_at=available_at,
            swing_price=float(event["evidence"]["swing"]["price"]),
            trigger_basis=rule["trigger_basis"],
            reversal_conditions=rule["reversal_conditions"],
            evidence=event["evidence"],
            entry_permission=False,
        )
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
            stored_event = dict(event)
            stored_event["evidence_version"] = int(version)
            inserted.append(stored_event)
        except IntegrityError:
            _drop(session, row)
            continue
    return inserted


def _upsert_head(session: Session, family: str, as_of: datetime, projection: dict[str, Any], stored) -> None:
    payload = {
        "schema_version": HEAD_SCHEMA,
        "scanned_at": datetime.now(UTC),
        "as_of": as_of,
        "status": projection["status"],
        "freshness": projection["freshness"],
        "stance": projection["stance"],
        "structure_stance": projection["structure_stance"],
        "reason": projection["reason"],
        "latest_15m_close": projection["latest_15m_close"],
        "higher_timeframe": projection["higher_timeframe"],
        "background_4h": projection["background_4h"],
        "timeframes": {
            item: _frame(
                stored[item], item, family, as_of,
                stance_event_id=projection.get("stance_event_id") if item == "15m" else None,
            )
            for item in _TIMEFRAMES
        },
        "entry_permission": False,
        "formal_qualification": "not_granted",
    }
    head = session.get(XauusdStructureHead, family, with_for_update=True, populate_existing=True)
    if head is not None and _loose_utc(head.as_of) > as_of:
        return
    if head is None:
        row = XauusdStructureHead(source_family=family, **payload)
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
        except IntegrityError:
            _drop(session, row)
            head = session.get(XauusdStructureHead, family, with_for_update=True, populate_existing=True)
            if head is None or _loose_utc(head.as_of) > as_of:
                return
            for key, value in payload.items():
                setattr(head, key, value)
        return
    for key, value in payload.items():
        setattr(head, key, value)


def _frame(rows: list, timeframe: str, family: str, as_of: datetime, stance_event_id: str | None = None) -> dict[str, Any]:
    source = f"{family}_{timeframe}"
    if not rows:
        payload = {
            "timeframe": timeframe, "status": "missing", "freshness": "missing",
            "source": source, "latest_close": None, "latest_close_price": None, "bar_count": 0,
        }
        if timeframe == "15m":
            payload["stance_event_id"] = None
        return payload
    close_at = _loose_utc(rows[-1].open_time) + _DURATION[timeframe]
    fresh_for = _DURATION[timeframe] + timedelta(seconds=75)
    payload = {
        "timeframe": timeframe,
        "status": "available",
        "freshness": "fresh" if as_of - close_at <= fresh_for else "stale",
        "source": rows[-1].source,
        "latest_close": close_at.isoformat(),
        "latest_close_price": _finite_price(rows[-1].close),
        "bar_count": len(rows),
    }
    if timeframe == "15m":
        payload["stance_event_id"] = stance_event_id if _EVENT_ID.fullmatch(stance_event_id or "") else None
    return payload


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


def _load_bars(session: Session, source: str, timeframe: str, as_of: datetime) -> list:
    """Read immutable warehouse versions. A missing DWD schema is not hidden."""

    from database.queries.warehouse_read import list_completed_warehouse_candles

    rows = list_completed_warehouse_candles(
        session,
        asset="XAUUSD",
        timeframe=timeframe,
        as_of=as_of,
        bar_duration=_DURATION[timeframe],
        limit=BAR_LIMIT,
        source=source,
    )
    return [row for row in rows if _accepted_spot(row)]


def _accepted_spot(row) -> bool:
    from apps.features.market_data.source_role_policy import qualify_market_source
    from database.market_identity import is_xauusd_spot_identity

    ref = dict(row.source_ref or {})
    quality = str(ref.get("quality_status") or "").strip().lower()
    if not quality or quality in _DROPPED_QUALITY:
        return False
    if not is_xauusd_spot_identity(asset=row.asset, source=row.source, source_ref=ref):
        return False
    decision = qualify_market_source(asset=row.asset, source=row.source, source_ref=ref)
    return decision.quality_status in {"accepted", "observe"}


def _stored_retry_events(session_factory, family: str, event_id: str, evidence_hash: str | None) -> list[dict[str, Any]]:
    with session_factory() as session:
        query = select(XauusdStructureEvent).where(
            XauusdStructureEvent.source_family == family,
            XauusdStructureEvent.event_id == event_id,
        )
        if evidence_hash:
            query = query.where(XauusdStructureEvent.evidence_hash == evidence_hash)
        rows = session.scalars(query).all()
        return [
            {
                "event_id": row.event_id,
                "evidence_hash": row.evidence_hash,
                "evidence": row.evidence,
                "event_open_time": row.event_open_time,
                "kind": row.kind,
                "timeframe": row.timeframe,
            }
            for row in rows
        ]


def _prices(rows: list) -> list[dict[str, Any]]:
    priced = []
    for row in rows:
        available = _version_available(row)
        item = {
            "open_time": _loose_utc(row.open_time),
            "open": row.open,
            "high": row.high,
            "low": row.low,
            "close": row.close,
            "source": row.source,
            "version_sha256": row.version_sha256,
            "warehouse_fact_id": row.warehouse_fact_id,
        }
        if available is not None:
            item["available_at"] = available
        priced.append(item)
    return priced


def _version_available(row) -> datetime | None:
    ref = row.source_ref or {}
    moments = []
    for stamp in (ref.get("retrieved_at"), row.updated_at, row.created_at):
        if isinstance(stamp, datetime):
            moments.append(_loose_utc(stamp))
    return max(moments) if moments else None


def _store_gateway_failure(session_factory, event: dict[str, Any]) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        ensure_analysis_tables(session)
        row = session.scalar(
            select(XauusdStructureResearch).where(
                XauusdStructureResearch.event_id == event["event_id"],
                XauusdStructureResearch.evidence_hash == event["evidence_hash"],
            )
        )
        if row is None:
            added = XauusdStructureResearch(
                event_id=event["event_id"],
                bound_event_id=event["event_id"],
                evidence_hash=event["evidence_hash"],
                schema_version=RESEARCH_SCHEMA,
                status="failed",
                prompt_version=PROMPT_VERSION,
                failure_reason="gateway_unavailable",
                requested_at=now,
                finished_at=now,
                context={"formal_qualification": {"role": "formal_gate", "status": "not_granted", "entry_permission": False}},
                formal_qualification="not_granted",
                entry_permission=False,
            )
            try:
                with session.begin_nested():
                    session.add(added)
                    session.flush()
            except IntegrityError:
                _drop(session, added)
        elif row.status != "completed":
            stale = row.status == "running" and row.requested_at is not None and now - _loose_utc(row.requested_at) < STALE_AFTER
            if not stale:
                row.status = "failed"
                row.failure_reason = "gateway_unavailable"
                row.finished_at = now
                row.interpretation = None
        session.commit()


def _interpret_event(session_factory, event: dict[str, Any], *, gateway, retry: bool, attempt_id: str | None = None) -> str:
    evidence = event["evidence"]
    with session_factory() as session:
        ensure_analysis_tables(session)
        stored = session.scalar(
            select(XauusdStructureEvent).where(
                XauusdStructureEvent.event_id == event["event_id"],
                XauusdStructureEvent.evidence_hash == event["evidence_hash"],
            )
        )
        if stored is None:
            return "missing"
        requested_at = _claim(session, stored, retry=retry, attempt_id=attempt_id)
        if requested_at is None:
            session.commit()
            return "skipped"
        context = capture_context(session, stored.available_at)
        session.commit()
        trigger_basis = stored.trigger_basis
        reversal = list(stored.reversal_conditions or [])
    try:
        response = gateway.chat_sync(
            _messages(evidence, trigger_basis, reversal, context),
            temperature=0.2,
            json_mode=True,
            max_tokens=700,
            audit_context={"caller": "xauusd_structure_research"},
        )
        parsed = _parse_model(getattr(response, "content", ""))
        values = {
            "status": "completed",
            "model": getattr(response, "model", None),
            "provider": getattr(response, "provider", None),
            "interpretation": parsed["interpretation"],
            "failure_reason": None,
            "finished_at": datetime.now(UTC),
            "audit_id": getattr(response, "audit_id", None),
            "context": _with_model_state(context, "completed"),
            "formal_qualification": "not_granted",
            "entry_permission": False,
        }
    except Exception as exc:
        values = {
            "status": "failed",
            "failure_reason": _reason(exc),
            "finished_at": datetime.now(UTC),
            "interpretation": None,
            "context": _with_model_state(context, "failed"),
            "formal_qualification": "not_granted",
            "entry_permission": False,
        }
    with session_factory() as session:
        claim = [
            XauusdStructureResearch.event_id == event["event_id"],
            XauusdStructureResearch.evidence_hash == event["evidence_hash"],
            XauusdStructureResearch.status == "running",
            XauusdStructureResearch.requested_at == requested_at,
        ]
        if attempt_id is not None:
            claim.append(XauusdStructureResearch.attempt_id == attempt_id)
        result = session.execute(
            update(XauusdStructureResearch)
            .where(*claim)
            .values(**values)
        )
        session.commit()
    return values["status"] if result.rowcount == 1 else "lost"


def _claim(session: Session, event: XauusdStructureEvent, *, retry: bool, attempt_id: str | None = None) -> datetime | None:
    now = datetime.now(UTC)
    row = session.scalar(
        select(XauusdStructureResearch).where(
            XauusdStructureResearch.event_id == event.event_id,
            XauusdStructureResearch.evidence_hash == event.evidence_hash,
        )
    )
    if row is None:
        added = XauusdStructureResearch(
            event_id=event.event_id,
            bound_event_id=event.event_id,
            evidence_hash=event.evidence_hash,
            schema_version=RESEARCH_SCHEMA,
            status="running",
            prompt_version=PROMPT_VERSION,
            requested_at=now,
            attempt_id=attempt_id,
            context={"formal_qualification": {"role": "formal_gate", "status": "not_granted"}},
            formal_qualification="not_granted",
            entry_permission=False,
        )
        try:
            with session.begin_nested():
                session.add(added)
                session.flush()
            return now
        except IntegrityError:
            _drop(session, added)
            return None
    if row.status == "completed":
        return None
    stale = row.requested_at is not None and now - _loose_utc(row.requested_at) >= STALE_AFTER
    if row.status == "failed" and not retry:
        return None
    if row.status == "running" and not stale:
        return None
    if row.status == "failed" or (row.status == "running" and stale):
        changed = session.execute(
            update(XauusdStructureResearch)
            .where(
                XauusdStructureResearch.id == row.id,
                XauusdStructureResearch.status == row.status,
                XauusdStructureResearch.requested_at == row.requested_at,
            )
            .values(status="running", requested_at=now, failure_reason=None, finished_at=None, attempt_id=attempt_id)
        )
        return now if changed.rowcount == 1 else None
    return None


def _messages(evidence: Mapping[str, Any], trigger: str, reversal: list[str], context: Mapping[str, Any]):
    payload = {
        "evidence": evidence,
        "trigger_basis": trigger,
        "reversal_conditions": reversal,
        "context": context,
        "kind_label": KIND_LABELS.get(str(evidence.get("kind")), evidence.get("kind")),
    }
    return [
        {
            "role": "system",
            "content": (
                "你只为一条已经检测出的 XAUUSD 结构事件写研究解读。"
                "不得授予交易资格，不得改写 live_strategy.v1、日结方向、CME 坐标或正式门禁。"
                "上下文里 status 为 missing 的宏观、CME 或资金快照必须写成缺失，不能补数值。"
                "只使用证据和可用快照里的价格。"
                "返回 JSON，对象包含 interpretation、entry_permission=false、formal_qualification=\"not_granted\"。"
            ),
        },
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)},
    ]


def _parse_model(content: str) -> dict[str, Any]:
    text_value = content.strip()
    if text_value.startswith("```"):
        text_value = text_value.split("\n", 1)[-1]
        fence = text_value.rfind("```")
        if fence >= 0:
            text_value = text_value[:fence]
    try:
        data = json.loads(text_value)
    except json.JSONDecodeError as exc:
        raise ValueError("model_output_not_json") from exc
    if not isinstance(data, dict):
        raise ValueError("model_output_not_object")
    if data.get("entry_permission") is not False:
        raise ValueError("model_claimed_permission")
    if data.get("formal_qualification") != "not_granted":
        raise ValueError("model_claimed_qualification")
    interpretation = data.get("interpretation")
    if not isinstance(interpretation, str) or not interpretation.strip():
        raise ValueError("model_interpretation_missing")
    return {"interpretation": interpretation.strip()}


def _with_model_state(context: dict[str, Any], status: str) -> dict[str, Any]:
    copied = dict(context)
    copied["model_explanation"] = {"role": "model_inference", "status": status}
    copied["formal_qualification"] = {
        "role": "formal_gate",
        "status": "not_granted",
        "entry_permission": False,
    }
    return copied


def _build_gateway():
    try:
        from apps.llm.gateway import LLMGateway

        return LLMGateway.for_report()
    except Exception:
        return None


def _reason(exc: Exception) -> str:
    text_value = str(exc)
    if isinstance(exc, ValueError) and text_value in _SAFE_REASONS:
        return text_value
    name = type(exc).__name__
    return name if name in _SAFE_REASONS or len(name) <= 80 else "unclassified"


def _observation_snapshot(as_of: datetime, projection: dict[str, Any], stored, family: str) -> dict[str, Any]:
    """JSON snapshot of one scan. A later read replays this instead of projecting again."""

    stance_event_id = projection.get("stance_event_id")
    if not isinstance(stance_event_id, str) or _EVENT_ID.fullmatch(stance_event_id) is None:
        stance_event_id = None
    payload = {
        "as_of": _utc(as_of).isoformat(),
        "structure_stance": projection.get("structure_stance") or "unavailable",
        "stance_event_id": stance_event_id,
        "timeframes": {
            item: _frame(
                stored[item], item, family, as_of,
                stance_event_id=stance_event_id if item == "15m" else None,
            )
            for item in _TIMEFRAMES
        },
        "higher_timeframe": projection.get("higher_timeframe") if isinstance(projection.get("higher_timeframe"), dict) else {"status": "missing", "follows_15m": False},
        "background_4h": projection.get("background_4h") if isinstance(projection.get("background_4h"), dict) else {"status": "missing"},
    }
    return json.loads(json.dumps(payload, default=_json_default))


def _json_default(value: Any):
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def _summary(family: str, *, inserted: int, interpreted: int, failed: int, skipped: int, reason: str | None = None, candidates=None, snapshot: dict[str, Any] | None = None):
    body = {
        "status": "partial" if failed or reason else "ok",
        "reason": reason,
        "source_family": family,
        "inserted_events": inserted,
        "interpreted": interpreted,
        "failed": failed,
        "skipped": skipped,
        "interpretation_candidates": list(candidates or []),
        "entry_permission": False,
        "formal_qualification": "not_granted",
    }
    if snapshot is not None:
        body["snapshot"] = snapshot
    return body


def _drop(session: Session, row: object) -> None:
    try:
        session.expunge(row)
    except InvalidRequestError:
        return


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
    return value.astimezone(UTC)


def _loose_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
