"""Deterministic, opt-in TECHNICAL_ONLY S2 kernel. No I/O or current clock."""

from dataclasses import replace
from datetime import timedelta

from .models import (
    EvaluationInput,
    Result,
    Signal,
    State,
    TERMINAL,
    ZoneEvent,
    fingerprint,
    fixed_decimal,
)
from .structure import analyze_structure, direction_permission
from .validation import validate
from .zones import ZoneUnavailable, build_zone, rounded


def _manifest(data):
    return (
        f"source:{fingerprint(data.source)}",
        f"rules:{data.rules.revision}:{fingerprint(data.rules)}",
        f"clock:{fingerprint(data.clock)}",
        f"previous:{fingerprint(data.previous)}",
        f"zone_request:{fingerprint(data.zone_request)}",
        f"direction:{data.direction}",
        f"run_mode:{data.run_mode}",
        f"history:{data.history_kind}:{data.availability_assumption}",
        *(
            f"calendar:{s.timeframe}:{fingerprint((s.schedule, s.continuous_from, s.expected_latest_close, s.valid_until, s.schedule_complete))}"
            for s in sorted(data.series, key=lambda s: s.timeframe)
        ),
        *(b.ref for s in sorted(data.series, key=lambda s: s.timeframe) for b in s.bars),
    )


def _expire_unknown(data, state):
    if state is None or state.lifecycle in TERMINAL:
        return state
    ended = state.setup_expires_at and data.clock.decision_at >= state.setup_expires_at
    if state.lifecycle == "armed" and state.break_bar:
        m15 = next((s for s in data.series if s.timeframe == "15m"), None)
        if m15 and m15.schedule_complete is True:
            due = [s for s in m15.schedule if state.break_bar.slot.close_at < s.close_at <= data.clock.bar_cutoff]
            ended = ended or len(due) >= state.frozen_rules.retest_window_bars
    if ended:
        return replace(
            state, lifecycle="expired", terminal_reasons=("SETUP_EXPIRED",), evaluated_at=data.clock.decision_at
        )
    return state


