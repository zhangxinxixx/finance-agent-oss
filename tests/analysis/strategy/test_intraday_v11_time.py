"""Independent time/source/config mutations of the passing synthetic S2."""

import ast
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D, localcontext
from pathlib import Path

import pytest

from apps.analysis.strategy.intraday_v11 import evaluate, fingerprint
from apps.analysis.strategy.intraday_v11.models import Spread, spread_hash
from apps.analysis.strategy.intraday_v11.structure import analyze_structure
from apps.analysis.strategy.intraday_v11.zones import build_zone
from tests.analysis.strategy.test_intraday_v11_core import (
    BASE,
    RULES,
    SOURCE,
    bar,
    baseline,
    patch_bar,
    positive,
    rejected,
    series,
)


def replace_series(data, tf, **changes):
    return replace(data, series=tuple(replace(s, **changes) if s.timeframe == tf else s for s in data.series))


@pytest.mark.parametrize("direction", ["long", "short"])
@pytest.mark.parametrize("flag", ["false", "true", 1, 0, None])
def test_closed_and_calendar_require_explicit_boolean_true(direction, flag):
    data = baseline(direction)
    positive(data)
    for tf in ("15m", "1H", "4H"):
        result = rejected(patch_bar(data, tf=tf, is_closed=flag), "BAR_NOT_CLOSED")
        assert not result.signal_formed and not result.signal_ready
        result = rejected(replace_series(data, tf, schedule_complete=flag), "CALENDAR_CONTRACT_INCOMPLETE")
        assert not result.signal_formed and not result.signal_ready


@pytest.mark.parametrize("tf", ["15m", "1H", "4H"])
@pytest.mark.parametrize(
    "condition", ["unclosed", "not_available", "received_after_available", "observed_after_received", "hash", "mixed"]
)
def test_each_timeframe_independently_blocks_invalid_frozen_version(tf, condition):
    data = baseline()
    positive(data)
    b = next(s for s in data.series if s.timeframe == tf).bars[-1]
    changes, reason = {
        "unclosed": ({"is_closed": False}, "BAR_NOT_CLOSED"),
        "not_available": (
            {"available_at": data.clock.decision_at + timedelta(microseconds=1)},
            "BAR_NOT_YET_AVAILABLE",
        ),
        "received_after_available": (
            {"received_at": b.available_at + timedelta(microseconds=1)},
            "TIME_CONTRACT_CONFLICT",
        ),
        "observed_after_received": (
            {"observed_at": b.received_at + timedelta(microseconds=1)},
            "TIME_CONTRACT_CONFLICT",
        ),
        "hash": ({"input_hash": "tampered"}, "INPUT_HASH_MISMATCH"),
        "mixed": ({"source": replace(SOURCE, vendor="different")}, "SOURCE_CONFLICT"),
    }[condition]
    modified = patch_bar(data, tf=tf, **changes)
    if condition == "hash":
        s = next(s for s in modified.series if s.timeframe == tf)
        modified = replace_series(modified, tf, bars=(*s.bars[:-1], replace(s.bars[-1], input_hash="tampered")))
    r = rejected(modified, reason)
    assert r.state is None  # blocked initialization, not a fabricated market failure


@pytest.mark.parametrize("direction", ["long", "short"])
@pytest.mark.parametrize("calendar_flag", [False, "false", 1])
def test_unproven_calendar_cannot_invent_window_expiry(direction, calendar_flag):
    data = baseline(direction, tail=[])
    armed = evaluate(data)
    assert armed.state.lifecycle == "armed"
    later = replace(
        data,
        previous=armed.state,
        clock=replace(
            data.clock,
            bar_cutoff=data.clock.bar_cutoff + timedelta(minutes=45),
            decision_at=data.clock.decision_at + timedelta(minutes=45),
        ),
    )
    later = replace_series(later, "15m", schedule_complete=calendar_flag)
    assert later.clock.decision_at < armed.state.setup_expires_at
    result = rejected(later, "CALENDAR_CONTRACT_INCOMPLETE")
    assert result.state.lifecycle == "armed"
    assert not result.signal_formed
    expired = replace(later, clock=replace(later.clock, decision_at=armed.state.setup_expires_at))
    result = rejected(expired, "CALENDAR_CONTRACT_INCOMPLETE")
    assert result.state.lifecycle == "expired"  # the frozen absolute deadline remains enforceable


