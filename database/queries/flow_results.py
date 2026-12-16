"""Caller-owned repository for immutable 4C COT/official ETF results."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database.models.flow_results import (
    FlowCOTDiagnostic,
    FlowCOTGroup,
    FlowCOTReport,
    FlowETFObservation,
    FlowResult,
    FlowResultAlias,
    FlowResultAttempt,
    FlowResultInput,
)
from database.models.warehouse import DateDimension, MacroFact, MetricDimension, SourceDimension


class FlowResultConflictError(ValueError):
    """The same semantic result identity was persisted with other content."""


class FlowInputBindingError(ValueError):
    """A producer attempted to persist without exact input provenance."""


def record_flow_attempt(
    session: Session,
    *,
    flow_kind: str,
    semantic_key: str,
    report_type: str | None = None,
    parent_macro_result_id: str | None = None,
    publication_channel: str = "market",
    parent_research_snapshot_id: str | None = None,
    execution_run_id: str | None = None,
    result_id: str | None = None,
    status: str,
    reason: str | None = None,
    attempted_at: datetime | str | None = None,
) -> str:
    """Append one execution outcome; the caller owns commit/rollback."""

    if flow_kind not in {"official_etf", "cot"}:
        raise ValueError("invalid flow_kind")
    if flow_kind == "cot" and report_type not in {"futures_only", "combined"}:
        raise ValueError("cot attempts require an explicit report_type")
    if publication_channel not in {"market", "research"}:
        raise ValueError("invalid publication_channel")
    if status not in {"ready", "unavailable", "failed"}:
        raise ValueError("invalid flow attempt status")
    if status == "ready" and not result_id:
        raise ValueError("ready flow attempt requires a result_id")
    if status != "ready" and not reason:
        raise ValueError("unavailable/failed flow attempts require a reason")
    when = _aware(attempted_at, "attempted_at") if attempted_at is not None else datetime.now(UTC)
    row = FlowResultAttempt(
        flow_kind=flow_kind,
        semantic_key=semantic_key,
        report_type=report_type,
        parent_macro_result_id=parent_macro_result_id,
        publication_channel=publication_channel,
        parent_research_snapshot_id=parent_research_snapshot_id,
        execution_run_id=execution_run_id,
        result_id=result_id,
        status=status,
        reason=reason,
        attempted_at=when,
    )
    session.add(row)
    session.flush()
    return row.attempt_id


def get_latest_flow_attempt(
    session: Session,
    *,
    flow_kind: str,
    semantic_key: str,
    report_type: str | None = None,
    parent_macro_result_id: str | None = None,
    publication_channel: str = "market",
    parent_research_snapshot_id: str | None = None,
    execution_run_id: str | None = None,
    as_of: datetime | str | None = None,
) -> FlowResultAttempt | None:
    statement = select(FlowResultAttempt).where(
        FlowResultAttempt.flow_kind == flow_kind,
        FlowResultAttempt.semantic_key == semantic_key,
        FlowResultAttempt.publication_channel == publication_channel,
        FlowResultAttempt.parent_macro_result_id == parent_macro_result_id,
        FlowResultAttempt.parent_research_snapshot_id == parent_research_snapshot_id,
    )
    if report_type is None:
        statement = statement.where(FlowResultAttempt.report_type.is_(None))
    else:
        statement = statement.where(FlowResultAttempt.report_type == report_type)
    if execution_run_id is not None:
        statement = statement.where(FlowResultAttempt.execution_run_id == execution_run_id)
    if as_of is not None:
        statement = statement.where(FlowResultAttempt.attempted_at <= _aware(as_of, "as_of"))
    return session.scalars(statement.order_by(FlowResultAttempt.attempted_at.desc(), FlowResultAttempt.attempt_id.desc()).limit(1)).first()


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return dict(model_dump(mode="json"))
    if dataclasses.is_dataclass(value):
        return dict(dataclasses.asdict(value))
    raise TypeError("flow output must be a mapping, dataclass, or Pydantic model")


def _finite(value: Any, path: str) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _finite(item, f"{path}.{key}") for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item, f"{path}[{index}]") for index, item in enumerate(value)]
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"{path} must be finite")
        return value
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{path} must be finite")
    return value


def _canonical(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _canonical(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, Decimal):
        return {"__decimal__": str(value)}
    if isinstance(value, datetime):
        return {"__datetime__": _aware(value, "datetime").isoformat()}
    if isinstance(value, date):
        return {"__date__": value.isoformat()}
    return value


def _hash(value: Any) -> str:
    payload = json.dumps(_canonical(value), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _aware(value: Any, path: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{path} must be an ISO timestamp") from exc
    else:
        raise ValueError(f"{path} must be a timezone-aware timestamp")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{path} must be timezone-aware")
    return parsed.astimezone(UTC)


def _optional_aware(value: Any, path: str) -> datetime | None:
    if value is None or value == "":
        return None
    return _aware(value, path)


def _date(value: Any, path: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{path} must be a valid YYYY-MM-DD date") from exc
    raise ValueError(f"{path} must be a date")


def _number(value: Any, path: str, *, scale: int = 12) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{path} must be numeric or null")
    try:
        number = Decimal(str(value))
    except (ArithmeticError, ValueError) as exc:
        raise ValueError(f"{path} must be numeric or null") from exc
    if not number.is_finite():
        raise ValueError(f"{path} must be finite")
    # Numeric(38, 12) is the store contract.  Reject an unrepresentable
    # value instead of silently rounding a financial output.
    try:
        with localcontext() as context:
            context.prec = max(80, len(number.as_tuple().digits) + scale + 4)
            quantized = number.quantize(Decimal(1).scaleb(-scale))
    except InvalidOperation as exc:
        raise ValueError(f"{path} exceeds Numeric precision {38}") from exc
    if quantized != number:
        raise ValueError(f"{path} exceeds Numeric scale {scale}")
    if len(quantized.as_tuple().digits) > 38:
        raise ValueError(f"{path} exceeds Numeric precision 38")
    return quantized


def _string(value: Any, path: str, *, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{path} is required")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path} must be a non-empty string")
    return value.strip()


def _source_identity(binding: Mapping[str, Any], ordinal: int) -> dict[str, Any]:
    macro_fact_id = binding.get("macro_fact_id")
    if macro_fact_id is not None and (isinstance(macro_fact_id, bool) or not isinstance(macro_fact_id, int) or macro_fact_id <= 0):
        raise FlowInputBindingError("macro_fact_id must be a positive integer")
    source_record_id = binding.get("source_record_id") or binding.get("dwd_record_id")
    source_snapshot_id = binding.get("source_snapshot_id")
    version = binding.get("version_sha256")
    if version is not None and (not isinstance(version, str) or len(version) != 64 or any(c not in "0123456789abcdef" for c in version)):
        raise FlowInputBindingError("version_sha256 must be a lowercase SHA-256 hash")
    raw_sha256 = binding.get("raw_sha256")
    if raw_sha256 is not None and (not isinstance(raw_sha256, str) or len(raw_sha256) != 64 or any(c not in "0123456789abcdef" for c in raw_sha256)):
        raise FlowInputBindingError("raw_sha256 must be a lowercase SHA-256 hash")
    value_field = binding.get("value_field", "value")
    if value_field not in {"value", "previous_value"}:
        raise FlowInputBindingError("value_field must be value or previous_value")
    selected_value = None
    if "selected_value" in binding:
        selected_value = _number(binding.get("selected_value"), f"input[{ordinal}].selected_value")
    elif "value" in binding:
        selected_value = _number(binding.get("value"), f"input[{ordinal}].value")
    # Only a validated DWD MacroFact can prove current lineage.  Source
    # record/snapshot strings are useful audit hints but are not a database
    # identity and therefore remain unproven until a future source-specific
    # binding verifier is added.
    proven = macro_fact_id is not None and version is not None
    key = binding.get("input_key") or binding.get("key")
    if key is None:
        key = f"{binding.get('input_kind', 'source')}:{source_record_id or source_snapshot_id or macro_fact_id or ordinal}"
    if not isinstance(key, str) or not key.strip():
        raise FlowInputBindingError("input_key must be a non-empty string")
    observed_date = _date(binding.get("observed_date") or binding.get("date"), f"input[{ordinal}].observed_date")
    report_date = _date(binding.get("report_date"), f"input[{ordinal}].report_date")
    retrieved_at = _optional_aware(binding.get("retrieved_at"), f"input[{ordinal}].retrieved_at")
    source_as_of = _optional_aware(binding.get("source_as_of"), f"input[{ordinal}].source_as_of")
    source_ref = binding.get("source_ref") or binding.get("source_refs") or {}
    if not isinstance(source_ref, (dict, list)):
        raise FlowInputBindingError("source_ref must be structured metadata")
    return {
        "ordinal": ordinal,
        "input_key": key.strip(),
        "input_kind": _string(binding.get("input_kind"), f"input[{ordinal}].input_kind", required=True),
        "role": _string(binding.get("role"), f"input[{ordinal}].role") or "component",
        "source_table": _string(binding.get("source_table") or binding.get("dwd_table"), f"input[{ordinal}].source_table"),
        "source_record_id": str(source_record_id) if source_record_id is not None else None,
        "macro_fact_id": macro_fact_id,
        "source_snapshot_id": str(source_snapshot_id) if source_snapshot_id is not None else None,
        "version_sha256": version,
        "raw_sha256": raw_sha256,
        "value_field": value_field,
        "selected_value": selected_value,
        "observed_date": observed_date,
        "report_date": report_date,
        "retrieved_at": retrieved_at,
        "source_as_of": source_as_of,
        "source_url": _string(binding.get("source_url"), f"input[{ordinal}].source_url"),
        "raw_path": _string(binding.get("raw_path"), f"input[{ordinal}].raw_path"),
        "binding_status": "proven" if proven else "unproven",
        "source_ref": _finite(source_ref, f"input[{ordinal}].source_ref"),
        "_proven": proven,
    }


def _normalized_bindings(
    bindings: Iterable[Mapping[str, Any]] | None,
    *,
    allow_unproven: bool,
    session: Session,
    cutoff: datetime,
) -> list[dict[str, Any]]:
    values = list(bindings or ())
    normalized = [_source_identity(binding, index) for index, binding in enumerate(values)]
    _validate_dwd_bindings(session, normalized, cutoff=cutoff)
    if not normalized and not allow_unproven:
        raise FlowInputBindingError("typed flow result requires at least one exact input binding")
    if any(not item["_proven"] for item in normalized) and not allow_unproven:
        raise FlowInputBindingError("typed flow result has unproven input identity")
    for item in normalized:
        item.pop("_proven", None)
    return normalized


def _validate_dwd_bindings(session: Session, bindings: Sequence[Mapping[str, Any]], *, cutoff: datetime) -> None:
    """Prove MacroFact bindings against the DWD row, not a caller assertion.

    External source/snapshot strings are intentionally not enough to become a
    current typed result.  A supplied ``macro_fact_id`` is stricter still: an
    unknown, foreign, version-mismatched, future, or field/date-mismatched
    fact is rejected even for an explicitly allowed compatibility write.
    """

    for ordinal, binding in enumerate(bindings):
        fact_id = binding.get("macro_fact_id")
        if fact_id is None:
            continue
        try:
            fact = session.get(MacroFact, fact_id)
        except SQLAlchemyError as exc:
            raise FlowInputBindingError("DWD MacroFact table is unavailable for exact provenance") from exc
        if fact is None:
            raise FlowInputBindingError(f"input[{ordinal}] references unknown MacroFact {fact_id}")
        version = binding.get("version_sha256")
        if not version or fact.version_sha256 != version:
            raise FlowInputBindingError(f"input[{ordinal}] MacroFact version does not match stored DWD revision")
        if fact.retrieved_at is None:
            raise FlowInputBindingError(f"input[{ordinal}] MacroFact retrieval timestamp is missing")
        fact_retrieved_at = _aware(fact.retrieved_at, f"MacroFact[{fact_id}].retrieved_at")
        if binding.get("retrieved_at") is not None and _aware(binding["retrieved_at"], f"input[{ordinal}].retrieved_at") != fact_retrieved_at:
            raise FlowInputBindingError(f"input[{ordinal}] retrieved_at does not own MacroFact {fact_id}")
        if fact_retrieved_at > cutoff:
            raise FlowInputBindingError(f"input[{ordinal}] MacroFact is after computation cutoff")
        if fact.as_of is not None:
            fact_as_of = _aware(fact.as_of, f"MacroFact[{fact_id}].as_of")
            if binding.get("source_as_of") is not None and _aware(binding["source_as_of"], f"input[{ordinal}].source_as_of") != fact_as_of:
                raise FlowInputBindingError(f"input[{ordinal}] source_as_of does not own MacroFact {fact_id}")
            if fact_as_of > cutoff:
                raise FlowInputBindingError(f"input[{ordinal}] MacroFact as_of is after computation cutoff")
        source_record_id = binding.get("source_record_id")
        if source_record_id is not None and str(fact.source_record_id) != str(source_record_id):
            raise FlowInputBindingError(f"input[{ordinal}] source_record_id does not own MacroFact {fact_id}")
        observed_date = binding.get("observed_date")
        if observed_date is not None:
            date_row = session.get(DateDimension, fact.date_key)
            if date_row is None or date_row.date != observed_date:
                raise FlowInputBindingError(f"input[{ordinal}] observed_date does not own MacroFact {fact_id}")
        source_ref = binding.get("source_ref")
        source_key = source_ref.get("source") if isinstance(source_ref, Mapping) else None
        metric_symbol = source_ref.get("symbol") if isinstance(source_ref, Mapping) else None
        metric = session.get(MetricDimension, fact.metric_id)
        source = session.get(SourceDimension, metric.source_id) if metric is not None else None
        if source_key is not None and (source is None or source.source_key != str(source_key)):
            raise FlowInputBindingError(f"input[{ordinal}] source does not own MacroFact {fact_id}")
        if metric_symbol is not None and (metric is None or metric.symbol != str(metric_symbol)):
            raise FlowInputBindingError(f"input[{ordinal}] symbol does not own MacroFact {fact_id}")
        if binding.get("raw_path") is not None and fact.raw_path != binding.get("raw_path"):
            raise FlowInputBindingError(f"input[{ordinal}] raw_path does not own MacroFact {fact_id}")
        if binding.get("source_url") is not None and fact.source_url != binding.get("source_url"):
            raise FlowInputBindingError(f"input[{ordinal}] source_url does not own MacroFact {fact_id}")
        value_field = binding.get("value_field") or "value"
        actual_value = getattr(fact, value_field, None)
        selected_value = binding.get("selected_value")
        if selected_value is not None:
            if actual_value is None or Decimal(str(actual_value)) != selected_value:
                raise FlowInputBindingError(f"input[{ordinal}] selected value does not own MacroFact.{value_field}")
        elif actual_value is None:
            raise FlowInputBindingError(f"input[{ordinal}] MacroFact.{value_field} is unavailable")


def _result_status(flow_kind: str, output: Mapping[str, Any]) -> str:
    if output.get("status") in {"available", "ready", "partial", "unavailable", "failed"}:
        return "ready" if output["status"] == "available" else str(output["status"])
    if flow_kind == "cot":
        readiness = output.get("readiness")
        if (
            readiness == "ready"
            and output.get("quality_status") == "accepted"
            and output.get("alignment_status") == "aligned"
            and output.get("freshness_status") == "fresh"
        ):
            return "ready"
        return {"observe": "partial", "blocked": "unavailable"}.get(str(readiness), "unavailable")
    return "unavailable"


def _source_refs(output: Mapping[str, Any], source_refs: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    refs = list(source_refs if source_refs is not None else output.get("source_refs") or [])
    if not all(isinstance(ref, Mapping) for ref in refs):
        raise ValueError("source_refs must be structured mappings")
    return [_finite(dict(ref), "source_refs") for ref in refs]


def save_flow_result(
    session: Session,
    *,
    flow_kind: str,
    output: Any,
    input_bindings: Iterable[Mapping[str, Any]] | None = None,
    aliases: Iterable[Mapping[str, Any] | tuple[str, str]] | None = None,
    asset: str = "XAUUSD",
    semantic_key: str | None = None,
    instrument_scope: str | None = None,
    report_type: str | None = None,
    frequency: str | None = None,
    parent_macro_result_id: str | None = None,
    publication_channel: str = "market",
    parent_research_snapshot_id: str | None = None,
    schema_version: str | None = None,
    rule_version: str = "flow_rules.v1",
    producer_version: str | None = None,
    computed_at: datetime | str | None = None,
    input_known_at: datetime | str | None = None,
    persisted_at: datetime | str | None = None,
    execution_run_id: str | None = None,
    research_publishability: str = "unknown",
    strategy_eligibility: str = "unknown",
    allow_unproven: bool = False,
) -> dict[str, Any]:
    """Persist a builder output without committing the caller's transaction."""

    if flow_kind not in {"official_etf", "cot"}:
        raise ValueError("flow_kind must be official_etf or cot")
    if flow_kind == "cot" and report_type not in {"futures_only", "combined"}:
        raise ValueError("cot writes require an explicit report_type")
    if publication_channel not in {"market", "research"}:
        raise ValueError("publication_channel must be market or research")
    if research_publishability not in {"publishable", "blocked", "unknown"}:
        raise ValueError("invalid research_publishability")
    if strategy_eligibility not in {"eligible", "blocked", "unknown"}:
        raise ValueError("invalid strategy_eligibility")
    payload = _finite(_as_dict(output), "flow_output")
    now = datetime.now(UTC)
    computed = _aware(computed_at, "computed_at") if computed_at is not None else now
    requested_known = _optional_aware(input_known_at, "input_known_at") if input_known_at is not None else None
    bindings = _normalized_bindings(
        input_bindings, allow_unproven=allow_unproven, session=session, cutoff=computed,
    )
    input_set_hash = _hash([
        {key: item.get(key) for key in (
            "input_key", "input_kind", "role", "source_table", "source_record_id", "macro_fact_id",
            "source_snapshot_id", "version_sha256", "raw_sha256", "value_field", "selected_value",
            "observed_date", "report_date",
        )}
        for item in bindings
    ])
    schema = schema_version or str(payload.get("schema_version") or ("official_etf_result.v1" if flow_kind == "official_etf" else "cot_result.v1"))
    rule = str(rule_version or payload.get("rule_version") or "flow_rules.v1")
    semantic = semantic_key or (
        str(payload.get("source_key") or payload.get("ticker") or "official_etf")
        if flow_kind == "official_etf" else str(report_type or payload.get("report_type") or "futures_only")
    )
    scope = instrument_scope or str(payload.get("fund_scope") or ("gold_cot" if flow_kind == "cot" else "single_fund"))
    selected_report_type = report_type or payload.get("report_type")
    observation_date = _date(payload.get("as_of") if flow_kind == "official_etf" else payload.get("report_date"), "flow_output.observation_date")
    report_date = _date(payload.get("report_date"), "flow_output.report_date")
    previous_report_date = _date(payload.get("previous_report_date"), "flow_output.previous_report_date")
    source_refs = _source_refs(payload, None)
    identity_payload = {
        "flow_kind": flow_kind,
        "asset": asset,
        "semantic_key": semantic,
        "instrument_scope": scope,
        "report_type": selected_report_type,
        "frequency": frequency or ("weekly" if flow_kind == "cot" else None),
        "parent_macro_result_id": parent_macro_result_id,
        "publication_channel": publication_channel,
        "parent_research_snapshot_id": parent_research_snapshot_id,
        "schema_version": schema,
        "rule_version": rule,
        "input_set_hash": input_set_hash,
        # The same source revision can be evaluated for distinct report/as-of
        # contexts.  Keep those immutable attempts independent while replaying
        # the same context remains idempotent.
        "observation_date": observation_date,
        "report_date": report_date,
        "previous_report_date": previous_report_date,
    }
    semantic_identity_hash = _hash(identity_payload)
    content_hash = _hash(payload)
    existing = session.scalar(select(FlowResult).where(FlowResult.semantic_identity_hash == semantic_identity_hash))
    if existing is not None:
        if existing.content_hash != content_hash:
            raise FlowResultConflictError("conflicting content for flow semantic identity")
        _stage_aliases(session, existing.result_id, aliases)
        return {
            "result_id": existing.result_id,
            "semantic_identity_hash": semantic_identity_hash,
            "content_hash": content_hash,
            "input_set_hash": input_set_hash,
            "input_identity_status": existing.input_identity_status,
            "idempotent": True,
        }

    persisted = _aware(persisted_at, "persisted_at") if persisted_at is not None else now
    known = requested_known or _binding_known_at(bindings)
    identity_status = "proven" if bindings and all(item["binding_status"] == "proven" for item in bindings) else "unproven"
    normalized_status = _result_status(flow_kind, payload)
    if research_publishability == "publishable" and (identity_status != "proven" or normalized_status != "ready"):
        raise FlowInputBindingError("research publishability requires a proven ready flow result")
    if strategy_eligibility == "eligible" and (identity_status != "proven" or normalized_status != "ready"):
        raise FlowInputBindingError("strategy eligibility requires a proven ready flow result")
    result = FlowResult(
        flow_kind=flow_kind,
        asset=asset,
        semantic_key=semantic,
        instrument_scope=scope,
        report_type=str(selected_report_type) if selected_report_type is not None else None,
        frequency=frequency or ("weekly" if flow_kind == "cot" else None),
        observation_date=observation_date,
        as_of=_optional_aware(payload.get("as_of"), "flow_output.as_of") if isinstance(payload.get("as_of"), str) and "T" in str(payload.get("as_of")) else None,
        report_date=report_date,
        previous_report_date=previous_report_date,
        parent_macro_result_id=parent_macro_result_id,
        publication_channel=publication_channel,
        parent_research_snapshot_id=parent_research_snapshot_id,
        schema_version=schema,
        rule_version=rule,
        producer_version=producer_version,
        input_set_hash=input_set_hash,
        semantic_identity_hash=semantic_identity_hash,
        content_hash=content_hash,
        input_identity_status=identity_status,
        status=normalized_status,
        reason=payload.get("reason") or ";".join(str(item) for item in (payload.get("reason_codes") or [])) or None,
        source_health_status=str(payload.get("quality_status") or payload.get("status") or payload.get("readiness") or "unknown"),
        research_publishability=research_publishability,
        strategy_eligibility=strategy_eligibility,
        source_refs=source_refs,
        warnings=list(payload.get("missing_data") or payload.get("reason_codes") or []),
        result_metadata={"schema_version": schema, "rule_version": rule},
        computed_at=computed,
        input_known_at=known,
        persisted_at=persisted,
        execution_run_id=execution_run_id,
    )
    session.add(result)
    session.flush()
    for item in bindings:
        session.add(FlowResultInput(result_id=result.result_id, **item))
    if flow_kind == "official_etf":
        _persist_etf(session, result.result_id, payload)
    else:
        _persist_cot(session, result.result_id, payload)
    _stage_aliases(session, result.result_id, aliases)
    session.flush()
    return {
        "result_id": result.result_id,
        "semantic_identity_hash": semantic_identity_hash,
        "content_hash": content_hash,
        "input_set_hash": input_set_hash,
        "input_identity_status": identity_status,
        "idempotent": False,
    }


