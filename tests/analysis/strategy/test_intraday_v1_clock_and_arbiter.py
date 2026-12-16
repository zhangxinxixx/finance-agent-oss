from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest

from apps.analysis.strategy.intraday_v1.clock_and_day import (
    evaluate_event_window,
    is_5m_trigger_causally_after_15m,
    is_quiet_hours,
    quiet_hours_cutoff_utc,
    resolve_slot_schedule_utc,
    resolve_strategy_day,
)
from apps.analysis.strategy.intraday_v1.direction_arbiter import (
    H1State,
    H4State,
    analyze_h1_structure,
    analyze_h4_structure,
    arbitrate_direction,
)

BEIJING = ZoneInfo("Asia/Shanghai")
ORIGIN = datetime(2026, 12, 7, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


def local(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


@pytest.mark.parametrize(
    ("day", "europe", "ny"),
    [(date(2026, 12, 7), "07T14:25", "08T00:25"), (date(2026, 7, 7), "07T13:25", "07T23:25")],
)
def test_slot_schedule_and_strategy_day(day, europe, ny):
    slots = resolve_slot_schedule_utc(day)
    expected = {"ASIA_OPEN": "07T08:30", "EUROPE_PRE": europe, "NY_PRE": "07T20:00", "NY_MORNING_REVIEW": ny}
    assert {name: at.astimezone(BEIJING).strftime("%dT%H:%M") for name, at in slots.items()} == expected
    assert all(at.tzinfo is UTC and resolve_strategy_day(at) == day for at in slots.values())


def test_quiet_hours_inclusive_start_exclusive_end_and_winter_midnight():
    day = date(2026, 12, 7)
    assert resolve_strategy_day(local(8, 0, 25)) == day
    assert quiet_hours_cutoff_utc(day) == local(8, 2).astimezone(UTC)
    assert not is_quiet_hours(local(8, 1, 59))
    assert is_quiet_hours(local(8, 2))
    assert is_quiet_hours(local(8, 6, 59))
    assert not is_quiet_hours(local(8, 7))
    assert resolve_strategy_day(local(8, 6, 59)) == day
    assert resolve_strategy_day(local(8, 7)) == date(2026, 12, 8)
    with pytest.raises(ValueError, match="timezone-aware"):
        resolve_strategy_day(datetime(2026, 12, 7))


def test_cpi_pause_and_first_post_confirmation_5m():
    release = local(7, 21, 30)
    next_release = local(8, 2)
    events = [{"event_time": release.isoformat()}, {"scheduled_at": next_release}]
    before = evaluate_event_window(local(7, 20, 59), events)
    assert before.valid_until == local(7, 21)
    assert not before.new_entry_paused
    opening = evaluate_event_window(local(7, 21), events)
    assert opening.phase == "EVENT_PAUSE_WINDOW" and opening.slot_code == "EVENT_PRE_WARNING"
    assert opening.event.pause_start == local(7, 21)
    assert opening.valid_until == local(7, 21)
    assert evaluate_event_window(local(7, 21, 44), events).new_entry_paused
    post = evaluate_event_window(local(7, 21, 45), events)
    assert post.phase == post.slot_code == "EVENT_POST_EVAL"
    assert not post.new_entry_paused
    assert post.valid_until == local(8, 1, 30)
    assert not is_5m_trigger_causally_after_15m(local(7, 21, 40), post.event.post_eval_at)
    trigger_open = local(7, 21, 50) - timedelta(minutes=5)
    assert is_5m_trigger_causally_after_15m(trigger_open, post.event.post_eval_at)


def test_calendar_uses_only_visible_events_and_merges_overlapping_pauses():
    releases = [
        {"event_time": local(7, 21, 30)},
        {"event_time": local(7, 22), "available_at": local(7, 21, 35)},
    ]
    before = evaluate_event_window(local(7, 21, 34), releases)
    assert len(before.windows) == 1
    inside = evaluate_event_window(local(7, 21, 45), releases)
    assert inside.new_entry_paused and inside.event.event_at == local(7, 22)
    assert inside.expiry_for(local(7, 21, 31)) == local(7, 21)
    assert not evaluate_event_window(local(7, 22, 15), releases).new_entry_paused


OHLC_H1 = [
    (3508, 3500, 3504),
    (3506, 3498, 3502),
    (3504, 3490, 3499),
    (3510, 3499, 3508),
    (3516, 3505, 3513),
    (3520, 3510, 3516),
    (3517, 3509, 3511),
    (3514, 3505, 3508),
    (3510, 3500, 3506),
    (3513, 3505, 3511),
    (3518, 3509, 3515),
    (3524, 3512, 3522),
    (3526, 3499, 3505),
    (3509, 3496, 3498),
    (3510, 3498, 3505),
]


def bars(path, period=HOUR, direction="long"):
    result = []
    for index, (high, low, close) in enumerate(path, 1):
        if direction == "short":
            high, low, close = 7000 - low, 7000 - high, 7000 - close
        at = ORIGIN + index * period
        result.append(
            {"open_time": at - period, "close_at": at, "open": close, "high": high, "low": low, "close": close}
        )
    return result


@pytest.mark.parametrize(
    ("direction", "macro", "protected", "permission"),
    [("long", "BULLISH", "UPTREND_PROTECTED", "LONG_ONLY"), ("short", "BEARISH", "DOWNTREND_PROTECTED", "SHORT_ONLY")],
)
def test_causal_bos_wick_break_and_recovery(direction, macro, protected, permission):
    hourly = bars(OHLC_H1, direction=direction)
    pre_bos = analyze_h1_structure(hourly[::-1], (), hourly[10]["close_at"])
    assert pre_bos.h1_regime == "UNCLEAR"
    bos = analyze_h1_structure(hourly, (), hourly[11]["close_at"])
    assert bos.h1_regime == protected
    assert bos.h1_protection_level == D(3500)
    wick = analyze_h1_structure(hourly, (), hourly[12]["close_at"])
    assert wick.h1_regime == protected and wick.sweep_reclaim_candidate
    broken = analyze_h1_structure(hourly, (), hourly[13]["close_at"])
    decision = arbitrate_direction(macro, H4State(), broken)
    assert decision.action_state == "WAIT_H1_RECOVERY" and decision.allowed_direction == "NONE"
    assert decision.h1_recovery_level == D(3500) and decision.cancel_untriggered_directions == (direction,)
    reclaim_at = hourly[-1]["close_at"]
    top, bottom, end = (3503, 3499, 3502) if direction == "long" else (3501, 3497, 3498)
    retest = {"close_at": reclaim_at, "open": end, "high": top, "low": bottom, "close": end}
    assert analyze_h1_structure(hourly, (retest,), reclaim_at).h1_regime == "PROTECTION_BROKEN"
    m15_close = reclaim_at + timedelta(minutes=15)
    retest["close_at"] = m15_close
    not_yet_visible = {**retest, "available_at": m15_close + timedelta(seconds=1)}
    assert analyze_h1_structure(hourly, (not_yet_visible,), m15_close).h1_regime == "PROTECTION_BROKEN"
    restored = analyze_h1_structure(hourly, (retest,), m15_close)
    assert restored.h1_regime == protected and restored.h1_recovery_level is None
    assert arbitrate_direction(macro, H4State(macro), restored).allowed_direction == permission
    assert [change.regime for change in restored.transitions] == [protected, "PROTECTION_BROKEN", protected]


def test_bos_must_not_use_pivot_whose_confirmation_arrives_after_bar_open():
    hourly = bars(OHLC_H1[:12])
    hourly[10]["available_at"] = hourly[11]["close_at"]
    assert analyze_h1_structure(hourly, (), hourly[-1]["close_at"]).h1_regime == "UNCLEAR"


def test_4h_obstacle_and_strict_range_tests():
    h4 = bars([*OHLC_H1[:12], (3519, 3508, 3515), (3517, 3507, 3514)], timedelta(hours=4))
    assert analyze_h4_structure(h4, h4[-2]["close_at"]).h4_trend == "UNKNOWN"
    assert analyze_h4_structure(h4, h4[-1]["close_at"]) == H4State("BULLISH", D(3524))
    path = [
        (3509, 3504, 3506),
        (3514, 3508, 3510),
        (3520, 3510, 3515),
        (3515, 3507, 3509),
        (3510, 3503, 3506),
        (3507, 3500, 3504),
        (3510, 3504, 3507),
        (3514, 3507, 3510),
        (3519, 3510, 3515),
        (3514, 3509, 3510),
        (3510, 3505, 3507),
        (3507, 3501, 3504),
        (3511, 3505, 3507),
        (3514, 3507, 3510),
    ]
    h1 = bars(path)
    assert analyze_h1_structure(h1, (), h1[-2]["close_at"]).h1_range_bounds is None
    state = analyze_h1_structure(h1, (), h1[-1]["close_at"])
    assert state.h1_regime == "BOUNDED_RANGE" and state.h1_range_bounds == (D(3500), D(3520))
    middle = arbitrate_direction("NEUTRAL", H4State(), state, D(3510))
    assert middle.allowed_direction == "RANGE_EDGES" and middle.strategies == ()
    assert arbitrate_direction("NEUTRAL", H4State(), state, D(3519)).directions == ("short",)


@pytest.mark.parametrize(
    ("macro", "expected"),
    [
        ("BULLISH", ("LONG_ONLY", "NONE", "NONE", "NONE", "NONE")),
        ("BEARISH", ("NONE", "SHORT_ONLY", "NONE", "NONE", "NONE")),
        ("NEUTRAL", ("LONG_ONLY", "SHORT_ONLY", "RANGE_EDGES", "NONE", "NONE")),
        ("CONFLICTED", ("NONE", "NONE", "NONE", "NONE", "NONE")),
    ],
)
def test_macro_by_h1_permission_table(macro, expected):
    states = (
        H1State("UPTREND_PROTECTED", D(3500), protected_direction="long"),
        H1State("DOWNTREND_PROTECTED", D(3520), protected_direction="short"),
        H1State("BOUNDED_RANGE", h1_range_bounds=(D(3500), D(3520))),
        H1State("PROTECTION_BROKEN", D(3500), D(3500), protected_direction="long"),
        H1State("UNCLEAR"),
    )
    results = [arbitrate_direction(macro, H4State("BULLISH"), state, D(3501)) for state in states]
    assert tuple(item.allowed_direction for item in results) == expected
    for outcome in results:
        if outcome.allowed_direction in {"LONG_ONLY", "SHORT_ONLY"}:
            assert outcome.strategies == ("S1", "S2", "S3")
        elif outcome.allowed_direction == "RANGE_EDGES":
            assert outcome.strategies == ("S4",) and outcome.directions == ("long",)
        else:
            assert outcome.strategies == ()
    if macro == "CONFLICTED":
        assert all(item.action_state == "NO_TRADE" for item in results)
    else:
        assert results[3].action_state == "WAIT_H1_RECOVERY"
    if macro == "BULLISH":
        assert results[1].action_state == "WAIT_H1_RECOVERY" and results[1].h1_recovery_level == D(3520)


def test_h1_rebuilds_new_bos_after_protection_broken():
    # Start with the standard uptrend BOS -> break below 3500 at index 13 (leaving confirmed swing high 3526),
    # form a lower confirmed swing low (3480), then break above 3526 to establish a fresh uptrend BOS.
    extended = [
        *OHLC_H1[:14],
        (3495, 3480, 3484),
        (3494, 3485, 3492),
        (3505, 3490, 3502),
        (3520, 3500, 3516),
        (3532, 3514, 3529),
    ]
    hourly = bars(extended)
    broken = analyze_h1_structure(hourly, (), hourly[13]["close_at"])
    assert broken.h1_regime == "PROTECTION_BROKEN"
    rebuilt = analyze_h1_structure(hourly, (), hourly[-1]["close_at"])
    assert rebuilt.h1_regime == "UPTREND_PROTECTED"
    assert rebuilt.protected_direction == "long"
    assert rebuilt.h1_protection_level == D(3480)
