"""Persistence and database-only reads for the official calendar.

This module accepts an already-built official-calendar payload and exact DWD
output bindings.  It deliberately does not read files, collect sources,
reconstruct lineage, call an LLM, or commit the caller's transaction.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from database.models.calendar_results import (
    CalendarEvent,
    CalendarPublicationEvent,
    CalendarResult,
    CalendarSourceBinding,
)
from database.models.warehouse_news import NewsItemContext
from database.models.warehouse_sources import NewsItemFact


SCHEMA_VERSION = "calendar_result.v1"
RULE_VERSION = "official_calendar.builder.v1"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RESULT_STATUSES = frozenset({"ready", "empty", "unknown", "unavailable", "failed"})
PUBLICATION_STATUSES = frozenset({"pending", "ready", "failed", "unavailable"})


class CalendarPersistenceError(ValueError):
    """Stable reason-bearing error for calendar persistence and reads."""

    def __init__(self, reason: str, message: str | None = None):
        self.reason = reason
        super().__init__(f"{reason}: {message}" if message else reason)


class CalendarPersistenceConflict(CalendarPersistenceError):
    pass


@dataclass(frozen=True, slots=True)
class CalendarPersistenceOutcome:
    """Staged result/publication identity; the caller still owns commit."""

    result_id: str | None
    event_seq: int | None
    status: str
    reason: str | None = None
    identity_hash: str | None = None
    content_hash: str | None = None
    replayed: bool = False
    authorized: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "result_id": self.result_id,
            "event_seq": self.event_seq,
            "status": self.status,
            "reason": self.reason,
            "identity_hash": self.identity_hash,
            "content_hash": self.content_hash,
            "replayed": self.replayed,
            "authorized": self.authorized,
        }


def persist_calendar_snapshot(
    session: Session,
    *,
    payload: Mapping[str, Any],
    source_bindings: Mapping[str, Mapping[str, Any] | Iterable[Mapping[str, Any]]] | None = None,
    run_id: str,
    business_date: date | str,
    request_id: str | None = None,
    requested_at: datetime | str | None = None,
    publish: bool = True,
) -> CalendarPersistenceOutcome:
    """Stage one immutable calendar result and its publication observation.

    ``source_bindings`` is the side-channel emitted while selecting DWD rows;
    it is not optional for a non-empty schedule.  An identical semantic
    result is replayed, while a changed body under the same identity is a
    conflict.  Publication rows are append-only, except an exact duplicate
    ``request_id``/identity replay returns its existing event.
    """

    if not isinstance(session, Session):
        raise CalendarPersistenceError("CALENDAR_SESSION_REQUIRED")
    normalized = _normalize_payload(payload, business_date=business_date, run_id=run_id)
    bindings = source_bindings or {}
    requested = _aware(requested_at or normalized["as_of"], "requested_at")
    request = _required_text(request_id or run_id, "request_id", max_length=255)
    identity = _hash_payload(_identity_payload(normalized, bindings))
    content = _hash_payload(_content_payload(normalized, bindings))

    connection = session.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        # sqlite3 legacy mode does not BEGIN for SELECT/SAVEPOINT. Releasing
        # an outermost savepoint would otherwise commit the caller's writes.
        connection.exec_driver_sql("BEGIN")
    nested = session.begin_nested()
    try:
        # Hash identity omits some supplied metadata and deduplicates candidates.
        # Validate every candidate even when an immutable result already exists.
        validated_bindings = _validate_bindings(session, events=normalized["events"], source_bindings=bindings)
        result = session.scalar(select(CalendarResult).where(CalendarResult.identity_hash == identity))
        replayed = False
        if result is not None:
            if result.content_hash != content:
                raise CalendarPersistenceConflict(
                    "CALENDAR_RESULT_IDENTITY_CONFLICT",
                    "same semantic calendar identity has different content",
                )
            _validate_existing_result(result, normalized, identity, content)
            replayed = True
        else:
            result = _insert_result(
                session,
                normalized=normalized,
                identity_hash=identity,
                content_hash=content,
                run_id=run_id,
                requested_at=requested,
                source_binding_count=sum(len(rows) for rows in validated_bindings.values()),
            )
            event_rows = _insert_events(session, result=result, events=normalized["events"])
            _insert_bindings(
                session,
                result=result,
                event_rows=event_rows,
                validated_bindings=validated_bindings,
            )
            session.flush()

        if not publish:
            nested.commit()
            return CalendarPersistenceOutcome(
                result_id=result.result_id,
                event_seq=None,
                status=result.status,
                reason=result.reason,
                identity_hash=identity,
                content_hash=content,
                replayed=replayed,
                authorized=False,
            )

        publication = _publication_for_exact_request(
            session,
            request_id=request,
            business_date=normalized["business_date"],
            identity_hash=identity,
        )
        if publication is None:
            publication = CalendarPublicationEvent(
                id=str(uuid4()),
                business_date=normalized["business_date"],
                request_id=request,
                run_id=_required_text(run_id, "run_id", max_length=255),
                requested_at=requested,
                status="ready" if result.status in {"ready", "empty"} else "unavailable",
                result_id=result.result_id,
                identity_hash=identity,
                content_hash=content,
                reason=result.reason if result.status not in {"ready", "empty"} else None,
            )
            session.add(publication)
            session.flush([publication])
        elif publication.content_hash != content or publication.result_id != result.result_id:
            raise CalendarPersistenceConflict(
                "CALENDAR_PUBLICATION_REQUEST_CONFLICT",
                "request_id is already bound to another calendar result",
            )
        nested.commit()
        return CalendarPersistenceOutcome(
            result_id=result.result_id,
            event_seq=publication.event_seq,
            status=publication.status,
            reason=publication.reason,
            identity_hash=identity,
            content_hash=content,
            replayed=replayed,
        )
    except Exception:
        nested.rollback()
        raise


def append_calendar_publication_failure(
    session: Session,
    *,
    business_date: date | str,
    run_id: str,
    request_id: str | None,
    requested_at: datetime | str,
    reason: str,
) -> CalendarPersistenceOutcome:
    """Append a latest failed/unavailable attempt without an older fallback."""

    failure = _required_text(reason, "reason", max_length=2000)
    event = persist_calendar_publication(
        session,
        business_date=business_date,
        run_id=run_id,
        request_id=request_id,
        requested_at=requested_at,
        status="failed",
        reason=failure,
    )
    return CalendarPersistenceOutcome(
        result_id=None,
        event_seq=event.event_seq,
        status=event.status,
        reason=event.reason,
        authorized=True,
    )


def persist_calendar_publication(
    session: Session,
    *,
    business_date: date | str,
    run_id: str,
    request_id: str | None,
    requested_at: datetime | str,
    status: str,
    result_id: str | None = None,
    identity_hash: str | None = None,
    content_hash: str | None = None,
    reason: str | None = None,
) -> CalendarPublicationEvent:
    """Append one publication observation without committing the transaction."""

    if status not in PUBLICATION_STATUSES:
        raise CalendarPersistenceError("CALENDAR_PUBLICATION_STATUS_INVALID")
    day = _date(business_date, "business_date")
    request = _required_text(request_id or run_id, "request_id", max_length=255)
    run = _required_text(run_id, "run_id", max_length=255)
    at = _aware(requested_at, "requested_at")
    failure = _optional_text(reason, "reason", max_length=2000)
    if status in {"failed", "unavailable"} and not failure:
        raise CalendarPersistenceError("CALENDAR_PUBLICATION_REASON_REQUIRED")
    if status == "ready" and not result_id:
        raise CalendarPersistenceError("CALENDAR_PUBLICATION_RESULT_REQUIRED")
    for value, field in ((identity_hash, "identity_hash"), (content_hash, "content_hash")):
        if value is not None and not SHA256_RE.fullmatch(value):
            raise CalendarPersistenceError("CALENDAR_PUBLICATION_HASH_INVALID", field)
    event = CalendarPublicationEvent(
        id=str(uuid4()),
        business_date=day,
        request_id=request,
        run_id=run,
        requested_at=at,
        status=status,
        result_id=result_id,
        identity_hash=identity_hash,
        content_hash=content_hash,
        reason=failure,
    )
    session.add(event)
    session.flush([event])
    return event


def append_calendar_publication_pending(
    session: Session,
    *,
    business_date: date | str,
    run_id: str,
    request_id: str | None,
    requested_at: datetime | str,
) -> CalendarPersistenceOutcome:
    event = persist_calendar_publication(
        session,
        business_date=business_date,
        run_id=run_id,
        request_id=request_id,
        requested_at=requested_at,
        status="pending",
    )
    return CalendarPersistenceOutcome(
        result_id=None,
        event_seq=event.event_seq,
        status=event.status,
        reason=event.reason,
        authorized=True,
    )


def calendar_publications():
    """Use the last recorded clock for an identical, append-only request outcome."""
    row = CalendarPublicationEvent
    later = aliased(row)
    # Different failures, results and hashes remain independent observations.
    same_outcome = select(later.id).where(
        later.business_date == row.business_date,
        later.request_id == row.request_id,
        later.run_id == row.run_id,
        later.status == row.status,
        later.result_id.is_not_distinct_from(row.result_id),
        later.identity_hash.is_not_distinct_from(row.identity_hash),
        later.content_hash.is_not_distinct_from(row.content_hash),
        later.reason.is_not_distinct_from(row.reason),
        later.event_seq > row.event_seq,
    )
    return select(row).where(~same_outcome.exists())


def get_latest_calendar_read_model(
    session: Session,
    *,
    business_date: date | str | None = None,
    now: datetime | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Read the newest publication for one business date, without fallback."""

    if not isinstance(session, Session):
        raise CalendarPersistenceError("CALENDAR_SESSION_REQUIRED")
    if now is not None:
        _aware(now, "now")
    if business_date is not None:
        day = _date(business_date, "business_date")
    else:
        # The latest persisted business date is the current calendar head.
        # A missing midnight run must not hide a recent still-valid schedule;
        # request/event ordering below still makes a newer failed attempt win.
        day = session.scalar(select(func.max(CalendarPublicationEvent.business_date)))
        if day is None:
            return {
                "status": "unavailable",
                "reason": "calendar_publication_missing",
                "business_date": None,
                "events": [],
                "source_refs": [],
            }
    conditions = [CalendarPublicationEvent.business_date == day]
    if request_id is not None:
        conditions.append(CalendarPublicationEvent.request_id == _required_text(request_id, "request_id", max_length=255))
    with session.no_autoflush:
        publication = session.scalar(
            calendar_publications()
            .where(*conditions)
            .order_by(
                CalendarPublicationEvent.requested_at.desc(),
                CalendarPublicationEvent.event_seq.desc(),
            )
        )
    if publication is None:
        return {
            "status": "unavailable",
            "reason": "calendar_publication_missing",
            "business_date": day.isoformat(),
            "events": [],
            "source_refs": [],
        }
    if publication.status != "ready" or publication.result_id is None:
        return {
            "status": "unavailable",
            "reason": publication.reason or "calendar_publication_unavailable",
            "business_date": day.isoformat(),
            "publication_event_seq": publication.event_seq,
            "requested_at": _iso(publication.requested_at),
            "events": [],
            "source_refs": [],
        }
    result = session.get(CalendarResult, publication.result_id)
    if result is None:
        return {
            "status": "unavailable",
            "reason": "calendar_result_missing",
            "business_date": day.isoformat(),
            "publication_event_seq": publication.event_seq,
            "events": [],
            "source_refs": [],
        }
    if result.identity_hash != publication.identity_hash or result.content_hash != publication.content_hash:
        return {
            "status": "unavailable",
            "reason": "calendar_publication_hash_mismatch",
            "business_date": day.isoformat(),
            "publication_event_seq": publication.event_seq,
            "events": [],
            "source_refs": [],
        }
    events = list(
        session.scalars(
            select(CalendarEvent)
            .where(CalendarEvent.result_id == result.result_id)
            .order_by(CalendarEvent.start_date, CalendarEvent.end_date, CalendarEvent.event_id)
        )
    )
    bindings = list(
        session.scalars(
            select(CalendarSourceBinding)
            .where(CalendarSourceBinding.result_id == result.result_id)
            .order_by(CalendarSourceBinding.event_id, CalendarSourceBinding.id)
        )
    )
    if len(events) != result.event_count or len(bindings) != result.source_binding_count:
        return {
            "status": "unavailable",
            "reason": "calendar_result_children_missing",
            "business_date": day.isoformat(),
            "publication_event_seq": publication.event_seq,
            "events": [],
            "source_refs": [],
        }
    refs_by_event: dict[str, list[dict[str, Any]]] = {}
    for binding in bindings:
        refs_by_event.setdefault(binding.event_id, []).append(_binding_ref(binding))
    event_payload = [_event_payload(row, refs_by_event.get(row.id, [])) for row in events]
    return {
        "status": result.status,
        "reason": result.reason,
        "business_date": day.isoformat(),
        "result_id": result.result_id,
        "publication_event_seq": publication.event_seq,
        "requested_at": _iso(publication.requested_at),
        "generated_at": _iso(result.as_of),
        "as_of": _iso(result.as_of),
        "window_start_date": result.window_start_date.isoformat(),
        "window_end_date": result.window_end_date.isoformat(),
        "horizon_days": result.horizon_days,
        "time_precision": result.time_precision,
        "source_key": result.source_key,
        "feed_key": result.feed_key,
        "source_keys": list(result.source_keys or []),
        "events": event_payload,
        "source_refs": _dedupe_refs([
            *list(result.source_refs or []),
            *[ref for event in event_payload for ref in event.get("source_refs", [])],
        ]),
    }


