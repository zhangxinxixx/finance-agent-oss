"""SYNTHETIC_TEST only; every rejection starts from an asserted positive S2."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from apps.analysis.strategy.intraday_v11 import (
    Bar,
    Clock,
    EvaluationInput,
    RuleConfig,
    Series,
    Slot,
    Source,
    ZoneRequest,
    bar_hash,
    evaluate,
    fingerprint,
)
from apps.analysis.strategy.intraday_v11.models import ZoneEvent
from apps.analysis.strategy.intraday_v11.structure import analyze_structure, pivots
from apps.analysis.strategy.intraday_v11.zones import build_zone

BASE = datetime(2026, 11, 1, tzinfo=UTC)
SOURCE = Source(
    "SYNTHETIC:XAUUSD",
    "test-vendor",
    "test-otc",
    "mid",
    "USD",
    "USD/oz",
    "UTC",
    "SYNTHETIC_CALENDAR",
    "calendar-v1",
    "source-v1",
)
RULES = RuleConfig(
    revision="synthetic-v1",
    calibration="INITIAL_UNCALIBRATED",
    available_at=BASE - timedelta(days=10),
    swing_n=1,
    bos_buffer=D("0.1"),
    breakout_buffer=D("0.2"),
    touch_tolerance=D("0.1"),
    confirm_buffer=D("0.2"),
    close_location_min=D("0.7"),
    hard_cancel_buffer=D("1"),
    stop_buffer=D("0.5"),
    retest_window_bars=3,
    setup_ttl_seconds=7200,
    arrival_grace_seconds=3,
    processing_grace_seconds=1,
    tick_size=D("0.01"),
    display_tick=D("5"),
    atr_length=2,
    k_vol=D("0.1"),
    k_spread=D("1"),
    k_tick=D("100"),
    required_width_terms=("tick",),
)


def bar(tf, slot, o, h, low, c):
    close = slot.close_at
    value = Bar(
        SOURCE,
        tf,
        slot,
        D(str(o)),
        D(str(h)),
        D(str(low)),
        D(str(c)),
        close,
        close + timedelta(seconds=1),
        close + timedelta(seconds=2),
        True,
        "v1",
        "",
    )
    return replace(value, input_hash=bar_hash(value))


def changed_bar(value, **changes):
    value = replace(value, **changes)
    return replace(value, input_hash=bar_hash(value))


def series(tf, bars):
    return Series(
        tf,
        tuple(bars),
        tuple(b.slot for b in bars),
        bars[0].slot.open_at,
        bars[-1].slot.close_at,
        BASE + timedelta(days=2),
        True,
    )


def baseline(direction="long", tail=None):
    rows = [
        (104, 106, 103, 105),
        (108, 110, 107, 109),
        (106, 108, 104, 106),
        (108, 109, 107, 108),
        (110, 114, 110, 112),
    ]
    rows += tail if tail is not None else [(112, 115, 110.5, 114)]
    if direction == "short":
        rows = [(220 - o, 220 - low, 220 - h, 220 - c) for o, h, low, c in rows]
    m15 = [
        bar("15m", Slot(BASE + timedelta(minutes=15 * i), BASE + timedelta(minutes=15 * (i + 1))), *r)
        for i, r in enumerate(rows)
    ]
    higher = []
    for tf, hours in (("1H", 1), ("4H", 4)):
        end = BASE + timedelta(hours=1)
        centers = [80, 86, 82, 89, 84, 92, 87, 94]
        hb = []
        for i, c in enumerate(centers):
            slot = Slot(end - timedelta(hours=hours * (8 - i)), end - timedelta(hours=hours * (7 - i)))
            vals = (c, c + 1, c - 1, c)
            if direction == "short":
                vals = (220 - c, 221 - c, 219 - c, 220 - c)
            hb.append(bar(tf, slot, *vals))
        higher.append(series(tf, hb))
    cutoff = m15[-1].slot.close_at
    return EvaluationInput(
        SOURCE,
        Clock(cutoff, cutoff + timedelta(seconds=3), cutoff),
        (
            replace(
                series("15m", m15),
                schedule=tuple(
                    Slot(BASE + timedelta(minutes=15 * i), BASE + timedelta(minutes=15 * (i + 1))) for i in range(12)
                ),
            ),
            *higher,
        ),
        RULES,
        ZoneRequest(
            "15m",
            m15[1].slot.close_at,
            "high" if direction == "long" else "low",
            m15[2].slot.close_at,
            m15[2].available_at,
        ),
        direction,
        "SYNTHETIC_TEST",
        "REPLAY",
    )


def patch_bar(data, tf="15m", index=-1, **changes):
    items = []
    for s in data.series:
        if s.timeframe == tf:
            bars = list(s.bars)
            bars[index] = changed_bar(bars[index], **changes)
            s = replace(s, bars=tuple(bars))
        items.append(s)
    return replace(data, series=tuple(items))


def positive(data):
    r = evaluate(data)
    assert (r.signal_formed, r.signal_ready, r.state.lifecycle) == (True, True, "triggered"), r
    assert r.direction_permission == "ALLOW"
    return r


def rejected(data, reason, lifecycle=None, formed=False):
    r = evaluate(data)
    assert r.signal_formed is formed
    assert not r.signal_ready
    if lifecycle is not None:
        assert r.state.lifecycle == lifecycle
    assert reason in r.reasons, r
    return r


@pytest.mark.parametrize("direction", ["long", "short"])
def test_positive_full_chain_and_precise_provenance(direction):
    data = baseline(direction)
    result = positive(data)
    state = result.state
    assert state.break_event_id and state.signal.signal_event_id
    assert state.signal.bar_ref == data.series[0].bars[-1].ref
    assert state.signal.formed_at == data.clock.decision_at
    assert state.signal.confirmed_available_at == data.series[0].bars[-1].available_at
    assert state.signal.input_hash == result.input_hash
    assert state.frozen_zone.raw_low == D("109") and state.frozen_zone.raw_high == D("111")
    assert state.frozen_zone.display_low == 105 and state.frozen_zone.display_high == 115
    assert [(e.kind, e.confirmation_timeframe, e.lifecycle) for e in state.zone_events] == [
        ("INITIALIZED", "15m", "active"),
        ("BREAK", "15m", "retest_pending"),
        ("RETEST_CONFIRMED", "15m", "flipped"),
    ]
    assert result.actual_position == "unknown" and result.account_risk_status == "UNKNOWN"
    assert result.research_entry_status == "UNKNOWN" and not result.execution_ready and not result.live_order_enabled


@pytest.mark.parametrize("direction", ["long", "short"])
def test_armed_is_not_signal_and_breakout_bar_cannot_retest(direction):
    positive(baseline(direction))
    data = baseline(direction, tail=[])
    r = evaluate(data)
    assert (r.signal_formed, r.signal_ready, r.state.lifecycle) == (False, False, "armed")
    assert r.state.break_bar.ref == data.series[0].bars[-1].ref


@pytest.mark.parametrize("direction", ["long", "short"])
@pytest.mark.parametrize("failure", ["open_inside", "wrong_body", "close_threshold", "location", "zero_range"])
def test_first_touch_independent_rejection_boundaries(direction, failure):
    data = baseline(direction)
    positive(data)
    # Long cases mirrored to keep every unrelated predicate the same.
    changes = {
        "open_inside": {"open": D("111")},
        "wrong_body": {"open": D("114")},
        "close_threshold": {"open": D("111.1"), "close": D("111.2"), "high": D("111.3"), "low": D("110.9")},
        "location": {"high": D("120")},
        "zero_range": {"open": D("111"), "high": D("111"), "low": D("111"), "close": D("111")},
    }[failure]
    if direction == "short":
        mirrored = {"open": "open", "close": "close", "high": "low", "low": "high"}
        changes = {mirrored[k]: D("220") - v for k, v in changes.items()}
    rejected(patch_bar(data, **changes), "RETEST_RULE_FAILED", "disqualified")


@pytest.mark.parametrize("direction", ["long", "short"])
def test_first_bad_touch_not_skipped_for_later_perfect_bar(direction):
    positive(baseline(direction))
    data = baseline(direction, tail=[(111, 115, 110.5, 114), (112, 115, 110.5, 114)])
    rejected(data, "RETEST_RULE_FAILED", "disqualified")


@pytest.mark.parametrize("direction", ["long", "short"])
def test_no_retest_from_two_outside_closes_or_breakout_wick(direction):
    positive(baseline(direction))
    data = baseline(direction, tail=[(113, 115, 112, 114), (114, 116, 113, 115)])
    r = rejected(data, "RETEST_NOT_CONFIRMED", "armed")
    assert all(e.kind != "RETEST_CONFIRMED" for e in r.state.zone_events)
    # A wick through the breakout threshold, with close at it, cannot arm.
    data = baseline(direction)
    threshold = D("111.2") if direction == "long" else D("108.8")
    data = patch_bar(data, index=4, close=threshold)
    # Last bar can itself cross, but has no subsequent complete window.
    r = evaluate(data)
    assert not r.signal_formed and not r.signal_ready and r.state.lifecycle == "armed"


@pytest.mark.parametrize("direction", ["long", "short"])
def test_last_window_bar_touch_precedes_window_expiry(direction):
    positive(baseline(direction))
    valid = baseline(direction, tail=[(113, 115, 112, 114), (113, 115, 112, 114), (112, 115, 110.5, 114)])
    positive(valid)
    no_touch = baseline(direction, tail=[(113, 115, 112, 114)] * 3)
    rejected(no_touch, "RETEST_WINDOW_EXHAUSTED", "expired")


@pytest.mark.parametrize("direction", ["long", "short"])
def test_hard_cancel_inclusive_and_prior_to_confirmation(direction):
    data = baseline(direction)
    positive(data)
    # A strong closing rejection is insufficient if its wick hit hard cancel.
    changes = {"low": D("108")} if direction == "long" else {"high": D("112")}
    rejected(patch_bar(data, **changes), "HARD_CANCEL", "invalidated")
    positive(patch_bar(data, **({"low": D("108.01")} if direction == "long" else {"high": D("111.99")})))


@pytest.mark.parametrize("direction", ["long", "short"])
def test_actual_crossing_and_initial_role_required(direction):
    data = baseline(direction)
    positive(data)
    # Already outside when the geometry is first known: no new crossing.
    changes = {"close": D("112"), "high": D("113")} if direction == "long" else {"close": D("108"), "low": D("107")}
    r = rejected(patch_bar(data, index=3, **changes), "NEW_BREAK_REQUIRED", "watch")
    assert not any(e.kind == "BREAK" for e in r.state.zone_events)
    # Only change the established 15m role; all geometry and candles stay valid.
    good = positive(data).state
    prior = replace(
        good,
        lifecycle="watch",
        frozen_zone=None,
        frozen_rules=None,
        break_bar=None,
        break_event_id=None,
        setup_expires_at=None,
        signal=None,
        post_trigger_cancel=None,
        zone_events=(replace(good.zone_events[0], role="support" if direction == "long" else "resistance"),),
    )
    rejected(replace(data, previous=prior), "NEW_BREAK_REQUIRED", "watch")


@pytest.mark.parametrize("lifecycle", ["disqualified", "invalidated", "expired", "consumed"])
def test_terminal_identity_never_reopens_on_new_geometry_hash_or_reconnect(lifecycle):
    data = baseline()
    good = positive(data)
    terminal = replace(good.state, lifecycle=lifecycle, signal=None, terminal_reasons=("TEST_TERMINAL",))
    new_request = replace(
        data.zone_request,
        width_cutoff=data.series[0].bars[3].slot.close_at,
        derived_at=data.series[0].bars[3].available_at,
    )
    retried = replace(
        data,
        previous=terminal,
        zone_request=new_request,
        clock=replace(data.clock, decision_at=data.clock.decision_at + timedelta(seconds=1)),
    )
    r = rejected(retried, "TEST_TERMINAL", lifecycle)
    assert r.state.opportunity_key == good.state.opportunity_key
    assert r.input_hash != good.input_hash


def test_frozen_geometry_and_thresholds_survive_new_width_inputs_t09():
    data = baseline()
    positive(data)
    data = replace(patch_bar(data, index=4, high=D("150")), rules=replace(RULES, required_width_terms=("tick", "atr")))
    positive(data)
    s = data.series[0]
    cutoff = s.bars[4].slot.close_at
    before_retest = replace(
        data,
        series=(replace(s, bars=s.bars[:5], expected_latest_close=cutoff), *data.series[1:]),
        clock=replace(
            data.clock, bar_cutoff=cutoff, decision_at=cutoff + timedelta(seconds=3), evaluation_started_at=cutoff
        ),
    )
    armed = evaluate(before_retest).state
    assert armed.lifecycle == "armed"
    later_request = replace(data.zone_request, width_cutoff=s.bars[4].slot.close_at, derived_at=s.bars[4].available_at)
    changed = replace(data, previous=armed, zone_request=later_request)
    new_geometry = build_zone(changed)
    assert new_geometry.raw_high > armed.frozen_zone.raw_high
    assert new_geometry.geometry_version != armed.frozen_zone.geometry_version
    assert new_geometry.zone_anchor_id == armed.frozen_zone.zone_anchor_id
    r = positive(changed)
    assert r.state.frozen_zone == armed.frozen_zone
    assert r.state.break_event_id == armed.break_event_id


def test_signal_is_immutable_while_current_qualification_expires():
    data = baseline()
    good = positive(data)
    later = replace(data, previous=good.state, clock=replace(data.clock, decision_at=good.state.setup_expires_at))
    r = rejected(later, "SETUP_EXPIRED", "expired", formed=True)
    assert r.state.signal == good.state.signal


def test_post_trigger_stricter_cancel_not_applied_retroactively():
    data = baseline()
    positive(data)
    # Tightened cancel derives from the confirmed geometry and is retained.
    r = positive(data)
    assert r.state.post_trigger_cancel == D("108.50")
    assert r.state.zone_events[-1].at == r.state.signal.formed_at
    overlap = baseline(tail=[(112, 115, 110.5, 114), (112, 114, 108.5, 113)])
    rejected(replace(overlap, previous=r.state), "CANCEL_ACTIVATION_PATH_UNVERIFIABLE", "triggered", formed=True)
    newer = baseline(tail=[(112, 115, 110.5, 114), (113, 115, 112, 114), (112, 114, 108.5, 113)])
    newer = replace(newer, previous=r.state)
    later = rejected(newer, "HARD_CANCEL", "invalidated", formed=True)
    assert later.state.signal == r.state.signal
    # With a deeper legal confirming wick, SL cannot narrow that protection.
    deeper = positive(patch_bar(data, low=D("108.25")))
    assert deeper.state.post_trigger_cancel == D("108")


def test_role_timeframe_projection_t30_and_geometry_inherits_events():
    data = baseline()
    good = positive(data)
    watch = evaluate(baseline(tail=[])).state
    # Explicit prior non-active 15m role survives a geometry refresh.
    old = ZoneEvent("old-15", "RECLAIM_ATTEMPT", BASE, "15m", "prior-geometry", "resistance", "broken_pending", ())
    daily = ZoneEvent("old-day", "INITIALIZED", BASE, "1d", "daily-geometry", "resistance", "active", ())
    watch = replace(
        watch,
        lifecycle="watch",
        frozen_zone=None,
        frozen_rules=None,
        break_bar=None,
        break_event_id=None,
        setup_expires_at=None,
        zone_events=(old, daily),
    )
    r = rejected(replace(data, previous=watch), "NEW_BREAK_REQUIRED", "watch")
    assert daily in r.state.zone_events
    assert r.state.zone_events[-1].lifecycle == "broken_pending"
    assert all(e.confirmation_timeframe == "15m" for e in good.state.zone_events)


def test_determinism_semantic_hash_identity_and_no_input_mutation_t07():
    data = baseline()
    before = fingerprint(data)
    good = positive(data)
    assert evaluate(data) == evaluate(data) == good
    assert fingerprint(data) == before
    assert evaluate(replace(data, series=tuple(reversed(data.series)))) == good
    # Same semantic decimal value, independently constructed object.
    assert evaluate(patch_bar(data, close=D("114.000"))) == good
    with pytest.raises(FrozenInstanceError):
        data.rules.swing_n = 2
    retried = positive(replace(data, previous=good.state))
    assert retried.state.signal == good.state.signal
    assert retried.state.setup_id == good.state.setup_id
    assert retried.state.opportunity_key == good.state.opportunity_key
    assert retried.state.zone_events == good.state.zone_events
    assert evaluate(replace(data, direction="short")).input_hash != good.input_hash


def test_strict_equal_and_dual_pivots_and_no_rolling_proxy_bos_t03_t04():
    data = baseline()
    positive(data)
    b = data.series[0].bars[:3]
    assert pivots(b[:2], 1) == ()  # no right confirmation
    assert [p.side for p in pivots(b, 1)] == ["high"]
    equal = (b[0], changed_bar(b[1], high=b[0].high, open=D("105"), low=D("103"), close=D("105")), b[2])
    assert not pivots(equal, 1)
    dual = (b[0], changed_bar(b[1], low=D("100")), b[2])
    structure = analyze_structure(dual, RULES)
    assert structure.sequence == () and structure.protection is None
    assert any(e.kind == "DUAL_PIVOT" for e in structure.events)
    assert not any(e.kind == "BOS" for e in structure.events)
    assert not any(e.kind == "BOS" for e in analyze_structure(data.series[0].bars[:5], RULES).events)


def test_protection_destruction_and_old_sequence_cannot_resurrect():
    data = baseline()
    positive(data)
    s = data.series[1]
    bullish = analyze_structure(s.bars, RULES)
    assert bullish.trend == "bullish" and bullish.protection is not None
    threshold = bullish.protection.price - RULES.bos_buffer
    closing = bar(
        "1H",
        Slot(s.bars[-1].slot.close_at, s.bars[-1].slot.close_at + timedelta(hours=1)),
        threshold,
        threshold + 1,
        threshold - 1,
        threshold - D("0.01"),
    )
    recovery = bar("1H", Slot(closing.slot.close_at, closing.slot.close_at + timedelta(hours=1)), 95, 96, 94, 95)
    failed = analyze_structure((*s.bars, closing), RULES)
    recovered = analyze_structure((*s.bars, closing, recovery), RULES)
    assert failed.trend == recovered.trend == "transition"
    assert failed.protection is None and recovered.protection is None
    assert sum(e.kind == "structure_change_watch" for e in recovered.events) == 1
    # Equality at the protection-buffer boundary is not a strict closed break.
    equal = changed_bar(closing, close=threshold)
    assert analyze_structure((*s.bars, equal), RULES).trend == "bullish"


def test_opposite_direction_alignment_blocks_the_same_valid_shape():
    data = baseline()
    positive(data)
    bearish = baseline("short").series[2]
    rejected(replace(data, series=(data.series[0], data.series[1], bearish)), "DIRECTION_NOT_ALLOWED", "watch")


def test_1h_confirmed_swing_is_supported_zone_origin():
    data = baseline()
    positive(data)
    # Keep price shape centered at this independent confirmed H1 anchor.
    request = ZoneRequest(
        "1H",
        data.series[1].bars[5].slot.close_at,
        "high",
        data.series[0].bars[2].slot.close_at,
        data.series[0].bars[2].available_at,
    )
    z = build_zone(replace(data, zone_request=request))
    assert z.origin_timeframe == "1H" and z.anchor.side == "high"
    assert z.available_at >= z.anchor.available_at


@pytest.mark.parametrize("direction", ["long", "short"])
def test_touch_band_and_close_location_inclusive_exact_boundaries(direction):
    data = baseline(direction)
    positive(data)
    # Exact upper touch-band edge; one tick beyond has no first touch.
    touch = {"low": D("111.1")} if direction == "long" else {"high": D("108.9")}
    positive(patch_bar(data, **touch))
    missed = {"low": D("111.11")} if direction == "long" else {"high": D("108.89")}
    rejected(patch_bar(data, **missed), "RETEST_NOT_CONFIRMED", "armed")
    # At 0.7, body is directional, starts above U and still overlaps the band.
    location = {"open": D("111.3"), "low": D("110"), "high": D("115"), "close": D("113.5")}
    if direction == "short":
        keys = {"open": "open", "close": "close", "low": "high", "high": "low"}
        location = {keys[k]: D("220") - v for k, v in location.items()}
    positive(patch_bar(data, **location))
    below = {"close": D("113.49")} if direction == "long" else {"close": D("106.51")}
    rejected(patch_bar(patch_bar(data, **location), **below), "RETEST_RULE_FAILED", "disqualified")


def test_consecutive_same_side_replacement_and_equal_retains_earlier():
    positive(baseline())
    candles = []
    for i, high in enumerate([5, 10, 8, 12, 9, 11, 8]):
        candles.append(bar("1H", Slot(BASE + timedelta(hours=i), BASE + timedelta(hours=i + 1)), 3, high, 1, 3))
    s = analyze_structure(tuple(candles), RULES)
    assert [p.price for p in s.pivots] == [10, 12, 11]
    assert [(p.side, p.price, p.pivot_at) for p in s.sequence] == [("high", 12, candles[3].slot.close_at)]
    equal = [*candles[:5], changed_bar(candles[5], high=D("12")), candles[6]]
    assert analyze_structure(tuple(equal), RULES).sequence == s.sequence
    # The old prefix result has not been rewritten by later replacement.
    prefix = analyze_structure(tuple(candles[:3]), RULES)
    assert prefix.sequence[0].price == 10


def test_bos_is_once_per_point_and_protection_cannot_use_same_bar_future_pivot():
    data = baseline()
    positive(data)
    s = data.series[1]
    trend = analyze_structure(s.bars, RULES)
    bos = [e for e in trend.events if e.kind == "BOS"]
    assert len(bos) == 1
    assert trend.protection_origin == "BOS"
    assert trend.protection.pivot_at == s.bars[4].slot.close_at
    # The newer low at index 6 is only confirmed by index 7, the BOS bar.
    assert s.bars[6].slot.close_at != trend.protection.pivot_at
    last = s.bars[-1]
    later = bar("1H", Slot(last.slot.close_at, last.slot.close_at + timedelta(hours=1)), 95, 96, 94, 95)
    updated = analyze_structure((*s.bars, later), RULES)
    assert len([e for e in updated.events if e.kind == "BOS"]) == 1


def test_independent_post_destruction_structure_can_reestablish_direction():
    data = baseline()
    positive(data)
    s = data.series[1]
    closes = [80, 70, 76, 72, 79, 74, 82, 77, 84]
    new = tuple(
        bar(
            "1H",
            Slot(s.bars[-1].slot.close_at + timedelta(hours=i), s.bars[-1].slot.close_at + timedelta(hours=i + 1)),
            c,
            c + 1,
            c - 1,
            c,
        )
        for i, c in enumerate(closes)
    )
    destroyed = analyze_structure((*s.bars, new[0]), RULES)
    assert destroyed.trend == "transition" and not destroyed.sequence
    rebuilt = analyze_structure((*s.bars, *new), RULES)
    assert rebuilt.trend == "bullish" and rebuilt.protection
    assert all(p.confirmed_at > new[0].slot.close_at for p in rebuilt.sequence)


def test_triggered_signal_loses_direction_but_remains_immutable_history():
    data = baseline()
    good = positive(data)
    newer = baseline(tail=[(112, 115, 110.5, 114), (113, 115, 112, 114), (113, 115, 112, 114)])
    s = newer.series[1]
    end = newer.series[0].bars[-1].slot.close_at
    failing = bar("1H", Slot(s.bars[-1].slot.close_at, end), 80, 81, 79, 80)
    newer = replace(
        newer, previous=good.state, series=(newer.series[0], series("1H", [*s.bars, failing]), newer.series[2])
    )
    r = rejected(newer, "DIRECTION_INVALIDATED", "invalidated", formed=True)
    assert r.state.signal == good.state.signal


@pytest.mark.parametrize("direction", ["long", "short"])
def test_full_s2_chain_from_confirmed_one_hour_origin(direction):
    data = baseline(direction)
    positive(data)
    delta = D("-17") if direction == "long" else D("17")
    m15 = data.series[0]
    adjusted = tuple(
        changed_bar(b, **{k: getattr(b, k) + delta for k in ("open", "high", "low", "close")}) for b in m15.bars
    )
    request = replace(data.zone_request, timeframe="1H", pivot_at=data.series[1].bars[5].slot.close_at)
    r = positive(replace(data, series=(replace(m15, bars=adjusted), *data.series[1:]), zone_request=request))
    assert r.state.frozen_zone.origin_timeframe == "1H"
    assert r.state.zone_events[0].confirmation_timeframe == "15m"


def test_configured_swing_window_two_is_not_the_one_bar_test_convention():
    positive(baseline())
    rows = tuple(
        bar("1H", Slot(BASE + timedelta(hours=i), BASE + timedelta(hours=i + 1)), 3, h, 1, 3)
        for i, h in enumerate([5, 6, 10, 7, 6])
    )
    assert not pivots(rows[:4], 2)
    assert pivots(rows, 2)[0].confirmed_at == rows[4].slot.close_at
    assert pivots(rows, 1)[0].confirmed_at == rows[3].slot.close_at


def test_new_input_hash_does_not_create_new_opportunity_or_signal_identity():
    data = baseline()
    first = positive(data)
    new_clock = replace(data.clock, decision_at=data.clock.decision_at + timedelta(seconds=1))
    second = positive(replace(data, clock=new_clock))
    assert first.input_hash != second.input_hash
    assert first.state.opportunity_key == second.state.opportunity_key
    assert first.state.setup_id == second.state.setup_id
    assert first.state.break_event_id == second.state.break_event_id
    assert first.state.signal.signal_event_id == second.state.signal.signal_event_id


def test_higher_timeframe_role_cannot_substitute_for_missing_15m_role():
    data = baseline()
    good = positive(data)
    watch = replace(
        good.state,
        lifecycle="watch",
        frozen_zone=None,
        frozen_rules=None,
        break_bar=None,
        break_event_id=None,
        setup_expires_at=None,
        signal=None,
        post_trigger_cancel=None,
        zone_events=(replace(good.state.zone_events[0], confirmation_timeframe="1H"),),
    )
    rejected(replace(data, previous=watch), "ZONE_ROLE_UNVERIFIABLE", "watch")
