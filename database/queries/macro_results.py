"""Repository for immutable typed macro results.

The caller supplies already-computed outputs and exact ``MacroFact`` IDs.  This
module validates those IDs and writes typed rows; it never searches for a
latest fact, reads files, computes a feature, commits, or publishes a head.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.macro_results import (
    MacroCompatibilityBranch,
    MacroConclusionItem,
    MacroConclusionResult,
    MacroGrowthResult,
    MacroGrowthListItem,
    MacroGrowthSummary,
    MacroIndicatorComponent,
    MacroIndicatorResult,
    MacroInflationAssessment,
    MacroInflationLimitation,
    MacroInflationResult,
    MacroInflationSummary,
    MacroOutputNode,
    MacroResult,
    MacroResultAlias,
    MacroResultInput,
)
from database.models.warehouse import DateDimension, MacroFact, MetricDimension, SourceDimension


INDICATOR_SYMBOLS = frozenset(
    "ON_RRP_USAGE ON_RRP_AWARD_RATE TGA TGA_WEEKLY_AVERAGE RESERVES WALCL "
    "SOFR EFFR IORB SOFR_MINUS_IORB EFFR_MINUS_IORB US03M US02Y US05Y US10Y US30Y "
    "REAL5Y T10YIE REAL10Y REAL30Y BROAD_DOLLAR BREAKEVEN_5Y BREAKEVEN_10Y "
    "FORWARD_5Y5Y REAL_10Y YIELD_SPREAD_10Y_2Y YIELD_SPREAD_2Y_3M "
    "YIELD_SPREAD_30Y_10Y DXY HY_OAS WTI_SPOT BRENT_SPOT DIESEL_GULF_SPOT "
    "GASOLINE_GULF_SPOT VIX CPI PPI PPI_ALL_COMMODITIES PCE JOLTS INITIAL_CLAIMS "
    "ISM_MANUFACTURING GDP_NOW".split()
)
INFLATION_SERIES = frozenset(
    "headline_cpi core_cpi headline_cpi_nsa core_cpi_nsa headline_pce core_pce "
    "ppi_final_demand energy food shelter rent owners_equivalent_rent core_goods "
    "services_ex_energy".split()
)
GROWTH_SYMBOLS = frozenset(
    ("GDP_NOW", "ISM_MANUFACTURING", "ISM_SERVICES", "ISM_SERVICES_PRICES")
)
COMPATIBILITY_BRANCHES = frozenset(("employment", "official_etf", "cot", "cot_reports"))
INDICATOR_FACT_SYMBOLS = {
    "ON_RRP_USAGE": ("RRPONTSYD",), "ON_RRP_AWARD_RATE": ("RRPONTSYAWARD",),
    "TGA": ("TGA",), "TGA_WEEKLY_AVERAGE": ("WTREGEN",), "RESERVES": ("WRESBAL",),
    "WALCL": ("WALCL",), "SOFR": ("SOFR",), "EFFR": ("EFFR",), "IORB": ("IORB",),
    "SOFR_MINUS_IORB": ("SOFR", "IORB"), "EFFR_MINUS_IORB": ("EFFR", "IORB"),
    "US03M": ("DGS3MO",), "US02Y": ("DGS2",), "US05Y": ("DGS5",),
    "US10Y": ("DGS10",), "US30Y": ("DGS30",), "REAL5Y": ("DFII5",),
    "T10YIE": ("T10YIE",), "REAL10Y": ("DFII10",), "REAL30Y": ("DFII30",),
    "BROAD_DOLLAR": ("DTWEXBGS",), "BREAKEVEN_5Y": ("T5YIE",),
    "BREAKEVEN_10Y": ("T10YIE",), "FORWARD_5Y5Y": ("T5YIFR",),
    "REAL_10Y": ("DGS10", "T10YIE"), "YIELD_SPREAD_10Y_2Y": ("DGS10", "DGS2"),
    "YIELD_SPREAD_2Y_3M": ("DGS2", "DGS3MO"),
    "YIELD_SPREAD_30Y_10Y": ("DGS30", "DGS10"), "DXY": ("DXY",),
    "HY_OAS": ("BAMLH0A0HYM2",), "WTI_SPOT": ("DCOILWTICO",),
    "BRENT_SPOT": ("DCOILBRENTEU",), "DIESEL_GULF_SPOT": ("DDFUELUSGULF",),
    "GASOLINE_GULF_SPOT": ("DGASUSGULF",), "VIX": ("VIXCLS",),
    "CPI": ("CPIAUCSL",), "PPI": ("PPIFIS",), "PPI_ALL_COMMODITIES": ("PPIACO",),
    "PCE": ("PCEPI",), "JOLTS": ("JTSJOL",), "INITIAL_CLAIMS": ("ICSA",),
    "ISM_MANUFACTURING": ("ISM_MANUFACTURING",), "GDP_NOW": (),
}
INDICATOR_COMPONENT_VERSIONS = {
    "REAL_10Y": "real10y_components.v1",
    "SOFR_MINUS_IORB": "policy_corridor_components.v1",
    "EFFR_MINUS_IORB": "policy_corridor_components.v1",
}


class MacroResultConflict(ValueError):
    pass


class MacroResultShapeError(ValueError):
    pass


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    raise MacroResultShapeError(f"{name} must be a mapping")


def _strict_text(value: Any, name: str, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value or value != value.strip():
        raise MacroResultShapeError(f"{name} must be a non-empty untrimmed string")
    return value


def _date(value: Any, name: str, *, nullable: bool = False) -> date | None:
    if value is None and nullable:
        return None
    if isinstance(value, datetime):
        raise MacroResultShapeError(f"{name} must be a date, not a datetime")
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise MacroResultShapeError(f"{name} must be an ISO date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise MacroResultShapeError(f"{name} must be an ISO date") from exc
    if parsed.isoformat() != value:
        raise MacroResultShapeError(f"{name} must use canonical ISO date form")
    return parsed


def _timestamp(value: Any, name: str, *, nullable: bool = False) -> datetime | None:
    if value is None and nullable:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise MacroResultShapeError(f"{name} must be an ISO timestamp") from exc
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise MacroResultShapeError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def _number(value: Any, name: str, *, nullable: bool = False) -> Decimal | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool):
        raise MacroResultShapeError(f"{name} cannot be boolean")
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise MacroResultShapeError(f"{name} must be numeric") from exc
    if not parsed.is_finite():
        raise MacroResultShapeError(f"{name} must be finite")
    if parsed == 0:
        return Decimal(0)
    if parsed.adjusted() >= 26:
        raise MacroResultShapeError(f"{name} exceeds Numeric(38,12) precision")
    # Decimal's ambient context defaults to 28 significant digits. Preserve
    # the database precision during both quantization and normalization.
    # Leave room for a rounding carry, then check it against the column limit.
    with localcontext() as context:
        context.prec = 40
        if parsed.as_tuple().exponent < -12:
            parsed = parsed.quantize(Decimal("0.000000000001"), rounding=ROUND_HALF_EVEN)
        if parsed.adjusted() >= 26:
            raise MacroResultShapeError(f"{name} exceeds Numeric(38,12) precision")
        return Decimal(0) if parsed == 0 else parsed.normalize()


def _decimal_text(value: Decimal) -> str:
    return format(value, "f")


def _json_value(value: Any, name: str) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        _number(value, name)
        return value
    if isinstance(value, Decimal):
        numeric = _number(value, name)
        if numeric == numeric.to_integral_value():
            return int(numeric)
        return float(numeric)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item, f"{name}.{key}") for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_json_value(item, f"{name}[{index}]") for index, item in enumerate(value)]
    raise MacroResultShapeError(f"{name} contains an unsupported value")


def _canonical(value: Any) -> str:
    def encode(item: Any) -> Any:
        if isinstance(item, Decimal):
            return {"$decimal": _decimal_text(_number(item, "canonical decimal"))}
        if isinstance(item, datetime):
            return {"$datetime": item.astimezone(UTC).isoformat().replace("+00:00", "Z")}
        if isinstance(item, date):
            return {"$date": item.isoformat()}
        if isinstance(item, Mapping):
            return {str(key): encode(val) for key, val in sorted(item.items())}
        if isinstance(item, (list, tuple)):
            return [encode(val) for val in item]
        return item

    return json.dumps(encode(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _normalize_indicators(value: Any) -> dict[str, dict[str, Any]]:
    raw = _mapping(value or {}, "indicators")
    result: dict[str, dict[str, Any]] = {}
    for map_key, item in raw.items():
        row = _mapping(item, f"indicator {map_key}")
        symbol = _strict_text(row.get("symbol", map_key), "indicator symbol")
        if symbol != map_key or symbol not in INDICATOR_SYMBOLS:
            raise MacroResultShapeError(f"unsupported or mismatched indicator symbol: {symbol}")
        normalized = {
            "symbol": symbol,
            "date": _date(row.get("date"), f"{symbol}.date"),
            "value": _number(row.get("value"), f"{symbol}.value"),
            "daily_change": _number(row.get("daily_change"), f"{symbol}.daily_change", nullable=True),
            "weekly_change": _number(row.get("weekly_change"), f"{symbol}.weekly_change", nullable=True),
            "monthly_change": _number(row.get("monthly_change"), f"{symbol}.monthly_change", nullable=True),
            "unit": _strict_text(row.get("unit", ""), f"{symbol}.unit", nullable=False) if row.get("unit") else "",
            "label": str(row.get("label") or ""),
            "direction_note": str(row.get("direction_note") or ""),
            "derivation_version": _strict_text(
                row.get("derivation_version"), f"{symbol}.derivation_version", nullable=True
            ),
            "previous_date": _date(row.get("previous_date"), f"{symbol}.previous_date", nullable=True),
            "previous_value": _number(row.get("previous_value"), f"{symbol}.previous_value", nullable=True),
            "weekly_anchor_date": _date(
                row.get("weekly_anchor_date"), f"{symbol}.weekly_anchor_date", nullable=True
            ),
            "weekly_anchor_value": _number(
                row.get("weekly_anchor_value"), f"{symbol}.weekly_anchor_value", nullable=True
            ),
            "monthly_anchor_date": _date(
                row.get("monthly_anchor_date"), f"{symbol}.monthly_anchor_date", nullable=True
            ),
            "monthly_anchor_value": _number(
                row.get("monthly_anchor_value"), f"{symbol}.monthly_anchor_value", nullable=True
            ),
            "components": [],
        }
        for ordinal, component in enumerate(row.get("components") or ()):
            component = _mapping(component, f"{symbol}.components[{ordinal}]")
            normalized["components"].append(
                {
                    "source_symbol": _strict_text(component.get("source_symbol"), "component source_symbol"),
                    "date": _date(component.get("date"), "component date"),
                    "value": _number(component.get("value"), "component value"),
                }
            )
        for date_key, value_key in (
            ("previous_date", "previous_value"),
            ("weekly_anchor_date", "weekly_anchor_value"),
            ("monthly_anchor_date", "monthly_anchor_value"),
        ):
            if (normalized[date_key] is None) != (normalized[value_key] is None):
                raise MacroResultShapeError(f"{symbol} {date_key}/{value_key} must be provided together")
        result[symbol] = normalized
    return result


def _normalize_inflation(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    raw = _mapping(value, "inflation")
    series: dict[str, dict[str, Any]] = {}
    for key, item in _mapping(raw.get("series") or {}, "inflation.series").items():
        if key not in INFLATION_SERIES:
            raise MacroResultShapeError(f"unsupported inflation series: {key}")
        row = _mapping(item, f"inflation.{key}")
        series[key] = {
            "series_key": key,
            "status": _strict_text(row.get("status"), f"inflation.{key}.status"),
            "reason": _strict_text(row.get("reason"), f"inflation.{key}.reason", nullable=True),
            "symbol": _strict_text(row.get("symbol"), f"inflation.{key}.symbol"),
            "observation_date": _date(row.get("observation_date"), f"inflation.{key}.date", nullable=True),
            "level": _number(row.get("level"), f"inflation.{key}.level", nullable=True),
            "adjustment": _strict_text(row.get("adjustment"), f"inflation.{key}.adjustment", nullable=True),
            "mom_pct": _number(row.get("mom_pct"), f"inflation.{key}.mom_pct", nullable=True),
            "yoy_pct": _number(row.get("yoy_pct"), f"inflation.{key}.yoy_pct", nullable=True),
            "yoy_basis": _strict_text(row.get("yoy_basis"), f"inflation.{key}.yoy_basis", nullable=True),
            "saar_3m_pct": _number(row.get("saar_3m_pct"), f"inflation.{key}.saar_3m_pct", nullable=True),
            "saar_6m_pct": _number(row.get("saar_6m_pct"), f"inflation.{key}.saar_6m_pct", nullable=True),
            "previous_saar_3m_pct": _number(
                row.get("previous_saar_3m_pct"), f"inflation.{key}.previous_saar_3m_pct", nullable=True
            ),
            "momentum": _strict_text(row.get("momentum"), f"inflation.{key}.momentum", nullable=True),
            "formula": _strict_text(row.get("formula"), f"inflation.{key}.formula", nullable=True),
        }
    assessments = {}
    for key in ("surprise", "ppi_pce_mapping"):
        row = _mapping(raw.get(key) or {"status": "unavailable", "reason": "not_provided"}, f"inflation.{key}")
        assessments[key] = {
            "status": _strict_text(row.get("status"), f"inflation.{key}.status"),
            "reason": _strict_text(row.get("reason"), f"inflation.{key}.reason", nullable=True),
        }
    return {
        "schema_version": _strict_text(raw.get("schema_version"), "inflation.schema_version"),
        "as_of": _timestamp(raw.get("as_of"), "inflation.as_of"),
        "inflation_type": _strict_text(raw.get("inflation_type"), "inflation.inflation_type", nullable=True),
        "series": series,
        "assessments": assessments,
        "limitations": [str(item) for item in (raw.get("limitations") or ())],
    }


def _normalize_growth(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    raw = _mapping(value, "growth")
    health = _mapping(raw.get("collector_health") or {}, "growth.collector_health")
    metrics: dict[str, dict[str, Any]] = {}
    for key, item in _mapping(raw.get("metrics") or {}, "growth.metrics").items():
        row = _mapping(item, f"growth.{key}")
        symbol = _strict_text(row.get("symbol", key), "growth symbol")
        if symbol != key or symbol not in GROWTH_SYMBOLS:
            raise MacroResultShapeError(f"unsupported or mismatched growth symbol: {symbol}")
        source_key = _strict_text(row.get("source_key"), f"growth.{symbol}.source_key", nullable=True)
        source_health = _mapping(health.get(source_key) or {}, f"growth.health.{source_key}")
        source_ref = _mapping(row.get("source_ref") or {}, f"growth.{symbol}.source_ref")
        merged = {**source_ref, **source_health}
        metrics[symbol] = {
            "symbol": symbol,
            "label": str(row.get("label") or ""),
            "status": _strict_text(row.get("status"), f"growth.{symbol}.status"),
            "reason": _strict_text(row.get("reason"), f"growth.{symbol}.reason", nullable=True),
            "value": _number(row.get("value"), f"growth.{symbol}.value", nullable=True),
            "unit": str(row.get("unit") or ""),
            "observation_date": _date(row.get("observation_date"), f"growth.{symbol}.observation_date", nullable=True),
            "reference_period": _strict_text(row.get("reference_period"), f"growth.{symbol}.reference_period", nullable=True),
            "previous_reference_period": _strict_text(
                row.get("previous_reference_period"), f"growth.{symbol}.previous_reference_period", nullable=True
            ),
            "previous_value": _number(row.get("previous_value"), f"growth.{symbol}.previous_value", nullable=True),
            "change": _number(row.get("change"), f"growth.{symbol}.change", nullable=True),
            "release_date": _date(row.get("release_date"), f"growth.{symbol}.release_date", nullable=True),
            "release_time": _strict_text(row.get("release_time"), f"growth.{symbol}.release_time", nullable=True),
            "release_time_precision": _strict_text(
                merged.get("release_time_precision"), f"growth.{symbol}.release_time_precision", nullable=True
            ),
            "source_key": source_key,
            "collector_status": _strict_text(merged.get("collector_status"), "collector_status", nullable=True),
            "source_staleness": _strict_text(merged.get("staleness"), "staleness", nullable=True),
            "expected_freshness": _strict_text(merged.get("expected_freshness"), "expected_freshness", nullable=True),
            "expected_release_date": _date(merged.get("expected_release_date"), "expected_release_date", nullable=True),
            "expected_release_time": _strict_text(merged.get("expected_release_time"), "expected_release_time", nullable=True),
            "expected_release_timezone": _strict_text(
                merged.get("expected_release_timezone"), "expected_release_timezone", nullable=True
            ),
            "actual_latest_date": _date(merged.get("actual_latest_date"), "actual_latest_date", nullable=True),
            "official_latest_date": _date(merged.get("official_latest_date"), "official_latest_date", nullable=True),
            "source": _strict_text(merged.get("source"), "source", nullable=True),
            "source_url": _strict_text(merged.get("source_url"), "source_url", nullable=True),
            "raw_path": _strict_text(merged.get("raw_path"), "raw_path", nullable=True),
            "source_retrieved_at": _timestamp(merged.get("retrieved_at"), "retrieved_at", nullable=True),
        }
    unavailable = [
        _strict_text(item, "growth.unavailable_symbols")
        for item in (raw.get("unavailable_symbols") or ())
    ]
    warnings = [_strict_text(item, "growth.warnings") for item in (raw.get("warnings") or ())]
    return {
        "as_of": _date(raw.get("as_of"), "growth.as_of"),
        "status": _strict_text(raw.get("status", "partial"), "growth.status"),
        "unavailable_symbols": unavailable,
        "warnings": warnings,
        "metrics": metrics,
    }


def _normalize_conclusion(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    raw = _mapping(value, "conclusion")
    fields = (
        "bias", "state", "quantity_layer", "price_layer", "dollar_layer", "action",
        "action_priority", "reasoning", "market_phase",
    )
    result = {field: _strict_text(raw.get(field), f"conclusion.{field}") for field in fields}
    result["as_of"] = _date(raw.get("as_of"), "conclusion.as_of")
    result["legacy_audit"] = True
    result["grants_current_eligibility"] = False
    result["grants_trading_permission"] = False
    result["risks"] = []
    for risk in raw.get("risks") or ():
        risk = _mapping(risk, "conclusion risk")
        result["risks"].append({
            "title": _strict_text(risk.get("title"), "risk.title"),
            "detail": _strict_text(risk.get("detail"), "risk.detail"),
        })
    for source, target in (
        ("trigger_upgrade", "trigger_upgrade"),
        ("trigger_downgrade", "trigger_downgrade"),
        ("no_go_actions", "no_go"),
        ("missing_inputs", "missing"),
    ):
        result[target] = [_strict_text(item, f"conclusion.{source}") for item in (raw.get(source) or ())]
    return result


def _normalize_compatibility(value: Any) -> dict[str, Any]:
    raw = _mapping(value or {}, "compatibility")
    if set(raw) - COMPATIBILITY_BRANCHES:
        raise MacroResultShapeError(
            "only employment, official_etf, cot and cot_reports compatibility branches are allowed"
        )
    if "cot" in raw and "cot_reports" in raw:
        raise MacroResultShapeError("cot and cot_reports aliases cannot both be supplied")
    return {key: _json_value(raw[key], f"compatibility.{key}") for key in sorted(raw)}


def _fact_binding(session: Session, raw: Any) -> dict[str, Any]:
    item = _mapping(raw, "input")
    kind = _strict_text(item.get("output_kind"), "input.output_kind")
    key = _strict_text(item.get("output_key"), "input.output_key")
    role = _strict_text(item.get("role"), "input.role")
    value_field = item.get("value_field", "value")
    if value_field not in {"value", "previous_value"}:
        raise MacroResultShapeError("input.value_field must be value or previous_value")
    if value_field == "previous_value" and (kind != "growth" or role != "previous" or key not in GROWTH_SYMBOLS):
        raise MacroResultShapeError(
            "input.previous_value is only valid for a growth previous binding"
        )
    ordinal = item.get("ordinal")
    if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 0:
        raise MacroResultShapeError("input.ordinal must be a non-negative integer")
    fact_id = item.get("macro_fact_id", item.get("fact_id"))
    if isinstance(fact_id, bool) or not isinstance(fact_id, int):
        raise MacroResultShapeError("input.macro_fact_id must be an integer")
    version = _strict_text(item.get("version_sha256"), "input.version_sha256")
    fact = session.get(MacroFact, fact_id)
    if fact is None:
        raise MacroResultShapeError(f"MacroFact {fact_id} does not exist")
    if fact.version_sha256 != version:
        raise MacroResultShapeError(f"MacroFact {fact_id} version_sha256 mismatch")
    metric = session.get(MetricDimension, fact.metric_id)
    date_row = session.get(DateDimension, fact.date_key)
    if metric is None or date_row is None:
        raise MacroResultShapeError(f"MacroFact {fact_id} has incomplete dimensions")
    source = session.get(SourceDimension, metric.source_id)
    if source is None:
        raise MacroResultShapeError(f"MacroFact {fact_id} has no source dimension")
    if value_field == "previous_value":
        if fact.previous_value is None or not fact.previous_reference_period:
            raise MacroResultShapeError(
                f"MacroFact {fact_id} has no typed previous_value/reference_period"
            )
        fact_value = fact.previous_value
    else:
        fact_value = fact.value
        if fact_value is None:
            raise MacroResultShapeError(f"MacroFact {fact_id} has no typed value")
    resolved = {
        "output_kind": kind,
        "output_key": key,
        "role": role,
        "ordinal": ordinal,
        "macro_fact_id": fact.id,
        "value_field": value_field,
        "version_sha256": fact.version_sha256,
        "metric_symbol": metric.symbol,
        "source_key": source.source_key,
        "observation_date": date_row.date,
        "reference_period": fact.reference_period,
        "previous_reference_period": fact.previous_reference_period,
        "source_record_id": fact.source_record_id,
        "raw_artifact_id": fact.raw_artifact_id,
        "source_url": fact.source_url,
        "retrieved_at": fact.retrieved_at,
        "_fact_value": fact_value,
    }
    validators = {
        "metric_symbol": str,
        "source_key": str,
        "observation_date": lambda value: _date(value, "input.observation_date"),
        "reference_period": str,
        "previous_reference_period": str,
        "source_record_id": str,
        "raw_artifact_id": str,
        "source_url": str,
        "retrieved_at": lambda value: _timestamp(value, "input.retrieved_at"),
    }
    for field, converter in validators.items():
        if field not in item:
            continue
        provided = None if item[field] is None else converter(item[field])
        if provided != resolved[field]:
            raise MacroResultShapeError(f"MacroFact {fact_id} {field} mismatch")
    return resolved


def _output_keys(indicators, inflation, growth, conclusion) -> set[tuple[str, str]]:
    keys = {("indicator", key) for key in indicators}
    if inflation:
        keys.update(("inflation", key) for key in inflation["series"])
    if growth:
        keys.update(("growth", key) for key in growth["metrics"])
    if conclusion:
        keys.add(("conclusion", "legacy"))
    return keys


def _input_hash_row(item: Mapping[str, Any]) -> dict[str, Any]:
    """Return the replay-compatible public input identity.

    0025 did not have ``value_field``.  Keeping the default ``value`` out of
    this canonical representation means old rows replay to their original
    identity/content hashes after 0026.  The non-default field is explicit so
    a same-fact reported prior is a distinct, auditable input identity.
    """

    keys = (
        "output_kind", "output_key", "role", "ordinal", "macro_fact_id", "version_sha256",
        "metric_symbol", "source_key", "observation_date", "reference_period",
        "source_record_id", "raw_artifact_id", "source_url",
        "retrieved_at",
    )
    row = {key: item[key] for key in keys}
    if item.get("value_field", "value") != "value":
        row["value_field"] = item["value_field"]
    return row


def _feature_round(value: Decimal, name: str) -> Decimal:
    """Mirror the existing feature builders' float + round(..., 6) boundary."""

    return _number(round(float(value), 6), name)


