"""CME source mutation coordination and exact selected-edition evidence.

Writers acquire the PostgreSQL transaction advisory lock before any cursor or
scope guard, then keep scope locks until the outer commit. Producer freeze and
publication share this coordinator before scope/head locks, avoiding cycles
with incremental multi-page writers. SQLite cannot prove the lock contract.
No helper creates schema, commits, fetches files, or reparses historical input.
"""
from __future__ import annotations

import json
from datetime import UTC, date

from sqlalchemy import inspect, select, text

from apps.data_layer.warehouse_etl import WarehouseError
from apps.parsers.cme.strike_filter import (
    EXTREME_STRIKE_REASON, edition_strike_filter, outside_strike_band,
)
from database.models.cme import CmeOptionRow, CmeParseRun, CmeRawFile
from database.models.cme_evidence import (
    CME_EVIDENCE_TABLES, FIELDS, CmeParseEvidence, CmeDetailFieldCoverage,
    CmeTotalObservation, CmeSelectedEvidenceBinding, CmeTotalCheck,
)
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_evidence import (
    lock_source_guard, selection_fingerprint, synchronize_source_guard,
    bind_selected_evidence, monthly_detail_values, reconcile_binding,
)
from database.queries.warehouse_cme import (
    WarehouseCmeReadError, _read_facts, _select_by_date_scope,
)


def lock_cme_source_writes(session):
    """Coarse coordinator: call before maintenance cursors and scope locks.

    Transaction locks survive savepoint release. Reacquisition is harmless;
    never cache ownership on Session, which can outlive its transaction.
    """
    with session.no_autoflush:
        connection = session.connection()
        if connection.dialect.name == "postgresql":
            session.execute(text("SELECT pg_advisory_xact_lock(153, 20261024)"))
        elif connection.dialect.name != "sqlite":
            raise WarehouseError("DWH_CME_LOCK_DIALECT_UNSUPPORTED")


def _check_evidence_schema(session):
    inspector = inspect(session.connection())
    if any(not inspector.has_table(table.name) for table in CME_EVIDENCE_TABLES):
        raise WarehouseError("DWH_CME_EVIDENCE_SCHEMA_MISSING")


def parse_run_notes(parse):
    try:
        notes = json.loads(parse.notes_json or "{}") if parse else {}
    except ValueError:
        return {}
    return notes if isinstance(notes, dict) else {}


def current_parse_evidence(session, raw_id, *, notes=None):
    """Mutable ODS parse receipt selects an immutable edition explicitly.

    A legacy receipt has no pointer. Never guess its edition from newest time.
    """
    if notes is None:
        parse = session.scalar(select(CmeParseRun).where(CmeParseRun.raw_file_id == raw_id))
        notes = parse_run_notes(parse)
    edition = notes.get("parse_evidence_edition")
    if not isinstance(edition, str):
        return None
    return session.scalar(select(CmeParseEvidence).where(
        CmeParseEvidence.source_raw_id == raw_id, CmeParseEvidence.edition_fingerprint == edition))


def lock_record_scopes(session, records):
    """Discover trustworthy union of new ODS/evidence and existing DWD scopes.

    The global coordinator makes incremental scope acquisition safe across
    bounded pages. A raw with no discoverable product/date is refused before
    any receipt is written, including empty/invalid reparses.
    """
    _check_evidence_schema(session)
    result = set()
    for record in records:
        raw_id = record["id"]
        scopes = set(session.execute(select(CmeOptionRow.product_code, CmeOptionRow.trade_date)
            .where(CmeOptionRow.raw_file_id == raw_id)).all())
        scopes.update(session.execute(select(CmeOptionFact.product_code, CmeOptionFact.trade_date)
            .where(CmeOptionFact.source_raw_id == raw_id)).all())
        scopes.update(session.execute(select(CmeParseEvidence.product_code, CmeParseEvidence.trade_date)
            .where(CmeParseEvidence.source_raw_id == raw_id)).all())
        if not scopes:
            raise WarehouseError("DWH_CME_SCOPE_UNKNOWN")
        for product, trade in scopes:
            try:
                trade = date.fromisoformat(trade) if isinstance(trade, str) else trade
                if not isinstance(product, str) or not product.strip() or not isinstance(trade, date):
                    raise ValueError()
            except ValueError:
                raise WarehouseError("DWH_CME_SCOPE_UNKNOWN") from None
            result.add((product, trade))
    for product, trade in sorted(result):
        lock_source_guard(session, product_code=product, trade_date=trade)
    return result


