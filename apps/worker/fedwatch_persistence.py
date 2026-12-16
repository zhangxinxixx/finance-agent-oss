"""Background persistence adapter for the typed FedWatch result store.

This adapter only binds the factor already produced by
``build_fedwatch_factors`` to the exact DWD rows selected for that evaluation.
It does not collect, read artifacts, recompute factors, or commit.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.warehouse_fedwatch import FedWatchContextFact, FedWatchSourceEvidence
from database.models.warehouse_sources import FedWatchFuturesFact, FedWatchProbabilityFact
from database.queries.fedwatch_results import save_fedwatch_result


def persist_fedwatch_factor(
    session: Session,
    *,
    snapshot: Mapping[str, Any],
    factor: Mapping[str, Any],
    warehouse_input: Mapping[str, Any] | None = None,
    input_bindings: Iterable[Mapping[str, Any]] | None = None,
    aliases: Iterable[Mapping[str, Any] | tuple[str, str]] | None = None,
    persisted_at: datetime | str | None = None,
    research_publishability: str = "unknown",
    strategy_eligibility: str = "unknown",
    strategy_eligibility_reason: str | None = None,
) -> dict[str, Any]:
    """Stage one typed factor and its exact DWD lineage in the caller transaction."""

    if input_bindings is None:
        if warehouse_input is None:
            raise ValueError("warehouse_input or explicit input_bindings is required")
        input_bindings = build_fedwatch_input_bindings(
            session, snapshot=snapshot, warehouse_input=warehouse_input,
        )
    return save_fedwatch_result(
        session,
        factor,
        snapshot=snapshot,
        input_bindings=input_bindings,
        aliases=aliases,
        persisted_at=persisted_at,
        research_publishability=research_publishability,
        strategy_eligibility=strategy_eligibility,
        strategy_eligibility_reason=strategy_eligibility_reason,
    )


def build_fedwatch_input_bindings(
    session: Session,
    *,
    snapshot: Mapping[str, Any],
    warehouse_input: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Resolve the DWD context and rows used by the existing warehouse reader.

    DWD facts are selected by their source snapshot and the exact output grain
    returned to the factor builder.  No raw or ODS body is copied into the
    result store.
    """

    snapshot_id = _required(snapshot.get("snapshot_id"), "snapshot.snapshot_id")
    context_id = warehouse_input.get("warehouse_context_id")
    if isinstance(context_id, bool) or not isinstance(context_id, int):
        raise ValueError("warehouse_input.warehouse_context_id is required")
    context = session.get(FedWatchContextFact, context_id)
    if context is None:
        raise ValueError("exact DWD FedWatch context is missing")
    if context.source_snapshot_id != snapshot_id:
        raise ValueError("DWD context source snapshot does not match FedWatch snapshot")
    # ``warehouse_input.as_of`` is the source observation time, while the
    # reader's PIT cutoff also admits the collection event that produced it.
    # Use collection/evaluation time for the DWD row eligibility check.
    cutoff = _time(
        snapshot.get("collected_at")
        or warehouse_input.get("collected_at")
        or warehouse_input.get("as_of")
        or context.source_as_of
    )
    bindings: list[dict[str, Any]] = [
        _binding(
            kind="dwd_context", table="dwh_fedwatch_context", record_id=str(context.id),
            snapshot_id=snapshot_id, role="context", version_hash=context.version_sha256,
            content_hash=context.content_hash, source_as_of=context.source_as_of,
            collected_at=context.collected_at, source_url=context.source_url,
            source_ref={"source": context.source, "batch_id": context.batch_id},
        )
    ]
    if context.target_present:
        bindings.append(
            _binding(
                kind="target", table="dwh_fedwatch_context", record_id=str(context.id),
                snapshot_id=snapshot_id, role="official_target", version_hash=context.version_sha256,
                content_hash=context.content_hash, source_as_of=context.source_as_of,
                collected_at=context.collected_at, source_url=context.source_url,
                source_ref={"source": context.source, "batch_id": context.batch_id},
            )
        )

    requested_probability_keys = {
        (
            str(item.get("meeting_date")), str(item.get("comparison_window")),
            _decimal_key(item.get("target_low")), _decimal_key(item.get("target_high")),
        )
        for item in warehouse_input.get("rows") or []
    }
    probability_rows = session.scalars(
        select(FedWatchProbabilityFact).where(
            FedWatchProbabilityFact.source_snapshot_id == snapshot_id,
            FedWatchProbabilityFact.collected_at <= cutoff,
            (FedWatchProbabilityFact.snapshot_as_of.is_(None) | (FedWatchProbabilityFact.snapshot_as_of <= cutoff)),
        ).order_by(FedWatchProbabilityFact.id.desc())
    ).all()
    selected_probability: dict[tuple, FedWatchProbabilityFact] = {}
    for row in probability_rows:
        key = (
            row.meeting_date.isoformat(), row.comparison_window,
            _decimal_key(row.target_low), _decimal_key(row.target_high),
        )
        if key in requested_probability_keys and key not in selected_probability:
            selected_probability[key] = row
    if requested_probability_keys and set(selected_probability) != requested_probability_keys:
        missing = sorted(requested_probability_keys - set(selected_probability), key=str)
        raise ValueError(f"exact DWD probability rows are missing: {missing[:3]}")
    for row in sorted(selected_probability.values(), key=lambda value: value.id):
        bindings.append(
            _binding(
                kind="dwd_probability", table="dwh_fact_fedwatch_probability", record_id=str(row.id),
                snapshot_id=snapshot_id, role="probability", version_hash=row.version_sha256,
                content_hash=row.content_hash, source_as_of=row.observation_as_of,
                collected_at=row.collected_at, source_url=row.source_url,
                source_ref={"meeting_date": row.meeting_date.isoformat(), "comparison_window": row.comparison_window},
            )
        )

    requested_futures = {str(item.get("contract_ref")) for item in warehouse_input.get("futures") or []}
    future_rows = session.scalars(
        select(FedWatchFuturesFact).where(
            FedWatchFuturesFact.source_snapshot_id == snapshot_id,
            FedWatchFuturesFact.collected_at <= cutoff,
            (FedWatchFuturesFact.snapshot_as_of.is_(None) | (FedWatchFuturesFact.snapshot_as_of <= cutoff)),
        ).order_by(FedWatchFuturesFact.id.desc())
    ).all()
    selected_futures: dict[str, FedWatchFuturesFact] = {}
    for row in future_rows:
        if row.contract_ref in requested_futures and row.contract_ref not in selected_futures:
            selected_futures[row.contract_ref] = row
    if requested_futures and set(selected_futures) != requested_futures:
        missing = sorted(requested_futures - set(selected_futures))
        raise ValueError(f"exact DWD futures rows are missing: {missing[:3]}")
    for row in sorted(selected_futures.values(), key=lambda value: value.id):
        bindings.append(
            _binding(
                kind="dwd_futures", table="dwh_fact_fedwatch_futures", record_id=str(row.id),
                snapshot_id=snapshot_id, role="futures", version_hash=row.version_sha256,
                content_hash=row.content_hash, source_as_of=row.observation_as_of,
                collected_at=row.collected_at, source_url=row.source_url,
                source_ref={"contract_ref": row.contract_ref},
            )
        )

    for evidence in session.scalars(
        select(FedWatchSourceEvidence).where(FedWatchSourceEvidence.context_id == context.id)
        .order_by(FedWatchSourceEvidence.scope, FedWatchSourceEvidence.ordinal)
    ).all():
        bindings.append(
            _binding(
                kind="dwd_evidence", table="dwh_fedwatch_source_evidence", record_id=str(evidence.id),
                snapshot_id=snapshot_id, role=evidence.scope, version_hash=evidence.sha256,
                content_hash=evidence.content_hash, source_as_of=evidence.retrieved_at,
                collected_at=evidence.retrieved_at, source_url=evidence.source_url,
                source_ref={"scope": evidence.scope, "ordinal": evidence.ordinal},
            )
        )
    return bindings


def _binding(*, kind, table, record_id, snapshot_id, role, version_hash, content_hash,
             source_as_of, collected_at, source_url, source_ref):
    return {
        "input_kind": kind, "dwd_table": table, "dwd_record_id": record_id,
        "role": role, "source_snapshot_id": snapshot_id,
        "version_sha256": version_hash, "content_hash": content_hash,
        "source_as_of": _iso(source_as_of), "collected_at": _iso(collected_at),
        "source_url": source_url, "source_ref": source_ref,
    }


def _required(value, field):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} is required")
    return value


def _time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime):
        raise ValueError("FedWatch lineage timestamp is required")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("FedWatch lineage timestamps require timezone")
    return value.astimezone(UTC)


def _iso(value):
    return _time(value).isoformat().replace("+00:00", "Z") if value is not None else None


def _decimal_key(value):
    return format(Decimal(str(value)).normalize(), "f")


persist_typed_fedwatch_factor = persist_fedwatch_factor
