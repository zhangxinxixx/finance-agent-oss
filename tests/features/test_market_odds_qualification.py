from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from apps.features.market_odds.qualification import (
    Anchor,
    OddsPoint,
    PRIMARY_FIELDS,
    QualificationPolicy,
    VerifiedBinding,
    canonical_json,
    content_hash,
    decimal_value,
    qualify_points,
    validate_comparison,
)

NOW = datetime(2026, 11, 3, 1, tzinfo=UTC)


def point(**updates):
    values = dict(
        point_id="occurrence-1",
        item_id="legacy-1",
        panel_id="panel-1",
        asset="XAUUSD",
        event="price_level",
        predicate="above",
        target_numeric="3000",
        unit="USD_per_oz",
        horizon_end="2026-12-31",
        probability="0.6",
        probability_raw="60%",
        probability_semantics="settlement_outcome",
        extraction_status="accepted",
        extraction_confidence="0.9",
        original_text="  原文：概率60%\n",
        anchor={"kind": "json", "json_locator": "/cards/0/rows/0"},
    )
    values.update(updates)
    return OddsPoint(**values)


def policy(**updates):
    return QualificationPolicy(
        **dict(
            version="platform-rules.v1",
            evidence_binding_id="rule",
            max_spread="0.1",
            min_liquidity="10",
            sum_tolerance="0.001",
            **updates,
        )
    )


def primary_set(observed=NOW, **updates):
    values = dict(
        platform_id="test_platform",
        contract_id="contract-1",
        settlement_rule_version="settlement.v1",
        quote_basis="last_trade_fraction",
        time_basis="UTC_exchange_observation",
        quote_observed_at=observed,
        quote_origin="primary_quote",
        set_id="yes-no",
        mutually_exclusive=True,
        exhaustive=True,
        expected_outcomes=("yes", "no"),
        bid="0.55",
        ask="0.6",
        volume="100",
        liquidity="50",
        field_origins=tuple(
            {"field": f, "binding_id": "quote", "locator": f"/quotes/{f}"}
            for f in (*PRIMARY_FIELDS, "settlement_rule_version")
        ),
    )
    values.update(updates)
    return (
        point(**{**values, "point_id": "yes", "outcome_id": "yes"}),
        point(**{**values, "point_id": "no", "outcome_id": "no", "probability": "0.4", "probability_raw": "40%"}),
    )


VERIFIED = (
    VerifiedBinding(binding_id="quote", source_key="test_platform", role="primary_quote"),
    VerifiedBinding(binding_id="rule", source_key="test_platform", role="qualification_rule"),
)


def test_original_display_fields_do_not_invent_missing_values_or_grant_qualification():
    raw = point()
    assert raw.outcome_label is raw.direction is raw.validation_flags is None
    displayed = point(outcome_label="Above 3000", direction="up", validation_flags=("unproven_source",))
    assert qualify_points((displayed,), policy())[0].eligibility == "unknown"
    assert content_hash(raw) != content_hash(displayed)
    assert content_hash(raw) != content_hash(point(validation_flags=()))


@pytest.mark.parametrize(
    "updates",
    [
        {"direction": "bullish"},
        {"validation_flags": ("",)},
        {"validation_flags": (" trimmed",)},
        {"validation_flags": ("x" * 256,)},
        {"validation_flags": ("flag",) * 129},
    ],
)
def test_display_fields_keep_typed_limits(updates):
    with pytest.raises(ValueError):
        point(**updates)


def test_secondary_readable_never_quote_qualified():
    (q,) = qualify_points((point(),), policy(), verified_bindings=VERIFIED)
    assert q.readable and q.eligibility == "unknown" and q.signature is None
    assert {c.code for c in q.checks if c.status == "unknown"} >= {
        "contract_identity",
        "primary_evidence",
        "outcome_set",
    }


@pytest.mark.parametrize("value", ["1.176", "-0.1", "NaN", "Infinity", True, "0.1234567890123456789", "1e100000"])
def test_probability_is_exact_finite_fraction(value):
    with pytest.raises((ValidationError, ValueError)):
        point(probability=value)


def test_decimal_canonicalization_no_precision_hash_collision():
    assert content_hash(point(probability="0.6")) == content_hash(point(probability="0.600000000000000000"))
    assert content_hash(point(probability="0.123456789012345678")) != content_hash(
        point(probability="0.123456789012345679")
    )
    assert decimal_value("999999999999999999.999999999999999999") == Decimal("999999999999999999.999999999999999999")
    assert "原文" in canonical_json(point())


def test_complete_primary_quotes_qualify_with_registered_explicit_rules():
    qs = qualify_points(primary_set(), policy(), verified_bindings=VERIFIED)
    assert all(q.readable and q.eligibility == "eligible" and q.signature for q in qs)


@pytest.mark.parametrize(
    "field,value",
    [
        ("quote_observed_at", None),
        ("settlement_rule_version", None),
        ("platform_id", None),
        ("contract_id", None),
        ("outcome_id", None),
        ("time_basis", None),
        ("quote_origin", "secondary_report"),
        ("expected_outcomes", None),
        ("exhaustive", None),
        ("mutually_exclusive", None),
    ],
)
def test_missing_or_secondary_qualification_is_unknown(field, value):
    points = tuple(OddsPoint.model_validate({**p.model_dump(), field: value}) for p in primary_set())
    qs = qualify_points(points, policy(), verified_bindings=VERIFIED)
    assert all(q.eligibility == "unknown" and q.signature is None for q in qs)