persist_flow_result = save_flow_result
save_typed_flow_result = save_flow_result


def _binding_known_at(bindings: Sequence[Mapping[str, Any]]) -> datetime | None:
    values = [item.get("retrieved_at") or item.get("source_as_of") for item in bindings]
    parsed = [_aware(value, "input timestamp") for value in values if value is not None]
    return max(parsed) if parsed else None


def _stage_aliases(session: Session, result_id: str, aliases: Iterable[Mapping[str, Any] | tuple[str, str]] | None) -> None:
    for alias in aliases or ():
        if isinstance(alias, Mapping):
            kind, value = alias.get("kind") or alias.get("alias_kind"), alias.get("value") or alias.get("alias_value")
        else:
            kind, value = alias
        if not isinstance(kind, str) or not isinstance(value, str) or not kind or not value:
            raise ValueError("flow alias requires kind and value")
        existing = session.scalar(select(FlowResultAlias).where(
            FlowResultAlias.alias_kind == kind, FlowResultAlias.alias_value == value,
        ))
        if existing is not None:
            if existing.result_id != result_id:
                raise FlowResultConflictError("execution alias belongs to another flow result")
            continue
        session.add(FlowResultAlias(result_id=result_id, alias_kind=kind, alias_value=value))


def _persist_etf(session: Session, result_id: str, payload: Mapping[str, Any]) -> None:
    numeric = {
        key: _number(payload.get(key), f"official_etf.{key}")
        for key in (
            "shares_outstanding", "shares_delta", "shares_previous_value", "shares_weekly_anchor_value", "shares_weekly_delta",
            "gold_holdings_tonnes", "gold_holdings_tonnes_delta", "gold_holdings_tonnes_previous_value",
            "gold_holdings_tonnes_weekly_anchor_value", "gold_holdings_tonnes_weekly_delta", "gold_holdings_ounces",
            "gold_holdings_ounces_delta", "gold_holdings_ounces_previous_value", "nav_per_share", "total_net_assets_usd",
            "total_net_asset_value_usd", "single_fund_holdings_change_tonnes",
        )
    }
    dates = {
        key: _date(payload.get(key), f"official_etf.{key}")
        for key in (
            "shares_reported_on", "shares_previous_reported_on", "shares_weekly_anchor_date", "gold_holdings_tonnes_reported_on",
            "gold_holdings_tonnes_previous_reported_on", "gold_holdings_tonnes_weekly_anchor_date", "gold_holdings_ounces_previous_reported_on",
            "nav_reported_on", "total_net_assets_reported_on", "total_net_asset_value_reported_on",
        )
    }
    session.add(FlowETFObservation(
        result_id=result_id,
        status=str(payload.get("status") or "unavailable"),
        source_key=_string(payload.get("source_key"), "official_etf.source_key", required=True),
        source_kind=_string(payload.get("source_kind"), "official_etf.source_kind", required=True),
        fund_name=_string(payload.get("fund_name"), "official_etf.fund_name", required=True),
        ticker=_string(payload.get("ticker"), "official_etf.ticker", required=True),
        fund_scope=_string(payload.get("fund_scope"), "official_etf.fund_scope", required=True),
        region=_string(payload.get("region"), "official_etf.region", required=True),
        date_alignment=_string(payload.get("date_alignment"), "official_etf.date_alignment", required=True),
        **numeric,
        **dates,
        single_fund_holdings_change_kind=_string(payload.get("single_fund_holdings_change_kind"), "official_etf.single_fund_holdings_change_kind") or "unknown",
        provider_role=_string(payload.get("provider_role"), "official_etf.provider_role") or "unknown",
        verification_status=_string(payload.get("verification_status"), "official_etf.verification_status") or "unknown",
        source_tier=_string(payload.get("source_tier"), "official_etf.source_tier") or "unknown",
        missing_data=list(payload.get("missing_data") or []),
    ))


