from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal as D, localcontext

import pytest
from pydantic import TypeAdapter

from apps.analysis.strategy.intraday_v1.clock_and_day import evaluate_event_window, resolve_strategy_day
from apps.analysis.strategy.intraday_v1.direction_arbiter import H1State, H1Transition, H4State, arbitrate_direction
from apps.analysis.strategy.intraday_v1.execution_math import (
    RuleParams,
    compute_cash_risk_usd,
    compute_rr,
    compute_stop_price,
    compute_worst_acceptable_price,
    evaluate_intraday_range_extension,
    evaluate_live_quote_against_setup,
)
from apps.analysis.strategy.intraday_v1.handoff_and_position import settle_previous_opportunities
from apps.analysis.strategy.intraday_v1.playbooks import Opportunity, evaluate_playbooks, mapped_option_levels, opportunity_id
from apps.features.options.spot_option_map import build_spot_option_price_map
from apps.features.research.level_lifecycle import evaluate_level_interactions

AS_OF = datetime(2026, 12, 7, 13, tzinfo=UTC)
M15 = timedelta(minutes=15)
DAY = resolve_strategy_day(AS_OF)
H1_LONG = H1State("UPTREND_PROTECTED", D(3475), protected_direction="long")
LONG = arbitrate_direction("BULLISH", H4State("BULLISH"), H1_LONG)


def bar(minutes, opening, high, low, close, period=15):
    end = AS_OF + timedelta(minutes=minutes)
    return {
        "open_time": end - timedelta(minutes=period),
        "close_at": end,
        "open": opening,
        "high": high,
        "low": low,
        "close": close,
    }


def level(name, low, high=None, role="target"):
    return {
        "level_id": name,
        "zone_low": D(low),
        "zone_high": D(high if high is not None else low),
        "initial_role": role,
        "reference_price": D(3503),
        "published_at": AS_OF - 6 * M15,
    }


def structure_level(name, extreme, edge, role):
    return {
        **level(name, extreme, role=role),
        "s1_body_edge": D(edge),
        "s1_candle_close_at": AS_OF - timedelta(hours=4),
    }


def build(bars, levels, *, decision=LONG, cutoff=AS_OF, **kwargs):
    lifecycle = evaluate_level_interactions(levels, bars, cutoff)
    return evaluate_playbooks(DAY, decision, bars, (), lifecycle, cutoff, atr14_15m=D(5), **kwargs)


def test_spec_benchmarks_and_fixed_decimal_arithmetic():
    with localcontext() as context:
        context.prec, context.rounding = 50, ROUND_HALF_EVEN
        expected_edge = D(28) / D(17)
        expected_missed = D(26) / D(19)
    low, high, stop, tp1 = map(D, ("3608.00", "3612.00", "3595.00", "3640.00"))
    with localcontext() as context:
        context.prec, context.rounding = 5, ROUND_DOWN
        worst = compute_worst_acceptable_price("long", low, high, stop, tp1)
        assert worst == D("3612.00")
        quotes = [
            evaluate_live_quote_against_setup("long", low, high, worst, stop, tp1, D(spot), True)
            for spot in (3610, 3612, 3614)
        ]
        assert [quote.live_rr for quote in quotes] == [D("2.00"), expected_edge, expected_missed]
        assert [quote.price_status for quote in quotes] == [
            "CANDIDATE_ACTIONABLE",
            "CANDIDATE_ACTIONABLE",
            "PATTERN_CONFIRMED_PRICE_MISSED",
        ]
        assert [quote.priority_2r for quote in quotes] == [True, False, False]
        assert compute_worst_acceptable_price("long", D(3500), D(3520), D(3490), D(3530)) == D("3506.00")
    assert quotes[1].live_rr.quantize(D("0.01")) == D("1.65")
    assert quotes[2].live_rr.quantize(D("0.01")) == D("1.37")


def test_short_cost_stop_cap_and_risk():
    cost = RuleParams(estimated_cost_usd_per_oz=D("2.50"))
    worst = compute_worst_acceptable_price("short", D(3475), D(3500), D(3510), D(3470), cost)
    assert worst == D("3495")
    quote = evaluate_live_quote_against_setup("short", D(3475), D(3500), worst, D(3510), D(3470), D(3495), True, cost)
    assert quote.live_rr == D("1.50") and quote.price_status == "CANDIDATE_ACTIONABLE"
    assert compute_worst_acceptable_price("long", D(3520), D(3530), D(3499), D(3600)) is None
    missed = evaluate_live_quote_against_setup("long", D(3500), D(3525), D(3525), D(3500), D(3600), D(3521), True)
    assert missed.stop_distance_usd == D(21) and missed.price_status == "PATTERN_CONFIRMED_PRICE_MISSED"
    assert compute_stop_price("long", D(3490), D(3)) == D("3489.50")
    assert compute_stop_price("short", D(3510), D(8)) == D("3510.80")
    assert compute_rr("short", D(3500), D(3500), D(3480)) is None
    assert compute_cash_risk_usd(D(3610), D(3595), D("2.5")) == D("37.50")
    assert compute_cash_risk_usd(D(3610), D(3595), D("2.5"), D("1.00")) == D("40.00")
    with pytest.raises(ValueError, match="nonnegative"):
        RuleParams(estimated_cost_usd_per_oz=D("-0.01"))