def _feature_difference(first: Decimal, second: Decimal, name: str) -> Decimal:
    return _number(round(float(first) - float(second), 6), name)


def _derived_point_value(first: Decimal, second: Decimal, name: str) -> Decimal:
    return _number(float(first) - float(second), name)


def _ordered_role(
    bindings: Sequence[dict[str, Any]],
    role: str,
    expected_symbols: Sequence[str],
) -> list[dict[str, Any]] | None:
    matches = sorted((item for item in bindings if item["role"] == role), key=lambda item: item["ordinal"])
    if [item["ordinal"] for item in matches] != list(range(len(expected_symbols))):
        return None
    if [item["metric_symbol"] for item in matches] != list(expected_symbols):
        return None
    return matches


def _input_point_value(bindings: Sequence[dict[str, Any]], name: str) -> Decimal:
    if len(bindings) == 1:
        return _number(float(bindings[0]["_fact_value"]), name)
    return _derived_point_value(bindings[0]["_fact_value"], bindings[1]["_fact_value"], name)


def _matches_source_value(value: Decimal, source_value: Decimal, name: str) -> bool:
    """Accept an exact typed value or the existing feature's float transport."""

    if value == _number(source_value, name):
        return True
    try:
        return value == _number(float(source_value), name)
    except MacroResultShapeError:
        return False