def _persist_cot(session: Session, result_id: str, payload: Mapping[str, Any]) -> None:
    report = FlowCOTReport(
        result_id=result_id,
        report_type=_string(payload.get("report_type"), "cot.report_type", required=True),
        readiness=_string(payload.get("readiness"), "cot.readiness") or "blocked",
        freshness_status=_string(payload.get("freshness_status"), "cot.freshness_status") or "missing",
        quality_status=_string(payload.get("quality_status"), "cot.quality_status") or "blocked",
        alignment_status=_string(payload.get("alignment_status"), "cot.alignment_status") or "unknown",
        report_date=_date(payload.get("report_date"), "cot.report_date"),
        previous_report_date=_date(payload.get("previous_report_date"), "cot.previous_report_date"),
        open_interest_value=_number((payload.get("open_interest") or {}).get("value"), "cot.open_interest.value"),
        open_interest_previous=_number((payload.get("open_interest") or {}).get("previous"), "cot.open_interest.previous"),
        open_interest_delta=_number((payload.get("open_interest") or {}).get("delta"), "cot.open_interest.delta"),
        open_interest_unit=str((payload.get("open_interest") or {}).get("unit") or "contracts"),
        reason_codes=list(payload.get("reason_codes") or []),
    )
    session.add(report)
    session.flush()
    for group_name in ("managed_money", "producer_merchant", "swap_dealers", "other_reportables"):
        series = payload.get(group_name) or {}
        latest, previous, delta = series.get("latest") or {}, series.get("previous") or {}, series.get("delta") or {}
        session.add(FlowCOTGroup(
            result_id=result_id,
            report_id=report.id,
            group_name=group_name,
            latest_long=_number(latest.get("long"), f"cot.{group_name}.latest.long"),
            latest_short=_number(latest.get("short"), f"cot.{group_name}.latest.short"),
            latest_net=_number(latest.get("net"), f"cot.{group_name}.latest.net"),
            previous_long=_number(previous.get("long"), f"cot.{group_name}.previous.long"),
            previous_short=_number(previous.get("short"), f"cot.{group_name}.previous.short"),
            previous_net=_number(previous.get("net"), f"cot.{group_name}.previous.net"),
            delta_long=_number(delta.get("long"), f"cot.{group_name}.delta.long"),
            delta_short=_number(delta.get("short"), f"cot.{group_name}.delta.short"),
            delta_net=_number(delta.get("net"), f"cot.{group_name}.delta.net"),
            unit=str((latest or {}).get("unit") or "contracts"),
        ))
    diagnostics = payload.get("diagnostics") or []
    if isinstance(diagnostics, Mapping):
        diagnostics = [diagnostics]
    for ordinal, item in enumerate(diagnostics):
        if not isinstance(item, Mapping):
            raise ValueError("cot diagnostics must be mappings")
        session.add(FlowCOTDiagnostic(
            result_id=result_id,
            ordinal=ordinal,
            report_type=item.get("report_type") or payload.get("report_type"),
            group_name=item.get("group_name"),
            diagnostic_code=_string(item.get("diagnostic_code") or item.get("code"), f"cot.diagnostics[{ordinal}].code", required=True),
            status=_string(item.get("status"), f"cot.diagnostics[{ordinal}].status") or "unknown",
            classification=item.get("classification"),
            classification_status=item.get("classification_status"),
            window_key=item.get("window_key") or item.get("comparison_window"),
            reason=item.get("reason"),
            limitation=item.get("limitation"),
            source_refs=list(item.get("source_refs") or []),
        ))


