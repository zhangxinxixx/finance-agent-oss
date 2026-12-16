"""Transaction-owned CME evidence primitives; no commits or publication.

Call inside a caller-owned Session transaction. No helper commits or rolls back
the caller's transaction. Supported on PostgreSQL; SQLite supports storage tests
but cannot prove the row-lock contract.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Integer, Numeric, func, insert, select
from sqlalchemy.orm import Session

from apps.parsers.cme.strike_filter import EXTREME_STRIKE_REASON, edition_strike_filter, outside_strike_band

from database.models.cme import CmeRawFile
from database.models.cme_evidence import (
    FIELDS,
    CmeParseEvidence,
    CmeTotalObservation,
    CmeDetailFieldCoverage,
    CmeSelectedEvidenceBinding,
    CmeSelectedEvidenceFact,
    CmeTotalResolution,
    CmeDetailAggregate,
    CmeTotalCheck,
    CmeSourceSelectionGuard,
    CmeTotalResolutionMember,
)
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import CmeOptionFact


class EvidenceConflict(ValueError):
    """A write-once identity already contains different business content."""


class SourceSelectionConflict(ValueError):
    """Frozen source generation/fingerprint no longer matches the locked row."""


def _transaction(session):
    if not session.in_transaction():
        raise ValueError("caller must begin the transaction")


def _canonical(value):
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("aware datetime required")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    return value


def _hash(value):
    return hashlib.sha256(json.dumps(_canonical(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _normalize(model, values):
    values = dict(values)
    columns = model.__table__.c
    unknown = set(values) - set(columns.keys())
    if unknown:
        raise ValueError(f"unknown {model.__tablename__} fields: {sorted(unknown)}")
    for key, value in list(values.items()):
        if value is None:
            continue
        column = columns[key]
        if isinstance(column.type, Numeric):
            numeric = Decimal(str(value))
            if not numeric.is_finite():
                raise ValueError(f"{key} must be finite")
            quantized = numeric.quantize(Decimal(1).scaleb(-column.type.scale))
            if numeric != quantized:
                raise ValueError(f"{key} exceeds NUMERIC scale {column.type.scale}")
            values[key] = quantized
        elif isinstance(column.type, Integer):
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"{key} must be an integer")
        elif isinstance(value, datetime):
            _canonical(value)  # strict aware timestamps before any SQL
    for column in columns:
        if column.nullable and column.name != "bundle_transaction_id":
            values.setdefault(column.name, None)
    return values


def _insert(session, model, values, keys):
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise ValueError("CME evidence supports PostgreSQL or SQLite only")
    statement = insert(model).values(**values).on_conflict_do_nothing(index_elements=keys)
    session.execute(statement)


def _once(session, model, values, keys, ignored=()):
    values = _normalize(model, values)
    if "id" in model.__table__.c:
        values.setdefault("id", str(uuid4()))
    if "created_at" in model.__table__.c:
        values.setdefault("created_at", datetime.now(UTC))
    _insert(session, model, values, keys)
    existing = session.scalars(select(model).where(*(getattr(model, key) == values[key] for key in keys))).one()
    for key, value in values.items():
        if key not in {"id", "created_at", *ignored} and _canonical(getattr(existing, key)) != _canonical(value):
            raise EvidenceConflict(f"{model.__tablename__}: immutable {key} conflict")
    return existing


def persist_parse_evidence(
    session: Session, *, header: dict, totals: list[dict], coverage: list[dict]
) -> CmeParseEvidence:
    """Freeze a complete evidence bundle; new timestamps do not rewrite history.

    The ODS repository supplies cells captured before parser zero coercion. Each
    duplicate TOTAL needs its actual page/row/occurrence identity. Callers cannot
    append through this interface: any changed child changes the bundle hash.
    """
    _transaction(session)
    header = _normalize(CmeParseEvidence, header)
    totals = [_normalize(CmeTotalObservation, row) for row in totals]
    coverage = [_normalize(CmeDetailFieldCoverage, row) for row in coverage]
    forbidden = {"id", "content_hash", "created_at", "bundle_transaction_id"}
    if forbidden & header.keys() or any({"id", "evidence_id", "created_at"} & row.keys() for row in totals + coverage):
        raise ValueError("repository owns evidence identity and hash")
    for rows, keys in (
        (totals, ("occurrence_ordinal", "field_code")),
        (coverage, ("scope", "source_page", "row_locator", "field_code")),
    ):
        identities = [tuple(row[key] for key in keys) for row in rows]
        if len(set(identities)) != len(identities):
            raise EvidenceConflict("duplicate source occurrence identity in evidence bundle")
    raw = session.get(CmeRawFile, header["source_raw_id"])
    if raw is None or raw.sha256 != header["raw_sha256"] or raw.report_date != header["report_date"].isoformat():
        raise EvidenceConflict("actual raw identity/hash mismatch")
    _canonical(header["parse_available_at"])
    business_header = {key: value for key, value in header.items() if key != "parse_available_at"}

    def sort_rows(rows):
        return sorted(rows, key=lambda row: json.dumps(_canonical(row), sort_keys=True))

    header["content_hash"] = _hash(
        {"header": business_header, "totals": sort_rows(totals), "coverage": sort_rows(coverage)}
    )
    evidence = _once(
        session, CmeParseEvidence, header, ["raw_sha256", "edition_fingerprint"], ignored=("parse_available_at",)
    )
    prior_count = session.scalar(
        select(func.count()).select_from(CmeTotalObservation).where(CmeTotalObservation.evidence_id == evidence.id)
    ) + session.scalar(
        select(func.count())
        .select_from(CmeDetailFieldCoverage)
        .where(CmeDetailFieldCoverage.evidence_id == evidence.id)
    )
    if prior_count:
        if prior_count != len(totals) + len(coverage):
            raise EvidenceConflict("incomplete persisted evidence bundle")
        return evidence
    # Header hash already freezes the entire normalized bundle and duplicate
    # child identities were rejected before SQL. Bulk append avoids a SELECT
    # and INSERT roundtrip for every one of tens of thousands of PDF cells.
    # A conflicting existing child is an error, never silently skipped.
    for model, rows in ((CmeTotalObservation, totals), (CmeDetailFieldCoverage, coverage)):
        if rows:
            session.execute(insert(model), [dict(row,evidence_id=evidence.id,id=str(uuid4()),
                created_at=datetime.now(UTC)) for row in rows])
    return evidence


def lock_source_guard(session: Session, *, product_code: str, trade_date: date) -> CmeSourceSelectionGuard:
    """Initialize then hold a (product,trade_date) lock until caller commit.

    This matches the current selector across report dates/phases. A newer report
    date must use the very same row. ETL, producer freeze and publication first
    share the transaction coordinator, then acquire these scope locks.
    """
    _transaction(session)
    with session.no_autoflush:
        _insert(
            session,
            CmeSourceSelectionGuard,
            dict(
                product_code=product_code,
                trade_date=trade_date,
                source_generation=0,
                status="pending",
                updated_at=datetime.now(UTC),
            ),
            ["product_code", "trade_date"],
        )
        return session.scalars(
            select(CmeSourceSelectionGuard)
            .where(
                CmeSourceSelectionGuard.product_code == product_code,
                CmeSourceSelectionGuard.trade_date == trade_date,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()


def assert_source_guard(guard, *, expected_generation: int, expected_fingerprint: str | None):
    if guard.source_generation != expected_generation or guard.selected_fingerprint != expected_fingerprint:
        raise SourceSelectionConflict("source generation/fingerprint changed")


def advance_source_guard(
    session: Session,
    *,
    product_code: str,
    trade_date: date,
    expected_generation: int,
    expected_fingerprint: str | None,
    selected_report_date: date | None,
    selected_receipt_id: int | None,
    selected_fingerprint: str | None,
    status: str,
    reason: str | None = None,
):
    guard = lock_source_guard(session, product_code=product_code, trade_date=trade_date)
    assert_source_guard(guard, expected_generation=expected_generation, expected_fingerprint=expected_fingerprint)
    if status not in {"pending", "blocked"}:
        raise ValueError("source mutation must be pending or blocked; ready requires a future publication transaction")
    if selected_receipt_id is not None:
        receipt = session.get(LoadBatch, selected_receipt_id)
        if receipt is None or receipt.dataset != "cme-options":
            raise EvidenceConflict("selected receipt must be a CME load batch")
    values = dict(
        selected_report_date=selected_report_date,
        selected_receipt_id=selected_receipt_id,
        selected_fingerprint=selected_fingerprint,
        status=status,
        reason=reason,
    )
    changed = guard.selected_fingerprint != selected_fingerprint or guard.status != status
    if any(getattr(guard, key) != value for key, value in values.items()):
        for key, value in values.items():
            setattr(guard, key, value)
        if changed:
            guard.source_generation += 1
        guard.updated_at = datetime.now(UTC)
        session.flush()
    return guard


def selection_fingerprint(facts):
    """Exact membership/version identity; adding/replacing one fact changes it."""
    return _hash(
        sorted(
            [
                dict(
                    source_record_id=f.source_record_id,
                    version_sha256=f.version_sha256,
                    source_raw_id=f.source_raw_id,
                    raw_sha256=f.raw_sha256,
                    product_code=f.product_code,
                    trade_date=f.trade_date,
                    report_date=f.report_date,
                    phase=f.version_type,
                    parse_status=f.parse_status,
                    quality_status=f.quality_status,
                )
                for f in facts
            ],
            key=lambda row: json.dumps(_canonical(row), sort_keys=True),
        )
    )


def source_selection_fingerprint(facts, receipt, evidence, *, qualification_status, reason=None, selected_report_date=None):
    """Semantic source generation, excluding execution/receipt surrogate IDs.

    Fact membership has its own fingerprint. Receipt qualification and immutable
    parse edition belong to the source generation, including rejected/empty
    reparses that append no facts. Lifecycle pending/ready is not source input.
    """
    return _hash(dict(
        facts=selection_fingerprint(facts),
        selected_report_date=selected_report_date if selected_report_date is not None else
            evidence.report_date if evidence is not None else facts[0].report_date if facts else
            receipt.producer_date if receipt is not None else None,
        receipt=None if receipt is None else dict(source_cursor=receipt.source_cursor,
            source_sha256=receipt.source_sha256, status=receipt.status,
            rejected=int(receipt.rejected or 0), processed=receipt.processed,
            quality_status=receipt.quality_status, error_code=receipt.error_code),
        edition=None if evidence is None else dict(raw_sha256=evidence.raw_sha256,
            edition_fingerprint=evidence.edition_fingerprint, content_hash=evidence.content_hash),
        qualification_status=qualification_status, reason=reason))


def synchronize_source_guard(session, *, product_code, trade_date, facts, receipt, evidence,
                             qualification_status, reason=None, selected_report_date=None):
    """Recompute semantic identity; an identical retry preserves ready/blocked.

    Call after selecting the actual source under the writer/scope locks. This
    helper never turns pending/blocked into ready, including a caller that
    labels a computation successful.
    """
    if qualification_status not in {'qualified', 'blocked'}:
        raise ValueError('invalid source qualification')
    if qualification_status == 'qualified' and reason is not None:
        raise ValueError('qualified source reason must be None')
    if qualification_status == 'qualified':
        from database.queries.warehouse_cme import _eligible
        if evidence is None or receipt is None or not _eligible([(f,receipt) for f in facts], evidence.phase):
            raise EvidenceConflict('qualified source requires actual eligible facts/receipt/evidence')
    guard = lock_source_guard(session, product_code=product_code, trade_date=trade_date)
    fingerprint = source_selection_fingerprint(facts,receipt,evidence,
        qualification_status=qualification_status,reason=reason,selected_report_date=selected_report_date)
    if guard.selected_fingerprint == fingerprint:
        guard.selected_receipt_id = receipt.id if receipt else None
        guard.selected_report_date = selected_report_date
        session.flush([guard])
        return guard
    return advance_source_guard(session,product_code=product_code,trade_date=trade_date,
        expected_generation=guard.source_generation,expected_fingerprint=guard.selected_fingerprint,
        selected_report_date=selected_report_date,selected_receipt_id=receipt.id if receipt else None,
        selected_fingerprint=fingerprint,status='pending' if qualification_status=='qualified' else 'blocked',reason=reason)


def bind_selected_evidence(
    session: Session,
    *,
    evidence_id: str,
    selected_receipt_id: int,
    expected_generation: int,
    fact_locations: dict[int, tuple[int, str]],
    input_known_at: datetime,
    expected_guard_fingerprint: str | None = None,
    allow_blocked: bool = False,
):
    """Bind exact selected facts, not just equal counts; no selector is replaced."""
    _transaction(session)
    _canonical(input_known_at)
    evidence = session.get(CmeParseEvidence, evidence_id)
    if evidence is None:
        raise EvidenceConflict("missing parse evidence")
    guard = lock_source_guard(session, product_code=evidence.product_code, trade_date=evidence.trade_date)
    facts = session.scalars(
        select(CmeOptionFact).where(CmeOptionFact.id.in_(fact_locations)).order_by(CmeOptionFact.id)
    ).all()
    if len(facts) != len(fact_locations) or not facts:
        raise EvidenceConflict("missing/empty exact fact set")
    fingerprint = selection_fingerprint(facts)
    assert_source_guard(guard, expected_generation=expected_generation,
        expected_fingerprint=expected_guard_fingerprint if expected_guard_fingerprint is not None else fingerprint)
    receipt = session.get(LoadBatch, selected_receipt_id)
    if (
        receipt is None
        or receipt.dataset != "cme-options"
        or receipt.source_cursor != evidence.source_raw_id
        or receipt.status != "loaded"
        or int(receipt.rejected or 0) != 0
        or receipt.processed != len(facts)
        or receipt.error_code is not None
        or receipt.quality_status != evidence.phase
        or guard.selected_receipt_id != selected_receipt_id
        or guard.selected_report_date != evidence.report_date
        or (guard.status == "blocked" and not allow_blocked)
    ):
        raise EvidenceConflict("selected receipt/guard qualification mismatch")
    if expected_guard_fingerprint is not None:
        semantic = source_selection_fingerprint(facts,receipt,evidence,
            qualification_status="blocked" if guard.status == "blocked" else "qualified",reason=guard.reason,
            selected_report_date=guard.selected_report_date)
        if semantic != expected_guard_fingerprint:
            raise EvidenceConflict("selected facts/evidence do not match semantic source guard")
    if (
        len({fact.retrieved_at for fact in facts}) != 1
        or len({fact.source_url for fact in facts}) != 1
        or len({fact.raw_path for fact in facts}) != 1
    ):
        raise EvidenceConflict("selected fact provenance is mixed")
    for fact in facts:
        location = fact_locations[fact.id]
        if not isinstance(location, (tuple, list)) or len(location) != 2:
            raise EvidenceConflict("invalid fact source location")
        page, locator = location
        if not isinstance(page, int) or isinstance(page, bool) or page <= 0:
            raise EvidenceConflict("invalid fact source page")
        if not isinstance(locator, str) or not locator.strip() or len(locator) > 128:
            raise EvidenceConflict("invalid fact row locator")
        if fact.source_page is not None and fact.source_page != page:
            raise EvidenceConflict("fact/coverage source page mismatch")
        if fact.parse_status != evidence.phase or fact.quality_status != evidence.phase:
            raise EvidenceConflict("selected fact phase qualification mismatch")
        if (
            fact.source_raw_id,
            fact.raw_sha256,
            fact.product_code,
            fact.trade_date,
            fact.report_date,
            fact.version_type,
        ) != (
            evidence.source_raw_id,
            evidence.raw_sha256,
            evidence.product_code,
            evidence.trade_date,
            evidence.report_date,
            evidence.phase,
        ):
            raise EvidenceConflict("selected fact edition mismatch")
        if fact.retrieved_at > input_known_at or (fact.as_of and fact.as_of > input_known_at):
            raise EvidenceConflict("input_known_at precedes selected input availability")
    if evidence.parse_available_at > input_known_at or (receipt.as_of and receipt.as_of > input_known_at):
        raise EvidenceConflict("input_known_at precedes evidence/receipt availability")
    binding = _once(
        session,
        CmeSelectedEvidenceBinding,
        dict(
            evidence_id=evidence.id,
            selected_receipt_id=selected_receipt_id,
            selection_fingerprint=fingerprint,
            fact_count=len(facts),
            source_generation=expected_generation,
            input_known_at=input_known_at,
            status="matched",
            reason=None,
        ),
        ["selected_receipt_id", "selection_fingerprint", "evidence_id"],
    )
    for fact in facts:
        page, locator = fact_locations[fact.id]
        _once(
            session,
            CmeSelectedEvidenceFact,
            dict(
                binding_id=binding.id,
                warehouse_fact_id=fact.id,
                batch_id=fact.batch_id,
                source_record_id=fact.source_record_id,
                version_sha256=fact.version_sha256,
                source_page=page,
                row_locator=locator,
            ),
            ["binding_id", "warehouse_fact_id"],
        )
    return binding


def monthly_detail_values(facts, cells, bounds, *, locations=None):
    """Reconstruct one expiry/side PDF total from facts and documented exclusions."""
    by_strike = {fact.strike: fact for fact in facts}
    by_field = defaultdict(dict)
    positions = defaultdict(set)
    for cell in cells:
        positions[cell.strike].add((cell.source_page, cell.row_locator))
        by_field[cell.field_code][cell.strike] = cell
    values = dict.fromkeys(FIELDS)
    if (not cells or len(by_strike) != len(facts) or not by_strike.keys() <= positions.keys()
            or any(len(pos) != 1 for pos in positions.values())):
        return values
    anchor, band = bounds or (None, None)
    for field in FIELDS:
        if by_field[field].keys() != positions.keys():
            continue
        total = 0
        for strike, cell in by_field[field].items():
            if cell.presence != "present":
                break
            fact = by_strike.get(strike)
            outside = outside_strike_band(strike, anchor, band)
            if fact is None:
                if cell.included or cell.skip_reason != EXTREME_STRIKE_REASON or not outside:
                    break
                total += cell.observed_value
            else:
                if (not cell.included or outside or getattr(fact, field) != cell.observed_value
                        or (locations is not None and locations[fact.id] != (cell.source_page, cell.row_locator))):
                    break
                total += getattr(fact, field)
        else:
            values[field] = total
    return values


def reconcile_binding(
    session: Session, *, binding_id: str, total_role: str = "monthly", rule_version: str = "cme-five-fields.v1"
):
    """Persist exact integer aggregate/resolution/check facts for this binding.

    Missing/ambiguous evidence or incomplete coverage yields unknown. Identical
    TOTAL occurrences resolve to the common value without summing them.
    """
    _transaction(session)
    if total_role != "monthly":
        raise ValueError("this foundation reconciles official monthly TOTAL only")
    binding = session.get(CmeSelectedEvidenceBinding, binding_id)
    if binding is None:
        raise EvidenceConflict("missing binding")
    evidence = session.get(CmeParseEvidence, binding.evidence_id)
    pairs = session.execute(
        select(CmeSelectedEvidenceFact, CmeOptionFact)
        .join(CmeOptionFact, CmeOptionFact.id == CmeSelectedEvidenceFact.warehouse_fact_id)
        .where(CmeSelectedEvidenceFact.binding_id == binding_id)
    ).all()
    coverage = session.scalars(
        select(CmeDetailFieldCoverage).where(CmeDetailFieldCoverage.evidence_id == evidence.id)
    ).all()
    observations = session.scalars(
        select(CmeTotalObservation).where(
            CmeTotalObservation.evidence_id == evidence.id, CmeTotalObservation.total_role == total_role
        )
    ).all()
    groups = {(evidence.scope, f.expiry, f.option_type) for _, f in pairs}
    groups.update((o.scope, o.expiry, o.side) for o in observations)
    groups.update((c.scope, c.expiry, c.side) for c in coverage)
    bounds = edition_strike_filter(evidence.config_version)
    checks = []
    for scope, expiry, side in sorted(groups):
        selected = [
            (edge, fact)
            for edge, fact in pairs
            if (evidence.scope, fact.expiry, fact.option_type) == (scope, expiry, side)
        ]
        values = {
            field: sum(getattr(f, field) for _, f in selected)
            if selected and all(getattr(f, field) is not None for _, f in selected)
            else None
            for field in FIELDS
        }
        pdf_values = monthly_detail_values(
            [fact for _, fact in selected],
            [c for c in coverage if (c.scope, c.expiry, c.side) == (scope, expiry, side)],
            bounds, locations={f.id: (edge.source_page, edge.row_locator) for edge, f in selected},
        )
        aggregate = _once(
            session,
            CmeDetailAggregate,
            dict(
                binding_id=binding.id,
                scope=scope,
                expiry=expiry,
                side=side,
                rule_version=rule_version,
                row_count=len(selected),
                **values,
            ),
            ["binding_id", "scope", "expiry", "side", "rule_version"],
        )
        for field in FIELDS:
            candidates = sorted(
                [o for o in observations if (o.scope, o.expiry, o.side, o.field_code) == (scope, expiry, side, field)],
                key=lambda o: (o.source_page, o.row_locator, o.occurrence_ordinal, o.id),
            )
            distinct = {o.observed_value for o in candidates if o.presence == "present"}
            status = (
                "missing"
                if not candidates
                else "conflict"
                if len(distinct) > 1
                else "incomplete"
                if any(o.presence != "present" for o in candidates)
                else "single"
                if len(candidates) == 1
                else "identical_duplicate"
            )
            resolution = _once(
                session,
                CmeTotalResolution,
                dict(
                    evidence_id=evidence.id,
                    scope=scope,
                    expiry=expiry,
                    side=side,
                    total_role=total_role,
                    field_code=field,
                    rule_version=rule_version,
                    candidate_count=len(candidates),
                    distinct_value_count=len(distinct),
                    selected_observation_id=candidates[0].id if status in {"single", "identical_duplicate"} else None,
                    resolved_value=next(iter(distinct)) if status in {"single", "identical_duplicate"} else None,
                    status=status,
                    reason=None if status in {"single", "identical_duplicate"} else f"TOTAL_{status}",
                ),
                ["evidence_id", "scope", "expiry", "side", "total_role", "field_code", "rule_version"],
            )
            for observation in candidates:
                _once(
                    session,
                    CmeTotalResolutionMember,
                    dict(
                        evidence_id=evidence.id,
                        resolution_id=resolution.id,
                        observation_id=observation.id,
                        scope=scope,
                        expiry=expiry,
                        side=side,
                        total_role=total_role,
                        field_code=field,
                    ),
                    ["resolution_id", "observation_id"],
                )
            complete = (
                binding.status == "matched"
                and scope == evidence.scope
                and len(pairs) == binding.fact_count == evidence.parsed_rows == evidence.expected_rows
                and evidence.skipped_rows == 0
                and evidence.skip_reason is None
                and pdf_values[field] is not None
            )
            expected = resolution.resolved_value
            actual = pdf_values[field] if bounds is not None or complete else values[field]
            comparable = status in {"single", "identical_duplicate"} and complete and actual is not None
            diff = actual - expected if comparable else None
            checks.append(
                _once(
                    session,
                    CmeTotalCheck,
                    dict(
                        binding_id=binding.id,
                        evidence_id=evidence.id,
                        aggregate_id=aggregate.id,
                        resolution_id=resolution.id,
                        field_code=field,
                        scope=scope,
                        expiry=expiry,
                        side=side,
                        total_role=total_role,
                        expected=expected,
                        actual=actual,
                        diff=diff,
                        tolerance=0,
                        status=("pass" if diff == 0 else "fail") if comparable else "unknown",
                        reason=None if comparable else ("coverage_incomplete" if not complete else f"TOTAL_{status}"),
                    ),
                    ["aggregate_id", "field_code"],
                )
            )
    return checks