@pytest.mark.parametrize("tf", ["1H", "4H"])
def test_missing_required_timeframe_and_same_boundary_wait_t02_t19(tf):
    data = baseline()
    positive(data)
    rejected(replace(data, series=tuple(s for s in data.series if s.timeframe != tf)), "REQUIRED_TIMEFRAME_MISSING")
    boundary = BASE + timedelta(hours=1)
    # This H1/H4 close is needed to know the still-current same-boundary state.
    delayed = patch_bar(data, tf=tf, available_at=data.clock.decision_at + timedelta(seconds=4))
    rejected(delayed, "BAR_NOT_YET_AVAILABLE")
    waited = replace(
        delayed, clock=replace(delayed.clock, decision_at=delayed.clock.decision_at + timedelta(seconds=4))
    )
    a = positive(waited)
    assert evaluate(waited) == a
    assert a.input_hash != positive(data).input_hash
    assert next(s for s in waited.series if s.timeframe == tf).bars[-1].slot.close_at == boundary


@pytest.mark.parametrize("tf", ["1H", "4H"])
def test_expected_higher_boundary_cannot_silently_reuse_previous_close(tf):
    data = baseline()
    positive(data)
    s = next(s for s in data.series if s.timeframe == tf)
    # Keep declared calendar: only remove the due row.
    r = rejected(replace_series(data, tf, bars=s.bars[:-1]), "REQUIRED_BAR_MISSING")
    assert r.state is None


@pytest.mark.parametrize("tf", ["1H", "4H"])
def test_stale_higher_structure_closes_current_signal_without_erasing_fact(tf):
    data = baseline()
    good = positive(data)
    stale = replace_series(replace(data, previous=good.state), tf, valid_until=data.clock.decision_at)
    r = rejected(stale, "STRUCTURE_STALE", "triggered", formed=True)
    assert r.state.signal == good.state.signal
    restored = positive(replace(data, previous=r.state))
    assert restored.state.signal == good.state.signal


@pytest.mark.parametrize(
    "field,value",
    [
        ("swing_n", None),
        ("swing_n", 0),
        ("swing_n", True),
        ("bos_buffer", None),
        ("touch_tolerance", D("-0.01")),
        ("close_location_min", D("1.01")),
        ("close_location_min", D("NaN")),
        ("retest_window_bars", 0),
        ("setup_ttl_seconds", None),
        ("tick_size", D("0")),
        ("required_width_terms", ()),
        ("required_width_terms", ("atr", "atr")),
    ],
)
def test_incomplete_or_illegal_research_config_never_inherits_prototype_defaults(field, value):
    data = baseline()
    positive(data)
    rejected(replace(data, rules=replace(RULES, **{field: value})), "RULE_CONFIG_INCOMPLETE")


def test_missing_declared_width_term_not_skipped_and_atr_definition():
    data = baseline()
    positive(data)
    required = replace(RULES, required_width_terms=("tick", "spread"))
    rejected(replace(data, rules=required), "ZONE_REQUIRED_WIDTH_MISSING")
    s = Spread(SOURCE, D("0.5"), BASE, BASE, BASE, BASE + timedelta(days=1), "test-spread-v1", "")
    s = replace(s, input_hash=spread_hash(s))
    positive(replace(data, rules=required, zone_request=replace(data.zone_request, spread=s)))
    atr_data = replace(data, rules=replace(RULES, required_width_terms=("atr",), k_vol=D("1")))
    zone = build_zone(atr_data)
    # True ranges include previous close gaps: max(3, |110-105|, |107-105|)=5,
    # then max(4, |108-109|, |104-109|)=5. SMA TR=5; mean range would be 3.5.
    assert zone.width_terms == (("atr", D("5")),)
    assert zone.raw_low == 105 and zone.raw_high == 115


