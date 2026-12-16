from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D, localcontext

import pytest

from apps.analysis.strategy.intraday_v1.clock_and_day import (
    evaluate_event_window,
    quiet_hours_cutoff_utc,
    resolve_strategy_day,
)
from apps.analysis.strategy.intraday_v1.direction_arbiter import H1State, H1Transition, H4State, arbitrate_direction
from apps.analysis.strategy.intraday_v1.handoff_and_position import (
    advance_simulated_positions,
    build_decision_card_projection,
    settle_previous_opportunities,
)
from apps.analysis.strategy.intraday_v1.playbooks import AnchorZone, Opportunity, PlaybookEvaluation, opportunity_id

OPEN = datetime(2026, 12, 7, 13, 45, tzinfo=UTC)
DAY = resolve_strategy_day(OPEN)
H1 = H1State("UPTREND_PROTECTED", D(3590), protected_direction="long")
H4 = H4State("BULLISH", D(3680))
PERMISSION = arbitrate_direction("BULLISH", H4, H1)


def bar(minutes, opening, high, low, close, period=5):
    end = OPEN + timedelta(minutes=minutes)
    return {
        "open_time": end - timedelta(minutes=period),
        "close_at": end,
        "open": opening,
        "high": high,
        "low": low,
        "close": close,
    }


def setup(name="support", **kwargs):
    item = Opportunity(
        opportunity_id(DAY, name, "long"),
        DAY,
        AnchorZone(name, D(3608), D(3612), "support", OPEN - timedelta(hours=2)),
        "long",
        "S1",
        OPEN,
        quiet_hours_cutoff_utc(DAY),
        D(3608),
        D(3612),
        D(3595),
        D(3640),
        D(3670),
        D(3612),
        D("2.00"),
        D("1.65"),
        D("0.00"),
        lifecycle_status="ARMED_WAITING_5M",
        confirm_15m_closed_at=OPEN,
        confirmation_available_at=OPEN,
    )
    return replace(item, **kwargs)


def entry_bars(close=3612):
    return [bar(5, 3610, 3611, "3608.50", 3609), bar(10, 3609, max(close, 3612), 3609, close)]


def settle(setups, minutes, m5=(), m15=(), h1=H1, events=(), **kwargs):
    cutoff = OPEN + timedelta(minutes=minutes)
    return settle_previous_opportunities(setups, m15, m5, h1, evaluate_event_window(cutoff, events), cutoff, **kwargs)


@pytest.mark.parametrize(
    ("price", "status", "expected_open"),
    [(3612, "TRIGGERED", 1), (3614, "PATTERN_CONFIRMED_PRICE_MISSED", 0)],
)
def test_causal_confirmation_live_trigger_and_price_miss(price, status, expected_open):
    event = [{"event_time": OPEN - timedelta(minutes=15)}]
    before = bar(0, 3610, 3612, 3608, 3609)
    during = settle((setup(),), 5, m5=(before, entry_bars()[0]), events=event)
    assert during.opportunities[0].lifecycle_status == "ARMED_WAITING_5M"
    inputs = (setup(),), entry_bars(price)
    original = deepcopy(inputs)
    result = settle(inputs[0], 10, m5=(before, *inputs[1]), events=event)
    assert inputs == original
    (record,) = result.opportunities
    assert record.lifecycle_status == status and record.trigger_reference_price == D(price)
    assert record.trigger_5m_closed_at == OPEN + timedelta(minutes=10)
    assert len(result.opened_positions) == expected_open


def test_early_target_stop_h1_and_expiration_are_separate_terminal_facts():
    hit_target = settle((setup(),), 5, m5=(bar(5, 3610, 3641, 3608, 3637),))
    assert hit_target.opportunities[0].lifecycle_status == "MISSED_TARGET_REACHED_EARLY"
    both = settle((setup(),), 5, m5=(bar(5, 3610, 3640, 3595, 3620),))
    assert both.opportunities[0].lifecycle_status == "INVALIDATED_STOP_ZONE"
    assert both.opportunities[0].audit_note == "SAME_BAR_STOP_BEFORE_TARGET"
    broken = H1State("PROTECTION_BROKEN", D(3590), D(3590), protected_direction="long")
    assert settle((setup(),), 10, m5=entry_bars(), h1=broken).opportunities[0].lifecycle_status == "CANCELLED_H1_BROKEN"
    assert settle((setup(),), 255).opportunities[0].lifecycle_status == "EXPIRED_QUIET_HOURS"
    events = [{"event_time": OPEN + timedelta(minutes=40)}]
    expired = settle((setup(),), 10, m5=entry_bars(), events=events)
    assert expired.opportunities[0].lifecycle_status == "EXPIRED_QUIET_HOURS" and expired.opened_positions == ()


