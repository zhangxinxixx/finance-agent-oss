"""Map full producer objects to immutable typed CME result families.

No analysis algorithm, filesystem, commit, publication or export runs here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime

from sqlalchemy import func, inspect, select, tuple_

from apps.analysis.options.chain_scope import selected_month_band_gap
from apps.analysis.options.expiry_comparison import EXPIRY_COMPARISON_POLICY
from apps.analysis.options.snapshot import OptionsAnalysisResult, snapshot_to_dict
from apps.features.options.pnt import LEGACY_PNT_ACTIVITY_METHOD
from database.models.cme_evidence import (
    FIELDS,
    CmeParseEvidence,
    CmeSelectedEvidenceBinding,
    CmeSelectedEvidenceFact,
    CmeSourceSelectionGuard,
    CmeTotalCheck,
)
from database.models.cme_results import CmeResultInput
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_results import (
    CmeResultShapeError,
    NEAREST_TWO_STRUCTURE_ALGORITHM,
    NEAREST_TWO_DECISION_ALGORITHM,
    NEAREST_TWO_PROJECTION_POLICY,
    canonical_expiry_scope,
    result_expiry_scope,
    nearest_binding_expiry_scope,
    canonical_hash,
    get_result,
    load_node,
    normalize_node,
    persist_result,
    restore_node,
    utc,
    finite_decimal,
)

_REPORT_ONLY_REASON = (
    "XAUUSD spot→GC futures basis is unvalidated; live spot cannot drive the GC gamma regime or intraday levels."
)


def _value(row, key, default=None):
    return row.get(key, default) if isinstance(row, dict) else getattr(row, key, default)


def _date(value):
    return value if isinstance(value, date) and not isinstance(value, datetime) else date.fromisoformat(str(value))


def _history(history):
    if history is None:
        return {}
    if not isinstance(history, dict):
        raise CmeResultShapeError("history_rows must be date→exact DWD rows")
    out = {str(day): list(rows) for day, rows in history.items()}
    for day, rows in out.items():
        if any(str(_value(row, "trade_date")) != day for row in rows):
            raise CmeResultShapeError("history date does not match exact rows")
    return out


def _binding(value):
    if isinstance(value, dict):
        return value.get("binding") or value.get("evidence_binding") or value
    return value


def _input_fact_id(row):
    fact_id = _value(row, "warehouse_fact_id")
    if fact_id is None and isinstance(row, CmeOptionFact):
        identity = inspect(row).identity
        fact_id = identity[0] if identity else row.id
    if fact_id is None:
        raise CmeResultShapeError("every input must reference a real warehouse_fact_id")
    return int(fact_id)


def _input_batch_rows(session, model, column, values):
    # Bound parameters on both supported backends; retain strong ORM references
    # in the caller for this invocation rather than relying on the weak identity map.
    values = list(dict.fromkeys(values))
    rows = []
    for offset in range(0, len(values), 400):
        rows.extend(session.scalars(select(model).where(column.in_(values[offset : offset + 400]))))
    return rows


@dataclass(frozen=True)
class PreparedCmeInputs:
    """Strong input indexes valid only for this Session transaction and scope.

    Preparation is a read optimization, not source qualification. Every use
    still validates the caller's complete rows, lineage and binding membership.
    """

    session: object
    transaction: object
    nested_transaction: object
    selected_expiries: tuple | None
    current_scope: frozenset
    role_fact_ids: dict
    binding_ids: dict
    facts: dict
    receipts: dict
    selected_bindings: dict
    guards: dict
    evidence_by_id: dict
    binding_facts: dict
    binding_fact_counts: dict
    binding_checks: dict


def _input_roles(current_rows, history_rows, reference_rows):
    roles = [("current", list(current_rows))]
    roles.extend(("history", rows) for day, rows in sorted(history_rows.items()))
    if reference_rows:
        reference_list = (
            [row for rows in reference_rows.values() for row in rows]
            if isinstance(reference_rows, dict)
            else list(reference_rows)
        )
        roles.append(("reference", reference_list))
    roles = [
        (role, sorted(((_input_fact_id(row), row) for row in rows), key=lambda item: item[0])) for role, rows in roles
    ]
    return roles


def prepare_cme_inputs(
    session, *, current_rows, history_rows, source_bindings=None, reference_rows=None, selected_expiries=None
):
    return _prepare_cme_input_data(
        session,
        roles=_input_roles(current_rows, history_rows, reference_rows),
        source_bindings=source_bindings,
        selected_expiries=selected_expiries,
    )


def _prepare_cme_input_data(session, *, roles, source_bindings, selected_expiries):
    scope = canonical_expiry_scope(selected_expiries) if selected_expiries is not None else None
    if not session.in_transaction():
        session.begin()
    bindings = {str(key): _binding(val) for key, val in (source_bindings or {}).items()}
    facts = {
        fact.id: fact
        for fact in _input_batch_rows(
            session,
            CmeOptionFact,
            CmeOptionFact.id,
            (fact_id for _, rows in roles for fact_id, _ in rows),
        )
    }
    receipts = {
        batch.id: batch
        for batch in _input_batch_rows(
            session,
            LoadBatch,
            LoadBatch.id,
            (fact.batch_id for fact in facts.values()),
        )
    }
    binding_ids = []
    for role, rows in roles:
        if role == "reference":
            continue
        for fact_id, _ in rows:
            fact = facts.get(fact_id)
            candidate = bindings.get(fact.trade_date.isoformat()) if fact is not None else None
            binding_id = _value(candidate, "id", _value(candidate, "binding_id")) if candidate is not None else None
            if binding_id:
                binding_ids.append(binding_id)
    selected_bindings = {
        binding.id: binding
        for binding in _input_batch_rows(
            session,
            CmeSelectedEvidenceBinding,
            CmeSelectedEvidenceBinding.id,
            binding_ids,
        )
    }
    guards = {
        (guard.product_code, guard.trade_date): guard
        for guard in _input_batch_rows(
            session,
            CmeSourceSelectionGuard,
            tuple_(CmeSourceSelectionGuard.product_code, CmeSourceSelectionGuard.trade_date),
            ((fact.product_code, fact.trade_date) for fact in facts.values()),
        )
    }
    evidence_by_id = {
        evidence.id: evidence
        for evidence in _input_batch_rows(
            session,
            CmeParseEvidence,
            CmeParseEvidence.id,
            (binding.evidence_id for binding in selected_bindings.values()),
        )
    }
    binding_facts = defaultdict(set)
    binding_fact_counts = {}
    for offset in range(0, len(selected_bindings), 400):
        selected_ids = list(selected_bindings)[offset : offset + 400]
        statement = select(CmeSelectedEvidenceFact).where(CmeSelectedEvidenceFact.binding_id.in_(selected_ids))
        if scope is not None:
            statement = statement.join(
                CmeOptionFact, CmeOptionFact.id == CmeSelectedEvidenceFact.warehouse_fact_id
            ).where(CmeOptionFact.expiry.in_(scope))
        for edge in session.scalars(statement):
            binding_facts[edge.binding_id].add(edge.warehouse_fact_id)
        if scope is not None:
            binding_fact_counts.update(
                session.execute(
                    select(CmeSelectedEvidenceFact.binding_id, func.count())
                    .where(CmeSelectedEvidenceFact.binding_id.in_(selected_ids))
                    .group_by(CmeSelectedEvidenceFact.binding_id)
                ).all()
            )
    if scope is None:
        binding_fact_counts = {identity: len(members) for identity, members in binding_facts.items()}
    binding_checks = defaultdict(list)
    for check in _input_batch_rows(session, CmeTotalCheck, CmeTotalCheck.binding_id, selected_bindings):
        binding_checks[check.binding_id].append(check)
    role_fact_ids = defaultdict(set)
    for role, rows in roles:
        role_fact_ids[role].update(identity for identity, _ in rows)
    current_scope = frozenset(
        (facts[identity].product_code, facts[identity].trade_date) for identity, _ in roles[0][1] if identity in facts
    )
    if scope is not None:
        for product, trade_date in current_scope:
            candidate = bindings.get(trade_date.isoformat())
            identity = _value(candidate, "id", _value(candidate, "binding_id")) if candidate is not None else None
            binding = selected_bindings.get(identity)
            if binding is not None and scope != nearest_binding_expiry_scope(session, binding, trade_date=trade_date):
                raise CmeResultShapeError("declared expiries are not the nearest eligible source expiries")
    return PreparedCmeInputs(
        session=session,
        transaction=session.get_transaction(),
        nested_transaction=session.get_nested_transaction(),
        selected_expiries=scope,
        current_scope=current_scope,
        role_fact_ids=dict(role_fact_ids),
        binding_ids={
            day: _value(candidate, "id", _value(candidate, "binding_id")) for day, candidate in bindings.items()
        },
        facts=facts,
        receipts=receipts,
        selected_bindings=selected_bindings,
        guards=guards,
        evidence_by_id=evidence_by_id,
        binding_facts=dict(binding_facts),
        binding_fact_counts=binding_fact_counts,
        binding_checks=dict(binding_checks),
    )


def _input_refs(
    session,
    current_rows,
    history_rows,
    source_bindings,
    reference_rows=None,
    *,
    selected_expiries=None,
    prepared_inputs=None,
):
    roles = _input_roles(current_rows, history_rows, reference_rows)
    bindings = {str(key): _binding(val) for key, val in (source_bindings or {}).items()}
    scope = canonical_expiry_scope(selected_expiries) if selected_expiries is not None else None
    prepared = prepared_inputs or _prepare_cme_input_data(
        session,
        roles=roles,
        source_bindings=source_bindings,
        selected_expiries=scope,
    )
    if (
        not isinstance(prepared, PreparedCmeInputs)
        or prepared.session is not session
        or prepared.transaction is not session.get_transaction()
        or not prepared.transaction.is_active
        or prepared.nested_transaction is not session.get_nested_transaction()
        or prepared.selected_expiries != scope
    ):
        raise CmeResultShapeError("prepared inputs belong to a different session, transaction or expiry scope")
    for role, rows in roles:
        if not {identity for identity, _ in rows} <= prepared.role_fact_ids.get(role, set()):
            raise CmeResultShapeError("input role or fact is outside the prepared scope")
    current_scope = frozenset(
        (prepared.facts[identity].product_code, prepared.facts[identity].trade_date)
        for identity, _ in roles[0][1]
        if identity in prepared.facts
    )
    if current_scope != prepared.current_scope:
        raise CmeResultShapeError("current source is outside the prepared scope")
    facts, receipts = prepared.facts, prepared.receipts
    selected_bindings, guards = prepared.selected_bindings, prepared.guards
    evidence_by_id, binding_facts = prepared.evidence_by_id, prepared.binding_facts
    binding_checks = prepared.binding_checks
    refs = []
    role_ordinals = defaultdict(int)
    checks = {}
    semantic = []
    known = []
    current_facts = []
    binding_cache = {}
    for role, rows in roles:
        seen = set()
        for fact_id, row in rows:
            if (role, fact_id) in seen:
                raise CmeResultShapeError("duplicate input fact in role")
            seen.add((role, fact_id))
            fact = facts.get(fact_id)
            if fact is None:
                raise CmeResultShapeError("missing DWD fact")
            if scope is not None and fact.expiry not in scope:
                raise CmeResultShapeError("input expiry is outside the declared nearest-two scope")
            for key in (
                "version_sha256",
                "source_record_id",
                "raw_sha256",
                "source_raw_id",
                "product_code",
                "expiry",
                "strike",
                "option_type",
            ):
                observed = _value(row, key)
                if observed is not None and str(observed) != str(getattr(fact, key)):
                    raise CmeResultShapeError("input does not match DWD " + key)
            for key in (
                "settlement",
                "delta",
                "open_interest",
                "oi_change",
                "total_volume",
                "block_volume",
                "pnt_volume",
                "globex_volume",
                "outcry_volume",
                "exercises",
                "pt_change",
            ):
                if isinstance(row, dict) and key not in row:
                    continue
                observed = _value(row, key)
                actual = getattr(fact, key)
                if (observed is None) != (actual is None) or (
                    observed is not None and finite_decimal(observed, "exposure") != finite_decimal(actual, "exposure")
                ):
                    raise CmeResultShapeError("input financial field does not match DWD " + key)
            batch = receipts.get(fact.batch_id)
            if batch is None:
                raise CmeResultShapeError("missing DWD receipt")
            source_known = max(
                utc(value) for value in (fact.retrieved_at, fact.as_of, batch.as_of) if value is not None
            )
            day = fact.trade_date.isoformat()
            candidate = None if role == "reference" else bindings.get(day)
            binding_id = _value(candidate, "id", _value(candidate, "binding_id")) if candidate is not None else None
            if role != "reference" and prepared.binding_ids.get(day) != binding_id:
                raise CmeResultShapeError("input binding is outside the prepared scope")
            binding = selected_bindings.get(binding_id) if binding_id else None
            guard = guards.get((fact.product_code, fact.trade_date))
            fingerprint = None
            generation = None
            guard_fp = None
            if binding:
                source_known = max(source_known, utc(binding.input_known_at))
                if binding.id not in binding_cache:
                    if scope is not None and prepared.binding_fact_counts.get(binding.id, 0) != binding.fact_count:
                        raise CmeResultShapeError("full parent binding cardinality does not match its evidence")
                    binding_cache[binding.id] = binding_facts.get(binding.id, set())
                    checks[binding.id] = binding_checks.get(binding.id, [])
                if fact.id not in binding_cache[binding.id]:
                    raise CmeResultShapeError("DWD fact is outside selected evidence binding")
                fingerprint = binding.selection_fingerprint
                generation = binding.source_generation
                if guard and guard.source_generation == generation:
                    guard_fp = guard.selected_fingerprint
            known.append(source_known)
            ordinal = role_ordinals[role]
            role_ordinals[role] += 1
            ref = dict(
                role=role,
                ordinal=ordinal,
                warehouse_fact_id=fact.id,
                batch_id=fact.batch_id,
                source_record_id=fact.source_record_id,
                version_sha256=fact.version_sha256,
                source_raw_id=fact.source_raw_id,
                raw_sha256=fact.raw_sha256,
                source_url=fact.source_url,
                raw_path=fact.raw_path,
                source_page=fact.source_page,
                producer_run_id=fact.producer_run_id,
                product_code=fact.product_code,
                trade_date=fact.trade_date,
                report_date=fact.report_date,
                phase=fact.version_type,
                input_known_at=source_known,
                source_generation=generation,
                selection_fingerprint=fingerprint,
                guard_fingerprint=guard_fp,
                binding_id=binding.id if binding else None,
                binding_status=binding.status if binding else None,
            )
            refs.append(ref)
            evidence = evidence_by_id.get(binding.evidence_id) if binding else None
            business = {
                key: getattr(fact, key)
                for key in (
                    "product_code",
                    "trade_date",
                    "report_date",
                    "version_type",
                    "underlying",
                    "expiry",
                    "strike",
                    "option_type",
                    "settlement",
                    "delta",
                    "open_interest",
                    "oi_change",
                    "total_volume",
                    "block_volume",
                    "pnt_volume",
                    "globex_volume",
                    "outcry_volume",
                    "exercises",
                    "pt_change",
                )
            }
            for numeric in ("settlement", "delta", "pt_change"):
                business[numeric] = finite_decimal(business[numeric], "exposure")
            semantic.append(
                dict(
                    role=role,
                    raw_sha256=fact.raw_sha256,
                    contract_business=business,
                    edition=None
                    if evidence is None
                    else dict(
                        edition_fingerprint=evidence.edition_fingerprint,
                        parser_version=evidence.parser_version,
                        schema_version=evidence.schema_version,
                        config_version=evidence.config_version,
                    ),
                )
            )
            if role == "current":
                current_facts.append(fact)
    # Each role/date is an exact selected set, never a surviving expiry subset.
    for role in ("current", "history"):
        per_binding = defaultdict(set)
        for ref in refs:
            if ref["role"] == role and ref["binding_id"]:
                per_binding[ref["binding_id"]].add(ref["warehouse_fact_id"])
        for binding_id, fact_ids in per_binding.items():
            if fact_ids != binding_cache[binding_id]:
                raise CmeResultShapeError("input set does not exactly cover binding facts")

    semantic.sort(key=canonical_hash)
    return refs, semantic, checks, known, current_facts


def _quality(refs, checks, requested, *, gamma=None, exposures=None, selected_expiries=None, gamma_scope=None):
    if requested not in {"pass", "fail", "unknown"}:
        raise CmeResultShapeError("invalid quality status")
    current_refs = [ref for ref in refs if ref["role"] == "current"]
    current_bindings = {ref["binding_id"] for ref in current_refs}
    outcomes = []
    findings = []
    for binding_id in sorted(current_bindings, key=str):
        selected = checks.get(binding_id, [])
        groups = defaultdict(set)
        for check in selected:
            groups[(check.scope, check.expiry, check.side, check.total_role)].add(check.field_code)
            outcomes.append(check.status)
        complete = bool(groups) and all(set(FIELDS) == codes for codes in groups.values())
        if selected_expiries is not None:
            monthly = {
                (check.scope, check.expiry, check.side): set()
                for check in selected
                if check.expiry in selected_expiries and check.total_role == "monthly"
            }
            for check in selected:
                if check.expiry in selected_expiries and check.total_role == "monthly":
                    monthly[(check.scope, check.expiry, check.side)].add(check.field_code)
            source_scopes = {check.scope for check in selected}
            expected = {
                (source_scope, expiry, side)
                for source_scope in source_scopes
                for expiry in selected_expiries
                for side in ("CALL", "PUT")
            }
            complete = (
                complete
                and bool(expected)
                and set(monthly) == expected
                and all(codes == set(FIELDS) for codes in monthly.values())
            )
        if not complete:
            outcomes.append("unknown")
    if not current_refs or None in current_bindings:
        outcomes.append("unknown")
    if any(ref["guard_fingerprint"] is None or ref["binding_status"] != "matched" for ref in current_refs):
        outcomes.append("unknown")
    source_outcomes = list(outcomes)
    if gamma is not None:
        invalid = (
            bool(gamma.net_gex_values)
            and all(value == 0 for value in gamma.net_gex_values)
        )
        outcome = "fail" if invalid else "pass" if gamma.gamma_zero is not None and gamma.net_gex_values else "unknown"
        outcomes.append(outcome)
        findings.append(
            dict(
                check_code="gamma_zero_validity",
                subject_key="aggregate_grid" if gamma_scope != "storage_strike_band" else "storage_strike_band",
                outcome=outcome,
                expected=None,
                actual=None,
                tolerance=None,
                reason="all_zero_grid_false_crossing"
                if invalid
                else None
                if outcome == "pass"
                else "gamma_zero_unavailable",
            )
        )
        if gamma_scope == "storage_strike_band":
            # The band grid can pass on its own rows. It does not prove the
            # unfiltered bulletin chain, whose open interest stays outside.
            findings.append(
                dict(
                    check_code="full_chain_gamma_flip",
                    subject_key="unfiltered_bulletin_detail",
                    outcome="unknown",
                    expected=None,
                    actual=None,
                    tolerance=None,
                    reason="open_interest_outside_storage_strike_band",
                )
            )
    if exposures is not None:
        valid_count = sum(exposure.iv is not None and exposure.method == "black76" for exposure in exposures)
        coverage_outcome = "pass" if valid_count else "unknown"
        outcomes.append(coverage_outcome)
        findings.append(
            dict(
                check_code="black76_coverage",
                subject_key="selected_expiry_rows",
                outcome=coverage_outcome,
                expected=1,
                actual=valid_count,
                tolerance=0,
                reason=None if valid_count else "settlement_implied_iv_unavailable",
            )
        )
    effective = (
        "fail"
        if requested == "fail" or "fail" in outcomes
        else "unknown"
        if requested == "unknown" or "unknown" in outcomes or not outcomes
        else "pass"
    )
    findings.append(
        dict(
            check_code="official_total_evidence",
            subject_key="current_selected_set",
            outcome="fail"
            if "fail" in source_outcomes
            else "unknown"
            if "unknown" in source_outcomes or not current_refs
            else "pass",
            expected=None,
            actual=None,
            tolerance=None,
            reason=None,
        )
    )
    return effective, findings


def _projection_contract(refs, scope):
    parents = {
        (ref["product_code"], ref["trade_date"], ref["report_date"], ref["phase"], ref["selection_fingerprint"])
        for ref in refs
        if ref["role"] != "reference"
    }
    return dict(
        policy=NEAREST_TWO_PROJECTION_POLICY,
        selected_expiries=list(scope),
        parent_bindings=[
            dict(
                product_code=product,
                trade_date=trade,
                report_date=report,
                phase=phase,
                selection_fingerprint=fingerprint,
            )
            for product, trade, report, phase, fingerprint in sorted(parents, key=canonical_hash)
        ],
    )


def _persisted_check_ids(checks, scope):
    return sorted(
        {
            check.id
            for group in checks.values()
            for check in group
            if scope is None or (check.expiry in scope and check.total_role == "monthly")
        }
    )


def _validate_structure_scope(result, scope):
    for name in (
        "normalized_rows",
        "exposures",
        "strike_metrics",
        "walls",
        "scored_walls",
        "full_chain_walls",
        "full_chain_scored_walls",
    ):
        if any(_value(_value(row, "wall", row), "expiry") not in scope for row in getattr(result, name)):
            raise CmeResultShapeError("structure business rows exceed its declared expiry scope")
    for name in (
        "forward_by_expiry",
        "gex_summary_by_expiry",
        "gex_top_by_expiry",
        "exposure_summary_by_expiry",
        "iv_skew_by_expiry",
        "time_to_expiry",
        "expiry_dates",
    ):
        if not set(getattr(result, name)) <= set(scope):
            raise CmeResultShapeError("structure expiry map exceeds its declared expiry scope")
    declared = result.expiry_selection.get("selected_expiries")
    if declared is not None and tuple(declared) != scope:
        raise CmeResultShapeError("structure expiry selection disagrees with its typed scope")


def _computed(value):
    return utc(value) if value else datetime.now(UTC)


def _semantic_comparison(value):
    if isinstance(value, dict):
        return {
            key: _semantic_comparison(item)
            for key, item in value.items()
            if key
            not in {
                "generated_at",
                "computed_at",
                "persisted_at",
                "run_id",
                "snapshot_id",
                "feature_revision",
                "selected_feature_revision",
                "raw_path",
                "path",
                "file",
                "raw_file_id",
                "raw_file_ids",
                "source_raw_id",
                "input_snapshot_ids",
            }
        }
    if isinstance(value, list):
        return [_semantic_comparison(item) for item in value]
    return value


def persist_structure_result(
    session,
    result: OptionsAnalysisResult,
    *,
    input_rows,
    history_rows=None,
    reference_rows=None,
    source_bindings=None,
    algorithm_version="cme_options_analysis.v2",
    prepared_inputs=None,
    input_known_at=None,
    quality_status="unknown",
    status="available",
):
    history = _history(history_rows)
    scope = canonical_expiry_scope(result.expiries) if algorithm_version == NEAREST_TWO_STRUCTURE_ALGORITHM else None
    if scope is not None:
        _validate_structure_scope(result, scope)
    refs, semantic, checks, known, facts = _input_refs(
        session,
        input_rows,
        history,
        source_bindings,
        reference_rows,
        selected_expiries=scope,
        prepared_inputs=prepared_inputs,
    )
    if scope is not None and any(
        fact.product_code != result.product or fact.trade_date != _date(result.trade_date) for fact in facts
    ):
        raise CmeResultShapeError("structure scope does not match its current source")
    quality, validations = _quality(
        refs, checks, quality_status, gamma=result.netgex, exposures=result.exposures, selected_expiries=scope,
        gamma_scope=(result.gex_semantics or {}).get("scope"),
    )
    participation = result.oi_participation or {}
    if participation.get("schema_version") == "cme_oi_participation.v2":
        # Both inventories are stored in this result. Rebuild their difference
        # on read rather than storing a second copy of the same counts.
        participation = dict(participation)
        if participation.pop("selected_month_band_gap", None) != selected_month_band_gap(result.normalized_rows, participation):
            raise CmeResultShapeError("selected-month gap differs from the bound inventories")
        result = replace(result, oi_participation=participation)
    normalized = normalize_node("structure", result)
    parameters = {
        key: normalized[key]
        for key in (
            "trade_date",
            "product",
            "expiries",
            "report_p0",
            "report_p0_source",
            "report_p0_timestamp",
            "forward_by_expiry",
            "time_to_expiry",
            "expiry_dates",
            "analysis_strike_min",
            "analysis_strike_max",
            "analysis_range_source",
            "feature_version",
        )
    }
    parameters["reconciliation_hash"] = canonical_hash(_semantic_comparison(normalized.get("reconciliation", {})))
    # Recomputing an old input under the stricter GEX policy creates a new
    # identity without rewriting its immutable result or serving documents.
    parameters["gamma_coverage_policy"] = "all_nonzero_oi_legs.v1"
    if result.pnt_activity_method:
        parameters["pnt_activity_method"] = result.pnt_activity_method
    chain_scope = str((getattr(result, "gex_semantics", None) or {}).get("scope") or "")
    if chain_scope == "storage_strike_band":
        # The band is a different calculation identity from an unfiltered aggregate.
        parameters["chain_scope"] = chain_scope
    parameters.update(discount_rate=0, contract_multiplier=100, move_fraction="0.01", coordinate_space="GC_futures")
    projection = _projection_contract(refs, scope) if scope is not None else None
    if projection is not None:
        parameters.update(
            input_scope=projection, expiry_selection_hash=canonical_hash(normalized.get("expiry_selection"))
        )
    input_hash = canonical_hash(semantic if projection is None else dict(input_scope=projection, facts=semantic))
    parameter_hash = canonical_hash(parameters)
    history_semantic = [item for item in semantic if item["role"] == "history"]
    history_hash = canonical_hash(
        history_semantic if projection is None else dict(input_scope=projection, facts=history_semantic)
    )
    identity = canonical_hash(
        dict(
            kind="cme_options_structure",
            product=result.product,
            trade_date=result.trade_date,
            input_set_hash=input_hash,
            parameter_hash=parameter_hash,
            algorithm_version=algorithm_version,
            schema_version="cme_typed_results.v1",
        )
    )
    latest = max(known) if known else _computed(input_known_at or result.generated_at)
    if input_known_at is not None and utc(input_known_at) < latest:
        raise CmeResultShapeError("input_known_at precedes source availability")
    header = dict(
        result_kind="cme_options_structure",
        namespace="cme",
        asset="XAUUSD",
        domain="options",
        business_date=_date(result.trade_date),
        variant_key="NONE",
        product_code=result.product,
        trade_date=_date(result.trade_date),
        identity_hash=identity,
        input_set_hash=input_hash,
        history_input_set_hash=history_hash,
        parameter_hash=parameter_hash,
        schema_version="cme_typed_results.v1",
        algorithm_version=algorithm_version,
        quality_status=quality,
        status=status,
        # PRELIM is a presentation label; lineage/publication use the source's
        # canonical phase. Existing identities are returned unchanged by the
        # write-once repository, including older PRELIM headers.
        source_phase="PRELIMINARY" if result.data_source_status == "PRELIM" else result.data_source_status,
        computed_at=_computed(result.generated_at),
        input_known_at=latest,
    )
    check_ids = _persisted_check_ids(checks, scope)
    return persist_result(
        session, header=header, payload=result, inputs=refs, checks=check_ids, validations=validations
    )


def _report_only_decision(decision):
    value = deepcopy(decision)
    # The adjacent-expiry projection belongs to the frozen decision document.
    # The immutable typed schema keeps its existing fields.
    value.pop("expiry_comparison", None)
    prices = value.get("price_context", {})
    # Public read aliases are derived from typed fields and have no SQL columns.
    prices.pop("model_f_values", None)
    pnt = value.get("pnt_summary", {})
    for field in ("top_activity", "block_only_activity"):
        for row in pnt.get(field, []):
            row.pop("delta_oi", None)
    for level in value.get("key_levels", []):
        level.pop("report_distance_pct", None)
    if (
        prices.get("basis_status") == "validated"
        or value.get("structure_summary", {}).get("execution_scope") == "gc_live_basis_validated"
    ):
        raise CmeResultShapeError("validated live decision is outside report_only persistence")
    value.get("meta", {}).pop("generated_at", None)
    for key in list(prices):
        if key.startswith("live_") or key in {"gc_equivalent_p0", "basis_status", "basis_reason"}:
            prices.pop(key)
    quality = value.get("data_quality", {})
    quality.pop("live_price_context", None)
    dynamic_prefixes = ("Canonical XAUUSD 5m live price", "Canonical XAUUSD 5m coverage")
    if "warnings" in quality:
        quality["warnings"] = [
            warning for warning in quality["warnings"] if not str(warning).startswith(dynamic_prefixes)
        ]
        if _REPORT_ONLY_REASON not in quality["warnings"]:
            quality["warnings"].append(_REPORT_ONLY_REASON)
    intraday = value.get("intraday_strategy", {})
    if intraday.get("status") == "unavailable":
        intraday["reason"] = _REPORT_ONLY_REASON
    structure = value.get("structure_summary", {})
    if structure.get("execution_scope") == "gc_report_only":
        structure["execution_note"] = _REPORT_ONLY_REASON
    return value


def persist_decision_result(
    session,
    decision,
    *,
    structure_result_id,
    history_rows,
    previous_structure_result_id=None,
    source_bindings=None,
    algorithm_version="cme_options_decision.v1",
    prepared_inputs=None,
    input_known_at=None,
    lookback_days=None,
    quality_status="unknown",
    status=None,
    share_inputs=False,
    rebuild_for_ties=None,
):
    structure = get_result(session, structure_result_id, "cme_options_structure")
    previous = None
    if previous_structure_result_id:
        previous = get_result(session, previous_structure_result_id, "cme_options_structure")
        if (
            previous.product_code != structure.product_code
            or previous.trade_date >= structure.trade_date
            or previous.quality_status != "pass"
        ):
            raise CmeResultShapeError("previous structure must be a qualified earlier same-product version")
    scope = result_expiry_scope(session, structure)
    if (scope is not None) != (algorithm_version == NEAREST_TWO_DECISION_ALGORITHM):
        raise CmeResultShapeError("decision algorithm does not match its structure expiry contract")
    if scope is not None and previous is not None and result_expiry_scope(session, previous) != scope:
        raise CmeResultShapeError("previous structure does not match the nearest-two expiry contract")
    history = _history(history_rows)
    comparison = decision.get("expiry_comparison")
    comparison_previous = None
    if comparison is not None and comparison.get("previous_snapshot_id"):
        identity = comparison["previous_snapshot_id"]
        comparison_previous = previous if identity == previous_structure_result_id else get_result(
            session, identity, "cme_options_structure")
        if (comparison_previous.product_code != structure.product_code
                or comparison_previous.trade_date >= structure.trade_date
                or comparison_previous.quality_status != "pass"
                or comparison_previous.trade_date.isoformat() != comparison["previous_trade_date"]
                or comparison_previous.trade_date.isoformat() not in history
                or comparison_previous.source_phase != comparison["previous_phase"]
                or structure.source_phase != comparison["current_phase"]):
            raise CmeResultShapeError("expiry comparison does not match frozen structure identity")
    current = history.get(structure.trade_date.isoformat(), [])
    refs, semantic, checks, known, facts = _input_refs(
        session, current, history, source_bindings, selected_expiries=scope, prepared_inputs=prepared_inputs
    )
    quality, validations = _quality(refs, checks, quality_status, selected_expiries=scope)
    if structure.quality_status != "pass":
        quality = "fail" if structure.quality_status == "fail" else "unknown"
    value = _report_only_decision(decision)
    if previous is None and any(
        value.get(key, {}).get("status") == "available" for key in ("gamma_changes", "wall_changes")
    ):
        raise CmeResultShapeError("material previous snapshot requires previous_structure_result_id")
    lookback = int(lookback_days if lookback_days is not None else value.get("meta", {}).get("lookback_days", 5))
    if not 1 <= lookback <= 20:
        raise CmeResultShapeError("lookback_days must be 1..20")
    if int(value.get("meta", {}).get("lookback_days", lookback)) != lookback:
        raise CmeResultShapeError("decision lookback mismatch")
    if value.get("meta", {}).get("current_trade_date") not in {None, structure.trade_date.isoformat()}:
        raise CmeResultShapeError("decision/structure date mismatch")
    projection = _projection_contract(refs, scope) if scope is not None else None
    history_identity = dict(facts=semantic, previous_structure_result_id=previous_structure_result_id)
    parameters = dict(lookback_days=lookback, mode="report_only", price_input_version="NONE")
    if pnt_method := value.get("pnt_summary", {}).get("activity_method"):
        parameters["pnt_activity_method"] = pnt_method
    if comparison is not None:
        # Distinguish frozen bodies even when their typed decision fields are identical.
        parameters[EXPIRY_COMPARISON_POLICY] = canonical_hash(comparison)
    if projection is not None:
        history_identity["input_scope"] = projection
        parameters["input_scope"] = projection
    history_hash = canonical_hash(history_identity)
    inputs_identity = dict(
        structure_result_id=structure.id,
        structure_input_set_hash=structure.input_set_hash,
        history_input_set_hash=history_hash,
    )
    if projection is not None:
        inputs_identity["input_scope"] = projection
    input_hash = canonical_hash(inputs_identity)
    parameter_hash = canonical_hash(parameters)
    identity = canonical_hash(
        dict(
            kind="cme_options_decision",
            structure_result_id=structure.id,
            history_input_set_hash=history_hash,
            parameter_hash=parameter_hash,
            algorithm_version=algorithm_version,
            schema_version="cme_typed_results.v1",
        )
    )
    latest = max([structure.input_known_at, *known, *(
        prior.input_known_at for prior in (previous, comparison_previous) if prior is not None
    )])
    if input_known_at is not None and utc(input_known_at) < latest:
        raise CmeResultShapeError("input_known_at precedes source availability")
    header = dict(
        result_kind="cme_options_decision",
        namespace=structure.namespace,
        asset=structure.asset,
        domain=structure.domain,
        business_date=structure.business_date,
        variant_key=f"lookback:{lookback}:report_only",
        product_code=structure.product_code,
        trade_date=structure.trade_date,
        structure_result_id=structure.id,
        previous_structure_result_id=previous_structure_result_id,
        lookback_days=lookback,
        mode="report_only",
        price_input_version="NONE",
        identity_hash=identity,
        input_set_hash=input_hash,
        history_input_set_hash=history_hash,
        parameter_hash=parameter_hash,
        schema_version="cme_typed_results.v1",
        algorithm_version=algorithm_version,
        quality_status=quality,
        status=status or value.get("status", "unavailable"),
        source_phase=structure.source_phase,
        computed_at=_computed(decision.get("meta", {}).get("generated_at")),
        input_known_at=latest,
    )
    return persist_result(
        session,
        header=header,
        payload=value,
        inputs=refs,
        checks=_persisted_check_ids(checks, scope),
        validations=validations,
        share_decision_inputs=share_inputs,
        rebuild_decision_for_ties=(
            None if rebuild_for_ties is None else lambda prior: _report_only_decision(rebuild_for_ties(prior))
        ),
    )


def get_structure_object(session, result_id):
    record = get_result(session, result_id, "cme_options_structure")
    result = restore_node("structure", load_node(session, "structure", result_id))
    participation = result.oi_participation or {}
    if participation.get("schema_version") == "cme_oi_participation.v2":
        result = replace(result, oi_participation={**participation,
            "selected_month_band_gap": selected_month_band_gap(result.normalized_rows, participation)})
    return replace(result, generated_at=record.computed_at.isoformat())


load_structure_object = get_structure_object


def get_structure_result(session, result_id):
    result = get_structure_object(session, result_id)
    return structure_object_to_snapshot(session, result_id, result)


def structure_object_to_snapshot(session, result_id, result):
    """Project an already restored canonical structure, retaining input lineage.

    ``result`` must come from get_structure_object for this result_id, never
    from the unpersisted computation: typed Numeric precision is authoritative.
    """
    value = snapshot_to_dict(result)
    if (
        result.netgex.net_gex_values
        and all(number == 0 for number in result.netgex.net_gex_values)
        and result.netgex.gamma_zero is not None
    ):
        value["audit"]["gamma_zero_raw"] = result.netgex.gamma_zero
        value["audit"]["gamma_zero_validity"] = "invalid_all_zero_grid"
        value["gex"]["netgex_aggregate"]["gamma_zero"].update(price=None, method="invalid_all_zero_grid")
        value["gex"]["gamma_flip"].update(price=None, method="invalid_all_zero_grid")
    for expiry, view in value.get("gex", {}).get("by_expiry", {}).items():
        summary = view.get("summary", {})
        if summary.get("total_gex") == 0 and summary.get("gamma_zero") is not None:
            summary.update(gamma_zero=None, gamma_zero_method="invalid_all_zero_grid")
    inputs = CmeResultInput
    refs = session.execute(select(
        inputs.role, inputs.source_raw_id, inputs.raw_sha256, inputs.source_url, inputs.raw_path,
        inputs.trade_date, inputs.report_date, inputs.phase, inputs.warehouse_fact_id, inputs.batch_id,
    ).where(inputs.result_id == result_id))
    sources = {}
    for ref in refs:
        key = (ref.role, ref.source_raw_id, ref.raw_sha256)
        if key not in sources:
            sources[key] = dict(
                name="CME Daily Bulletin",
                source_ref=ref.source_url or "cme:" + ref.source_raw_id,
                source_raw_id=ref.source_raw_id,
                raw_sha256=ref.raw_sha256,
                source_url=ref.source_url,
                raw_path=ref.raw_path,
                trade_date=ref.trade_date.isoformat(),
                report_date=ref.report_date.isoformat(),
                phase=ref.phase,
                role=ref.role,
                warehouse_fact_ids=[],
                warehouse_batch_ids=[],
            )
        source = sources[key]
        source["warehouse_fact_ids"].append(ref.warehouse_fact_id)
        if ref.batch_id not in source["warehouse_batch_ids"]:
            source["warehouse_batch_ids"].append(ref.batch_id)
    value["data_source"]["source_refs"] = list(sources.values())
    current = [item for item in sources.values() if item.get("role") == "current" and item.get("raw_sha256")]
    if len(current) == 1:
        value["data_source"]["input_snapshot_ids"] = {
            "raw_file_sha256": current[0]["raw_sha256"],
            "raw_file_id": current[0]["source_raw_id"],
        }
    value["source_trace"] = [
        dict(name=source["name"], source_ref=source["source_ref"], file=source["raw_path"], status=source["phase"])
        for source in sources.values()
    ]
    return value


def with_decision_read_fields(decision):
    value = dict(decision)
    prices = decision.get("price_context") or {}
    model_f = prices.get("model_f")
    if isinstance(model_f, dict) and model_f and "model_f_values" not in prices:
        values = {}
        for expiry, item in model_f.items():
            forward = item.get("f_value") if isinstance(item, Mapping) else item
            if type(forward) in (int, float):
                values[expiry] = float(forward)
        value["price_context"] = {**prices, "model_f_values": values}
    pnt = decision.get("pnt_summary")
    if isinstance(pnt, Mapping):
        projected = dict(pnt) if pnt.get("activity_method") else _legacy_pnt_read_projection(pnt)
        for field in ("top_activity", "block_only_activity", "legacy_activity"):
            if isinstance(projected.get(field), list):
                projected[field] = [{"delta_oi": row.get("oi_change"), **row} for row in projected[field]]
        value["pnt_summary"] = projected
    if "report_p0" in prices and isinstance(decision.get("key_levels"), list):
        report_p0 = prices["report_p0"]
        levels = []
        for level in decision["key_levels"]:
            reference = level.get("strike")
            band = level.get("band") or {}
            if reference is None and band.get("lower") is not None and band.get("upper") is not None:
                reference = (band["lower"] + band["upper"]) / 2
            distance = (reference - report_p0) / report_p0 * 100 if report_p0 and reference is not None else None
            levels.append({"report_distance_pct": distance, **level})
        value["key_levels"] = levels
    return value


def _legacy_pnt_read_projection(pnt):
    # Legacy producers used the same zero for missing and observed zero, and
    # truncated after sorting by PNT + Block. The ranking cannot be recovered.
    sides = ("call", "put", "total")
    pnt_totals = {side: (pnt.get("pnt_totals") or {}).get(side) or None for side in sides}
    block_totals = {side: (pnt.get("block_totals") or {}).get(side) or None for side in sides}
    entries = [
        {**row, "pnt": row.get("pnt") or None, "block": row.get("block") or None,
         "total_activity": row.get("pnt") or None}
        for row in pnt.get("top_activity") or []
    ]
    block_coverage = "unavailable" if pnt.get("block_coverage_status") == "unavailable" else "not_verified"
    if block_totals["total"]:
        block_coverage = "partial"
    return {
        "activity_method": LEGACY_PNT_ACTIVITY_METHOD,
        "status": "partial" if pnt_totals["total"] or block_totals["total"] or entries else "unavailable",
        "totals": dict.fromkeys(sides),
        "pnt_totals": pnt_totals,
        "block_totals": block_totals,
        "block_coverage_status": block_coverage,
        "warnings": [
            "Historical PNT and Block figures are observed subtotals. The original selection used overlapping volumes; "
            "archived entries are shown in original order without a PNT ranking."
        ],
        "top_activity": [],
        "legacy_activity": entries,
    }


def get_decision_result(session, result_id):
    record = get_result(session, result_id, "cme_options_decision")
    value = restore_node("decision", load_node(session, "decision", result_id))
    value.setdefault("meta", {})["generated_at"] = record.computed_at.isoformat()
    # Compatibility DTO only: observation fields are deliberately unavailable;
    # the response adapter may attach an independent current observation.
    value.setdefault("price_context", {}).update(
        live_p0=None,
        live_p0_source=None,
        live_p0_timestamp=None,
        live_price_status="unavailable",
        live_price_freshness_seconds=None,
        live_price_coverage_status="unavailable",
        live_coordinate_space="unknown",
        basis_status="unvalidated",
        basis_reason=_REPORT_ONLY_REASON,
        gc_equivalent_p0=None,
        live_price_unavailable_reason=_REPORT_ONLY_REASON,
    )
    value.setdefault("data_quality", {})["live_price_context"] = dict(
        status="unavailable",
        timestamp=None,
        source=None,
        freshness_seconds=None,
        coverage_status="unavailable",
        coordinate_space="unknown",
        basis_status="unvalidated",
        basis_reason=_REPORT_ONLY_REASON,
    )
    return with_decision_read_fields(value)