def _result_select(*, flow_kind: str | None = None):
    statement = select(FlowResult)
    if flow_kind is not None:
        statement = statement.where(FlowResult.flow_kind == flow_kind)
    return statement


def get_latest_flow_result(
    session: Session,
    *,
    flow_kind: str,
    as_of: datetime | str | None = None,
    semantic_key: str | None = None,
    report_type: str | None = None,
    publication_channel: str | None = None,
    parent_macro_result_id: str | None = None,
    parent_research_snapshot_id: str | None = None,
    execution_run_id: str | None = None,
) -> dict[str, Any] | None:
    """Select newest candidate first, then fail closed on its qualification."""

    if flow_kind not in {"official_etf", "cot"}:
        raise ValueError("flow_kind must be official_etf or cot")
    if flow_kind == "cot" and report_type not in {"futures_only", "combined"}:
        raise ValueError("cot reads require an explicit report_type")
    statement = _result_select(flow_kind=flow_kind)
    for column, value in (
        (FlowResult.semantic_key, semantic_key),
        (FlowResult.report_type, report_type),
        (FlowResult.publication_channel, publication_channel),
        (FlowResult.parent_macro_result_id, parent_macro_result_id),
        (FlowResult.parent_research_snapshot_id, parent_research_snapshot_id),
    ):
        if value is not None:
            statement = statement.where(column == value)
    cutoff = _optional_aware(as_of, "as_of") if as_of is not None else None
    if cutoff is not None:
        statement = statement.where(FlowResult.computed_at <= cutoff)
        statement = statement.where(FlowResult.as_of.is_(None) | (FlowResult.as_of <= cutoff))
    candidate = session.scalars(statement.order_by(FlowResult.computed_at.desc(), FlowResult.persisted_at.desc(), FlowResult.result_id.desc()).limit(1)).first()
    if candidate is None:
        return None
    if execution_run_id is not None:
        attempt = get_latest_flow_attempt(
            session,
            flow_kind=flow_kind,
            semantic_key=candidate.semantic_key,
            report_type=report_type,
            parent_macro_result_id=parent_macro_result_id,
            publication_channel=publication_channel or candidate.publication_channel,
            parent_research_snapshot_id=parent_research_snapshot_id,
            execution_run_id=execution_run_id,
            as_of=as_of,
        )
        if attempt is None or attempt.status != "ready" or attempt.result_id != candidate.result_id:
            return None
    if candidate.input_identity_status != "proven" or candidate.status != "ready":
        return None
    if flow_kind == "official_etf":
        observation = session.scalar(select(FlowETFObservation).where(FlowETFObservation.result_id == candidate.result_id))
        if observation is None:
            return None
        return _etf_view(candidate, observation)
    report = session.scalar(select(FlowCOTReport).where(FlowCOTReport.result_id == candidate.result_id))
    if report is None:
        return None
    groups = session.scalars(select(FlowCOTGroup).where(FlowCOTGroup.result_id == candidate.result_id).order_by(FlowCOTGroup.group_name)).all()
    diagnostics = session.scalars(select(FlowCOTDiagnostic).where(FlowCOTDiagnostic.result_id == candidate.result_id).order_by(FlowCOTDiagnostic.ordinal)).all()
    return _cot_view(candidate, report, groups, diagnostics)