def test_h1_cancellation_uses_transition_time_and_cannot_be_undone_by_recovery():
    broken_at = OPEN + timedelta(minutes=15)
    recovered_at = OPEN + timedelta(minutes=30)
    transitions = (
        H1Transition(OPEN - timedelta(hours=1), "UPTREND_PROTECTED", "long", D(3590)),
        H1Transition(broken_at, "PROTECTION_BROKEN", "long", D(3590)),
        H1Transition(recovered_at, "UPTREND_PROTECTED", "long", D(3590)),
    )
    restored = replace(H1, transitions=transitions)
    early = settle((setup(),), 30, m5=entry_bars(), h1=restored)
    assert early.opportunities[0].lifecycle_status == "TRIGGERED"
    late = settle((setup(),), 30, h1=restored)
    assert late.opportunities[0].lifecycle_status == "CANCELLED_H1_BROKEN"
    assert late.opened_positions == ()


def test_replay_carries_both_waiting_stages_and_blocks_a_missing_first_5m():
    unarmed = setup(lifecycle_status="WAITING_15M", confirm_15m_closed_at=None, confirmation_available_at=None)
    assert settle((unarmed,), 5, m5=entry_bars()).opportunities[0].lifecycle_status == "WAITING_15M"
    m15 = [
        bar(0, 3614, 3618, 3610, 3614, 15),
        bar(15, 3610, 3616, 3609, 3613, 15),
    ]
    armed = settle((unarmed,), 15, m15=m15, atr14_15m=D(5)).opportunities[0]
    assert armed.lifecycle_status == "ARMED_WAITING_5M"
    assert armed.confirm_15m_closed_at == m15[-1]["close_at"] and armed.stop_price == D("3608.50")
    missing = settle((setup(),), 10, m5=(entry_bars()[1],))
    assert missing.opportunities[0].audit_note == "MISSING_5M_SEQUENCE"
    assert missing.opened_positions == ()


def test_daily_cap_counts_existing_closed_trades_and_cannot_reopen_same_opportunity():
    first = settle((setup("first"),), 10, m5=entry_bars())
    (position,) = first.opened_positions
    closed = replace(position, status="STOPPED_OUT", remaining_weight=D(0))
    state = settle(
        (first.opportunities[0], setup("second"), setup("third")),
        10,
        m5=entry_bars(),
        previous_positions=(closed,),
    )
    assert len(state.opened_positions) == 1
    assert sum(record.lifecycle_status == "TRIGGERED" for record in state.opportunities) == 2
    assert sum(record.audit_note == "DAILY_ENTRY_LIMIT_REACHED" for record in state.opportunities) == 1
    later = settle(state.opportunities, 20, m5=entry_bars(), previous_positions=(closed, *state.opened_positions))
    assert later.opened_positions == ()
    assert sum(record.lifecycle_status == "TRIGGERED" for record in later.opportunities) == 2


def position():
    return settle((setup(),), 10, m5=entry_bars()).opened_positions[0]


