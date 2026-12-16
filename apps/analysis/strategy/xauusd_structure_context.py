"""Point-in-time snapshot references for one structure event.

Missing tables and rows stay missing. This module does not compute a new
macro, CME or funding value, and it does not grant formal qualification.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session


def capture_context(session: Session, available_at: datetime) -> dict[str, Any]:
    moment = _as_utc(available_at)
    macro = _macro(session, moment)
    cme = _cme(session, moment)
    funding = _funding(session, moment)
    return {
        "macro": macro,
        "cme": cme,
        "funding": funding,
        "model_explanation": {"role": "model_inference", "status": "pending"},
        "formal_qualification": {
            "role": "formal_gate",
            "status": "not_granted",
            "entry_permission": False,
            "note": "结构研究和模型解释都不改变 live_strategy.v1、日结方向、CME 坐标或正式门禁。",
        },
    }


def _macro(session: Session, available_at: datetime) -> dict[str, Any]:
    row, problem = _one(
        session,
        """
        SELECT result_id, status, quality_status, schema_version, analysis_cutoff, persisted_at
        FROM macro_result
        WHERE asset = 'XAUUSD' AND persisted_at <= :available_at
        ORDER BY persisted_at DESC
        LIMIT 1
        """,
        {"available_at": available_at},
    )
    if problem or row is None:
        return _missing("verifiable_snapshot", problem or "no_snapshot_at_or_before_event")
    return {
        "role": "verifiable_snapshot",
        "status": "available",
        "reason": None,
        "snapshot_id": row["result_id"],
        "result_status": row["status"],
        "quality_status": row["quality_status"],
        "schema_version": row["schema_version"],
        "analysis_cutoff": _plain(row["analysis_cutoff"]),
        "persisted_at": _plain(row["persisted_at"]),
    }


def _cme(session: Session, available_at: datetime) -> dict[str, Any]:
    row, problem = _one(
        session,
        """
        SELECT snapshot_id, product_code, trade_date, source_phase, projection_status, available_at, persisted_at
        FROM cme_observation_version
        WHERE product_code = 'OG' AND projection_status = 'available'
          AND available_at <= :available_at AND persisted_at <= :available_at
        ORDER BY available_at DESC
        LIMIT 1
        """,
        {"available_at": available_at},
    )
    if problem or row is None:
        return _missing("verifiable_snapshot", problem or "no_snapshot_at_or_before_event")
    return {
        "role": "verifiable_snapshot",
        "status": "available",
        "reason": None,
        "snapshot_id": row["snapshot_id"],
        "product_code": row["product_code"],
        "trade_date": _plain(row["trade_date"]),
        "source_phase": row["source_phase"],
        "projection_status": row["projection_status"],
        "available_at": _plain(row["available_at"]),
        "persisted_at": _plain(row["persisted_at"]),
    }


def _funding(session: Session, available_at: datetime) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    problems: list[str] = []
    flow, flow_problem = _one(
        session,
        """
        SELECT result_id, flow_kind, status, as_of, persisted_at
        FROM flow_result
        WHERE asset = 'XAUUSD' AND persisted_at <= :available_at
        ORDER BY persisted_at DESC
        LIMIT 1
        """,
        {"available_at": available_at},
    )
    if flow_problem:
        problems.append(flow_problem)
    elif flow is not None:
        items.append({
            "kind": "flow_result",
            "snapshot_id": flow["result_id"],
            "flow_kind": flow["flow_kind"],
            "result_status": flow["status"],
            "as_of": _plain(flow["as_of"]),
            "persisted_at": _plain(flow["persisted_at"]),
        })
    perp, perp_problem = _one(
        session,
        """
        SELECT fact_id, exchange, symbol, event_time, retrieved_at, funding_rate
        FROM gold_perp_funding
        WHERE retrieved_at <= :available_at
        ORDER BY retrieved_at DESC
        LIMIT 1
        """,
        {"available_at": available_at},
    )
    if perp_problem:
        problems.append(perp_problem)
    elif perp is not None:
        items.append({
            "kind": "gold_perp_funding",
            "snapshot_id": perp["fact_id"],
            "exchange": perp["exchange"],
            "symbol": perp["symbol"],
            "event_time": _plain(perp["event_time"]),
            "retrieved_at": _plain(perp["retrieved_at"]),
            "funding_rate": _plain(perp["funding_rate"]),
            "unit": "fraction_per_settlement",
        })
    if items:
        return {"role": "verifiable_snapshot", "status": "available", "reason": None, "items": items}
    both_stores_unavailable = len(problems) == 2 and set(problems) == {"snapshot_store_unavailable"}
    reason = "snapshot_store_unavailable" if both_stores_unavailable else "no_snapshot_at_or_before_event"
    return _missing("verifiable_snapshot", reason)


def _one(session: Session, sql: str, params: dict[str, Any]):
    try:
        with session.begin_nested():
            row = session.execute(text(sql), params).mappings().first()
        return (None if row is None else dict(row)), None
    except SQLAlchemyError:
        return None, "snapshot_store_unavailable"


def _missing(role: str, reason: str) -> dict[str, Any]:
    return {"role": role, "status": "missing", "reason": reason, "snapshot_id": None}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        stamped = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return stamped.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return value