def test_zone_and_threshold_must_exist_before_breakout_starts_t04():
    data = baseline()
    positive(data)
    start = data.series[0].bars[4].slot.open_at
    at_boundary = replace(data, zone_request=replace(data.zone_request, derived_at=start))
    positive(at_boundary)  # available exactly at start is usable
    too_late = replace(data, zone_request=replace(data.zone_request, derived_at=start + timedelta(microseconds=1)))
    rejected(too_late, "NEW_BREAK_REQUIRED", "watch")
    unconfirmed = replace(
        data,
        zone_request=replace(
            data.zone_request, width_cutoff=data.zone_request.pivot_at, derived_at=data.series[0].bars[1].available_at
        ),
    )
    rejected(unconfirmed, "ZONE_ANCHOR_UNCONFIRMED")


def test_missing_path_is_unknown_and_window_does_not_pause_t32_t33():
    positive(baseline())
    armed = evaluate(baseline(tail=[])).state
    data = baseline(tail=[(113, 115, 112, 114), (112, 115, 110.5, 114)])
    b = data.series[0].bars
    missing = replace_series(replace(data, previous=armed), "15m", bars=(*b[:5], b[-1]))
    r = rejected(missing, "REQUIRED_BAR_MISSING", "armed")
    # Full path can be reverified before exhaustion; data missing did not invent
    # disqualification, cancellation or a signal.
    positive(replace(data, previous=r.state))
    exhausted = baseline(tail=[(113, 115, 112, 114), (113, 115, 112, 114), (112, 115, 110.5, 114)])
    b = exhausted.series[0].bars
    missing_w = replace_series(replace(exhausted, previous=armed), "15m", bars=(*b[:5], *b[6:]))
    ended = rejected(missing_w, "SETUP_EXPIRED", "expired")
    rejected(replace(exhausted, previous=ended.state), "SETUP_EXPIRED", "expired")


def test_absolute_deadline_late_confirmation_cannot_trigger_t23():
    data = baseline()
    good = positive(data)
    deadline = good.state.setup_expires_at
    late = replace(data, clock=replace(data.clock, decision_at=deadline))
    r = rejected(late, "SETUP_EXPIRED", "expired")
    assert r.state.signal is None
    # Recovered final revised data does not create a new opportunity.
    rejected(replace(late, previous=r.state), "SETUP_EXPIRED", "expired")
    rejected(replace(late, previous=r.state, history_kind="FINAL_REVISED_RESEARCH"), "STATE_STREAM_CONFLICT", "expired")
    just_before = replace(data, clock=replace(data.clock, decision_at=deadline - timedelta(microseconds=1)))
    positive(just_before)


def test_no_fake_historical_receipt_or_availability_assumption_t31():
    data = baseline()
    positive(data)
    today = data.clock.decision_at + timedelta(days=1)
    revised = patch_bar(data, received_at=today, available_at=today)
    rejected(revised, "BAR_NOT_YET_AVAILABLE")
    final = positive(replace(data, history_kind="FINAL_REVISED_RESEARCH"))
    assert final.history_kind == "FINAL_REVISED_RESEARCH"
    rejected(replace(data, availability_assumption="pretend close arrival"), "AVAILABILITY_ASSUMPTION_CONFLICT")
    assumed = positive(replace(data, history_kind="ASSUMED_AVAILABILITY", availability_assumption="synthetic-delay-v1"))
    assert assumed.history_kind == "ASSUMED_AVAILABILITY"


