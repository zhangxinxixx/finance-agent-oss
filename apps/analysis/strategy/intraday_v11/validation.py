"""Frozen-input validation. No calendar guessing, default prices, or I/O."""

from dataclasses import fields
from datetime import datetime, timedelta
from decimal import Decimal

from .models import EvaluationInput, PROFILE, RuleConfig, Source, TERMINAL, bar_hash, spread_hash


def utc(value) -> bool:
    return isinstance(value, datetime) and value.utcoffset() == timedelta(0)


def number(value, *, positive=False) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and (value > 0 if positive else value >= 0)


def config_errors(r: RuleConfig) -> tuple[str, ...]:
    integers = (r.swing_n, r.retest_window_bars, r.setup_ttl_seconds, r.atr_length)
    distances = (
        r.bos_buffer,
        r.breakout_buffer,
        r.touch_tolerance,
        r.confirm_buffer,
        r.hard_cancel_buffer,
        r.stop_buffer,
        r.k_vol,
        r.k_spread,
        r.k_tick,
    )
    if not isinstance(r.required_width_terms, tuple) or not isinstance(r.optional_width_terms, tuple):
        return ("RULE_CONFIG_INCOMPLETE",)
    terms = r.required_width_terms + r.optional_width_terms
    valid = (
        bool(r.revision)
        and utc(r.available_at)
        and isinstance(r.required_width_terms, tuple)
        and isinstance(r.optional_width_terms, tuple)
        and r.calibration in {"INITIAL_UNCALIBRATED", "CALIBRATED_RESEARCH"}
        and r.profile == PROFILE
        and r.direction_profile == "S2_STRICT_ALIGNMENT_V1"
        and all(type(v) is int and v > 0 for v in integers)
        and all(type(v) is int and v >= 0 for v in (r.arrival_grace_seconds, r.processing_grace_seconds))
        and all(number(v) for v in distances)
        and number(r.tick_size, positive=True)
        and number(r.display_tick, positive=True)
        and number(r.close_location_min)
        and r.close_location_min <= 1
        and bool(r.required_width_terms)
        and len(set(terms)) == len(terms)
        and set(terms) <= {"atr", "spread", "tick"}
        and any(v > 0 for v in (r.k_vol, r.k_spread, r.k_tick))
    )
    return () if valid else ("RULE_CONFIG_INCOMPLETE",)


def source_valid(source: Source) -> bool:
    return all(isinstance(getattr(source, f.name), str) and getattr(source, f.name).strip() for f in fields(source))