def _utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _latest_candidate(session, product, trade):
    """Include zero-fact receipts, which a fact-only selector cannot see.

    Ranking follows existing FINAL/report-date/retrieval precedence. Receipts
    with no trusted phase cannot become a qualified replacement.
    """
    raw_ids = set(session.scalars(select(CmeOptionFact.source_raw_id).where(
        CmeOptionFact.product_code == product, CmeOptionFact.trade_date == trade)))
    raw_ids.update(session.scalars(select(CmeOptionRow.raw_file_id).where(
        CmeOptionRow.product_code == product, CmeOptionRow.trade_date == trade.isoformat())))
    raw_ids.update(session.scalars(select(CmeParseEvidence.source_raw_id).where(
        CmeParseEvidence.product_code == product, CmeParseEvidence.trade_date == trade)))
    candidates = []
    for raw in session.scalars(select(CmeRawFile).where(CmeRawFile.id.in_(raw_ids)).order_by(CmeRawFile.id)):
        receipt = session.scalar(select(LoadBatch).where(LoadBatch.dataset == "cme-options",
            LoadBatch.source_cursor == raw.id).order_by(LoadBatch.id.desc()).limit(1))
        if receipt is None:
            continue
        evidence = current_parse_evidence(session, raw.id)
        parse = session.scalar(select(CmeParseRun).where(CmeParseRun.raw_file_id == raw.id))
        phase = evidence.phase if evidence else parse.status if parse else None
        if phase not in {"FINAL", "PRELIMINARY"}:
            return raw, receipt, evidence, "CME_PHASE_UNKNOWN"
        try:
            report = evidence.report_date if evidence else date.fromisoformat(raw.report_date)
        except (ValueError, TypeError):
            return raw, receipt, evidence, "CME_REPORT_DATE_UNKNOWN"
        candidates.append(((phase == "FINAL", report, _utc(raw.retrieved_at)), raw, receipt, evidence))
    if not candidates:
        return None, None, None, "CME_SELECTED_RECEIPT_MISSING"
    best = max(item[0] for item in candidates)
    winners = [item for item in candidates if item[0] == best]
    if len(winners) != 1:
        return None, None, None, "CME_BULLETIN_AMBIGUOUS"
    _, raw, receipt, evidence = winners[0]
    return raw, receipt, evidence, None


def _total_quality(session, evidence, facts):
    """Independent prebinding qualification; persisted checks reverify it.

    No parser reconciliation summary or zero fallback is consulted.
    """
    coverage = session.scalars(select(CmeDetailFieldCoverage).where(
        CmeDetailFieldCoverage.evidence_id == evidence.id)).all()
    totals = session.scalars(select(CmeTotalObservation).where(
        CmeTotalObservation.evidence_id == evidence.id, CmeTotalObservation.total_role == "monthly")).all()
    groups = {(f.expiry, f.option_type) for f in facts}
    groups.update((c.expiry,c.side) for c in coverage)
    groups.update((o.expiry,o.side) for o in totals)
    if (not facts or not groups or len(facts) != evidence.expected_rows
            or evidence.parsed_rows != evidence.expected_rows or evidence.skipped_rows or evidence.skip_reason):
        return "CME_TOTAL_UNKNOWN"
    if any(c.scope != evidence.scope for c in coverage) or any(o.scope != evidence.scope for o in totals):
        return "CME_TOTAL_UNKNOWN"
    reason = None
    bounds = edition_strike_filter(evidence.config_version)
    for expiry, side in groups:
        selected = [f for f in facts if (f.expiry,f.option_type) == (expiry,side)]
        cells = [c for c in coverage if (c.scope, c.expiry, c.side) == (evidence.scope, expiry, side)]
        detail_values = monthly_detail_values(selected, cells, bounds)
        for field in FIELDS:
            observations = [o for o in totals if (o.scope,o.expiry,o.side,o.field_code) == (evidence.scope,expiry,side,field)]
            values = {o.observed_value for o in observations if o.presence == "present"}
            if (detail_values[field] is None or len(values) != 1
                    or any(o.presence != "present" for o in observations)):
                reason = "CME_TOTAL_UNKNOWN"
                continue
            if detail_values[field] != next(iter(values)):
                # An unreadable field cannot mask a proven mismatch in another.
                return "CME_TOTAL_MISMATCH"
    return reason


