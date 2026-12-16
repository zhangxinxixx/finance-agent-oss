"""Pure background liquidity observation projection.

This module deliberately does not select facts, calculate a net-liquidity
proxy, or infer a market/strategy direction.  It only projects the already
typed ``MacroResult`` payload into three fixed research groups while retaining
the exact indicator values, comparison anchors, and ``MacroFact`` bindings
that were persisted with that result.

The public JSON view is a serving contract.  Its ``view_version`` is therefore
independent from the financial ``rule_version`` on ``MacroResult``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any


LIQUIDITY_VIEW_KIND = "liquidity_view"
LIQUIDITY_VIEW_VERSION = "liquidity_view.v1"

# Keep this list stable.  A missing indicator remains visible as an unavailable
# row instead of disappearing or being replaced by a value from another date.
LIQUIDITY_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "quantity",
        "数量层",
        ("WALCL", "TGA", "TGA_WEEKLY_AVERAGE", "ON_RRP_USAGE", "RESERVES"),
    ),
    (
        "funding",
        "资金价格与走廊",
        ("SOFR", "EFFR", "IORB", "SOFR_MINUS_IORB", "EFFR_MINUS_IORB", "ON_RRP_AWARD_RATE"),
    ),
    (
        "credit",
        "信用压力",
        ("HY_OAS", "VIX"),
    ),
)

_INDICATOR_FIELDS = (
    "symbol",
    "date",
    "value",
    "daily_change",
    "weekly_change",
    "monthly_change",
    "unit",
    "label",
    "direction_note",
    "derivation_version",
    "previous_date",
    "previous_value",
    "weekly_anchor_date",
    "weekly_anchor_value",
    "monthly_anchor_date",
    "monthly_anchor_value",
)

_INPUT_REF_FIELDS = (
    "macro_fact_id",
    "version_sha256",
    "output_kind",
    "output_key",
    "role",
    "ordinal",
    "value_field",
    "metric_symbol",
    "source_key",
    "observation_date",
    "reference_period",
    "previous_reference_period",
    "source_record_id",
    "raw_artifact_id",
    "source_url",
    "retrieved_at",
)

_ROLE_ORDER = {"current": 0, "component": 1, "previous": 2, "weekly": 3, "monthly": 4}

_LIQUIDITY_LABELS = {
    "WALCL": "Fed 总资产（WALCL）",
    "TGA": "TGA",
    "TGA_WEEKLY_AVERAGE": "TGA 周均余额（截至周三）",
    "ON_RRP_USAGE": "ON RRP 使用量",
    "RESERVES": "Reserve Balances",
    "SOFR": "SOFR",
    "EFFR": "EFFR",
    "IORB": "IORB",
    "SOFR_MINUS_IORB": "SOFR-IORB 利差",
    "EFFR_MINUS_IORB": "EFFR-IORB 利差",
    "ON_RRP_AWARD_RATE": "ON RRP Award Rate",
    "HY_OAS": "美国高收益信用利差（ICE BofA OAS）",
    "VIX": "VIX 收盘（CBOE/FRED）",
}

_LIQUIDITY_UNITS = {
    "WALCL": "B", "TGA": "B", "TGA_WEEKLY_AVERAGE": "B", "ON_RRP_USAGE": "B", "RESERVES": "B",
    "SOFR": "%", "EFFR": "%", "IORB": "%", "SOFR_MINUS_IORB": "%", "EFFR_MINUS_IORB": "%",
    "ON_RRP_AWARD_RATE": "%", "HY_OAS": "%", "VIX": "index",
}


def _json_scalar(value: Any) -> Any:
    """Copy scalar identity values without changing financial precision."""

    if isinstance(value, (date, datetime)):
        return value
    if isinstance(value, (Decimal, int, float, str, bool)) or value is None:
        return value
    return value


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _indicator_refs(inputs: Any, symbol: str) -> list[dict[str, Any]]:
    rows = []
    if not isinstance(inputs, list):
        return rows
    for item in inputs:
        if not isinstance(item, Mapping):
            continue
        if item.get("output_kind") != "indicator" or item.get("output_key") != symbol:
            continue
        rows.append({key: _json_scalar(item.get(key)) for key in _INPUT_REF_FIELDS})
    rows.sort(
        key=lambda item: (
            _ROLE_ORDER.get(str(item.get("role")), 99),
            int(item.get("ordinal") or 0),
            int(item.get("macro_fact_id") or 0),
        )
    )
    return rows


def _comparison(indicator: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        "previous": {
            "date": _json_scalar(indicator.get("previous_date")),
            "value": _json_scalar(indicator.get("previous_value")),
        },
        "weekly": {
            "date": _json_scalar(indicator.get("weekly_anchor_date")),
            "value": _json_scalar(indicator.get("weekly_anchor_value")),
        },
        "monthly": {
            "date": _json_scalar(indicator.get("monthly_anchor_date")),
            "value": _json_scalar(indicator.get("monthly_anchor_value")),
        },
    }


def _quality(
    *,
    header: Mapping[str, Any],
    symbol: str,
    indicator: Mapping[str, Any] | None,
    refs: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    gaps: list[str] = []
    if indicator is None:
        gaps.append("indicator_missing")
    elif indicator.get("value") is None:
        gaps.append("value_missing")
    if indicator is not None and not refs:
        gaps.append("input_binding_missing")
    quality_status = _text(header.get("quality_status")) or "unknown"
    if quality_status != "pass":
        gaps.append(f"result_quality_{quality_status}")
    if (_text(header.get("input_identity_status")) or "unproven") != "proven":
        gaps.append("input_identity_unproven")
    if header.get("quality_reason"):
        gaps.append(f"result_{header['quality_reason']}")
    # Keep the symbol in the diagnostics even when a future group definition
    # is changed; there is intentionally no cross-symbol substitution.
    if indicator is None:
        gaps.append(f"{symbol}_not_in_macro_result")
    return ("unavailable" if indicator is None else "available" if not gaps else "partial"), gaps


def _metric(
    *,
    symbol: str,
    indicator: Mapping[str, Any] | None,
    header: Mapping[str, Any],
    inputs: Any,
) -> dict[str, Any]:
    refs = _indicator_refs(inputs, symbol)
    status, gaps = _quality(header=header, symbol=symbol, indicator=indicator, refs=refs)
    raw = indicator if indicator is not None else {}
    row = {key: _json_scalar(raw.get(key)) for key in _INDICATOR_FIELDS}
    row["label"] = _text(raw.get("label")) or _LIQUIDITY_LABELS.get(symbol, symbol)
    row["unit"] = _text(raw.get("unit")) or _LIQUIDITY_UNITS.get(symbol, "")
    row["components"] = [
        {
            "source_symbol": _json_scalar(component.get("source_symbol")),
            "date": _json_scalar(component.get("date")),
            "value": _json_scalar(component.get("value")),
        }
        for component in (raw.get("components") or [])
        if isinstance(component, Mapping)
    ]
    row.update(
        {
            "symbol": _text(raw.get("symbol")) or symbol,
            "status": status,
            "quality": {"status": status, "gaps": gaps, "reason": ";".join(gaps) if gaps else None},
            "source_refs": refs,
            "comparison": _comparison(raw),
            # ``direction_note`` is copied only as a typed legacy observation;
            # the framework interpretation below remains explicitly unknown.
            "interpretation": {"status": "unknown", "reason": "liquidity_observation_only"},
        }
    )
    return row


def _group_status(metrics: list[dict[str, Any]]) -> str:
    statuses = {str(item.get("status")) for item in metrics}
    if statuses == {"unavailable"}:
        return "unavailable"
    if statuses == {"available"}:
        return "available"
    return "partial"


def _iso(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value
    return value


def build_liquidity_projection(macro_result: Mapping[str, Any]) -> dict[str, Any]:
    """Build one deterministic liquidity view from one loaded typed result.

    ``macro_result`` is the mapping returned by
    :func:`database.queries.macro_results.load_macro_result`.  The function is
    intentionally pure and accepts no session, path, collector, or runtime
    dependency so it cannot discover or substitute another observation.
    """

    if not isinstance(macro_result, Mapping):
        raise TypeError("macro_result must be a mapping")
    header = macro_result.get("header")
    if not isinstance(header, Mapping):
        raise ValueError("typed macro result header is required")
    result_id = _text(header.get("result_id"))
    if not result_id:
        raise ValueError("typed macro result result_id is required")
    indicators = macro_result.get("indicators")
    indicators = indicators if isinstance(indicators, Mapping) else {}
    inputs = macro_result.get("inputs")
    groups: dict[str, dict[str, Any]] = {}
    all_refs: list[dict[str, Any]] = []
    statuses: list[str] = []
    for key, label, symbols in LIQUIDITY_GROUPS:
        metrics = [_metric(symbol=symbol, indicator=indicators.get(symbol), header=header, inputs=inputs) for symbol in symbols]
        group_status = _group_status(metrics)
        statuses.append(group_status)
        for metric in metrics:
            all_refs.extend(metric["source_refs"])
        groups[key] = {"key": key, "label": label, "status": group_status, "metrics": metrics}

    unique_refs: list[dict[str, Any]] = []
    seen_refs: set[tuple[Any, ...]] = set()
    for ref in all_refs:
        identity = (
            ref.get("macro_fact_id"),
            ref.get("version_sha256"),
            ref.get("output_key"),
            ref.get("role"),
            ref.get("ordinal"),
        )
        if identity not in seen_refs:
            seen_refs.add(identity)
            unique_refs.append(ref)

    if all(status == "unavailable" for status in statuses):
        view_status = "unavailable"
        root_gaps = ["all_liquidity_indicators_missing"]
    elif all(status == "available" for status in statuses):
        view_status = "available"
        root_gaps = []
    else:
        view_status = "partial"
        root_gaps = []
    if (_text(header.get("quality_status")) or "unknown") != "pass":
        root_gaps.append(f"result_quality_{header.get('quality_status') or 'unknown'}")
    if (_text(header.get("input_identity_status")) or "unproven") != "proven":
        root_gaps.append("input_identity_unproven")
    if header.get("quality_reason"):
        root_gaps.append(f"result_{header['quality_reason']}")
    return {
        "schema_version": LIQUIDITY_VIEW_VERSION,
        "view_version": LIQUIDITY_VIEW_VERSION,
        "view_kind": "background_liquidity_observation",
        "result_id": result_id,
        "macro_result_id": result_id,
        "parent": {
            "result_id": result_id,
            "identity_hash": _json_scalar(header.get("identity_hash")),
            "content_hash": _json_scalar(header.get("content_hash")),
            "schema_version": _json_scalar(header.get("schema_version")),
            "rule_version": _json_scalar(header.get("rule_version")),
            "asset": _json_scalar(header.get("asset")),
            "trade_date": _iso(header.get("trade_date")),
            "analysis_cutoff": _iso(header.get("analysis_cutoff")),
        },
        "status": view_status,
        "reason": ";".join(root_gaps) if root_gaps else None,
        "quality": {
            "status": "pass" if not root_gaps and view_status == "available" else "partial" if view_status != "unavailable" else "unavailable",
            "gaps": root_gaps,
            "reason": ";".join(root_gaps) if root_gaps else None,
        },
        "groups": groups,
        "source_refs": unique_refs,
        "interpretation": {
            "status": "unknown",
            "reason": "framework_observation_only_no_direction_or_strategy_permission",
        },
    }


__all__ = [
    "LIQUIDITY_GROUPS",
    "LIQUIDITY_VIEW_KIND",
    "LIQUIDITY_VIEW_VERSION",
    "build_liquidity_projection",
]
