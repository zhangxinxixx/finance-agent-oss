"""External odds writer and DB-only document reader. Caller owns transactions.

Sources are checked on *every* replay. All semantic values are typed rows;
documents are deterministic presentation copies, never a source of numbers.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from apps.features.market_odds.qualification import (
    ContractModel,
    Number,
    OddsPoint,
    Qualification,
    QualificationCheck,
    QualificationPolicy,
    QUALIFICATION_VERSION,
    VerifiedBinding,
    canonical_json,
    content_hash,
    point_content_hash,
    qualify_points,
    validate_comparison,
)
from database.models.market_odds_results import (
    MarketOddsAlias,
    MarketOddsComparison,
    MarketOddsDocument,
    MarketOddsFieldOrigin,
    MarketOddsOutcomeMember,
    MarketOddsPoint,
    MarketOddsPublication,
    MarketOddsQualificationCheck,
    MarketOddsRequest,
    MarketOddsResult,
    MarketOddsSourceBinding,
    MarketOddsValidationFlag,
)
from database.models.raw_source import RawSourceFile, RawSourceLoad
from database.models.warehouse_sources import NewsItemFact


SCHEMA_VERSION = "market_odds_result.v1"
TEMPLATE_VERSION = "external_odds.document.v1"


class MarketOddsPersistenceError(ValueError):
    pass


class SourceBinding(ContractModel):
    binding_id: str
    record_kind: Literal["raw_file", "raw_load", "news_fact", "unregistered"]
    record_id: str | None = None
    raw_file_id: str | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_key: str
    source_url: str | None = None
    locator: str
    role: Literal["report", "primary_quote", "qualification_rule"] = "report"
    # Resolved from DB by prepare/persist, never accepted as substitute proof.
    raw_file_collected_at: datetime | None = None
    raw_load_completed_at: datetime | None = None
    news_fact_fetched_at: datetime | None = None

    @field_validator("raw_file_collected_at", "raw_load_completed_at", "news_fact_fetched_at")
    @classmethod
    def aware_availability(cls, value):
        return _aware(value) if value is not None else None

    @model_validator(mode="after")
    def registered_identity(self):
        if self.record_kind == "unregistered":
            if self.record_id is not None or self.raw_file_id is not None or self.role != "report":
                raise ValueError("unregistered history must remain unproven report evidence")
        elif self.record_id is None or self.sha256 is None:
            raise ValueError("registered source requires exact id and hash")
        if self.record_kind == "raw_load" and self.raw_file_id is None:
            raise ValueError("load binding requires exact raw_file_id")
        if self.record_kind in {"raw_file", "news_fact"} and self.raw_file_id is not None:
            raise ValueError("raw_file_id belongs only to a raw_load binding")
        if self.record_kind == "news_fact" and self.role != "report":
            raise ValueError("news extraction cannot certify primary quote/rule evidence")
        allowed = {
            "raw_file": {"raw_file_collected_at"},
            "raw_load": {"raw_file_collected_at", "raw_load_completed_at"},
            "news_fact": {"news_fact_fetched_at"},
            "unregistered": set(),
        }[self.record_kind]
        if any(getattr(self, f) is not None for f in AVAILABILITY_FIELDS if f not in allowed):
            raise ValueError("availability snapshot does not belong to source kind")
        return self


class ComparisonInput(ContractModel):
    point_id: str
    previous_result_id: str
    previous_point_id: str
    change_pp: Number


class MarketOddsInput(ContractModel):
    domain: Literal["external_evidence"] = "external_evidence"
    business_date: date
    parse_id: str
    result_version: str
    parser_version: str
    article_id: str
    feature_id: str
    parser_run_id: str
    report_id: str
    published_at: datetime
    generated_at: datetime
    computed_at: datetime | None = None
    feature_schema_version: str | None = None
    source_verification_status: Literal["unknown", "single_source", "multi_source_supported", "conflicted"] = "unknown"
    extraction_status: Literal["unknown", "accepted", "needs_review", "rejected"] = "unknown"
    panel_count: int | None = Field(default=None, ge=0, strict=True)
    source_kind: Literal["jin10_external_market_odds"] = "jin10_external_market_odds"
    data_category: Literal["external_opinion"] = "external_opinion"
    provider_role: Literal["supplemental_source"] = "supplemental_source"
    points: tuple[OddsPoint, ...]
    source_bindings: tuple[SourceBinding, ...]
    policy: QualificationPolicy
    comparisons: tuple[ComparisonInput, ...] = ()

    @field_validator("published_at", "generated_at", "computed_at")
    @classmethod
    def aware(cls, value):
        return _aware(value) if value is not None else None

    @model_validator(mode="after")
    def complete_bindings(self):
        if self.computed_at is None:
            object.__setattr__(self, "computed_at", self.generated_at)
        if self.computed_at < self.generated_at:
            raise ValueError("computation cutoff must follow parse generation")
        if self.panel_count is not None and self.panel_count != len(
            {p.panel_id for p in self.points if p.extraction_status != "rejected"}
        ):
            raise ValueError("panel_count must match distinct non-rejected panel ids")
        ids = {b.binding_id for b in self.source_bindings}
        if len(ids) != len(self.source_bindings) or len({p.point_id for p in self.points}) != len(self.points):
            raise ValueError("duplicate binding or occurrence")
        if self.points and not ids:
            raise ValueError("points require source bindings, including unregistered history")
        if any(o.binding_id not in ids for p in self.points for o in p.field_origins):
            raise ValueError("field origin references an absent source binding")
        if self.policy.evidence_binding_id is not None and self.policy.evidence_binding_id not in ids:
            raise ValueError("policy references absent binding")
        point_ids = {p.point_id for p in self.points}
        if any(c.point_id not in point_ids for c in self.comparisons) or len(
            {c.point_id for c in self.comparisons}
        ) != len(self.comparisons):
            raise ValueError("comparison owner missing or duplicated")
        if self.generated_at < self.published_at or any(
            p.quote_observed_at is not None and p.quote_observed_at > self.generated_at for p in self.points
        ):
            raise ValueError("parse generation must follow publication and any supplied quote observation")
        return self


class PrebuiltDocument(ContractModel):
    template_version: Literal["external_odds.document.v1"] = TEMPLATE_VERSION
    parent_content_hash: str
    json_document: str
    markdown_document: str
    document_hash: str


class PersistenceOutcome(ContractModel):
    result_id: str
    event_seq: int
    content_hash: str
    replayed: bool


def _aware(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise MarketOddsPersistenceError("aware_timestamp_required")
    return value.astimezone(UTC)


AVAILABILITY_FIELDS = ("raw_file_collected_at", "raw_load_completed_at", "news_fact_fetched_at")


def _check_source(session: Session, b: SourceBinding, cutoff: datetime):
    """Validate catalog identity, not the contents of a file or an invented ID."""
    if b.record_kind == "unregistered":
        return b, None
    raw = None
    times = dict.fromkeys(AVAILABILITY_FIELDS)
    if b.record_kind == "raw_load":
        load = session.execute(select(*RawSourceLoad.__table__.c).where(RawSourceLoad.id == b.record_id)).first()
        if load is None or load.raw_file_id != b.raw_file_id or load.status != "completed":
            raise MarketOddsPersistenceError("source_load_mismatch")
        raw = session.execute(select(*RawSourceFile.__table__.c).where(RawSourceFile.id == b.raw_file_id)).first()
        times["raw_load_completed_at"] = load.completed_at
    elif b.record_kind == "raw_file":
        raw = session.execute(select(*RawSourceFile.__table__.c).where(RawSourceFile.id == b.record_id)).first()
    else:
        if not b.record_id.isdecimal() or str(int(b.record_id)) != b.record_id:
            raise MarketOddsPersistenceError("exact_news_fact_id_required")
        fact = session.execute(select(*NewsItemFact.__table__.c).where(NewsItemFact.id == int(b.record_id))).first()
        if fact is None or (fact.version_sha256, fact.source_key, fact.url) != (b.sha256, b.source_key, b.source_url):
            raise MarketOddsPersistenceError("source_fact_mismatch")
        times["news_fact_fetched_at"] = fact.fetched_at
    if b.record_kind in {"raw_file", "raw_load"}:
        if (
            raw is None
            or raw.state != "registered"
            or raw.deleted_at is not None
            or (raw.sha256, raw.source_key, raw.source_url) != (b.sha256, b.source_key, b.source_url)
        ):
            raise MarketOddsPersistenceError("source_file_mismatch")
        times["raw_file_collected_at"] = raw.collected_at
    required = {
        "raw_file": ("raw_file_collected_at",),
        "raw_load": ("raw_file_collected_at", "raw_load_completed_at"),
        "news_fact": ("news_fact_fetched_at",),
    }[b.record_kind]
    for field in required:
        actual = times[field]
        if actual is None:
            raise MarketOddsPersistenceError("source_availability_missing:" + field)
        actual = times[field] = _aware(actual)
        if actual > cutoff:
            raise MarketOddsPersistenceError("source_available_after_cutoff:" + field)
        if getattr(b, field) is not None and getattr(b, field) != actual:
            raise MarketOddsPersistenceError("source_availability_snapshot_mismatch:" + field)
    if b.role in {"primary_quote", "qualification_rule"} and b.source_key.lower().startswith("jin10"):
        raise MarketOddsPersistenceError("secondary_source_cannot_certify_primary_quote_or_policy")
    role = b.role
    # A file catalog entry proves bytes/identity, not a quote's provenance.
    # Only an explicit completed, domain-specific upstream load can attest
    # primary quote/rule fields. Ordinary news/report loads stay supplemental.
    if role != "report" and (
        b.record_kind != "raw_load"
        or load.dataset
        != {"primary_quote": "external_market_odds_quotes", "qualification_rule": "external_market_odds_rules"}[role]
        or load.completed_at is None
        or load.loaded_records <= 0
        or load.rejected_records != 0
        or load.expected_records != load.loaded_records
    ):
        role = "report"
    resolved = SourceBinding.model_validate({**b.model_dump(), **times})
    return resolved, VerifiedBinding(binding_id=b.binding_id, source_key=b.source_key, role=role)


def _resolve_sources(session, bundle):
    sources, verified = [], []
    for source in bundle.source_bindings:
        resolved, proof = _check_source(session, source, bundle.computed_at)
        sources.append(resolved)
        if proof is not None:
            verified.append(proof)
    return MarketOddsInput.model_validate({**bundle.model_dump(), "source_bindings": sources}), tuple(verified)


def _payload(bundle: MarketOddsInput):
    data = bundle.model_dump()
    # Membership order and caller mapping order carry no source semantics.
    data["source_bindings"] = sorted(data["source_bindings"], key=lambda b: b["binding_id"])
    data["comparisons"] = sorted(data["comparisons"], key=lambda c: c["point_id"])
    for p in data["points"]:
        p["field_origins"] = sorted(p["field_origins"], key=lambda o: o["field"])
    return data


def _hashes(bundle):
    payload = _payload(bundle)
    identity = content_hash(
        {
            k: payload[k]
            for k in (
                "business_date",
                "parse_id",
                "result_version",
                "parser_version",
                "article_id",
                "feature_id",
                "parser_run_id",
                "report_id",
            )
        }
    )
    return identity, content_hash(payload["source_bindings"]), content_hash(payload["points"]), content_hash(payload)


def _document(payload, qualifications, parent_hash):
    view = {
        "template_version": TEMPLATE_VERSION,
        "parent_content_hash": parent_hash,
        "external_evidence": payload,
        "qualifications": [q.model_dump() for q in qualifications],
    }
    js = canonical_json(view)
    # Verbatim canonical JSON keeps text, anchors, evidence and all numbers in
    # the full Markdown too, with no independent numeric narrative to forge.
    md = "# 外部市场赔率证据\n\n```json\n" + js.replace("`", "\\u0060") + "\n```\n"
    return PrebuiltDocument(
        parent_content_hash=parent_hash,
        json_document=js,
        markdown_document=md,
        document_hash=content_hash(
            {
                "template_version": TEMPLATE_VERSION,
                "parent_content_hash": parent_hash,
                "json_document": js,
                "markdown_document": md,
            }
        ),
    )


def prepare_market_odds_document(session: Session, bundle: MarketOddsInput | dict) -> PrebuiltDocument:
    """Writer-side pre-generation example. Rechecked at persistence, no commit."""
    b = MarketOddsInput.model_validate(bundle)
    return _prepare(session, b)[0]


def _prepare(session, b):
    with session.no_autoflush:
        b, verified = _resolve_sources(session, b)
        qualifications = qualify_points(b.points, b.policy, verified_bindings=verified)
        _validate_comparisons(session, b, qualifications)
    return _document(_payload(b), qualifications, _hashes(b)[3]), qualifications, b


def _validate_comparisons(session, bundle, qualifications):
    current = {p.point_id: p for p in bundle.points}
    quals = {q.point_id: q for q in qualifications}
    for c in bundle.comparisons:
        previous_bundle = _load_bundle(session, c.previous_result_id)
        if previous_bundle is None:
            raise MarketOddsPersistenceError("previous_result_missing")
        if previous_bundle.computed_at > bundle.computed_at:
            raise MarketOddsPersistenceError("previous_computation_after_current_cutoff")
        _checked_document(session, session.get(MarketOddsResult, c.previous_result_id))
        # Every adoption/replay also checks the previous quote's exact supply
        # identities; an old 'eligible' flag is not a transferable credential.
        _, verified = _resolve_sources(session, previous_bundle)
        previous_qualifications = qualify_points(
            previous_bundle.points, previous_bundle.policy, verified_bindings=verified
        )
        # Rechecking must not upgrade a historically unknown result using
        # catalog evidence that changed after that result was frozen.
        _check_replay_document(
            session,
            session.get(MarketOddsResult, c.previous_result_id),
            _document(_payload(previous_bundle), previous_qualifications, _hashes(previous_bundle)[3]),
        )
        previous = next((p for p in previous_bundle.points if p.point_id == c.previous_point_id), None)
        pq = next((q for q in previous_qualifications if q.point_id == c.previous_point_id), None)
        if previous is None or pq is None:
            raise MarketOddsPersistenceError("previous_point_missing")
        validate_comparison(previous, current[c.point_id], pq, quals[c.point_id], c.change_pp)


def _real_transaction(session):
    connection = session.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")


def persist_market_odds_result(
    session: Session,
    *,
    bundle: MarketOddsInput | dict,
    request_id: str,
    requested_at: datetime,
    event_key: str = "result",
    document: PrebuiltDocument | dict | None = None,
) -> PersistenceOutcome:
    b = MarketOddsInput.model_validate(bundle)
    requested = _aware(requested_at)
    _real_transaction(session)
    # A savepoint would flush the caller's pending objects anyway. Do that
    # before validating sources so pending catalog edits cannot invalidate a
    # document between qualification and the result INSERT.
    session.flush()
    expected_doc, qualifications, b = _prepare(session, b)
    identity, inputs_hash, parse_hash, body_hash = _hashes(b)
    if document is not None and PrebuiltDocument.model_validate(document) != expected_doc:
        raise MarketOddsPersistenceError("document_typed_parity_or_parent_hash_mismatch")
    try:
        with session.begin_nested():
            existing = session.scalar(select(MarketOddsResult).where(MarketOddsResult.identity_hash == identity))
            replayed = existing is not None
            if existing is None:
                result_id = str(uuid4())
                fields = {
                    k: v
                    for k, v in b.model_dump().items()
                    if k not in {"points", "source_bindings", "policy", "comparisons"}
                }
                session.add(
                    MarketOddsResult(
                        **fields,
                        result_id=result_id,
                        schema_version=SCHEMA_VERSION,
                        qualification_version=QUALIFICATION_VERSION,
                        parse_hash=parse_hash,
                        identity_hash=identity,
                        input_set_hash=inputs_hash,
                        content_hash=body_hash,
                        point_count=len(b.points),
                        binding_count=len(b.source_bindings),
                        policy_version=b.policy.version,
                        policy_evidence_binding_id=b.policy.evidence_binding_id,
                        max_spread=b.policy.max_spread,
                        min_liquidity=b.policy.min_liquidity,
                        sum_tolerance=b.policy.sum_tolerance,
                    )
                )
                session.flush()
                _insert_children(session, result_id, b, qualifications, expected_doc)
            else:
                result_id = existing.result_id
                if existing.content_hash != body_hash:
                    raise MarketOddsPersistenceError("result_identity_content_conflict")
                # Typed corruption cannot be hidden behind a matching replay hash.
                _check_replay_document(session, existing, expected_doc)
            event = _append_publication(
                session,
                business_date=b.business_date,
                request_id=request_id,
                event_key=event_key,
                run_id=b.parser_run_id,
                requested_at=requested,
                status="ready",
                result_id=result_id,
                body_hash=body_hash,
                reason=None,
            )
            return PersistenceOutcome(
                result_id=result_id, event_seq=event.event_seq, content_hash=body_hash, replayed=replayed
            )
    except IntegrityError as exc:
        # A concurrent INSERT winner is reconciled only after the savepoint
        # rollback. At REPEATABLE READ the caller must retry its transaction.
        existing = session.scalar(select(MarketOddsResult).where(MarketOddsResult.identity_hash == identity))
        if existing is None:
            raise MarketOddsPersistenceError("concurrent_write_retry_transaction") from exc
        if existing.content_hash != body_hash:
            raise MarketOddsPersistenceError("result_identity_content_conflict") from exc
        _check_replay_document(session, existing, expected_doc)
        with session.begin_nested():
            event = _append_publication(
                session,
                business_date=b.business_date,
                request_id=request_id,
                event_key=event_key,
                run_id=b.parser_run_id,
                requested_at=requested,
                status="ready",
                result_id=existing.result_id,
                body_hash=body_hash,
                reason=None,
            )
        return PersistenceOutcome(
            result_id=existing.result_id, event_seq=event.event_seq, content_hash=body_hash, replayed=True
        )


def _insert_children(session, result_id, bundle, qualifications, document):
    for b in bundle.source_bindings:
        session.add(
            MarketOddsSourceBinding(
                result_id=result_id,
                **b.model_dump(),
                verification="unproven" if b.record_kind == "unregistered" else "verified",
                binding_hash=content_hash(b),
            )
        )
    for ordinal, (p, q) in enumerate(zip(bundle.points, qualifications)):
        fields = p.model_dump(exclude={"anchor", "field_origins", "expected_outcomes", "validation_flags"})
        anchor = p.anchor
        coords = anchor.bbox or (None, None, None, None)
        session.add(
            MarketOddsPoint(
                result_id=result_id,
                ordinal=ordinal,
                **fields,
                anchor_kind=anchor.kind,
                anchor_page_no=anchor.page_no,
                anchor_figure_id=anchor.figure_id,
                anchor_json_locator=anchor.json_locator,
                **dict(zip(("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2"), coords)),
                expected_outcomes_known=p.expected_outcomes is not None,
                validation_flags_known=p.validation_flags is not None,
                readable=q.readable,
                eligibility=q.eligibility,
                signature=q.signature,
                content_hash=point_content_hash(p),
            )
        )
    session.flush()
    for p, q in zip(bundle.points, qualifications):
        for ordinal, flag in enumerate(p.validation_flags or ()):
            session.add(MarketOddsValidationFlag(result_id=result_id, point_id=p.point_id, ordinal=ordinal, flag=flag))
        for ordinal, outcome in enumerate(p.expected_outcomes or ()):
            session.add(
                MarketOddsOutcomeMember(result_id=result_id, point_id=p.point_id, ordinal=ordinal, outcome_id=outcome)
            )
        for origin in p.field_origins:
            session.add(MarketOddsFieldOrigin(result_id=result_id, point_id=p.point_id, **origin.model_dump()))
        for c in q.checks:
            session.add(MarketOddsQualificationCheck(result_id=result_id, **c.model_dump()))
    for kind, value in (
        ("report", bundle.report_id),
        ("feature", bundle.feature_id),
        ("parser_run", bundle.parser_run_id),
    ):
        session.add(MarketOddsAlias(result_id=result_id, kind=kind, value=value))
    for c in bundle.comparisons:
        q = next(q for q in qualifications if q.point_id == c.point_id)
        session.add(
            MarketOddsComparison(
                result_id=result_id,
                **c.model_dump(),
                signature=q.signature,
                qualification_version=QUALIFICATION_VERSION,
                status="adopted",
            )
        )
    session.add(MarketOddsDocument(result_id=result_id, **document.model_dump()))
    session.flush()


def _append_publication(
    session, *, business_date, request_id, event_key, run_id, requested_at, status, result_id, body_hash, reason
):
    # Use the same strict identifier rules as result input, before writing.
    for value in (request_id, event_key, run_id):
        if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 255:
            raise MarketOddsPersistenceError("publication_identifier_invalid")
    previous_request = session.get(MarketOddsRequest, (business_date, request_id))
    if previous_request is not None and (
        previous_request.requested_at != requested_at or previous_request.run_id != run_id
    ):
        raise MarketOddsPersistenceError("request_origin_conflict")
    if previous_request is None:
        session.add(
            MarketOddsRequest(
                business_date=business_date, request_id=request_id, run_id=run_id, requested_at=requested_at
            )
        )
        session.flush()
    values = dict(
        business_date=business_date,
        request_id=request_id,
        event_key=event_key,
        run_id=run_id,
        requested_at=requested_at,
        status=status,
        result_id=result_id,
        content_hash=body_hash,
        reason=reason,
    )
    old = session.scalar(
        select(MarketOddsPublication).where(
            MarketOddsPublication.business_date == business_date,
            MarketOddsPublication.request_id == request_id,
            MarketOddsPublication.event_key == event_key,
        )
    )
    if old is not None:
        if any(getattr(old, key) != value for key, value in values.items()):
            raise MarketOddsPersistenceError("publication_replay_conflict")
        return old
    row = MarketOddsPublication(**values)
    session.add(row)
    session.flush()
    return row


def append_market_odds_attempt(
    session: Session,
    *,
    business_date: date,
    request_id: str,
    run_id: str,
    requested_at: datetime,
    status: Literal["pending", "failed", "unavailable"],
    event_key: str,
    reason: str | None = None,
) -> int:
    if status not in {"pending", "failed", "unavailable"} or (
        status != "pending" and (not isinstance(reason, str) or not reason.strip())
    ):
        raise MarketOddsPersistenceError("attempt_status_or_reason_invalid")
    _real_transaction(session)
    with session.begin_nested():
        row = _append_publication(
            session,
            business_date=business_date,
            request_id=request_id,
            run_id=run_id,
            requested_at=_aware(requested_at),
            event_key=event_key,
            status=status,
            result_id=None,
            body_hash=None,
            reason=reason,
        )
        return row.event_seq


def _load_bundle(session, result_id):
    r = session.get(MarketOddsResult, result_id)
    if r is None:
        return None
    points = session.scalars(
        select(MarketOddsPoint).where(MarketOddsPoint.result_id == result_id).order_by(MarketOddsPoint.ordinal)
    ).all()
    bindings = session.scalars(
        select(MarketOddsSourceBinding)
        .where(MarketOddsSourceBinding.result_id == result_id)
        .order_by(MarketOddsSourceBinding.binding_id)
    ).all()
    origins = session.scalars(
        select(MarketOddsFieldOrigin)
        .where(MarketOddsFieldOrigin.result_id == result_id)
        .order_by(MarketOddsFieldOrigin.field)
    ).all()
    outcomes = session.scalars(
        select(MarketOddsOutcomeMember)
        .where(MarketOddsOutcomeMember.result_id == result_id)
        .order_by(MarketOddsOutcomeMember.ordinal)
    ).all()
    comparisons = session.scalars(
        select(MarketOddsComparison)
        .where(MarketOddsComparison.result_id == result_id)
        .order_by(MarketOddsComparison.point_id)
    ).all()
    point_inputs = []
    flags = session.scalars(
        select(MarketOddsValidationFlag)
        .where(MarketOddsValidationFlag.result_id == result_id)
        .order_by(MarketOddsValidationFlag.ordinal)
    ).all()
    for p in points:
        point_flags = [f for f in flags if f.point_id == p.point_id]
        if (point_flags and not p.validation_flags_known) or [f.ordinal for f in point_flags] != list(
            range(len(point_flags))
        ):
            raise MarketOddsPersistenceError("typed_validation_flags_mismatch")
        values = {
            k: getattr(p, k)
            for k in OddsPoint.model_fields
            if k not in {"anchor", "expected_outcomes", "field_origins", "validation_flags"}
        }
        coords = (p.bbox_x1, p.bbox_y1, p.bbox_x2, p.bbox_y2)
        values["anchor"] = {
            "kind": p.anchor_kind,
            "page_no": p.anchor_page_no,
            "figure_id": p.anchor_figure_id,
            "json_locator": p.anchor_json_locator,
            "bbox": coords if any(c is not None for c in coords) else None,
        }
        values["expected_outcomes"] = (
            tuple(o.outcome_id for o in outcomes if o.point_id == p.point_id) if p.expected_outcomes_known else None
        )
        values["validation_flags"] = tuple(f.flag for f in point_flags) if p.validation_flags_known else None
        values["field_origins"] = [
            {k: getattr(o, k) for k in ("field", "binding_id", "locator")} for o in origins if o.point_id == p.point_id
        ]
        point_inputs.append(OddsPoint.model_validate(values))
    fields = {
        k: getattr(r, k)
        for k in MarketOddsInput.model_fields
        if k not in {"points", "source_bindings", "policy", "comparisons"}
    }
    return MarketOddsInput(
        **fields,
        points=tuple(point_inputs),
        source_bindings=tuple(
            SourceBinding(**{k: getattr(b, k) for k in SourceBinding.model_fields}) for b in bindings
        ),
        policy=QualificationPolicy(
            version=r.policy_version,
            evidence_binding_id=r.policy_evidence_binding_id,
            max_spread=r.max_spread,
            min_liquidity=r.min_liquidity,
            sum_tolerance=r.sum_tolerance,
        ),
        comparisons=tuple(
            ComparisonInput(**{k: getattr(c, k) for k in ComparisonInput.model_fields}) for c in comparisons
        ),
    )


def _checked_document(session, result):
    bundle = _load_bundle(session, result.result_id)
    hashes = _hashes(bundle)
    if (result.identity_hash, result.input_set_hash, result.parse_hash, result.content_hash) != hashes:
        raise MarketOddsPersistenceError("typed_result_hash_mismatch")
    if (
        result.point_count != len(bundle.points)
        or result.binding_count != len(bundle.source_bindings)
        or result.schema_version != SCHEMA_VERSION
        or result.qualification_version != QUALIFICATION_VERSION
    ):
        raise MarketOddsPersistenceError("result_count_or_version_mismatch")
    point_rows = session.scalars(
        select(MarketOddsPoint).where(MarketOddsPoint.result_id == result.result_id).order_by(MarketOddsPoint.ordinal)
    ).all()
    checks = session.scalars(
        select(MarketOddsQualificationCheck).where(MarketOddsQualificationCheck.result_id == result.result_id)
    ).all()
    # Restore check order, part of the fixed qualification contract.
    order = {
        name: i
        for i, name in enumerate(
            (
                "extraction",
                "contract_identity",
                "primary_evidence",
                "policy",
                "spread",
                "liquidity",
                "outcome_set",
                "set_members",
            )
        )
    }
    qualifications = []
    for p, raw in zip(bundle.points, point_rows):
        if raw.content_hash != point_content_hash(p):
            raise MarketOddsPersistenceError("typed_point_hash_mismatch")
        cs = tuple(
            QualificationCheck(**{k: getattr(c, k) for k in QualificationCheck.model_fields})
            for c in sorted(checks, key=lambda c: order.get(c.code, 999))
            if c.point_id == p.point_id
        )
        qualifications.append(
            Qualification(
                point_id=p.point_id,
                point_hash=raw.content_hash,
                readable=raw.readable,
                eligibility=raw.eligibility,
                signature=raw.signature,
                checks=cs,
            )
        )
    expected = _document(_payload(bundle), qualifications, result.content_hash)
    stored = session.get(MarketOddsDocument, result.result_id)
    if stored is None or PrebuiltDocument(**{k: getattr(stored, k) for k in PrebuiltDocument.model_fields}) != expected:
        raise MarketOddsPersistenceError("document_typed_parity_or_parent_hash_mismatch")
    return stored


def _check_replay_document(session, result, expected):
    stored = _checked_document(session, result)
    if PrebuiltDocument(**{k: getattr(stored, k) for k in PrebuiltDocument.model_fields}) != expected:
        raise MarketOddsPersistenceError("replay_qualification_evidence_changed")


def get_latest_market_odds(
    session: Session,
    *,
    business_date: date | None = None,
    alias_kind: Literal["report", "feature", "parser_run"] | None = None,
    alias_value: str | None = None,
) -> dict:
    """GET DAO: SELECT only, no file IO, quote math, flush, commit or fallback."""
    if (alias_kind is None) != (alias_value is None) or (
        alias_kind is not None and alias_kind not in {"report", "feature", "parser_run"}
    ):
        raise MarketOddsPersistenceError("exact_alias_kind_and_value_required")
    with session.no_autoflush:
        # Gate the day's latest attempt first. Filtering ready/alias first
        # would hide a new failure and resurrect an older publication.
        # One SELECT also keeps the implicit day and its head in one snapshot.
        query = select(MarketOddsPublication)
        if business_date is not None:
            query = query.where(MarketOddsPublication.business_date == business_date)
        event = session.scalar(
            query.order_by(
                MarketOddsPublication.business_date.desc(),
                MarketOddsPublication.requested_at.desc(),
                MarketOddsPublication.event_seq.desc(),
            ).limit(1)
        )
        if event is None or event.status != "ready":
            return {
                "status": "unavailable",
                "reason": event.reason or event.status if event else "not_published",
                "event_seq": event.event_seq if event else None,
            }
        if alias_kind is not None:
            alias = session.get(MarketOddsAlias, (event.result_id, alias_kind))
            if alias is None or alias.value != alias_value:
                return {"status": "unavailable", "reason": "exact_alias_not_current", "event_seq": event.event_seq}
        result = session.get(MarketOddsResult, event.result_id)
        if result is None or result.content_hash != event.content_hash or result.business_date != event.business_date:
            raise MarketOddsPersistenceError("publication_parent_mismatch")
        doc = _checked_document(session, result)
        return {
            "status": "available",
            "identity": "current",
            "business_date": result.business_date,
            "result_id": result.result_id,
            "event_seq": event.event_seq,
            "content_hash": result.content_hash,
            "template_version": doc.template_version,
            "json_document": doc.json_document,
            "markdown_document": doc.markdown_document,
        }


def get_market_odds_by_result_id(session: Session, *, result_id: str) -> dict:
    """Frozen historical document by exact ID; never grants current identity."""
    if not isinstance(result_id, str) or not result_id.strip() or result_id != result_id.strip() or len(result_id) > 36:
        raise MarketOddsPersistenceError("exact_result_id_required")
    with session.no_autoflush:
        result = session.get(MarketOddsResult, result_id)
        if result is None:
            return {"status": "unavailable", "identity": "historical", "reason": "result_not_found"}
        doc = _checked_document(session, result)
        return {
            "status": "available",
            "identity": "historical",
            "business_date": result.business_date,
            "result_id": result.result_id,
            "content_hash": result.content_hash,
            "template_version": doc.template_version,
            "json_document": doc.json_document,
            "markdown_document": doc.markdown_document,
        }