@pytest.mark.parametrize(
    "kind",
    [
        "naive",
        "future_cutoff",
        "bad_start",
        "calendar_unattested",
        "calendar_gap",
        "duplicate",
        "unit",
        "price_precision",
    ],
)
def test_explicit_clock_calendar_price_and_identity_contracts(kind):
    data = baseline()
    positive(data)
    if kind == "naive":
        data = replace(data, clock=replace(data.clock, decision_at=data.clock.decision_at.replace(tzinfo=None)))
        reason = "TIME_CONTRACT_CONFLICT"
    elif kind == "future_cutoff":
        data = replace(data, clock=replace(data.clock, bar_cutoff=data.clock.decision_at + timedelta(seconds=1)))
        reason = "TIME_CONTRACT_CONFLICT"
    elif kind == "bad_start":
        data = replace(
            data, clock=replace(data.clock, evaluation_started_at=data.clock.decision_at + timedelta(seconds=1))
        )
        reason = "TIME_CONTRACT_CONFLICT"
    elif kind == "calendar_unattested":
        data, reason = replace_series(data, "15m", schedule_complete=False), "CALENDAR_CONTRACT_INCOMPLETE"
    elif kind == "calendar_gap":
        data, reason = (
            replace_series(data, "15m", continuous_from=BASE - timedelta(minutes=15)),
            "CALENDAR_CONTRACT_CONFLICT",
        )
    elif kind == "duplicate":
        s = data.series[0]
        data, reason = replace_series(data, "15m", bars=(*s.bars, s.bars[-1])), "BAR_ORDER_OR_DUPLICATE"
    elif kind == "unit":
        data, reason = patch_bar(data, source=replace(SOURCE, unit="USD/kg")), "SOURCE_CONFLICT"
    else:
        data, reason = patch_bar(data, close=D("114.001")), "PRICE_PRECISION_CONFLICT"
    rejected(data, reason)


def test_direction_loss_at_higher_boundary_invalidates_armed_not_just_new_candidates():
    data = baseline(tail=[(113, 115, 112, 114)] * 3)
    positive(baseline())
    armed = evaluate(baseline(tail=[])).state
    s = data.series[1]
    structure = analyze_structure(s.bars, RULES)
    close = structure.protection.price - D("1")
    end = data.series[0].bars[-1].slot.close_at
    b = bar("1H", type(s.bars[-1].slot)(s.bars[-1].slot.close_at, end), close, close + 1, close - 1, close)
    updated = series("1H", [*s.bars, b])
    data = replace(data, previous=armed, series=(data.series[0], updated, data.series[2]))
    rejected(data, "DIRECTION_INVALIDATED", "invalidated")


def test_core_is_independent_of_process_decimal_context():
    data = baseline()
    good = positive(data)
    with localcontext() as ctx:
        ctx.prec = 6
        assert evaluate(data) == good
        assert fingerprint(data) == fingerprint(baseline())


def test_pure_module_has_no_io_clock_database_or_legacy_runtime_dependencies():
    root = Path(__file__).resolve().parents[3] / "apps/analysis/strategy/intraday_v11"
    prohibited = {"os", "io", "pathlib", "requests", "httpx", "socket", "time", "sqlalchemy", "database", "subprocess"}
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(n.name.split(".")[0] in prohibited for n in node.names)
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in prohibited
            if isinstance(node, ast.Call):
                assert not (isinstance(node.func, ast.Name) and node.func.id in {"open", "eval", "exec", "__import__"})
                assert not (isinstance(node.func, ast.Attribute) and node.func.attr in {"now", "utcnow", "today"})