def test_tp1_partial_trailing_pivot_causal_and_initial_r_immutable_across_sessions():
    opened = position()
    tp1_bar = bar(15, 3612, 3640, 3612, 3635)
    hourly_update = OPEN + timedelta(minutes=15)
    (partial,) = advance_simulated_positions((opened,), (), (tp1_bar,), hourly_update)
    assert partial.status == "TRAILING_AFTER_TP1"
    assert partial.remaining_weight == D("0.50")
    with localcontext() as context:
        context.prec = 50
        assert partial.realized_r == (D(28) / D(17)) * D("0.50")
    assert partial.initial_stop_price == D(3595) and partial.initial_r_usd == D(17)

    fine = [
        bar(30, 3635, 3642, 3633, 3638, 15),
        bar(45, 3638, 3640, 3630, 3635, 15),
        bar(60, 3635, 3637, 3623, 3628, 15),
        bar(75, 3628, 3640, 3626, 3635, 15),
        bar(90, 3635, 3642, 3627, 3638, 15),
    ]
    before = deepcopy(fine)
    (unconfirmed,) = advance_simulated_positions((partial,), fine, (), fine[-2]["close_at"])
    assert unconfirmed.current_stop_price == opened.initial_stop_price
    (trailed,) = advance_simulated_positions((unconfirmed,), fine, (), fine[-1]["close_at"])
    assert trailed.current_stop_price == D("3622.50") and trailed.stop_effective_at == fine[-1]["close_at"]
    assert trailed.initial_r_usd == partial.initial_r_usd and trailed.initial_stop_price == partial.initial_stop_price
    assert trailed.opened_at == opened.opened_at and trailed.opportunity_id == opened.opportunity_id
    assert before == fine
    exit_bar = bar(95, 3638, 3639, 3620, 3624)
    (exited,) = advance_simulated_positions((trailed,), fine, (tp1_bar, exit_bar), exit_bar["close_at"])
    with localcontext() as context:
        context.prec = 50
        expected = partial.realized_r + D("0.50") * ((D("3622.50") - opened.entry_price) / opened.initial_r_usd)
    assert exited.realized_r == expected
    assert exited.status == "CLOSED_BY_TRAIL" and exited.remaining_weight == 0
    (direct,) = advance_simulated_positions((opened,), fine, (tp1_bar, exit_bar), exit_bar["close_at"])
    assert direct == exited


@pytest.mark.parametrize(
    ("high", "low", "status", "note"),
    [
        (3671, 3594, "STOPPED_OUT", "SAME_BAR_STOP_BEFORE_TARGET"),
        (3671, 3610, "CLOSED_AT_TP2", None),
    ],
)
def test_simulated_exit_same_bar_is_conservative_and_tp2_realizes_remaining_weight(high, low, status, note):
    opened = position()
    end = bar(15, 3612, high, low, 3636)
    (settled,) = advance_simulated_positions((opened,), (), (end,), end["close_at"])
    assert settled.status == status and settled.audit_note == note
    assert settled.remaining_weight == 0
    if status == "STOPPED_OUT":
        assert settled.realized_r == -1 and settled.tp1_hit_at is None
    else:
        with localcontext() as context:
            context.prec = 50
            expected = (D(28) / D(17)) * D("0.50") + (D(58) / D(17)) * D("0.50")
        assert settled.realized_r == expected


def test_projection_six_columns_live_price_miss_and_position_precedence():
    settled = settle((setup(),), 10, m5=entry_bars())
    cutoff = OPEN + timedelta(minutes=90)
    result = build_decision_card_projection(
        cutoff,
        PERMISSION,
        H4,
        H1,
        PlaybookEvaluation((), ()),
        evaluate_event_window(cutoff, ()),
        previous_settlement=settled,
        live_spot_price=D(3614),
        live_quote_at=cutoff,
        dominant_driver="DXY",
        revision_triggers=("DXY upside break",),
        new_evidence=("new peak",),
        traversed_levels=("consumed-wall",),
        intraday_range_extended=True,
    )
    assert set(result) == {
        "action_now",
        "what_changed",
        "current_judgment",
        "playbooks",
        "invalidation_and_expiry",
        "active_position",
    }
    assert result["action_now"]["state"] == "PATTERN_CONFIRMED_PRICE_MISSED"
    assert result["action_now"]["is_trade_instruction"] is False
    assert result["what_changed"]["previous_settlement"][0]["lifecycle_status"] == "TRIGGERED"
    assert result["what_changed"]["traversed_levels"] == ["consumed-wall"]
    assert result["current_judgment"]["h4_major_obstacle"] == D(3680)
    assert result["current_judgment"]["intraday_range_extended"]
    numbers = result["playbooks"][0]["execution_numbers"]
    assert numbers["worst_acceptable_price"] == D(3612)
    assert numbers["live_rr"].quantize(D("0.01")) == D("1.37")
    assert result["playbooks"][0]["invalidation_and_expiry"]["valid_until"] == quiet_hours_cutoff_utc(DAY)
    assert result["active_position"] is None
    carrying = build_decision_card_projection(
        cutoff,
        PERMISSION,
        H4,
        H1,
        PlaybookEvaluation((), ()),
        evaluate_event_window(cutoff, ()),
        previous_settlement=settled,
        positions=settled.opened_positions,
        live_spot_price=D(3610),
        live_quote_at=cutoff + timedelta(seconds=1),
    )
    assert carrying["action_now"]["state"] == "POSITION_MANAGEMENT"
    assert carrying["active_position"]["initial_r_usd"] == D(17)
    assert carrying["playbooks"][0]["execution_numbers"]["live_rr"] is None


