"""Background persistence bridge for the typed 4C flow result store.

This module receives already-built official ETF/COT outputs.  It never reads
files, collects, chooses a latest warehouse row, or recalculates a flow.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Mapping

from database.models.flow_results import FlowResultInput
from database.queries.flow_results import (
    FlowInputBindingError,
    get_flow_result,
    get_latest_flow_attempt,
    record_flow_attempt,
    save_flow_result,
)
from sqlalchemy import select


FLOW_ETF_RULE_VERSION = "official_gld_etf.v1"
FLOW_COT_RULE_VERSION = "cot_positioning_snapshot.v1"


def persist_flow_results(
    session,
    *,
    snapshot: Mapping[str, Any] | None,
    input_bindings: Mapping[str, list[Mapping[str, Any]]] | None,
    run_id: str | None = None,
    parent_macro_result_id: str | None = None,
    publication_channel: str = "market",
    parent_research_snapshot_id: str | None = None,
    computed_at: datetime | None = None,
    diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Persist all flow branches in the caller's transaction.

    A missing binding is intentionally not downgraded to a guessed identity:
    the branch is recorded as an unavailable attempt and the caller may
    retain independent macro rates.
    """

    body = dict(snapshot or {})
    binding_map = input_bindings or {}
    now = computed_at or datetime.now(UTC)
    result_ids: dict[str, str] = {}

    official = body.get("official_etf")
    if isinstance(official, Mapping):
        saved_id = _persist_branch(
            session,
            flow_kind="official_etf",
            semantic_key=str(official.get("source_key") or official.get("ticker") or "official_etf"),
            output=official,
            input_bindings=binding_map.get("official_etf"),
            aliases=_aliases(run_id, "official_etf"),
            parent_macro_result_id=parent_macro_result_id,
            publication_channel=publication_channel,
            parent_research_snapshot_id=parent_research_snapshot_id,
            execution_run_id=run_id,
            schema_version="official_etf_result.v1",
            rule_version=FLOW_ETF_RULE_VERSION,
            computed_at=now,
        )
        if saved_id:
            result_ids["official_etf"] = saved_id
    else:
        _record_unavailable(session, flow_kind="official_etf", semantic_key="official_spdr_gld", report_type=None,
                            parent_macro_result_id=parent_macro_result_id, publication_channel=publication_channel,
                            parent_research_snapshot_id=parent_research_snapshot_id, execution_run_id=run_id,
                            reason="official_etf_output_missing", attempted_at=now)

    reports = body.get("cot_reports")
    if isinstance(reports, Mapping):
        for report_type in ("futures_only", "combined"):
            report = reports.get(report_type)
            if not isinstance(report, Mapping):
                _record_unavailable(session, flow_kind="cot", semantic_key=report_type, report_type=report_type,
                                    parent_macro_result_id=parent_macro_result_id, publication_channel=publication_channel,
                                    parent_research_snapshot_id=parent_research_snapshot_id, execution_run_id=run_id,
                                    reason="cot_report_output_missing", attempted_at=now)
                continue
            report = dict(report)
            report["diagnostics"] = list(report.get("diagnostics") or []) + _diagnostic_rows(diagnostics, report_type)
            saved_id = _persist_branch(
                session,
                flow_kind="cot",
                semantic_key=report_type,
                output=report,
                input_bindings=binding_map.get(f"cot:{report_type}"),
                aliases=_aliases(run_id, f"cot:{report_type}"),
                parent_macro_result_id=parent_macro_result_id,
                publication_channel=publication_channel,
                parent_research_snapshot_id=parent_research_snapshot_id,
                execution_run_id=run_id,
                instrument_scope="gold_cot",
                report_type=report_type,
                frequency="weekly",
                schema_version="cot_positioning_snapshot.v1",
                rule_version=FLOW_COT_RULE_VERSION,
                computed_at=now,
            )
            if saved_id:
                result_ids[f"cot:{report_type}"] = saved_id
    else:
        for report_type in ("futures_only", "combined"):
            _record_unavailable(session, flow_kind="cot", semantic_key=report_type, report_type=report_type,
                                parent_macro_result_id=parent_macro_result_id, publication_channel=publication_channel,
                                parent_research_snapshot_id=parent_research_snapshot_id, execution_run_id=run_id,
                                reason="cot_reports_output_missing", attempted_at=now)
    return result_ids