def test_rule_availability_threshold_and_nonrolling_explicit_grace():
    data = baseline()
    positive(data)
    start = data.series[0].bars[4].slot.open_at
    at_start = replace(data, zone_request=replace(data.zone_request, derived_at=start))
    positive(replace(at_start, rules=replace(RULES, available_at=start)))
    too_late = start + timedelta(microseconds=1)
    late_parameters = replace(
        data, rules=replace(RULES, available_at=too_late), zone_request=replace(data.zone_request, derived_at=too_late)
    )
    rejected(late_parameters, "NEW_BREAK_REQUIRED", "watch")
    rejected(
        replace(data, rules=replace(RULES, available_at=data.clock.decision_at + timedelta(seconds=1))),
        "RULE_CONFIG_NOT_YET_AVAILABLE",
    )
    rejected(replace(data, rules=replace(RULES, arrival_grace_seconds=None)), "RULE_CONFIG_INCOMPLETE")
    # TTL must extend beyond W's explicitly declared close plus both margins.
    rejected(replace(data, rules=replace(RULES, setup_ttl_seconds=2704)), "RULE_CONFIG_INCOMPLETE", "watch")
    s = data.series[0]
    rejected(replace_series(data, "15m", schedule=s.schedule[:6]), "RETEST_SCHEDULE_INCOMPLETE", "watch")


def test_available_at_equal_frozen_decision_is_usable():
    data = baseline()
    positive(data)
    b = data.series[0].bars[-1]
    positive(patch_bar(data, available_at=data.clock.decision_at))
    r = positive(replace(data, clock=replace(data.clock, decision_at=b.available_at)))
    assert r.state.signal.formed_at == r.state.signal.confirmed_available_at


def test_revisions_to_used_evidence_require_explicit_review_and_preserve_fact():
    data = baseline()
    good = positive(data)
    # Same numerical OHLC but a different used source version cannot silently
    # inherit a frozen signal; a correction/review event is a later integration.
    revised = patch_bar(replace(data, previous=good.state), source_revision="corrected-v2")
    r = rejected(revised, "FROZEN_EVIDENCE_CHANGED", "triggered", formed=True)
    assert r.state.signal == good.state.signal
    # Source and rule migrations never borrow this stream's old opportunity.
    rejected(
        replace(data, previous=good.state, rules=replace(RULES, revision="v2")),
        "CONFIG_CHANGED_REQUIRES_MIGRATION",
        "triggered",
        formed=True,
    )
    rejected(
        replace(data, previous=good.state, source=replace(SOURCE, source_version="v2")),
        "STATE_STREAM_CONFLICT",
        "triggered",
        formed=True,
    )


def test_last_bar_hard_cancel_and_direction_take_priority_over_late_shape():
    data = baseline(tail=[(113, 115, 112, 114), (113, 115, 112, 114), (112, 115, 110.5, 114)])
    good = positive(data)
    late = replace(data, clock=replace(data.clock, decision_at=good.state.setup_expires_at))
    rejected(patch_bar(late, low=D("108")), "HARD_CANCEL", "invalidated")


def test_frozen_input_rejects_mutable_collections():
    data = baseline()
    positive(data)
    rejected(replace(data, series=list(data.series)), "MUTABLE_INPUT_COLLECTION")


def test_prestate_incomplete_cannot_create_or_restore_a_technical_signal():
    data = baseline()
    good = positive(data)
    malformed = replace(good.state, frozen_rules=None)
    rejected(replace(data, previous=malformed), "PREVIOUS_STATE_INVALID", "triggered", formed=True)


def test_high_timeframe_evidence_revision_cannot_reuse_old_signal():
    data = baseline()
    good = positive(data)
    for tf in ("1H", "4H"):
        revised = patch_bar(replace(data, previous=good.state), tf=tf, source_revision="corrected-v2")
        r = rejected(revised, "FROZEN_EVIDENCE_CHANGED", "triggered", formed=True)
        assert r.state.signal == good.state.signal
    rejected(replace(data, previous=good.state, run_mode="SHADOW"), "STATE_STREAM_CONFLICT", "triggered", formed=True)


def test_unclosed_replacement_cannot_erase_or_reform_prior_signal_t01():
    data = baseline()
    good = positive(data)
    blocked = rejected(
        patch_bar(replace(data, previous=good.state), is_closed=False), "BAR_NOT_CLOSED", "triggered", formed=True
    )
    assert blocked.state.signal == good.state.signal
    recovered = positive(replace(data, previous=blocked.state))
    assert recovered.state.signal == good.state.signal
    assert recovered.state.zone_events == good.state.zone_events
