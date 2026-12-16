"""Caller-owned persistence and database-only reads for typed FedWatch results.

The producer receives the already-computed factor and writes its named output
grain.  This module never runs the factor builder, reads artifacts, collects a
source, or commits the caller's transaction.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping
from uuid import uuid4

from sqlalchemy import nullslast, select
from sqlalchemy.orm import Session, selectinload

from database.models.fedwatch_results import (
    FedWatchResult,
    FedWatchResultAlias,
    FedWatchResultComparison,
    FedWatchResultComparisonBin,
    FedWatchResultConfirmation,
    FedWatchResultConfirmationItem,
    FedWatchResultCoverage,
    FedWatchResultDistribution,
    FedWatchResultHorizon,
    FedWatchResultInput,
    FedWatchResultMeeting,
    FedWatchResultQuality,
    FedWatchResultRepricing,
    FedWatchResultRepricingDriver,
    FedWatchResultTarget,
)


class FedWatchResultConflictError(ValueError):
    """The semantic identity already has different content or lineage."""


def save_fedwatch_result(
    session: Session,
    factor: Mapping[str, Any],
    *,
    snapshot: Mapping[str, Any] | None = None,
    input_bindings: Iterable[Mapping[str, Any]] | None = None,
    aliases: Iterable[Mapping[str, Any] | tuple[str, str]] | None = None,
    persisted_at: datetime | str | None = None,
    research_publishability: str = "unknown",
    strategy_eligibility: str = "unknown",
    strategy_eligibility_reason: str | None = None,
    allow_unproven: bool = False,
) -> dict[str, Any]:
    """Validate and stage a typed factor result without committing.

    ``input_bindings`` must identify the exact DWD revisions selected by the
    worker.  ``allow_unproven`` is intentionally explicit for diagnostic tests;
    unproven rows are stored for audit but are never returned by the read API.
    """

    normalized_factor = _normalize_json(factor, "factor")
    if not isinstance(normalized_factor, dict):
        raise ValueError("factor must be a dictionary")
    snapshot_id = _required_string(normalized_factor.get("snapshot_id"), "factor.snapshot_id")
    factor_version = _required_string(
        normalized_factor.get("factor_version", normalized_factor.get("version")),
        "factor.factor_version",
    )
    schema_version = _required_string(normalized_factor.get("schema_version"), "factor.schema_version")
    rule_version = _required_string(
        (normalized_factor.get("repricing") or {}).get("rule_version") or factor_version,
        "factor.rule_version",
    )
    evaluated_at = _parse_datetime(normalized_factor.get("as_of"), "factor.as_of")
    health = _mapping(normalized_factor.get("health"), "factor.health")
    source_as_of = _parse_optional_datetime(health.get("source_as_of"), "factor.health.source_as_of")
    collected_at = _parse_optional_datetime(health.get("collected_at"), "factor.health.collected_at")

    snapshot_data = dict(snapshot or {})
    if snapshot_data and str(snapshot_data.get("snapshot_id")) != snapshot_id:
        raise ValueError("snapshot.snapshot_id must match factor.snapshot_id")
    source = _required_string(
        snapshot_data.get("source") or normalized_factor.get("source") or "cme_fedwatch_free",
        "source",
    )
    source_content_hash = _optional_hash(snapshot_data.get("content_hash"), "snapshot.content_hash")
    if collected_at is None:
        collected_at = _parse_optional_datetime(snapshot_data.get("collected_at"), "snapshot.collected_at")
    if source_as_of is None:
        source_as_of = _parse_optional_datetime(snapshot_data.get("as_of"), "snapshot.as_of")
    if collected_at is not None and source_as_of is not None and source_as_of > collected_at:
        raise ValueError("source_as_of cannot be later than collected_at")

    normalized_inputs = _normalize_inputs(
        input_bindings,
        snapshot_id=snapshot_id,
        source=source,
        source_content_hash=source_content_hash,
    )
    if not normalized_inputs:
        if not allow_unproven:
            raise ValueError("exact typed input bindings are required")
        normalized_inputs = [
            {
                "ordinal": 0,
                "input_kind": "raw_snapshot",
                "dwd_table": "fedwatch_raw_snapshot",
                "dwd_record_id": snapshot_id,
                "role": "raw",
                "source_snapshot_id": snapshot_id,
                "version_sha256": None,
                "content_hash": source_content_hash,
                "source_as_of": source_as_of,
                "collected_at": collected_at,
                "source_url": snapshot_data.get("source_url"),
                "source_ref": {"source": source, "proven": False},
            }
        ]
    input_identity_status = "proven" if _inputs_are_proven(normalized_inputs) else "unproven"
    if input_identity_status != "proven" and not allow_unproven:
        raise ValueError("input bindings are not exact typed DWD revisions")
    input_set_hash = _hash_payload(_input_identity_payload(normalized_inputs))
    semantic_identity_hash = _hash_payload(
        {
            "source_identity": source_content_hash or snapshot_id,
            "source_as_of": _iso(source_as_of),
            "schema_version": schema_version,
            "factor_version": factor_version,
            "rule_version": rule_version,
            "input_set_hash": input_set_hash,
        }
    )
    persisted_time = _parse_datetime(persisted_at, "persisted_at") if persisted_at is not None else datetime.now(UTC)
    allowed_staleness_seconds = _nonnegative_int(
        health.get("allowed_staleness_seconds", 3600), "factor.health.allowed_staleness_seconds"
    )
    source_health_status = _required_string(health.get("status", "unknown"), "factor.health.status")
    source_health_actionable = _bool(health.get("actionable", False), "factor.health.actionable")
    research_publishability = _enum(
        research_publishability, {"publishable", "blocked", "unknown"}, "research_publishability"
    )
    strategy_eligibility = _enum(
        strategy_eligibility, {"eligible", "blocked", "unknown"}, "strategy_eligibility"
    )
    strategy_eligibility_reason = _optional_string(strategy_eligibility_reason, "strategy_eligibility_reason")
    content_hash = _hash_payload({
        "factor": normalized_factor,
        "research_publishability": research_publishability,
        "strategy_eligibility": strategy_eligibility,
        "strategy_eligibility_reason": strategy_eligibility_reason,
    })

    existing = session.scalar(
        select(FedWatchResult).where(FedWatchResult.semantic_identity_hash == semantic_identity_hash)
    )
    if existing is not None:
        if existing.content_hash != content_hash or existing.input_set_hash != input_set_hash:
            raise FedWatchResultConflictError("semantic identity already exists with conflicting content")
        _stage_aliases(session, existing, aliases)
        return {"result_id": existing.result_id, "semantic_identity_hash": semantic_identity_hash,
                "content_hash": content_hash, "input_set_hash": input_set_hash,
                "input_identity_status": existing.input_identity_status, "idempotent": True}

    result = FedWatchResult(
        result_id=str(uuid4()),
        source_snapshot_id=snapshot_id,
        source=source,
        source_content_hash=source_content_hash,
        source_as_of=source_as_of,
        collected_at=collected_at,
        evaluated_at=evaluated_at,
        computed_at=evaluated_at,
        persisted_at=persisted_time,
        schema_version=schema_version,
        factor_version=factor_version,
        rule_version=rule_version,
        input_set_hash=input_set_hash,
        semantic_identity_hash=semantic_identity_hash,
        content_hash=content_hash,
        input_identity_status=input_identity_status,
        status=_required_string(normalized_factor.get("status", "unavailable"), "factor.status"),
        reason=_optional_string(normalized_factor.get("reason"), "factor.reason"),
        source_health_status=source_health_status,
        source_health_reason=_optional_string(health.get("reason"), "factor.health.reason"),
        source_health_actionable=source_health_actionable,
        allowed_staleness_seconds=allowed_staleness_seconds,
        research_publishability=research_publishability,
        strategy_eligibility=strategy_eligibility,
        strategy_eligibility_reason=strategy_eligibility_reason,
        source_refs=_copy_list(normalized_factor.get("source_refs"), "factor.source_refs"),
        warnings=_copy_list(normalized_factor.get("warnings", []), "factor.warnings"),
        factor_metadata=_factor_metadata(normalized_factor),
    )
    _populate_result(result, normalized_factor)
    for ordinal, item in enumerate(normalized_inputs):
        result.inputs.append(FedWatchResultInput(result=result, **item))
    session.add(result)
    session.flush()
    _stage_aliases(session, result, aliases)
    return {"result_id": result.result_id, "semantic_identity_hash": semantic_identity_hash,
            "content_hash": content_hash, "input_set_hash": input_set_hash,
            "input_identity_status": input_identity_status, "idempotent": False}


def persist_fedwatch_result(*args, **kwargs):
    """Producer-facing alias with the same caller-owned transaction contract."""

    return save_fedwatch_result(*args, **kwargs)


save_typed_fedwatch_result = save_fedwatch_result


def get_latest_fedwatch_result(session: Session, *, as_of: datetime | str | None = None) -> dict[str, Any] | None:
    """Read the newest proven typed result whose evaluation is in the cutoff."""

    # Select the newest candidate first, including unproven/invalid rows.  A
    # newer candidate must block an older proven result rather than silently
    # falling back to it; this is the typed equivalent of latest-attempt
    # invalidation in the raw read service.
    statement = _result_select()
    cutoff = _parse_optional_datetime(as_of, "as_of")
    if cutoff is not None:
        statement = statement.where(
            FedWatchResult.evaluated_at <= cutoff,
            (FedWatchResult.collected_at.is_(None) | (FedWatchResult.collected_at <= cutoff)),
            (FedWatchResult.source_as_of.is_(None) | (FedWatchResult.source_as_of <= cutoff)),
        )
    statement = statement.order_by(
        FedWatchResult.evaluated_at.desc(),
        FedWatchResult.persisted_at.desc(),
        nullslast(FedWatchResult.source_as_of.desc()),
        FedWatchResult.result_id.desc(),
    ).limit(1)
    row = session.scalars(statement).first()
    if row is None or row.input_identity_status != "proven" or not row.inputs:
        return None
    return _result_to_factor(row)


def get_fedwatch_result_history(
    session: Session,
    *,
    meeting_date: str | None = None,
    limit: int = 30,
    as_of: datetime | str | None = None,
) -> dict[str, Any]:
    """Return a bounded typed-result history; no filesystem or factor rebuild."""

    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    cutoff = _parse_optional_datetime(as_of, "as_of")
    statement = _result_select().where(FedWatchResult.input_identity_status == "proven", FedWatchResult.inputs.any())
    if cutoff is not None:
        statement = statement.where(FedWatchResult.evaluated_at <= cutoff)
    statement = statement.order_by(
        FedWatchResult.evaluated_at.desc(),
        FedWatchResult.persisted_at.desc(),
        nullslast(FedWatchResult.source_as_of.desc()),
        FedWatchResult.result_id.desc(),
    ).limit(min(limit * 5, 500))
    items: list[dict[str, Any]] = []
    for row in session.scalars(statement).all():
        factor = _result_to_factor(row)
        path = factor.get("market_implied_path") or {}
        if meeting_date and not any(
            str(item.get("meeting_date") or "") == meeting_date for item in path.get("meetings") or []
        ):
            continue
        items.append({
            "snapshot_id": row.source_snapshot_id,
            "as_of": _iso(row.evaluated_at),
            "source_as_of": _iso(row.source_as_of) if row.source_as_of else factor.get("source_as_of"),
            "status": (factor.get("health") or {}).get("status") or factor.get("status") or "available",
            "quality_summary": (factor.get("health") or {}).get("quality_summary"),
            "official_policy": factor.get("official_policy"),
            "next_meeting": path.get("next_meeting"),
            "year_end": path.get("year_end"),
            "repricing": factor.get("repricing"),
            "meetings": list(path.get("meetings") or []),
            "source_refs": list(row.source_refs or factor.get("source_refs") or []),
            "result_id": row.result_id,
            "schema_version": row.schema_version,
            "rule_version": row.rule_version,
        })
        if len(items) >= limit:
            break
    return {"as_of": _iso(cutoff) if cutoff else None, "items": items, "count": len(items), "page_layer": "ADS"}


def _result_select():
    return select(FedWatchResult).options(
        selectinload(FedWatchResult.inputs),
        selectinload(FedWatchResult.aliases),
        selectinload(FedWatchResult.meetings).selectinload(FedWatchResultMeeting.distributions),
        selectinload(FedWatchResult.meetings).selectinload(FedWatchResultMeeting.comparisons).selectinload(
            FedWatchResultComparison.bin_deltas
        ),
        selectinload(FedWatchResult.distributions),
        selectinload(FedWatchResult.comparisons).selectinload(FedWatchResultComparison.bin_deltas),
        selectinload(FedWatchResult.target),
        selectinload(FedWatchResult.quality),
        selectinload(FedWatchResult.coverage),
        selectinload(FedWatchResult.horizons),
        selectinload(FedWatchResult.repricing).selectinload(FedWatchResultRepricing.drivers),
        selectinload(FedWatchResult.confirmation).selectinload(FedWatchResultConfirmation.items),
    )


def _populate_result(result: FedWatchResult, factor: dict[str, Any]) -> None:
    path = _mapping(factor.get("market_implied_path"), "factor.market_implied_path")
    meeting_by_date: dict[str, FedWatchResultMeeting] = {}
    comparisons_by_key: dict[tuple[str, str], FedWatchResultComparison] = {}
    for ordinal, raw in enumerate(path.get("meetings") or []):
        meeting = _meeting_model(result, raw, ordinal)
        result.meetings.append(meeting)
        meeting_by_date[meeting.meeting_date.isoformat()] = meeting
        for bin_ordinal, item in enumerate(raw.get("bins") or []):
            result.distributions.append(_distribution_model(result, meeting, item, "current", bin_ordinal))
        for comparison_ordinal, (window, comparison) in enumerate(
            sorted((raw.get("comparisons") or {}).items())
        ):
            comparison_model = _comparison_model(result, meeting, window, comparison, comparison_ordinal)
            result.comparisons.append(comparison_model)
            comparisons_by_key[(meeting.meeting_date.isoformat(), window)] = comparison_model
            for bin_ordinal, item in enumerate(
                comparison.get("bin_probability_deltas_pp")
                or comparison.get("bin_probability_deltas")
                or []
            ):
                comparison_model.bin_deltas.append(
                    FedWatchResultComparisonBin(
                        id=str(uuid4()),
                        result_id=result.result_id,
                        comparison=comparison_model,
                        ordinal=bin_ordinal,
                        target_low=_decimal(item.get("target_low"), "comparison.target_low"),
                        target_high=_decimal(item.get("target_high"), "comparison.target_high"),
                        delta_pp=_decimal(item.get("delta_pp"), "comparison.delta_pp"),
                    )
                )

    official = _mapping(factor.get("official_policy"), "factor.official_policy")
    result.target = FedWatchResultTarget(
        id=str(uuid4()),
        result_id=result.result_id,
        status=_required_string(official.get("status", "missing"), "official_policy.status"),
        reason=_optional_string(official.get("reason"), "official_policy.reason"),
        lower=_decimal(official.get("lower"), "official_policy.lower"),
        upper=_decimal(official.get("upper"), "official_policy.upper"),
        midpoint=_decimal(official.get("midpoint"), "official_policy.midpoint"),
        rate_unit=_required_string(official.get("rate_unit", "percent"), "official_policy.rate_unit"),
        effective_at=_parse_optional_datetime(official.get("effective_at"), "official_policy.effective_at"),
        published_at=_parse_optional_datetime(official.get("published_at"), "official_policy.published_at"),
        timestamp_precision=_optional_string(official.get("timestamp_precision"), "official_policy.timestamp_precision"),
        availability_convention=_optional_string(official.get("availability_convention"), "official_policy.availability_convention"),
        source_refs=_copy_list(official.get("source_refs", []), "official_policy.source_refs"),
    )

    health = _mapping(factor.get("health"), "factor.health")
    quality = health.get("quality_summary")
    if isinstance(quality, Mapping):
        coverage = quality.get("comparison_coverage") or {}
        result.quality = FedWatchResultQuality(
            id=str(uuid4()),
            result_id=result.result_id,
            quality_status=_required_string(quality.get("quality_status", "unknown"), "quality.quality_status"),
            meeting_count=_nonnegative_int(quality.get("meeting_count", 0), "quality.meeting_count"),
            probability_row_count=_nonnegative_int(quality.get("probability_row_count", 0), "quality.probability_row_count"),
            comparison_current_count=_nonnegative_int(coverage.get("current", 0), "quality.current"),
            comparison_1d_count=_nonnegative_int(coverage.get("1d", 0), "quality.1d"),
            comparison_1w_count=_nonnegative_int(coverage.get("1w", 0), "quality.1w"),
            comparison_1m_count=_nonnegative_int(coverage.get("1m", 0), "quality.1m"),
            raw_response_count=_nonnegative_int(quality.get("raw_response_count", 0), "quality.raw_response_count"),
            raw_capture_count=_nonnegative_int(quality.get("raw_capture_count", 0), "quality.raw_capture_count"),
            available_tab_count=_optional_nonnegative_int(quality.get("available_tab_count"), "quality.available_tab_count"),
            captured_tab_count=_optional_nonnegative_int(quality.get("captured_tab_count"), "quality.captured_tab_count"),
            all_meeting_tabs_captured=_optional_bool(quality.get("all_meeting_tabs_captured"), "quality.all_meeting_tabs_captured"),
            raw_hash_verified=_optional_bool(quality.get("raw_hash_verified"), "quality.raw_hash_verified"),
            hash_verification_scope=_optional_string(quality.get("hash_verification_scope"), "quality.hash_verification_scope"),
            source_observed_at=_parse_optional_datetime(quality.get("source_observed_at"), "quality.source_observed_at"),
            source_window_start=_parse_optional_datetime(quality.get("source_window_start"), "quality.source_window_start"),
            ingested_at=_parse_optional_datetime(quality.get("ingested_at"), "quality.ingested_at"),
            missing=_copy_list(quality.get("missing", []), "quality.missing"),
        )

    next_meeting = path.get("next_meeting") if isinstance(path.get("next_meeting"), Mapping) else None
    year_end = path.get("year_end") if isinstance(path.get("year_end"), Mapping) else None
    coverage_meta = path.get("coverage") if isinstance(path.get("coverage"), Mapping) else {}
    action_meta = path.get("meeting_action_probabilities") if isinstance(path.get("meeting_action_probabilities"), Mapping) else {}
    next_meeting_model = meeting_by_date.get(str(next_meeting.get("meeting_date"))) if next_meeting else None
    year_end_meeting_model = meeting_by_date.get(str(year_end.get("meeting_date"))) if year_end else None
    result.coverage = FedWatchResultCoverage(
        id=str(uuid4()),
        result_id=result.result_id,
        next_meeting_status=_required_string(coverage_meta.get("next_meeting", "missing"), "coverage.next_meeting"),
        next_two_status=_required_string(coverage_meta.get("next_two", "missing"), "coverage.next_two"),
        next_three_status=_required_string(coverage_meta.get("next_three", "missing"), "coverage.next_three"),
        year_end_status=_required_string(coverage_meta.get("year_end", "missing_for_source_calendar_year"), "coverage.year_end"),
        horizon12m_status=_required_string(coverage_meta.get("horizon12m", "unavailable"), "coverage.horizon12m"),
        next_meeting=next_meeting_model,
        year_end_meeting=year_end_meeting_model,
        probability_semantics=_required_string(path.get("probability_semantics", "not_available"), "path.probability_semantics"),
        expected_rate_definition=_required_string(path.get("expected_rate_definition", "not_available"), "path.expected_rate_definition"),
        meeting_action_status=_required_string(action_meta.get("status", "unavailable"), "path.meeting_action.status"),
        meeting_action_reason=_required_string(action_meta.get("reason", "not_available"), "path.meeting_action.reason"),
    )
    for key, horizon in _horizon_items(path):
        selected_date = horizon.get("selected_meeting_date")
        selected_meeting = meeting_by_date.get(str(selected_date)) if selected_date else None
        result.horizons.append(FedWatchResultHorizon(
            id=str(uuid4()),
            result_id=result.result_id,
            horizon_key=key,
            status=_required_string(horizon.get("status", "unavailable"), f"horizon.{key}.status"),
            target_date=_parse_date(horizon.get("target_date"), f"horizon.{key}.target_date"),
            selected_meeting=selected_meeting,
            selected_meeting_date=_parse_optional_date(selected_date, f"horizon.{key}.selected_meeting_date"),
            gap_days=_optional_int(horizon.get("gap_days"), f"horizon.{key}.gap_days"),
            selection_basis=_required_string(horizon.get("selection_basis", ""), f"horizon.{key}.selection_basis"),
        ))

    repricing = _mapping(factor.get("repricing"), "factor.repricing")
    repricing_model = FedWatchResultRepricing(
        id=str(uuid4()),
        result_id=result.result_id,
        status=_required_string(repricing.get("status", "unavailable"), "repricing.status"),
        reason=_optional_string(repricing.get("reason"), "repricing.reason"),
        direction=_optional_string(repricing.get("direction"), "repricing.direction"),
        strength=_optional_string(repricing.get("strength"), "repricing.strength"),
        score=_decimal(repricing.get("score"), "repricing.score"),
        score_scale=_optional_string(repricing.get("score_scale"), "repricing.score_scale"),
        meeting_focus=_parse_optional_date(repricing.get("meeting_focus"), "repricing.meeting_focus"),
        focus_horizon=_optional_string(repricing.get("focus_horizon"), "repricing.focus_horizon"),
        path_pattern=_optional_string(repricing.get("path_pattern"), "repricing.path_pattern"),
        conflicting_evidence=_optional_bool(repricing.get("conflicting_evidence"), "repricing.conflicting_evidence"),
        as_of=_parse_optional_datetime(repricing.get("as_of"), "repricing.as_of"),
        rule_version=_required_string(repricing.get("rule_version", result.rule_version), "repricing.rule_version"),
        confirmation_included_in_score=_bool(repricing.get("confirmation_included_in_score", False), "repricing.confirmation_included_in_score"),
        delta_1d_bp=_decimal(repricing.get("delta_1d_bp"), "repricing.delta_1d_bp"),
        delta_1w_bp=_decimal(repricing.get("delta_1w_bp"), "repricing.delta_1w_bp"),
        delta_1m_bp=_decimal(repricing.get("delta_1m_bp"), "repricing.delta_1m_bp"),
        interpretation=_optional_string(repricing.get("interpretation"), "repricing.interpretation"),
    )
    result.repricing = repricing_model
    for ordinal, driver in enumerate(repricing.get("drivers") or []):
        driver = _mapping(driver, f"repricing.drivers[{ordinal}]")
        repricing_model.drivers.append(FedWatchResultRepricingDriver(
            id=str(uuid4()),
            result_id=result.result_id,
            ordinal=ordinal,
            horizon=_required_string(driver.get("horizon"), f"driver[{ordinal}].horizon"),
            meeting_date=_parse_date(driver.get("meeting_date"), f"driver[{ordinal}].meeting_date"),
            comparison_window=_required_string(driver.get("comparison_window"), f"driver[{ordinal}].comparison_window"),
            current_source_as_of=_parse_datetime(driver.get("current_source_as_of"), f"driver[{ordinal}].current_source_as_of"),
            comparison_source_as_of=_parse_datetime(driver.get("comparison_source_as_of"), f"driver[{ordinal}].comparison_source_as_of"),
            expected_rate_delta_bp=_decimal_required(driver.get("expected_rate_delta_bp"), f"driver[{ordinal}].expected_rate_delta_bp"),
            expected_change_delta_bp=_decimal(driver.get("expected_change_delta_bp"), f"driver[{ordinal}].expected_change_delta_bp"),
            cut_probability_delta_pp=_decimal(driver.get("cut_probability_delta_pp"), f"driver[{ordinal}].cut_probability_delta_pp"),
            hold_probability_delta_pp=_decimal(driver.get("hold_probability_delta_pp"), f"driver[{ordinal}].hold_probability_delta_pp"),
            hike_probability_delta_pp=_decimal(driver.get("hike_probability_delta_pp"), f"driver[{ordinal}].hike_probability_delta_pp"),
            prob_below_current_target_delta_pp=_decimal(driver.get("prob_below_current_target_delta_pp"), f"driver[{ordinal}].prob_below_current_target_delta_pp"),
            prob_at_current_target_delta_pp=_decimal(driver.get("prob_at_current_target_delta_pp"), f"driver[{ordinal}].prob_at_current_target_delta_pp"),
            prob_above_current_target_delta_pp=_decimal(driver.get("prob_above_current_target_delta_pp"), f"driver[{ordinal}].prob_above_current_target_delta_pp"),
            weight=_decimal_required(driver.get("weight"), f"driver[{ordinal}].weight"),
        ))

    confirmation = _mapping(factor.get("confirmation"), "factor.confirmation")
    confirmation_model = FedWatchResultConfirmation(
        id=str(uuid4()),
        result_id=result.result_id,
        status=_required_string(confirmation.get("status", "missing"), "confirmation.status"),
        reason=_optional_string(confirmation.get("reason"), "confirmation.reason"),
        included_in_repricing_score=_bool(confirmation.get("included_in_repricing_score", False), "confirmation.included_in_repricing_score"),
    )
    result.confirmation = confirmation_model
    for ordinal, (key, item) in enumerate(sorted((confirmation.get("items") or {}).items())):
        item = _mapping(item, f"confirmation.items.{key}")
        value = item.get("change_bp") if key in {"two_year", "2y", "real10y"} else item.get("change_pct")
        confirmation_model.items.append(FedWatchResultConfirmationItem(
            id=str(uuid4()),
            result_id=result.result_id,
            ordinal=ordinal,
            canonical_key=_required_string(key, "confirmation.canonical_key"),
            status=_required_string(item.get("status", "missing"), f"confirmation.{key}.status"),
            reason=_optional_string(item.get("reason"), f"confirmation.{key}.reason"),
            as_of=_parse_optional_datetime(item.get("as_of"), f"confirmation.{key}.as_of"),
            age_seconds=_decimal(item.get("age_seconds"), f"confirmation.{key}.age_seconds"),
            change_bp=_decimal(value, f"confirmation.{key}.change_bp" if key in {"two_year", "2y", "real10y"} else f"confirmation.{key}.change_pct"),
            change_pct=_decimal(item.get("change_pct"), f"confirmation.{key}.change_pct"),
            signal=_optional_string(item.get("signal"), f"confirmation.{key}.signal"),
            aligned_with_repricing=_optional_bool(item.get("aligned_with_repricing"), f"confirmation.{key}.aligned_with_repricing"),
            window_aligned=_optional_bool(item.get("window_aligned"), f"confirmation.{key}.window_aligned"),
            comparison_reason=_optional_string(item.get("comparison_reason"), f"confirmation.{key}.comparison_reason"),
            included_in_repricing_score=_bool(item.get("included_in_repricing_score", False), f"confirmation.{key}.included_in_repricing_score"),
            source_refs=_copy_list(item.get("source_refs", []), f"confirmation.{key}.source_refs"),
        ))


def _meeting_model(result: FedWatchResult, raw: Mapping[str, Any], ordinal: int) -> FedWatchResultMeeting:
    return FedWatchResultMeeting(
        id=str(uuid4()),
        result_id=result.result_id,
        ordinal=ordinal,
        meeting_date=_parse_date(raw.get("meeting_date"), f"meetings[{ordinal}].meeting_date"),
        source_as_of=_parse_datetime(raw.get("source_as_of"), f"meetings[{ordinal}].source_as_of"),
        contract_refs=_copy_list(raw.get("contract_refs", []), f"meetings[{ordinal}].contract_refs"),
        input_probability_mass=_decimal_required(raw.get("input_probability_mass"), f"meetings[{ordinal}].input_probability_mass"),
        normalization_applied=_bool(raw.get("normalization_applied", False), f"meetings[{ordinal}].normalization_applied"),
        expected_rate_pct=_decimal_required(raw.get("expected_rate_pct"), f"meetings[{ordinal}].expected_rate_pct"),
        implied_target_midpoint_expected_rate=_decimal_required(raw.get("implied_target_midpoint_expected_rate"), f"meetings[{ordinal}].implied_target_midpoint_expected_rate"),
        expected_change_bp=_decimal(raw.get("expected_change_bp"), f"meetings[{ordinal}].expected_change_bp"),
        equivalent_cumulative_25bp=_decimal(raw.get("equivalent_cumulative_25bp"), f"meetings[{ordinal}].equivalent_cumulative_25bp"),
        expected_cuts_25bp=_decimal(raw.get("expected_cuts_25bp"), f"meetings[{ordinal}].expected_cuts_25bp"),
        expected_hikes_25bp=_decimal(raw.get("expected_hikes_25bp"), f"meetings[{ordinal}].expected_hikes_25bp"),
        prob_below_current_target=_decimal(raw.get("prob_below_current_target"), f"meetings[{ordinal}].prob_below_current_target"),
        prob_at_current_target=_decimal(raw.get("prob_at_current_target"), f"meetings[{ordinal}].prob_at_current_target"),
        prob_above_current_target=_decimal(raw.get("prob_above_current_target"), f"meetings[{ordinal}].prob_above_current_target"),
        cut_probability=_decimal(raw.get("cut_probability"), f"meetings[{ordinal}].cut_probability"),
        hold_probability=_decimal(raw.get("hold_probability"), f"meetings[{ordinal}].hold_probability"),
        hike_probability=_decimal(raw.get("hike_probability"), f"meetings[{ordinal}].hike_probability"),
    )


def _distribution_model(result, meeting, raw, window, ordinal):
    target_low = _decimal_required(raw.get("target_low"), "distribution.target_low")
    target_high = _decimal_required(raw.get("target_high"), "distribution.target_high")
    probability = _decimal_required(raw.get("probability"), "distribution.probability")
    if target_low >= target_high:
        raise ValueError("distribution target range must be increasing")
    if probability < 0 or probability > 1:
        raise ValueError("distribution probability must be between 0 and 1")
    return FedWatchResultDistribution(
        result_id=result.result_id,
        meeting=meeting,
        ordinal=ordinal,
        comparison_window=window,
        source_as_of=meeting.source_as_of,
        target_low=target_low,
        target_high=target_high,
        probability=probability,
        policy_classification=_optional_string(raw.get("policy_classification"), "distribution.policy_classification"),
    )


def _comparison_model(result, meeting, window, raw, ordinal):
    return FedWatchResultComparison(
        id=str(uuid4()),
        result_id=result.result_id,
        meeting_id=meeting.id,
        ordinal=ordinal,
        comparison_window=_required_string(window, "comparison.window"),
        current_source_as_of=_parse_datetime(raw.get("current_source_as_of"), "comparison.current_source_as_of"),
        comparison_source_as_of=_parse_datetime(raw.get("comparison_source_as_of"), "comparison.comparison_source_as_of"),
        elapsed_calendar_days=_optional_int(raw.get("elapsed_calendar_days"), "comparison.elapsed_calendar_days"),
        elapsed_seconds=_decimal_required(raw.get("elapsed_seconds"), "comparison.elapsed_seconds"),
        expected_rate_delta_bp=_decimal_required(raw.get("expected_rate_delta_bp"), "comparison.expected_rate_delta_bp"),
        cut_probability_delta_pp=_decimal(raw.get("cut_probability_delta_pp"), "comparison.cut_probability_delta_pp"),
        hold_probability_delta_pp=_decimal(raw.get("hold_probability_delta_pp"), "comparison.hold_probability_delta_pp"),
        hike_probability_delta_pp=_decimal(raw.get("hike_probability_delta_pp"), "comparison.hike_probability_delta_pp"),
        prob_below_current_target_delta_pp=_decimal(raw.get("prob_below_current_target_delta_pp"), "comparison.prob_below_current_target_delta_pp"),
        prob_at_current_target_delta_pp=_decimal(raw.get("prob_at_current_target_delta_pp"), "comparison.prob_at_current_target_delta_pp"),
        prob_above_current_target_delta_pp=_decimal(raw.get("prob_above_current_target_delta_pp"), "comparison.prob_above_current_target_delta_pp"),
        expected_change_delta_bp=_decimal(raw.get("expected_change_delta_bp"), "comparison.expected_change_delta_bp"),
        target_comparison_basis=_required_string(raw.get("target_comparison_basis", ""), "comparison.target_comparison_basis"),
    )


def _result_to_factor(row: FedWatchResult) -> dict[str, Any]:
    meetings = sorted(row.meetings, key=lambda item: item.ordinal)
    comparisons = sorted(row.comparisons, key=lambda item: item.ordinal)
    comparison_by_meeting = {item.id: [] for item in meetings}
    for comparison in comparisons:
        comparison_by_meeting.setdefault(comparison.meeting_id, []).append(comparison)
    distributions = {(item.meeting_id, item.comparison_window): [] for item in row.distributions}
    for item in row.distributions:
        distributions.setdefault((item.meeting_id, item.comparison_window), []).append(item)
    meeting_payload: list[dict[str, Any]] = []
    meeting_payload_by_id: dict[str, dict[str, Any]] = {}
    for meeting in meetings:
        payload = {
            "meeting_date": meeting.meeting_date.isoformat(),
            "comparison_window": "current",
            "source_as_of": _iso(meeting.source_as_of),
            "contract_refs": copy.deepcopy(meeting.contract_refs or []),
            "input_probability_mass": _float(meeting.input_probability_mass),
            "normalization_applied": meeting.normalization_applied,
            "bins": [_distribution_to_dict(item) for item in sorted(distributions.get((meeting.id, "current"), []), key=lambda item: item.ordinal)],
            "expected_rate_pct": _float(meeting.expected_rate_pct),
            "implied_target_midpoint_expected_rate": _float(meeting.implied_target_midpoint_expected_rate),
            "expected_change_bp": _float_or_none(meeting.expected_change_bp),
            "equivalent_cumulative_25bp": _float_or_none(meeting.equivalent_cumulative_25bp),
            "expected_cuts_25bp": _float_or_none(meeting.expected_cuts_25bp),
            "expected_hikes_25bp": _float_or_none(meeting.expected_hikes_25bp),
            "prob_below_current_target": _float_or_none(meeting.prob_below_current_target),
            "prob_at_current_target": _float_or_none(meeting.prob_at_current_target),
            "prob_above_current_target": _float_or_none(meeting.prob_above_current_target),
            "cut_probability": _float_or_none(meeting.cut_probability),
            "hold_probability": _float_or_none(meeting.hold_probability),
            "hike_probability": _float_or_none(meeting.hike_probability),
            "comparisons": {},
        }
        for comparison in sorted(comparison_by_meeting.get(meeting.id, []), key=lambda item: item.ordinal):
            payload["comparisons"][comparison.comparison_window] = _comparison_to_dict(comparison)
        meeting_payload.append(payload)
        meeting_payload_by_id[meeting.id] = payload

    target = row.target
    official = {
        "status": target.status if target else "missing",
        "reason": target.reason if target else "official_target_not_persisted",
        "lower": _float_or_none(target.lower) if target else None,
        "upper": _float_or_none(target.upper) if target else None,
        "midpoint": _float_or_none(target.midpoint) if target else None,
        "rate_unit": target.rate_unit if target else "percent",
        "effective_at": _iso(target.effective_at) if target and target.effective_at else None,
        "published_at": _iso(target.published_at) if target and target.published_at else None,
        "source_refs": copy.deepcopy(target.source_refs or []) if target else [],
    }
    if target and target.timestamp_precision is not None:
        official["timestamp_precision"] = target.timestamp_precision
    if target and target.status == "available":
        official["availability_convention"] = target.availability_convention

    quality_summary = _quality_to_dict(row.quality)
    if isinstance(quality_summary, dict):
        quality_summary["snapshot_id"] = row.source_snapshot_id
    health = {
        "schema_version": "fedwatch_health.v1",
        "source": "fedwatch",
        "snapshot_id": row.source_snapshot_id,
        "status": row.source_health_status,
        "reason": row.source_health_reason,
        "actionable": row.source_health_actionable,
        "evaluated_at": _iso(row.evaluated_at),
        "source_as_of": _iso(row.source_as_of) if row.source_as_of else None,
        "collected_at": _iso(row.collected_at) if row.collected_at else None,
        "age_seconds": _age(row.evaluated_at, row.source_as_of),
        "last_updated": _iso(row.source_as_of) if row.source_as_of else None,
        "freshness_seconds": _age(row.evaluated_at, row.source_as_of),
        "allowed_staleness_seconds": row.allowed_staleness_seconds,
        "source_refs": copy.deepcopy(row.source_refs or []),
        "quality_summary": quality_summary,
    }
    path_meta = row.factor_metadata.get("path") if isinstance(row.factor_metadata, dict) else {}
    path_meta = dict(path_meta or {})
    path = {
        "status": path_meta.get("status", "available" if meeting_payload else "unavailable"),
        "probability_semantics": path_meta.get("probability_semantics"),
        "legacy_probability_aliases": copy.deepcopy(path_meta.get("legacy_probability_aliases") or {}),
        "expected_rate_definition": path_meta.get("expected_rate_definition"),
        "meeting_action_probabilities": {
            "status": row.coverage.meeting_action_status if row.coverage else "unavailable",
            "reason": row.coverage.meeting_action_reason if row.coverage else "joint_transition_distribution_not_available",
        },
        "reason": path_meta.get("reason"),
        "rate_unit": path_meta.get("rate_unit", "percent"),
        "probability_unit": path_meta.get("probability_unit", "fraction"),
        "delta_rate_unit": path_meta.get("delta_rate_unit", "basis_points"),
        "delta_probability_unit": path_meta.get("delta_probability_unit", "percentage_points"),
        "source_as_of": _iso(row.source_as_of) if row.source_as_of else None,
        "meetings": meeting_payload,
    }
    if row.coverage:
        path["next_meeting"] = meeting_payload_by_id.get(row.coverage.next_meeting_id)
        path["next_two"] = meeting_payload[:2]
        path["next_three"] = meeting_payload[:3]
        path["year_end"] = meeting_payload_by_id.get(row.coverage.year_end_meeting_id)
        path["coverage"] = {
            "next_meeting": row.coverage.next_meeting_status,
            "next_two": row.coverage.next_two_status,
            "next_three": row.coverage.next_three_status,
            "year_end": row.coverage.year_end_status,
            "horizon12m": row.coverage.horizon12m_status,
        }
    else:
        path.update(next_meeting=None, next_two=meeting_payload[:2], next_three=meeting_payload[:3], year_end=None,
                    coverage={"next_meeting": "missing", "next_two": "missing", "next_three": "missing",
                              "year_end": "missing_for_source_calendar_year", "horizon12m": "unavailable"})
    path["horizons"] = {item.horizon_key: _horizon_to_dict(item, meeting_payload_by_id) for item in sorted(row.horizons, key=lambda item: item.horizon_key)}
    path["horizon12m"] = path["horizons"].get("12m", {"status": "unavailable"})

    repricing = _repricing_to_dict(row.repricing)
    confirmation = _confirmation_to_dict(row.confirmation)
    return {
        "schema_version": row.schema_version,
        "factor_version": row.factor_version,
        "status": row.status,
        "reason": row.reason,
        "research_publishability": row.research_publishability,
        "strategy_eligibility": row.strategy_eligibility,
        "strategy_eligibility_reason": row.strategy_eligibility_reason,
        "source": row.source,
        "snapshot_id": row.source_snapshot_id,
        "as_of": _iso(row.evaluated_at),
        "source_as_of": _iso(row.source_as_of) if row.source_as_of else None,
        "source_refs": copy.deepcopy(row.source_refs or []),
        "health": health,
        "official_policy": official,
        "market_implied_path": path,
        "repricing": repricing,
        "confirmation": confirmation,
        "warnings": copy.deepcopy(row.warnings or []),
    }


def _distribution_to_dict(item):
    result = {
        "target_low": _float(item.target_low), "target_high": _float(item.target_high),
        "probability": _float(item.probability),
    }
    if item.policy_classification is not None:
        result["policy_classification"] = item.policy_classification
    return result


def _comparison_to_dict(item):
    result = {
        "comparison_window": item.comparison_window,
        "current_source_as_of": _iso(item.current_source_as_of),
        "comparison_source_as_of": _iso(item.comparison_source_as_of),
        "elapsed_calendar_days": item.elapsed_calendar_days,
        "elapsed_seconds": _float(item.elapsed_seconds),
        "expected_rate_delta_bp": _float(item.expected_rate_delta_bp),
        "cut_probability_delta_pp": _float_or_none(item.cut_probability_delta_pp),
        "hold_probability_delta_pp": _float_or_none(item.hold_probability_delta_pp),
        "hike_probability_delta_pp": _float_or_none(item.hike_probability_delta_pp),
        "prob_below_current_target_delta_pp": _float_or_none(item.prob_below_current_target_delta_pp),
        "prob_at_current_target_delta_pp": _float_or_none(item.prob_at_current_target_delta_pp),
        "prob_above_current_target_delta_pp": _float_or_none(item.prob_above_current_target_delta_pp),
        "expected_change_delta_bp": _float_or_none(item.expected_change_delta_bp),
        "target_comparison_basis": item.target_comparison_basis,
        "elapsed_label": (
            f"{item.elapsed_calendar_days}_calendar_days"
            if item.elapsed_calendar_days is not None else None
        ),
        "calendar_basis": (
            "source_labeled_trading_lookback; actual source timestamps retained; "
            "1d permits 1-4 calendar days only for weekend/common-holiday closures"
        ),
        "bin_probability_deltas_pp": [
            {"target_low": _float(bin_.target_low), "target_high": _float(bin_.target_high), "delta_pp": _float(bin_.delta_pp)}
            for bin_ in sorted(item.bin_deltas, key=lambda value: value.ordinal)
        ],
    }
    return result


def _quality_to_dict(item):
    if item is None:
        return None
    return {
        "source_observed_at": _iso(item.source_observed_at) if item.source_observed_at else None,
        "source_window_start": _iso(item.source_window_start) if item.source_window_start else None,
        "ingested_at": _iso(item.ingested_at) if item.ingested_at else None,
        "meeting_count": item.meeting_count,
        "probability_row_count": item.probability_row_count,
        "comparison_coverage": {"current": item.comparison_current_count, "1d": item.comparison_1d_count,
                                "1w": item.comparison_1w_count, "1m": item.comparison_1m_count},
        "available_tab_count": item.available_tab_count,
        "captured_tab_count": item.captured_tab_count,
        "all_meeting_tabs_captured": item.all_meeting_tabs_captured,
        "raw_response_count": item.raw_response_count,
        "raw_capture_count": item.raw_capture_count,
        "raw_hash_verified": item.raw_hash_verified,
        "hash_verification_scope": item.hash_verification_scope,
        "quality_status": item.quality_status,
        "missing": copy.deepcopy(item.missing or []),
    }


def _repricing_to_dict(item):
    if item is None:
        return None
    return {
        "status": item.status, "reason": item.reason, "direction": item.direction,
        "strength": item.strength, "score": _float_or_none(item.score), "score_scale": item.score_scale,
        "drivers": [
            {
                "horizon": driver.horizon, "meeting_date": driver.meeting_date.isoformat(),
                "comparison_window": driver.comparison_window,
                "current_source_as_of": _iso(driver.current_source_as_of),
                "comparison_source_as_of": _iso(driver.comparison_source_as_of),
                "expected_rate_delta_bp": _float(driver.expected_rate_delta_bp),
                "expected_change_delta_bp": _float_or_none(driver.expected_change_delta_bp),
                "cut_probability_delta_pp": _float_or_none(driver.cut_probability_delta_pp),
                "hold_probability_delta_pp": _float_or_none(driver.hold_probability_delta_pp),
                "hike_probability_delta_pp": _float_or_none(driver.hike_probability_delta_pp),
                "prob_below_current_target_delta_pp": _float_or_none(driver.prob_below_current_target_delta_pp),
                "prob_at_current_target_delta_pp": _float_or_none(driver.prob_at_current_target_delta_pp),
                "prob_above_current_target_delta_pp": _float_or_none(driver.prob_above_current_target_delta_pp),
                "weight": _float(driver.weight),
            }
            for driver in sorted(item.drivers, key=lambda value: value.ordinal)
        ],
        "meeting_focus": item.meeting_focus.isoformat() if item.meeting_focus else None,
        "focus_horizon": item.focus_horizon, "path_pattern": item.path_pattern,
        "conflicting_evidence": item.conflicting_evidence, "as_of": _iso(item.as_of) if item.as_of else None,
        "rule_version": item.rule_version, "confirmation_included_in_score": item.confirmation_included_in_score,
        "delta_1d_bp": _float_or_none(item.delta_1d_bp), "delta_1w_bp": _float_or_none(item.delta_1w_bp),
        "delta_1m_bp": _float_or_none(item.delta_1m_bp), "interpretation": item.interpretation,
    }


def _confirmation_to_dict(item):
    if item is None:
        return {"status": "missing", "included_in_repricing_score": False, "items": {}}
    items = {}
    for child in sorted(item.items, key=lambda value: value.ordinal):
        value = {
            "status": child.status, "reason": child.reason,
            "as_of": _iso(child.as_of) if child.as_of else None,
            "age_seconds": _float_or_none(child.age_seconds), "signal": child.signal,
            "aligned_with_repricing": child.aligned_with_repricing,
            "window_aligned": child.window_aligned, "comparison_reason": child.comparison_reason,
            "included_in_repricing_score": child.included_in_repricing_score,
            "source_refs": copy.deepcopy(child.source_refs or []),
        }
        if child.change_bp is not None:
            value["change_bp"] = _float(child.change_bp)
        if child.change_pct is not None:
            value["change_pct"] = _float(child.change_pct)
        items[child.canonical_key] = value
    result = {"status": item.status,
              "included_in_repricing_score": item.included_in_repricing_score, "items": items}
    if item.reason is not None:
        result["reason"] = item.reason
    return result


def _horizon_items(path):
    values = path.get("horizons") if isinstance(path.get("horizons"), Mapping) else {}
    for key in ("3m", "6m", "12m"):
        if key in values:
            yield key, _mapping(values[key], f"horizons.{key}")
    if "12m" not in values and isinstance(path.get("horizon12m"), Mapping):
        yield "12m", _mapping(path["horizon12m"], "horizon12m")


def _horizon_to_dict(item, meetings_by_id):
    selected = meetings_by_id.get(item.selected_meeting_id)
    return {"status": item.status, "target_date": item.target_date.isoformat(),
            "selected_meeting": selected, "selected_meeting_date": item.selected_meeting_date.isoformat() if item.selected_meeting_date else None,
            "gap_days": item.gap_days, "selection_basis": item.selection_basis}


def _normalize_inputs(inputs, *, snapshot_id, source, source_content_hash):
    if inputs is None:
        return []
    result = []
    seen = set()
    for ordinal, raw in enumerate(inputs):
        item = dict(raw)
        kind = _required_string(item.get("input_kind", item.get("kind")), f"input[{ordinal}].input_kind")
        table = _required_string(item.get("dwd_table", item.get("table")), f"input[{ordinal}].dwd_table")
        record_id = _required_string(item.get("dwd_record_id", item.get("record_id")), f"input[{ordinal}].dwd_record_id")
        key = (kind, table, record_id)
        if key in seen:
            raise ValueError("duplicate exact input binding")
        seen.add(key)
        input_snapshot_id = _required_string(item.get("source_snapshot_id", snapshot_id), f"input[{ordinal}].source_snapshot_id")
        if input_snapshot_id != snapshot_id:
            raise ValueError("typed input source_snapshot_id must match factor.snapshot_id")
        version_hash = _optional_hash(item.get("version_sha256"), f"input[{ordinal}].version_sha256")
        content_hash = _optional_hash(item.get("content_hash"), f"input[{ordinal}].content_hash")
        source_ref = item.get("source_ref") or {"source": source}
        if not isinstance(source_ref, Mapping):
            raise ValueError(f"input[{ordinal}].source_ref must be an object")
        result.append({
            "ordinal": ordinal,
            "input_kind": kind,
            "dwd_table": table,
            "dwd_record_id": record_id,
            "role": _required_string(item.get("role", "factor"), f"input[{ordinal}].role"),
            "source_snapshot_id": input_snapshot_id,
            "version_sha256": version_hash,
            "content_hash": content_hash,
            "source_as_of": _parse_optional_datetime(item.get("source_as_of"), f"input[{ordinal}].source_as_of"),
            "collected_at": _parse_optional_datetime(item.get("collected_at"), f"input[{ordinal}].collected_at"),
            "source_url": _optional_string(item.get("source_url"), f"input[{ordinal}].source_url"),
            "source_ref": _normalize_json(dict(source_ref), f"input[{ordinal}].source_ref"),
        })
    result.sort(key=lambda value: (value["input_kind"], value["dwd_table"], value["dwd_record_id"]))
    for ordinal, item in enumerate(result):
        item["ordinal"] = ordinal
    return result


def _inputs_are_proven(inputs):
    return bool(inputs) and all(
        item["input_kind"] in {"dwd_context", "dwd_probability", "dwd_futures", "dwd_evidence", "target"}
        and item["dwd_table"].startswith("dwh_")
        and item["dwd_record_id"]
        for item in inputs
    )


def _input_identity_payload(inputs):
    return [
        {key: _json_value(item.get(key)) for key in (
            "input_kind", "dwd_table", "dwd_record_id", "role", "source_snapshot_id",
            "version_sha256", "content_hash", "source_as_of", "collected_at",
        )}
        for item in inputs
    ]


def _factor_metadata(factor):
    path = _mapping(factor.get("market_implied_path"), "factor.market_implied_path")
    keys = ("status", "probability_semantics", "legacy_probability_aliases", "expected_rate_definition",
            "reason", "rate_unit", "probability_unit", "delta_rate_unit", "delta_probability_unit")
    return {"path": {key: copy.deepcopy(path[key]) for key in keys if key in path}}


def _stage_aliases(session, result, aliases):
    for raw in aliases or ():
        if isinstance(raw, tuple):
            kind, value = raw
        else:
            kind, value = raw.get("alias_kind", raw.get("kind")), raw.get("alias_value", raw.get("value"))
        kind = _required_string(kind, "alias_kind")
        value = _required_string(value, "alias_value")
        existing = session.scalar(select(FedWatchResultAlias).where(
            FedWatchResultAlias.alias_kind == kind, FedWatchResultAlias.alias_value == value,
        ))
        if existing is not None:
            if existing.result_id != result.result_id:
                raise FedWatchResultConflictError("execution alias already points to another result")
            continue
        result.aliases.append(FedWatchResultAlias(alias_kind=kind, alias_value=value))
    session.flush()


def _normalize_json(value, field):
    _assert_finite_json(value, field)
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, default=_json_default)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must contain finite JSON values") from exc
    return copy.deepcopy(value)


def _assert_finite_json(value, field):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{field} must contain finite JSON values")
    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError(f"{field} must contain finite JSON values")
    if isinstance(value, Mapping):
        for key, child in value.items():
            _assert_finite_json(child, f"{field}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _assert_finite_json(child, f"{field}[{index}]")


def _json_default(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError


def _json_value(value):
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _hash_payload(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False, default=_json_default).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _mapping(value, field):
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be an object")
    return value


def _copy_list(value, field):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    return copy.deepcopy(value)


def _required_string(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _optional_string(value, field):
    if value is None:
        return None
    return _required_string(value, field)


def _parse_datetime(value, field):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field} must be an ISO datetime") from exc
    else:
        raise ValueError(f"{field} must be a timezone-aware datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(UTC)


def _parse_optional_datetime(value, field):
    return None if value is None else _parse_datetime(value, field)


def _parse_date(value, field):
    if isinstance(value, datetime):
        raise ValueError(f"{field} must be a date")
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a YYYY-MM-DD date")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a YYYY-MM-DD date") from exc


def _parse_optional_date(value, field):
    return None if value is None else _parse_date(value, field)


def _decimal(value, field):
    if value is None:
        return None
    return _decimal_required(value, field)


def _decimal_required(value, field):
    if isinstance(value, bool):
        raise ValueError(f"{field} must be finite numeric")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be finite numeric") from exc
    if not parsed.is_finite():
        raise ValueError(f"{field} must be finite numeric")
    return parsed


def _optional_hash(value, field):
    if value is None:
        return None
    value = _required_string(value, field).lower()
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{field} must be a SHA-256 hex digest")
    return value


def _enum(value, choices, field):
    value = _required_string(value, field)
    if value not in choices:
        raise ValueError(f"{field} must be one of {sorted(choices)}")
    return value


def _bool(value, field):
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be boolean")
    return value


def _optional_bool(value, field):
    return None if value is None else _bool(value, field)


def _nonnegative_int(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value


def _optional_nonnegative_int(value, field):
    return None if value is None else _nonnegative_int(value, field)


def _optional_int(value, field):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _age(evaluated_at, source_as_of):
    if evaluated_at is None or source_as_of is None:
        return None
    return (evaluated_at - source_as_of).total_seconds()


def _float(value):
    return float(value)


def _float_or_none(value):
    return None if value is None else float(value)