def _month_number(value: date) -> int:
    return value.year * 12 + value.month


def _inputs_prove_outputs(
    indicators,
    inflation,
    growth,
    conclusion,
    inputs,
    *,
    analysis_cutoff: datetime,
) -> bool:
    if not inputs:
        return False
    if any(
        item["retrieved_at"] is None
        or item["retrieved_at"] > analysis_cutoff
        or item["observation_date"] > analysis_cutoff.date()
        for item in inputs
    ):
        return False
    by_output: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in inputs:
        by_output.setdefault((item["output_kind"], item["output_key"]), []).append(item)
    indicator_fact_ids = set()
    for symbol, row in indicators.items():
        bindings = by_output.get(("indicator", symbol), [])
        indicator_fact_ids.update(item["macro_fact_id"] for item in bindings)
        expected_symbols = INDICATOR_FACT_SYMBOLS[symbol]
        if not expected_symbols or any(item["metric_symbol"] not in expected_symbols for item in bindings):
            return False
        expected_derivation = INDICATOR_COMPONENT_VERSIONS.get(symbol)
        if expected_derivation is not None:
            if not row["components"] or row["derivation_version"] != expected_derivation:
                return False
        elif row["components"]:
            return False
        if row["components"]:
            components = _ordered_role(bindings, "component", expected_symbols)
            if components is None or len(row["components"]) != len(expected_symbols):
                return False
            for item in components:
                component = row["components"][item["ordinal"]]
                if (
                    item["metric_symbol"] != component["source_symbol"]
                    or item["observation_date"] != component["date"]
                    or component["date"] != row["date"]
                    or not _matches_source_value(component["value"], item["_fact_value"], "component fact value")
                ):
                    return False
            current_raw = _input_point_value(components, f"{symbol} current components")
            if _feature_round(current_raw, f"{symbol} current value") != row["value"]:
                return False
        else:
            current = _ordered_role(bindings, "current", expected_symbols)
            if current is None or any(item["observation_date"] != row["date"] for item in current):
                return False
            current_raw = _input_point_value(current, f"{symbol} current inputs")
            if _feature_round(current_raw, f"{symbol} current value") != row["value"]:
                return False
        for role, change_key, date_key, value_key in (
            ("previous", "daily_change", "previous_date", "previous_value"),
            ("weekly", "weekly_change", "weekly_anchor_date", "weekly_anchor_value"),
            ("monthly", "monthly_change", "monthly_anchor_date", "monthly_anchor_value"),
        ):
            if row[change_key] is None and row[date_key] is None:
                continue
            # The legacy snapshot omits monthly anchor identity.  It cannot be
            # reconstructed merely because a caller supplied an arbitrary old fact.
            if row[date_key] is None or row[value_key] is None or row[change_key] is None:
                return False
            matches = _ordered_role(bindings, role, expected_symbols)
            if matches is None or any(item["observation_date"] != row[date_key] for item in matches):
                return False
            anchor_raw = _input_point_value(matches, f"{symbol} {role} inputs")
            if _number(anchor_raw, f"{symbol} {role} value") != row[value_key]:
                return False
            if _feature_difference(current_raw, anchor_raw, f"{symbol} {change_key}") != row[change_key]:
                return False
    if inflation:
        for key, row in inflation["series"].items():
            bindings = by_output.get(("inflation", key), [])
            if row["level"] is None and bindings:
                # An unavailable/conflicting feature may carry selected facts
                # for an audit.  Keep those facts identity-safe, but never
                # let a conflicting month become a proven result merely
                # because the typed level is NULL.
                vintages = {(item["source_key"], item["raw_artifact_id"], item["retrieved_at"]) for item in bindings}
                if len(vintages) != 1:
                    return False
                if row["reason"] == "conflicting_months":
                    by_month: dict[int, set[Decimal]] = {}
                    for item in bindings:
                        by_month.setdefault(_month_number(item["observation_date"]), set()).add(
                            _number(item["_fact_value"], f"inflation.{key}.conflict.value")
                        )
                    if any(len(values) != 1 for values in by_month.values()):
                        return False
            if row["level"] is not None:
                if row["observation_date"] is None or not bindings:
                    return False
                if any(item["metric_symbol"] != row["symbol"] for item in bindings):
                    return False
                vintages = {(item["source_key"], item["raw_artifact_id"], item["retrieved_at"]) for item in bindings}
                comparisons_present = any(row[field] is not None for field in (
                    "mom_pct", "yoy_pct", "saar_3m_pct", "saar_6m_pct", "previous_saar_3m_pct"
                ))
                if len(vintages) != 1 or (comparisons_present and next(iter(vintages))[1] is None):
                    return False
                by_month: dict[int, list[dict[str, Any]]] = {}
                for item in bindings:
                    by_month.setdefault(_month_number(item["observation_date"]), []).append(item)
                end = _month_number(row["observation_date"])
                required_months = {end}
                if row["mom_pct"] is not None:
                    required_months.add(end - 1)
                if row["yoy_pct"] is not None:
                    required_months.add(end - 12)
                if row["saar_3m_pct"] is not None:
                    required_months.update(range(end - 3, end + 1))
                if row["saar_6m_pct"] is not None:
                    required_months.update(range(end - 6, end + 1))
                if row["previous_saar_3m_pct"] is not None:
                    required_months.update(range(end - 4, end))
                # A selected same-vintage download may legitimately contain
                # equal duplicate monthly facts (for example a re-emitted
                # row with a distinct source record).  Duplicates are safe
                # only when every value in that month agrees; a missing month
                # or conflicting value still fails closed.
                for month in required_months:
                    month_rows = by_month.get(month, ())
                    if not month_rows:
                        return False
                    month_values = {_number(item["_fact_value"], f"inflation.{key}.{month}.value") for item in month_rows}
                    if len(month_values) != 1:
                        return False
                current = max(by_month[end], key=lambda item: item["observation_date"])
                if (
                    current["observation_date"] != row["observation_date"]
                    or not _matches_source_value(row["level"], current["_fact_value"], f"inflation.{key}.level")
                ):
                    return False
    if growth:
        for key, row in growth["metrics"].items():
            bindings = by_output.get(("growth", key), [])
            current_item = None
            if any(item["metric_symbol"] != key for item in bindings):
                return False
            if any(item.get("value_field") == "previous_value" for item in bindings) and row["previous_value"] is None:
                return False
            if row["value"] is not None:
                current = _ordered_role(bindings, "current", (key,))
                if current is None or row["observation_date"] is None:
                    return False
                current_item = current[0]
                source_identity_matches = (
                    row["source_key"] == current_item["source_key"]
                    or row["source"] == current_item["source_key"]
                )
                if (
                    current_item["observation_date"] != row["observation_date"]
                    or current_item["reference_period"] != row["reference_period"]
                    or not source_identity_matches
                    or not _matches_source_value(row["value"], current_item["_fact_value"], f"growth.{key}.value")
                ):
                    return False
            if row["previous_value"] is not None:
                previous = _ordered_role(bindings, "previous", (key,))
                if previous is None or row["previous_reference_period"] is None or current_item is None:
                    return False
                previous_item = previous[0]
                previous_reference = (
                    previous_item["previous_reference_period"]
                    if previous_item.get("value_field") == "previous_value"
                    else previous_item["reference_period"]
                )
                if (
                    previous_reference != row["previous_reference_period"]
                    or not _matches_source_value(
                        row["previous_value"], previous_item["_fact_value"], f"growth.{key}.previous_value"
                    )
                ):
                    return False
                if row["change"] is None or _feature_difference(
                    current_item["_fact_value"], previous_item["_fact_value"], f"growth.{key}.change"
                ) != row["change"]:
                    return False
            elif row["change"] is not None:
                return False
    if conclusion:
        conclusion_bindings = by_output.get(("conclusion", "legacy"), [])
        if {item["macro_fact_id"] for item in conclusion_bindings} != indicator_fact_ids:
            return False
        if any(item["role"] != "component" for item in conclusion_bindings):
            return False
    return True