def persist_research_flow_results(
    session,
    *,
    parent_macro_result_id: str,
    research_snapshot_id: str,
    run_id: str,
    computed_at: datetime | None = None,
) -> dict[str, str]:
    """Bind research flow results to the validated snapshot/run identity.

    This copies only the exact market attempt selected for the same persisted
    macro result and run.  It never searches by trade date or borrows a market
    result belonging to another execution.
    """

    now = computed_at or datetime.now(UTC)
    result_ids: dict[str, str] = {}
    for flow_kind, semantic_key, report_type, key in (
        ("official_etf", "official_spdr_gld", None, "official_etf"),
        ("cot", "futures_only", "futures_only", "cot:futures_only"),
        ("cot", "combined", "combined", "cot:combined"),
    ):
        market_attempt = get_latest_flow_attempt(
            session,
            flow_kind=flow_kind,
            semantic_key=semantic_key,
            report_type=report_type,
            parent_macro_result_id=parent_macro_result_id,
            publication_channel="market",
            execution_run_id=run_id,
        )
        if market_attempt is None or market_attempt.status != "ready" or not market_attempt.result_id:
            _record_unavailable(
                session,
                flow_kind=flow_kind,
                semantic_key=semantic_key,
                report_type=report_type,
                parent_macro_result_id=parent_macro_result_id,
                publication_channel="research",
                parent_research_snapshot_id=research_snapshot_id,
                execution_run_id=run_id,
                reason="market_flow_attempt_unavailable",
                attempted_at=now,
            )
            continue
        view = get_flow_result(session, market_attempt.result_id, require_proven=True)
        if not view:
            _record_unavailable(
                session,
                flow_kind=flow_kind,
                semantic_key=semantic_key,
                report_type=report_type,
                parent_macro_result_id=parent_macro_result_id,
                publication_channel="research",
                parent_research_snapshot_id=research_snapshot_id,
                execution_run_id=run_id,
                reason="market_flow_result_missing",
                attempted_at=now,
            )
            continue
        output = view.get("official_etf") if flow_kind == "official_etf" else view.get("cot")
        if not isinstance(output, Mapping):
            _record_unavailable(
                session,
                flow_kind=flow_kind,
                semantic_key=semantic_key,
                report_type=report_type,
                parent_macro_result_id=parent_macro_result_id,
                publication_channel="research",
                parent_research_snapshot_id=research_snapshot_id,
                execution_run_id=run_id,
                reason="market_flow_output_missing",
                attempted_at=now,
            )
            continue
        input_rows = session.scalars(select(FlowResultInput).where(
            FlowResultInput.result_id == market_attempt.result_id,
        ).order_by(FlowResultInput.ordinal)).all()
        bindings = [_binding_from_row(row) for row in input_rows]
        saved_id = _persist_branch(
            session,
            flow_kind=flow_kind,
            semantic_key=semantic_key,
            output=output,
            input_bindings=bindings,
            aliases=_aliases(run_id, key, kind="research"),
            parent_macro_result_id=parent_macro_result_id,
            publication_channel="research",
            parent_research_snapshot_id=research_snapshot_id,
            execution_run_id=run_id,
            schema_version=str(view.get("schema_version_result") or output.get("schema_version") or "flow_result.v1"),
            rule_version=str(view.get("rule_version") or "flow_rules.v1"),
            computed_at=now,
            report_type=report_type,
            instrument_scope=view.get("instrument_scope"),
            frequency=view.get("frequency"),
        )
        if saved_id:
            result_ids[key] = saved_id
    return result_ids


def _binding_from_row(row: FlowResultInput) -> dict[str, Any]:
    return {
        "input_key": row.input_key,
        "input_kind": row.input_kind,
        "role": row.role,
        "source_table": row.source_table,
        "source_record_id": row.source_record_id,
        "macro_fact_id": row.macro_fact_id,
        "source_snapshot_id": row.source_snapshot_id,
        "version_sha256": row.version_sha256,
        "raw_sha256": row.raw_sha256,
        "value_field": row.value_field,
        "selected_value": row.selected_value,
        "observed_date": row.observed_date,
        "report_date": row.report_date,
        "retrieved_at": row.retrieved_at,
        "source_as_of": row.source_as_of,
        "source_url": row.source_url,
        "raw_path": row.raw_path,
        "source_ref": row.source_ref,
    }