def test_range_extension_and_missing_atr():
    assert evaluate_intraday_range_extension(D(3539), D(3500), D(30)) == (False, D("1.30"))
    assert evaluate_intraday_range_extension(D(3542), D(3500), D(30)) == (True, D("1.40"))
    assert evaluate_intraday_range_extension(D(3542), D(3500), None) == (False, None)


def test_s1_rejection_uses_next_untraversed_target_ranks_two_and_does_not_mutate_input():
    m15 = [bar(-15, 3515, 3516, 3510, 3514), bar(0, 3510, 3515, 3508, 3513)]
    anchors = [structure_level(f"support-{index}", 3508, 3510, "support") for index in range(3)]
    next_wall = level("unspent", 3540)
    consumed = level("spent", 3518)
    first_touch = bar(-30, 3514, 3523, 3514, 3521)
    lifecycle = evaluate_level_interactions([*anchors, next_wall, consumed], [first_touch, *m15], AS_OF)
    assert [item["level_id"] for item in lifecycle["traversed_levels"]] == ["spent"]
    inputs = deepcopy((m15, lifecycle))
    result = evaluate_playbooks(DAY, LONG, m15, (), lifecycle, AS_OF, atr14_15m=D(5), ema26_15m=D(3511))
    assert (m15, lifecycle) == inputs
    assert len(result.candidates) == 2 and len({item.opportunity_id for item in result.candidates}) == 2
    assert [item.role_rank for item in result.candidates] == ["primary", "secondary"]
    assert all(item.primary_strategy == "S1" and item.tp1_price == D(3540) for item in result.candidates)
    assert result.candidates[0].stop_price == D("3507.50")
    assert result.candidates[0].ema26_15m == D(3511)


def breakout_bars():
    return [
        bar(-75, 3495, 3497, 3493, 3496),
        bar(-60, 3495, 3496, 3492, 3494),
        bar(-45, 3494, 3495, "3490.50", 3493),
        bar(-30, 3494, 3498, 3493, 3496),
        bar(-15, 3497, 3500, 3495, 3499),
        bar(0, 3499, 3508, 3498, 3504),
    ]


@pytest.mark.parametrize("reclaim", [False, True])
def test_s2_first_retest_and_s3_reclaim_share_the_same_opportunity(reclaim):
    m15 = breakout_bars()
    levels = [level("break", 3499, 3500, "resistance"), level("next", 3530)]
    (s2,) = build(m15, levels).candidates
    assert s2.primary_strategy == "S2" and s2.worst_acceptable_price == D("3506.00")
    assert s2.opportunity_id == opportunity_id(DAY, "break", "long")
    if reclaim:
        m15.append(bar(15, 3504, 3506, "3498.75", 3501))
        as_of = AS_OF + M15
        settled = settle_previous_opportunities(
            (s2,),
            m15,
            (),
            H1_LONG,
            evaluate_event_window(as_of, ()),
            as_of,
            atr14_15m=D(5),
        )
        (migrated,) = settled.opportunities
        assert migrated.opportunity_id == s2.opportunity_id
        assert migrated.primary_strategy == "S2" and migrated.confirmation_strategy == "S3"
        result = build(m15, levels, cutoff=as_of, previous_opportunities=settled.opportunities)
        assert result.candidates == (migrated,)
        five = [
            bar(20, 3502, 3503, "3499.25", 3501, 5),
            bar(25, 3501, 3504, "3500.50", 3503, 5),
            bar(30, 3503, 3504, "3499.75", 3501, 5),
            bar(35, 3502, 3506, 3501, 3505, 5),
        ]
        prior = (migrated,)
    else:
        five = [bar(5, 3502, 3503, 3500, 3501, 5), bar(10, 3501, 3505, 3501, 3504, 5)]
        prior = (s2,)
    as_of = five[-1]["close_at"]
    result = settle_previous_opportunities(prior, m15, five, H1_LONG, evaluate_event_window(as_of, ()), as_of)
    assert result.opportunities[0].lifecycle_status == "TRIGGERED"
    assert result.opened_positions[0].opportunity_id == s2.opportunity_id


