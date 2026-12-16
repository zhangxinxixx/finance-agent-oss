"""DB-only DWS/ADS economic-calendar read model for browser pages."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import SingletonThreadPool, StaticPool

from apps.api.services.page_data_boundary import sanitize_page_payload


_STALE_AFTER_SECONDS = 48 * 60 * 60


@contextmanager
def _committed_reader(caller: Session | None):
    """Read on an owned Session, outside any caller transaction or autoflush."""

    if caller is None:
        try:
            from database.models.engine import SessionLocal

            reader = SessionLocal(autoflush=False)
        except Exception:
            reader = None
    else:
        bind = caller.get_bind()
        engine = bind.engine if isinstance(bind, Connection) else bind
        if (
            engine.dialect.name == "sqlite"
            and isinstance(engine.pool, (SingletonThreadPool, StaticPool))
            and (caller.in_transaction() or (isinstance(bind, Connection) and bind.in_transaction()))
        ):
            # These pools can hand a new Session the caller's very same DBAPI
            # connection. Reading/closing it would expose/roll back its writes.
            raise SQLAlchemyError("calendar_reader_connection_not_independent")
        reader = Session(
            bind=engine,
            autoflush=False,
        )
    try:
        yield reader
    finally:
        if reader is not None:
            reader.close()


def get_calendar_summary(
    *,
    session: Session | None = None,
    project_root: Path | None = None,
    now: datetime | None = None,
    business_date: date | str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Return only the latest typed DB publication for one business date.

    ``project_root`` remains a source-compatible argument for callers that
    used the old file reader, but it is intentionally ignored.  GETs never
    scan feature files, read raw/parsed artifacts, refresh sources, run DDL,
    or fall back to an older publication when the newest request failed.  When
    ``business_date`` is omitted, the DAO selects the latest persisted
    business date before applying request/event ordering.
    """

    evaluated_at = _aware(now or datetime.now(UTC))
    try:
        from database.queries.calendar_results import get_latest_calendar_read_model

        with _committed_reader(session) as reader:
            if reader is None:
                return _unavailable(evaluated_at, reason="dws_calendar_unavailable")
            stored = get_latest_calendar_read_model(
                reader,
                business_date=business_date,
                now=evaluated_at,
                request_id=request_id,
            )
    except (SQLAlchemyError, ValueError, TypeError, OSError):
        stored = {
            "status": "unavailable",
            "reason": "dws_calendar_unavailable",
            "events": [],
            "source_refs": [],
        }

    return _project_read_model(stored, evaluated_at=evaluated_at)


def _project_read_model(stored: dict[str, Any], *, evaluated_at: datetime) -> dict[str, Any]:
    generated_at = _parse_time(stored.get("generated_at") or stored.get("as_of"))
    age_seconds = int((evaluated_at - generated_at).total_seconds()) if generated_at is not None else None
    stale = age_seconds is None or age_seconds < 0 or age_seconds > _STALE_AFTER_SECONDS

    raw_events = stored.get("events") or []
    events = [
        _project_event(item, now=evaluated_at)
        for item in raw_events
        if isinstance(item, dict)
    ]
    events = [item for item in events if item.get("title") and item.get("event_date")]
    events.sort(key=_event_sort_key)

    source_status = str(stored.get("status") or "").strip().lower()
    if source_status in {"failed", "unavailable", "unknown", "invalid"}:
        status = "unavailable"
        reason = str(stored.get("reason") or "dws_calendar_unavailable")
    elif source_status == "empty":
        status = "empty"
        reason = str(stored.get("reason") or "no_calendar_events")
    elif source_status in {"ready", "available", "ok"}:
        if events:
            status = "stale" if stale else "available"
            reason = "source_stale" if stale else None
        else:
            status = "empty"
            reason = str(stored.get("reason") or "no_calendar_events")
    else:
        status = "unavailable"
        reason = str(stored.get("reason") or "dws_calendar_unavailable")

    event_dates = [str(item["event_date"]) for item in events if item.get("event_date")]
    payload = {
        "generated_at": stored.get("generated_at") or stored.get("as_of"),
        "status": status,
        "reason": reason,
        "stats": {
            "total": len(events),
            "upcoming": sum(item.get("release_state") == "upcoming" for item in events),
            "released": sum(item.get("release_state") == "released" for item in events),
            "pending": sum(item.get("release_state") == "pending" for item in events),
            "high_impact": sum(item.get("is_high_impact") is True for item in events),
            "earliest_event_date": min(event_dates) if event_dates else None,
            "latest_event_date": max(event_dates) if event_dates else None,
            "window_start_date": stored.get("window_start_date"),
            "window_end_date": stored.get("window_end_date"),
        },
        "freshness": {
            "is_stale": stale,
            "reason": reason or ("fresh" if generated_at is not None else "source_timestamp_unavailable"),
            "age_seconds": age_seconds,
            "stale_after_seconds": _STALE_AFTER_SECONDS,
            "evaluated_at": evaluated_at.isoformat(),
        },
        "events": events,
        "source_refs": _public_source_refs(stored.get("source_refs") or []),
        "page_layer": "ADS",
    }
    return sanitize_page_payload(payload)


