"""Caller-owned CME publication transactions and read-only conservative PIT.

A publication validates all sources, then locks the complete ordered head set.
Results/children remain the producer's responsibility in the same transaction.
No helper commits that transaction. Visibility uses a separate Engine session.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from database.models.cme_evidence import (
    FIELDS,
    CmeParseEvidence,
    CmeSelectedEvidenceBinding,
    CmeSelectedEvidenceFact,
    CmeSourceSelectionGuard,
    CmeTotalCheck,
)
from database.models.cme_publication import (
    SCOPE_COLUMNS,
    CmeAnalysisAttempt,
    CmeAttemptHead,
    CmeExportJob,
    CmePublicationEvent,
    CmePublicationHead,
    CmePublicationSource,
    CmePublicationVisibility,
)
from database.models.cme_results import CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_evidence import EvidenceConflict, SourceSelectionConflict, _hash, _insert
from database.queries.cme_results import (
    CmeResultShapeError, load_result_inputs, nearest_binding_expiry_scope, result_expiry_scope,
)


class PublicationConflict(EvidenceConflict):
    pass


class PublicationBlocked(ValueError):
    pass


@dataclass(frozen=True)
class HeadKey:
    namespace: str
    asset: str
    domain: str
    product_code: str
    result_kind: str
    business_date: date
    variant_key: str
    audience: str
    selector_policy: str

    def __post_init__(self):
        for field, value in asdict(self).items():
            if field == "business_date":
                if not isinstance(value, date) or isinstance(value, datetime):
                    raise ValueError("business_date must be a Date")
            elif not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError(f"{field} must be a normalized nonempty string")

    @property
    def key(self):
        return _hash(asdict(self))

    @property
    def scope(self):
        return {name: getattr(self, name) for name in SCOPE_COLUMNS}

    @property
    def scope_key(self):
        return _hash(self.scope)

    @property
    def sort_key(self):
        return tuple(str(value) for value in asdict(self).values())


@dataclass(frozen=True)
class HeadExpectation:
    generation: int = 0
    predecessor_event_id: str | None = None
    effective_result_id: str | None = None
    barrier_event_id: str | None = None
    barrier_action: str | None = None
    barrier_reason: str | None = None


@dataclass(frozen=True)
class SourceExpectation:
    product_code: str
    trade_date: date
    generation: int
    fingerprint: str


@dataclass(frozen=True)
class PublicationView:
    status: str
    result_id: str | None = None
    event_id: str | None = None
    generation: int = 0
    reason: str | None = None
    publication_time_evidence: str = "missing"


def _now():
    return datetime.now(UTC)


def _transaction(session):
    if not session.in_transaction():
        raise ValueError("caller must begin the transaction")


def _aware(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware UTC time required")
    return value.astimezone(UTC)


def head_key_for_result(result, *, audience="page", selector_policy="cme-selected.v1"):
    return HeadKey(
        **{name: getattr(result, name) for name in SCOPE_COLUMNS}, audience=audience, selector_policy=selector_policy
    )


def freeze_head_expectations(session: Session, keys):
    """Read a CAS snapshot, without initializing or locking publication heads."""
    snapshots = {}
    with session.no_autoflush:
        for key in keys:
            head = session.scalar(
                select(CmePublicationHead)
                .where(CmePublicationHead.head_key == key.key)
                .execution_options(populate_existing=True)
            )
            barrier = (
                session.get(CmePublicationEvent, head.active_barrier_id) if head and head.active_barrier_id else None
            )
            snapshots[key] = (
                HeadExpectation(
                    head.generation,
                    head.latest_event_id,
                    head.effective_result_id,
                    head.active_barrier_id,
                    barrier.action if barrier else None,
                    barrier.reason if barrier else None,
                )
                if head
                else HeadExpectation()
            )
    return snapshots


def begin_attempt(
    session: Session,
    *,
    key: HeadKey,
    producer: str,
    request_key: str,
    run_id: str | None = None,
    input_set_hash: str | None = None,
    source_fingerprint: str | None = None,
):
    _transaction(session)
    with session.no_autoflush:
        _insert(
            session,
            CmeAttemptHead,
            dict(
                scope_key=key.scope_key,
                **key.scope,
                next_attempt_seq=0,
                latest_attempt_id=None,
                latest_attempt_seq=0,
                updated_at=_now(),
            ),
            ["scope_key"],
        )
        head = session.scalars(
            select(CmeAttemptHead)
            .where(CmeAttemptHead.scope_key == key.scope_key)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()
        existing = session.scalar(
            select(CmeAnalysisAttempt).where(
                CmeAnalysisAttempt.producer == producer, CmeAnalysisAttempt.request_key == request_key
            )
        )
        if existing:
            if (existing.scope_key, existing.input_set_hash, existing.source_fingerprint) != (
                key.scope_key,
                input_set_hash,
                source_fingerprint,
            ):
                raise PublicationConflict("attempt request key has different frozen input")
            return existing
        sequence = head.next_attempt_seq + 1
        attempt = CmeAnalysisAttempt(
            id=str(uuid4()),
            scope_key=head.scope_key,
            attempt_seq=sequence,
            producer=producer,
            request_key=request_key,
            run_id=run_id,
            status="running",
            started_at=_now(),
            finished_at=None,
            input_set_hash=input_set_hash,
            source_fingerprint=source_fingerprint,
        )
        session.add(attempt)
        session.flush([attempt])
        head.next_attempt_seq = sequence
        head.latest_attempt_seq = sequence
        head.latest_attempt_id = attempt.id
        head.updated_at = _now()
        session.flush([head])
        return attempt


def finish_attempt(
    session: Session,
    *,
    attempt_id: str,
    status: str,
    result_id: str | None = None,
    error_code: str | None = None,
    conflict_content_hash: str | None = None,
):
    _transaction(session)
    if status not in {"succeeded", "failed", "conflict", "cancelled"}:
        raise ValueError("invalid terminal attempt status")
    attempt = session.scalars(
        select(CmeAnalysisAttempt)
        .where(CmeAnalysisAttempt.id == attempt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    values = dict(
        status=status, result_id=result_id, error_code=error_code, conflict_content_hash=conflict_content_hash
    )
    if attempt.status != "running":
        if any(getattr(attempt, name) != value for name, value in values.items()):
            raise PublicationConflict("terminal attempt is immutable")
        return attempt
    for name, value in values.items():
        setattr(attempt, name, value)
    attempt.finished_at = _now()
    session.flush([attempt])
    # Latest sequence was selected at begin; completing an old attempt cannot move it.
    return attempt


def _lock_sources(session, sources, *, allow_blocked=False):
    from apps.data_layer.cme_evidence_ingestion import lock_cme_source_writes

    lock_cme_source_writes(session)
    ordered = sorted(sources, key=lambda item: (item.product_code, item.trade_date))
    if len({(s.product_code, s.trade_date) for s in ordered}) != len(ordered):
        raise ValueError("duplicate source expectation")
    guards = []
    with session.no_autoflush:
        for source in ordered:
            guard = session.scalar(
                select(CmeSourceSelectionGuard)
                .where(
                    CmeSourceSelectionGuard.product_code == source.product_code,
                    CmeSourceSelectionGuard.trade_date == source.trade_date,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if (
                guard is None
                or guard.source_generation != source.generation
                or guard.selected_fingerprint != source.fingerprint
            ):
                raise SourceSelectionConflict("source guard missing or generation/fingerprint changed")
            if not allow_blocked and guard.status == "blocked":
                raise PublicationBlocked("source guard blocked")
            guards.append(guard)
    return guards


def _lock_heads(session, keys):
    heads = {}
    with session.no_autoflush:
        for key in sorted(keys, key=lambda key: key.sort_key):
            _insert(
                session,
                CmePublicationHead,
                dict(
                    head_key=key.key,
                    **asdict(key),
                    generation=0,
                    effective_result_id=None,
                    latest_event_id=None,
                    active_barrier_id=None,
                    updated_at=_now(),
                ),
                ["head_key"],
            )
            head = session.scalars(
                select(CmePublicationHead)
                .where(CmePublicationHead.head_key == key.key)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).one()
            heads[key] = head
    return heads


def _qualified(result):
    if result.quality_status != "pass":
        raise PublicationBlocked("result quality is not pass")
    if result.source_phase not in {"FINAL", "PRELIMINARY"}:
        raise PublicationBlocked("result source phase is not qualified")
    allowed = (
        {"available", "partial"}
        if result.result_kind == "cme_options_structure"
        else {"available", "partial", "unavailable"}
    )
    if result.status not in allowed:
        raise PublicationBlocked("result status is not publishable")


def _validate_inputs(session, results, sources):
    # All indexes belong to this validation call and its caller-owned transaction.
    # Twenty variants may reference the same bulletin; fetch each evidence family
    # once, but still prove every result/role's complete membership independently.
    result_ids = [result.id for result in results]
    scopes = {}
    structure_scopes = {}
    for result in results:
        identity = result.id if result.result_kind == "cme_options_structure" else result.structure_result_id
        cache_key = (identity, result.algorithm_version, result.result_kind)
        if cache_key not in structure_scopes:
            try:
                structure_scopes[cache_key] = result_expiry_scope(session, result)
            except CmeResultShapeError as error:
                raise PublicationBlocked(str(error)) from error
        scopes[result.id] = structure_scopes[cache_key]
    try:
        loaded_inputs = load_result_inputs(session, results)
    except CmeResultShapeError as error:
        raise PublicationBlocked(str(error)) from error
    by_result = {
        result_id: [row for row in rows if row.role != "reference"]
        for result_id, rows in loaded_inputs.items()
    }
    rows = [row for members in by_result.values() for row in members]
    expected = {(s.product_code, s.trade_date): (s.generation, s.fingerprint) for s in sources}
    actual = {(row.product_code, row.trade_date) for row in rows}
    if actual != set(expected):
        raise PublicationBlocked("frozen source expectation set does not match result inputs")
    fact_groups = {
        identity: (expiry, side)
        for identity, expiry, side in session.execute(
            select(CmeOptionFact.id, CmeOptionFact.expiry, CmeOptionFact.option_type)
            .join(CmeResultInput, CmeResultInput.warehouse_fact_id == CmeOptionFact.id)
            .where(CmeResultInput.result_id.in_({row.result_id for row in rows}), CmeResultInput.role != "reference")
            .distinct()
        )
    }
    binding_ids = {row.binding_id for row in rows if row.binding_id is not None}
    bindings = {
        binding.id: binding for binding in session.scalars(
            select(CmeSelectedEvidenceBinding).where(CmeSelectedEvidenceBinding.id.in_(binding_ids))
        )
    }
    evidence_by_id = {
        evidence.id: evidence for evidence in session.scalars(
            select(CmeParseEvidence).where(CmeParseEvidence.id.in_({b.evidence_id for b in bindings.values()}))
        )
    }
    edges_by_binding = defaultdict(dict)
    edge_groups = {}
    legacy_bindings = {
        row.binding_id for result_id, members in by_result.items() if scopes[result_id] is None for row in members
    }
    selected_expiries = {expiry for scope in scopes.values() if scope is not None for expiry in scope}
    statement = (select(CmeSelectedEvidenceFact, CmeOptionFact.expiry, CmeOptionFact.option_type)
                 .join(CmeOptionFact, CmeSelectedEvidenceFact.warehouse_fact_id == CmeOptionFact.id)
                 .where(CmeSelectedEvidenceFact.binding_id.in_(binding_ids)))
    if selected_expiries:
        statement = statement.where(or_(CmeSelectedEvidenceFact.binding_id.in_(legacy_bindings),
                                        CmeOptionFact.expiry.in_(selected_expiries)))
    for edge, expiry, side in session.execute(statement):
        edges_by_binding[edge.binding_id][edge.warehouse_fact_id] = (
            edge.source_record_id, edge.version_sha256, edge.batch_id,
        )
        edge_groups[edge.warehouse_fact_id] = (expiry, side)
    edge_fact_ids = {identity: set(indexed) for identity, indexed in edges_by_binding.items()}
    full_counts = dict(session.execute(select(CmeSelectedEvidenceFact.binding_id, func.count())
        .where(CmeSelectedEvidenceFact.binding_id.in_(binding_ids)).group_by(CmeSelectedEvidenceFact.binding_id)).all())
    parent_checks = defaultdict(list)
    for check in session.scalars(select(CmeTotalCheck).where(CmeTotalCheck.binding_id.in_(binding_ids))):
        parent_checks[check.binding_id].append(check)
    nearest_scopes = {}
    checks_by_result = defaultdict(list)
    for result_id, check in session.execute(
        select(CmeResultCheckRef.result_id, CmeTotalCheck)
        .join(CmeTotalCheck, CmeResultCheckRef.total_check_id == CmeTotalCheck.id)
        .where(CmeResultCheckRef.result_id.in_(result_ids))
    ):
        checks_by_result[result_id].append(check)
    required_fields = set(FIELDS)
    for result in results:
        scope = scopes[result.id]
        result_rows = by_result[result.id]
        current = [row for row in result_rows if row.role == "current"]
        if result.result_kind == "cme_options_structure":
            if not current:
                raise PublicationBlocked("structure has no current typed inputs")
            if {row.phase for row in current} != {result.source_phase}:
                raise PublicationBlocked("result source phase does not match current inputs")
        # Older structure-only decisions have no decision history identity.
        if not result_rows:
            if result.history_input_set_hash is not None:
                raise PublicationBlocked("decision has no typed inputs")
            continue
        if any(row.binding_id is None for row in result_rows):
            raise PublicationBlocked("selected inputs lack exact evidence bindings")
        expected_groups = set()
        by_role_binding = defaultdict(list)
        for row in result_rows:
            by_role_binding[row.role, row.binding_id].append(row)
        for (_role, binding_id), members in by_role_binding.items():
            binding = bindings.get(binding_id)
            indexed = edges_by_binding[binding_id]
            # The same bulletin can be both current and history. Validate each
            # role's complete membership independently, rather than summing it.
            expected_members = edge_fact_ids.get(binding_id, set())
            if scope is not None:
                expected_members = {identity for identity in expected_members if edge_groups[identity][0] in scope}
            if (
                binding is None
                or binding.status != "matched"
                or (binding.fact_count != len(members) if scope is None
                    else binding.fact_count != full_counts.get(binding_id, 0))
                or {row.warehouse_fact_id for row in members} != expected_members
            ):
                raise PublicationBlocked("result input membership does not match its exact evidence binding")
            if scope is not None:
                if not parent_checks[binding_id] or any(check.status != "pass" for check in parent_checks[binding_id]):
                    raise PublicationBlocked("full parent bulletin TOTAL quality is not pass")
                if _role == "current":
                    if binding_id not in nearest_scopes:
                        try:
                            nearest_scopes[binding_id] = nearest_binding_expiry_scope(session, binding, trade_date=result.trade_date)
                        except CmeResultShapeError as error:
                            raise PublicationBlocked(str(error)) from error
                    if nearest_scopes[binding_id] != scope:
                        raise PublicationBlocked("typed expiry scope is not the nearest eligible source expiries")
            evidence = evidence_by_id.get(binding.evidence_id)
            if evidence is None:
                raise PublicationBlocked("result input lineage does not match its exact evidence binding")
            evidence_lineage = (
                evidence.source_raw_id, evidence.raw_sha256, evidence.product_code,
                evidence.trade_date, evidence.report_date, evidence.phase,
            )
            if scope is not None:
                present_expiries = scope if _role == "current" else {edge_groups[identity][0] for identity in expected_members}
                expected_groups.update((binding_id, evidence.scope, expiry, side)
                                       for expiry in present_expiries for side in ("CALL", "PUT"))
            for row in members:
                if scope is None:
                    expected_groups.add((binding_id, evidence.scope, *fact_groups[row.warehouse_fact_id]))
                elif fact_groups[row.warehouse_fact_id][0] not in scope:
                    raise PublicationBlocked("result contains an expiry outside its typed scope")
                if (
                    row.selection_fingerprint != binding.selection_fingerprint
                    or row.source_generation != binding.source_generation
                    or (row.source_record_id, row.version_sha256, row.batch_id) != indexed[row.warehouse_fact_id]
                    or (row.source_raw_id, row.raw_sha256, row.product_code, row.trade_date, row.report_date, row.phase)
                    != evidence_lineage
                ):
                    raise PublicationBlocked("result input lineage does not match its exact evidence binding")
        checks = checks_by_result[result.id]
        if not checks or any(check.status != "pass" or (scope is not None and check.total_role != "monthly") for check in checks):
            raise PublicationBlocked("official TOTAL checks are not all pass")
        grouped = {}
        for check in checks:
            grouped.setdefault((check.binding_id, check.scope, check.expiry, check.side), set()).add(check.field_code)
        # Each binding (in its own role/day/edition) needs every five-field
        # group. A historical group cannot fill a hole in the current group.
        if expected_groups != set(grouped) or any(fields != required_fields for fields in grouped.values()):
            raise PublicationBlocked("official TOTAL check coverage is incomplete")
    for row in rows:
        if expected[(row.product_code, row.trade_date)] != (row.source_generation, row.guard_fingerprint):
            raise SourceSelectionConflict("result input does not match frozen source generation/fingerprint")


def _check_key_result(key, result):
    if key.scope != {name: getattr(result, name) for name in SCOPE_COLUMNS}:
        raise PublicationConflict("publication scope does not match result")


def _intent(key, expectation, *, action, result, sources, target_barrier_id, reason, clear_reason):
    return _hash(
        dict(
            key=asdict(key),
            expected=asdict(expectation),
            action=action,
            result_id=result.id if result else None,
            identity_hash=result.identity_hash if result else None,
            content_hash=result.content_hash if result else None,
            sources=[asdict(s) for s in sorted(sources, key=lambda s: (s.product_code, s.trade_date))],
            target_barrier_id=target_barrier_id,
            reason=reason,
            clear_reason=clear_reason,
        )
    )


def _publish(
    session,
    *,
    results_by_key,
    sources,
    head_expectations,
    request_key,
    action="publish",
    target_barriers=None,
    reason=None,
    clear_reason=None,
):
    _transaction(session)
    if not request_key or len(request_key) > 255 or not results_by_key:
        raise ValueError("publication request key and nonempty head set required")
    target_barriers = target_barriers or {}
    keys = list(results_by_key)
    if set(target_barriers) - set(keys):
        raise ValueError("barrier targets must belong to the publication head set")
    with session.no_autoflush:
        existing = {
            key: session.scalar(
                select(CmePublicationEvent).where(
                    CmePublicationEvent.head_key == key.key, CmePublicationEvent.request_key == request_key
                )
            )
            for key in keys
        }
    if head_expectations is None:
        head_expectations = freeze_head_expectations(session, keys)
        for key, event in existing.items():
            if event:
                previous = (
                    session.get(CmePublicationEvent, event.predecessor_event_id) if event.predecessor_event_id else None
                )
                barrier = (
                    session.get(CmePublicationEvent, previous.active_barrier_id)
                    if previous and previous.active_barrier_id
                    else None
                )
                head_expectations[key] = HeadExpectation(
                    event.expected_generation,
                    event.predecessor_event_id,
                    previous.effective_result_id if previous else None,
                    previous.active_barrier_id if previous else None,
                    barrier.action if barrier else None,
                    barrier.reason if barrier else None,
                )
    if set(head_expectations) != set(keys):
        raise ValueError("head expectation set must match complete publication head set")
    intents = {
        key: _intent(
            key,
            head_expectations[key],
            action=action,
            result=result,
            sources=sources,
            target_barrier_id=target_barriers.get(key),
            reason=reason,
            clear_reason=clear_reason,
        )
        for key, result in results_by_key.items()
    }
    if any(existing.values()):
        if not all(existing.values()) or any(existing[key].intent_hash != intents[key] for key in keys):
            raise PublicationConflict("publication request key has different content or incomplete head set")
        return [existing[key] for key in keys]  # Retry never changes a later barrier/head.
    guards = _lock_sources(session, sources, allow_blocked=action in {"block", "revoke", "hold"})
    heads = _lock_heads(session, keys)
    # Flush producer results only after acquiring the complete source/head lock set.
    session.flush()
    if action in {"publish", "clear"}:
        qualified = list({r.id: r for r in results_by_key.values() if r}.values())
        for result in qualified:
            _qualified(result)
        _validate_inputs(session, qualified, sources)
    plans = []
    for key, result in results_by_key.items():
        head = heads[key]
        expectation = head_expectations[key]
        if (head.generation, head.latest_event_id, head.effective_result_id) != (
            expectation.generation,
            expectation.predecessor_event_id,
            expectation.effective_result_id,
        ):
            raise PublicationConflict("publication head CAS lost")
        if result:
            _check_key_result(key, result)
        target = target_barriers.get(key)
        if action == "block" and (reason or "").startswith("CME_SOURCE_QUALITY:") and head.active_barrier_id:
            existing_barrier = session.get(CmePublicationEvent, head.active_barrier_id)
            if existing_barrier.action != "block" or not (existing_barrier.reason or "").startswith(
                "CME_SOURCE_QUALITY:"
            ):
                raise PublicationBlocked("source quality block cannot replace a manual barrier")
        if action in {"publish", "clear"} and head.active_barrier_id:
            if target != head.active_barrier_id or not clear_reason:
                raise PublicationBlocked("specific active barrier and correction reason required")
            barrier = session.get(CmePublicationEvent, target)
            if clear_reason == "corrected_source_quality" and (
                barrier.action != "block" or not (barrier.reason or "").startswith("CME_SOURCE_QUALITY:")
            ):
                raise PublicationBlocked("automatic correction cannot clear a manual barrier")
            if barrier.action == "revoke" and barrier.result_id == result.id:
                raise PublicationBlocked("revoked result cannot be restored by retry")
        elif target is not None:
            raise PublicationConflict("target barrier is not the active barrier")
        if action == "clear" and not head.active_barrier_id:
            raise PublicationConflict("no active barrier to clear")
        if action == "publish" and session.scalar(
            select(CmePublicationEvent.id)
            .where(
                CmePublicationEvent.head_key == key.key,
                CmePublicationEvent.action == "revoke",
                CmePublicationEvent.result_id == result.id,
            )
            .limit(1)
        ):
            raise PublicationBlocked("revoked result requires a new corrected version")
        if action == "revoke" and (result is None or head.effective_result_id != result.id):
            raise PublicationConflict("revoke must target the current effective result")
        identity = str(uuid4())
        effective = head.effective_result_id
        barrier = head.active_barrier_id
        if action == "publish":
            effective = result.id
            barrier = None
        elif action in {"block", "revoke"}:
            effective = None
            barrier = identity
        elif action == "clear":
            effective = None
            barrier = None  # Clearing does not revive an old effective pointer.
        qualification = (
            ("accepted" if getattr(result, "source_phase", None) == "FINAL" else "observe")
            if action == "publish"
            else ("rejected" if action in {"block", "revoke"} else "not_applicable")
        )
        values = dict(
            id=identity,
            head_key=key.key,
            generation=head.generation + 1,
            expected_generation=head.generation,
            request_key=request_key,
            intent_hash=intents[key],
            action=action,
            result_id=result.id if result else None,
            effective_result_id=effective,
            predecessor_event_id=head.latest_event_id,
            target_barrier_id=target,
            active_barrier_id=barrier,
            qualification=qualification,
            reason=reason,
            clear_reason=clear_reason,
            published_at=_now(),
        )
        values["event_hash"] = _hash({name: value for name, value in values.items() if name != "published_at"})
        plans.append((head, values))
    events = []
    for head, values in plans:
        event = CmePublicationEvent(**values)
        session.add(event)
        session.flush([event])
        for source in sources:
            session.add(
                CmePublicationSource(
                    event_id=event.id,
                    product_code=source.product_code,
                    trade_date=source.trade_date,
                    source_generation=source.generation,
                    source_fingerprint=source.fingerprint,
                )
            )
        head.generation = event.generation
        head.latest_event_id = event.id
        head.effective_result_id = event.effective_result_id
        head.active_barrier_id = event.active_barrier_id
        head.updated_at = event.published_at
        events.append(event)
    if action == "publish":
        for guard in guards:
            guard.status = "ready"  # Same source generation/fingerprint; only a legal publication does this.
            guard.reason = None
            guard.updated_at = _now()
    session.flush()
    return events


def publish_structure(
    session: Session,
    *,
    result_id: str,
    source_expectations,
    request_key: str,
    head_expectations=None,
    audience="gold_input",
    selector_policy="cme-selected.v1",
    target_barriers=None,
    clear_reason=None,
):
    with session.no_autoflush:
        result = next(
            (row for row in session.new if isinstance(row, CmeResultVersion) and row.id == result_id), None
        ) or session.get(CmeResultVersion, result_id)
    if result is None or result.result_kind != "cme_options_structure" or audience == "page":
        raise PublicationBlocked("standalone structure publication is for the Gold input audience")
    key = head_key_for_result(result, audience=audience, selector_policy=selector_policy)
    return _publish(
        session,
        results_by_key={key: result},
        sources=source_expectations,
        head_expectations=head_expectations,
        request_key=request_key,
        target_barriers=target_barriers,
        clear_reason=clear_reason,
    )[0]


def publish_page(
    session: Session,
    *,
    structure_result_id: str,
    decision_result_ids,
    source_expectations,
    request_key: str,
    head_expectations=None,
    selector_policy="cme-selected.v1",
    target_barriers=None,
    clear_reason=None,
):
    with session.no_autoflush:
        pending = {row.id: row for row in session.new if isinstance(row, CmeResultVersion)}
        structure = pending.get(structure_result_id) or session.get(CmeResultVersion, structure_result_id)
        decisions = session.scalars(select(CmeResultVersion).where(CmeResultVersion.id.in_(decision_result_ids))).all()
        decisions.extend(
            row
            for identity, row in pending.items()
            if identity in decision_result_ids and identity not in {value.id for value in decisions}
        )
    if (
        structure is None
        or structure.result_kind != "cme_options_structure"
        or len(decision_result_ids) != 20
        or len(decisions) != 20
        or {r.lookback_days for r in decisions} != set(range(1, 21))
    ):
        raise PublicationBlocked("page requires one structure and all twenty decision variants")
    for decision in decisions:
        if (
            decision.result_kind != "cme_options_decision"
            or decision.structure_result_id != structure.id
            or decision.mode != "report_only"
            or decision.price_input_version != "NONE"
            or any(
                getattr(decision, name) != getattr(structure, name)
                for name in ("namespace", "asset", "domain", "product_code", "business_date")
            )
            or decision.trade_date != structure.trade_date
            or decision.source_phase != structure.source_phase
            or decision.variant_key != f"lookback:{decision.lookback_days}:report_only"
        ):
            raise PublicationBlocked("decision variants do not pair to this structure")
    results = [structure, *sorted(decisions, key=lambda r: r.lookback_days)]
    mapping = {
        head_key_for_result(result, audience="page", selector_policy=selector_policy): result for result in results
    }
    return _publish(
        session,
        results_by_key=mapping,
        sources=source_expectations,
        head_expectations=head_expectations,
        request_key=request_key,
        target_barriers=target_barriers,
        clear_reason=clear_reason,
    )


def transition_publication(
    session: Session,
    *,
    key: HeadKey,
    action: str,
    source_expectations,
    request_key: str,
    expectation: HeadExpectation,
    result_id=None,
    target_barrier_id=None,
    reason=None,
    clear_reason=None,
):
    """Explicit HOLD/BLOCK/REVOKE/CLEAR intent; never inferred from an attempt."""
    if action not in {"hold", "block", "revoke", "clear"}:
        raise ValueError("use a qualified publication API for publish")
    if action in {"block", "revoke", "clear"} and not reason:
        raise ValueError("barrier/revocation reason required")
    with session.no_autoflush:
        result = next(
            (row for row in session.new if isinstance(row, CmeResultVersion) and row.id == result_id), None
        ) or (session.get(CmeResultVersion, result_id) if result_id else None)
    if result_id and result is None:
        raise PublicationConflict("missing result")
    if action == "clear" and result is None:
        raise PublicationBlocked("clear requires a corrected qualified result")
    return _publish(
        session,
        results_by_key={key: result},
        sources=source_expectations,
        head_expectations={key: expectation},
        request_key=request_key,
        action=action,
        target_barriers={key: target_barrier_id} if target_barrier_id else None,
        reason=reason,
        clear_reason=clear_reason,
    )[0]


def confirm_publication_visibility(engine: Engine, *, event_id: str, observer_version="cme-visibility.v1"):
    """Read an already committed event in a NEW transaction, then confirm once."""
    if not isinstance(engine, Engine):
        raise ValueError("visibility requires an Engine, not the producer Session/Connection")
    with Session(engine, expire_on_commit=False) as session, session.begin():
        event = session.get(CmePublicationEvent, event_id)
        if event is None:
            raise PublicationBlocked("event is not independently visible")
        _insert(
            session,
            CmePublicationVisibility,
            dict(
                event_id=event.id,
                observed_committed_at=max(_now(), event.published_at),
                event_hash=event.event_hash,
                generation=event.generation,
                observer_version=observer_version,
            ),
            ["event_id"],
        )
        receipt = session.get(CmePublicationVisibility, event_id)
        if receipt.event_hash != event.event_hash or receipt.generation != event.generation:
            raise PublicationConflict("visibility event hash/generation mismatch")
        return receipt


def list_unconfirmed_publication_events(session: Session, *, limit: int = 100):
    """Read-only bounded outbox scan for an explicit independent confirmer."""
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ValueError("confirmation scan limit must be between 1 and 200")
    with session.no_autoflush:
        return session.scalars(
            select(CmePublicationEvent)
            .outerjoin(CmePublicationVisibility, CmePublicationVisibility.event_id == CmePublicationEvent.id)
            .where(CmePublicationVisibility.event_id.is_(None))
            .order_by(CmePublicationEvent.published_at, CmePublicationEvent.head_key, CmePublicationEvent.generation)
            .limit(limit)
        ).all()


def read_publication(session: Session, *, key: HeadKey, published_as_of: datetime | None = None):
    """Compatible single-head read; every call obtains fresh publication state."""
    return read_publications(session, keys=[key], published_as_of=published_as_of)[key]


def read_publications(session: Session, *, keys, published_as_of: datetime | None = None):
    """Fresh batch read; qualification is shared with the serving read model."""
    cutoff = _aware(published_as_of) if published_as_of is not None else None
    keys = list(dict.fromkeys(keys))
    if not keys:
        return {}
    with session.no_autoflush:
        query = select(CmePublicationEvent).where(CmePublicationEvent.head_key.in_([key.key for key in keys]))
        if cutoff is not None:
            query = query.where(CmePublicationEvent.published_at <= cutoff)
        events = list(session.scalars(query.execution_options(populate_existing=True)))
        event_ids = [event.id for event in events]
        receipts = {receipt.event_id: receipt for receipt in session.scalars(
            select(CmePublicationVisibility).where(CmePublicationVisibility.event_id.in_(event_ids))
            .execution_options(populate_existing=True))} if event_ids else {}
        result_ids = {event.effective_result_id for event in events if event.effective_result_id is not None}
        results = {result.id: result for result in session.scalars(
            select(CmeResultVersion).where(CmeResultVersion.id.in_(result_ids))
            .execution_options(populate_existing=True))} if result_ids else {}
        sources_by_event = defaultdict(list)
        if event_ids:
            for source in session.scalars(select(CmePublicationSource).where(
                    CmePublicationSource.event_id.in_(event_ids)).execution_options(populate_existing=True)):
                sources_by_event[source.event_id].append(source)
        scopes = {(source.product_code, source.trade_date)
                  for sources in sources_by_event.values() for source in sources}
        guards = {(guard.product_code, guard.trade_date): guard for guard in session.scalars(
            select(CmeSourceSelectionGuard).where(tuple_(
                CmeSourceSelectionGuard.product_code, CmeSourceSelectionGuard.trade_date,
            ).in_(scopes)).execution_options(populate_existing=True))} if scopes else {}
        return _qualify_publications(keys=keys, cutoff=cutoff, events=events, receipts=receipts,
            results=results, sources_by_event=sources_by_event, guards=guards)


def _qualify_publications(*, keys, cutoff, events, receipts, results, sources_by_event, guards):
    """Pure in-memory authority checks over one fetched publication snapshot.

    Both ledger and serving readers use these exact chain/PIT/HOLD/source rules.
    Input rows can be unordered or shared across heads; no Session or lazy IO.
    """
    views = {}
    by_head = defaultdict(list)
    for event in events:
        by_head[event.head_key].append(event)
    for chain in by_head.values():
        chain.sort(key=lambda event: event.generation)
    chains = {}
    for key in keys:
        events = by_head[key.key]
        if not events:
            views[key] = PublicationView("missing")
            continue
        predecessor = None
        for index, event in enumerate(events, 1):
            if event.generation != index or event.predecessor_event_id != predecessor:
                views[key] = PublicationView("blocked", reason="publication_chain_unproven")
                break
            predecessor = event.id
        else:
            chains[key] = events
    candidates = {}
    for key, events in chains.items():
        latest = events[-1]
        if cutoff is not None and any(
            event.id not in receipts
            or receipts[event.id].observed_committed_at > cutoff
            or receipts[event.id].event_hash != event.event_hash
            or receipts[event.id].generation != event.generation
            for event in events
        ):
            views[key] = PublicationView(
                "blocked", event_id=latest.id, generation=latest.generation, reason="publication_time_unproven"
            )
            continue
        evidence = "confirmed" if latest.id in receipts else "missing"
        if latest.active_barrier_id:
            views[key] = PublicationView(
                "blocked", event_id=latest.id, generation=latest.generation,
                reason="active_barrier", publication_time_evidence=evidence,
            )
        elif latest.effective_result_id is None:
            views[key] = PublicationView(
                "missing", event_id=latest.id, generation=latest.generation, publication_time_evidence=evidence,
            )
        else:
            candidates[key] = (events, latest, evidence)
    effective = {}
    for key, (events, latest, evidence) in candidates.items():
        result = results.get(latest.effective_result_id)
        if result is None:
            views[key] = PublicationView("blocked", reason="publication_chain_unproven")
            continue
        if cutoff is not None and any(
            value > cutoff for value in (result.input_known_at, result.computed_at, result.persisted_at)
        ):
            views[key] = PublicationView(
                "blocked", event_id=latest.id, generation=latest.generation, reason="publication_time_unproven"
            )
            continue
        # HOLD uses the original effective publication's frozen sources.
        published = next((event for event in reversed(events)
                          if event.action == "publish" and event.result_id == result.id), None)
        if published is None:
            views[key] = PublicationView("blocked", reason="publication_chain_unproven")
        else:
            effective[key] = (latest, evidence, result.id, published.id)
    for key, (latest, evidence, result_id, published_id) in effective.items():
        sources = sources_by_event[published_id]
        for source in sources:
            guard = guards.get((source.product_code, source.trade_date))
            if (guard is None or guard.source_generation != source.source_generation
                    or guard.selected_fingerprint != source.source_fingerprint):
                views[key] = PublicationView(
                    "blocked", event_id=latest.id, generation=latest.generation,
                    reason="publication_time_unproven" if cutoff else "source_changed",
                    publication_time_evidence=evidence,
                )
                break
            if cutoff is None and guard.status != "ready":
                views[key] = PublicationView(
                    "blocked", event_id=latest.id, generation=latest.generation,
                    reason="source_not_ready", publication_time_evidence=evidence,
                )
                break
        else:
            views[key] = (
                PublicationView("available", result_id, latest.id, latest.generation,
                                publication_time_evidence=evidence)
                if sources else PublicationView("blocked", reason="source_binding_missing")
            )
    return {key: views[key] for key in keys}


def enqueue_export(session: Session, *, result_id: str, format: str, template_version: str):
    _transaction(session)
    values = dict(
        id=str(uuid4()),
        result_id=result_id,
        format=format,
        template_version=template_version,
        status="pending",
        attempt_count=0,
        next_retry_at=_now(),
        created_at=_now(),
        updated_at=_now(),
    )
    _insert(session, CmeExportJob, values, ["result_id", "format", "template_version"])
    return session.scalar(
        select(CmeExportJob).where(
            CmeExportJob.result_id == result_id,
            CmeExportJob.format == format,
            CmeExportJob.template_version == template_version,
        )
    )


def claim_export(session: Session, *, lease_seconds=300, job_id: str | None = None):
    _transaction(session)
    if lease_seconds <= 0:
        raise ValueError("positive export lease required")
    now = _now()
    statement = (
        select(CmeExportJob)
        .where(
            or_(
                and_(CmeExportJob.status.in_(["pending", "failed"]), CmeExportJob.next_retry_at <= now),
                and_(CmeExportJob.status == "processing", CmeExportJob.lease_expires_at <= now),
            )
        )
        .order_by(CmeExportJob.next_retry_at, CmeExportJob.id)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if job_id is not None:
        statement = statement.where(CmeExportJob.id == job_id)
    job = session.scalar(statement)
    if job:
        job.status = "processing"
        job.claim_token = str(uuid4())
        job.attempt_count += 1
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.updated_at = now
        session.flush([job])
    return job


def finish_export(
    session: Session,
    *,
    job_id: str,
    claim_token: str,
    artifact_id: str | None = None,
    content_hash: str | None = None,
    error_code: str | None = None,
    retry_seconds=60,
):
    _transaction(session)
    job = session.scalars(
        select(CmeExportJob)
        .where(CmeExportJob.id == job_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if job.status != "processing" or job.claim_token != claim_token:
        raise PublicationConflict("export claim changed")
    if not error_code and (not artifact_id or not content_hash):
        raise ValueError("successful export requires artifact identity/hash")
    job.status = "failed" if error_code else "succeeded"
    job.error_code = error_code
    job.artifact_id = artifact_id
    job.content_hash = content_hash
    job.next_retry_at = _now() + timedelta(seconds=max(0, retry_seconds))
    job.lease_expires_at = None
    job.updated_at = _now()
    session.flush([job])
    return job