def test_s3_and_s4_use_same_reclaim_with_different_permissions_and_targets():
    m15 = [bar(-15, 3507, 3510, 3503, 3506), bar(0, 3505, 3508, 3497, 3503)]
    levels = [level("range-floor", 3500, 3502, "support"), level("upper", 3540)]
    (trend,) = build(m15, levels).candidates
    assert trend.primary_strategy == "S3" and trend.tp1_price == D(3540)
    h1 = H1State("BOUNDED_RANGE", h1_range_bounds=(D(3500), D(3540)))
    neutral = arbitrate_direction("NEUTRAL", H4State(), h1, D(3501))
    (edge,) = build(m15, levels, decision=neutral).candidates
    assert edge.primary_strategy == "S4" and edge.tp1_price == D(3520) and edge.tp2_price == D(3540)
    (edge_with_wall,) = build(m15, [*levels, level("internal", 3513)], decision=neutral).candidates
    assert edge_with_wall.tp1_price == D(3513)
    no_trade = arbitrate_direction("CONFLICTED", H4State(), h1, D(3501))
    result = build(m15, levels, decision=no_trade)
    assert result.candidates == ()
    assert [(item.strategy, item.direction) for item in result.market_observations] == [("S3", "long")]


def test_s4_suppressed_in_event_window_and_confirmation_requires_visible_closed_bar():
    m15 = [bar(-15, 3507, 3510, 3503, 3506), bar(0, 3505, 3508, 3497, 3503)]
    levels = [level("range-floor", 3500, 3502, "support"), level("upper", 3540)]
    low = H1State("BOUNDED_RANGE", h1_range_bounds=(D(3500), D(3540)))
    decision = arbitrate_direction("NEUTRAL", H4State(), low, D(3501))
    pause = evaluate_event_window(AS_OF, [{"event_time": AS_OF + timedelta(minutes=30)}])
    assert build(m15, levels, decision=decision, event_window=pause).candidates == ()
    for patch in ({"available_at": AS_OF + timedelta(seconds=1)}, {"is_closed": False}):
        assert build([m15[0], {**m15[1], **patch}], levels, decision=decision).candidates == ()


def test_t03_spot_map_is_consumed_without_promoting_gc_or_gamma_to_target():
    m15 = breakout_bars()
    options_data = {
        "edition": "PRELIMINARY",
        "option_expiry": "DEC26",
        "underlying_gc_contract": "GCZ26",
        "price_context": {"report_p0": "3500", "report_p0_timestamp": (AS_OF - M15).isoformat()},
        "key_levels": [{"strike": "3535", "role": "call_wall", "expiry_scope": "DEC26"}],
        "gamma_summary": {"gamma_zero": "3520"},
    }
    reference = bar(-15, 3490, 3490, 3490, 3490, 5)
    mapped = build_spot_option_price_map(options_data, (reference,), AS_OF)
    assert mapped_option_levels(mapped, AS_OF - M15)[0]["zone_low"] == D(3523)
    assert mapped["estimated_gamma"]["gamma_flip_spot_proxy"] == D(3510)
    levels = [level("break", 3499, 3500, "resistance")]
    (setup,) = build(m15, levels, option_price_map=mapped, option_map_available_at=AS_OF - M15).candidates
    assert setup.tp1_price == D(3523)
    unmapped = build_spot_option_price_map(options_data, (), AS_OF)
    assert build(m15, levels, option_price_map=unmapped, option_map_available_at=AS_OF).candidates == ()


@pytest.mark.parametrize(
    ("macro", "regime", "strategy"),
    [
        ("BULLISH", H1_LONG, "S3"),
        ("NEUTRAL", H1State("BOUNDED_RANGE", h1_range_bounds=(D(3500), D(3540))), "S4"),
    ],
)
def test_reclaim_playbooks_require_two_independent_post_confirmation_tests(macro, regime, strategy):
    m15 = [bar(-15, 3507, 3510, 3503, 3506), bar(0, 3505, 3508, 3497, 3503)]
    levels = [level("range-floor", 3500, 3502, "support"), level("upper", 3540)]
    decision = arbitrate_direction(macro, H4State(), regime, D(3501))
    (setup,) = build(m15, levels, decision=decision).candidates
    assert setup.primary_strategy == strategy
    five = [
        bar(0, 3503, 3504, 3500, 3501, 5),
        bar(5, 3502, 3503, "3500.25", 3501, 5),
        bar(10, 3503, 3505, 3503, 3504, 5),
        bar(15, 3503, 3504, "3501.25", 3503, 5),
        bar(20, 3503, 3507, 3503, "3505.50", 5),
    ]
    before_trigger = five[-2]["close_at"]
    first = settle_previous_opportunities(
        (setup,),
        m15,
        five,
        regime,
        evaluate_event_window(before_trigger, ()),
        before_trigger,
    )
    assert first.opened_positions == () and first.opportunities[0].micro.phase == "READY"
    trigger = five[-1]["close_at"]
    second = settle_previous_opportunities(
        first.opportunities, m15, five, regime, evaluate_event_window(trigger, ()), trigger
    )
    assert second.opportunities[0].lifecycle_status == "TRIGGERED"
    assert second.opened_positions[0].entry_price == D("3505.50")