def facts_for_evidence_edition(session, facts, evidence):
    """Keep the contracts this edition counted, not an older wider warehouse copy.

    Banded evidence stores out-of-band strikes only as excluded coverage so the
    monthly TOTAL still includes them. Legacy warehouse rows for those strikes
    are not a second selected copy. An outside row with no excluded coverage
    cell stays in the set and the count check fails closed.
    """
    if evidence is None or not facts:
        return facts
    bounds = edition_strike_filter(evidence.config_version)
    if not bounds or bounds[1] is None:
        return facts
    anchor, band = bounds
    outside = [fact for fact in facts if outside_strike_band(fact.strike, anchor, band)]
    if not outside:
        return facts
    covered = session.execute(select(
        CmeDetailFieldCoverage.expiry, CmeDetailFieldCoverage.strike, CmeDetailFieldCoverage.side,
    ).where(
        CmeDetailFieldCoverage.evidence_id == evidence.id,
        CmeDetailFieldCoverage.included.is_(False),
        CmeDetailFieldCoverage.skip_reason == EXTREME_STRIKE_REASON,
    ).distinct()).all()
    covered_keys = {(expiry, int(strike), side) for expiry, strike, side in covered}
    if any((fact.expiry, int(fact.strike), fact.option_type) not in covered_keys for fact in outside):
        return facts
    return [fact for fact in facts if not outside_strike_band(fact.strike, anchor, band)]


def refresh_cme_source_scopes(session, scopes):
    """Freeze current selector evidence and its typed observation in one transaction."""
    summaries = []
    for product, trade in sorted(scopes):
        raw, receipt, evidence, reason = _latest_candidate(session, product, trade)
        facts = []
        try:
            facts = _select_by_date_scope(_read_facts(session,product=product,trade_dates=[trade]),
                version_type=None,pit_query=False)
        except WarehouseCmeReadError as exc:
            reason = reason or str(exc)
        if facts and raw is not None and any(f.source_raw_id != raw.id for f in facts):
            reason = reason or "CME_SELECTED_EDITION_UNAVAILABLE"
        if not facts:
            reason = reason or "CME_SELECTED_FACTS_MISSING"
        if evidence is None:
            reason = reason or "CME_PARSE_EVIDENCE_MISSING"
        elif (evidence.product_code,evidence.trade_date) != (product,trade):
            reason = reason or "CME_SELECTED_EDITION_UNAVAILABLE"
        if evidence is not None and reason is None:
            facts = facts_for_evidence_edition(session, facts, evidence)
        locations = {}
        if reason is None:
            rows = session.scalars(select(CmeDetailFieldCoverage).where(
                CmeDetailFieldCoverage.evidence_id == evidence.id)).all()
            positions_by_contract = {}
            for c in rows:
                if c.included:
                    positions_by_contract.setdefault((c.expiry,c.strike,c.side),set()).add((c.source_page,c.row_locator))
            for fact in facts:
                positions = positions_by_contract.get((fact.expiry,fact.strike,fact.option_type),set())
                if len(positions) != 1:
                    reason = "CME_DETAIL_LOCATION_UNKNOWN"
                    break
                locations[fact.id] = next(iter(positions))
        # Raw observation visibility is narrower than warehouse selection but
        # deliberately independent from formal TOTAL/evidence qualification.
        # _select_by_date_scope already rejects partial, mixed and bad-phase
        # receipts.  A legacy coherent source may therefore remain observable
        # while research qualification stays blocked for missing evidence.
        observation_available = bool(
            facts
            and raw is not None
            and receipt is not None
            and all(f.source_raw_id == raw.id for f in facts)
            and reason in {None, "CME_PARSE_EVIDENCE_MISSING", "CME_DETAIL_LOCATION_UNKNOWN"}
        )
        bindable = reason is None
        if bindable:
            reason = _total_quality(session,evidence,facts)
        try:
            report = evidence.report_date if evidence else date.fromisoformat(raw.report_date) if raw else None
        except (ValueError,TypeError):
            report = None
        guard = synchronize_source_guard(session,product_code=product,trade_date=trade,facts=facts,
            receipt=receipt,evidence=evidence,qualification_status="blocked" if reason else "qualified",
            reason=reason,selected_report_date=report)
        binding = None
        if bindable:
            known_at = max([_utc(evidence.parse_available_at), _utc(receipt.as_of)] +
                [_utc(f.retrieved_at) for f in facts] + [_utc(f.as_of) for f in facts if f.as_of])
            binding = bind_selected_evidence(session,evidence_id=evidence.id,selected_receipt_id=receipt.id,
                expected_generation=guard.source_generation,expected_guard_fingerprint=guard.selected_fingerprint,
                fact_locations=locations,input_known_at=known_at,allow_blocked=True)
            checks = reconcile_binding(session,binding_id=binding.id)
            if reason is None and (not checks or any(c.status != "pass" for c in checks)):
                raise WarehouseError("DWH_CME_QUALIFICATION_INCONSISTENT")
        from apps.data_layer.cme_observation_projection import materialize_cme_observation
        observation = materialize_cme_observation(
            session,
            guard=guard,
            raw=raw,
            receipt=receipt,
            evidence=evidence,
            binding=binding,
            facts=facts,
            projection_available=observation_available,
            reason=reason,
        )
        summaries.append(dict(product_code=product,trade_date=trade.isoformat(),
            source_generation=guard.source_generation,source_fingerprint=guard.selected_fingerprint,
            status=guard.status,reason=reason,binding_id=binding.id if binding else None,
            observation_version_id=observation.id,
            observation_status=observation.projection_status))
    return summaries