def test_trend_can_observe_non_pullback_bar_before_first_valid_test():
    five = [bar(5, 3610, 3612, 3610, 3611), bar(10, 3611, 3611, 3608, 3609), bar(15, 3609, 3612, 3609, 3612)]
    (pending,) = settle((setup(),), 5, m5=five).opportunities
    assert pending.lifecycle_status == "ARMED_WAITING_5M" and pending.micro.phase == "SEEK_TEST"
    assert settle((pending,), 15, m5=five).opportunities[0].lifecycle_status == "TRIGGERED"


def test_incomplete_5m_coverage_enforces_15m_stop_first_both_direct_and_incremental():
    opened = position()
    # 14:00-14:15 15m bar hits both stop (3595) and TP2 (3670); 14:00-14:05 is missing.
    m15_conflict = bar(30, 3612, 3675, 3590, 3620, 15)
    m5_middle_tp2 = bar(25, 3612, 3675, 3610, 3672, 5)
    m5_first_tp2 = bar(20, 3612, 3675, 3610, 3672, 5)

    # Single-shot call with incomplete 5m coverage must ignore partial inner 5m and stop out at -1R.
    (direct,) = advance_simulated_positions((opened,), (m15_conflict,), (m5_middle_tp2,), m15_conflict["close_at"])
    assert direct.status == "STOPPED_OUT"
    assert direct.realized_r == D("-1")
    assert direct.audit_note == "SAME_BAR_STOP_BEFORE_TARGET"

    # Incremental call with missing 1st 5m bar must not prematurely close on 2nd 5m bar.
    (mid,) = advance_simulated_positions((opened,), (), (m5_middle_tp2,), m5_middle_tp2["close_at"])
    assert mid.status == "OPEN"
    (resolved_mid,) = advance_simulated_positions((mid,), (m15_conflict,), (m5_middle_tp2,), m15_conflict["close_at"])
    assert resolved_mid.status == "STOPPED_OUT"
    assert resolved_mid.realized_r == D("-1")
    assert resolved_mid.audit_note == "SAME_BAR_STOP_BEFORE_TARGET"

    # Incremental call where 1st 5m bar closed early must roll back once uncovered 15m bar arrives.
    (early_tp2,) = advance_simulated_positions((opened,), (), (m5_first_tp2,), m5_first_tp2["close_at"])
    assert early_tp2.status == "CLOSED_AT_TP2"
    (corrected,) = advance_simulated_positions((early_tp2,), (m15_conflict,), (m5_first_tp2,), m15_conflict["close_at"])
    assert corrected.status == "STOPPED_OUT"
    assert corrected.realized_r == D("-1")
    assert corrected.audit_note == "SAME_BAR_STOP_BEFORE_TARGET"

    # Complete 3-of-3 5m coverage legitimately resolves TP2 before later stop.
    m5_full = (
        m5_first_tp2,
        bar(25, 3672, 3672, 3610, 3612, 5),
        bar(30, 3612, 3615, 3590, 3595, 5),
    )
    (covered,) = advance_simulated_positions((opened,), (m15_conflict,), m5_full, m15_conflict["close_at"])
    assert covered.status == "CLOSED_AT_TP2"
    assert covered.closed_at == m5_first_tp2["close_at"]


