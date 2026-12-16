"""SELECT-only publication-qualified CME serving documents.

Typed results and publication/source ledgers remain authoritative. This module
never reconstructs a typed tree, renders, computes, confirms visibility, creates
schema, or reads files. A missing projection cannot revive an older business
date. The caller owns the Session and its transaction.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json

from sqlalchemy import and_, exists, inspect, literal, select, true
from sqlalchemy.orm import aliased

from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_publication import (
    CmeAnalysisAttempt, CmePublicationEvent, CmePublicationHead, CmePublicationSource,
    CmePublicationVisibility,
)
from database.models.cme_results import CmeResultVersion
from database.models.cme_serving import CmeServingDocument
from database.queries.cme_publication import HeadKey, _qualify_publications
from database.queries.cme_document_identity import identity_matches
from database.queries.cme_serving import CONTENT_TYPES, DOCUMENT_TEMPLATE_VERSION, MARKDOWN_TEMPLATES


@dataclass(frozen=True)
class CmePublishedDocument:
    status: str
    reason: str | None = None
    trade_date: date | None = None
    result_id: str | None = None
    structure_result_id: str | None = None
    content: dict | str | None = None
    content_type: str | None = None
    content_hash: str | None = None
    generated_at: datetime | None = None
    run_id: str | None = None


class CmeReadModelUnavailable(ValueError):
    """Stable availability state for collection reads; contains no SQL detail."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


_SCOPE = dict(namespace="cme", asset="XAUUSD", domain="options", product_code="OG")
_POLICY = "cme-selected.v1"
_REQUIRED = {model.__tablename__ for model in (
    CmePublicationHead, CmePublicationEvent, CmePublicationSource, CmePublicationVisibility,
    CmeSourceSelectionGuard, CmeResultVersion, CmeServingDocument, CmeAnalysisAttempt,
)}