def test_missing_thresholds_or_primary_field_origins_never_guess():
    for pol in (
        QualificationPolicy(version="unknown"),
        policy().model_copy(update={"max_spread": None}),
        policy().model_copy(update={"min_liquidity": None}),
        policy().model_copy(update={"sum_tolerance": None}),
    ):
        assert all(q.eligibility == "unknown" for q in qualify_points(primary_set(), pol, verified_bindings=VERIFIED))
    assert all(q.eligibility == "unknown" for q in qualify_points(primary_set(), policy()))
    assert all(
        q.eligibility == "unknown"
        for q in qualify_points(primary_set(field_origins=()), policy(), verified_bindings=VERIFIED)
    )


def test_117_6_percent_mutually_exclusive_set_rejects_every_member():
    a, b = primary_set()
    b = b.model_copy(update={"probability": Decimal("0.576")})
    qs = qualify_points((a, b), policy(), verified_bindings=VERIFIED)
    assert all(q.eligibility == "rejected" and q.signature is None for q in qs)
    assert all(any(c.reason == "mutually_exclusive_sum_above_one" for c in q.checks) for q in qs)


@pytest.mark.parametrize(
    "updates,reason",
    [
        ({"bid": "0.1", "ask": "0.8"}, "spread_exceeds_explicit_limit"),
        ({"bid": "0.8", "ask": "0.1"}, "crossed_quote"),
        ({"liquidity": "1"}, "below_explicit_minimum"),
    ],
)
def test_explicit_market_quality_rejections(updates, reason):
    qs = qualify_points(primary_set(**updates), policy(), verified_bindings=VERIFIED)
    assert all(q.eligibility == "rejected" and any(c.reason == reason for c in q.checks) for q in qs)


def test_incomplete_set_and_unqualified_member_block_whole_set():
    a, b = primary_set()
    assert qualify_points((a,), policy(), verified_bindings=VERIFIED)[0].eligibility == "unknown"
    qs = qualify_points(
        (a, b.model_copy(update={"quote_origin": "secondary_report"})), policy(), verified_bindings=VERIFIED
    )
    assert all(q.eligibility == "unknown" for q in qs)


def test_comparison_signature_and_fraction_delta():
    old = primary_set()
    new = tuple(
        p.model_copy(update={"probability": Decimal("0.65") if p.outcome_id == "yes" else Decimal("0.35")})
        for p in primary_set(NOW + timedelta(hours=1))
    )
    oq = qualify_points(old, policy(), verified_bindings=VERIFIED)
    nq = qualify_points(new, policy(), verified_bindings=VERIFIED)
    assert validate_comparison(old[0], new[0], oq[0], nq[0], "5") == 5
    with pytest.raises(ValueError, match="fraction difference"):
        validate_comparison(old[0], new[0], oq[0], nq[0], "0.05")
    for field, value in (
        ("platform_id", "other"),
        ("contract_id", "contract-2"),
        ("time_basis", "article_time"),
        ("quote_basis", "mid"),
        ("outcome_id", "no"),
        ("settlement_rule_version", "settlement.v2"),
    ):
        changed = tuple(p.model_copy(update={field: value}) for p in new)
        cq = qualify_points(changed, policy(), verified_bindings=VERIFIED)
        with pytest.raises(ValueError):
            validate_comparison(old[0], changed[0], oq[0], cq[0], "5")
    with pytest.raises(ValueError, match="times must increase"):
        validate_comparison(old[0], old[0], oq[0], oq[0], "0")


def test_json_card_is_not_image_page_and_original_is_preserved():
    assert point().anchor.page_no is None
    assert point().original_text.startswith("  ")
    with pytest.raises(ValidationError, match="Reportory"):
        Anchor(kind="json", json_locator="/cards/5", page_no=6)
    with pytest.raises(ValidationError):
        Anchor(kind="figure", figure_id="fig", bbox=(5, 1, 2, 3))
    with pytest.raises(ValidationError):
        point(point_id=" accidental-trim")


def test_quote_timestamp_requires_timezone():
    with pytest.raises(ValidationError, match="must be aware"):
        point(quote_observed_at="2026-11-03T00:00:00")


def test_qualification_cannot_be_reused_for_modified_point_values():
    before = primary_set()
    after = primary_set(NOW + timedelta(hours=1))
    bq = qualify_points(before, policy(), verified_bindings=VERIFIED)
    aq = qualify_points(after, policy(), verified_bindings=VERIFIED)
    changed = after[0].model_copy(update={"bid": Decimal("0.01"), "ask": Decimal("0.99")})
    with pytest.raises(ValueError, match="qualified identical"):
        validate_comparison(before[0], changed, bq[0], aq[0], "0")


def test_instance_validation_cannot_bypass_probability_invariants():
    malformed = primary_set()[0].model_copy(update={"probability": Decimal("1.176")})
    with pytest.raises(ValidationError):
        qualify_points((malformed,), policy(), verified_bindings=VERIFIED)