def _project_event(item: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    event_time = None if item.get("time_precision") == "day" else _parse_time(item.get("event_time"))
    event_date = item.get("event_date") or item.get("start_date")
    event_date = str(event_date)[:10] if event_date else None
    actual = item.get("actual")
    release_state = item.get("release_state")
    if release_state not in {"upcoming", "released", "pending"}:
        # Only an explicit actual value proves release.  A past scheduled day
        # with no actual remains pending because the source did not publish a
        # clock or result in this typed calendar.
        release_state = "released" if actual is not None else (
            "pending" if event_date and event_date < now.date().isoformat() else "upcoming"
        )
    refs = _public_source_refs(item.get("source_refs") or [])
    impact_level, is_high_impact = _calendar_impact(item)
    return {
        "event_id": item.get("event_id") or item.get("id"),
        "event_type": item.get("event_type"),
        "title": item.get("title") or item.get("event_name") or item.get("what_happened"),
        # Date-only schedule data must not be rendered as midnight UTC.
        "pub_time": event_time.isoformat() if event_time is not None else None,
        "star": item.get("star"),
        "importance": item.get("importance"),
        "actual": actual,
        "consensus": item.get("consensus") if "consensus" in item else item.get("expected"),
        "expected": item.get("expected") if "expected" in item else item.get("consensus"),
        "previous": item.get("previous"),
        "affect_txt": item.get("affect_txt"),
        "impact_summary": item.get("impact_summary") or item.get("expected_impact_path") or item.get("affect_txt"),
        "release_state": release_state,
        "event_date": event_date,
        "start_date": item.get("start_date"),
        "end_date": item.get("end_date"),
        "date_text": item.get("date_text"),
        "is_sep": item.get("is_sep"),
        "event_status": item.get("event_status"),
        "verification_status": item.get("verification_status"),
        "time_precision": item.get("time_precision") or ("datetime" if event_time is not None else "day"),
        "time_status": (item.get("time_status") or "available") if event_time is not None else "unavailable",
        "event_time": event_time.isoformat() if event_time is not None else None,
        "timezone": item.get("timezone") if event_time is not None else None,
        "impact_level": impact_level,
        "is_high_impact": is_high_impact,
        "source_refs": refs,
    }


def _calendar_impact(item: dict[str, Any]) -> tuple[str, bool | None]:
    star = item.get("star")
    raw_importance = item.get("importance")
    importance = str(raw_importance or "").strip().lower()
    fallback_level = importance if importance in {"high", "medium", "low"} else "low"
    if star is None or isinstance(star, bool):
        return fallback_level, None
    try:
        stars = int(star)
    except (TypeError, ValueError):
        return fallback_level, raw_importance == "high" if raw_importance is not None else None
    return ("high" if stars >= 4 else "medium" if stars == 3 else "low"), stars >= 4


def _public_source_refs(refs: Any) -> list[dict[str, Any]]:
    if not isinstance(refs, (list, tuple)):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in refs:
        if not isinstance(raw, dict):
            continue
        item = {
            key: raw.get(key)
            for key in (
                "source_ref", "source", "source_key", "source_type", "feed_key",
                "source_url", "reference", "retrieved_at", "status",
            )
            if raw.get(key) is not None
        }
        key = repr(sorted(item.items()))
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _event_sort_key(item: dict[str, Any]) -> tuple[int, str, str]:
    return (
        0 if item.get("release_state") == "upcoming" else 1 if item.get("release_state") == "pending" else 2,
        str(item.get("event_date") or ""),
        str(item.get("event_id") or ""),
    )


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _aware(value: datetime) -> datetime:
    if isinstance(value, datetime) and (value.tzinfo is None or value.utcoffset() is None):
        return value.replace(tzinfo=UTC)
    parsed = _parse_time(value)
    if parsed is None:
        return datetime.now(UTC)
    return parsed


def _unavailable(now: datetime, *, reason: str) -> dict[str, Any]:
    return {
        "generated_at": None,
        "status": "unavailable",
        "reason": reason,
        "stats": {
            "total": 0,
            "upcoming": 0,
            "released": 0,
            "pending": 0,
            "high_impact": 0,
            "earliest_event_date": None,
            "latest_event_date": None,
            "window_start_date": None,
            "window_end_date": None,
        },
        "freshness": {
            "is_stale": False,
            "reason": reason,
            "age_seconds": None,
            "stale_after_seconds": _STALE_AFTER_SECONDS,
            "evaluated_at": now.isoformat(),
        },
        "events": [],
        "source_refs": [],
        "page_layer": "ADS",
    }
