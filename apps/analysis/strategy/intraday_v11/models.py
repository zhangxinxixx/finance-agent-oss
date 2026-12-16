"""Immutable inputs for the opt-in TECHNICAL_ONLY S2 research core.

All times, calendar windows, versions and parameters come from the caller.
There are deliberately no production parameter defaults or acquisition adapters.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from functools import wraps
from hashlib import sha256
import json
from typing import Literal

Timeframe = Literal["15m", "1H", "4H"]
Direction = Literal["long", "short"]
PROFILE = "S2_FIRST_TOUCH_SINGLE_BAR_V1"
SCHEMA = "gold-intraday-v1.1"
TERMINAL = frozenset({"disqualified", "invalidated", "expired", "consumed"})


def canonical(value):
    if is_dataclass(value):
        return {f.name: canonical(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        # normalize() uses the ambient decimal context and can round the hash.
        raw = format(value, "f")
        raw = raw.rstrip("0").rstrip(".") if "." in raw else raw
        return "0" if raw in {"-0", ""} else raw
    if isinstance(value, (tuple, list)):
        return [canonical(v) for v in value]
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    return value


def fixed_decimal(function):
    """Arithmetic must not depend on a worker's ambient decimal settings."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
            return function(*args, **kwargs)

    return wrapped


def fingerprint(value) -> str:
    return sha256(
        json.dumps(canonical(value), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Source:
    instrument_id: str
    vendor: str
    venue: str
    price_type: str
    currency: str
    unit: str
    source_timezone: str
    calendar_id: str
    calendar_version: str
    source_version: str


@dataclass(frozen=True)
class Slot:
    """An adapter-supplied trading window, never inferred by the core."""

    open_at: datetime
    close_at: datetime


@dataclass(frozen=True)
class Bar:
    source: Source
    timeframe: Timeframe
    slot: Slot
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    observed_at: datetime
    received_at: datetime
    available_at: datetime
    is_closed: bool
    source_revision: str
    input_hash: str

    @property
    def ref(self) -> str:
        return f"{self.timeframe}:{self.slot.close_at.isoformat()}:{self.source_revision}:{self.input_hash}"


def bar_hash(bar: Bar) -> str:
    return fingerprint({f.name: getattr(bar, f.name) for f in fields(bar) if f.name != "input_hash"})


@dataclass(frozen=True)
class Series:
    timeframe: Timeframe
    bars: tuple[Bar, ...]
    schedule: tuple[Slot, ...]
    # Attests the schedule enumerates every trading bar in this range.
    continuous_from: datetime
    expected_latest_close: datetime
    valid_until: datetime
    schedule_complete: bool


@dataclass(frozen=True)
class Clock:
    bar_cutoff: datetime
    decision_at: datetime
    evaluation_started_at: datetime


@dataclass(frozen=True)
class RuleConfig:
    revision: str
    calibration: str
    profile: str = PROFILE
    direction_profile: str = "S2_STRICT_ALIGNMENT_V1"
    available_at: datetime | None = None
    swing_n: int | None = None
    bos_buffer: Decimal | None = None
    breakout_buffer: Decimal | None = None
    touch_tolerance: Decimal | None = None
    confirm_buffer: Decimal | None = None
    close_location_min: Decimal | None = None
    hard_cancel_buffer: Decimal | None = None
    stop_buffer: Decimal | None = None
    retest_window_bars: int | None = None
    setup_ttl_seconds: int | None = None
    arrival_grace_seconds: int | None = None
    processing_grace_seconds: int | None = None
    tick_size: Decimal | None = None
    display_tick: Decimal | None = None
    atr_length: int | None = None
    k_vol: Decimal | None = None
    k_spread: Decimal | None = None
    k_tick: Decimal | None = None
    required_width_terms: tuple[str, ...] = ()
    optional_width_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class Spread:
    source: Source
    value: Decimal
    observed_at: datetime
    received_at: datetime
    available_at: datetime
    valid_until: datetime
    source_revision: str
    input_hash: str


def spread_hash(spread: Spread) -> str:
    return fingerprint({f.name: getattr(spread, f.name) for f in fields(spread) if f.name != "input_hash"})


@dataclass(frozen=True)
class ZoneRequest:
    timeframe: Literal["15m", "1H"]
    pivot_at: datetime  # pivot bar close timestamp, not its confirmation time
    side: Literal["high", "low"]
    width_cutoff: datetime
    derived_at: datetime  # actual completion of this geometry's pure preprocessing
    spread: Spread | None = None


@dataclass(frozen=True)
class Pivot:
    pivot_at: datetime
    confirmed_at: datetime
    available_at: datetime
    side: str
    price: Decimal
    refs: tuple[str, ...]


@dataclass(frozen=True)
class StructureEvent:
    kind: str
    at: datetime
    available_at: datetime
    pivot_at: datetime | None
    refs: tuple[str, ...]


@dataclass(frozen=True)
class Structure:
    trend: str
    protection: Pivot | None
    protection_origin: str | None
    sequence: tuple[Pivot, ...]
    pivots: tuple[Pivot, ...]
    events: tuple[StructureEvent, ...]


@dataclass(frozen=True)
class ZoneEvent:
    event_id: str
    kind: str
    at: datetime
    confirmation_timeframe: str
    geometry_version: str
    role: str
    lifecycle: str
    refs: tuple[str, ...]


@dataclass(frozen=True)
class Zone:
    zone_anchor_id: str
    zone_id: str
    geometry_version: str
    source: Source
    origin_timeframe: str
    anchor: Pivot
    raw_low: Decimal
    raw_high: Decimal
    display_low: Decimal
    display_high: Decimal
    available_at: datetime
    width_driver: str
    width_terms: tuple[tuple[str, Decimal], ...]
    missing_terms: tuple[str, ...]
    formula_version: str
    refs: tuple[str, ...]


@dataclass(frozen=True)
class Signal:
    signal_event_id: str
    formed_at: datetime
    confirmed_close_at: datetime
    confirmed_available_at: datetime
    bar_ref: str
    close: Decimal
    input_hash: str
    input_refs: tuple[str, ...]


@dataclass(frozen=True)
class State:
    stream_id: str
    opportunity_key: str
    setup_id: str
    direction: Direction
    lifecycle: str = "watch"
    frozen_zone: Zone | None = None
    frozen_rules: RuleConfig | None = None
    break_bar: Bar | None = None
    break_event_id: str | None = None
    setup_expires_at: datetime | None = None
    signal: Signal | None = None
    post_trigger_cancel: Decimal | None = None
    zone_events: tuple[ZoneEvent, ...] = ()
    terminal_reasons: tuple[str, ...] = ()
    evaluated_at: datetime | None = None


@dataclass(frozen=True)
class EvaluationInput:
    source: Source
    clock: Clock
    series: tuple[Series, ...]
    rules: RuleConfig
    zone_request: ZoneRequest
    direction: Direction
    history_kind: Literal["AS_KNOWN", "FINAL_REVISED_RESEARCH", "ASSUMED_AVAILABILITY", "SYNTHETIC_TEST"]
    run_mode: Literal["SHADOW", "REPLAY", "REPAIR"]
    previous: State | None = None
    availability_assumption: str | None = None


@dataclass(frozen=True)
class Result:
    input_hash: str
    input_manifest: tuple[str, ...]
    state: State | None
    signal_formed: bool
    signal_ready: bool
    direction_permission: str
    reasons: tuple[str, ...]
    structures: tuple[tuple[str, Structure], ...]
    history_kind: str
    run_mode: str
    schema_version: str = SCHEMA
    analysis_mode: str = "TECHNICAL_ONLY"
    technical_status: str = "UNKNOWN"
    quality_status: str = "NOT_EVALUATED"
    event_risk_status: str = "NOT_EVALUATED"
    entry_eligibility: str = "UNKNOWN"
    plan_risk_status: str = "UNKNOWN"
    account_risk_status: str = "UNKNOWN"
    actual_position: str = "unknown"
    research_entry_status: str = "UNKNOWN"
    execution_ready: bool = False
    live_order_enabled: bool = False