def validate(data: EvaluationInput) -> tuple[str, ...]:
    errors = list(config_errors(data.rules))
    if not isinstance(data.series, tuple) or any(
        not isinstance(s.bars, tuple) or not isinstance(s.schedule, tuple) for s in data.series
    ):
        errors.append("MUTABLE_INPUT_COLLECTION")
    clock = data.clock
    if not all(utc(t) for t in (clock.bar_cutoff, clock.decision_at, clock.evaluation_started_at)):
        errors.append("TIME_CONTRACT_CONFLICT")
        return tuple(dict.fromkeys(errors))
    if clock.bar_cutoff > clock.decision_at or clock.evaluation_started_at > clock.decision_at:
        errors.append("TIME_CONTRACT_CONFLICT")
    if utc(data.rules.available_at) and data.rules.available_at > clock.decision_at:
        errors.append("RULE_CONFIG_NOT_YET_AVAILABLE")
    if not source_valid(data.source):
        errors.append("SOURCE_IDENTITY_INCOMPLETE")
    if data.run_mode not in {"SHADOW", "REPLAY", "REPAIR"}:
        errors.append("RUN_MODE_NOT_SUPPORTED")
    if data.direction not in {"long", "short"}:
        errors.append("DIRECTION_NOT_ALLOWED")
    if data.history_kind not in {"AS_KNOWN", "FINAL_REVISED_RESEARCH", "ASSUMED_AVAILABILITY", "SYNTHETIC_TEST"}:
        errors.append("HISTORY_IDENTITY_INVALID")
    if (data.history_kind == "ASSUMED_AVAILABILITY") != bool(data.availability_assumption):
        errors.append("AVAILABILITY_ASSUMPTION_CONFLICT")
    if {s.timeframe for s in data.series} != {"15m", "1H", "4H"} or len(data.series) != 3:
        errors.append("REQUIRED_TIMEFRAME_MISSING")
    for series in data.series:
        if series.schedule_complete is not True or not series.schedule:
            errors.append("CALENDAR_CONTRACT_INCOMPLETE")
            continue
        stamps = (series.continuous_from, series.expected_latest_close, series.valid_until)
        if not all(utc(t) for t in stamps) or any(not utc(t) for s in series.schedule for t in (s.open_at, s.close_at)):
            errors.append("TIME_CONTRACT_CONFLICT")
            continue
        if (
            series.schedule[0].open_at != series.continuous_from
            or not any(s.close_at == series.expected_latest_close for s in series.schedule)
            or any(series.expected_latest_close < s.close_at <= clock.bar_cutoff for s in series.schedule)
            or series.expected_latest_close > clock.bar_cutoff
            or any(s.open_at >= s.close_at for s in series.schedule)
            or any(a.close_at > b.open_at for a, b in zip(series.schedule, series.schedule[1:]))
        ):
            errors.append("CALENDAR_CONTRACT_CONFLICT")
        if series.valid_until <= clock.decision_at:
            errors.append("STRUCTURE_STALE")
        windows = {s.close_at: s for s in series.schedule if s.close_at <= clock.bar_cutoff}
        if len({s.close_at for s in series.schedule}) != len(series.schedule):
            errors.append("CALENDAR_CONTRACT_CONFLICT")
        closes = [b.slot.close_at for b in series.bars]
        if len(set(closes)) != len(closes) or closes != sorted(closes):
            errors.append("BAR_ORDER_OR_DUPLICATE")
        if set(closes) != set(windows):
            errors.append("REQUIRED_BAR_MISSING" if set(closes) < set(windows) else "BAR_OUTSIDE_SCHEDULE")
        for bar in series.bars:
            if bar.source != data.source or bar.timeframe != series.timeframe:
                errors.append("SOURCE_CONFLICT")
            if not all(
                utc(t)
                for t in (bar.slot.open_at, bar.slot.close_at, bar.observed_at, bar.received_at, bar.available_at)
            ):
                errors.append("TIME_CONTRACT_CONFLICT")
                continue
            if (
                windows.get(bar.slot.close_at) != bar.slot
                or bar.slot.open_at >= bar.slot.close_at
                or not bar.slot.close_at <= bar.observed_at <= bar.received_at <= bar.available_at
            ):
                errors.append("TIME_CONTRACT_CONFLICT")
            if bar.slot.close_at > clock.bar_cutoff:
                errors.append("BAR_AFTER_CUTOFF")
            if bar.available_at > clock.decision_at:
                errors.append("BAR_NOT_YET_AVAILABLE")
            if bar.is_closed is not True:
                errors.append("BAR_NOT_CLOSED")
            prices = (bar.open, bar.high, bar.low, bar.close)
            if (
                not all(number(p, positive=True) for p in prices)
                or not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
            ):
                errors.append("PRICE_CONTRACT_CONFLICT")
            elif number(data.rules.tick_size, positive=True) and any(p % data.rules.tick_size for p in prices):
                errors.append("PRICE_PRECISION_CONFLICT")
            if not bar.source_revision or bar.input_hash != bar_hash(bar):
                errors.append("INPUT_HASH_MISMATCH")
    z = data.zone_request
    if z.timeframe not in {"15m", "1H"} or z.side not in {"high", "low"}:
        errors.append("ZONE_ORIGIN_NOT_ALLOWED")
    if not all(utc(t) for t in (z.pivot_at, z.width_cutoff, z.derived_at)):
        errors.append("TIME_CONTRACT_CONFLICT")
    elif not z.pivot_at <= z.width_cutoff <= z.derived_at <= clock.decision_at:
        errors.append("ZONE_TIME_CONTRACT_CONFLICT")
    if utc(data.rules.available_at) and utc(z.derived_at) and data.rules.available_at > z.derived_at:
        errors.append("ZONE_TIME_CONTRACT_CONFLICT")
    if z.spread:
        s = z.spread
        if s.source != data.source:
            errors.append("SOURCE_CONFLICT")
        if not all(utc(t) for t in (s.observed_at, s.received_at, s.available_at, s.valid_until)):
            errors.append("TIME_CONTRACT_CONFLICT")
        elif not s.observed_at <= s.received_at <= s.available_at <= z.derived_at < s.valid_until:
            errors.append("SPREAD_TIME_CONTRACT_CONFLICT")
        if not number(s.value) or not s.source_revision or s.input_hash != spread_hash(s):
            errors.append("SPREAD_CONTRACT_CONFLICT")
    if data.previous:
        p = data.previous
        if p.evaluated_at is None or not utc(p.evaluated_at) or p.evaluated_at > clock.decision_at:
            errors.append("STATE_TIME_CONFLICT")
        if (
            p.lifecycle not in {"watch", "armed", "triggered", *TERMINAL}
            or not isinstance(p.zone_events, tuple)
            or (p.signal is not None and p.lifecycle in {"watch", "armed"})
            or (
                p.lifecycle in {"armed", "triggered"}
                and any(
                    v is None
                    for v in (p.frozen_zone, p.frozen_rules, p.break_bar, p.break_event_id, p.setup_expires_at)
                )
            )
            or (p.lifecycle == "triggered" and (p.signal is None or not number(p.post_trigger_cancel, positive=True)))
        ):
            errors.append("PREVIOUS_STATE_INVALID")
        if p.break_bar and (p.break_bar.source != data.source or p.break_bar.timeframe != "15m"):
            errors.append("PREVIOUS_STATE_INVALID")
        if p.setup_expires_at and not utc(p.setup_expires_at):
            errors.append("PREVIOUS_STATE_INVALID")
        if p.frozen_rules and config_errors(p.frozen_rules):
            errors.append("PREVIOUS_STATE_INVALID")
        if p.frozen_rules and p.frozen_rules != data.rules:
            errors.append("CONFIG_CHANGED_REQUIRES_MIGRATION")
    return tuple(dict.fromkeys(errors))