def test_models_decimal_rejects_float_and_bool():
    from apps.analysis.strategy.intraday_v1.models import decimal

    assert decimal(D("3610.50")) == D("3610.50")
    assert decimal("3610.50") == D("3610.50")
    assert decimal(3610) == D(3610)
    with pytest.raises(TypeError):
        decimal(0.1 + 0.2)
    with pytest.raises(TypeError):
        decimal(True)
    with pytest.raises(TypeError):
        decimal(False)


def test_h4_major_obstacle_caps_tp1_and_rejects_sub_1_5r_setups():
    m15 = [bar(-15, 3615, 3616, 3610, 3614), bar(0, 3610, 3612, 3596, 3610)]
    levels = [level("support-h4", 3608, 3612, "support"), level("far-wall", 3640)]
    # Without 4H obstacle: stop=3595.50, tp1=3640 -> valid candidate.
    unblocked = build(m15, levels)
    assert len(unblocked.candidates) == 1 and unblocked.candidates[0].tp1_price == D(3640)
    # With untouched 4H obstacle at 3620: (3620-3608)/(3608-3595.50) = 0.96R < 1.50R -> rejected.
    blocked = build(m15, levels, h4_state=H4State("BULLISH", D(3620)))
    assert blocked.candidates == ()
    # With untouched 4H obstacle at 3635 (closer than 3640, still >= 1.50R at 3608): caps TP1 to 3635.
    capped = build(m15, levels, h4_state=H4State("BULLISH", D(3635)))
    assert len(capped.candidates) == 1
    assert capped.candidates[0].tp1_price == D(3635)
    assert capped.candidates[0].tp2_price == D(3640)
    # If the confirmation 15m bar already traversed the 4H obstacle (bar high=3630 >= 3620), fall through to 3640.
    m15_traversed = [bar(-15, 3615, 3616, 3610, 3614), bar(0, 3610, 3630, 3596, 3611)]
    passed_through = build(m15_traversed, levels, h4_state=H4State("BULLISH", D(3620)))
    assert len(passed_through.candidates) == 1
    assert passed_through.candidates[0].tp1_price == D(3640)


def test_h1_recovery_allows_same_opportunity_id_to_reenter_without_reopening_risk():
    m15 = [bar(-15, 3515, 3516, 3510, 3514), bar(0, 3510, 3515, 3508, 3513)]
    levels = [level("support-rec", 3508, 3510, "support"), level("upper-rec", 3540)]
    (initial,) = build(m15, levels, s1_structure_pricing=False).candidates
    broken_at = AS_OF + M15
    recovered_at = AS_OF + 2 * M15
    h1_broken = H1State(
        "PROTECTION_BROKEN",
        D(3475),
        D(3475),
        protected_direction="long",
        transitions=(
            H1Transition(AS_OF - M15, "UPTREND_PROTECTED", "long", D(3475)),
            H1Transition(broken_at, "PROTECTION_BROKEN", "long", D(3475)),
        ),
    )
    cancelled_settlement = settle_previous_opportunities(
        (initial,),
        m15,
        (),
        h1_broken,
        evaluate_event_window(broken_at, ()),
        broken_at,
    )
    (cancelled,) = cancelled_settlement.opportunities
    assert cancelled.lifecycle_status == "CANCELLED_H1_BROKEN"

    # After 1H recovery on a fresh 15m bar, the SAME opportunity_id can be republished with refreshed stop/expiry.
    m15_recovered = [
        *m15,
        bar(15, 3513, 3514, 3511, 3512),
        bar(30, 3512, 3515, 3509, 3513),
    ]
    recovered_eval = build(
        m15_recovered,
        levels,
        cutoff=recovered_at,
        previous_opportunities=(cancelled,),
        s1_structure_pricing=False,
    )
    assert len(recovered_eval.candidates) == 1
    (republished,) = recovered_eval.candidates
    assert republished.opportunity_id == initial.opportunity_id
    assert republished.created_at == recovered_at
    assert republished.stop_price == D("3508.50")  # recalculated from post-recovery 15m bar (low=3509)

    # Settling the recovered opportunity against H1 history containing the earlier break must NOT re-cancel it.
    h1_restored = H1State(
        "UPTREND_PROTECTED",
        D(3475),
        protected_direction="long",
        transitions=(
            H1Transition(AS_OF - M15, "UPTREND_PROTECTED", "long", D(3475)),
            H1Transition(broken_at, "PROTECTION_BROKEN", "long", D(3475)),
            H1Transition(recovered_at, "UPTREND_PROTECTED", "long", D(3475)),
        ),
    )
    five_after = [
        bar(35, 3513, 3513, 3511, 3512, 5),
        bar(40, 3512, 3515, 3512, 3514, 5),
    ]
    triggered = settle_previous_opportunities(
        (republished,),
        m15_recovered,
        five_after,
        h1_restored,
        evaluate_event_window(five_after[-1]["close_at"], ()),
        five_after[-1]["close_at"],
    )
    assert triggered.opportunities[0].lifecycle_status == "TRIGGERED"
    assert len(triggered.opened_positions) == 1

    # Re-evaluating on the same pre-break 15m bar after cancellation restores WAITING_15M rather than re-arming stale bar.
    same_bar_recovery = build(
        m15, levels, cutoff=AS_OF, previous_opportunities=(cancelled,), s1_structure_pricing=False
    )
    assert len(same_bar_recovery.candidates) == 1
    assert same_bar_recovery.candidates[0].opportunity_id == initial.opportunity_id
    assert same_bar_recovery.candidates[0].lifecycle_status == "WAITING_15M"


