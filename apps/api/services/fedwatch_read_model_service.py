"""ADS history projection backed only by persisted FedWatch factors."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.services.page_data_boundary import sanitize_page_payload
from database.models.fedwatch import FedWatchRawSnapshot
from database.queries.fedwatch_results import (
    get_fedwatch_result_history,
    get_latest_fedwatch_result,
)


def get_latest_fedwatch_factor_view(
    db: Session,
    *,
    as_of: str,
    allowed_staleness_seconds: int,
) -> dict[str, Any]:
    cutoff = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    # Typed results are the only authoritative read source.  The legacy
    # FedWatchFactor JSON row remains compatibility history and is deliberately
    # not used as an unverified fallback.
    factor = get_latest_fedwatch_result(db, as_of=as_of)
    if factor is None:
        return _missing_view(as_of, allowed_staleness_seconds)

    factor = deepcopy(factor)
    health = dict(factor.get("health") or {})
    source_as_of = _parse_time(health.get("source_as_of")) or _parse_time(factor.get("as_of"))
    if source_as_of is not None and source_as_of.tzinfo is None:
        source_as_of = source_as_of.replace(tzinfo=UTC)
    age_seconds = int((cutoff - source_as_of).total_seconds()) if source_as_of is not None else None
    evaluated_at = _parse_time(health.get("evaluated_at"))
    original_age = health.get("age_seconds")
    if evaluated_at is not None and isinstance(original_age, (int, float)) and not isinstance(original_age, bool):
        oldest_age = int(original_age + (cutoff - evaluated_at).total_seconds())
        age_seconds = max(age_seconds, oldest_age) if age_seconds is not None else oldest_age
    stale = age_seconds is None or age_seconds < 0 or age_seconds > allowed_staleness_seconds
    original_status = str(health.get("status") or "unknown")
    actionable = not stale and original_status == "fresh" and health.get("actionable") is True
    health.update(
        {
            "snapshot_id": factor.get("snapshot_id"),
            "evaluated_at": as_of,
            "age_seconds": age_seconds,
            "freshness_seconds": age_seconds,
            "allowed_staleness_seconds": allowed_staleness_seconds,
            "status": "stale" if stale else original_status,
            "reason": "factor_stale" if stale else health.get("reason"),
            "actionable": actionable,
        }
    )
    # ADS operational metadata is selected explicitly; no ODS values or bodies
    # enter the page read model. A failed newer attempt must still block action.
    attempt = db.execute(
        select(FedWatchRawSnapshot.snapshot_id, FedWatchRawSnapshot.collected_at,
               FedWatchRawSnapshot.parse_status, FedWatchRawSnapshot.reason)
        .where(FedWatchRawSnapshot.collected_at <= cutoff)
        .order_by(FedWatchRawSnapshot.collected_at.desc()).limit(1)
    ).mappings().first()
    observed_at = _parse_time(health.get("collected_at")) or source_as_of
    attempt_at = _parse_time(attempt["collected_at"]) if attempt else None
    if attempt and attempt["parse_status"] != "ok" and attempt_at and observed_at and attempt_at >= observed_at:
        health.update(status="stale", actionable=False, reason="latest_collection_failed_cached_snapshot")
    elif attempt and attempt["snapshot_id"] != factor.get("snapshot_id") and attempt_at and observed_at and attempt_at >= observed_at:
        health.update(status="stale", actionable=False, reason="latest_collection_not_materialized")
    factor["health"] = health
    if not health["actionable"]:
        factor["status"] = "degraded"
        repricing = dict(factor.get("repricing") or {})
        repricing.update(
            {
                "status": "unavailable",
                "direction": None,
                "strength": None,
                "score": None,
                "reason": "fedwatch_" + health["status"],
            }
        )
        factor["repricing"] = repricing

    path = factor.get("market_implied_path") if isinstance(factor.get("market_implied_path"), dict) else {}
    meetings = list(path.get("meetings") or [])
    complete = bool(path.get("next_meeting") and path.get("year_end") and meetings and all(
        all(window in meeting.get("comparisons", {}) for window in ("1d", "1w", "1m")) for meeting in meetings
    ))
    return sanitize_page_payload(
        {
            "schema_version": "fedwatch_page_view.v1",
            "as_of": source_as_of.isoformat() if source_as_of else None,
            "evaluated_at": as_of,
            "snapshot_id": factor.get("snapshot_id"),
            "source_health": health,
            "factor": factor,
            "source_refs": list(factor.get("source_refs") or []),
            "quality_summary": health.get("quality_summary"),
            "official_policy": factor.get("official_policy"),
            "next_meeting": path.get("next_meeting"),
            "year_end": path.get("year_end"),
            "repricing": factor.get("repricing"),
            "latest_attempt": dict(attempt) if attempt else None,
            "coverage_status": "complete" if complete else "partial",
            "status": "available" if health["actionable"] and complete and factor.get("status") == "available" else "degraded",
            "page_layer": "ADS",
        }
    )


_COMPACT_MEETING_FIELDS = (
    "meeting_date",
    "source_as_of",
    "expected_rate_pct",
    "implied_target_midpoint_expected_rate",
    "expected_change_bp",
    "equivalent_cumulative_25bp",
    "expected_cuts_25bp",
    "expected_hikes_25bp",
    "prob_below_current_target",
    "prob_at_current_target",
    "prob_above_current_target",
    "cut_probability",
    "hold_probability",
    "hike_probability",
)


def _compact_meeting(meeting: Any) -> dict[str, Any] | None:
    if not isinstance(meeting, dict):
        return None
    return {field: meeting.get(field) for field in _COMPACT_MEETING_FIELDS if field in meeting}


def _compact_official_policy(policy: Any) -> dict[str, Any] | None:
    if not isinstance(policy, dict):
        return None
    fields = ("status", "reason", "lower", "upper", "midpoint", "rate_unit", "effective_at")
    return {field: policy.get(field) for field in fields if field in policy}


def _compact_repricing(repricing: Any) -> dict[str, Any] | None:
    if not isinstance(repricing, dict):
        return None
    fields = (
        "status",
        "reason",
        "direction",
        "strength",
        "delta_1d_bp",
        "delta_1w_bp",
        "delta_1m_bp",
        "path_pattern",
        "meeting_focus",
    )
    return {field: repricing.get(field) for field in fields if field in repricing}


def _compact_history_item(item: dict[str, Any], *, meeting_date: str | None) -> dict[str, Any]:
    meetings = item.get("meetings") if isinstance(item.get("meetings"), list) else []
    target_meeting = None
    if meeting_date:
        target_meeting = next(
            (
                _compact_meeting(candidate)
                for candidate in meetings
                if isinstance(candidate, dict) and str(candidate.get("meeting_date") or "") == meeting_date
            ),
            None,
        )
    projected: dict[str, Any] = {
        "snapshot_id": item.get("snapshot_id"),
        "as_of": item.get("as_of"),
        "source_as_of": item.get("source_as_of"),
        "status": item.get("status"),
        "meeting_count": len(meetings),
        "official_policy": _compact_official_policy(item.get("official_policy")),
        "next_meeting": _compact_meeting(item.get("next_meeting")),
        "year_end": _compact_meeting(item.get("year_end")),
        "repricing": _compact_repricing(item.get("repricing")),
        "result_id": item.get("result_id"),
        "schema_version": item.get("schema_version"),
        "rule_version": item.get("rule_version"),
    }
    if meeting_date:
        projected["target_meeting"] = target_meeting
    return projected


def get_fedwatch_factor_history(
    db: Session,
    *,
    meeting_date: str | None,
    limit: int,
    as_of: str,
    view: Literal["full", "compact"] = "full",
) -> dict[str, Any]:
    payload = get_fedwatch_result_history(
        db,
        meeting_date=meeting_date,
        limit=limit,
        as_of=as_of,
    )
    payload["as_of"] = as_of
    if view == "compact":
        payload["items"] = [
            _compact_history_item(item, meeting_date=meeting_date)
            for item in payload.get("items") or []
            if isinstance(item, dict)
        ]
        payload["count"] = len(payload["items"])
    return sanitize_page_payload(payload)


def _factor_has_meeting(factor: dict[str, Any], meeting_date: str) -> bool:
    path = factor.get("market_implied_path") if isinstance(factor.get("market_implied_path"), dict) else {}
    return any(
        isinstance(item, dict) and str(item.get("meeting_date") or item.get("date") or "") == meeting_date
        for item in path.get("meetings") or []
    )


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _missing_view(as_of: str, allowed_staleness_seconds: int) -> dict[str, Any]:
    health = {
        "status": "missing",
        "reason": "dws_factor_unavailable",
        "actionable": False,
        "evaluated_at": as_of,
        "allowed_staleness_seconds": allowed_staleness_seconds,
        "quality_summary": None,
    }
    return sanitize_page_payload(
        {
            "schema_version": "fedwatch_page_view.v1",
            "as_of": None,
            "evaluated_at": as_of,
            "snapshot_id": None,
            "source_health": health,
            "factor": {"status": "unavailable", "health": health, "market_implied_path": {}, "repricing": None},
            "source_refs": [],
            "quality_summary": None,
            "official_policy": None,
            "next_meeting": None,
            "year_end": None,
            "repricing": None,
            "latest_attempt": None,
            "coverage_status": "partial",
            "status": "unavailable",
            "reason": "dws_factor_unavailable",
            "page_layer": "ADS",
        }
    )