def _header(
    value: Any,
    *,
    input_set_hash: str,
    input_proven: bool,
    latest_input_known_at: datetime | None,
    content_payload: Any,
) -> dict[str, Any]:
    raw = _mapping(value, "header")
    normalized = {
        "asset": _strict_text(raw.get("asset"), "header.asset"),
        "trade_date": _date(raw.get("trade_date"), "header.trade_date"),
        "analysis_cutoff": _timestamp(raw.get("analysis_cutoff"), "header.analysis_cutoff"),
        "schema_version": _strict_text(raw.get("schema_version"), "header.schema_version"),
        "rule_version": _strict_text(raw.get("rule_version"), "header.rule_version"),
        "status": _strict_text(raw.get("status"), "header.status"),
        "quality_status": _strict_text(raw.get("quality_status"), "header.quality_status"),
        "quality_reason": _strict_text(raw.get("quality_reason"), "header.quality_reason", nullable=True),
        "input_known_at": _timestamp(raw.get("input_known_at"), "header.input_known_at"),
        "computed_at": _timestamp(raw.get("computed_at"), "header.computed_at"),
        "persisted_at": _timestamp(raw.get("persisted_at", datetime.now(UTC)), "header.persisted_at"),
        "input_set_hash": input_set_hash,
        "input_identity_status": "proven" if input_proven else "unproven",
        "publishable": raw.get("publishable", False),
    }
    if normalized["quality_status"] not in {"pass", "fail", "unknown"}:
        raise MacroResultShapeError("header.quality_status must be pass, fail or unknown")
    if not isinstance(normalized["publishable"], bool):
        raise MacroResultShapeError("header.publishable must be boolean")
    if normalized["input_known_at"] > normalized["analysis_cutoff"]:
        raise MacroResultShapeError("header.input_known_at cannot be after analysis_cutoff")
    if latest_input_known_at is not None and normalized["input_known_at"] < latest_input_known_at:
        input_proven = False
        normalized["input_identity_status"] = "unproven"
    if normalized["publishable"] and not input_proven:
        raise MacroResultShapeError("an input_identity_unproven result cannot be publishable")
    if normalized["quality_status"] != "pass" or normalized["status"] != "ready":
        normalized["publishable"] = False
    if "input_set_hash" in raw and raw["input_set_hash"] != input_set_hash:
        raise MacroResultShapeError("header.input_set_hash does not match exact input bindings")
    identity = canonical_hash({
        key: normalized[key]
        for key in ("asset", "trade_date", "analysis_cutoff", "schema_version", "rule_version", "input_set_hash")
    })
    if "identity_hash" in raw and raw["identity_hash"] != identity:
        raise MacroResultShapeError("header.identity_hash is not canonical")
    normalized["identity_hash"] = identity
    content = canonical_hash({
        "header": {
            key: val for key, val in normalized.items()
            if key not in {"computed_at", "persisted_at", "identity_hash", "result_id"}
        },
        "payload": content_payload,
    })
    if "content_hash" in raw and raw["content_hash"] != content:
        raise MacroResultShapeError("header.content_hash is not canonical")
    normalized["content_hash"] = content
    result_id = raw.get("result_id")
    if result_id is not None:
        normalized["result_id"] = _strict_text(result_id, "header.result_id")
    return normalized