def test_intraday_range_extended_rejects_new_and_carried_setups_without_1_5r_remaining():
    m15 = [bar(-15, 3615, 3616, 3610, 3614), bar(0, 3610, 3615, 3596, 3614)]
    levels = [level("support-ext", 3608, 3612, "support"), level("wall-ext", 3640)]
    normal = build(m15, levels)
    assert len(normal.candidates) == 1
    # Latest close is 3614, stop=3595.50, tp1=3640 -> (3640-3614)/(3614-3595.50) = 26/18.5 = 1.41R < 1.50R.
    extended_new = build(m15, levels, intraday_range_extended=True)
    assert extended_new.candidates == ()
    extended_carried = build(
        m15,
        levels,
        previous_opportunities=normal.candidates,
        intraday_range_extended=True,
    )
    assert extended_carried.candidates == ()


def test_prefrozen_s1_pullback_plans_rank_near_primary_and_deep_secondary():
    m15 = [bar(-15, 3772, 3776, 3770, 3774), bar(0, 3774, 3777, 3772, 3775)]
    levels = [
        structure_level("1h-low-near", 3761, 3765, "support"),
        structure_level("1h-low-deep", 3748, 3752, "support"),
        structure_level("1d-low-deep", 3748, 3752, "support"),
        level("1h-high-res", 3793, 3793, "resistance"),
        level("4h-high-res", 3824, 3824, "resistance"),
    ]
    result = build(m15, levels)
    assert len(result.candidates) == 2
    primary, secondary = result.candidates
    assert primary.role_rank == "primary" and (primary.entry_zone_low, primary.entry_zone_high) == (D(3761), D(3765))
    assert secondary.role_rank == "secondary" and (secondary.entry_zone_low, secondary.entry_zone_high) == (D(3748), D(3752))
    assert all(c.primary_strategy == "S1" and c.lifecycle_status == "WAITING_15M" for c in result.candidates)
    assert all(c.tp1_price == D(3793) and c.tp2_price == D(3824) for c in result.candidates)
    assert all(c.entry_zone_low - c.stop_price <= D(20) for c in result.candidates)
    assert all(c.planned_rr_at_mid is not None and c.planned_rr_at_mid >= D("1.50") for c in result.candidates)


def spot(direction, price):
    return D(price) if direction == "long" else D(7000) - D(price)


def mirror_bar(direction, minutes, opening, high, low, close, period=15):
    opening, high, low, close = (spot(direction, price) for price in (opening, high, low, close))
    return bar(minutes, opening, max(low, high), min(low, high), close, period)


def s1_case(direction, *, edge=3530, target=3540):
    h1 = H1_LONG if direction == "long" else H1State("DOWNTREND_PROTECTED", D(3525), protected_direction="short")
    bias = "BULLISH" if direction == "long" else "BEARISH"
    decision = arbitrate_direction(bias, H4State(bias), h1)
    role = "support" if direction == "long" else "resistance"
    m15 = [mirror_bar(direction, -15, 3511, 3513, 3508, 3512), mirror_bar(direction, 0, 3512, 3514, 3508, 3513)]
    levels = [structure_level("pivot", 3500, spot(direction, edge), role), level("wall", spot(direction, target))]
    return h1, decision, m15, levels