def _aware(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware UTC-compatible datetime required")
    return value.astimezone(UTC)


def _date(value):
    if isinstance(value, str):
        value = date.fromisoformat(value)
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError("ISO business date required")
    return value


def _invalid_json_constant(_value):
    raise ValueError("non-finite JSON constant")


_SCHEMA_READY = False
_SCHEMA_READY_ENGINES = __import__("weakref").WeakSet()


def _schema_ready(session):
    # One catalog SELECT per engine; probing absent application tables must not
    # abort a PostgreSQL caller transaction or leak readiness across engines.
    global _SCHEMA_READY
    connection = session.connection()
    engine = getattr(connection, "engine", None)
    if engine is not None:
        if not _SCHEMA_READY:
            _SCHEMA_READY_ENGINES.clear()
        elif engine in _SCHEMA_READY_ENGINES:
            return True
    elif _SCHEMA_READY:
        return True
    ready = _REQUIRED <= set(inspect(connection).get_table_names())
    if ready:
        _SCHEMA_READY = True
        if engine is not None:
            _SCHEMA_READY_ENGINES.add(engine)
    return ready


def _heads(audience="page"):
    return [getattr(CmePublicationHead, name) == value for name, value in _SCOPE.items()] + [
        CmePublicationHead.audience == audience,
        CmePublicationHead.selector_policy == _POLICY,
        CmePublicationHead.result_kind.in_(("cme_options_structure", "cme_options_decision")
                                         if audience == "page" else ("cme_options_structure",)),
    ]


def _key(day, *, audience, lookback=None):
    return HeadKey(**_SCOPE, business_date=day, audience=audience, selector_policy=_POLICY,
        result_kind="cme_options_structure" if lookback is None else "cme_options_decision",
        variant_key="NONE" if lookback is None else f"lookback:{lookback}:report_only")


def _publication_snapshot(session, *, day, audience, cutoff, clock):
    """Choose the date before qualification, then fetch its authority in one SELECT.

    Events have one receipt/header and zero or more frozen sources, each with
    one guard. Only these small rows fan out; documents and attempts are read
    separately after qualification, so their bodies never multiply by sources
    or ledger history. The whole authority read shares one statement snapshot.
    """
    if day is None:
        anchor = (cutoff or clock).date()
        dates = select(CmePublicationHead.business_date).where(*_heads(audience),
            CmePublicationHead.business_date >= anchor - timedelta(days=29),
            CmePublicationHead.business_date <= anchor)
        if cutoff is not None:
            dates = dates.where(exists(select(CmePublicationEvent.id).where(
                CmePublicationEvent.head_key == CmePublicationHead.head_key,
                CmePublicationEvent.published_at <= cutoff)))
        selected_day = dates.order_by(CmePublicationHead.business_date.desc()).limit(1).scalar_subquery()
    else:
        selected_day = literal(day)
    selected = select(selected_day.label("business_date")).subquery("cme_read_date")
    event_join = CmePublicationEvent.head_key == CmePublicationHead.head_key
    if cutoff is not None:
        event_join = and_(event_join, CmePublicationEvent.published_at <= cutoff)
    query = (select(selected.c.business_date, CmePublicationEvent, CmeResultVersion,
                    CmePublicationVisibility, CmePublicationSource, CmeSourceSelectionGuard)
        .select_from(selected)
        .outerjoin(CmePublicationHead, and_(
            CmePublicationHead.business_date == selected.c.business_date, *_heads(audience)))
        .outerjoin(CmePublicationEvent, event_join)
        .outerjoin(CmeResultVersion, CmeResultVersion.id == CmePublicationEvent.effective_result_id)
        .outerjoin(CmePublicationVisibility, CmePublicationVisibility.event_id == CmePublicationEvent.id)
        .outerjoin(CmePublicationSource, CmePublicationSource.event_id == CmePublicationEvent.id)
        .outerjoin(CmeSourceSelectionGuard, and_(
            CmeSourceSelectionGuard.product_code == CmePublicationSource.product_code,
            CmeSourceSelectionGuard.trade_date == CmePublicationSource.trade_date))
        .execution_options(populate_existing=True))
    events, records, receipts, sources, guards = {}, {}, {}, {}, {}
    for day, event, result, receipt, source, guard in session.execute(query):
        if event is not None:
            events[event.id] = event
        if result is not None:
            records[result.id] = result
        if receipt is not None:
            receipts[receipt.event_id] = receipt
        if source is not None:
            sources[(source.event_id, source.product_code, source.trade_date)] = source
        if guard is not None:
            guards[(guard.product_code, guard.trade_date)] = guard
    if day is None:
        return None, [], {}, records
    keys = [_key(day, audience=audience)]
    if audience == "page":
        keys += [_key(day, audience=audience, lookback=days) for days in range(1, 21)]
    sources_by_event = defaultdict(list)
    for source in sources.values():
        sources_by_event[source.event_id].append(source)
    views = _qualify_publications(keys=keys, cutoff=cutoff, events=events.values(), receipts=receipts,
        results=records, sources_by_event=sources_by_event, guards=guards)
    return day, keys, views, records


def _document_and_attempt(session, *, result_id, structure_id, scope_key, kind, cutoff, run_id):
    """One requested projection and at most one successful parent attempt."""
    attempts = select(CmeAnalysisAttempt).where(CmeAnalysisAttempt.result_id == structure_id,
        CmeAnalysisAttempt.scope_key == scope_key, CmeAnalysisAttempt.status == "succeeded")
    if cutoff is not None:
        attempts = attempts.where(CmeAnalysisAttempt.finished_at <= cutoff)
    if run_id is not None:
        attempts = attempts.where(CmeAnalysisAttempt.run_id == run_id)
    attempt = aliased(CmeAnalysisAttempt, attempts.order_by(CmeAnalysisAttempt.finished_at.desc(),
        CmeAnalysisAttempt.attempt_seq.desc()).limit(1).subquery("cme_read_attempt"))
    anchor = select(literal(1).label("one")).subquery("cme_read_document")
    documents = select(CmeServingDocument).where(CmeServingDocument.result_id == result_id,
        CmeServingDocument.kind == kind)
    if kind == "markdown":
        # The earlier Chinese report remains readable for historical results and PIT queries.
        documents = documents.where(CmeServingDocument.template_version.in_(MARKDOWN_TEMPLATES))
        if cutoff is not None:
            documents = documents.order_by((CmeServingDocument.generated_at <= cutoff).desc())
        for version in reversed(MARKDOWN_TEMPLATES[1:]):
            documents = documents.order_by((CmeServingDocument.template_version == version).desc())
    else:
        documents = documents.where(CmeServingDocument.template_version == DOCUMENT_TEMPLATE_VERSION)
    document = aliased(CmeServingDocument, documents.limit(1).subquery())
    return session.execute(select(document, attempt).select_from(anchor)
        .outerjoin(attempt, true()).outerjoin(document, true())
        .execution_options(populate_existing=True)).one()


def list_cme_published_dates(session, *, now=None, start=None, end=None):
    """Descending registered page candidate dates, including blocked dates.

    The list is discovery, never a claim of available documents. Default bounds
    are thirty UTC calendar dates; explicit start/end authorize history.
    """
    clock = _aware(now) if now is not None else datetime.now(UTC)
    lower, upper = (_date(start) if start is not None else None,
                    _date(end) if end is not None else None)
    if start is None and end is None:
        lower, upper = clock.date() - timedelta(days=29), clock.date()
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("start must not exceed end")
    with session.no_autoflush:
        if not _schema_ready(session):
            raise CmeReadModelUnavailable("schema_not_ready")
        query = select(CmePublicationHead.business_date).where(*_heads()).distinct()
        if lower is not None:
            query = query.where(CmePublicationHead.business_date >= lower)
        if upper is not None:
            query = query.where(CmePublicationHead.business_date <= upper)
        return [day.isoformat() for day in session.scalars(query.order_by(CmePublicationHead.business_date.desc()))]


def read_cme_published_document(session, *, kind, trade_date=None, lookback_days=5,
                                audience="page", published_as_of=None, run_id=None, now=None):
    """Read one prepared body after proving its page bundle or independent Gold head.

    Only an absent publication is ``missing``. A known publication whose body,
    quality, source or PIT proof is unavailable is ``blocked``; Gold callers
    must not hide that state behind an older date. Explicit business dates are
    historical requests; otherwise latest discovery is bounded to thirty UTC
    dates, anchored to the explicit PIT cutoff when supplied.
    """
    if kind not in CONTENT_TYPES or audience not in {"page", "gold_input"}:
        raise ValueError("known document kind and publication audience required")
    if audience == "gold_input" and kind == "decision":
        raise ValueError("Gold input is an independent structure publication")
    if not isinstance(lookback_days, int) or isinstance(lookback_days, bool) or not 1 <= lookback_days <= 20:
        raise ValueError("lookback_days must be 1..20")
    if run_id is not None and (not isinstance(run_id, str) or not run_id.strip()):
        raise ValueError("run_id must be nonempty text")
    clock = _aware(now) if now is not None else datetime.now(UTC)
    cutoff = _aware(published_as_of) if published_as_of is not None else None
    day = _date(trade_date) if trade_date is not None else None

    def unavailable(reason, *, missing=False, result=None, structure=None):
        return CmePublishedDocument("missing" if missing else "blocked", reason, trade_date=day,
            result_id=result.id if result is not None else None,
            structure_result_id=structure.id if structure is not None else None)

    with session.no_autoflush:
        if not _schema_ready(session):
            return unavailable("schema_not_ready")
        day, keys, views, records = _publication_snapshot(session, day=day, audience=audience,
            cutoff=cutoff, clock=clock)
        if day is None:
            return unavailable("publication_missing", missing=True)
        structure_key = keys[0]
        blocked = next((view for view in views.values() if view.status == "blocked"), None)
        if blocked is not None:
            return unavailable(blocked.reason or "publication_blocked")
        if all(view.status == "missing" for view in views.values()):
            return unavailable("publication_missing", missing=True)
        if any(view.status != "available" for view in views.values()):
            return unavailable("page_bundle_incomplete" if audience == "page" else "publication_missing")
        identities = {view.result_id for view in views.values()}
        records = {identity: records[identity] for identity in identities if identity in records}
        if len(records) != len(keys):
            return unavailable("page_bundle_unpaired" if audience == "page" else "publication_chain_unproven")
        structure = records[views[structure_key].result_id]
        for key in keys:
            result = records[views[key].result_id]
            if any(getattr(result, name) != value for name, value in key.scope.items()):
                return unavailable("publication_scope_mismatch")
            if result.quality_status != "pass":
                return unavailable("result_quality_blocked", result=result, structure=structure)
            if key != structure_key and (
                    result.structure_result_id != structure.id or result.trade_date != structure.trade_date
                    or result.source_phase != structure.source_phase or result.lookback_days not in range(1, 21)
                    or result.variant_key != f"lookback:{result.lookback_days}:report_only"
                    or result.mode != "report_only" or result.price_input_version != "NONE"):
                return unavailable("page_bundle_unpaired")
        if structure.structure_result_id is not None or structure.trade_date != day:
            return unavailable("publication_scope_mismatch")
        result = records[views[_key(day, audience=audience, lookback=lookback_days)].result_id] if kind == "decision" else structure
        document, attempt = _document_and_attempt(session, result_id=result.id, structure_id=structure.id,
            scope_key=structure_key.scope_key, kind=kind, cutoff=cutoff, run_id=run_id)
        if run_id is not None and attempt is None:
            return unavailable("run_not_current", result=result, structure=structure)
        if document is None:
            return unavailable("document_not_ready", result=result, structure=structure)
        if document.content_type != CONTENT_TYPES[kind]:
            return unavailable("document_invalid", result=result, structure=structure)
        if sha256(document.body_text.encode("utf-8")).hexdigest() != document.content_sha256:
            return unavailable("document_hash_mismatch", result=result, structure=structure)
        generated = _aware(document.generated_at)
        if cutoff is not None and generated > cutoff:
            return unavailable("publication_time_unproven", result=result, structure=structure)
        content = document.body_text
        if kind in {"snapshot", "decision", "visual_json"}:
            try:
                content = json.loads(content, parse_constant=_invalid_json_constant)
            except (ValueError, TypeError, RecursionError):
                return unavailable("document_invalid", result=result, structure=structure)
            if not isinstance(content, dict):
                return unavailable("document_invalid", result=result, structure=structure)
            if not identity_matches(content, kind=kind, result=result, structure=structure):
                return unavailable("document_identity_mismatch", result=result, structure=structure)
        return CmePublishedDocument("available", trade_date=day, result_id=result.id,
            structure_result_id=structure.id, content=content, content_type=document.content_type,
            content_hash=document.content_sha256, generated_at=generated,
            run_id=attempt.run_id if attempt is not None else None)


__all__ = ["CmePublishedDocument", "CmeReadModelUnavailable", "read_cme_published_document", "list_cme_published_dates"]