@fixed_decimal
def evaluate(data: EvaluationInput) -> Result:
    """Evaluate an immutable semantic input, including its explicit previous state.

    Returns technical truth only. A returned historical signal is never an order,
    an entry/risk approval, a persisted receipt or a current account assertion.
    """
    issues = validate(data)
    manifest = _manifest(data)
    input_hash = fingerprint(manifest)
    state = data.previous
    structures = ()
    permission = "UNKNOWN"

    def result(reasons=(), ready=False):
        formed = bool(state and state.signal)
        return Result(
            input_hash,
            manifest,
            state,
            formed,
            ready,
            permission,
            tuple(dict.fromkeys(reasons)),
            structures,
            data.history_kind,
            data.run_mode,
            technical_status="PASS" if ready else "UNKNOWN" if permission == "UNKNOWN" else "BLOCKED",
            quality_status=(
                "PARTIAL"
                if set(issues)
                & {"REQUIRED_BAR_MISSING", "REQUIRED_TIMEFRAME_MISSING", "BAR_NOT_YET_AVAILABLE", "STRUCTURE_STALE"}
                else "FAIL"
                if issues
                else "PASS"
            ),
        )

    stream_id = fingerprint((data.source, "TECHNICAL_ONLY", data.rules.profile, data.run_mode, data.history_kind))
    if state and (state.stream_id != stream_id or state.direction != data.direction):
        return result(("STATE_STREAM_CONFLICT",))
    if issues:
        # Bad/future/mixed evidence cannot create market invalidation or erase facts.
        # Time can still exhaust an already established opportunity.
        if not set(issues) & {
            "TIME_CONTRACT_CONFLICT",
            "STATE_TIME_CONFLICT",
            "SOURCE_CONFLICT",
            "CONFIG_CHANGED_REQUIRES_MIGRATION",
            "CALENDAR_CONTRACT_CONFLICT",
            "PREVIOUS_STATE_INVALID",
        }:
            state = _expire_unknown(data, state)
        return result((*issues, *(state.terminal_reasons if state and state.lifecycle in TERMINAL else ())))

    if state and state.frozen_zone:
        current_refs = {b.ref for s in data.series for b in s.bars}
        used_refs = {ref for ref in state.frozen_zone.refs if ref.startswith(("15m:", "1H:", "4H:"))}
        if state.break_bar:
            used_refs.add(state.break_bar.ref)
        for e in state.zone_events:
            if e.kind == "BREAK":
                used_refs.update(ref for ref in e.refs if ref.startswith(("15m:", "1H:", "4H:")))
        if state.signal:
            used_refs.update(ref for ref in state.signal.input_refs if ref.startswith(("15m:", "1H:", "4H:")))
        if not used_refs <= current_refs:
            state = _expire_unknown(data, state)
            return result(("FROZEN_EVIDENCE_CHANGED",))

    series = {s.timeframe: s for s in data.series}

    def directions(cutoff):
        return tuple(
            (tf, analyze_structure(tuple(b for b in series[tf].bars if b.slot.close_at <= cutoff), data.rules))
            for tf in ("1H", "4H")
        )

    structures = directions(data.clock.bar_cutoff)
    permission = direction_permission(structures[0][1], structures[1][1], data.direction)
    if state and state.lifecycle in TERMINAL:
        return result(state.terminal_reasons)

    try:
        current_zone = build_zone(data)
    except ZoneUnavailable as exc:
        if state and state.frozen_zone:
            # Current geometry is not an input of the old frozen setup.
            current_zone = state.frozen_zone
        else:
            return result((str(exc),))
    key = fingerprint((stream_id, current_zone.zone_anchor_id, data.direction, data.rules.profile))
    if state and state.opportunity_key != key:
        return result(("STATE_OPPORTUNITY_CONFLICT",))
    if state is None:
        state = State(stream_id, key, fingerprint((key, "setup")), data.direction)
    zone = state.frozen_zone or current_zone
    rules = state.frozen_rules or data.rules
    long = state.direction == "long"
    initial_role = "resistance" if zone.anchor.side == "high" else "support"

    def event(kind, at, role, lifecycle, refs):
        return ZoneEvent(
            fingerprint((state.setup_id, kind, at, zone.geometry_version)),
            kind,
            at,
            "15m",
            zone.geometry_version,
            role,
            lifecycle,
            refs,
        )

    projections = [e for e in state.zone_events if e.confirmation_timeframe == "15m"]
    if state.zone_events and not projections:
        return result(("ZONE_ROLE_UNVERIFIABLE",))
    if not state.zone_events:
        state = replace(
            state, zone_events=(event("INITIALIZED", zone.available_at, initial_role, "active", zone.refs),)
        )
    elif state.lifecycle == "watch" and projections[-1].geometry_version != zone.geometry_version:
        # Geometry never wipes role history, even before a setup is armed.
        old = next(e for e in reversed(state.zone_events) if e.confirmation_timeframe == "15m")
        state = replace(
            state,
            zone_events=(
                *state.zone_events,
                event("GEOMETRY_UPDATED", zone.available_at, old.role, old.lifecycle, zone.refs),
            ),
        )

    threshold = zone.raw_high + rules.breakout_buffer if long else zone.raw_low - rules.breakout_buffer
    raw_cancel = zone.raw_low - rules.hard_cancel_buffer if long else zone.raw_high + rules.hard_cancel_buffer
    bars = series["15m"].bars
    m15_by_close = {b.slot.close_at: b for b in bars}
    # Every higher-timeframe closure is also an invalidation checkpoint.
    timeline = sorted({b.slot.close_at for s in data.series for b in s.bars})
    signal_at_start = state.signal
    reasons = []
    for cutoff in timeline:
        if state.lifecycle in TERMINAL:
            break
        if state.break_bar and cutoff <= state.break_bar.slot.close_at:
            continue
        if signal_at_start and cutoff <= signal_at_start.confirmed_close_at:
            continue
        one, four = directions(cutoff)
        allowed = direction_permission(one[1], four[1], data.direction)
        bar = m15_by_close.get(cutoff)
        if state.lifecycle in {"armed", "triggered"}:
            # UNKNOWN blocks current qualification; an explicit direction loss
            # consumes this opportunity even if the old trend later returns.
            if allowed == "OBSERVE_ONLY":
                state = replace(state, lifecycle="invalidated", terminal_reasons=("DIRECTION_INVALIDATED",))
                break
            if bar:
                raw_hit = bar.low <= raw_cancel if long else bar.high >= raw_cancel
                tightened_hit = bool(state.signal) and (
                    bar.low <= state.post_trigger_cancel if long else bar.high >= state.post_trigger_cancel
                )
                definitely_active = bool(state.signal) and bar.slot.open_at >= state.signal.formed_at
                if raw_hit or (tightened_hit and definitely_active):
                    state = replace(state, lifecycle="invalidated", terminal_reasons=("HARD_CANCEL",))
                    break
                if tightened_hit and bar.slot.open_at < state.signal.formed_at < bar.slot.close_at:
                    # The OHLC extremum may precede activation; no intrabar path
                    # is supplied. Preserve the fact, block present qualification.
                    reasons.append("CANCEL_ACTIVATION_PATH_UNVERIFIABLE")
        if not bar:
            continue
        index = bars.index(bar)
        if state.lifecycle == "watch":
            if index == 0 or allowed != "ALLOW":
                continue
            previous = bars[index - 1]
            # The zone and threshold must exist before this bar starts.
            # The prior close need only be available by the frozen decision.
            if zone.available_at > bar.slot.open_at:
                continue
            role = next(e for e in reversed(state.zone_events) if e.confirmation_timeframe == "15m")
            if role.role != ("resistance" if long else "support") or role.lifecycle != "active":
                continue
            crossed = previous.close <= threshold < bar.close if long else previous.close >= threshold > bar.close
            if not crossed:
                continue
            future = [s for s in series["15m"].schedule if s.close_at > bar.slot.close_at]
            if len(future) < rules.retest_window_bars:
                reasons.append("RETEST_SCHEDULE_INCOMPLETE")
                break
            expires = bar.slot.close_at + timedelta(seconds=rules.setup_ttl_seconds)
            last_arrival = future[rules.retest_window_bars - 1].close_at + timedelta(
                seconds=rules.arrival_grace_seconds + rules.processing_grace_seconds
            )
            if expires <= last_arrival:
                reasons.append("RULE_CONFIG_INCOMPLETE")
                break
            break_id = fingerprint((key, previous.ref, bar.ref, threshold))
            state = replace(
                state,
                lifecycle="armed",
                frozen_zone=zone,
                frozen_rules=rules,
                break_bar=bar,
                break_event_id=break_id,
                setup_expires_at=expires,
                zone_events=(
                    *state.zone_events,
                    event(
                        "BREAK",
                        data.clock.decision_at,
                        initial_role,
                        "retest_pending",
                        tuple(
                            dict.fromkeys(
                                (
                                    previous.ref,
                                    bar.ref,
                                    *(
                                        b.ref
                                        for tf in ("1H", "4H")
                                        for b in series[tf].bars
                                        if b.slot.close_at <= cutoff
                                    ),
                                )
                            )
                        ),
                    ),
                ),
            )
            # The breakout candle never doubles as a retest (or trigger).
            continue
        if state.lifecycle != "armed":
            continue
        count = sum(state.break_bar.slot.close_at < s.close_at <= cutoff for s in series["15m"].schedule)
        if count > rules.retest_window_bars:
            state = replace(state, lifecycle="expired", terminal_reasons=("RETEST_WINDOW_EXHAUSTED",))
            break
        touched = bar.low <= zone.raw_high + rules.touch_tolerance and bar.high >= zone.raw_low - rules.touch_tolerance
        if touched:
            span = bar.high - bar.low
            qualified = span > 0 and (
                (
                    bar.open > zone.raw_high
                    and bar.close > zone.raw_high + rules.confirm_buffer
                    and bar.close > bar.open
                    and (bar.close - bar.low) / span >= rules.close_location_min
                    and bar.low > raw_cancel
                )
                if long
                else (
                    bar.open < zone.raw_low
                    and bar.close < zone.raw_low - rules.confirm_buffer
                    and bar.close < bar.open
                    and (bar.high - bar.close) / span >= rules.close_location_min
                    and bar.high < raw_cancel
                )
            )
            if not qualified:
                state = replace(state, lifecycle="disqualified", terminal_reasons=("RETEST_RULE_FAILED",))
            elif allowed != "ALLOW":
                # Unknown first-touch eligibility may not be skipped.
                reasons.append("PATH_UNVERIFIABLE")
                break
            elif data.clock.decision_at >= state.setup_expires_at:
                state = replace(state, lifecycle="expired", terminal_reasons=("SETUP_EXPIRED",))
            else:
                used_bars = tuple(b for tf in ("15m", "1H", "4H") for b in series[tf].bars if b.slot.close_at <= cutoff)
                formed_at = max(zone.available_at, *(b.available_at for b in used_bars))
                used_refs = tuple(dict.fromkeys((*zone.refs, *(b.ref for b in used_bars))))
                signal = Signal(
                    fingerprint((state.setup_id, state.break_event_id, bar.ref, rules.profile)),
                    data.clock.decision_at,
                    cutoff,
                    formed_at,
                    bar.ref,
                    bar.close,
                    input_hash,
                    used_refs,
                )
                stop = (
                    rounded(min(zone.raw_low, bar.low) - rules.stop_buffer, rules.tick_size, up=False)
                    if long
                    else rounded(max(zone.raw_high, bar.high) + rules.stop_buffer, rules.tick_size, up=True)
                )
                cancel = max(raw_cancel, stop) if long else min(raw_cancel, stop)
                state = replace(
                    state,
                    lifecycle="triggered",
                    signal=signal,
                    post_trigger_cancel=cancel,
                    zone_events=(
                        *state.zone_events,
                        event(
                            "RETEST_CONFIRMED",
                            data.clock.decision_at,
                            "support" if long else "resistance",
                            "flipped",
                            (bar.ref,),
                        ),
                    ),
                )
            # Last allowed bar gets its confirmation chance before expiry.
        elif count == rules.retest_window_bars:
            state = replace(state, lifecycle="expired", terminal_reasons=("RETEST_WINDOW_EXHAUSTED",))
    if state.lifecycle not in TERMINAL and state.setup_expires_at and data.clock.decision_at >= state.setup_expires_at:
        state = replace(state, lifecycle="expired", terminal_reasons=("SETUP_EXPIRED",))
    state = replace(state, evaluated_at=data.clock.decision_at)
    if state.lifecycle in TERMINAL:
        reasons.extend(state.terminal_reasons)
    if permission != "ALLOW":
        reasons.append("DIRECTION_UNKNOWN" if permission == "UNKNOWN" else "DIRECTION_NOT_ALLOWED")
    ready = (
        state.lifecycle == "triggered"
        and state.signal is not None
        and permission == "ALLOW"
        and data.clock.decision_at < state.setup_expires_at
        and not reasons
    )
    if state.lifecycle == "armed" and not reasons:
        reasons.append("RETEST_NOT_CONFIRMED")
    if state.lifecycle == "watch" and not reasons:
        reasons.append("NEW_BREAK_REQUIRED")
    return result(reasons, ready)