def get_flow_result(session: Session, result_id: str, *, require_proven: bool = False) -> dict[str, Any] | None:
    result = session.get(FlowResult, result_id)
    if result is None or (require_proven and (result.input_identity_status != "proven" or result.status != "ready")):
        return None
    if result.flow_kind == "official_etf":
        observation = session.scalar(select(FlowETFObservation).where(FlowETFObservation.result_id == result_id))
        return _etf_view(result, observation) if observation else None
    report = session.scalar(select(FlowCOTReport).where(FlowCOTReport.result_id == result_id))
    if report is None:
        return None
    groups = session.scalars(select(FlowCOTGroup).where(FlowCOTGroup.result_id == result_id).order_by(FlowCOTGroup.group_name)).all()
    diagnostics = session.scalars(select(FlowCOTDiagnostic).where(FlowCOTDiagnostic.result_id == result_id).order_by(FlowCOTDiagnostic.ordinal)).all()
    return _cot_view(result, report, groups, diagnostics)


def get_flow_result_history(session: Session, *, flow_kind: str, limit: int = 30) -> list[dict[str, Any]]:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    rows = session.scalars(_result_select(flow_kind=flow_kind).where(
        FlowResult.input_identity_status == "proven", FlowResult.status == "ready",
    ).order_by(FlowResult.computed_at.desc(), FlowResult.persisted_at.desc()).limit(limit)).all()
    result: list[dict[str, Any]] = []
    for row in rows:
        value = get_flow_result(session, row.result_id, require_proven=True)
        if value is not None:
            result.append(value)
    return result


