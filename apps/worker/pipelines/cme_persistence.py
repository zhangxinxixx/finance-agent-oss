"""CME producer persistence and independent, retryable exports.

Only the worker calls these writers. Existing API/Gold readers are deliberately
unchanged until their separate database-only migration is accepted.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.analysis.options.decision import build_options_decision
from apps.analysis.options.expiry_comparison import (
    EXPIRY_COMPARISON_POLICY, build_expiry_comparison, previous_cme_trade_date,
)
from apps.analysis.options.report import render_options_report_markdown
from apps.analysis.options.visual_report import build_options_visual_report_vm
from apps.data_layer.cme_evidence_ingestion import lock_cme_source_writes
from apps.features.options.pnt import PNT_ACTIVITY_METHOD
from apps.output.artifacts import artifact_run_dir
from apps.renderer.html.options_visual import render_options_visual_html
from database.models.cme_evidence import CmeParseEvidence, CmeSelectedEvidenceBinding
from database.models.cme_results import CmeResultVersion, CmeResultInput
from database.models.warehouse_sources import CmeOptionFact
from database.models.cme_publication import CmeAnalysisAttempt, CmeExportJob, CmePublicationEvent
from database.queries.report import get_report_artifacts
from database.queries.cme_evidence import _hash
from database.queries.cme_publication import (
    HeadKey, SourceExpectation, begin_attempt, claim_export,
    confirm_publication_visibility, enqueue_export, finish_attempt, finish_export,
    freeze_head_expectations, head_key_for_result, publish_page, publish_structure,
    transition_publication, read_publication, read_publications,
)
from database.queries.cme_results import (
    NEAREST_TWO_STRUCTURE_ALGORITHM, NEAREST_TWO_DECISION_ALGORITHM, decision_input_ownership_available,
    result_expiry_scope,
)
from database.queries.report import upsert_report_artifact, upsert_report_item
from database.queries.warehouse_cme import (
    WarehouseCmeReadError, get_cme_option_rows,
)
from database.queries.cme_scoped_read import read_cme_scoped_edition

POLICY = "cme-selected.v1"
TEMPLATE = "cme-export.v3"


@dataclass
class FrozenCmeInputs:
    product: str
    trade_date: str
    current_rows: list
    history_rows: dict[str, list]
    binding_ids: dict[str, str]
    sources: dict[str, SourceExpectation]
    head_expectations: dict
    input_known_at: datetime
    quality_status: str
    attempt_id: str
    reasons: list[str] = field(default_factory=list)
    previous_structure_result_id: str | None = None
    reference_rows: list = field(default_factory=list)
    selected_expiries: tuple[str, ...] = ()
    expiry_selection: object | None = None
    comparison_trade_date: str | None = None
    comparison_structure_result_id: str | None = None
    comparison_rows: list = field(default_factory=list)


@dataclass(frozen=True)
class CmeScopeHint:
    product_code: str
    trade_date: date


def get_cme_scope_hint(db, *, product, report_date):
    """Identify the requested bulletin's scope without hydrating its contracts.

    Include zero-fact parse evidence, so an invalid new edition cannot disappear
    from discovery. The locked reader proves the actual selected edition next.
    """
    report = date.fromisoformat(report_date) if isinstance(report_date, str) else report_date
    facts = select(CmeOptionFact.product_code, CmeOptionFact.trade_date).where(
        CmeOptionFact.product_code == product, CmeOptionFact.report_date == report)
    evidence = select(CmeParseEvidence.product_code, CmeParseEvidence.trade_date).where(
        CmeParseEvidence.product_code == product, CmeParseEvidence.report_date == report)
    candidates = db.execute(facts.union(evidence)).all()
    if len(candidates) > 1:
        raise WarehouseCmeReadError("DWD_CME_SCOPE_AMBIGUOUS")
    return [CmeScopeHint(*candidate) for candidate in candidates]


def _keys(product, trade_date):
    base = dict(namespace="cme", asset="XAUUSD", domain="options", product_code=product,
                business_date=date.fromisoformat(trade_date), selector_policy=POLICY)
    structure = HeadKey(**base, result_kind="cme_options_structure", variant_key="NONE", audience="page")
    gold = HeadKey(**base, result_kind="cme_options_structure", variant_key="NONE", audience="gold_input")
    return [structure, gold, *[HeadKey(**base, result_kind="cme_options_decision",
            variant_key=f"lookback:{n}:report_only", audience="page") for n in range(1, 21)]]


def freeze_cme_inputs(db: Session, rows: list, *, run_id: str | None) -> FrozenCmeInputs:
    """Freeze the nearest two expiry months, preserving whole-edition authority."""
    product, trade_date = rows[0].product_code, str(rows[0].trade_date)
    lock_cme_source_writes(db)
    current = read_cme_scoped_edition(db, product=product, trade_date=trade_date, audit_unqualified=True)
    rows = current.rows
    selected_expiries = tuple(current.selection.selected_expiries)
    references = []
    reasons = []
    if {row.version_type for row in rows} == {"FINAL"}:
        try:
            # PRELIM is an audit comparison, never a replacement for the pinned
            # FINAL. Its legacy reader still qualifies its complete bulletin.
            references = get_cme_option_rows(db, product=product, report_date=str(rows[0].report_date),
                version_type="PRELIMINARY", expiries=set(selected_expiries))
        except WarehouseCmeReadError as exc:
            # Only comparison-source failures are optional. Schema/argument
            # errors and SQL/technical exceptions must still fail the run.
            if str(exc) not in {
                "DWD_CME_FACTS_MISSING", "DWD_CME_QUALITY_BLOCKED",
                "DWD_CME_SOURCE_TIME_MISSING", "DWD_CME_BULLETIN_AMBIGUOUS",
                "DWD_CME_REVISION_AMBIGUOUS",
            }:
                raise
            reasons.append(f"prelim_comparison_unavailable:{exc}")
    editions = {trade_date: current}
    anchor = date.fromisoformat(trade_date)
    # Default history is bounded in SQL to 30 calendar dates, even when fewer
    # than twenty trading observations exist. Explicit report date anchors it.
    candidates = list(db.scalars(select(CmeOptionFact.trade_date).where(
        CmeOptionFact.product_code == product,
        CmeOptionFact.trade_date >= anchor - timedelta(days=29),
        CmeOptionFact.trade_date < anchor,
    ).distinct().order_by(CmeOptionFact.trade_date.desc()).limit(19)))
    adjacent_day = previous_cme_trade_date(trade_date)
    adjacent_edition = None
    for candidate in candidates:
        day = candidate.isoformat()
        try:
            edition = read_cme_scoped_edition(db, product=product, trade_date=day, expiries=selected_expiries)
            if day == adjacent_day and edition.quality_status == "pass":
                adjacent_edition = edition
            if edition.missing_expiries:
                reasons.append(f"history_excluded:{day}:selected_expiry_missing")
                continue
            editions[day] = edition
        except WarehouseCmeReadError as exc:
            reasons.append(f"history_unavailable:{day}:{exc}")
    bindings, sources, accepted = {}, {}, {}
    known = [row.retrieved_at for row in references]
    known.extend(row.as_of for row in references if getattr(row, "as_of", None))
    quality = current.quality_status
    for day, edition in sorted(editions.items()):
        selected, binding, guard = edition.rows, edition.binding, edition.guard
        source_quality, reason = edition.quality_status, edition.reason
        if day != trade_date and source_quality != "pass":
            reasons.append(f"history_excluded:{day}:{reason or source_quality}")
            continue
        if guard is None or not guard.selected_fingerprint:
            raise RuntimeError("CME_SOURCE_GUARD_MISSING")
        accepted[day] = selected
        sources[day] = SourceExpectation(product, date.fromisoformat(day),
                                        guard.source_generation, guard.selected_fingerprint)
        if binding:
            bindings[day] = binding.id
            known.append(binding.input_known_at)
        known.append(edition.input_known_at)
        known.extend(r.retrieved_at for r in selected)
        known.extend(r.as_of for r in selected if getattr(r, "as_of", None))
        if day == trade_date:
            quality = source_quality
            if source_quality != "pass":
                reasons.append(reason or f"CME_TOTAL_{source_quality.upper()}")
    keys = _keys(product, trade_date)
    expectations = freeze_head_expectations(db, keys)
    frozen = FrozenCmeInputs(product, trade_date, rows, accepted, bindings, sources,
                            expectations, max(known), quality, "", reasons)
    frozen.reference_rows = references
    frozen.selected_expiries = selected_expiries
    frozen.expiry_selection = current.selection
    frozen.comparison_trade_date = adjacent_day
    if adjacent_edition is not None:
        _freeze_adjacent_structure(db, frozen, adjacent_edition)
    frozen_hash = _hash({"algorithm_version": NEAREST_TWO_STRUCTURE_ALGORITHM,
                         "pnt_activity_method": PNT_ACTIVITY_METHOD,
                         "selected_expiries": selected_expiries,
                         "sources": {day: source.fingerprint for day, source in sources.items()},
                         "previous_structure_result_id": frozen.previous_structure_result_id,
                         "comparison_trade_date": frozen.comparison_trade_date,
                         "comparison_structure_result_id": frozen.comparison_structure_result_id,
                         "reference_versions": sorted((row.warehouse_fact_id, row.version_sha256) for row in references)})
    attempt_key = f"{run_id or uuid4()}:{product}:{trade_date}:nearest-two.v1:{EXPIRY_COMPARISON_POLICY}:{PNT_ACTIVITY_METHOD}"
    attempt = begin_attempt(db, key=keys[0], producer="cme-options-worker", request_key=attempt_key, run_id=run_id,
                            input_set_hash=frozen_hash, source_fingerprint=sources[trade_date].fingerprint)
    frozen.attempt_id = attempt.id
    db.commit()
    return frozen


def _freeze_adjacent_structure(db, frozen, edition):
    day = frozen.comparison_trade_date
    day_key = date.fromisoformat(day)
    # The page ledger identifies the qualified revision for this exact date.
    # Matching the frozen guard, binding and shared fact IDs bars an old FINAL
    # or PRELIM structure from being substituted after source correction.
    view = read_publication(db, key=_keys(frozen.product, day)[0])
    if view.result_id is None:
        return
    prior = db.get(CmeResultVersion, view.result_id)
    if prior.algorithm_version != NEAREST_TWO_STRUCTURE_ALGORITHM or prior.quality_status != "pass":
        return
    prior_scope = result_expiry_scope(db, prior)
    common = set(prior_scope) & set(frozen.selected_expiries)
    expected_ids = {row.warehouse_fact_id for row in edition.rows if row.expiry in common}
    if not expected_ids or not common.issubset(edition.selection.selected_expiries):
        return
    inputs = CmeResultInput
    refs = db.execute(select(inputs.warehouse_fact_id, inputs.binding_id, inputs.guard_fingerprint,
        inputs.source_generation, CmeOptionFact.expiry).join(
            CmeOptionFact, CmeOptionFact.id == inputs.warehouse_fact_id,
        ).where(inputs.result_id == prior.id, inputs.role == "current")).all()
    guard, binding = edition.guard, edition.binding
    if ({ref.warehouse_fact_id for ref in refs if ref.expiry in common} != expected_ids or any(
            (ref.binding_id, ref.guard_fingerprint, ref.source_generation)
            != (binding.id, guard.selected_fingerprint, guard.source_generation) for ref in refs)):
        return
    frozen.comparison_structure_result_id = prior.id
    frozen.comparison_rows = edition.rows
    frozen.binding_ids[day] = binding.id
    frozen.sources[day] = SourceExpectation(
        frozen.product, day_key, guard.source_generation, guard.selected_fingerprint)
    frozen.input_known_at = max(frozen.input_known_at, prior.input_known_at)
    if prior_scope == frozen.selected_expiries:
        frozen.previous_structure_result_id = prior.id


def _source_subset(frozen, days):
    return [frozen.sources[day] for day in sorted(set(days))]


def _current_audiences(db, record, decision_ids):
    """A page is the whole paired bundle, including every decision gate."""
    with db.no_autoflush:
        variants = list(db.scalars(select(CmeResultVersion).where(CmeResultVersion.id.in_(decision_ids))))
    page_key = head_key_for_result(record)
    gold_key = head_key_for_result(record, audience="gold_input")
    views = read_publications(db, keys=[page_key, gold_key, *[head_key_for_result(v) for v in variants]])
    page = (views[page_key].result_id == record.id and len(decision_ids) == len(variants) == 20
            and {v.lookback_days for v in variants} == set(range(1, 21)))
    if page:
        page = all(v.structure_result_id == record.id and views[head_key_for_result(v)].result_id == v.id
                   for v in variants)
    gold = views[gold_key].result_id == record.id
    return bool(page), gold


def _barriers(expectations):
    # Automatic correction can clear a source-quality block, never a revocation.
    return {key: expected.barrier_event_id for key, expected in expectations.items()
            if getattr(expected, "barrier_event_id", None)
            and getattr(expected, "barrier_action", None) == "block"
            and (getattr(expected, "barrier_reason", None) or "").startswith("CME_SOURCE_QUALITY:")}


def _serving_exposure_totals(result):
    import math

    totals = {}
    for expiry in result.expiries:
        rows = [row for row in result.exposures if row.expiry == expiry]
        qualified = bool(rows) and all(
            row.method == "black76" and row.iv is not None and math.isfinite(row.iv)
            and math.isfinite(row.vega_exposure_1vol) and math.isfinite(row.theta_exposure_day)
            for row in rows
        )
        totals[expiry] = dict(
            total_vega=math.fsum(row.vega_exposure_1vol for row in rows) if qualified else None,
            total_theta=math.fsum(row.theta_exposure_day for row in rows) if qualified else None,
        )
    return totals


def _serving_open_interest_qualification(db, structure, expiries):
    from database.models.cme_evidence import CmeTotalCheck
    from database.models.cme_results import CmeResultCheckRef

    current_bindings = select(CmeResultInput.binding_id).where(
        CmeResultInput.result_id == structure.id, CmeResultInput.role == "current",
        CmeResultInput.trade_date == structure.trade_date,
    )
    # One query for both sides and every selected month. Historical bindings
    # and far-month checks never qualify this analysis-range projection.
    checks = db.execute(select(CmeTotalCheck.expiry, CmeTotalCheck.side, CmeTotalCheck.status).join(
        CmeResultCheckRef, CmeResultCheckRef.total_check_id == CmeTotalCheck.id,
    ).where(CmeResultCheckRef.result_id == structure.id,
        CmeTotalCheck.binding_id.in_(current_bindings), CmeTotalCheck.expiry.in_(expiries),
        CmeTotalCheck.field_code == "open_interest", CmeTotalCheck.total_role == "monthly",
    )).all()
    expected = set(expiries)
    return {side: bool(expected) and len(rows := [row for row in checks if row.side == side]) == len(expected)
            and {row.expiry for row in rows} == expected and all(row.status == "pass" for row in rows)
            for side in ("CALL", "PUT")}


def generate_cme_serving_documents(
    db, *, structure_result_id, decision_result_ids, snapshot=None, structure_object=None, expiry_comparison=None,
):
    """Prepare derived HTTP bodies in the producer transaction, never on GET.

    Typed objects supply every business value. The complete exposure collection
    supplies expiry totals, independently of the top-ten presentation lists.
    Successful historical attempts may backfill missing documents explicitly.
    Optional structure_object and snapshot must be restored from this persisted
    result, not the original computation, so Numeric precision stays canonical.
    """
    from apps.analysis.options.persistence import (
        get_decision_result, get_structure_object, structure_object_to_snapshot,
    )
    from database.models.cme_serving import CmeServingDocument
    from database.queries.cme_document_identity import identity_matches
    from database.queries.cme_serving import CmeServingConflict, document_template, get_serving_document, put_serving_document

    ids = [structure_result_id, *decision_result_ids]
    records = {record.id: record for record in db.scalars(select(CmeResultVersion).where(CmeResultVersion.id.in_(ids)))}
    structure = records.get(structure_result_id)
    if (len(set(ids)) != len(ids) or len(records) != len(ids) or structure is None
            or structure.result_kind != "cme_options_structure" or any(
                records[identity].result_kind != "cme_options_decision"
                or records[identity].structure_result_id != structure_result_id for identity in decision_result_ids)):
        raise CmeServingConflict("serving documents require the actual paired typed structure and decisions")
    existing = {(identity, kind) for identity, kind, version in db.execute(
        select(CmeServingDocument.result_id, CmeServingDocument.kind, CmeServingDocument.template_version)
        .where(CmeServingDocument.result_id.in_(ids))) if version == document_template(kind)}
    structure_kinds = {"snapshot", "markdown", "visual_json", "html"}
    missing = {kind for kind in structure_kinds if (structure_result_id, kind) not in existing}

    def encode(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

    def write_document(identity, kind, content):
        if not identity_matches(content, kind=kind, result=records[identity], structure=structure):
            raise CmeServingConflict("CME serving document identity mismatch")
        put_serving_document(db, result_id=identity, kind=kind,
                             body_text=encode(content) if kind in {"snapshot", "decision", "visual_json"} else content)

    prepared_snapshot = None
    if missing:
        result = structure_object if structure_object is not None else get_structure_object(db, structure_result_id)
        if "snapshot" in missing:
            snapshot = snapshot if snapshot is not None else structure_object_to_snapshot(db, structure_result_id, result)
            # Do not mutate the snapshot used by decision computation or any
            # typed result body/hash. These totals belong only to this template.
            snapshot = dict(snapshot)
            snapshot["snapshot_id"] = structure_result_id
            exposure = {expiry: dict(value) for expiry, value in snapshot.get("exposure", {}).items()}
            for expiry, totals in _serving_exposure_totals(result).items():
                exposure.setdefault(expiry, {}).update(totals)
            snapshot["exposure"] = exposure
            from apps.analysis.options.ui_projection import build_cme_ui_projection
            snapshot["presentation"] = build_cme_ui_projection(snapshot, normalized_rows=result.normalized_rows,
                open_interest_qualified=_serving_open_interest_qualification(db, structure, result.expiries))
            prepared_snapshot = snapshot
            write_document(structure_result_id, "snapshot", snapshot)
        if "markdown" in missing:
            write_document(structure_result_id, "markdown", render_options_report_markdown(result))
        if missing & {"visual_json", "html"}:
            visual = build_options_visual_report_vm(result)
            if "visual_json" in missing:
                visual_body = {**visual.to_dict(), "snapshot_id": structure_result_id}
                write_document(structure_result_id, "visual_json", visual_body)
            if "html" in missing:
                write_document(structure_result_id, "html", render_options_visual_html(visual))
    for identity in decision_result_ids:
        if (identity, "decision") not in existing:
            from apps.analysis.options.ui_projection import build_cme_overview_projection
            if prepared_snapshot is None:
                stored = get_serving_document(db, result_id=structure_result_id, kind="snapshot")
                if stored is None:
                    raise CmeServingConflict("CME snapshot projection required before decision projection")
                prepared_snapshot = json.loads(stored.body_text)
                if not identity_matches(prepared_snapshot, kind="snapshot", result=structure, structure=structure):
                    raise CmeServingConflict("CME serving document identity mismatch")
            decision = get_decision_result(db, identity)
            if expiry_comparison is not None:
                decision["expiry_comparison"] = expiry_comparison
            decision.setdefault("meta", {}).update(input_snapshot_ids=[structure_result_id],
                                                    structure_result_id=structure_result_id, result_id=identity)
            decision["presentation"] = {"version": "cme-presentation.v2", "overview": build_cme_overview_projection(
                prepared_snapshot, presentation=prepared_snapshot["presentation"], decision=decision)}
            write_document(identity, "decision", decision)


def _serving_body(db, result_id, kind):
    from database.queries.cme_serving import get_serving_document
    document = get_serving_document(db, result_id=result_id, kind=kind)
    if document is None:
        raise RuntimeError("CME_SERVING_DOCUMENT_NOT_READY")
    return document.body_text


def persist_cme_analysis(db: Session, result, frozen: FrozenCmeInputs):
    """Write structure, every supported decision, evidence and heads atomically."""
    from apps.analysis.options.persistence import (
        get_structure_object, structure_object_to_snapshot,
        persist_decision_result, persist_structure_result, prepare_cme_inputs,
    )
    attempt = db.get(CmeAnalysisAttempt, frozen.attempt_id)
    if attempt.status == "succeeded":
        structure = db.get(CmeResultVersion, attempt.result_id)
        events = list(db.scalars(select(CmePublicationEvent).where(
            CmePublicationEvent.request_key.in_([f"{attempt.id}:page", f"{attempt.id}:gold", f"{attempt.id}:quality"]))))
        decision_ids = sorted({e.result_id for e in events if e.result_id != structure.id})
        generate_cme_serving_documents(db, structure_result_id=structure.id, decision_result_ids=decision_ids)
        job = db.scalar(select(CmeExportJob).where(CmeExportJob.result_id == structure.id,
            CmeExportJob.format == "cme_bundle", CmeExportJob.template_version == TEMPLATE))
        page_available, gold_available = _current_audiences(db, structure, decision_ids)
        page_status = "published" if page_available else "held"
        gold_status = "published" if gold_available else "held"
        if structure.quality_status != "pass":
            page_status = gold_status = "blocked"
        if job is None and page_status == gold_status == "published":
            job = enqueue_export(db, result_id=structure.id, format="cme_bundle", template_version=TEMPLATE)
        info = dict(result_id=structure.id, decision_result_ids=decision_ids, quality_status=structure.quality_status,
                    publication_status=page_status, page_publication_status=page_status, gold_publication_status=gold_status,
                    reasons=[], export_job_id=job.id if job and page_status == gold_status == "published" else None,
                    event_ids=[e.id for e in events], visibility_errors=[], replayed=True)
        db.commit()
        _confirm_events(db.get_bind(), info)
        return info
    if attempt.status != "running":
        raise RuntimeError("CME_ATTEMPT_ALREADY_TERMINAL")
    bindings = {day: db.get(CmeSelectedEvidenceBinding, identity) for day, identity in frozen.binding_ids.items()}
    # Persist comparison evidence even when the prior bulletin lacks a month
    # required by the fixed-window OI and calibration history.
    comparison_history = ({frozen.comparison_trade_date: frozen.comparison_rows}
                          if frozen.comparison_structure_result_id else {})
    prepared = prepare_cme_inputs(db, current_rows=frozen.current_rows,
        history_rows={**frozen.history_rows, **comparison_history},
        reference_rows=frozen.reference_rows, source_bindings=bindings,
        selected_expiries=frozen.selected_expiries or None)
    days = sorted(frozen.history_rows, reverse=True)
    structure_history = {day: frozen.history_rows[day] for day in days[:6]}
    structure_bindings = {day: bindings[day] for day in structure_history if day in bindings}
    quality = frozen.quality_status
    reasons = list(frozen.reasons)
    valid_iv = [e for e in result.exposures if getattr(e, "iv", None) is not None]
    if not valid_iv or not any(result.netgex.net_gex_values):
        quality = "unknown" if quality == "pass" else quality
        reasons.append("CME_GAMMA_FLIP_UNPROVEN")
    structure = persist_structure_result(db, result, input_rows=frozen.current_rows,
        history_rows=structure_history, source_bindings=structure_bindings, reference_rows=frozen.reference_rows,
        input_known_at=frozen.input_known_at, quality_status=quality,
        status="partial" if reasons else "available", prepared_inputs=prepared,
        algorithm_version=NEAREST_TWO_STRUCTURE_ALGORITHM if frozen.selected_expiries else "cme_options_analysis.v2")
    canonical_structure = get_structure_object(db, structure.id)
    snapshot = structure_object_to_snapshot(db, structure.id, canonical_structure)
    quality = structure.quality_status
    prior_id = frozen.comparison_structure_result_id
    prior_structure = get_structure_object(db, prior_id) if prior_id else None
    prior_snapshot = ({**structure_object_to_snapshot(db, prior_id, prior_structure), "snapshot_id": prior_id}
                      if prior_structure is not None else None)
    comparison = build_expiry_comparison(
        snapshot, canonical_structure, previous_trade_date=frozen.comparison_trade_date,
        previous_snapshot=prior_snapshot, previous_structure=prior_structure,
    )
    previous_snapshot = prior_snapshot if frozen.previous_structure_result_id else None
    page_days = [*days, frozen.comparison_trade_date] if prior_id else days
    selected_expiries = set(result.expiries)
    decision_current = [row for row in frozen.current_rows if row.expiry in selected_expiries]
    share_inputs = db.get_bind().dialect.name == "postgresql" and decision_input_ownership_available(db)
    decisions = []
    for lookback in range(1, 21):
        selected_days = days[:max(2, lookback)]
        history = {day: frozen.history_rows[day] for day in selected_days}
        previous_day = next((day for day in selected_days if day < frozen.trade_date), None)
        selected_history = {day: [row for row in rows if row.expiry in selected_expiries]
                            for day, rows in history.items()}
        previous = selected_history.get(previous_day) if previous_day else None

        def build_decision(prior_rankings=None):
            decision = build_options_decision(snapshot, current_rows=decision_current,
                previous_rows=previous, previous_snapshot=previous_snapshot, history_rows_by_date=selected_history,
                expiry_comparison=comparison,
                live_price_context={}, lookback_days=lookback,
                endpoint=f"/api/options/decision?date={frozen.trade_date}&lookback_days={lookback}",
                prior_rankings=prior_rankings)
            if reasons:
                decision["data_quality"]["warnings"] = list(dict.fromkeys([
                    *decision["data_quality"]["warnings"], *reasons]))
                if decision["status"] == "available":
                    decision["status"] = "partial"
            return decision

        decision_inputs = {**history, **comparison_history}
        variant = persist_decision_result(db, build_decision(), structure_result_id=structure.id,
            history_rows=decision_inputs,
            source_bindings={d: bindings[d] for d in decision_inputs if d in bindings},
            input_known_at=frozen.input_known_at, lookback_days=lookback, quality_status=quality,
            previous_structure_result_id=frozen.previous_structure_result_id, prepared_inputs=prepared,
            share_inputs=share_inputs,
            rebuild_for_ties=build_decision,
            algorithm_version=NEAREST_TWO_DECISION_ALGORITHM if frozen.selected_expiries else "cme_options_decision.v1")
        decisions.append(variant)
    generate_cme_serving_documents(db, structure_result_id=structure.id,
                                  decision_result_ids=[item.id for item in decisions], snapshot=snapshot,
                                  structure_object=canonical_structure, expiry_comparison=comparison)
    page_keys = [head_key_for_result(r) for r in [structure, *decisions]]
    page_expectations = {key: frozen.head_expectations[key] for key in page_keys}
    gold_key = head_key_for_result(structure, audience="gold_input")
    gold_expectations = {gold_key: frozen.head_expectations[gold_key]}
    events = []
    page_status = gold_status = "blocked"
    if quality == "pass":
        # Each audience has its own authority. A manual Gold barrier must not
        # roll back a valid page bundle, or be cleared as a side effect of it.
        manual_page = any(expected.barrier_event_id and key not in _barriers({key: expected})
                          for key, expected in page_expectations.items())
        manual_gold = gold_expectations[gold_key].barrier_event_id and gold_key not in _barriers(gold_expectations)
        if manual_page:
            for key, item in zip(page_keys, [structure, *decisions]):
                events.append(transition_publication(db, key=key, action="hold", result_id=item.id,
                    source_expectations=_source_subset(frozen, page_days), expectation=page_expectations[key],
                    request_key=f"{frozen.attempt_id}:page", reason="manual_page_barrier_held"))
            page_status = "held"
        else:
            events.extend(publish_page(db, structure_result_id=structure.id,
                decision_result_ids=[r.id for r in decisions], source_expectations=_source_subset(frozen, page_days),
                head_expectations=page_expectations, request_key=f"{frozen.attempt_id}:page",
                target_barriers=_barriers(page_expectations), clear_reason="corrected_source_quality"))
            page_status = "published"
        if manual_gold:
            events.append(transition_publication(db, key=gold_key, action="hold", result_id=structure.id,
                source_expectations=_source_subset(frozen, structure_history), expectation=gold_expectations[gold_key],
                request_key=f"{frozen.attempt_id}:gold", reason="manual_gold_barrier_held"))
            gold_status = "held"
        else:
            events.append(publish_structure(db, result_id=structure.id,
                source_expectations=_source_subset(frozen, structure_history), head_expectations=gold_expectations,
                request_key=f"{frozen.attempt_id}:gold", target_barriers=_barriers(gold_expectations),
                clear_reason="corrected_source_quality"))
            gold_status = "published"
        # The legacy file is shared by both audiences until B; do not export a
        # candidate that could bypass either audience's explicit manual gate.
        if page_status == gold_status == "published":
            export_job = enqueue_export(db, result_id=structure.id, format="cme_bundle", template_version=TEMPLATE)
            export_id = export_job.id
        else:
            export_id = None
    else:
        export_id = None
        for key, item in [*zip(page_keys, [structure, *decisions]), (gold_key, structure)]:
            expectation = frozen.head_expectations[key]
            manual_barrier = expectation.barrier_event_id and key not in _barriers({key: expectation})
            events.append(transition_publication(db, key=key, action="hold" if manual_barrier else "block",
                source_expectations=_source_subset(frozen, page_days if key in page_keys else days),
                expectation=frozen.head_expectations[key],
                request_key=f"{frozen.attempt_id}:quality", result_id=item.id,
                reason="CME_SOURCE_QUALITY:" + (",".join(reasons) or quality.upper())))
    finish_attempt(db, attempt_id=frozen.attempt_id, status="succeeded", result_id=structure.id)
    info = dict(result_id=structure.id, decision_result_ids=[r.id for r in decisions],
                quality_status=quality, publication_status=page_status,
                page_publication_status=page_status, gold_publication_status=gold_status,
                reasons=reasons, export_job_id=export_id, event_ids=[e.id for e in events])
    db.commit()
    _confirm_events(db.get_bind(), info)
    return info


def _confirm_events(engine, info):
    info["visibility_errors"] = []
    for event_id in info["event_ids"]:
        try:
            confirm_publication_visibility(engine, event_id=event_id)
        except Exception as exc:
            # Explicit retry of the attempt retries these independent receipts;
            # confirmation cannot undo or masquerade as a producer commit.
            info["visibility_errors"].append(type(exc).__name__)


def record_cme_selection_failure(db, *, trade_date, product, run_id, error_code):
    """Record an early failure only when parsing supplied a trusted scope."""
    try:
        day = date.fromisoformat(str(trade_date))
    except (TypeError, ValueError):
        return None  # Never manufacture a business scope from report/file date.
    db.rollback()
    with Session(db.get_bind()) as diagnostic, diagnostic.begin():
        attempt = begin_attempt(diagnostic, key=_keys(product, day.isoformat())[0],
            producer="cme-options-worker", run_id=run_id,
            request_key=f"selection:{run_id or uuid4()}:{product}:{day}:{error_code}")
        finish_attempt(diagnostic, attempt_id=attempt.id, status="failed", error_code=error_code)
        return attempt.id


def fail_cme_attempt(db: Session, frozen: FrozenCmeInputs, exc: Exception):
    db.rollback()
    with Session(db.get_bind()) as diagnostic, diagnostic.begin():
        attempt = diagnostic.get(CmeAnalysisAttempt, frozen.attempt_id)
        if attempt is not None and attempt.status == "running":
            finish_attempt(diagnostic, attempt_id=frozen.attempt_id, status="failed", error_code=type(exc).__name__)


def export_cme_result(db: Session, info: dict, *, storage_root: Path, run_id: str | None):
    """Copy committed serving documents. Files never supply missing business data."""
    def stored_snapshot(session, identity):
        return json.loads(_serving_body(session, identity, "snapshot"))
    record = db.get(CmeResultVersion, info["result_id"])
    page_available, gold_available = _current_audiences(db, record, info["decision_result_ids"])
    if not (page_available and gold_available):
        return {"status": "blocked", "snapshot": stored_snapshot(db, record.id) if gold_available else None}
    job_id = info["export_job_id"]
    if job_id is None:
        return {"status": "blocked", "snapshot": stored_snapshot(db, info["result_id"])
                if info.get("gold_publication_status") == "published" else None}
    db.connection()
    job = claim_export(db, job_id=job_id)
    if job is None:
        existing = db.get(CmeExportJob, job_id)
        if existing is None or existing.status != "succeeded":
            return {"status": "deferred", "snapshot": stored_snapshot(db, info["result_id"])}
        artifacts = get_report_artifacts(db, f"cme-typed:{info['result_id']}")
        names = {"json": "json_path", "markdown": "md_path", "visual_json": "visual_json_path", "html": "html_path"}
        paths = {names[a.artifact_type]: a.file_path for a in artifacts if a.artifact_type in names}
        return {"status": "already_exported", **paths,
                "snapshot": stored_snapshot(db, info["result_id"]),
                "report_md": _serving_body(db, info["result_id"], "markdown")}
    token = job.claim_token
    db.commit()
    snapshot = None
    try:
        # Serialize legacy artifact replacement with source/publication changes.
        # Recheck after claiming: a lease alone conveys no current authority.
        lock_cme_source_writes(db)
        if not all(_current_audiences(db, record, info["decision_result_ids"])):
            finish_export(db, job_id=job_id, claim_token=token, error_code="CME_EXPORT_AUTHORITY_CHANGED")
            db.commit()
            return {"status": "blocked"}
        snapshot = stored_snapshot(db, info["result_id"])
        report_md = _serving_body(db, info["result_id"], "markdown")
        trade_date = record.trade_date.isoformat()
        features = artifact_run_dir(storage_root, layer="features", domain="cme", date=trade_date, run_id=run_id)
        outputs = artifact_run_dir(storage_root, layer="outputs", domain="cme", date=trade_date, run_id=run_id)
        features.mkdir(parents=True, exist_ok=True)
        outputs.mkdir(parents=True, exist_ok=True)
        documents = {
            "json_path": (features / "options_analysis.json", _serving_body(db, info["result_id"], "snapshot"), "json"),
            "md_path": (outputs / "options_analysis.md", report_md, "markdown"),
            "visual_json_path": (outputs / "options_visual_report.json", _serving_body(db, info["result_id"], "visual_json"), "visual_json"),
            "html_path": (outputs / "options_visual_report.html", _serving_body(db, info["result_id"], "html"), "html"),
        }
        hashes = {}
        report_id = f"cme-typed:{info['result_id']}"
        upsert_report_item(db, {"report_id": report_id, "family": "cme", "report_type": "options_analysis",
            "title": f"CME {record.product_code} {trade_date}", "asset": "XAUUSD", "trade_date": trade_date,
            "run_id": run_id, "data_status": "live", "lifecycle_status": "generated",
            "metadata": {"result_id": info["result_id"]}})
        artifact_id = None
        for name, (path, content, kind) in documents.items():
            data = content.encode("utf-8")
            temporary = path.with_name(path.name + f".{uuid4().hex}.tmp")
            temporary.write_bytes(data)
            temporary.replace(path)
            hashes[name] = sha256(data).hexdigest()
            identity = f"{report_id}:{kind}"
            upsert_report_artifact(db, {"artifact_id": identity, "report_id": report_id,
                "artifact_type": kind, "file_path": str(path), "sha256": hashes[name],
                "template_version": TEMPLATE, "generated_at": datetime.now(UTC),
                "metadata": {"result_id": info["result_id"]}})
            artifact_id = identity
        finish_export(db, job_id=job_id, claim_token=token, artifact_id=artifact_id, content_hash=_hash(hashes))
        db.commit()
        return {"status": "succeeded", **{name: str(v[0]) for name, v in documents.items()},
                "snapshot": snapshot, "report_md": report_md}
    except Exception as exc:
        db.rollback()
        db.connection()
        finish_export(db, job_id=job_id, claim_token=token, error_code=type(exc).__name__)
        db.commit()
        return {"status": "failed", "error_code": type(exc).__name__, "snapshot": snapshot}
