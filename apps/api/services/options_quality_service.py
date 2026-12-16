"""Read saved CME quality context bound to the exact displayed snapshot.

The adapter validates the saved page document before selecting metadata. It
does not scan facts/files, reconcile TOTALs, rerun models, select another date,
or repair a projection.
"""

from __future__ import annotations

from datetime import date
import math
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from pydantic import ValidationError

from apps.api.schemas.cme_quality import (
    CmeExpiryContext,
    CmeExpiryModelInput,
    CmeModelRecord,
    CmeQualityContextV1,
    CmeQualitySource,
    CmeQualityTimes,
    CmeSelectedOiScope,
    CmeStoredTotalCheck,
    CmeTotalContext,
)
from apps.api.services.options_observation_service import _public_error as _observation_error
from apps.api.services.options_service import CmeOptionsReadError, _committed_reader
from database.models.cme_evidence import (
    CmeParseEvidence,
    CmeSelectedEvidenceBinding,
    CmeTotalCheck,
)
from database.models.cme_observations import CmeObservationVersion
from database.models.cme_results import CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.queries.cme_observations import CmeObservationReadError, read_cme_observation_document
from database.queries.cme_readmodel import CmeReadModelUnavailable, read_cme_published_document


RecordKind = Literal["research", "observation"]


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("ISO trade_date required") from None


def _identity_conflict() -> CmeOptionsReadError:
    return CmeOptionsReadError("result_identity_mismatch")


def _source_phase(value: Any) -> Literal["PRELIMINARY", "FINAL"] | None:
    """Match the established serving identity aliases without guessing phases."""

    if value in ("PRELIM", "PRELIMINARY"):
        return "PRELIMINARY"
    if value == "FINAL":
        return "FINAL"
    return None


def _stored_transport(value: Any) -> Any:
    """Reject malformed opaque JSON before it reaches public serialization."""

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CmeOptionsReadError("document_invalid")
        return value
    if isinstance(value, list):
        return [_stored_transport(item) for item in value]
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise CmeOptionsReadError("document_invalid")
        return {key: _stored_transport(item) for key, item in value.items()}
    raise CmeOptionsReadError("document_invalid")


def _stored_number(value: Any) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CmeOptionsReadError("document_invalid")
    if isinstance(value, float) and not math.isfinite(value):
        raise CmeOptionsReadError("document_invalid")