def read_calendar_publication(
    session: Session,
    *,
    business_date: date | str | None = None,
    now: datetime | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Compatibility alias for the DB-only page read model loader."""

    return get_latest_calendar_read_model(
        session, business_date=business_date, now=now, request_id=request_id
    )


def _normalize_payload(payload: Mapping[str, Any], *, business_date: date | str, run_id: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise CalendarPersistenceError("CALENDAR_PAYLOAD_INVALID")
    day = _date(business_date, "business_date")
    run = _required_text(run_id, "run_id", max_length=255)
    as_of = _aware(payload.get("as_of"), "payload.as_of")
    status = str(payload.get("status") or "").strip().lower()
    if status not in {"available", "empty", "unavailable", "failed", "unknown"}:
        raise CalendarPersistenceError("CALENDAR_STATUS_INVALID")
    events_raw = payload.get("events")
    if events_raw is None:
        events_raw = []
    if not isinstance(events_raw, (list, tuple)):
        raise CalendarPersistenceError("CALENDAR_EVENTS_INVALID")
    window_start = _date(payload.get("window_start_date"), "window_start_date")
    window_end = _date(payload.get("window_end_date"), "window_end_date")
    if window_end < window_start:
        raise CalendarPersistenceError("CALENDAR_WINDOW_INVALID")
    horizon = payload.get("horizon_days")
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon < 0:
        horizon = (window_end - window_start).days
    time_precision = str(payload.get("time_precision") or "day").strip().lower()
    if time_precision not in {"day", "datetime", "unknown"}:
        raise CalendarPersistenceError("CALENDAR_TIME_PRECISION_INVALID")
    events = [_normalize_event(item) for item in events_raw]
    seen: set[str] = set()
    for event in events:
        if event["event_id"] in seen:
            raise CalendarPersistenceError("CALENDAR_DUPLICATE_EVENT_ID")
        seen.add(event["event_id"])
    if status == "available" and events:
        result_status = "ready"
    elif status in {"available", "empty"}:
        result_status = "empty"
    elif status == "unknown":
        result_status = "unknown"
    elif status == "failed":
        result_status = "failed"
    else:
        result_status = "unavailable"
    reason = _optional_text(payload.get("reason"), "reason", max_length=2000)
    if result_status in {"unknown", "unavailable", "failed"} and not reason:
        reason = "official_calendar_unavailable"
    source_keys = _source_keys(payload.get("source_keys"), payload.get("source_key"))
    source_refs_raw = payload.get("source_refs") or []
    if not isinstance(source_refs_raw, (list, tuple)):
        raise CalendarPersistenceError("CALENDAR_SOURCE_REFS_INVALID")
    source_refs = [_normalize_source_ref(item) for item in source_refs_raw]
    return {
        "business_date": day,
        "run_id": run,
        "as_of": as_of,
        "schema_version": SCHEMA_VERSION,
        "rule_version": RULE_VERSION,
        "source_key": _required_text(payload.get("source_key") or "official_calendar", "source_key", max_length=128),
        "feed_key": _required_text(payload.get("feed_key") or "upcoming_events", "feed_key", max_length=128),
        "source_keys": source_keys,
        "source_refs": source_refs,
        "window_start_date": window_start,
        "window_end_date": window_end,
        "horizon_days": horizon,
        "time_precision": time_precision,
        "status": result_status,
        "reason": reason,
        "events": events,
    }


def _normalize_event(item: Any) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise CalendarPersistenceError("CALENDAR_EVENT_INVALID")
    event_id = _required_text(item.get("event_id"), "event_id", max_length=255)
    title = _required_text(item.get("title"), "title", max_length=2000)
    start = _date(item.get("start_date"), "event.start_date")
    end = _date(item.get("end_date") or item.get("start_date"), "event.end_date")
    if end < start:
        raise CalendarPersistenceError("CALENDAR_EVENT_RANGE_INVALID")
    event_type = _required_text(item.get("event_type") or "official_macro_release", "event_type", max_length=64)
    event_status = str(item.get("event_status") or "scheduled").strip().lower()
    if event_status not in {"scheduled", "cancelled", "unknown"}:
        event_status = "unknown"
    verification = _required_text(
        item.get("verification_status") or "official_confirmed",
        "verification_status",
        max_length=64,
    )
    precision = str(item.get("time_precision") or "day").strip().lower()
    if precision not in {"day", "datetime", "unknown"}:
        precision = "unknown"
    time_status = str(item.get("time_status") or "unavailable").strip().lower()
    if time_status not in {"available", "unavailable", "unknown"}:
        time_status = "unknown"
    event_time = item.get("event_time")
    if event_time is not None:
        event_time = _aware(event_time, "event.event_time")
    timezone_name = _optional_text(item.get("timezone"), "event.timezone", max_length=64)
    if event_time is None:
        # Date-only source schedules must not acquire a fake midnight or UTC.
        timezone_name = None
        precision = "day"
        time_status = "unavailable"
    refs = item.get("source_refs") or []
    if not isinstance(refs, (list, tuple)):
        raise CalendarPersistenceError("CALENDAR_EVENT_SOURCE_REFS_INVALID")
    source_refs = [_normalize_source_ref(ref) for ref in refs]
    return {
        "event_id": event_id,
        "event_type": event_type,
        "title": title,
        "start_date": start,
        "end_date": end,
        "date_text": _optional_text(item.get("date_text"), "event.date_text", max_length=512),
        "is_sep": item.get("is_sep") if type(item.get("is_sep")) is bool else False,
        "event_status": event_status,
        "verification_status": verification,
        "time_precision": precision,
        "time_status": time_status,
        "event_time": event_time,
        "timezone": timezone_name,
        "source_refs": source_refs,
    }


def _normalize_source_ref(item: Any) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise CalendarPersistenceError("CALENDAR_SOURCE_REF_INVALID")
    result: dict[str, Any] = {}
    for key, limit in (
        ("source_ref", 255), ("source", 128), ("source_key", 128), ("feed_key", 128),
        ("source_type", 64), ("source_url", 2048), ("reference", 2048),
        ("raw_path", 2048), ("parsed_path", 2048), ("status", 64),
    ):
        value = _optional_text(item.get(key), f"source_ref.{key}", max_length=limit)
        if value is not None:
            result[key] = value
    retrieved = item.get("retrieved_at")
    if retrieved is not None:
        result["retrieved_at"] = _iso(_aware(retrieved, "source_ref.retrieved_at"))
    return result


def _insert_result(
    session: Session,
    *,
    normalized: Mapping[str, Any],
    identity_hash: str,
    content_hash: str,
    run_id: str,
    requested_at: datetime,
    source_binding_count: int,
) -> CalendarResult:
    result = CalendarResult(
        result_id=str(uuid4()),
        business_date=normalized["business_date"],
        run_id=_required_text(run_id, "run_id", max_length=255),
        requested_at=requested_at,
        as_of=normalized["as_of"],
        schema_version=normalized["schema_version"],
        rule_version=normalized["rule_version"],
        source_key=normalized["source_key"],
        feed_key=normalized["feed_key"],
        source_keys=list(normalized["source_keys"]),
        source_refs=list(normalized["source_refs"]),
        window_start_date=normalized["window_start_date"],
        window_end_date=normalized["window_end_date"],
        horizon_days=normalized["horizon_days"],
        time_precision=normalized["time_precision"],
        status=normalized["status"],
        reason=normalized["reason"],
        event_count=len(normalized["events"]),
        source_binding_count=source_binding_count,
        identity_hash=identity_hash,
        content_hash=content_hash,
        persisted_at=datetime.now(UTC),
    )
    session.add(result)
    session.flush([result])
    return result


def _insert_events(session: Session, *, result: CalendarResult, events: list[dict[str, Any]]) -> dict[str, CalendarEvent]:
    rows: dict[str, CalendarEvent] = {}
    for event in events:
        row = CalendarEvent(
            id=str(uuid4()),
            result_id=result.result_id,
            event_id=event["event_id"],
            event_type=event["event_type"],
            title=event["title"],
            start_date=event["start_date"],
            end_date=event["end_date"],
            date_text=event["date_text"],
            is_sep=event["is_sep"],
            event_status=event["event_status"],
            verification_status=event["verification_status"],
            time_precision=event["time_precision"],
            time_status=event["time_status"],
            event_time=event["event_time"],
            timezone=event["timezone"],
            content_hash=_hash_payload(_event_identity_payload(event)),
        )
        session.add(row)
        rows[event["event_id"]] = row
    session.flush()
    return rows


def _validate_bindings(
    session: Session,
    *,
    events: list[dict[str, Any]],
    source_bindings: Mapping[str, Mapping[str, Any] | Iterable[Mapping[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """Resolve every supplied candidate before replay or immutable insertion."""
    validated: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        selected = _selected_bindings(source_bindings, event, deduplicate=False)
        if not selected:
            raise CalendarPersistenceError(
                "CALENDAR_SOURCE_BINDING_MISSING",
                f"no exact DWD binding for event {event['event_id']}",
            )
        rows = validated[event["event_id"]] = []
        seen: set[tuple[int, str]] = set()
        for source_ref, supplied in selected:
            exact = _validate_dwd_binding(session, event=event, source_ref=source_ref, supplied=supplied)
            # Optional hash fields and ID aliases may differ in the input.
            # Deduplicate the validated DWD identity, after checking even
            # repeated candidates so invalid metadata cannot be hidden.
            key = (exact["fact_id"], exact["version_sha256"])
            if key not in seen:
                seen.add(key)
                rows.append(exact)
    return validated


def _insert_bindings(
    session: Session,
    *,
    result: CalendarResult,
    event_rows: Mapping[str, CalendarEvent],
    validated_bindings: Mapping[str, list[dict[str, Any]]],
) -> None:
    for event_id, rows in validated_bindings.items():
        for exact in rows:
            binding = CalendarSourceBinding(
                id=str(uuid4()),
                result_id=result.result_id,
                event_id=event_rows[event_id].id,
                source_ref=exact["source_ref"],
                dwd_fact_id=exact["fact_id"],
                dwd_context_id=exact["context_id"],
                source_id=exact["source_id"],
                producer_run_id=exact["producer_run_id"],
                duplicate_key=exact["duplicate_key"],
                source_record_id=exact["source_record_id"],
                version_sha256=exact["version_sha256"],
                context_sha256=exact["context_sha256"],
                source_key=exact["source_key"],
                source_type=exact["source_type"],
                feed_key=exact["feed_key"],
                source_url=exact["source_url"],
                reference=exact["reference"],
                raw_path=exact["raw_path"],
                parsed_path=exact["parsed_path"],
                retrieved_at=exact["retrieved_at"],
                binding_hash=_hash_payload(exact),
            )
            session.add(binding)
    session.flush()


def _selected_bindings(
    source_bindings: Mapping[str, Mapping[str, Any] | Iterable[Mapping[str, Any]]],
    event: Mapping[str, Any],
    *,
    deduplicate: bool = True,
) -> list[tuple[str, Mapping[str, Any]]]:
    values: list[tuple[str, Mapping[str, Any]]] = []
    candidates: list[tuple[str, Any]] = [(event["event_id"], source_bindings.get(event["event_id"]))]
    for ref in event.get("source_refs") or []:
        ref_key = str(ref.get("source_ref") or "").strip()
        if ref_key and ref_key != event["event_id"]:
            candidates.append((ref_key, source_bindings.get(ref_key)))
    seen: set[tuple[Any, ...]] = set()
    for source_ref, raw in candidates:
        if raw is None:
            continue
        items = [raw] if isinstance(raw, Mapping) else list(raw) if isinstance(raw, (list, tuple)) else []
        for item in items:
            if not isinstance(item, Mapping):
                raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_INVALID")
            if not deduplicate:
                values.append((source_ref, item))
                continue
            key = (
                _int_alias(item, "dwd_fact_id", "fact_id", "warehouse_fact_id"),
                _int_alias(item, "dwd_context_id", "context_id", "warehouse_context_id"),
                item.get("version_sha256") or item.get("source_version_sha256"),
                item.get("context_sha256"),
            )
            if all(value is None for value in key):
                key = (source_ref, id(item))
            if key in seen:
                continue
            seen.add(key)
            values.append((source_ref, item))
    return values


def _validate_dwd_binding(
    session: Session,
    *,
    event: Mapping[str, Any],
    source_ref: str,
    supplied: Mapping[str, Any],
) -> dict[str, Any]:
    fact_id = _int_alias(supplied, "dwd_fact_id", "fact_id", "warehouse_fact_id")
    context_id = _int_alias(supplied, "dwd_context_id", "context_id", "warehouse_context_id")
    if fact_id is None or context_id is None:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_IDS_MISSING")
    fact = session.get(NewsItemFact, fact_id)
    context = session.get(NewsItemContext, context_id)
    if fact is None or context is None:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_DWD_MISSING")
    if context.news_fact_id != fact.id:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_PARENT_MISMATCH")
    if fact.duplicate_key != event["event_id"]:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_DUPLICATE_KEY_MISMATCH")
    supplied_key = _optional_text(supplied.get("duplicate_key"), "binding.duplicate_key", max_length=255)
    if supplied_key is not None and supplied_key != fact.duplicate_key:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_DUPLICATE_KEY_MISMATCH")
    supplied_version = _optional_text(
        supplied.get("version_sha256") or supplied.get("source_version_sha256"),
        "binding.version_sha256",
        max_length=64,
    )
    if supplied_version is not None and supplied_version != fact.version_sha256:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_VERSION_MISMATCH")
    supplied_context = _optional_text(supplied.get("context_sha256"), "binding.context_sha256", max_length=64)
    if supplied_context is not None and supplied_context != context.context_sha256:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_CONTEXT_VERSION_MISMATCH")
    supplied_source_id = _int_alias(supplied, "source_id")
    if supplied_source_id is not None and supplied_source_id != fact.source_id:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_SOURCE_ID_MISMATCH")
    supplied_producer = _int_alias(supplied, "producer_run_id")
    if supplied_producer is not None and supplied_producer != fact.producer_run_id:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_PRODUCER_MISMATCH")
    supplied_record = _optional_text(supplied.get("source_record_id"), "binding.source_record_id", max_length=255)
    if supplied_record is not None and supplied_record != fact.source_record_id:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_RECORD_ID_MISMATCH")
    supplied_source_key = _optional_text(supplied.get("source_key"), "binding.source_key", max_length=128)
    if supplied_source_key is not None and supplied_source_key != fact.source_key:
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_SOURCE_KEY_MISMATCH")
    if not SHA256_RE.fullmatch(fact.version_sha256 or "") or not SHA256_RE.fullmatch(context.context_sha256 or ""):
        raise CalendarPersistenceError("CALENDAR_SOURCE_BINDING_HASH_INVALID")
    return {
        "fact_id": int(fact.id),
        "context_id": int(context.news_fact_id),
        "source_id": int(fact.source_id),
        "producer_run_id": int(fact.producer_run_id),
        "duplicate_key": fact.duplicate_key,
        "source_record_id": fact.source_record_id,
        "version_sha256": fact.version_sha256,
        "context_sha256": context.context_sha256,
        "source_key": fact.source_key,
        "source_type": fact.source_type,
        "feed_key": fact.feed_key,
        "source_url": _bounded_url(
            supplied.get("source_url") or context.calendar_source_url or fact.url
        ),
        "reference": _bounded_url(supplied.get("reference") or fact.url),
        "raw_path": _bounded_text(supplied.get("raw_path") or fact.raw_path, 2048),
        "parsed_path": _bounded_text(supplied.get("parsed_path") or fact.parsed_path, 2048),
        "retrieved_at": _optional_aware(supplied.get("retrieved_at") or fact.fetched_at),
        "source_ref": source_ref,
    }


def _validate_existing_result(
    result: CalendarResult,
    normalized: Mapping[str, Any],
    identity_hash: str,
    content_hash: str,
) -> None:
    if result.identity_hash != identity_hash or result.content_hash != content_hash:
        raise CalendarPersistenceConflict("CALENDAR_RESULT_HASH_MISMATCH")
    if result.business_date != normalized["business_date"] or result.status != normalized["status"]:
        raise CalendarPersistenceConflict("CALENDAR_RESULT_IDENTITY_CONFLICT")


def _publication_for_exact_request(
    session: Session,
    *,
    request_id: str,
    business_date: date,
    identity_hash: str,
) -> CalendarPublicationEvent | None:
    return session.scalar(
        select(CalendarPublicationEvent)
        .where(
            CalendarPublicationEvent.request_id == request_id,
            CalendarPublicationEvent.business_date == business_date,
            CalendarPublicationEvent.identity_hash == identity_hash,
        )
        .order_by(CalendarPublicationEvent.event_seq.desc())
    )


def _identity_payload(normalized: Mapping[str, Any], bindings: Mapping[str, Any]) -> dict[str, Any]:
    # Request/run identity is intentionally excluded: the same semantic
    # schedule can be replayed by a different worker request.
    return {
        "schema_version": normalized["schema_version"],
        "rule_version": normalized["rule_version"],
        "business_date": normalized["business_date"],
        # The builder cutoff is part of the immutable point-in-time schedule
        # identity.  Request/run aliases are deliberately not.
        "as_of": normalized["as_of"],
        "window_start_date": normalized["window_start_date"],
        "window_end_date": normalized["window_end_date"],
        "horizon_days": normalized["horizon_days"],
        "source_key": normalized["source_key"],
        "feed_key": normalized["feed_key"],
        "events": [_event_identity_payload(event) for event in normalized["events"]],
        "bindings": _binding_identity_payload(bindings, normalized["events"]),
    }


def _content_payload(normalized: Mapping[str, Any], bindings: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **_identity_payload(normalized, bindings),
        "as_of": normalized["as_of"],
        "status": normalized["status"],
        "reason": normalized["reason"],
        "time_precision": normalized["time_precision"],
        "source_refs": normalized["source_refs"],
        "events": normalized["events"],
        "bindings": _binding_content_payload(bindings, normalized["events"]),
    }


def _event_identity_payload(event: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: event.get(key)
        for key in (
            "event_id", "event_type", "start_date", "end_date", "date_text", "is_sep",
            "event_status", "verification_status", "time_precision", "time_status", "event_time", "timezone",
        )
    }


def _binding_identity_payload(bindings: Mapping[str, Any], events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for event in events:
        for _, item in _selected_bindings(bindings, event):
            values.append({
                "event_id": event["event_id"],
                "fact_id": _int_alias(item, "dwd_fact_id", "fact_id", "warehouse_fact_id"),
                "context_id": _int_alias(item, "dwd_context_id", "context_id", "warehouse_context_id"),
                "duplicate_key": item.get("duplicate_key"),
                "version_sha256": item.get("version_sha256") or item.get("source_version_sha256"),
                "context_sha256": item.get("context_sha256"),
            })
    values.sort(key=lambda item: json.dumps(item, sort_keys=True, default=str))
    return values


def _binding_content_payload(bindings: Mapping[str, Any], events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for event in events:
        for source_ref, item in _selected_bindings(bindings, event):
            values.append({
                **next((value for value in _binding_identity_payload({event["event_id"]: item}, [event]) if value), {}),
                "source_ref": source_ref,
                "source_key": item.get("source_key"),
                "source_url": item.get("source_url"),
                "reference": item.get("reference"),
                "raw_path": item.get("raw_path"),
                "parsed_path": item.get("parsed_path"),
                "retrieved_at": item.get("retrieved_at"),
            })
    values.sort(key=lambda item: json.dumps(item, sort_keys=True, default=str))
    return values


def _event_payload(row: CalendarEvent, refs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "event_id": row.event_id,
        "event_type": row.event_type,
        "title": row.title,
        "start_date": row.start_date.isoformat(),
        "end_date": row.end_date.isoformat(),
        "date_text": row.date_text,
        "is_sep": row.is_sep,
        "event_status": row.event_status,
        "verification_status": row.verification_status,
        "time_precision": row.time_precision,
        "time_status": row.time_status,
        "event_time": _iso(row.event_time) if row.event_time is not None else None,
        "timezone": row.timezone,
        "source_refs": refs,
    }


def _binding_ref(row: CalendarSourceBinding) -> dict[str, Any]:
    return {
        "source_ref": row.source_ref,
        "source": row.source_key,
        "source_key": row.source_key,
        "source_type": row.source_type,
        "feed_key": row.feed_key,
        "source_url": row.source_url,
        "reference": row.reference,
        "raw_path": row.raw_path,
        "parsed_path": row.parsed_path,
        "retrieved_at": _iso(row.retrieved_at) if row.retrieved_at is not None else None,
        "dwd_fact_id": row.dwd_fact_id,
        "dwd_context_id": row.dwd_context_id,
        "version_sha256": row.version_sha256,
        "context_sha256": row.context_sha256,
    }


def _source_keys(value: Any, source_key: Any) -> list[str]:
    values = list(value) if isinstance(value, (list, tuple)) else []
    if source_key is not None:
        values.append(source_key)
    result: list[str] = []
    for item in values:
        if not isinstance(item, str) or not item.strip():
            continue
        value = item.strip()
        if value not in result:
            result.append(value[:128])
    return result


def _dedupe_refs(refs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in refs:
        if not isinstance(raw, Mapping):
            continue
        item = dict(raw)
        key = _json(item)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _hash_payload(payload: Any) -> str:
    return sha256(_json(payload).encode("utf-8")).hexdigest()


def _json(value: Any) -> str:
    def default(item: Any):
        if isinstance(item, datetime):
            return _iso(item)
        if isinstance(item, date):
            return item.isoformat()
        raise TypeError(type(item).__name__)

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=default)


def _required_text(value: Any, name: str, *, max_length: int) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > max_length:
        raise CalendarPersistenceError("CALENDAR_FIELD_INVALID", name)
    return value


def _optional_text(value: Any, name: str, *, max_length: int) -> str | None:
    if value is None:
        return None
    return _required_text(value, name, max_length=max_length)


def _date(value: Any, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, (date, str)):
        raise CalendarPersistenceError("CALENDAR_DATE_INVALID", name)
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value.strip())
    except (AttributeError, ValueError) as exc:
        raise CalendarPersistenceError("CALENDAR_DATE_INVALID", name) from exc


def _aware(value: Any, name: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise CalendarPersistenceError("CALENDAR_TIMESTAMP_INVALID", name) from exc
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise CalendarPersistenceError("CALENDAR_TIMESTAMP_INVALID", name)
    return value.astimezone(UTC)


def _optional_aware(value: Any) -> datetime | None:
    return None if value is None else _aware(value, "binding.retrieved_at")


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _int_alias(value: Mapping[str, Any], *keys: str) -> int | None:
    for key in keys:
        raw = value.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool):
            return None
        try:
            parsed = int(raw)
        except (TypeError, ValueError):
            return None
        return parsed if parsed > 0 else None
    return None


def _bounded_text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:limit] if value else None


def _bounded_url(value: Any) -> str | None:
    return _bounded_text(value, 2048)


# Descriptive compatibility names used by worker/read-model callers.
persist_calendar_result = persist_calendar_snapshot
save_calendar_snapshot = persist_calendar_snapshot
get_calendar_read_model = get_latest_calendar_read_model
