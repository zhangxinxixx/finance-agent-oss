"""Pure external quote qualification; no clock, IO, or internal probabilities.

`verified_bindings` is a trust boundary: only the persistence adapter may fill
it after checking the registered source rows. Parser acceptance is never proof
of a primary platform quote. Decimal values use at most 18 decimal places and
18 integral digits, without rounding, before hashing or storage.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator


QUALIFICATION_VERSION = "external_odds.qualification.v1"


def decimal_value(value) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("boolean is not a decimal")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("invalid decimal") from exc
    if not number.is_finite():
        raise ValueError("nonfinite decimal")
    if number == 0:
        return Decimal(0)
    if number != 0 and (number.adjusted() > 17 or number.as_tuple().exponent < -100):
        raise ValueError("decimal exceeds bounded exact storage")
    # Formatting does not use Decimal's ambient precision (normalize does).
    text = format(number, "f")
    integer, _, fraction = text.lstrip("-").partition(".")
    if len(integer.lstrip("0")) > 18 or len(fraction.rstrip("0")) > 18:
        raise ValueError("decimal exceeds exact 18+18 digit storage")
    return Decimal(canonical_decimal(number))


def canonical_decimal(number: Decimal) -> str:
    text = format(number, "f")
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return "0" if number == 0 else text


Number = Annotated[Decimal, BeforeValidator(decimal_value)]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    @field_validator("*", mode="after")
    @classmethod
    def no_blank_or_trimmed_identifiers(cls, value, info):
        if info.field_name in {
            "original_text",
            "probability_raw",
            "outcome_label",
            "markdown_document",
            "json_document",
        }:
            if isinstance(value, str) and not value.strip():
                raise ValueError("text must be nonempty")
            return value
        if isinstance(value, str) and (not value.strip() or value != value.strip()):
            raise ValueError("text must be nonempty and must not silently trim")
        if isinstance(value, str) and info.field_name not in {
            "target_text",
            "source_url",
            "locator",
            "json_locator",
            "reason",
        }:
            bounded128 = {
                "parser_version",
                "result_version",
                "version",
                "platform_id",
                "time_basis",
                "quote_basis",
                "unit",
                "asset",
                "source_key",
                "field",
                "code",
                "settlement_rule_version",
            }
            if len(value) > (128 if info.field_name in bounded128 else 255):
                raise ValueError("text exceeds typed column length")
        return value


class Anchor(ContractModel):
    kind: Literal["figure", "json"]
    page_no: int | None = Field(default=None, ge=1, strict=True)
    figure_id: str | None = None
    bbox: tuple[Number, Number, Number, Number] | None = None
    json_locator: str | None = None

    @model_validator(mode="after")
    def precise_anchor(self):
        if self.kind == "json":
            if not self.json_locator or any(x is not None for x in (self.page_no, self.figure_id, self.bbox)):
                raise ValueError("JSON anchor requires locator, never a Reportory card as a page")
        elif not self.figure_id or self.json_locator is not None:
            raise ValueError("figure anchor requires figure_id")
        if self.bbox and (
            self.bbox[0] < 0 or self.bbox[1] < 0 or self.bbox[2] <= self.bbox[0] or self.bbox[3] <= self.bbox[1]
        ):
            raise ValueError("invalid bbox")
        return self


class FieldOrigin(ContractModel):
    field: str
    binding_id: str
    locator: str


class OddsPoint(ContractModel):
    point_id: str
    item_id: str
    panel_id: str
    asset: str
    event: str
    predicate: str
    target_numeric: Number | None = None
    target_text: str | None = None
    unit: str | None = None
    horizon_start: date | None = None
    horizon_end: date | None = None
    probability: Number = Field(ge=0, le=1)
    probability_raw: str
    probability_semantics: str
    extraction_status: Literal["accepted", "needs_review", "rejected"]
    extraction_confidence: Number = Field(ge=0, le=1)
    original_text: str
    outcome_label: str | None = None
    direction: Literal["up", "down", "neutral", "event"] | None = None
    # None means unavailable; () means extraction explicitly reported no flags.
    validation_flags: tuple[str, ...] | None = None
    anchor: Anchor
    platform_id: str | None = None
    contract_id: str | None = None
    outcome_id: str | None = None
    settlement_rule_version: str | None = None
    settlement_rule_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    quote_basis: str | None = None
    quote_observed_at: datetime | None = None
    time_basis: str | None = None
    quote_origin: Literal["secondary_report", "primary_quote", "unproven"] = "secondary_report"
    set_id: str | None = None
    mutually_exclusive: bool | None = Field(default=None, strict=True)
    exhaustive: bool | None = Field(default=None, strict=True)
    expected_outcomes: tuple[str, ...] | None = None
    bid: Number | None = Field(default=None, ge=0, le=1)
    ask: Number | None = Field(default=None, ge=0, le=1)
    volume: Number | None = Field(default=None, ge=0)
    liquidity: Number | None = Field(default=None, ge=0)
    field_origins: tuple[FieldOrigin, ...] = ()

    @field_validator("quote_observed_at")
    @classmethod
    def aware_quote(cls, value):
        if value is not None:
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("independent quote time must be aware")
            return value.astimezone(UTC)
        return value

    @model_validator(mode="after")
    def coherent_point(self):
        if self.validation_flags is not None and (
            len(self.validation_flags) > 128
            or any(not f.strip() or f != f.strip() or len(f) > 255 for f in self.validation_flags)
        ):
            raise ValueError("invalid extraction validation flags")
        if self.target_numeric is not None and self.target_text is not None:
            raise ValueError("target is numeric OR text")
        if self.horizon_start and self.horizon_end and self.horizon_start > self.horizon_end:
            raise ValueError("reversed horizon")
        if len({o.field for o in self.field_origins}) != len(self.field_origins):
            raise ValueError("duplicate field origin")
        if self.expected_outcomes is not None and (
            not self.expected_outcomes
            or len(set(self.expected_outcomes)) != len(self.expected_outcomes)
            or any(not x.strip() or x != x.strip() or len(x) > 255 for x in self.expected_outcomes)
        ):
            raise ValueError("invalid expected outcomes")
        return self


class QualificationPolicy(ContractModel):
    version: str
    evidence_binding_id: str | None = None
    max_spread: Number | None = Field(default=None, ge=0, le=1)
    min_liquidity: Number | None = Field(default=None, ge=0)
    sum_tolerance: Number | None = Field(default=None, ge=0, lt=1)


class VerifiedBinding(ContractModel):
    binding_id: str
    source_key: str
    role: Literal["report", "primary_quote", "qualification_rule"]


class QualificationCheck(ContractModel):
    point_id: str
    code: str
    status: Literal["pass", "unknown", "reject"]
    reason: str
    version: str = QUALIFICATION_VERSION


class Qualification(ContractModel):
    point_id: str
    point_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    readable: bool
    eligibility: Literal["eligible", "unknown", "rejected"]
    signature: str | None
    checks: tuple[QualificationCheck, ...]


def canonical_json(value) -> str:
    def encode(item):
        if isinstance(item, Decimal):
            return canonical_decimal(item)
        if isinstance(item, datetime):
            if item.tzinfo is None or item.utcoffset() is None:
                raise ValueError("aware timestamp required")
            return item.astimezone(UTC).isoformat()
        if isinstance(item, date):
            return item.isoformat()
        if isinstance(item, BaseModel):
            return item.model_dump()
        raise TypeError(type(item).__name__)

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=encode, allow_nan=False)


def content_hash(value) -> str:
    return sha256(canonical_json(value).encode()).hexdigest()


def point_content_hash(point: OddsPoint) -> str:
    payload = point.model_dump()
    payload["field_origins"] = sorted(payload["field_origins"], key=lambda o: o["field"])
    return content_hash(payload)


SIGNATURE_FIELDS = (
    "platform_id",
    "contract_id",
    "outcome_id",
    "settlement_rule_version",
    "settlement_rule_hash",
    "quote_basis",
    "time_basis",
    "asset",
    "event",
    "predicate",
    "target_numeric",
    "target_text",
    "unit",
    "horizon_start",
    "horizon_end",
    "probability_semantics",
)
PRIMARY_FIELDS = (
    "asset",
    "event",
    "predicate",
    "target_numeric",
    "target_text",
    "unit",
    "horizon_start",
    "horizon_end",
    "probability_semantics",
    "platform_id",
    "contract_id",
    "outcome_id",
    "quote_basis",
    "quote_observed_at",
    "time_basis",
    "probability",
    "bid",
    "ask",
    "liquidity",
    "volume",
    "set_id",
    "mutually_exclusive",
    "exhaustive",
    "expected_outcomes",
)


def qualify_points(
    points: tuple[OddsPoint, ...], policy: QualificationPolicy, *, verified_bindings: tuple[VerifiedBinding, ...] = ()
) -> tuple[Qualification, ...]:
    """Return raw readability and independent line eligibility, fail closed."""
    points = tuple(OddsPoint.model_validate(p) for p in points)
    policy = QualificationPolicy.model_validate(policy)
    bindings = {b.binding_id: VerifiedBinding.model_validate(b) for b in verified_bindings}
    if len({p.point_id for p in points}) != len(points):
        raise ValueError("duplicate occurrence point_id")
    results = []
    for p in points:
        checks = []

        def check(code, status, reason):
            checks.append(QualificationCheck(point_id=p.point_id, code=code, status=status, reason=reason))

        readable = p.extraction_status != "rejected"
        check("extraction", "pass" if p.extraction_status == "accepted" else "unknown", p.extraction_status)
        complete = all(
            getattr(p, f) is not None
            for f in (
                "platform_id",
                "contract_id",
                "outcome_id",
                "quote_basis",
                "time_basis",
                "quote_observed_at",
                "horizon_end",
                "unit",
            )
        ) and (p.settlement_rule_hash is not None or p.settlement_rule_version is not None)
        check(
            "contract_identity",
            "pass" if complete else "unknown",
            "exact_contract_and_quote_time" if complete else "missing_contract_rule_or_independent_quote_time",
        )
        required = tuple(
            f
            for f in (*PRIMARY_FIELDS, "settlement_rule_hash" if p.settlement_rule_hash else "settlement_rule_version")
            if getattr(p, f) is not None
        )
        origins = {o.field: bindings.get(o.binding_id) for o in p.field_origins}
        primary = p.quote_origin == "primary_quote" and all(
            origins.get(f) is not None
            and origins[f].role == "primary_quote"
            and origins[f].source_key == p.platform_id
            and not origins[f].source_key.lower().startswith("jin10")
            for f in required
        )
        check(
            "primary_evidence",
            "pass" if primary else "unknown",
            "registered_primary_field_origins" if primary else "secondary_or_unproven_quote",
        )
        policy_binding = bindings.get(policy.evidence_binding_id)
        policy_known = (
            policy_binding is not None
            and policy_binding.role == "qualification_rule"
            and all(x is not None for x in (policy.max_spread, policy.min_liquidity, policy.sum_tolerance))
        )
        check(
            "policy",
            "pass" if policy_known else "unknown",
            "explicit_registered_thresholds" if policy_known else "threshold_or_rule_evidence_missing",
        )
        if p.bid is not None and p.ask is not None and p.bid > p.ask:
            check("spread", "reject", "crossed_quote")
        elif p.bid is None or p.ask is None or policy.max_spread is None:
            check("spread", "unknown", "spread_or_threshold_missing")
        else:
            with localcontext() as ctx:
                ctx.prec = 80
                wide = p.ask - p.bid > policy.max_spread
            check(
                "spread",
                "reject" if wide else "pass",
                "spread_exceeds_explicit_limit" if wide else "spread_within_limit",
            )
        if p.liquidity is None or policy.min_liquidity is None:
            check("liquidity", "unknown", "liquidity_or_threshold_missing")
        else:
            low = p.liquidity < policy.min_liquidity
            check("liquidity", "reject" if low else "pass", "below_explicit_minimum" if low else "sufficient")
        members = [
            m
            for m in points
            if m.set_id == p.set_id
            and m.platform_id == p.platform_id
            and m.contract_id == p.contract_id
            and m.quote_observed_at == p.quote_observed_at
        ]
        complete_set = (
            p.set_id is not None
            and p.mutually_exclusive is True
            and p.exhaustive is True
            and p.expected_outcomes is not None
            and {m.outcome_id for m in members} == set(p.expected_outcomes)
            and len(members) == len(p.expected_outcomes)
            and all(
                m.mutually_exclusive is True
                and m.exhaustive is True
                and m.expected_outcomes == p.expected_outcomes
                and all(
                    getattr(m, f) == getattr(p, f)
                    for f in ("quote_basis", "time_basis", "settlement_rule_version", "settlement_rule_hash")
                )
                for m in members
            )
        )
        with localcontext() as ctx:
            ctx.prec = 80
            total = sum((m.probability for m in members), Decimal(0))
            overflow = p.mutually_exclusive is True and total > 1
            sum_ok = policy.sum_tolerance is not None and abs(total - 1) <= policy.sum_tolerance
        if overflow:
            check("outcome_set", "reject", "mutually_exclusive_sum_above_one")
        elif not complete_set or policy.sum_tolerance is None:
            check("outcome_set", "unknown", "complete_exhaustive_set_unproven")
        else:
            check(
                "outcome_set",
                "pass" if sum_ok else "reject",
                "complete_sum" if sum_ok else "complete_sum_outside_explicit_tolerance",
            )
        eligibility = (
            "rejected"
            if any(c.status == "reject" for c in checks)
            else "unknown"
            if any(c.status == "unknown" for c in checks)
            else "eligible"
        )
        signature = content_hash({f: getattr(p, f) for f in SIGNATURE_FIELDS}) if eligibility == "eligible" else None
        results.append(
            Qualification(
                point_id=p.point_id,
                point_hash=point_content_hash(p),
                readable=readable,
                eligibility=eligibility,
                signature=signature,
                checks=tuple(checks),
            )
        )
    # A set's completeness proof includes all members' qualification, not just
    # the member whose probability the consumer happens to request.
    blocked_sets = {
        (p.platform_id, p.contract_id, p.set_id, p.quote_observed_at)
        for p, q in zip(points, results)
        if q.eligibility != "eligible"
    }
    final = []
    for p, q in zip(points, results):
        if (
            q.eligibility == "eligible"
            and (p.platform_id, p.contract_id, p.set_id, p.quote_observed_at) in blocked_sets
        ):
            c = QualificationCheck(
                point_id=p.point_id, code="set_members", status="unknown", reason="set_member_unqualified"
            )
            q = q.model_copy(update={"eligibility": "unknown", "signature": None, "checks": (*q.checks, c)})
        final.append(q)
    return tuple(final)


def validate_comparison(
    previous: OddsPoint,
    current: OddsPoint,
    previous_qualification: Qualification,
    current_qualification: Qualification,
    change_pp,
) -> Decimal:
    """Validate a precomputed backend delta; never adopt a delta from a reader."""
    previous = OddsPoint.model_validate(previous)
    current = OddsPoint.model_validate(current)
    previous_qualification = Qualification.model_validate(previous_qualification)
    current_qualification = Qualification.model_validate(current_qualification)
    if (
        previous_qualification.point_id != previous.point_id
        or current_qualification.point_id != current.point_id
        or previous_qualification.eligibility != "eligible"
        or current_qualification.eligibility != "eligible"
        or not previous_qualification.signature
        or previous_qualification.signature != current_qualification.signature
        or previous_qualification.point_hash != point_content_hash(previous)
        or current_qualification.point_hash != point_content_hash(current)
        or previous_qualification.signature != content_hash({f: getattr(previous, f) for f in SIGNATURE_FIELDS})
        or current_qualification.signature != content_hash({f: getattr(current, f) for f in SIGNATURE_FIELDS})
    ):
        raise ValueError("comparison requires qualified identical platform/contract/outcome/rules/basis")
    if (
        previous.quote_observed_at is None
        or current.quote_observed_at is None
        or previous.quote_observed_at >= current.quote_observed_at
    ):
        raise ValueError("comparison quote times must increase independently")
    supplied = decimal_value(change_pp)
    with localcontext() as ctx:
        ctx.prec = 80
        expected = (current.probability - previous.probability) * 100
    if supplied != expected:
        raise ValueError("change_pp does not equal fraction difference * 100")
    return supplied