def test_gap_past_stop_uses_conservative_gap_price_not_unreachable_stop():
    opened = position()  # long entry=3612, stop=3595, 1R=17
    gap_bar = bar(15, 3585, 3590, 3570, 3575)
    (stopped,) = advance_simulated_positions((opened,), (), (gap_bar,), gap_bar["close_at"])
    assert stopped.status == "STOPPED_OUT"
    assert stopped.audit_note == "STOP_GAPPED_THROUGH"
    with localcontext() as context:
        context.prec = 50
        assert stopped.realized_r == (D(3570) - D(3612)) / D(17)
    assert stopped.realized_r < D("-1")

    short_pos = replace(
        opened,
        direction="short",
        entry_price=D(3600),
        initial_stop_price=D(3615),
        current_stop_price=D(3615),
        initial_r_usd=D(15),
        tp1_price=D(3570),
        tp2_price=D(3540),
    )
    short_gap = bar(15, 3625, 3630, 3620, 3628)
    (short_stopped,) = advance_simulated_positions((short_pos,), (), (short_gap,), short_gap["close_at"])
    assert short_stopped.status == "STOPPED_OUT"
    assert short_stopped.audit_note == "STOP_GAPPED_THROUGH"
    assert short_stopped.realized_r == D("-2")


def test_intraday_range_extended_invalidates_untriggered_setups_below_min_rr():
    pending = setup()
    # Price moved to 3614 -> remaining RR to 3640 with stop 3595 is 26/19 = 1.37R < 1.50R.
    m5_extended = (bar(5, 3613, 3615, 3613, 3614),)
    settled = settle((pending,), 5, m5=m5_extended, intraday_range_extended=True)
    assert settled.opportunities[0].lifecycle_status == "INVALIDATED_STOP_ZONE"
    assert settled.opportunities[0].audit_note == "INTRADAY_RANGE_EXTENDED_RR_BELOW_MIN"

    cutoff = OPEN + timedelta(minutes=5)
    card = build_decision_card_projection(
        cutoff,
        PERMISSION,
        H4,
        H1,
        PlaybookEvaluation((pending,), ()),
        evaluate_event_window(cutoff, ()),
        live_spot_price=D(3614),
        live_quote_at=cutoff,
        intraday_range_extended=True,
    )
    assert card["playbooks"][0]["lifecycle_status"] == "INVALIDATED_STOP_ZONE"
    assert card["playbooks"][0]["price_status"] == "INVALIDATED_STOP_ZONE"
    assert card["action_now"]["state"] != "CANDIDATE_ACTIONABLE"


def test_overlapping_entry_15m_stop_and_cross_bucket_late_15m_rollback():
    opened = position()  # long entry=3612 at 13:55 (OPEN + 10m), stop=3595

    # Case 1: Entry falls inside 13:45-14:00 (OPEN..OPEN+15m), post-entry 5m is missing, 15m hits stop 3590.
    m15_overlap_stop = bar(15, 3608, 3615, 3590, 3592, 15)
    (stopped_overlap,) = advance_simulated_positions((opened,), (m15_overlap_stop,), (), m15_overlap_stop["close_at"])
    assert stopped_overlap.status == "STOPPED_OUT"
    assert stopped_overlap.realized_r == D("-1")

    # Case 1b: Overlap 15m bar hitting ONLY TP2 without post-entry 5m must NOT gift pre-entry target profit.
    m15_overlap_tp = bar(15, 3608, 3675, 3605, 3672, 15)
    (no_gift,) = advance_simulated_positions((opened,), (m15_overlap_tp,), (), m15_overlap_tp["close_at"])
    assert no_gift.status == "OPEN"

    # Case 2: Later 5m bar 14:15-14:20 hits TP2 before earlier 14:00-14:15 15m bar (low=3590) arrives.
    m5_late_tp2 = bar(35, 3612, 3675, 3610, 3672, 5)
    m15_earlier_stop = bar(30, 3612, 3620, 3590, 3592, 15)
    (premature,) = advance_simulated_positions((opened,), (), (m5_late_tp2,), m5_late_tp2["close_at"])
    assert premature.status == "CLOSED_AT_TP2"
    (corrected,) = advance_simulated_positions(
        (premature,), (m15_earlier_stop,), (m5_late_tp2,), m5_late_tp2["close_at"]
    )
    assert corrected.status == "STOPPED_OUT"
    assert corrected.realized_r == D("-1")


def test_gap_past_stop_with_same_bar_target_still_marks_stop_gapped_through():
    opened = position()  # long entry=3612, stop=3595, 1R=17
    gap_and_spike = bar(15, 3580, 3675, 3572, 3650)
    (stopped,) = advance_simulated_positions((opened,), (), (gap_and_spike,), gap_and_spike["close_at"])
    assert stopped.status == "STOPPED_OUT"
    assert stopped.audit_note == "STOP_GAPPED_THROUGH"
    with localcontext() as context:
        context.prec = 50
        assert stopped.realized_r == (D(3572) - D(3612)) / D(17)


