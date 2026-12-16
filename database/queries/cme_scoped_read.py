"""Whole-bulletin qualification followed by an SQL expiry projection.

No source/result writes, fallback files, schema creation or transaction endings
occur here. The caller owns the short freeze transaction and its locks. Thin
identity/grain columns cover the entire selected edition; financial columns
are hydrated only for the requested option months.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import UTC, date, datetime
import json
from types import SimpleNamespace

from sqlalchemy import case, func, select

from apps.data_layer.cme_evidence_ingestion import (
    _latest_candidate, facts_for_evidence_edition, lock_cme_source_writes,
)
from apps.features.options.selection import ExpirySelectionResult, select_nearest_two_expiries
from database.models.cme import CmeOptionRow, CmeParseRun, CmeRawFile
from database.models.cme_evidence import (
    FIELDS, CmeParseEvidence, CmeSelectedEvidenceBinding, CmeSelectedEvidenceFact, CmeSourceSelectionGuard,
    CmeDetailFieldCoverage, CmeTotalCheck, CmeTotalObservation,
)
from database.models.warehouse_sources import CmeOptionFact
from database.models.warehouse import LoadBatch
from database.queries.cme_evidence import selection_fingerprint, source_selection_fingerprint
from database.queries.warehouse_cme import (
    WarehouseCmeOptionRow, WarehouseCmeReadError, _dto, _FACT_READ_COLUMNS, _FactRead,
    _read_facts, _select_by_date_scope,
)


@dataclass(frozen=True)
class CmeScopedEdition:
    rows: list[WarehouseCmeOptionRow]
    selection: ExpirySelectionResult
    binding: CmeSelectedEvidenceBinding
    checks: list[CmeTotalCheck]
    guard: CmeSourceSelectionGuard
    input_known_at: datetime
    requested_expiries: tuple[str, ...]
    missing_expiries: tuple[str, ...]
    quality_status: str
    reason: str | None

    @property
    def binding_id(self) -> str:
        return self.binding.id

    @property
    def full_selection_fingerprint(self) -> str:
        return self.binding.selection_fingerprint


def _fail(code="DWD_CME_QUALITY_BLOCKED"):
    raise WarehouseCmeReadError(code)


def _utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _current_evidence_fresh(session, raw_id):
    # The ODS pointer is mutable. A caller may reuse a Session whose ORM parse
    # object predates an independently committed reparse; read scalar metadata.
    notes = session.scalar(select(CmeParseRun.notes_json).where(CmeParseRun.raw_file_id == raw_id))
    try:
        pointer = json.loads(notes or "{}").get("parse_evidence_edition")
    except (ValueError, AttributeError):
        return None
    if not isinstance(pointer, str):
        return None
    return session.scalar(select(CmeParseEvidence).where(CmeParseEvidence.source_raw_id == raw_id,
        CmeParseEvidence.edition_fingerprint == pointer))


def _assert_no_unapplied_replacement(session, product, trade, raw, evidence):
    """ODS-only newer/empty FINAL must not disappear in a DWD-only selector.

    This reads source metadata and immutable parse identities, never ODS option
    payloads. Historical parse editions whose pointer has moved are not ranked
    as current candidates. Existing FINAL-over-PRELIM precedence is retained.
    """
    editions = list(session.scalars(select(CmeParseEvidence).where(
        CmeParseEvidence.product_code == product, CmeParseEvidence.trade_date == trade)))
    by_raw = {}
    for edition in editions:
        by_raw.setdefault(edition.source_raw_id, {})[edition.edition_fingerprint] = edition
    raw_ids = select(CmeParseEvidence.source_raw_id).where(
        CmeParseEvidence.product_code == product, CmeParseEvidence.trade_date == trade).union(
            select(CmeOptionRow.raw_file_id).where(CmeOptionRow.product_code == product,
                                                 CmeOptionRow.trade_date == trade.isoformat()))
    selected_rank = (evidence.phase == "FINAL", evidence.report_date, _utc(raw.retrieved_at))
    candidates = session.execute(select(CmeRawFile.id, CmeRawFile.report_date, CmeRawFile.retrieved_at,
        CmeParseRun.notes_json, CmeParseRun.status).outerjoin(
            CmeParseRun, CmeParseRun.raw_file_id == CmeRawFile.id).where(CmeRawFile.id.in_(raw_ids)))
    for raw_id, report, retrieved, notes, status in candidates:
        if raw_id == raw.id:
            continue  # selected pointer/edition is independently verified below
        try:
            pointer = json.loads(notes or "{}").get("parse_evidence_edition")
        except (ValueError, AttributeError):
            pointer = None
        current = by_raw.get(raw_id, {}).get(pointer) if isinstance(pointer, str) else None
        phase = current.phase if current else status
        if phase not in {"FINAL", "PRELIMINARY"}:
            _fail()
        try:
            report_date = current.report_date if current else date.fromisoformat(report)
        except (ValueError, TypeError):
            _fail()
        if (phase == "FINAL", report_date, _utc(retrieved)) >= selected_rank:
            _fail()


def read_cme_scoped_edition(session, *, product, trade_date, expiries=None, audit_unqualified=False):
    """Pin the full qualified edition, then read nearest-two (or fixed S).

    ``audit_unqualified`` permits only complete bound editions blocked by
    monthly TOTAL fail/unknown. It grants no availability/publication status.
    Missing historical months are reported, never substituted. An empty
    intersection raises DWD_CME_FACTS_MISSING.
    """
    trade = date.fromisoformat(trade_date) if isinstance(trade_date, str) else trade_date
    if not isinstance(trade, date) or isinstance(trade, datetime) or not product:
        raise ValueError("product and trade_date are required")
    # Validate a supplied fixed window even if this source has no facts.
    select_nearest_two_expiries([], trade_date=trade.isoformat(), expiries=expiries)
    with session.no_autoflush:
        lock_cme_source_writes(session)
        guard = session.scalar(select(CmeSourceSelectionGuard).where(
            CmeSourceSelectionGuard.product_code == product,
            CmeSourceSelectionGuard.trade_date == trade,
        ).with_for_update().execution_options(populate_existing=True))
        if guard is None:
            _fail("DWD_CME_EVIDENCE_MISSING")
        audit = (audit_unqualified and guard.status == "blocked"
                 and guard.reason in {"CME_TOTAL_UNKNOWN", "CME_TOTAL_MISMATCH"})
        if (guard.status not in {"pending", "ready"} and not audit) or (not audit and guard.reason):
            _fail()

        # Existing whole-edition precedence/qualification is deliberately used
        # before any expiry filter. A bad far-month fact remains visible here.
        selected = _select_by_date_scope(_read_facts(session, product=product,
            trade_dates=[trade], selection_only=True), version_type=None, pit_query=False)
        facts = [SimpleNamespace(**{field.name: getattr(f, field.name) for field in fields(f)},
                                 product_code=product) for f in selected]
        raw, receipt, evidence, candidate_error = _latest_candidate(session, product, trade)
        if candidate_error or raw is None or receipt is None or evidence is None:
            _fail("DWD_CME_EVIDENCE_MISSING")
        facts = facts_for_evidence_edition(session, facts, evidence)
        receipt = session.scalar(select(LoadBatch).where(LoadBatch.id == receipt.id)
                                 .execution_options(populate_existing=True))
        _assert_no_unapplied_replacement(session, product, trade, raw, evidence)
        if (guard.selected_receipt_id != receipt.id or guard.selected_report_date != evidence.report_date
                or receipt.status != "loaded" or receipt.error_code is not None
                or int(receipt.rejected or 0) or receipt.processed != len(facts)
                or receipt.source_cursor != evidence.source_raw_id
                or receipt.source_sha256 != evidence.raw_sha256 or receipt.quality_status != evidence.phase
                or evidence.product_code != product or evidence.trade_date != trade
                or evidence.expected_rows != len(facts) or evidence.parsed_rows != len(facts)
                or evidence.skipped_rows or evidence.skip_reason):
            _fail()
        for fact in facts:
            if (fact.source_raw_id, fact.raw_sha256, fact.report_date, fact.version_type) != (
                    evidence.source_raw_id, evidence.raw_sha256, evidence.report_date, evidence.phase):
                _fail()
        # The mutable ODS pointer may have moved before a new DWD apply. Never
        # pair the newly parsed edition with old selected facts or old binding.
        current = _current_evidence_fresh(session, raw.id)
        if current is None or current.id != evidence.id:
            _fail()
        fingerprint = selection_fingerprint(facts)
        semantic = source_selection_fingerprint(facts, receipt, evidence,
            qualification_status="blocked" if audit else "qualified", reason=guard.reason,
            selected_report_date=guard.selected_report_date)
        if semantic != guard.selected_fingerprint:
            _fail()
        binding = session.scalar(select(CmeSelectedEvidenceBinding).where(
            CmeSelectedEvidenceBinding.evidence_id == evidence.id,
            CmeSelectedEvidenceBinding.selected_receipt_id == receipt.id,
            CmeSelectedEvidenceBinding.selection_fingerprint == fingerprint,
            CmeSelectedEvidenceBinding.source_generation == guard.source_generation,
        ).execution_options(populate_existing=True))
        if binding is None:
            _fail("DWD_CME_EVIDENCE_MISSING")
        if binding.status != "matched" or binding.reason or binding.fact_count != len(facts):
            _fail()
        # Verify exact full membership and original fact-batch lineage without
        # hydrating financial payloads for the unselected months.
        edges = session.execute(select(
            CmeSelectedEvidenceFact.warehouse_fact_id, CmeSelectedEvidenceFact.batch_id,
            CmeSelectedEvidenceFact.source_record_id, CmeSelectedEvidenceFact.version_sha256,
            CmeOptionFact.batch_id,
        ).join(CmeOptionFact, CmeOptionFact.id == CmeSelectedEvidenceFact.warehouse_fact_id)
          .where(CmeSelectedEvidenceFact.binding_id == binding.id)).all()
        expected = {(f.id, f.source_record_id, f.version_sha256) for f in facts}
        if (len(edges) != len(facts) or {(e[0], e[2], e[3]) for e in edges} != expected
                or any(e[1] != e[4] for e in edges)):
            _fail()
        checks = list(session.scalars(select(CmeTotalCheck).where(CmeTotalCheck.binding_id == binding.id)
                                      .execution_options(populate_existing=True)))
        groups = {(evidence.scope, f.expiry, f.option_type) for f in facts}
        # Reconciliation also checks PDF groups with a TOTAL or a detail
        # coverage record but no selected strike. Keep those checks in audit.
        observations = select(CmeTotalObservation.scope, CmeTotalObservation.expiry,
                              CmeTotalObservation.side).where(
            CmeTotalObservation.evidence_id == evidence.id, CmeTotalObservation.total_role == "monthly")
        coverage = select(CmeDetailFieldCoverage.scope, CmeDetailFieldCoverage.expiry,
                          CmeDetailFieldCoverage.side).where(CmeDetailFieldCoverage.evidence_id == evidence.id)
        groups.update(session.execute(observations.union(coverage)).all())
        expected_checks = {(*group, "monthly", field) for group in groups for field in FIELDS}
        if (len(checks) != len(expected_checks)
                or {(c.scope, c.expiry, c.side, c.total_role, c.field_code) for c in checks} != expected_checks
                or any(c.evidence_id != evidence.id for c in checks)):
            _fail()
        quality = "unknown" if any(c.status == "unknown" for c in checks) else (
            "fail" if any(c.status == "fail" for c in checks) else "pass")
        reason = {"unknown": "CME_TOTAL_UNKNOWN", "fail": "CME_TOTAL_MISMATCH", "pass": None}[quality]
        if reason != guard.reason or (quality != "pass" and not audit):
            _fail()
        known = _utc(binding.input_known_at)
        source_times = [_utc(evidence.parse_available_at)] + [_utc(f.retrieved_at) for f in facts]
        source_times += [_utc(f.as_of) for f in facts if f.as_of]
        if receipt.as_of:
            source_times.append(_utc(receipt.as_of))
        if max(source_times) > known:
            _fail()

        pinned = CmeSelectedEvidenceFact.binding_id == binding.id
        # Only aggregate OI/count crosses the complete expiry universe. No
        # unrelated-month full financial DTO/ORM objects are materialized.
        summaries = session.execute(select(CmeOptionFact.expiry,
            func.sum(case((CmeOptionFact.open_interest > 0, CmeOptionFact.open_interest), else_=0)),
            func.count(),
        ).join(CmeSelectedEvidenceFact,
               CmeSelectedEvidenceFact.warehouse_fact_id == CmeOptionFact.id)
          .where(pinned).group_by(CmeOptionFact.expiry)).all()
        selection = select_nearest_two_expiries([
            dict(expiry=e, open_interest=oi, row_count=count) for e, oi, count in summaries
        ], trade_date=trade.isoformat(), expiries=expiries)
        if not selection.selected_expiries:
            _fail("DWD_CME_FACTS_MISSING")
        projection = session.execute(select(*_FACT_READ_COLUMNS).join(CmeSelectedEvidenceFact,
            CmeSelectedEvidenceFact.warehouse_fact_id == CmeOptionFact.id).where(
                pinned, CmeOptionFact.expiry.in_(selection.selected_expiries))
            .order_by(CmeOptionFact.expiry, CmeOptionFact.strike, CmeOptionFact.option_type)).all()
        rows = [_dto(_FactRead(*row)) for row in projection]
        if len(rows) != selection.selected_row_count:
            _fail()
        requested = tuple(sorted(str(e).strip().upper() for e in expiries)) if expiries is not None else tuple(
            selection.selected_expiries)
        return CmeScopedEdition(rows=rows, selection=selection, binding=binding, checks=checks,
            guard=guard, input_known_at=known, requested_expiries=requested,
            missing_expiries=tuple(e for e in requested if e not in selection.selected_expiries),
            quality_status=quality, reason=reason)


__all__ = ["CmeScopedEdition", "read_cme_scoped_edition"]