def _aliases(session: Session, result_id: str, aliases: Sequence[Any]) -> None:
    for raw in aliases:
        item = _mapping(raw, "alias")
        kind = _strict_text(item.get("alias_kind", item.get("kind")), "alias.kind")
        value = _strict_text(item.get("alias_value", item.get("value")), "alias.value")
        if kind not in {"run", "feature", "research"}:
            raise MacroResultShapeError("alias kind must be run, feature or research")
        existing = session.scalar(select(MacroResultAlias).where(
            MacroResultAlias.alias_kind == kind, MacroResultAlias.alias_value == value
        ))
        if existing is not None and existing.result_id != result_id:
            raise MacroResultConflict(f"alias {kind}:{value} already identifies another result")
        if existing is None:
            session.add(MacroResultAlias(result_id=result_id, alias_kind=kind, alias_value=value))


def bind_macro_result_alias(
    session: Session,
    result_id: str,
    *,
    kind: str,
    value: str,
) -> MacroResultAlias:
    """Append one idempotent result alias without committing the transaction.

    Producers can bind a research snapshot/report identity after the typed
    result exists without replaying the full immutable result payload.  A
    value already owned by another result is a conflict; the same binding
    returns its existing row.
    """

    if session.get(MacroResult, result_id) is None:
        raise MacroResultShapeError(f"MacroResult {result_id} does not exist")
    _aliases(session, result_id, ({"alias_kind": kind, "alias_value": value},))
    session.flush()
    return session.scalar(select(MacroResultAlias).where(
        MacroResultAlias.result_id == result_id,
        MacroResultAlias.alias_kind == kind,
        MacroResultAlias.alias_value == value,
    ))