def _stored_count(value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CmeOptionsReadError("document_invalid")


def _validate_black76_quantities(black76: dict[str, Any]) -> None:
    numeric = {
        "T", "F", "F_median", "F_mean", "F_std", "F_min", "F_max",
        "discount_rate", "discount_factor",
    }
    for value in black76.values():
        if not isinstance(value, dict):
            raise CmeOptionsReadError("document_invalid")
        for key in numeric & value.keys():
            _stored_number(value[key])
        if "F_pairs_used" in value:
            _stored_count(value["F_pairs_used"])


def _validate_recorded_conventions(conventions: dict[str, Any]) -> None:
    for key in ("proxy_gex_share", "shape_proxy_oi_total"):
        if key in conventions:
            _stored_number(conventions[key])
    for key in ("black76_rows", "proxy_rows"):
        if key in conventions:
            _stored_count(conventions[key])
    for key in ("black76_rows_by_expiry", "proxy_rows_by_expiry"):
        if key not in conventions:
            continue
        values = conventions[key]
        if not isinstance(values, dict):
            raise CmeOptionsReadError("document_invalid")
        for value in values.values():
            _stored_count(value)
    forwards = conventions.get("model_f_by_expiry")
    if forwards is not None:
        if not isinstance(forwards, dict):
            raise CmeOptionsReadError("document_invalid")
        for value in forwards.values():
            if not isinstance(value, dict):
                raise CmeOptionsReadError("document_invalid")
            if "f_value" in value:
                _stored_number(value["f_value"])


def _validate_expiry_selection(selection: dict[str, Any] | None) -> None:
    if selection is None:
        return
    for key in ("open_interest_coverage", "row_coverage"):
        if key in selection:
            _stored_number(selection[key])
    policy = selection.get("selection_policy")
    if isinstance(policy, dict) and "max_expiries" in policy:
        _stored_count(policy["max_expiries"])
    coverage = selection.get("coverage")
    if isinstance(coverage, dict):
        for key in ("open_interest", "rows"):
            if key in coverage:
                _stored_number(coverage[key])
        for key in ("selected_expiries", "eligible_expiries", "all_expiries"):
            if key in coverage:
                _stored_count(coverage[key])


def _total(check: CmeTotalCheck) -> CmeStoredTotalCheck:
    return CmeStoredTotalCheck(
        check_id=check.id,
        binding_id=check.binding_id,
        evidence_id=check.evidence_id,
        scope=check.scope,
        expiry=check.expiry,
        side=check.side,
        total_role=check.total_role,
        field_code=check.field_code,
        expected=check.expected,
        actual=check.actual,
        diff=check.diff,
        status=check.status,
        reason=check.reason,
        recorded_at=check.created_at,
    )


def _research_sources(
    session: Session, result: CmeResultVersion
) -> tuple[list[CmeQualitySource], dict[str, str]]:
    # Group the exact identity checked below, not just the binding. One
    # mismatched leg must still produce its own row and fail verification.
    ref = CmeResultInput
    identity = (
        ref.binding_id, ref.product_code, ref.trade_date, ref.report_date, ref.phase,
        ref.source_raw_id, ref.raw_sha256, ref.selection_fingerprint, ref.source_generation,
    )
    inputs = (select(*identity, func.min(ref.ordinal).label("first_ordinal"))
              .where(ref.result_id == result.id, ref.role == "current")
              .group_by(*identity).subquery())
    sources = (select(inputs, CmeSelectedEvidenceBinding, CmeParseEvidence)
               .select_from(inputs)
               .outerjoin(CmeSelectedEvidenceBinding, CmeSelectedEvidenceBinding.id == inputs.c.binding_id)
               .outerjoin(CmeParseEvidence, CmeParseEvidence.id == CmeSelectedEvidenceBinding.evidence_id)
               .order_by(inputs.c.first_ordinal).execution_options(populate_existing=True))
    result_phase = _source_phase(result.source_phase)
    unique: dict[str, CmeQualitySource] = {}
    for item in session.execute(sources):
        binding, evidence = item.CmeSelectedEvidenceBinding, item.CmeParseEvidence
        if binding is None or evidence is None:
            raise _identity_conflict()
        evidence_phase = _source_phase(evidence.phase)
        if (
            item.product_code != result.product_code
            or item.trade_date != result.trade_date
            or item.trade_date != evidence.trade_date
            or item.report_date != evidence.report_date
            or evidence_phase is None
            or _source_phase(item.phase) != evidence_phase
            or item.source_raw_id != evidence.source_raw_id
            or item.raw_sha256 != evidence.raw_sha256
            or item.selection_fingerprint != binding.selection_fingerprint
            or item.source_generation != binding.source_generation
            or result_phase != evidence_phase
        ):
            raise _identity_conflict()
        unique[item.binding_id] = CmeQualitySource(
            role="current",
            binding_id=binding.id,
            evidence_id=evidence.id,
            source_raw_id=evidence.source_raw_id,
            raw_sha256=evidence.raw_sha256,
            selection_fingerprint=binding.selection_fingerprint,
            source_generation=binding.source_generation,
            trade_date=evidence.trade_date,
            report_date=evidence.report_date,
            source_phase=evidence_phase,
            available_at=evidence.parse_available_at,
            input_known_at=binding.input_known_at,
        )
    if not unique:
        raise _identity_conflict()
    return list(unique.values()), {key: source.evidence_id for key, source in unique.items()}


def _research_checks(
    session: Session,
    result_id: str,
    binding_evidence: dict[str, str],
    expiries: set[str],
) -> list[CmeStoredTotalCheck]:
    # The result also has historical checks. Display only current bindings.
    checks = session.scalars(
        select(CmeTotalCheck)
        .join(CmeResultCheckRef, CmeResultCheckRef.total_check_id == CmeTotalCheck.id)
        .where(CmeResultCheckRef.result_id == result_id, CmeTotalCheck.binding_id.in_(binding_evidence))
        .order_by(CmeTotalCheck.binding_id, CmeTotalCheck.expiry,
                  CmeTotalCheck.side, CmeTotalCheck.field_code)
        .execution_options(populate_existing=True)
    ).all()
    if (
        not checks
        or not expiries
        or {row.binding_id for row in checks} != set(binding_evidence)
        or {row.expiry for row in checks} != expiries
        or any(row.evidence_id != binding_evidence[row.binding_id] for row in checks)
    ):
        raise _identity_conflict()
    return [_total(row) for row in checks]


def _research_expiry(content: dict[str, Any]) -> CmeExpiryContext:
    audit = content.get("audit") if isinstance(content.get("audit"), dict) else {}
    black76 = audit.get("black76_audit") if isinstance(audit.get("black76_audit"), dict) else {}
    selection = content.get("expiry_selection")
    if not isinstance(selection, dict):
        selection = audit.get("expiry_selection") if isinstance(audit.get("expiry_selection"), dict) else None
    selection = _stored_transport(selection)
    black76 = _stored_transport(black76)
    _validate_expiry_selection(selection)
    _validate_black76_quantities(black76)
    inputs: list[CmeExpiryModelInput] = []
    for expiry, value in black76.items():
        if not isinstance(expiry, str) or not isinstance(value, dict):
            raise CmeOptionsReadError("document_invalid")
        inputs.append(CmeExpiryModelInput(
            expiry_code=expiry,
            expiry_date=value.get("expiry_date"),
            expiry_source=value.get("expiry_source"),
            expiry_confidence=value.get("expiry_confidence"),
            reference_trade_date=value.get("trade_date"),
            time_to_expiry_years=value.get("T"),
            input_status="recorded",
        ))
    return CmeExpiryContext(
        availability="provided" if selection is not None or inputs else "not_provided",
        expiry_selection=selection,
        inputs=inputs,
    )


def _recorded_oi(value: Any) -> int | None:
    # Expiry selection has historically serialized contract counts as floats.
    if type(value) is int or (type(value) is float and value.is_integer()):
        return int(value) if value >= 0 else None
    return None


def _recorded_outside_band_oi(
    content: dict[str, Any], selected: set[str], bulletin_oi: int, research_oi: int,
) -> int | None:
    participation = content.get("oi_participation")
    if not isinstance(participation, dict) or participation.get("trade_date") != content["trade_date"]:
        return None
    gap = participation.get("selected_month_band_gap")
    if not isinstance(gap, dict) or gap.get("scope") != "selected_expiries_only":
        return None
    months = gap.get("by_expiry")
    outside_oi = _recorded_oi(gap.get("outside_band_open_interest"))
    # Require the saved attribution for this exact window and its two totals.
    if not isinstance(months, dict) or months.keys() != selected or outside_oi is None:
        return None
    return outside_oi if research_oi + outside_oi == bulletin_oi else None


def _selected_oi_scope(
    content: dict[str, Any], selection: dict[str, Any], selected: list[str],
    checks: list[CmeStoredTotalCheck],
) -> CmeSelectedOiScope | None:
    expiries = set(selected)
    if len(expiries) != len(selected):
        return None
    monthly = [
        check for check in checks
        if check.scope == check.total_role == "monthly"
        and check.field_code == "open_interest" and check.expiry in expiries
    ]
    sides = {(check.expiry, check.side) for check in monthly}
    sources = {(check.binding_id, check.evidence_id) for check in monthly}
    if (
        sides != {(expiry, side) for expiry in expiries for side in ("CALL", "PUT")}
        or len(monthly) != len(sides)
        or len(sources) != 1
    ):
        return None

    bulletin_oi = 0
    for check in monthly:
        printed = check.expected
        if check.status != "pass" or printed is None or printed < 0 or check.actual != printed:
            return None
        bulletin_oi += printed

    research_oi = _recorded_oi(selection.get("selected_open_interest"))
    if research_oi is not None and research_oi > bulletin_oi:
        research_oi = None
    return CmeSelectedOiScope(
        expiries=selected,
        bulletin_oi=bulletin_oi,
        research_oi=research_oi,
        outside_band_oi=(
            _recorded_outside_band_oi(content, expiries, bulletin_oi, research_oi)
            if research_oi is not None else None
        ),
    )


def _research_model(content: dict[str, Any], result: CmeResultVersion) -> CmeModelRecord:
    audit = content.get("audit") if isinstance(content.get("audit"), dict) else {}
    black76 = audit.get("black76_audit") if isinstance(audit.get("black76_audit"), dict) else None
    price = audit.get("price_anchor_audit") if isinstance(audit.get("price_anchor_audit"), dict) else {}
    data = audit.get("data_audit") if isinstance(audit.get("data_audit"), dict) else {}
    gex = audit.get("gex_audit") if isinstance(audit.get("gex_audit"), dict) else {}
    conventions = {
        key: price[key]
        for key in ("model_f_by_expiry",)
        if key in price
    }
    conventions.update({
        key: data[key]
        for key in (
            "proxy_gex_share", "shape_proxy_oi_total", "shape_proxy_unit",
            "shape_proxy_note", "black76_rows", "black76_rows_by_expiry",
            "proxy_rows", "proxy_rows_by_expiry", "row_count_note",
        )
        if key in data
    })
    conventions.update({
        key: gex[key]
        for key in (
            "gex_unit", "gex_definition", "proxy_included_in_zero", "notional_warning",
            "gamma_flip_label", "gamma_zero_note",
        )
        if key in gex
    })
    conventions = _stored_transport(conventions)
    black76 = _stored_transport(black76)
    _validate_recorded_conventions(conventions)
    if black76 is not None:
        _validate_black76_quantities(black76)
    return CmeModelRecord(
        availability="provided",
        result_id=result.id,
        status=result.status,
        quality_status=result.quality_status,
        schema_version=result.schema_version,
        algorithm_version=result.algorithm_version,
        source_phase=_source_phase(result.source_phase),
        computed_at=result.computed_at,
        input_known_at=result.input_known_at,
        persisted_at=result.persisted_at,
        recorded_conventions=conventions or None,
        black76_audit=black76,
    )


def _research(session: Session, day: date, snapshot_id: str) -> CmeQualityContextV1 | None:
    document = read_cme_published_document(
        session, kind="snapshot", trade_date=day, audience="page"
    )
    if document.status == "missing" and document.reason == "publication_missing":
        return None
    if document.status != "available":
        raise CmeOptionsReadError(document.reason)
    content = document.content
    if not isinstance(content, dict):
        raise CmeOptionsReadError("document_invalid")
    if (
        document.trade_date != day
        or document.result_id != snapshot_id
        or document.structure_result_id not in (None, snapshot_id)
        or content.get("snapshot_id") != snapshot_id
        or content.get("trade_date") != day.isoformat()
    ):
        raise _identity_conflict()
    result = session.get(CmeResultVersion, snapshot_id, populate_existing=True)
    if result is None or result.result_kind != "cme_options_structure" or result.trade_date != day:
        raise _identity_conflict()
    sources, binding_evidence = _research_sources(session, result)
    expiry = _research_expiry(content)
    selection = expiry.expiry_selection or {}
    selected = selection.get("selected_expiries")
    if (
        not isinstance(selected, list)
        or not selected
        or any(not isinstance(item, str) or not item for item in selected)
    ):
        raise CmeOptionsReadError("document_invalid")
    checks = _research_checks(session, result.id, binding_evidence, set(selected))
    result_phase = _source_phase(result.source_phase)
    if result_phase is None:
        raise _identity_conflict()
    return CmeQualityContextV1(
        record_kind="research",
        trade_date=day,
        snapshot_id=snapshot_id,
        source_phase=result_phase,
        sources=sources,
        total=CmeTotalContext(
            availability="provided", reason="stored_binding_checks", checks=checks
        ),
        expiry=expiry,
        selected_oi_scope=_selected_oi_scope(content, selection, selected, checks),
        model=_research_model(content, result),
        times=CmeQualityTimes(
            source_available_at=[source.available_at for source in sources if source.available_at],
            result_computed_at=result.computed_at,
            result_persisted_at=result.persisted_at,
            document_generated_at=document.generated_at,
        ),
    )


def _observation(session: Session, day: date, snapshot_id: str) -> CmeQualityContextV1 | None:
    try:
        document = read_cme_observation_document(session, trade_date=day, product_code="OG")
    except CmeObservationReadError as exc:
        if exc.reason == "observation_missing":
            return None
        raise _observation_error(exc.reason) from None
    content = document.content
    if not isinstance(content, dict) or content.get("snapshot_id") != snapshot_id:
        raise _identity_conflict()
    version = session.get(CmeObservationVersion, document.version_id, populate_existing=True)
    if (
        version is None or version.snapshot_id != snapshot_id
        or version.trade_date != day or version.product_code != "OG"
    ):
        raise _identity_conflict()
    version_phase = _source_phase(version.source_phase)
    if version_phase is None:
        raise _identity_conflict()
    data_source = content.get("data_source")
    expiries = data_source.get("expiries", []) if isinstance(data_source, dict) else []
    if (
        not isinstance(expiries, list)
        or not expiries
        or any(not isinstance(item, str) or not item for item in expiries)
    ):
        raise CmeOptionsReadError("document_invalid")

    checks: list[CmeStoredTotalCheck] = []
    if version.binding_id is not None:
        if version.evidence_id is None:
            raise _identity_conflict()
        binding = session.get(
            CmeSelectedEvidenceBinding, version.binding_id, populate_existing=True
        )
        evidence = session.get(CmeParseEvidence, version.evidence_id, populate_existing=True)
        if (
            binding is None or binding.evidence_id != version.evidence_id
            or binding.selection_fingerprint != version.selection_fingerprint
            or binding.source_generation != version.source_generation
            or evidence is None or evidence.source_raw_id != version.source_raw_id
            or evidence.raw_sha256 != version.raw_sha256
            or evidence.trade_date != version.trade_date
            or evidence.report_date != version.report_date
            or _source_phase(evidence.phase) != version_phase
        ):
            raise _identity_conflict()
        rows = list(session.scalars(
            select(CmeTotalCheck)
            .where(CmeTotalCheck.binding_id == version.binding_id)
            .order_by(CmeTotalCheck.expiry, CmeTotalCheck.side, CmeTotalCheck.field_code)
            .execution_options(populate_existing=True)
        ))
        if (
            not rows
            or {row.expiry for row in rows} != set(expiries)
            or any(row.evidence_id != version.evidence_id for row in rows)
        ):
            raise _identity_conflict()
        checks = [_total(row) for row in rows]

    source = CmeQualitySource(
        role="observation",
        binding_id=version.binding_id,
        evidence_id=version.evidence_id,
        source_raw_id=version.source_raw_id,
        raw_sha256=version.raw_sha256,
        selection_fingerprint=version.selection_fingerprint,
        source_generation=version.source_generation,
        trade_date=version.trade_date,
        report_date=version.report_date,
        source_phase=version_phase,
        retrieved_at=version.retrieved_at,
        available_at=version.available_at,
        persisted_at=version.persisted_at,
    )
    return CmeQualityContextV1(
        record_kind="observation",
        trade_date=day,
        snapshot_id=snapshot_id,
        source_phase=version_phase,
        sources=[source],
        total=CmeTotalContext(
            availability="provided" if version.binding_id is not None else "not_provided",
            reason="stored_binding_checks" if version.binding_id is not None else "binding_not_provided",
            checks=checks,
        ),
        expiry=CmeExpiryContext(
            availability="provided",
            inputs=[CmeExpiryModelInput(expiry_code=item, input_status="not_provided") for item in expiries],
        ),
        model=CmeModelRecord(availability="not_provided"),
        times=CmeQualityTimes(
            source_available_at=[version.available_at] if version.available_at else [],
            document_generated_at=document.generated_at,
            document_persisted_at=document.persisted_at,
        ),
    )


def get_options_quality_context(
    date_str: str,
    snapshot_id: str,
    record_kind: RecordKind,
    *,
    db: Session | None = None,
) -> CmeQualityContextV1 | None:
    """Read one exact saved context using an independent committed session."""

    day = _day(date_str)
    if not isinstance(snapshot_id, str) or not snapshot_id or snapshot_id != snapshot_id.strip():
        raise _identity_conflict()
    if record_kind not in ("research", "observation"):
        raise ValueError("record_kind must be research or observation")
    try:
        with _committed_reader(db) as session:
            if session is None:
                raise CmeOptionsReadError("database_unavailable")
            with session.no_autoflush:
                return (_research(session, day, snapshot_id) if record_kind == "research"
                        else _observation(session, day, snapshot_id))
    except CmeOptionsReadError:
        raise
    except CmeReadModelUnavailable as exc:
        raise CmeOptionsReadError(exc.reason) from None
    except ValidationError:
        raise CmeOptionsReadError("document_invalid") from None
    except SQLAlchemyError:
        raise CmeOptionsReadError("database_unavailable") from None
