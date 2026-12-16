"""Caller-owned persistence and database-only reads for typed technical results.

This repository deliberately does not select candles, read artifacts, or run
technical calculations from a GET path.  The worker supplies an already-built
named-column result and exact ``CandleFact`` bindings; this module validates
the immutable identity and stores/reads it without committing the caller's
transaction.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.technical_results import (
    TechnicalPublication,
    TechnicalResult,
    TechnicalResultInput,
    TechnicalResultLevel,
)


TECHNICAL_PUBLICATION_CHANNELS = frozenset({"market", "research"})
TECHNICAL_PUBLICATION_STATUSES = frozenset({"pending", "ready", "failed", "unavailable"})
TECHNICAL_RESULT_STATUSES = frozenset({"ready", "failed", "unavailable"})
TECHNICAL_NUMERIC_FIELDS = (
    "reference_price", "open", "high", "low", "close", "previous_close",
    "daily_change", "daily_range", "ma20", "ma50", "rsi14", "atr14",
)


class TechnicalResultConflict(ValueError):
    """The immutable result identity already has different content/lineage."""


class TechnicalResultShapeError(ValueError):
    """The producer supplied an invalid typed result or binding."""


class TechnicalPublicationConflict(ValueError):
    """A publication event cannot be made internally consistent."""


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TechnicalResultShapeError(f"{field} must be a non-empty string")
    return value.strip()


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return _required_text(value, field)


def _aware(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise TechnicalResultShapeError(f"{field} must be an ISO timestamp") from exc
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise TechnicalResultShapeError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)


def _optional_aware(value: Any, field: str) -> datetime | None:
    return None if value is None else _aware(value, field)


def _calendar_date(value: Any, field: str) -> date:
    if isinstance(value, datetime):
        raise TechnicalResultShapeError(f"{field} must be a calendar date")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise TechnicalResultShapeError(f"{field} must be YYYY-MM-DD") from exc
    raise TechnicalResultShapeError(f"{field} must be a calendar date")


def _finite_decimal(value: Any, field: str, *, nullable: bool = True) -> Decimal | None:
    if value is None:
        if nullable:
            return None
        raise TechnicalResultShapeError(f"{field} is required")
    if isinstance(value, bool):
        raise TechnicalResultShapeError(f"{field} must be finite")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise TechnicalResultShapeError(f"{field} must be finite") from exc
    if not number.is_finite():
        raise TechnicalResultShapeError(f"{field} must be finite")
    return number


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value.normalize())
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TechnicalResultShapeError("hash payload contains a non-finite number")
        return str(Decimal(str(value)).normalize())
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, datetime):
        return _aware(value, "timestamp").isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _hash_payload(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(_plain(value), sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TechnicalResultShapeError(f"{field} must be an object")
    return dict(value)


def _input_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ordinal": int(row["ordinal"]),
        "role": row["role"],
        "warehouse_fact_id": int(row["warehouse_fact_id"]),
        "batch_id": row.get("batch_id"),
        "source_record_id": row["source_record_id"],
        "version_sha256": row["version_sha256"],
        "asset": row["asset"],
        "source_key": row["source_key"],
        "timeframe": row["timeframe"],
        "open_time": row["open_time"],
        "closed_at": row["closed_at"],
        "available_at": row["available_at"],
        "open": row["open"],
        "high": row["high"],
        "low": row["low"],
        "close": row["close"],
        "source_url": row.get("source_url"),
        "source_reference": row.get("source_reference"),
        "raw_path": row.get("raw_path"),
        "source_status": row["source_status"],
        "instrument_type": row["instrument_type"],
    }


def _normalize_inputs(inputs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not inputs:
        raise TechnicalResultShapeError("exact CandleFact input bindings are required")
    normalized: list[dict[str, Any]] = []
    seen_facts: set[int] = set()
    for index, raw in enumerate(inputs):
        row = _mapping(raw, f"inputs[{index}]")
        try:
            ordinal = int(row["ordinal"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TechnicalResultShapeError(f"inputs[{index}].ordinal must be an integer") from exc
        if ordinal < 0:
            raise TechnicalResultShapeError("input ordinal must be non-negative")
        try:
            fact_id = int(row["warehouse_fact_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TechnicalResultShapeError(f"inputs[{index}].warehouse_fact_id is required") from exc
        if fact_id in seen_facts:
            raise TechnicalResultShapeError("a CandleFact cannot be bound twice")
        seen_facts.add(fact_id)
        open_time = _aware(row.get("open_time"), f"inputs[{index}].open_time")
        closed_at = _aware(row.get("closed_at"), f"inputs[{index}].closed_at")
        available_at = _aware(row.get("available_at"), f"inputs[{index}].available_at")
        values = {
            "open": _finite_decimal(row.get("open"), f"inputs[{index}].open", nullable=False),
            "high": _finite_decimal(row.get("high"), f"inputs[{index}].high", nullable=False),
            "low": _finite_decimal(row.get("low"), f"inputs[{index}].low", nullable=False),
            "close": _finite_decimal(row.get("close"), f"inputs[{index}].close", nullable=False),
        }
        if values["low"] > values["high"] or not values["low"] <= values["open"] <= values["high"] or not values["low"] <= values["close"] <= values["high"]:
            raise TechnicalResultShapeError(f"inputs[{index}] has invalid OHLC bounds")
        source_status = _required_text(row.get("source_status"), f"inputs[{index}].source_status")
        if source_status not in {"accepted", "observe", "blocked", "unknown"}:
            raise TechnicalResultShapeError(f"inputs[{index}].source_status is invalid")
        version_sha256 = _required_text(row.get("version_sha256"), f"inputs[{index}].version_sha256")
        if len(version_sha256) != 64:
            raise TechnicalResultShapeError(f"inputs[{index}].version_sha256 must be a 64-character hash")
        normalized.append({
            "ordinal": ordinal,
            "role": _required_text(row.get("role"), f"inputs[{index}].role"),
            "warehouse_fact_id": fact_id,
            "batch_id": row.get("batch_id"),
            "source_record_id": _required_text(row.get("source_record_id"), f"inputs[{index}].source_record_id"),
            "version_sha256": version_sha256,
            "asset": _required_text(row.get("asset"), f"inputs[{index}].asset"),
            "source_key": _required_text(row.get("source_key"), f"inputs[{index}].source_key"),
            "timeframe": _required_text(row.get("timeframe"), f"inputs[{index}].timeframe"),
            "open_time": open_time,
            "closed_at": closed_at,
            "available_at": available_at,
            **values,
            "source_url": _optional_text(row.get("source_url"), f"inputs[{index}].source_url"),
            "source_reference": _optional_text(row.get("source_reference"), f"inputs[{index}].source_reference"),
            "raw_path": _optional_text(row.get("raw_path"), f"inputs[{index}].raw_path"),
            "source_status": source_status,
            "instrument_type": _required_text(row.get("instrument_type"), f"inputs[{index}].instrument_type"),
        })
    normalized.sort(key=lambda row: (row["open_time"], row["ordinal"], row["warehouse_fact_id"]))
    if any(row["role"] not in {"current", "history"} for row in normalized):
        raise TechnicalResultShapeError("technical input role must be current or history")
    if sum(row["role"] == "current" for row in normalized) != 1 or normalized[-1]["role"] != "current":
        raise TechnicalResultShapeError("the latest exact candle must be the only current input")
    for ordinal, row in enumerate(normalized):
        if row["ordinal"] != ordinal:
            raise TechnicalResultShapeError("input ordinals must be contiguous and chronological")
    return normalized


def _output_values(output: Mapping[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for field in TECHNICAL_NUMERIC_FIELDS:
        normalized[field] = _finite_decimal(output.get(field), f"output.{field}")
    normalized.update({
        "trend": _required_text(output.get("trend", "neutral"), "output.trend"),
        "volatility": _required_text(output.get("volatility", "normal"), "output.volatility"),
        "indicator_method": _required_text(output.get("indicator_method"), "output.indicator_method"),
        "rsi14_note": str(output.get("rsi14_note") or ""),
        "atr14_note": str(output.get("atr14_note") or ""),
        "structure_status": _required_text(output.get("structure_status", "unavailable"), "output.structure_status"),
        "structure_as_of": _calendar_date(output["structure_as_of"], "output.structure_as_of") if output.get("structure_as_of") else None,
        "structure_previous_date": _calendar_date(output["structure_previous_date"], "output.structure_previous_date") if output.get("structure_previous_date") else None,
        "history_sessions": int(output["history_sessions"]) if output.get("history_sessions") is not None else None,
    })
    if normalized["history_sessions"] is not None and normalized["history_sessions"] < 1:
        raise TechnicalResultShapeError("output.history_sessions must be positive")
    return normalized


def _normalize_levels(levels: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(levels):
        row = _mapping(raw, f"levels[{index}]")
        normalized.append({
            "ordinal": index,
            "price": _finite_decimal(row.get("price"), f"levels[{index}].price", nullable=False),
            "kind": _required_text(row.get("kind"), f"levels[{index}].kind"),
            "status": _required_text(row.get("status"), f"levels[{index}].status"),
            "level_date": _calendar_date(row.get("date", row.get("level_date")), f"levels[{index}].date"),
            "evaluation_date": _calendar_date(row.get("evaluation_date", row.get("date")), f"levels[{index}].evaluation_date"),
            "window_start": _calendar_date(row["window_start"], f"levels[{index}].window_start") if row.get("window_start") else None,
            "window_end": _calendar_date(row["window_end"], f"levels[{index}].window_end") if row.get("window_end") else None,
            "basis": _required_text(row.get("basis", "observed_daily_bar"), f"levels[{index}].basis"),
            "formal_state_line": bool(row.get("formal_state_line", False)),
        })
    return normalized


def _result_identity(header: Mapping[str, Any], input_set_hash: str) -> str:
    return _hash_payload({
        "asset": header["asset"],
        "timeframe": header["timeframe"],
        "source_key": header["source_key"],
        "instrument_type": header["instrument_type"],
        "trade_date": header["trade_date"],
        "observation_time": header["observation_time"],
        "analysis_cutoff": header["analysis_cutoff"],
        "research_snapshot_id": header.get("research_snapshot_id"),
        "research_report_id": header.get("research_report_id"),
        "schema_version": header["schema_version"],
        "rule_version": header["rule_version"],
        "input_set_hash": input_set_hash,
    })


def _result_content(output: Mapping[str, Any], levels: Sequence[Mapping[str, Any]]) -> str:
    canonical_levels = []
    for row in levels:
        item = dict(row)
        if "level_date" not in item and "date" in item:
            item["level_date"] = item.pop("date")
        canonical_levels.append(item)
    return _hash_payload({"values": dict(output), "levels": canonical_levels})


def persist_technical_result(
    session: Session,
    *,
    header: Mapping[str, Any],
    output: Mapping[str, Any],
    inputs: Sequence[Mapping[str, Any]],
    levels: Sequence[Mapping[str, Any]] = (),
) -> TechnicalResult:
    """Validate and stage one immutable typed result without committing."""

    header = _mapping(header, "header")
    normalized_inputs = _normalize_inputs(inputs)
    normalized_output = _output_values(output)
    normalized_levels = _normalize_levels(levels)
    asset = _required_text(header.get("asset"), "header.asset")
    timeframe = _required_text(header.get("timeframe"), "header.timeframe")
    if timeframe.lower() != "1d":
        raise TechnicalResultShapeError("technical result currently supports the daily 1d timeframe")
    timeframe = timeframe.lower()
    source_key = _required_text(header.get("source_key"), "header.source_key")
    instrument_type = _required_text(header.get("instrument_type"), "header.instrument_type")
    trade_date = _calendar_date(header.get("trade_date"), "header.trade_date")
    observation_time = _aware(header.get("observation_time"), "header.observation_time")
    analysis_cutoff = _aware(header.get("analysis_cutoff"), "header.analysis_cutoff")
    research_snapshot_id = _optional_text(header.get("research_snapshot_id"), "header.research_snapshot_id")
    research_report_id = _optional_text(header.get("research_report_id"), "header.research_report_id")
    schema_version = _required_text(header.get("schema_version"), "header.schema_version")
    rule_version = _required_text(header.get("rule_version"), "header.rule_version")
    status = _required_text(header.get("status", "ready"), "header.status")
    if status not in TECHNICAL_RESULT_STATUSES:
        raise TechnicalResultShapeError("header.status is invalid")
    quality_status = _required_text(header.get("quality_status", "unknown"), "header.quality_status")
    if quality_status not in {"pass", "fail", "unknown"}:
        raise TechnicalResultShapeError("header.quality_status is invalid")
    source_status = _required_text(header.get("source_status", "unknown"), "header.source_status")
    if source_status not in {"accepted", "observe", "blocked", "unknown"}:
        raise TechnicalResultShapeError("header.source_status is invalid")
    input_identity_status = _required_text(header.get("input_identity_status", "proven"), "header.input_identity_status")
    if input_identity_status not in {"proven", "unproven"}:
        raise TechnicalResultShapeError("header.input_identity_status is invalid")
    if any(row["asset"] != asset or row["timeframe"] != timeframe or row["source_key"] != source_key for row in normalized_inputs):
        raise TechnicalResultShapeError("all technical inputs must share asset/source/timeframe identity")
    if normalized_inputs[-1]["open_time"] != observation_time:
        raise TechnicalResultShapeError("observation_time must identify the latest bound candle")
    if normalized_inputs[-1]["open_time"].date() > trade_date or trade_date > analysis_cutoff.date():
        raise TechnicalResultShapeError("trade_date must contain the latest bound observation and be within cutoff")
    if any(row["closed_at"] > analysis_cutoff or row["available_at"] > analysis_cutoff for row in normalized_inputs):
        raise TechnicalResultShapeError("technical inputs are not closed and available at analysis_cutoff")
    input_set_hash = _hash_payload([_input_payload(row) for row in normalized_inputs])
    content_hash = _result_content(normalized_output, normalized_levels)
    identity_hash = _result_identity(
        {
            "asset": asset,
            "timeframe": timeframe,
            "source_key": source_key,
            "instrument_type": instrument_type,
            "trade_date": trade_date,
            "observation_time": observation_time,
            "analysis_cutoff": analysis_cutoff,
            "research_snapshot_id": research_snapshot_id,
            "research_report_id": research_report_id,
            "schema_version": schema_version,
            "rule_version": rule_version,
        },
        input_set_hash,
    )
    for key, expected in (("input_set_hash", input_set_hash), ("identity_hash", identity_hash), ("content_hash", content_hash)):
        supplied = header.get(key)
        if supplied is not None and supplied != expected:
            raise TechnicalResultConflict(f"header.{key} does not match canonical typed payload")
    input_known_at = max(row["available_at"] for row in normalized_inputs)
    computed_at = _aware(header.get("computed_at"), "header.computed_at")
    persisted_at = _aware(header.get("persisted_at", computed_at), "header.persisted_at")
    publishable = bool(header.get("publishable", False))
    if publishable and not (status == "ready" and quality_status == "pass" and input_identity_status == "proven"):
        raise TechnicalResultShapeError("publishable technical results require proven pass inputs")

    existing = session.scalar(select(TechnicalResult).where(TechnicalResult.identity_hash == identity_hash))
    if existing is not None:
        if existing.content_hash != content_hash or existing.input_set_hash != input_set_hash:
            raise TechnicalResultConflict("technical result identity already exists with different content")
        return existing

    record = TechnicalResult(
        result_id=_required_text(header.get("result_id", str(uuid4())), "header.result_id"),
        asset=asset,
        timeframe=timeframe,
        source_key=source_key,
        instrument_type=instrument_type,
        trade_date=trade_date,
        observation_time=observation_time,
        analysis_cutoff=analysis_cutoff,
        research_snapshot_id=research_snapshot_id,
        research_report_id=research_report_id,
        schema_version=schema_version,
        rule_version=rule_version,
        input_set_hash=input_set_hash,
        identity_hash=identity_hash,
        content_hash=content_hash,
        status=status,
        quality_status=quality_status,
        quality_reason=_optional_text(header.get("quality_reason"), "header.quality_reason"),
        source_status=source_status,
        source_reason=_optional_text(header.get("source_reason"), "header.source_reason"),
        input_identity_status=input_identity_status,
        publishable=publishable,
        input_known_at=input_known_at,
        computed_at=computed_at,
        persisted_at=persisted_at,
        **normalized_output,
    )
    session.add(record)
    session.flush()
    for row in normalized_inputs:
        session.add(TechnicalResultInput(result_id=record.result_id, **row))
    for row in normalized_levels:
        session.add(TechnicalResultLevel(result_id=record.result_id, id=str(uuid4()), **row))
    session.flush()
    return record


def save_technical_result(session: Session, **kwargs: Any) -> TechnicalResult:
    """Compatibility alias for the producer-facing persistence verb."""

    return persist_technical_result(session, **kwargs)


def _json_decimal(value: Decimal | float | None) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _input_json(row: TechnicalResultInput) -> dict[str, Any]:
    return {
        "id": row.id,
        "ordinal": row.ordinal,
        "role": row.role,
        "warehouse_fact_id": row.warehouse_fact_id,
        "batch_id": row.batch_id,
        "source_record_id": row.source_record_id,
        "version_sha256": row.version_sha256,
        "asset": row.asset,
        "source_key": row.source_key,
        "timeframe": row.timeframe,
        "open_time": _aware(row.open_time, "input.open_time").isoformat(),
        "closed_at": _aware(row.closed_at, "input.closed_at").isoformat(),
        "available_at": _aware(row.available_at, "input.available_at").isoformat(),
        "open": _json_decimal(row.open),
        "high": _json_decimal(row.high),
        "low": _json_decimal(row.low),
        "close": _json_decimal(row.close),
        "source_url": row.source_url,
        "source_reference": row.source_reference,
        "raw_path": row.raw_path,
        "source_status": row.source_status,
        "instrument_type": row.instrument_type,
    }


def _level_json(row: TechnicalResultLevel) -> dict[str, Any]:
    return {
        "ordinal": row.ordinal,
        "price": _json_decimal(row.price),
        "kind": row.kind,
        "status": row.status,
        "date": row.level_date.isoformat(),
        "evaluation_date": row.evaluation_date.isoformat(),
        "window_start": row.window_start.isoformat() if row.window_start else None,
        "window_end": row.window_end.isoformat() if row.window_end else None,
        "basis": row.basis,
        "formal_state_line": row.formal_state_line,
    }


def load_technical_result(session: Session, result_id: str) -> dict[str, Any] | None:
    """Load one exact result; this never falls back to latest or files."""

    record = session.get(TechnicalResult, result_id)
    if record is None:
        return None
    inputs = list(session.scalars(select(TechnicalResultInput).where(
        TechnicalResultInput.result_id == result_id
    ).order_by(TechnicalResultInput.ordinal)))
    levels = list(session.scalars(select(TechnicalResultLevel).where(
        TechnicalResultLevel.result_id == result_id
    ).order_by(TechnicalResultLevel.ordinal)))
    input_rows = [_input_json(row) for row in inputs]
    level_rows = [_level_json(row) for row in levels]
    input_hash = _hash_payload([_input_payload(row) for row in input_rows])
    output = {field: _json_decimal(getattr(record, field)) for field in TECHNICAL_NUMERIC_FIELDS}
    output.update({
        "trend": record.trend,
        "volatility": record.volatility,
        "indicator_method": record.indicator_method,
        "rsi14_note": record.rsi14_note,
        "atr14_note": record.atr14_note,
        "structure_status": record.structure_status,
        "structure_as_of": record.structure_as_of.isoformat() if record.structure_as_of else None,
        "structure_previous_date": record.structure_previous_date.isoformat() if record.structure_previous_date else None,
        "history_sessions": record.history_sessions,
        "levels": level_rows,
    })
    content_hash = _result_content({key: value for key, value in output.items() if key != "levels"}, level_rows)
    identity_hash = _result_identity(
        {
            "asset": record.asset,
            "timeframe": record.timeframe,
            "source_key": record.source_key,
            "instrument_type": record.instrument_type,
            "trade_date": record.trade_date,
            "observation_time": record.observation_time,
            "analysis_cutoff": record.analysis_cutoff,
            "research_snapshot_id": record.research_snapshot_id,
            "research_report_id": record.research_report_id,
            "schema_version": record.schema_version,
            "rule_version": record.rule_version,
        },
        record.input_set_hash,
    )
    if input_hash != record.input_set_hash or content_hash != record.content_hash or identity_hash != record.identity_hash:
        raise TechnicalResultConflict("stored technical result hash mismatch")
    return {
        "result_id": record.result_id,
        "asset": record.asset,
        "timeframe": record.timeframe,
        "trade_date": record.trade_date.isoformat(),
        "observation_time": _aware(record.observation_time, "result.observation_time").isoformat(),
        "analysis_cutoff": _aware(record.analysis_cutoff, "result.analysis_cutoff").isoformat(),
        "research_snapshot_id": record.research_snapshot_id,
        "research_report_id": record.research_report_id,
        "status": record.status,
        "quality_status": record.quality_status,
        "quality_reason": record.quality_reason,
        "source_status": record.source_status,
        "source_reason": record.source_reason,
        "input_identity_status": record.input_identity_status,
        "publishable": bool(record.publishable),
        "source": {
            "source_key": record.source_key,
            "instrument_type": record.instrument_type,
        },
        "data_version": {
            "schema_version": record.schema_version,
            "rule_version": record.rule_version,
            "input_set_hash": record.input_set_hash,
            "content_hash": record.content_hash,
        },
        "input_known_at": _aware(record.input_known_at, "result.input_known_at").isoformat(),
        "computed_at": _aware(record.computed_at, "result.computed_at").isoformat(),
        "persisted_at": _aware(record.persisted_at, "result.persisted_at").isoformat(),
        "technical": output,
        "inputs": input_rows,
    }


def read_technical_result(session: Session, result_id: str) -> dict[str, Any] | None:
    return load_technical_result(session, result_id)


def persist_technical_publication(
    session: Session,
    *,
    channel: str,
    asset: str,
    timeframe: str,
    trade_date: date,
    run_id: str,
    requested_at: datetime,
    analysis_cutoff: datetime,
    status: str,
    result_id: str | None = None,
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
    reason: str | None = None,
) -> TechnicalPublication:
    """Append one publication event without committing the caller transaction."""

    if channel not in TECHNICAL_PUBLICATION_CHANNELS:
        raise TechnicalPublicationConflict("invalid technical publication channel")
    if status not in TECHNICAL_PUBLICATION_STATUSES:
        raise TechnicalPublicationConflict("invalid technical publication status")
    if not isinstance(trade_date, date) or isinstance(trade_date, datetime):
        raise TechnicalPublicationConflict("trade_date must be a date")
    normalized_result_id = _optional_text(result_id, "result_id")
    if status == "ready":
        if normalized_result_id is None:
            raise TechnicalPublicationConflict("ready technical publication requires result_id")
        result = session.get(TechnicalResult, normalized_result_id)
        if result is None:
            raise TechnicalPublicationConflict("technical result is missing")
        if (
            result.asset != asset or result.timeframe != timeframe or result.trade_date != trade_date
            or result.status != "ready"
        ):
            raise TechnicalPublicationConflict("technical publication identity or eligibility mismatch")
        if channel == "research" and not result.publishable:
            raise TechnicalPublicationConflict("research technical publication requires publishable result")
        if channel == "research" and (
            result.research_snapshot_id != _optional_text(research_snapshot_id, "research_snapshot_id")
            or result.research_report_id != _optional_text(research_report_id, "research_report_id")
        ):
            raise TechnicalPublicationConflict("technical research parent identity mismatch")
        if _aware(analysis_cutoff, "analysis_cutoff") != _aware(result.analysis_cutoff, "result.analysis_cutoff"):
            raise TechnicalPublicationConflict("technical publication cutoff mismatch")
    if channel == "research" and not _optional_text(research_snapshot_id, "research_snapshot_id"):
        raise TechnicalPublicationConflict("research technical publication requires exact parent snapshot")
    if status in {"failed", "unavailable"} and not _optional_text(reason, "reason"):
        raise TechnicalPublicationConflict("failed/unavailable publication requires reason")
    event = TechnicalPublication(
        id=str(uuid4()),
        channel=channel,
        asset=_required_text(asset, "asset"),
        timeframe=_required_text(timeframe, "timeframe"),
        trade_date=trade_date,
        run_id=_required_text(run_id, "run_id"),
        requested_at=_aware(requested_at, "requested_at"),
        analysis_cutoff=_aware(analysis_cutoff, "analysis_cutoff"),
        status=status,
        result_id=normalized_result_id,
        research_snapshot_id=_optional_text(research_snapshot_id, "research_snapshot_id"),
        research_report_id=_optional_text(research_report_id, "research_report_id"),
        reason=_optional_text(reason, "reason"),
    )
    session.add(event)
    session.flush([event])
    return event


def save_technical_publication(session: Session, **kwargs: Any) -> TechnicalPublication:
    return persist_technical_publication(session, **kwargs)


def read_technical_publication(
    session: Session,
    *,
    channel: str = "market",
    asset: str = "XAUUSD",
    timeframe: str = "1d",
    trade_date: date | None = None,
    run_id: str | None = None,
    research_snapshot_id: str | None = None,
) -> TechnicalPublication | None:
    """Select the newest request before checking status; never fall back old."""

    if channel not in TECHNICAL_PUBLICATION_CHANNELS:
        raise TechnicalPublicationConflict("invalid technical publication channel")
    conditions = [
        TechnicalPublication.channel == channel,
        TechnicalPublication.asset == asset,
        TechnicalPublication.timeframe == timeframe,
    ]
    if trade_date is not None:
        if not isinstance(trade_date, date) or isinstance(trade_date, datetime):
            raise TechnicalPublicationConflict("trade_date must be a date")
        conditions.append(TechnicalPublication.trade_date == trade_date)
    if run_id is not None:
        conditions.append(TechnicalPublication.run_id == run_id)
    if research_snapshot_id is not None:
        if channel != "research":
            raise TechnicalPublicationConflict("research parent requires research channel")
        conditions.append(TechnicalPublication.research_snapshot_id == research_snapshot_id)
    with session.no_autoflush:
        return session.scalar(select(TechnicalPublication).where(*conditions).order_by(
            TechnicalPublication.trade_date.desc(),
            TechnicalPublication.requested_at.desc(),
            TechnicalPublication.event_seq.desc(),
        ))


def read_technical_publication_document(
    session: Session,
    *,
    channel: str = "market",
    asset: str = "XAUUSD",
    timeframe: str = "1d",
    trade_date: date | None = None,
) -> dict[str, Any] | None:
    """Return one stored result plus publication metadata, without calculating."""

    event = read_technical_publication(
        session,
        channel=channel,
        asset=asset,
        timeframe=timeframe,
        trade_date=trade_date,
    )
    if event is None:
        return None
    payload: dict[str, Any] = {
        "publication_id": event.id,
        "publication_seq": event.event_seq,
        "publication_status": event.status,
        "publication_reason": event.reason,
        "channel": event.channel,
        "run_id": event.run_id,
        "trade_date": event.trade_date.isoformat(),
        "analysis_cutoff": _aware(event.analysis_cutoff, "publication.analysis_cutoff").isoformat(),
    }
    if event.status == "ready" and event.result_id:
        result = load_technical_result(session, event.result_id)
        if result is None:
            raise TechnicalPublicationConflict("published technical result is missing")
        payload.update(result)
    return payload


get_technical_result = load_technical_result
get_technical_publication = read_technical_publication