def _base_view(row: FlowResult) -> dict[str, Any]:
    return {
        "schema_version": "flow_result_view.v1",
        "result_id": row.result_id,
        "flow_kind": row.flow_kind,
        "asset": row.asset,
        "semantic_key": row.semantic_key,
        "instrument_scope": row.instrument_scope,
        "report_type": row.report_type,
        "frequency": row.frequency,
        "observation_date": row.observation_date.isoformat() if row.observation_date else None,
        "report_date": row.report_date.isoformat() if row.report_date else None,
        "previous_report_date": row.previous_report_date.isoformat() if row.previous_report_date else None,
        "as_of": row.as_of.isoformat() if row.as_of else None,
        "parent_macro_result_id": row.parent_macro_result_id,
        "publication_channel": row.publication_channel,
        "parent_research_snapshot_id": row.parent_research_snapshot_id,
        "schema_version_result": row.schema_version,
        "rule_version": row.rule_version,
        "input_set_hash": row.input_set_hash,
        "semantic_identity_hash": row.semantic_identity_hash,
        "content_hash": row.content_hash,
        "input_identity_status": row.input_identity_status,
        "status": row.status,
        "source_health_status": row.source_health_status,
        "research_publishability": row.research_publishability,
        "strategy_eligibility": row.strategy_eligibility,
        "reason": row.reason,
        "source_refs": list(row.source_refs or []),
        "warnings": list(row.warnings or []),
        "computed_at": row.computed_at.isoformat() if row.computed_at else None,
        "input_known_at": row.input_known_at.isoformat() if row.input_known_at else None,
        "persisted_at": row.persisted_at.isoformat() if row.persisted_at else None,
    }