@pytest.mark.parametrize("direction", ["long", "short"])
@pytest.mark.parametrize(("edge", "target", "cap"), [(3508, 3540, "3508"), (3530, 3560, "3513.50"), (3530, 3540, "3511.30")])
def test_new_s1_publishes_the_intersection_of_wick_stop_distance_and_net_rr(direction, edge, target, cap):
    _, decision, m15, levels = s1_case(direction, edge=edge, target=target)
    rules = RuleParams(estimated_cost_usd_per_oz=D(2))
    (setup,) = build(m15, levels, decision=decision, params=rules).candidates
    worst = spot(direction, cap)
    assert setup.lifecycle_status == "WAITING_15M" and setup.primary_strategy == "S1"
    assert setup.anchor.low == setup.anchor.high == D(3500)
    assert setup.anchor.s1_candle_close_at == levels[0]["s1_candle_close_at"]
    assert setup.stop_price == spot(direction, "3493.50")
    assert (setup.entry_zone_low, setup.entry_zone_high) == tuple(sorted((D(3500), worst)))
    assert setup.worst_acceptable_price == worst
    mid = (D(3500) + worst) / 2
    assert setup.planned_rr_at_mid == compute_rr(direction, mid, setup.stop_price, setup.tp1_price, D(2))
    assert setup.planned_rr_at_worst == compute_rr(direction, worst, setup.stop_price, setup.tp1_price, D(2))
    assert TypeAdapter(Opportunity).validate_json(TypeAdapter(Opportunity).dump_json(setup)) == setup


@pytest.mark.parametrize("direction", ["long", "short"])
def test_s1_rounds_both_displayed_boundaries_inward_and_rejects_unrepresentable_width(direction):
    _, decision, m15, (anchor, wall) = s1_case(direction, edge="3508.009")
    extreme = spot(direction, "3500.004")
    anchor = {**anchor, "zone_low": extreme, "zone_high": extreme}
    (setup,) = build(m15, (anchor, wall), decision=decision).candidates
    assert setup.anchor.low == setup.anchor.high == extreme
    assert setup.anchor.s1_body_edge == spot(direction, "3508.009")
    expected_band = tuple(sorted((spot(direction, "3500.01"), spot(direction, "3508.00"))))
    assert (setup.entry_zone_low, setup.entry_zone_high) == expected_band
    assert setup.planned_rr_at_mid == compute_rr(direction, spot(direction, "3504.005"), setup.stop_price, setup.tp1_price)
    collapse = {**anchor, "s1_body_edge": spot(direction, "3500.014")}
    assert build(m15, (collapse, wall), decision=decision).candidates == ()

    rules = RuleParams(estimated_cost_usd_per_oz=D("1.99"))
    wide = {**anchor, "s1_body_edge": spot(direction, 3530)}
    (capped,) = build(m15, (wide, wall), decision=decision, params=rules).candidates
    assert capped.worst_acceptable_price == spot(direction, "3511.30")
    assert capped.planned_rr_at_worst > D("1.50")


@pytest.mark.parametrize("direction", ["long", "short"])
@pytest.mark.parametrize("confirmed_at_publication", [False, True])
def test_s1_trigger_requires_strict_structure_break_and_the_frozen_price(direction, confirmed_at_publication):
    h1, decision, m15, levels = s1_case(direction, edge=3508)
    confirmed_at = AS_OF + M15
    confirmation = mirror_bar(direction, 15, 3503, 3520, 3500, 3510)
    if confirmed_at_publication:
        m15.append(confirmation)
        (armed,) = build(m15, levels, decision=decision, cutoff=confirmed_at).candidates
    else:
        (waiting,) = build(m15, levels, decision=decision).candidates
        m15.append(confirmation)
        (armed,) = settle_previous_opportunities(
            (waiting,), m15, (), h1, evaluate_event_window(confirmed_at, ()), confirmed_at, atr14_15m=D(5)
        ).opportunities
        assert (armed.entry_zone_low, armed.entry_zone_high) == (waiting.entry_zone_low, waiting.entry_zone_high)
        assert armed.worst_acceptable_price == waiting.worst_acceptable_price
    assert armed.lifecycle_status == "ARMED_WAITING_5M"
    assert armed.stop_price == spot(direction, "3499.50")
    assert armed.worst_acceptable_price == spot(direction, 3508)
    assert (armed.entry_zone_low, armed.entry_zone_high) == tuple(sorted((D(3500), spot(direction, 3508))))

    test = mirror_bar(direction, 20, "3499.80", "3499.90", "3499.60", "3499.70", 5)
    price_cases = [
        (3500, "ARMED_WAITING_5M"),
        (3508, "TRIGGERED"),
        (3509, "PATTERN_CONFIRMED_PRICE_MISSED"),
    ]
    for price, status in price_cases:
        breakout = mirror_bar(direction, 25, 3500, price, 3500, price, 5)
        at = breakout["close_at"]
        settlement = settle_previous_opportunities((armed,), m15, (test, breakout), h1, evaluate_event_window(at, ()), at)
        assert settlement.opportunities[0].lifecycle_status == status
        assert [position.entry_price for position in settlement.opened_positions] == (
            [spot(direction, price)] if status == "TRIGGERED" else []
        )


