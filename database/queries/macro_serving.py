"""Database-only macro serving documents and publication events.

The DAO accepts already-rendered bodies and exact typed identities.  It never
reads the filesystem, runs a feature builder, computes a financial value, or
commits the caller's transaction.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any, Mapping
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.features.macro.liquidity_projection import (
    LIQUIDITY_VIEW_KIND,
    LIQUIDITY_VIEW_VERSION,
    build_liquidity_projection,
)
from database.models.macro_results import MacroResult, MacroResultAlias
from database.models.macro_serving import MacroPublication, MacroServingDocument
from database.queries.macro_results import load_macro_result


DOCUMENT_KINDS = frozenset({"snapshot", "conclusion", "snapshot_report", "full_report", LIQUIDITY_VIEW_KIND})
JSON_DOCUMENT_KINDS = frozenset({"snapshot", "conclusion", LIQUIDITY_VIEW_KIND})
MARKDOWN_DOCUMENT_KINDS = frozenset({"snapshot_report", "full_report"})
PUBLICATION_CHANNELS = frozenset({"market", "research"})
PUBLICATION_STATUSES = frozenset({"pending", "ready", "failed", "unavailable"})


class MacroServingError(ValueError):
    """Stable reason-bearing error for Core/API translation."""

    def __init__(self, reason: str, message: str | None = None):
        self.reason = reason
        super().__init__(f"{reason}: {message}" if message else reason)


class MacroServingConflict(MacroServingError):
    pass


class MacroPublicationConflict(MacroServingConflict):
    pass


def _aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise MacroServingError("invalid_timestamp", f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def _text(value: Any, name: str, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise MacroServingError("invalid_field", f"{name} must be a non-empty trimmed string")
    return value


def _json_body(body: Any) -> tuple[str, Any]:
    """Return exact text plus a strict decoded object for JSON validation."""

    if isinstance(body, str):
        body_text = body
    elif isinstance(body, (Mapping, list, tuple)):
        def json_default(value: Any):
            if isinstance(value, Decimal):
                return format(value, "f")
            if isinstance(value, (date, datetime)):
                return value.isoformat()
            raise TypeError(f"unsupported JSON value: {type(value).__name__}")

        body_text = json.dumps(
            body,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=json_default,
        )
    else:
        raise MacroServingError("invalid_body", "JSON document body must be text or a JSON object")

    def reject_constant(value: str):
        raise ValueError(f"non-finite JSON constant {value}")

    def reject_duplicate_keys(pairs):
        decoded = {}
        for key, value in pairs:
            if key in decoded:
                raise ValueError(f"duplicate JSON key {key}")
            decoded[key] = value
        return decoded

    try:
        decoded = json.loads(
            body_text,
            parse_constant=reject_constant,
            object_pairs_hook=reject_duplicate_keys,
        )
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise MacroServingError("invalid_body", "JSON document body is not valid finite JSON") from exc
    if not isinstance(decoded, (dict, list)):
        raise MacroServingError("invalid_body", "JSON document body must be an object or array")
    return body_text, decoded


def _markdown_body(body: Any) -> str:
    if not isinstance(body, str) or not body:
        raise MacroServingError("invalid_body", "Markdown document body must be non-empty text")
    return body


def _json_number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal, str)):
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
        return number if number.is_finite() else None
    return None


def _lookup(root: Any, path: tuple[str | int, ...]) -> tuple[bool, Any]:
    current = root
    for part in path:
        if isinstance(current, Mapping) and isinstance(part, str) and part in current:
            current = current[part]
        elif isinstance(current, list) and isinstance(part, int) and 0 <= part < len(current):
            current = current[part]
        else:
            return False, None
    return True, current


def _path(path: tuple[str, ...]) -> str:
    return ".".join(path)


def _mismatch(path: tuple[str, ...], message: str) -> None:
    raise MacroServingError("identity_mismatch", f"{message}: {_path(path)}")


def _same_scalar(actual: Any, expected: Any, path: tuple[str, ...]) -> None:
    """Compare a legacy JSON scalar with the typed value it represents."""

    if expected is None:
        if actual is not None:
            _mismatch(path, "unexpected non-null value")
        return
    if isinstance(expected, bool):
        if not isinstance(actual, bool) or actual != expected:
            _mismatch(path, "boolean differs from typed result")
        return
    if isinstance(expected, datetime):
        if not isinstance(actual, str):
            _mismatch(path, "timestamp is not an ISO string")
        try:
            parsed = datetime.fromisoformat(actual.replace("Z", "+00:00"))
        except ValueError as exc:
            raise MacroServingError("identity_mismatch", f"invalid timestamp: {_path(path)}") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            _mismatch(path, "timestamp is not timezone-aware")
        if parsed.astimezone(UTC) != expected.astimezone(UTC):
            _mismatch(path, "timestamp differs from typed result")
        return
    if isinstance(expected, date):
        if not isinstance(actual, str) or actual != expected.isoformat():
            _mismatch(path, "date differs from typed result")
        return
    expected_number = _json_number(expected)
    if expected_number is not None:
        actual_number = _json_number(actual)
        float_transport = None
        try:
            float_transport = _json_number(float(expected))
        except (OverflowError, TypeError, ValueError):
            pass
        rounded_transport = False
        if actual_number is not None:
            try:
                rounded_transport = round(float(actual_number), 6) == round(float(expected_number), 6)
            except (OverflowError, ValueError):
                pass
        if actual_number is None or (actual_number not in {expected_number, float_transport} and not rounded_transport):
            _mismatch(path, "numeric value differs from typed result")
        return
    if actual != expected:
        _mismatch(path, "value differs from typed result")


def _field(
    body: Mapping[str, Any],
    key: str,
    expected: Any,
    path: tuple[str, ...],
    *,
    required: bool = False,
) -> None:
    if key not in body:
        if required or expected is not None:
            _mismatch((*path, key), "typed field omitted")
        return
    _same_scalar(body[key], expected, (*path, key))


def _reject_numeric_metadata(value: Any, path: tuple[str, ...]) -> None:
    """Reject numeric fields outside the explicit typed mappings below."""

    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, (int, float, Decimal)):
        _mismatch(path, "unmapped numeric metadata is not a financial authority")
    if isinstance(value, Mapping):
        for key, item in value.items():
            _reject_numeric_metadata(item, (*path, str(key)))
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _reject_numeric_metadata(item, (*path, str(index)))


def _identity_markers(body: Any) -> list[str]:
    markers: list[str] = []
    if not isinstance(body, Mapping):
        return markers
    for key in ("result_id", "macro_result_id"):
        value = body.get(key)
        if isinstance(value, str):
            markers.append(value)
    header = body.get("header")
    if isinstance(header, Mapping) and isinstance(header.get("result_id"), str):
        markers.append(header["result_id"])
    return markers


_INDICATOR_REQUIRED = (
    "symbol", "date", "value", "daily_change", "weekly_change", "monthly_change",
    "unit", "label", "direction_note",
)
_INDICATOR_OPTIONAL = (
    "derivation_version", "previous_date", "previous_value", "weekly_anchor_date",
    "weekly_anchor_value", "monthly_anchor_date", "monthly_anchor_value",
)
_INFLATION_FIELDS = (
    "status", "reason", "symbol", "observation_date", "level", "adjustment", "mom_pct",
    "yoy_pct", "yoy_basis", "saar_3m_pct", "saar_6m_pct", "previous_saar_3m_pct", "momentum", "formula",
)
_GROWTH_FIELDS = (
    "symbol", "label", "status", "value", "unit", "observation_date", "reference_period",
    "previous_reference_period", "previous_value", "change", "release_date", "release_time", "source_key", "reason",
)
_GROWTH_SOURCE_FIELDS = {
    "symbol": "symbol", "source_key": "source_key", "source": "source", "source_url": "source_url",
    "raw_path": "raw_path", "retrieved_at": "source_retrieved_at", "reference_period": "reference_period",
    "previous_reference_period": "previous_reference_period", "previous_value": "previous_value",
    "release_date": "release_date", "release_time": "release_time", "release_time_precision": "release_time_precision",
    "collector_status": "collector_status", "staleness": "source_staleness", "expected_freshness": "expected_freshness",
    "expected_release_date": "expected_release_date", "expected_release_time": "expected_release_time",
    "expected_release_timezone": "expected_release_timezone", "actual_latest_date": "actual_latest_date",
    "official_latest_date": "official_latest_date",
}
_GROWTH_HEALTH_FIELDS = {
    "source_key": "source_key", "source": "source", "source_url": "source_url", "raw_path": "raw_path",
    "retrieved_at": "source_retrieved_at", "reference_period": "reference_period",
    "previous_reference_period": "previous_reference_period", "previous_value": "previous_value",
    "release_date": "release_date", "release_time": "release_time", "release_time_precision": "release_time_precision",
    "collector_status": "collector_status", "staleness": "source_staleness",
    "expected_freshness": "expected_freshness", "expected_release_date": "expected_release_date",
    "expected_release_time": "expected_release_time", "expected_release_timezone": "expected_release_timezone",
    "actual_latest_date": "actual_latest_date", "official_latest_date": "official_latest_date",
}


def _validate_indicator_row(body: Any, expected: Mapping[str, Any], path: tuple[str, ...]) -> None:
    if not isinstance(body, Mapping):
        _mismatch(path, "indicator row is not an object")
    for key in _INDICATOR_REQUIRED:
        _field(body, key, expected.get(key), path, required=True)
    for key in _INDICATOR_OPTIONAL:
        _field(body, key, expected.get(key), path, required=False)
    expected_components = expected.get("components") or []
    if expected_components:
        components = body.get("components")
        if not isinstance(components, list) or len(components) != len(expected_components):
            _mismatch((*path, "components"), "typed components omitted or changed")
        for index, component in enumerate(expected_components):
            actual = components[index]
            if not isinstance(actual, Mapping):
                _mismatch((*path, "components", str(index)), "component is not an object")
            for key in ("source_symbol", "date", "value"):
                _field(actual, key, component[key], (*path, "components", str(index)), required=True)
    elif body.get("components") not in (None, []):
        _mismatch((*path, "components"), "unexpected typed components")
    known = set(_INDICATOR_REQUIRED) | set(_INDICATOR_OPTIONAL) | {"components"}
    for key, value in body.items():
        if key not in known:
            _reject_numeric_metadata(value, (*path, str(key)))


def _validate_inflation_series(body: Any, expected: Mapping[str, Any], path: tuple[str, ...]) -> None:
    if not isinstance(body, Mapping):
        _mismatch(path, "inflation series row is not an object")
    _field(body, "status", expected.get("status"), path, required=True)
    _field(body, "symbol", expected.get("symbol"), path, required=True)
    for key in _INFLATION_FIELDS:
        if key not in {"status", "symbol"}:
            _field(body, key, expected.get(key), path, required=False)
    if "source_refs" in body:
        if not isinstance(body["source_refs"], list):
            _mismatch((*path, "source_refs"), "source_refs is not a list")
        _reject_numeric_metadata(body["source_refs"], (*path, "source_refs"))
    known = set(_INFLATION_FIELDS) | {"source_refs"}
    for key, value in body.items():
        if key not in known:
            _reject_numeric_metadata(value, (*path, str(key)))


def _validate_inflation(body: Any, expected: Mapping[str, Any], path: tuple[str, ...]) -> None:
    if not isinstance(body, Mapping):
        _mismatch(path, "inflation section is not an object")
    for key in ("schema_version", "as_of", "inflation_type"):
        _field(body, key, expected.get(key), path, required=True)
    series = body.get("series")
    expected_series = expected.get("series") or {}
    if not isinstance(series, Mapping) or set(series) != set(expected_series):
        _mismatch((*path, "series"), "typed inflation series omitted or changed")
    for key, row in expected_series.items():
        _validate_inflation_series(series[key], row, (*path, "series", key))
    expected_assessments = expected.get("assessments") or {}
    for key, assessment in expected_assessments.items():
        actual = body.get(key)
        if not isinstance(actual, Mapping):
            _mismatch((*path, key), "typed inflation assessment omitted")
        _field(actual, "status", assessment.get("status"), (*path, key), required=True)
        _field(actual, "reason", assessment.get("reason"), (*path, key), required=False)
    if "limitations" not in body or body["limitations"] != expected.get("limitations", []):
        _mismatch((*path, "limitations"), "typed inflation limitations changed")
    known = {"schema_version", "as_of", "inflation_type", "series", "limitations", *expected_assessments}
    for key, value in body.items():
        if key not in known:
            _reject_numeric_metadata(value, (*path, str(key)))


def _validate_growth_reference(body: Any, expected: Mapping[str, Any], path: tuple[str, ...], fields: Mapping[str, str]) -> None:
    if not isinstance(body, Mapping):
        _mismatch(path, "growth source reference is not an object")
    for key, typed_key in fields.items():
        if key in body:
            _same_scalar(body[key], expected.get(typed_key), (*path, key))
        elif (expected.get(typed_key) is not None
              and not (fields is _GROWTH_HEALTH_FIELDS and key == "previous_value")):
            # Shared collector health need not repeat a per-indicator value.
            # Every present value and the metric's own source_ref stay exact.
            _mismatch((*path, key), "typed source metadata omitted")
    for key, value in body.items():
        if key not in fields:
            _reject_numeric_metadata(value, (*path, str(key)))


def _validate_growth(body: Any, expected: Mapping[str, Any], path: tuple[str, ...]) -> None:
    if not isinstance(body, Mapping):
        _mismatch(path, "growth section is not an object")
    for key in ("as_of", "status"):
        _field(body, key, expected.get(key), path, required=True)
    metrics = body.get("metrics")
    expected_metrics = expected.get("metrics") or {}
    if not isinstance(metrics, Mapping) or set(metrics) != set(expected_metrics):
        _mismatch((*path, "metrics"), "typed growth metrics omitted or changed")
    for key, row in expected_metrics.items():
        actual = metrics[key]
        if not isinstance(actual, Mapping):
            _mismatch((*path, "metrics", key), "growth metric is not an object")
        for field in _GROWTH_FIELDS:
            _field(actual, field, row.get(field), (*path, "metrics", key), required=field in {"symbol", "label", "status", "unit"})
        if "source_ref" not in actual:
            _mismatch((*path, "metrics", key, "source_ref"), "typed growth source reference omitted")
        if actual["source_ref"] or row.get("status") == "available":
            _validate_growth_reference(actual["source_ref"], row, (*path, "metrics", key, "source_ref"), _GROWTH_SOURCE_FIELDS)
        elif not isinstance(actual["source_ref"], Mapping):
            _mismatch((*path, "metrics", key, "source_ref"), "growth source reference is not an object")
        known = set(_GROWTH_FIELDS) | {"source_ref"}
        for extra, value in actual.items():
            if extra not in known:
                _reject_numeric_metadata(value, (*path, "metrics", key, extra))
    for key in ("unavailable_symbols", "warnings"):
        if key not in body or body[key] != expected.get(key, []):
            _mismatch((*path, key), "typed growth list changed")
    for section in ("source_refs", "collector_health"):
        actual_section = body.get(section)
        if not isinstance(actual_section, Mapping):
            _mismatch((*path, section), "typed growth metadata section omitted")
        for key, value in actual_section.items():
            if section == "source_refs" and key in expected_metrics:
                _validate_growth_reference(value, expected_metrics[key], (*path, section, key), _GROWTH_SOURCE_FIELDS)
            elif section == "collector_health":
                matches = [row for row in expected_metrics.values() if row.get("source_key") == key]
                if matches:
                    _validate_growth_reference(value, matches[0], (*path, section, key), _GROWTH_HEALTH_FIELDS)
                else:
                    _reject_numeric_metadata(value, (*path, section, key))
            else:
                _reject_numeric_metadata(value, (*path, section, key))
    known = {"as_of", "status", "metrics", "unavailable_symbols", "warnings", "source_refs", "collector_health"}
    for key, value in body.items():
        if key not in known:
            _reject_numeric_metadata(value, (*path, str(key)))


def _validate_compatibility(body: Mapping[str, Any], expected: Mapping[str, Any], path: tuple[str, ...]) -> None:
    aliases = {"cot": ("cot", "cot_reports"), "cot_reports": ("cot_reports", "cot")}
    for key, wrapped in expected.items():
        candidates = aliases.get(key, (key,))
        actual_key = next((candidate for candidate in candidates if candidate in body), None)
        if actual_key is None:
            _mismatch((*path, key), "typed compatibility branch omitted")
        if body[actual_key] != wrapped.get("payload"):
            _mismatch((*path, actual_key), "compatibility payload changed")
    expected_names = {name for key in expected for name in aliases.get(key, (key,))}
    for key, value in body.items():
        if key not in expected_names:
            _reject_numeric_metadata(value, (*path, str(key)))


def _validate_legacy_snapshot(body: Mapping[str, Any], typed: Mapping[str, Any]) -> None:
    required = {"as_of", "indicators", "unavailable_symbols", "source_refs"}
    if not required <= set(body):
        _mismatch(("snapshot",), "legacy snapshot core section omitted")
    _same_scalar(body["as_of"], typed["header"]["trade_date"], ("snapshot", "as_of"))
    indicators = body["indicators"]
    expected_indicators = typed.get("indicators") or {}
    if not isinstance(indicators, Mapping) or set(indicators) != set(expected_indicators):
        _mismatch(("snapshot", "indicators"), "typed indicator output omitted or changed")
    for key, row in expected_indicators.items():
        _validate_indicator_row(indicators[key], row, ("snapshot", "indicators", key))
    if not isinstance(body["unavailable_symbols"], list) or any(not isinstance(item, str) for item in body["unavailable_symbols"]):
        _mismatch(("snapshot", "unavailable_symbols"), "invalid unavailable symbol list")
    _reject_numeric_metadata(body["source_refs"], ("snapshot", "source_refs"))
    for section in ("inflation", "growth"):
        expected_section = typed.get(section)
        if expected_section is None:
            if section in body:
                _mismatch(("snapshot", section), "unexpected untyped section")
        elif section not in body:
            _mismatch(("snapshot", section), "typed section omitted")
        elif section == "inflation":
            _validate_inflation(body[section], expected_section, ("snapshot", section))
        else:
            _validate_growth(body[section], expected_section, ("snapshot", section))
    expected_compatibility = typed.get("compatibility") or {}
    if expected_compatibility:
        compatibility_body = {
            key: body[key]
            for key in ("employment", "official_etf", "cot", "cot_reports")
            if key in body
        }
        _validate_compatibility(compatibility_body, expected_compatibility, ("snapshot", "compatibility"))
    elif any(key in body for key in ("employment", "official_etf", "cot", "cot_reports")):
        _mismatch(("snapshot", "compatibility"), "unexpected compatibility branch")
    for key, value in body.items():
        if key not in {"result_id", "macro_result_id", "as_of", "indicators", "unavailable_symbols", "source_refs", "inflation", "growth", "employment", "official_etf", "cot", "cot_reports", "collector_health"}:
            _reject_numeric_metadata(value, ("snapshot", key))
    if "collector_health" in body:
        health = body["collector_health"]
        expected_growth = typed.get("growth") or {}
        expected_metrics = expected_growth.get("metrics") or {}
        if not isinstance(health, Mapping):
            _mismatch(("snapshot", "collector_health"), "collector health is not an object")
        for key, value in health.items():
            matches = [row for row in expected_metrics.values() if row.get("source_key") == key]
            if matches:
                _validate_growth_reference(value, matches[0], ("snapshot", "collector_health", str(key)), _GROWTH_HEALTH_FIELDS)
            else:
                _reject_numeric_metadata(value, ("snapshot", "collector_health", str(key)))


def _validate_legacy_conclusion(body: Mapping[str, Any], typed: Mapping[str, Any]) -> None:
    expected = typed.get("conclusion")
    if expected is None:
        raise MacroServingError("identity_mismatch", "typed conclusion is unavailable")
    fields = (
        "as_of", "bias", "state", "quantity_layer", "price_layer", "dollar_layer", "action",
        "action_priority", "reasoning", "market_phase",
    )
    for key in fields:
        _field(body, key, expected.get(key), ("conclusion",), required=True)
    _field(body, "risks", expected.get("risks", []), ("conclusion",), required=True)
    for actual_key, typed_key in (("trigger_upgrade", "trigger_upgrade"), ("trigger_downgrade", "trigger_downgrade"), ("no_go_actions", "no_go"), ("missing_inputs", "missing")):
        _field(body, actual_key, expected.get(typed_key, []), ("conclusion",), required=True)
    for key, value in body.items():
        if key not in {"result_id", "macro_result_id", *fields, "risks", "trigger_upgrade", "trigger_downgrade", "no_go_actions", "missing_inputs"}:
            _reject_numeric_metadata(value, ("conclusion", key))


def _validate_snapshot_body(session: Session, *, result_id: str, document_kind: str, body: Any) -> None:
    if not isinstance(body, Mapping):
        raise MacroServingError("invalid_body", "legacy macro JSON must be an object")
    typed = load_macro_result(session, result_id)
    if typed is None:
        raise MacroServingError("result_missing", "typed macro result does not exist")
    markers = _identity_markers(body)
    if not markers or any(marker != result_id for marker in markers):
        raise MacroServingError("identity_mismatch", "legacy document identity must identify its exact typed result")
    if document_kind == "conclusion":
        _validate_legacy_conclusion(body, typed)
    else:
        _validate_legacy_snapshot(body, typed)


def _validate_liquidity_projection_value(actual: Any, expected: Any, path: tuple[str, ...]) -> None:
    """Compare a stored liquidity view with the pure typed projection.

    The projection contains Decimal/date values while JSON transport contains
    strings/numbers.  Reuse the existing scalar comparison rules so transport
    normalization is allowed, but every field, list member and exact source
    binding remains required and no extra numeric authority can be inserted.
    """

    if isinstance(expected, Mapping):
        if not isinstance(actual, Mapping):
            _mismatch(path, "liquidity view object is not a mapping")
        if set(actual) != set(expected):
            _mismatch(path, "liquidity view fields differ from typed projection")
        for key, value in expected.items():
            _validate_liquidity_projection_value(actual[key], value, (*path, str(key)))
        return
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            _mismatch(path, "liquidity view list differs from typed projection")
        for index, value in enumerate(expected):
            _validate_liquidity_projection_value(actual[index], value, (*path, str(index)))
        return
    # The legacy document validator permits a small float transport rounding
    # window.  A new liquidity view is a typed numeric projection, so retain
    # exact Decimal equality (trailing zero scale is harmless) instead of
    # accepting a changed financial value within that window.
    if isinstance(expected, (Decimal, int, float)) and not isinstance(expected, bool):
        actual_number = _json_number(actual)
        expected_number = _json_number(expected)
        if actual_number is None or expected_number is None or actual_number != expected_number:
            _mismatch(path, "numeric value differs from typed projection")
        return
    _same_scalar(actual, expected, path)


def _validate_liquidity_view(session: Session, *, result_id: str, body: Any) -> None:
    if not isinstance(body, Mapping):
        raise MacroServingError("invalid_body", "liquidity view must be an object")
    typed = load_macro_result(session, result_id)
    if typed is None:
        raise MacroServingError("result_missing", "typed macro result does not exist")
    markers = _identity_markers(body)
    if not markers or any(marker != result_id for marker in markers):
        raise MacroServingError("identity_mismatch", "liquidity view identity must identify its exact typed result")
    try:
        expected = build_liquidity_projection(typed)
    except (TypeError, ValueError, KeyError) as exc:
        raise MacroServingError("identity_mismatch", "typed macro result cannot produce liquidity view") from exc
    _validate_liquidity_projection_value(body, expected, ("liquidity",))


def _document_content(session: Session, *, result_id: str, document_kind: str, body: Any, content_type: str) -> str:
    if document_kind not in DOCUMENT_KINDS:
        raise MacroServingError("invalid_document_kind", f"unsupported macro document kind: {document_kind}")
    if document_kind in JSON_DOCUMENT_KINDS:
        if not content_type.startswith("application/json"):
            raise MacroServingError("invalid_content_type", "JSON macro documents require application/json")
        body_text, decoded = _json_body(body)
        if document_kind == LIQUIDITY_VIEW_KIND:
            _validate_liquidity_view(session, result_id=result_id, body=decoded)
        else:
            _validate_snapshot_body(session, result_id=result_id, document_kind=document_kind, body=decoded)
        return body_text
    if not content_type.startswith("text/markdown"):
        raise MacroServingError("invalid_content_type", "macro reports require a Markdown content type")
    return _markdown_body(body)


def read_macro_document(
    session: Session,
    *,
    result_id: str,
    document_kind: str,
    template_version: str | None = None,
):
    """Read an exact template or the newest kind; never render/read a file."""

    if document_kind not in DOCUMENT_KINDS:
        raise MacroServingError("invalid_document_kind", f"unsupported macro document kind: {document_kind}")
    if template_version is not None:
        template_version = _text(template_version, "template_version")
    conditions = [
        MacroServingDocument.result_id == result_id,
        MacroServingDocument.document_kind == document_kind,
    ]
    if template_version is not None:
        conditions.append(MacroServingDocument.template_version == template_version)
    with session.no_autoflush:
        document = session.scalar(
            select(MacroServingDocument)
            .where(*conditions)
            .order_by(
                MacroServingDocument.generated_at.desc(),
                MacroServingDocument.id.desc(),
            )
            .execution_options(populate_existing=True)
        )
    if document is None:
        return None
    if sha256(document.body_text.encode("utf-8")).hexdigest() != document.content_sha256:
        raise MacroServingError("document_hash_mismatch", "stored macro document hash does not match its body")
    if document_kind in JSON_DOCUMENT_KINDS:
        if not document.content_type.startswith("application/json"):
            raise MacroServingError("document_identity_mismatch", "JSON document content type is invalid")
        _, decoded = _json_body(document.body_text)
        if document_kind == LIQUIDITY_VIEW_KIND:
            _validate_liquidity_view(session, result_id=result_id, body=decoded)
        else:
            _validate_snapshot_body(session, result_id=result_id, document_kind=document_kind, body=decoded)
    return document


def persist_macro_document(
    session: Session,
    *,
    result_id: str,
    document_kind: str,
    body: Any,
    content_type: str,
    template_version: str,
    generated_at: datetime,
):
    """Insert one immutable document without committing the caller transaction."""

    result_id = _text(result_id, "result_id")
    document_kind = _text(document_kind, "document_kind")
    content_type = _text(content_type, "content_type")
    template_version = _text(template_version, "template_version")
    generated_at = _aware(generated_at, "generated_at")
    with session.no_autoflush:
        if session.get(MacroResult, result_id) is None:
            raise MacroServingError("result_missing", "typed macro result does not exist")
    body_text = _document_content(
        session,
        result_id=result_id,
        document_kind=document_kind,
        body=body,
        content_type=content_type,
    )
    digest = sha256(body_text.encode("utf-8")).hexdigest()
    values = {
        "result_id": result_id,
        "document_kind": document_kind,
        "body_text": body_text,
        "content_type": content_type,
        "template_version": template_version,
        "content_sha256": digest,
    }
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise MacroServingError("unsupported_backend", f"unsupported macro serving backend: {dialect}")
    with session.no_autoflush:
        session.execute(
            insert(MacroServingDocument)
            .values(id=str(uuid4()), generated_at=generated_at, **values)
            .on_conflict_do_nothing(
                index_elements=["result_id", "document_kind", "template_version"]
            )
        )
        document = session.scalar(
            select(MacroServingDocument).where(
                MacroServingDocument.result_id == result_id,
                MacroServingDocument.document_kind == document_kind,
                MacroServingDocument.template_version == template_version,
            ).execution_options(populate_existing=True)
        )
    if document is None:
        raise MacroServingConflict("document_missing_after_insert", "macro document insert was not visible")
    if any(getattr(document, key) != value for key, value in values.items()):
        raise MacroServingConflict("document_identity_mismatch", "immutable macro document conflict")
    return document


def persist_liquidity_view(
    session: Session,
    *,
    result_id: str,
    view: Mapping[str, Any],
    generated_at: datetime,
):
    """Persist one immutable liquidity projection for an exact MacroResult."""

    return persist_macro_document(
        session,
        result_id=result_id,
        document_kind=LIQUIDITY_VIEW_KIND,
        body=view,
        content_type="application/json",
        template_version=LIQUIDITY_VIEW_VERSION,
        generated_at=generated_at,
    )


def read_liquidity_view_document(
    session: Session,
    *,
    result_id: str,
):
    """Read and strictly validate the stored liquidity document."""

    return read_macro_document(
        session,
        result_id=result_id,
        document_kind=LIQUIDITY_VIEW_KIND,
        template_version=LIQUIDITY_VIEW_VERSION,
    )


def read_liquidity_view(
    session: Session,
    *,
    result_id: str,
) -> dict[str, Any] | None:
    """Return only the validated JSON body, never a filesystem fallback."""

    document = read_liquidity_view_document(session, result_id=result_id)
    return document.body if document is not None else None


def _require_alias(session: Session, *, alias_kind: str, alias_value: str, result_id: str) -> None:
    row = session.scalar(
        select(MacroResultAlias).where(
            MacroResultAlias.alias_kind == alias_kind,
            MacroResultAlias.alias_value == alias_value,
        )
    )
    if row is None or row.result_id != result_id:
        raise MacroPublicationConflict("alias_mismatch", f"{alias_kind} alias does not identify result")


def _ready_documents(session: Session, *, channel: str, result_id: str) -> None:
    # A market event is the observation snapshot contract; a conclusion alone
    # cannot make the complete market document readable.  Research can expose
    # either pre-generated report form while keeping the exact result parent.
    # Research facts remain readable when narrative rendering is absent; the
    # report endpoint applies its own exact Markdown-document requirement.
    required_kinds = (frozenset({"snapshot"}),)
    allowed_kinds = set().union(*required_kinds)
    documents = session.scalars(
        select(MacroServingDocument).where(
            MacroServingDocument.result_id == result_id,
            MacroServingDocument.document_kind.in_(allowed_kinds),
        ).order_by(MacroServingDocument.generated_at.desc(), MacroServingDocument.id.desc())
    ).all()
    valid_kinds: set[str] = set()
    for document in documents:
        digest = sha256(document.body_text.encode("utf-8")).hexdigest()
        if digest != document.content_sha256:
            continue
        if document.document_kind in JSON_DOCUMENT_KINDS:
            if not document.content_type.startswith("application/json"):
                continue
            try:
                _, decoded = _json_body(document.body_text)
                _validate_snapshot_body(
                    session,
                    result_id=result_id,
                    document_kind=document.document_kind,
                    body=decoded,
                )
            except MacroServingError:
                continue
        valid_kinds.add(document.document_kind)
    if not all(any(kind in valid_kinds for kind in choices) for choices in required_kinds):
        raise MacroPublicationConflict("document_not_ready", "publication has no exact validated prepared document")


def _validate_publication_ready(session: Session, values: Mapping[str, Any]) -> None:
    result_id = values.get("result_id")
    if not result_id:
        raise MacroPublicationConflict("result_missing", "ready publication requires result_id")
    result = session.get(MacroResult, result_id)
    if result is None:
        raise MacroPublicationConflict("result_missing", "publication result does not exist")
    if result.asset != values["asset"] or result.trade_date != values["trade_date"]:
        raise MacroPublicationConflict("identity_mismatch", "publication asset/trade_date does not match typed result")
    # A market document can be available even when the result is not
    # eligible for trading/research.  Publication validates the parent as an
    # exact stored result but intentionally does not require publishable=True.
    if values["channel"] == "market":
        feature_id = values.get("feature_snapshot_id")
        if feature_id:
            _require_alias(session, alias_kind="feature", alias_value=feature_id, result_id=result_id)
    else:
        research_id = values.get("research_snapshot_id")
        report_id = values.get("research_report_id")
        if research_id:
            _require_alias(session, alias_kind="research", alias_value=research_id, result_id=result_id)
        if report_id:
            _require_alias(session, alias_kind="research", alias_value=report_id, result_id=result_id)
    _require_alias(session, alias_kind="run", alias_value=values["run_id"], result_id=result_id)
    _ready_documents(session, channel=values["channel"], result_id=result_id)


def _revalidate_publication_event(session: Session, event: MacroPublication) -> None:
    """Revalidate a selected ready event without selecting a fallback event."""

    if event.status != "ready":
        return
    result = session.get(MacroResult, event.result_id) if event.result_id else None
    if result is None:
        raise MacroPublicationConflict("result_missing", "ready publication result does not exist")
    try:
        event_cutoff = _aware(event.analysis_cutoff, "analysis_cutoff")
        result_cutoff = _aware(result.analysis_cutoff, "result.analysis_cutoff")
    except MacroServingError as exc:
        raise MacroPublicationConflict(exc.reason, str(exc)) from exc
    if event_cutoff != result_cutoff:
        raise MacroPublicationConflict(
            "identity_mismatch",
            "publication analysis_cutoff does not match typed result",
        )
    _validate_publication_ready(
        session,
        {
            "channel": event.channel,
            "asset": event.asset,
            "trade_date": event.trade_date,
            "run_id": event.run_id,
            "analysis_cutoff": event_cutoff,
            "status": event.status,
            "result_id": event.result_id,
            "feature_snapshot_id": event.feature_snapshot_id,
            "research_snapshot_id": event.research_snapshot_id,
            "research_report_id": event.research_report_id,
        },
    )


def persist_macro_publication(
    session: Session,
    *,
    channel: str,
    asset: str,
    trade_date: date,
    run_id: str,
    requested_at: datetime,
    analysis_cutoff: datetime,
    status: str,
    result_id: str | None = None,
    feature_snapshot_id: str | None = None,
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
    reason: str | None = None,
):
    """Append one publication event without committing the caller transaction."""

    if channel not in PUBLICATION_CHANNELS:
        raise MacroPublicationConflict("invalid_channel", "channel must be market or research")
    if status not in PUBLICATION_STATUSES:
        raise MacroPublicationConflict("invalid_status", "invalid macro publication status")
    if not isinstance(trade_date, date) or isinstance(trade_date, datetime):
        raise MacroPublicationConflict("invalid_trade_date", "trade_date must be a date")
    values: dict[str, Any] = {
        "channel": channel,
        "asset": _text(asset, "asset"),
        "trade_date": trade_date,
        "run_id": _text(run_id, "run_id"),
        "requested_at": _aware(requested_at, "requested_at"),
        "analysis_cutoff": _aware(analysis_cutoff, "analysis_cutoff"),
        "status": status,
        "result_id": _text(result_id, "result_id", nullable=True),
        "feature_snapshot_id": _text(feature_snapshot_id, "feature_snapshot_id", nullable=True),
        "research_snapshot_id": _text(research_snapshot_id, "research_snapshot_id", nullable=True),
        "research_report_id": _text(research_report_id, "research_report_id", nullable=True),
        "reason": _text(reason, "reason", nullable=True),
    }
    if status in {"failed", "unavailable"} and not values["reason"]:
        raise MacroPublicationConflict("reason_required", "failed/unavailable publication requires reason")
    if status == "ready":
        _validate_publication_ready(session, values)
    event = MacroPublication(id=str(uuid4()), **values)
    session.add(event)
    session.flush([event])
    return event


def read_macro_publication(
    session: Session,
    *,
    channel: str,
    asset: str,
    run_id: str | None = None,
    research_snapshot_id: str | None = None,
    trade_date: date | None = None,
):
    """Read publication status without falling back to an older event/result."""

    if channel not in PUBLICATION_CHANNELS:
        raise MacroPublicationConflict("invalid_channel", "channel must be market or research")
    if run_id is not None and research_snapshot_id is not None:
        raise MacroPublicationConflict("ambiguous_parent", "run_id and research_snapshot_id are mutually exclusive")
    conditions = [MacroPublication.channel == channel, MacroPublication.asset == asset]
    if trade_date is not None:
        if not isinstance(trade_date, date) or isinstance(trade_date, datetime):
            raise MacroPublicationConflict("invalid_trade_date", "trade_date must be a date")
        conditions.append(MacroPublication.trade_date == trade_date)
    if run_id is not None:
        conditions.append(MacroPublication.run_id == run_id)
    if research_snapshot_id is not None:
        if channel != "research":
            raise MacroPublicationConflict("ambiguous_parent", "research parent requires research channel")
        conditions.append(MacroPublication.research_snapshot_id == research_snapshot_id)
    # Select the newest request/business date before inspecting status.  This
    # deliberately returns a latest failed/unavailable event instead of an
    # older ready row.
    with session.no_autoflush:
        event = session.scalar(
            select(MacroPublication)
            .where(*conditions)
            .order_by(
                MacroPublication.trade_date.desc(),
                MacroPublication.requested_at.desc(),
                MacroPublication.event_seq.desc(),
            )
            .execution_options(populate_existing=True)
        )
    if event is not None:
        _revalidate_publication_event(session, event)
    return event


# Compatibility verbs used by the surrounding read-model code.
get_macro_document = read_macro_document
put_macro_document = persist_macro_document
get_macro_publication = read_macro_publication