def persist_macro_result(
    session: Session,
    *,
    header: Mapping[str, Any],
    indicators: Mapping[str, Any] | None = None,
    inputs: Sequence[Mapping[str, Any]] = (),
    inflation: Mapping[str, Any] | None = None,
    growth: Mapping[str, Any] | None = None,
    conclusion: Mapping[str, Any] | None = None,
    aliases: Sequence[Mapping[str, Any]] = (),
    compatibility: Mapping[str, Any] | None = None,
) -> MacroResult:
    """Persist one immutable result without committing the caller transaction."""

    indicator_rows = _normalize_indicators(indicators or {})
    inflation_rows = _normalize_inflation(inflation)
    growth_rows = _normalize_growth(growth)
    conclusion_row = _normalize_conclusion(conclusion)
    compatibility_rows = _normalize_compatibility(compatibility)
    raw_header = _mapping(header, "header")
    analysis_cutoff = _timestamp(raw_header.get("analysis_cutoff"), "header.analysis_cutoff")
    output_keys = _output_keys(indicator_rows, inflation_rows, growth_rows, conclusion_row)
    input_rows = [_fact_binding(session, item) for item in inputs]
    seen = set()
    for item in input_rows:
        address = (item["output_kind"], item["output_key"])
        if address not in output_keys:
            raise MacroResultShapeError(f"input references unknown output {address[0]}:{address[1]}")
        order = (*address, item["role"], item["ordinal"])
        if order in seen:
            raise MacroResultShapeError(f"duplicate input binding order: {order}")
        seen.add(order)
    input_payload = [
        _input_hash_row(item)
        for item in sorted(input_rows, key=lambda row: (
            row["output_kind"], row["output_key"], row["role"], row["ordinal"]
        ))
    ]
    input_hash = canonical_hash(input_payload)
    proven = _inputs_prove_outputs(
        indicator_rows,
        inflation_rows,
        growth_rows,
        conclusion_row,
        input_rows,
        analysis_cutoff=analysis_cutoff,
    )
    payload = {
        "indicators": indicator_rows,
        "inflation": inflation_rows,
        "growth": growth_rows,
        "conclusion": conclusion_row,
        "compatibility": compatibility_rows,
        "inputs": input_payload,
    }
    known_times = [item["retrieved_at"] for item in input_rows if item["retrieved_at"] is not None]
    header_row = _header(
        header,
        input_set_hash=input_hash,
        input_proven=proven,
        latest_input_known_at=max(known_times) if known_times else None,
        content_payload=payload,
    )
    existing = session.scalar(select(MacroResult).where(
        MacroResult.identity_hash == header_row["identity_hash"]
    ))
    if existing is not None:
        if existing.content_hash != header_row["content_hash"]:
            raise MacroResultConflict("macro result identity already exists with different content")
        _aliases(session, existing.result_id, aliases)
        session.flush()
        return existing

    record = MacroResult(**header_row)
    session.add(record)
    session.flush()
    nodes: dict[tuple[str, str], MacroOutputNode] = {}
    for kind, key in sorted(output_keys):
        node = MacroOutputNode(result_id=record.result_id, kind=kind, output_key=key)
        session.add(node)
        nodes[(kind, key)] = node
    session.flush()

    for symbol, row in indicator_rows.items():
        values = {key: val for key, val in row.items() if key != "components"}
        indicator = MacroIndicatorResult(
            result_id=record.result_id,
            output_node_id=nodes[("indicator", symbol)].id,
            **values,
        )
        session.add(indicator)
        session.flush()
        for ordinal, component in enumerate(row["components"]):
            session.add(MacroIndicatorComponent(
                result_id=record.result_id,
                indicator_id=indicator.id,
                ordinal=ordinal,
                **component,
            ))

    if inflation_rows:
        session.add(MacroInflationSummary(
            result_id=record.result_id,
            schema_version=inflation_rows["schema_version"],
            as_of=inflation_rows["as_of"],
            inflation_type=inflation_rows["inflation_type"],
        ))
        for key, row in inflation_rows["series"].items():
            session.add(MacroInflationResult(
                result_id=record.result_id,
                output_node_id=nodes[("inflation", key)].id,
                **row,
            ))
        for key, row in inflation_rows["assessments"].items():
            session.add(MacroInflationAssessment(
                result_id=record.result_id, assessment_kind=key, **row
            ))
        for ordinal, limitation in enumerate(inflation_rows["limitations"]):
            session.add(MacroInflationLimitation(
                result_id=record.result_id, ordinal=ordinal, limitation=limitation
            ))

    if growth_rows:
        session.add(MacroGrowthSummary(
            result_id=record.result_id,
            as_of=growth_rows["as_of"],
            status=growth_rows["status"],
        ))
        for kind, values in (
            ("unavailable", growth_rows["unavailable_symbols"]),
            ("warning", growth_rows["warnings"]),
        ):
            for ordinal, value in enumerate(values):
                session.add(MacroGrowthListItem(
                    result_id=record.result_id,
                    list_kind=kind,
                    ordinal=ordinal,
                    value=value,
                ))
        for symbol, row in growth_rows["metrics"].items():
            session.add(MacroGrowthResult(
                result_id=record.result_id,
                output_node_id=nodes[("growth", symbol)].id,
                **row,
            ))

    if conclusion_row:
        scalar = {key: value for key, value in conclusion_row.items() if key not in {
            "risks", "trigger_upgrade", "trigger_downgrade", "no_go", "missing"
        }}
        conclusion_record = MacroConclusionResult(
            result_id=record.result_id,
            output_node_id=nodes[("conclusion", "legacy")].id,
            **scalar,
        )
        session.add(conclusion_record)
        session.flush()
        for ordinal, risk in enumerate(conclusion_row["risks"]):
            session.add(MacroConclusionItem(
                result_id=record.result_id,
                conclusion_id=conclusion_record.id,
                list_kind="risk",
                ordinal=ordinal,
                title=risk["title"],
                detail=risk["detail"],
            ))
        for kind in ("trigger_upgrade", "trigger_downgrade", "no_go", "missing"):
            for ordinal, value in enumerate(conclusion_row[kind]):
                session.add(MacroConclusionItem(
                    result_id=record.result_id,
                    conclusion_id=conclusion_record.id,
                    list_kind=kind,
                    ordinal=ordinal,
                    value=value,
                ))

    for key, value in compatibility_rows.items():
        session.add(MacroCompatibilityBranch(
            result_id=record.result_id,
            branch_key=key,
            migration_status="not_migrated",
            authoritative_typed=False,
            payload=value,
        ))

    for row in input_rows:
        stored = dict(row)
        node = nodes[(stored.pop("output_kind"), stored.pop("output_key"))]
        stored.pop("_fact_value", None)
        session.add(MacroResultInput(
            result_id=record.result_id,
            output_node_id=node.id,
            **stored,
        ))
    _aliases(session, record.result_id, aliases)
    session.flush()
    return record