@pytest.mark.parametrize("confirmed_at_publication", [False, True])
def test_s1_rejects_missing_wrong_side_and_noncausal_wick_or_degenerate_rr(confirmed_at_publication):
    _, decision, m15, (anchor, wall) = s1_case("long")
    cutoff = AS_OF
    if confirmed_at_publication:
        m15.append(bar(15, 3503, 3520, 3500, 3510))
        cutoff += M15
    for patch in (
        {"s1_body_edge": None},
        {"s1_body_edge": "NaN"},
        {"s1_body_edge": "invalid"},
        {"s1_body_edge": D(3500)},
        {"s1_body_edge": D(3499)},
        {"s1_candle_close_at": None},
        {"s1_candle_close_at": AS_OF - M15},
        {"s1_candle_close_at": cutoff + M15},
        {"s1_candle_close_at": AS_OF.replace(tzinfo=None)},
        {"initial_role": "boundary"},
    ):
        assert build(m15, [{**anchor, **patch}, wall], decision=decision, cutoff=cutoff).candidates == ()
    # At exactly 1.5R on the structure point, there is no price strictly beyond that point.
    cost = D("39.25") if confirmed_at_publication else D("30.25")
    assert build(m15, [anchor, wall], cutoff=cutoff, params=RuleParams(estimated_cost_usd_per_oz=cost)).candidates == ()


def test_s1_confirmation_can_tighten_effective_ceiling_and_rr_without_replacing_frozen_entry_zone():
    h1, decision, m15, levels = s1_case("long")
    rules = RuleParams(estimated_cost_usd_per_oz=D(2))
    (waiting,) = build(m15, levels, decision=decision, params=rules).candidates
    confirmed_at = AS_OF + M15
    m15.append(bar(15, 3495, 3520, "3493.75", 3510))
    (armed,) = settle_previous_opportunities(
        (waiting,), m15, (), h1, evaluate_event_window(confirmed_at, ()), confirmed_at, atr14_15m=D(5)
    ).opportunities
    assert armed.lifecycle_status == "ARMED_WAITING_5M"
    assert (armed.entry_zone_low, armed.entry_zone_high) == (D(3500), D("3511.30"))
    assert armed.stop_price == D("3493.25") and armed.worst_acceptable_price == D("3511.15")
    assert armed.planned_rr_at_worst == D("1.50")
    assert armed.planned_rr_at_mid == compute_rr("long", D("3505.575"), armed.stop_price, armed.tp1_price, D(2))


@pytest.mark.parametrize("legacy", [False, True])
def test_s1_carries_original_price_after_level_revision_and_h1_recovery(legacy):
    _, decision, m15, (anchor, wall) = s1_case("long")
    rules = RuleParams(estimated_cost_usd_per_oz=D(2))
    (initial,) = build(m15, [anchor, wall], params=rules, s1_structure_pricing=not legacy).candidates
    if legacy:
        payload = TypeAdapter(Opportunity).dump_python(initial, mode="json")
        del payload["anchor"]["s1_body_edge"], payload["anchor"]["s1_candle_close_at"]
        initial = TypeAdapter(Opportunity).validate_python(payload)
        assert initial.entry_zone_low == initial.entry_zone_high == D(3500)

    revised_levels = [{**anchor, "s1_body_edge": D(3535)}, {**wall, "zone_low": D(3560), "zone_high": D(3560)}]
    assert build(m15, revised_levels, previous_opportunities=(initial,)).candidates == (initial,)
    broken_at = AS_OF + M15
    recovered_at = broken_at + M15
    h1_break = H1Transition(broken_at, "PROTECTION_BROKEN", "long", D(3475))
    broken = H1State("PROTECTION_BROKEN", D(3475), D(3475), protected_direction="long", transitions=(h1_break,))
    (cancelled,) = settle_previous_opportunities(
        (initial,), m15, (), broken, evaluate_event_window(broken_at, ()), broken_at
    ).opportunities
    assert cancelled.lifecycle_status == "CANCELLED_H1_BROKEN"
    m15.extend((bar(15, 3513, 3515, 3509, 3512), bar(30, 3502, 3520, 3500, 3510)))
    only_s3 = replace(decision, strategies=("S3",))
    for previous in (initial, cancelled):
        reclaim = [*m15[:-1], bar(30, 3503, 3510, 3499, 3505)]
        assert build(
            reclaim, revised_levels, decision=only_s3, cutoff=recovered_at, previous_opportunities=(previous,)
        ).candidates == ()
    (recovered,) = build(m15, revised_levels, cutoff=recovered_at, previous_opportunities=(cancelled,)).candidates
    assert recovered.lifecycle_status == "ARMED_WAITING_5M" and recovered.created_at == recovered_at
    assert recovered.opportunity_id == initial.opportunity_id and recovered.anchor == initial.anchor
    assert recovered.entry_zone_low == initial.entry_zone_low and recovered.entry_zone_high == initial.entry_zone_high
    assert recovered.worst_acceptable_price == initial.worst_acceptable_price
    assert recovered.tp1_price == initial.tp1_price and recovered.estimated_cost_usd == initial.estimated_cost_usd
    restored = replace(
        H1_LONG,
        transitions=(
            H1Transition(AS_OF - M15, "UPTREND_PROTECTED", "long", D(3475)),
            h1_break,
            H1Transition(recovered_at, "UPTREND_PROTECTED", "long", D(3475)),
        ),
    )
    five = [bar(35, 3505, 3506, 3501, 3502, 5), bar(40, 3502, 3508, 3502, 3507, 5)]
    at = five[-1]["close_at"]
    settlement = settle_previous_opportunities((recovered,), m15, five, restored, evaluate_event_window(at, ()), at)
    assert settlement.opportunities[0].lifecycle_status == (
        "PATTERN_CONFIRMED_PRICE_MISSED" if legacy else "TRIGGERED"
    )
    assert [position.entry_price for position in settlement.opened_positions] == ([] if legacy else [D(3507)])