def _persist_branch(session, *, flow_kind: str, semantic_key: str, output: Mapping[str, Any],
                    input_bindings, aliases, parent_macro_result_id, publication_channel,
                    parent_research_snapshot_id, execution_run_id, schema_version, rule_version,
                    computed_at, report_type=None, instrument_scope=None, frequency=None) -> str | None:
    try:
        with session.begin_nested():
            saved = save_flow_result(
                session,
                flow_kind=flow_kind,
                output=output,
                input_bindings=input_bindings,
                aliases=aliases,
                semantic_key=semantic_key,
                parent_macro_result_id=parent_macro_result_id,
                publication_channel=publication_channel,
                parent_research_snapshot_id=parent_research_snapshot_id,
                execution_run_id=execution_run_id,
                schema_version=schema_version,
                rule_version=rule_version,
                computed_at=computed_at,
                report_type=report_type,
                instrument_scope=instrument_scope,
                frequency=frequency,
            )
    except Exception as exc:
        _record_unavailable(
            session,
            flow_kind=flow_kind,
            semantic_key=semantic_key,
            report_type=report_type,
            parent_macro_result_id=parent_macro_result_id,
            publication_channel=publication_channel,
            parent_research_snapshot_id=parent_research_snapshot_id,
            execution_run_id=execution_run_id,
            reason=("flow_inputs_unproven" if isinstance(exc, FlowInputBindingError) else "flow_persistence_failed"),
            attempted_at=computed_at,
            status="unavailable" if isinstance(exc, FlowInputBindingError) else "failed",
        )
        return None
    record_flow_attempt(
        session,
        flow_kind=flow_kind,
        semantic_key=semantic_key,
        report_type=report_type,
        parent_macro_result_id=parent_macro_result_id,
        publication_channel=publication_channel,
        parent_research_snapshot_id=parent_research_snapshot_id,
        execution_run_id=execution_run_id,
        result_id=saved["result_id"],
        status="ready",
        attempted_at=computed_at,
    )
    return saved["result_id"]


def _record_unavailable(session, *, flow_kind: str, semantic_key: str, report_type: str | None,
                        parent_macro_result_id: str | None, publication_channel: str,
                        parent_research_snapshot_id: str | None, execution_run_id: str | None,
                        reason: str, attempted_at: datetime | None = None,
                        status: str = "unavailable") -> None:
    record_flow_attempt(
        session,
        flow_kind=flow_kind,
        semantic_key=semantic_key,
        report_type=report_type,
        parent_macro_result_id=parent_macro_result_id,
        publication_channel=publication_channel,
        parent_research_snapshot_id=parent_research_snapshot_id,
        execution_run_id=execution_run_id,
        status=status,
        reason=reason,
        attempted_at=attempted_at or datetime.now(UTC),
    )


def _diagnostic_rows(diagnostics: Mapping[str, Any] | None, report_type: str) -> list[dict[str, Any]]:
    """Flatten the existing pure flow diagnostic into bounded typed rows."""

    if not isinstance(diagnostics, Mapping):
        return []
    report = (diagnostics.get("reports") or {}).get(report_type)
    if not isinstance(report, Mapping):
        return []
    rows: list[dict[str, Any]] = []
    rows.append({
        "report_type": report_type,
        "diagnostic_code": "classification",
        "status": report.get("status") or "unknown",
        "classification": report.get("classification"),
        "classification_status": report.get("classification_status"),
        "reason": report.get("classification_reason"),
        "source_refs": list(report.get("source_refs") or []),
    })
    window = report.get("window")
    if isinstance(window, Mapping):
        rows.append({
            "report_type": report_type,
            "diagnostic_code": "price_window",
            "status": window.get("status") or "unknown",
            "window_key": "cot_to_price",
            "reason": window.get("reason"),
            "source_refs": list(window.get("source_refs") or []),
        })
    contraction = report.get("position_contraction")
    if isinstance(contraction, Mapping):
        rows.append({
            "report_type": report_type,
            "diagnostic_code": "position_contraction",
            "status": contraction.get("status") or "unknown",
            "classification": contraction.get("classification"),
            "classification_status": "observed" if contraction.get("regime") == "position_contraction" else "not_confirmed",
            "reason": contraction.get("reason"),
            "source_refs": [],
        })
    for ordinal, limitation in enumerate(report.get("limitations") or []):
        rows.append({
            "report_type": report_type,
            "diagnostic_code": f"limitation_{ordinal}",
            "status": "blocked",
            "limitation": str(limitation),
            "source_refs": [],
        })
    return rows


def _aliases(run_id: str | None, branch: str, *, kind: str = "run") -> list[dict[str, str]]:
    if not run_id:
        return []
    return [{"kind": kind, "value": f"{run_id}:{branch}"}]


__all__ = [
    "FLOW_COT_RULE_VERSION",
    "FLOW_ETF_RULE_VERSION",
    "persist_flow_results",
    "persist_research_flow_results",
    "_diagnostic_rows",
]