def _decimal(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _date_string(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _etf_view(row: FlowResult, observation: FlowETFObservation | None) -> dict[str, Any]:
    if observation is None:
        return {**_base_view(row), "official_etf": None}
    data = {
        key: (_decimal(getattr(observation, key)) if key in _ETF_NUMERIC else
              _date_string(getattr(observation, key)) if key in _ETF_DATES else getattr(observation, key))
        for key in _ETF_KEYS
    }
    data["as_of"] = row.observation_date.isoformat() if row.observation_date else None
    data["source_refs"] = list(row.source_refs or [])
    data["missing_data"] = list(observation.missing_data or [])
    return {**_base_view(row), "official_etf": data}


_ETF_NUMERIC = {
    "shares_outstanding", "shares_delta", "shares_previous_value", "shares_weekly_anchor_value", "shares_weekly_delta",
    "gold_holdings_tonnes", "gold_holdings_tonnes_delta", "gold_holdings_tonnes_previous_value", "gold_holdings_tonnes_weekly_anchor_value",
    "gold_holdings_tonnes_weekly_delta", "gold_holdings_ounces", "gold_holdings_ounces_delta", "gold_holdings_ounces_previous_value",
    "nav_per_share", "total_net_assets_usd", "total_net_asset_value_usd", "single_fund_holdings_change_tonnes",
}
_ETF_DATES = {
    "shares_reported_on", "shares_previous_reported_on", "shares_weekly_anchor_date", "gold_holdings_tonnes_reported_on",
    "gold_holdings_tonnes_previous_reported_on", "gold_holdings_tonnes_weekly_anchor_date", "gold_holdings_ounces_previous_reported_on",
    "nav_reported_on", "total_net_assets_reported_on", "total_net_asset_value_reported_on",
}
_ETF_KEYS = (
    "status", "source_key", "source_kind", "fund_name", "ticker", "fund_scope", "region", "date_alignment",
    "shares_outstanding", "shares_delta", "shares_previous_value", "shares_weekly_anchor_value", "shares_weekly_delta",
    "gold_holdings_tonnes", "gold_holdings_tonnes_delta", "gold_holdings_tonnes_previous_value",
    "gold_holdings_tonnes_weekly_anchor_value", "gold_holdings_tonnes_weekly_delta", "gold_holdings_ounces",
    "gold_holdings_ounces_delta", "gold_holdings_ounces_previous_value", "nav_per_share", "total_net_assets_usd",
    "total_net_asset_value_usd", "single_fund_holdings_change_tonnes", "shares_reported_on", "shares_previous_reported_on",
    "shares_weekly_anchor_date", "gold_holdings_tonnes_reported_on", "gold_holdings_tonnes_previous_reported_on",
    "gold_holdings_tonnes_weekly_anchor_date", "gold_holdings_ounces_previous_reported_on", "nav_reported_on",
    "total_net_assets_reported_on", "total_net_asset_value_reported_on", "single_fund_holdings_change_kind",
    "provider_role", "verification_status", "source_tier",
)


def _cot_view(row: FlowResult, report: FlowCOTReport, groups: Sequence[FlowCOTGroup], diagnostics: Sequence[FlowCOTDiagnostic]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": row.schema_version,
        "as_of": row.as_of.isoformat() if row.as_of else None,
        "readiness": report.readiness,
        "freshness_status": report.freshness_status,
        "quality_status": report.quality_status,
        "alignment_status": report.alignment_status,
        "report_type": report.report_type,
        "report_date": _date_string(report.report_date),
        "previous_report_date": _date_string(report.previous_report_date),
        "open_interest": {
            "value": _decimal(report.open_interest_value), "previous": _decimal(report.open_interest_previous),
            "delta": _decimal(report.open_interest_delta), "unit": report.open_interest_unit,
        },
        "reason_codes": list(report.reason_codes or []),
    }
    for group in groups:
        data[group.group_name] = {
            "latest": {"long": _decimal(group.latest_long), "short": _decimal(group.latest_short), "net": _decimal(group.latest_net), "unit": group.unit},
            "previous": {"long": _decimal(group.previous_long), "short": _decimal(group.previous_short), "net": _decimal(group.previous_net), "unit": group.unit},
            "delta": {"long": _decimal(group.delta_long), "short": _decimal(group.delta_short), "net": _decimal(group.delta_net), "unit": group.unit},
        }
    data["diagnostics"] = [
        {"report_type": item.report_type, "group_name": item.group_name, "diagnostic_code": item.diagnostic_code,
         "status": item.status, "classification": item.classification, "classification_status": item.classification_status,
         "window_key": item.window_key, "reason": item.reason, "limitation": item.limitation,
         "source_refs": list(item.source_refs or [])}
        for item in diagnostics
    ]
    return {**_base_view(row), "cot": data}


# Compatibility verbs used by worker/API callers without creating a second
# repository implementation.
load_flow_result = get_flow_result
get_latest_typed_flow_result = get_latest_flow_result
persist_typed_flow_result = save_flow_result