def load_macro_result(session: Session, result_id: str) -> dict[str, Any] | None:
    """Load one exact immutable result; no latest/date fallback is performed."""

    record = session.get(MacroResult, result_id)
    if record is None:
        return None
    nodes = {
        node.id: (node.kind, node.output_key)
        for node in session.scalars(select(MacroOutputNode).where(
            MacroOutputNode.result_id == result_id
        ))
    }
    indicators: dict[str, dict[str, Any]] = {}
    indicator_ids = {}
    for row in session.scalars(select(MacroIndicatorResult).where(
        MacroIndicatorResult.result_id == result_id
    ).order_by(MacroIndicatorResult.symbol)):
        indicator_ids[row.id] = row.symbol
        indicators[row.symbol] = {
            key: getattr(row, key) for key in (
                "symbol", "date", "value", "daily_change", "weekly_change", "monthly_change",
                "unit", "label", "direction_note", "derivation_version", "previous_date",
                "previous_value", "weekly_anchor_date", "weekly_anchor_value",
                "monthly_anchor_date", "monthly_anchor_value",
            )
        }
        indicators[row.symbol]["components"] = []
    for row in session.scalars(select(MacroIndicatorComponent).where(
        MacroIndicatorComponent.result_id == result_id
    ).order_by(MacroIndicatorComponent.indicator_id, MacroIndicatorComponent.ordinal)):
        indicators[indicator_ids[row.indicator_id]]["components"].append({
            "source_symbol": row.source_symbol, "date": row.date, "value": row.value
        })

    inflation_summary = session.scalar(select(MacroInflationSummary).where(
        MacroInflationSummary.result_id == result_id
    ))
    inflation_series = {}
    for row in session.scalars(select(MacroInflationResult).where(
        MacroInflationResult.result_id == result_id
    ).order_by(MacroInflationResult.series_key)):
        inflation_series[row.series_key] = {
            key: getattr(row, key) for key in (
                "series_key", "status", "reason", "symbol", "observation_date", "level",
                "adjustment", "mom_pct", "yoy_pct", "yoy_basis", "saar_3m_pct",
                "saar_6m_pct", "previous_saar_3m_pct", "momentum", "formula",
            )
        }
    assessments = {
        row.assessment_kind: {"status": row.status, "reason": row.reason}
        for row in session.scalars(select(MacroInflationAssessment).where(
            MacroInflationAssessment.result_id == result_id
        ))
    }
    limitations = list(session.scalars(select(MacroInflationLimitation.limitation).where(
        MacroInflationLimitation.result_id == result_id
    ).order_by(MacroInflationLimitation.ordinal)))

    growth_summary = session.scalar(select(MacroGrowthSummary).where(
        MacroGrowthSummary.result_id == result_id
    ))
    growth_lists = {"unavailable": [], "warning": []}
    for row in session.scalars(select(MacroGrowthListItem).where(
        MacroGrowthListItem.result_id == result_id
    ).order_by(MacroGrowthListItem.list_kind, MacroGrowthListItem.ordinal)):
        growth_lists[row.list_kind].append(row.value)
    growth = {}
    for row in session.scalars(select(MacroGrowthResult).where(
        MacroGrowthResult.result_id == result_id
    ).order_by(MacroGrowthResult.symbol)):
        growth[row.symbol] = {
            column.name: getattr(row, column.name)
            for column in MacroGrowthResult.__table__.c
            if column.name not in {"id", "result_id", "output_node_id"}
        }

    conclusion_record = session.scalar(select(MacroConclusionResult).where(
        MacroConclusionResult.result_id == result_id
    ))
    conclusion = None
    if conclusion_record is not None:
        conclusion = {
            column.name: getattr(conclusion_record, column.name)
            for column in MacroConclusionResult.__table__.c
            if column.name not in {"id", "result_id", "output_node_id"}
        }
        conclusion.update({
            "risks": [], "trigger_upgrade": [], "trigger_downgrade": [], "no_go": [], "missing": []
        })
        for item in session.scalars(select(MacroConclusionItem).where(
            MacroConclusionItem.result_id == result_id
        ).order_by(MacroConclusionItem.list_kind, MacroConclusionItem.ordinal)):
            if item.list_kind == "risk":
                conclusion["risks"].append({"title": item.title, "detail": item.detail})
            else:
                conclusion[item.list_kind].append(item.value)

    input_list = []
    for row in session.scalars(select(MacroResultInput).where(
        MacroResultInput.result_id == result_id
    ).order_by(MacroResultInput.output_node_id, MacroResultInput.role, MacroResultInput.ordinal)):
        kind, key = nodes[row.output_node_id]
        input_list.append({
            "output_kind": kind,
            "output_key": key,
            **{
                column.name: getattr(row, column.name)
                for column in MacroResultInput.__table__.c
                if column.name not in {"id", "result_id", "output_node_id"}
            },
        })
    compatibility = {
        row.branch_key: {
            "migration_status": row.migration_status,
            "authoritative_typed": row.authoritative_typed,
            "payload": row.payload,
        }
        for row in session.scalars(select(MacroCompatibilityBranch).where(
            MacroCompatibilityBranch.result_id == result_id
        ))
    }
    aliases = [
        {"alias_kind": row.alias_kind, "alias_value": row.alias_value}
        for row in session.scalars(select(MacroResultAlias).where(
            MacroResultAlias.result_id == result_id
        ).order_by(MacroResultAlias.alias_kind, MacroResultAlias.alias_value))
    ]
    return {
        "header": {
            column.name: getattr(record, column.name)
            for column in MacroResult.__table__.c
        },
        "indicators": indicators,
        "inflation": {
            "schema_version": inflation_summary.schema_version,
            "as_of": inflation_summary.as_of,
            "inflation_type": inflation_summary.inflation_type,
            "series": inflation_series,
            "assessments": assessments,
            "limitations": limitations,
        } if inflation_summary is not None else None,
        "growth": {
            "as_of": growth_summary.as_of,
            "status": growth_summary.status,
            "unavailable_symbols": growth_lists["unavailable"],
            "warnings": growth_lists["warning"],
            "metrics": growth,
        } if growth_summary is not None else None,
        "conclusion": conclusion,
        "inputs": input_list,
        "compatibility": compatibility,
        "aliases": aliases,
    }


# Short compatibility names for callers that use repository-style verbs.
persist_result = persist_macro_result
load_result = load_macro_result