def resolve_selected_evidence(session, rows):
    """Producer freeze: selected DWD rows -> stored exact binding/checks/reason.

    Call inside its short freeze transaction. Locks are held until caller ends
    that transaction. No business calculation, parse or file fallback occurs.
    """
    if not rows:
        return None, [], "CME_SELECTED_FACTS_MISSING"
    lock_cme_source_writes(session)
    scopes = {(r.product_code, date.fromisoformat(r.trade_date) if isinstance(r.trade_date,str) else r.trade_date) for r in rows}
    if len(scopes) != 1:
        return None, [], "CME_SELECTED_SCOPE_MIXED"
    product, trade = next(iter(scopes))
    guard = lock_source_guard(session,product_code=product,trade_date=trade)
    ids = [getattr(r,"warehouse_fact_id",getattr(r,"id",None)) for r in rows]
    facts = session.scalars(select(CmeOptionFact).where(CmeOptionFact.id.in_(ids))).all()
    if len(facts) != len(ids):
        return None, [], "CME_SELECTED_FACTS_MISSING"
    binding = session.scalar(select(CmeSelectedEvidenceBinding).where(
        CmeSelectedEvidenceBinding.selection_fingerprint == selection_fingerprint(facts),
        CmeSelectedEvidenceBinding.source_generation == guard.source_generation,
        CmeSelectedEvidenceBinding.evidence_id.in_(select(CmeParseEvidence.id).where(
            CmeParseEvidence.product_code == product,CmeParseEvidence.trade_date == trade)))
        .order_by(CmeSelectedEvidenceBinding.created_at.desc(),CmeSelectedEvidenceBinding.id.desc()).limit(1))
    if binding is None:
        return None, [], guard.reason or "CME_PARSE_EVIDENCE_MISSING"
    checks = list(session.scalars(select(CmeTotalCheck).where(CmeTotalCheck.binding_id == binding.id)))
    reason = guard.reason if guard.status == "blocked" else None
    if any(c.status == "fail" for c in checks) and reason in (None, "CME_TOTAL_UNKNOWN"):
        reason = "CME_TOTAL_MISMATCH"
    elif not checks or any(c.status == "unknown" for c in checks):
        reason = reason or "CME_TOTAL_UNKNOWN"
    return binding, checks, reason