def test_live_confirmation_of_a_legacy_s1_respects_its_already_published_worst_price():
    m15 = [bar(-15, 3515, 3517, 3513, 3516), bar(0, 3515, 3517, 3513, 3516)]
    (old,) = build(
        m15, [level("old", 3500, 3511, "support"), level("target", 3535)], s1_structure_pricing=False
    ).candidates
    assert old.worst_acceptable_price == D("3510.10") < old.entry_zone_high
    m15.append(bar(15, 3502, 3515, "3500.20", 3513))
    at = AS_OF + M15
    for live_rule, worst in [(True, old.worst_acceptable_price), (False, old.entry_zone_high)]:
        (armed,) = settle_previous_opportunities(
            (old,), m15, (), H1_LONG, evaluate_event_window(at, ()), at, atr14_15m=D(5),
            s1_structure_pricing=live_rule,
        ).opportunities
        assert armed.lifecycle_status == "ARMED_WAITING_5M" and armed.worst_acceptable_price == worst
        assert (armed.entry_zone_low, armed.entry_zone_high) == (old.entry_zone_low, old.entry_zone_high)


@pytest.mark.parametrize("terminal", ["expiry", "prior_tp1", "prior_stop"])
def test_s1_cannot_resume_after_its_frozen_expiry_or_an_intervening_exit(terminal):
    _, decision, m15, levels = s1_case("long")
    (old,) = build(m15, levels, decision=decision).candidates
    cancelled = replace(
        old, lifecycle_status="CANCELLED_H1_BROKEN", evaluated_at=AS_OF + M15,
        valid_until=AS_OF + 2 * M15 if terminal == "expiry" else old.valid_until,
    )
    high = old.tp1_price if terminal == "prior_tp1" else D(3515)
    low = old.stop_price if terminal == "prior_stop" else D(3509)
    m15.extend((bar(15, 3513, 3515, 3509, 3512), bar(30, 3512, high, low, 3514), bar(45, 3514, 3515, 3510, 3513)))
    plays = build(m15, levels, decision=decision, cutoff=AS_OF + 3 * M15, previous_opportunities=(cancelled,))
    assert plays.candidates == ()


def test_h1_recovery_preserves_cross_type_republication_between_existing_non_s1_strategies():
    m15 = [bar(-15, 3507, 3510, 3503, 3506), bar(0, 3505, 3508, 3497, 3503)]
    (s3,) = build(m15, [level("same", 3500, 3502, "support"), level("upper", 3540)]).candidates
    assert s3.primary_strategy == "S3"
    cancelled = replace(s3, lifecycle_status="CANCELLED_H1_BROKEN")
    m15_later = [
        {**item, "open_time": item["open_time"] + 6 * M15, "close_at": item["close_at"] + 6 * M15}
        for item in breakout_bars()
    ]
    (s2,) = build(
        m15_later,
        [level("same", 3499, 3500, "resistance"), level("next", 3530)],
        cutoff=AS_OF + 6 * M15,
        previous_opportunities=(cancelled,),
    ).candidates
    assert s2.opportunity_id == s3.opportunity_id and s2.primary_strategy == "S2"
    assert s2.lifecycle_status == "ARMED_WAITING_5M" and s2.worst_acceptable_price == D("3506.00")