def test_settlement_invalidates_or_tightens_carried_setup_for_h4_obstacle():
    # Setup: long entry=3608-3612, stop=3595, tp1=3640.
    # Untouched 4H obstacle at 3620 leaves <1.5R -> terminal INVALIDATED_STOP_ZONE before 5m trigger can fire.
    blocked = settle((setup(),), 10, m5=entry_bars(), h4_state=H4State("BULLISH", D(3620)))
    assert blocked.opportunities[0].lifecycle_status == "INVALIDATED_STOP_ZONE"
    assert blocked.opportunities[0].audit_note == "H4_OBSTACLE_RR_BELOW_MIN"
    assert blocked.opened_positions == ()

    # Closer 4H obstacle at 3635 tightens worst_acceptable_price to 3611.00, so close=3612 becomes price-missed.
    tightened = settle((setup(),), 10, m5=entry_bars(3612), h4_state=H4State("BULLISH", D(3635)))
    assert tightened.opportunities[0].tp1_price == D(3635)
    assert tightened.opportunities[0].worst_acceptable_price == D("3611.00")
    assert tightened.opportunities[0].lifecycle_status == "PATTERN_CONFIRMED_PRICE_MISSED"
    assert tightened.opened_positions == ()


def test_off_grid_opened_at_overlap_and_non_terminal_late_15m_stop_rollback():
    # P0-A: Trigger 5m bar available_at is off-grid (13:55:02 and 13:55:00.000001).
    for delay in (timedelta(seconds=2), timedelta(microseconds=1)):
        bars = entry_bars()
        bars[1]["available_at"] = bars[1]["close_at"] + delay
        settled = settle((setup(),), 11, m5=bars)
        (opened,) = settled.opened_positions
        assert opened.opened_at == bars[1]["close_at"] + delay
        m15_overlap_stop = bar(15, 3608, 3615, 3590, 3592, 15)
        (stopped,) = advance_simulated_positions((opened,), (m15_overlap_stop,), (), m15_overlap_stop["close_at"])
        assert stopped.status == "STOPPED_OUT"
        assert stopped.realized_r == D("-1")

    # P0-B: Late uncovered 15m stop arrives after a neutral 5m bar (position still OPEN, evaluated_at=14:20).
    opened = position()
    m5_neutral = bar(35, 3612, 3620, 3608, 3615, 5)
    m15_earlier_stop = bar(30, 3612, 3620, 3590, 3592, 15)
    m15_overlap_stop = bar(15, 3608, 3615, 3590, 3592, 15)
    (still_open,) = advance_simulated_positions((opened,), (), (m5_neutral,), m5_neutral["close_at"])
    assert still_open.status == "OPEN" and still_open.evaluated_at == m5_neutral["close_at"]
    (stopped_from_open,) = advance_simulated_positions(
        (still_open,), (m15_earlier_stop,), (m5_neutral,), m5_neutral["close_at"]
    )
    assert stopped_from_open.status == "STOPPED_OUT" and stopped_from_open.realized_r == D("-1")
    (stopped_from_overlap,) = advance_simulated_positions(
        (still_open,), (m15_overlap_stop,), (m5_neutral,), m5_neutral["close_at"]
    )
    assert stopped_from_overlap.status == "STOPPED_OUT" and stopped_from_overlap.realized_r == D("-1")

    # P0-C: Late uncovered 15m stop arrives after a later 5m bar hit TP1 only (TRAILING_AFTER_TP1, closed_at=None).
    m5_tp1 = bar(35, 3612, 3642, 3610, 3638, 5)
    (trailing,) = advance_simulated_positions((opened,), (), (m5_tp1,), m5_tp1["close_at"])
    assert trailing.status == "TRAILING_AFTER_TP1" and trailing.closed_at is None
    (stopped_from_trailing,) = advance_simulated_positions(
        (trailing,), (m15_earlier_stop,), (m5_tp1,), m5_tp1["close_at"]
    )
    assert stopped_from_trailing.status == "STOPPED_OUT"
    assert stopped_from_trailing.realized_r == D("-1")
    assert stopped_from_trailing.tp1_hit_at is None
