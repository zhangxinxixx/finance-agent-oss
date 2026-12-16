"""Detect V1.0 setups and track the causal 15m → 5m confirmation sequence."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from hashlib import sha256
from typing import Any

from apps.features.research.level_lifecycle import evaluate_level_interactions

from ..intraday_v11.models import fingerprint, fixed_decimal
from .clock_and_day import (
    EventWindowState,
    evaluate_event_window,
    is_5m_trigger_causally_after_15m,
    is_quiet_hours,
    resolve_strategy_day,
)
from .direction_arbiter import DirectionDecision, H4State
from .execution_math import DEFAULT_RULES, RuleParams, compute_rr, compute_stop_price, compute_worst_acceptable_price
from .models import M5, M15, Bar, BarInputs, Direction, closed_bars, confirmed_swings, decimal, sign, utc

PENDING = frozenset({"WAITING_15M", "ARMED_WAITING_5M"})
PRICE_CENT = Decimal("0.01")  # The opportunity ledger and strategy card use two price decimals.


@dataclass(frozen=True)
class AnchorZone:
    level_id: str
    low: Decimal
    high: Decimal
    role: str
    published_at: datetime
    s1_body_edge: Decimal | None = None
    s1_candle_close_at: datetime | None = None

    def edges(self, direction: Direction) -> tuple[Decimal, Decimal]:
        return (self.low, self.high) if direction == "long" else (-self.high, -self.low)

    def touches(self, bar: Bar) -> bool:
        return bar.low <= self.high and bar.high >= self.low


@dataclass(frozen=True)
class MicroStructure:
    last_close_at: datetime
    test_extreme: Decimal
    trigger_level: Decimal
    phase: str


@dataclass(frozen=True)
class Opportunity:
    opportunity_id: str
    strategy_day: date
    anchor: AnchorZone
    direction: Direction
    primary_strategy: str
    created_at: datetime
    valid_until: datetime
    entry_zone_low: Decimal
    entry_zone_high: Decimal
    stop_price: Decimal
    tp1_price: Decimal
    tp2_price: Decimal | None
    worst_acceptable_price: Decimal
    planned_rr_at_mid: Decimal | None
    planned_rr_at_worst: Decimal
    estimated_cost_usd: Decimal
    lifecycle_status: str = "WAITING_15M"
    confirmation_strategy: str | None = None
    confirm_15m_closed_at: datetime | None = None
    confirmation_available_at: datetime | None = None
    trigger_5m_closed_at: datetime | None = None
    trigger_available_at: datetime | None = None
    trigger_reference_price: Decimal | None = None
    role_rank: str = "primary"
    h4_aligned: bool = False
    ema26_15m: Decimal | None = None
    micro: MicroStructure | None = None
    evaluated_at: datetime | None = None
    audit_note: str | None = None

    @property
    def anchor_zone_id(self) -> str:
        return self.anchor.level_id


@dataclass(frozen=True)
class MarketObservation:
    anchor_zone_id: str
    direction: Direction
    strategy: str
    confirmed_at: datetime


@dataclass(frozen=True)
class PlaybookEvaluation:
    candidates: tuple[Opportunity, ...]
    market_observations: tuple[MarketObservation, ...]


def opportunity_id(strategy_day: date, anchor_zone_id: str, direction: Direction) -> str:
    key = "|".join((strategy_day.isoformat(), anchor_zone_id, direction))
    return "opp-" + sha256(key.encode()).hexdigest()[:16]


@fixed_decimal
def mapped_option_levels(option_price_map: Mapping[str, Any], published_at: datetime) -> list[dict[str, Any]]:
    """Adapt T03 calculated spot zones to the level-lifecycle input contract."""
    basis = option_price_map.get("sync_basis", {})
    if basis.get("status") != "mapped":
        return []
    reference_price = decimal(basis["spot_price"])
    published = utc(published_at)
    if any(utc(option_price_map[key]) > published for key in ("gc_quote_at", "spot_quote_at")):
        raise ValueError("mapped option quotes postdate publication")
    levels = []
    for zone in option_price_map["calculated_spot_zones"]:
        if zone["coordinate_space"] != "XAUUSD_spot" or zone["epistemic_layer"] != "CALCULATED":
            continue
        role = zone["role"]
        initial_role = (
            "resistance"
            if role == "call_wall" or role.endswith("resistance")
            else "support"
            if role in {"put_wall", "tail_protection"} or role.endswith("support")
            else "boundary"
        )
        identity = fingerprint((option_price_map["underlying_gc_contract"], zone["expiry"], role, zone["strike"]))
        low, high = zone["mapped_spot_band"]
        levels.append(
            {
                "level_id": "cme-" + identity[:16],
                "zone_low": low,
                "zone_high": high,
                "published_at": published,
                "initial_role": initial_role,
                "reference_price": reference_price,
                "coordinate_space": "XAUUSD_spot",
            }
        )
    return levels


def _level(row: Mapping[str, Any], as_of: datetime, s1_structure_pricing: bool) -> AnchorZone | None:
    published = utc(row["published_at"])
    if published > as_of or row.get("coordinate_space", "XAUUSD_spot") != "XAUUSD_spot":
        return None
    if any(row.get(key) is not None and utc(row[key]) > as_of for key in ("first_touched_at", "state_changed_at")):
        raise ValueError("level lifecycle postdates the playbook cutoff")
    low, high = decimal(row["zone_low"]), decimal(row["zone_high"])
    if not 0 < low <= high:
        raise ValueError("invalid spot level band")
    point = AnchorZone(row["level_id"], low, high, row["initial_role"], published)
    body_edge, candle_close_at = row.get("s1_body_edge"), row.get("s1_candle_close_at")
    if not s1_structure_pricing or body_edge is None or not isinstance(candle_close_at, (datetime, str)):
        return point
    try:
        edge, closed_at = decimal(body_edge), utc(candle_close_at)
    except (InvalidOperation, ValueError, TypeError):
        # The published level remains evidence for targets and the other playbooks.
        return point
    if closed_at > published:
        return point
    return replace(point, s1_body_edge=edge, s1_candle_close_at=closed_at)


def _pattern(
    anchor: AnchorZone,
    direction: Direction,
    prior: Bar | None,
    bar: Bar,
) -> str | None:
    if bar.open_at < anchor.published_at:
        return None
    side = sign(direction)
    near, far = anchor.edges(direction)
    close = side * bar.close
    supported = anchor.role in {"boundary", ("support" if side == 1 else "resistance")}
    opposed = anchor.role in {"boundary", ("resistance" if side == 1 else "support")}
    if supported and side * bar.open >= near and side * bar.adverse_extreme(direction) < near < close:
        return "S3"
    if prior is None or prior.close_at != bar.open_at or side * bar.open >= close:
        return None
    if opposed and side * prior.close <= far < close and side * bar.open <= far:
        return "S2"
    if supported and side * prior.close > far and close > far and anchor.touches(bar):
        return "S1"
    return None


def _stop_swing(
    pattern: str | None,
    direction: Direction,
    bars: tuple[Bar, ...],
    bar: Bar,
) -> Decimal | None:
    if pattern in {"S1", "S3", "S4"}:
        return bar.adverse_extreme(direction)
    side = "low" if direction == "long" else "high"
    return next(
        (p.price for p in reversed(confirmed_swings(bars)) if p.side == side and p.available_at <= bar.open_at),
        None,
    )


def _execution_prices(
    direction: Direction,
    low: Decimal,
    high: Decimal,
    stop: Decimal,
    tp1: Decimal,
    params: RuleParams,
    *,
    structure_band: bool = False,
) -> tuple[Decimal, Decimal | None, Decimal] | None:
    if stop <= 0:
        return None
    worst = compute_worst_acceptable_price(direction, low, high, stop, tp1, params)
    if worst is None:
        return None
    near = low if direction == "long" else high
    if structure_band:
        side = sign(direction)
        worst = side * (side * worst).quantize(PRICE_CENT, rounding=ROUND_FLOOR)
        if not side * stop < side * near < side * worst:
            return None
    worst_rr = compute_rr(direction, worst, stop, tp1, params.estimated_cost_usd_per_oz)
    if worst_rr is None or (structure_band and worst_rr < params.min_rr):
        return None
    middle = (near + worst) / 2 if structure_band else (low + high) / 2
    return worst, compute_rr(direction, middle, stop, tp1, params.estimated_cost_usd_per_oz), worst_rr


def _reprice_existing(
    setup: Opportunity,
    stop: Decimal,
    tp1: Decimal,
    params: RuleParams,
    *,
    cap_at_frozen_worst: bool = False,
) -> tuple[Decimal, Decimal | None, Decimal] | None:
    low, high = setup.entry_zone_low, setup.entry_zone_high
    structure_band = setup.primary_strategy == "S1" and setup.anchor.s1_body_edge is not None
    if structure_band or cap_at_frozen_worst:
        if setup.direction == "long":
            high = min(high, setup.worst_acceptable_price)
        else:
            low = max(low, setup.worst_acceptable_price)
    return _execution_prices(setup.direction, low, high, stop, tp1, params, structure_band=structure_band)


def _targets(
    direction: Direction,
    entry_edge: Decimal,
    anchor: AnchorZone,
    levels: Sequence[AnchorZone],
    range_bounds: tuple[Decimal, Decimal] | None,
    traversed: tuple[AnchorZone, ...],
    h4_obstacle: Decimal | None = None,
) -> tuple[Decimal, Decimal | None] | None:
    side = sign(direction)
    same_side_role = "support" if side == 1 else "resistance"
    candidates = {
        side * (level.low if side == 1 else level.high)
        for level in levels
        if level.level_id != anchor.level_id and level.role != same_side_role
    }
    if h4_obstacle is not None:
        candidates.add(side * h4_obstacle)
    if range_bounds is not None:
        low, high = range_bounds
        middle = (low + high) / 2
        far_edge = high if side == 1 else low
        candidates.update((side * middle, side * far_edge))
        candidates = {price for price in candidates if price <= side * far_edge}
    ordered = sorted(
        price
        for price in candidates
        if price > side * entry_edge and not any(level.low <= side * price <= level.high for level in traversed)
    )
    if not ordered:
        return None
    return side * ordered[0], side * ordered[1] if len(ordered) > 1 else None


def _remaining_entry_band(
    direction: Direction,
    low: Decimal,
    high: Decimal,
    reference_price: Decimal | None,
) -> tuple[Decimal, Decimal]:
    if reference_price is None:
        return low, high
    if direction == "long":
        eff_low = max(low, reference_price)
        return eff_low, max(high, eff_low)
    eff_high = min(high, reference_price)
    return min(low, eff_high), eff_high


def _h4_obstacle_traversed(
    direction: Direction,
    obstacle: Decimal,
    bars_15m: Sequence[Bar],
    *,
    since: datetime | None = None,
    latest: Decimal | None = None,
    traversed: Sequence[AnchorZone] = (),
) -> bool:
    side = sign(direction)
    if any(level.low <= obstacle <= level.high for level in traversed):
        return True
    if latest is not None and side * latest >= side * obstacle:
        return True
    return any(
        side * item.favorable_extreme(direction) >= side * obstacle
        for item in bars_15m
        if since is None or item.close_at >= since
    )


def _apply_h4_obstacle(
    setup: Opportunity,
    h4_state: H4State | None,
    params: RuleParams,
    *,
    bars_15m: Sequence[Bar] = (),
    latest: Decimal | None = None,
    traversed: Sequence[AnchorZone] = (),
    s1_structure_pricing: bool = True,
) -> tuple[Opportunity, bool]:
    """Tighten TP1 to an untouched closer 4H obstacle or invalidate if RR < min_rr."""
    if h4_state is None or h4_state.h4_major_obstacle is None:
        return setup, True
    obstacle = h4_state.h4_major_obstacle
    side = sign(setup.direction)
    entry_edge = setup.entry_zone_low if side == 1 else setup.entry_zone_high
    if not (side * entry_edge < side * obstacle < side * setup.tp1_price):
        return setup, True
    if _h4_obstacle_traversed(
        setup.direction,
        obstacle,
        bars_15m,
        since=setup.created_at,
        latest=latest,
        traversed=traversed,
    ):
        return setup, True
    effective_rules = replace(params, estimated_cost_usd_per_oz=setup.estimated_cost_usd)
    updated = _reprice_existing(
        setup, setup.stop_price, obstacle, effective_rules,
        cap_at_frozen_worst=s1_structure_pricing and setup.primary_strategy == "S1",
    )
    if updated is None:
        return (
            replace(
                setup,
                lifecycle_status="INVALIDATED_STOP_ZONE",
                audit_note="H4_OBSTACLE_RR_BELOW_MIN",
            ),
            False,
        )
    worst, mid_rr, worst_rr = updated
    return (
        replace(
            setup,
            tp1_price=obstacle,
            tp2_price=setup.tp1_price,
            worst_acceptable_price=worst,
            planned_rr_at_mid=mid_rr,
            planned_rr_at_worst=worst_rr,
        ),
        True,
    )


def _has_extended_range_space(
    direction: Direction,
    low: Decimal,
    high: Decimal,
    stop: Decimal,
    tp1: Decimal,
    reference_price: Decimal | None,
    params: RuleParams,
) -> bool:
    eff_low, eff_high = _remaining_entry_band(direction, low, high, reference_price)
    return compute_worst_acceptable_price(direction, eff_low, eff_high, stop, tp1, params) is not None


def _confirm_existing(
    setup: Opportunity,
    bar: Bar,
    prior: Bar | None,
    atr14: Decimal | None,
    params: RuleParams,
    *,
    cap_at_frozen_worst: bool = False,
) -> Opportunity:
    """Progress the same frozen opportunity, including the S2→S3 reclaim."""
    if bar.open_at < setup.created_at or bar.open_at < setup.anchor.published_at:
        return setup
    side = sign(setup.direction)
    near, far = setup.anchor.edges(setup.direction)
    close = side * bar.close
    pattern = _pattern(setup.anchor, setup.direction, prior, bar)
    if setup.primary_strategy == "S2":
        if setup.confirm_15m_closed_at is None:
            if pattern != "S2":
                return setup
            return replace(
                setup,
                lifecycle_status="ARMED_WAITING_5M",
                confirm_15m_closed_at=bar.close_at,
                confirmation_available_at=bar.available_at,
                micro=None,
                audit_note=None,
            )
        if close <= far and setup.lifecycle_status == "ARMED_WAITING_5M":
            return replace(setup, lifecycle_status="WAITING_15M", micro=None, audit_note="BREAKOUT_BACK_INSIDE")
        if (
            bar.close_at > setup.confirm_15m_closed_at
            and far < close
            and side * bar.adverse_extreme(setup.direction) < far
            and setup.confirmation_strategy != "S3"
        ):
            pattern = "S3"
        else:
            return setup
    elif setup.lifecycle_status == "ARMED_WAITING_5M":
        if setup.primary_strategy in {"S3", "S4"} and close < near:
            return replace(setup, lifecycle_status="INVALIDATED_STOP_ZONE", audit_note="RECLAIM_FAILED_15M")
        return setup
    elif setup.primary_strategy == "S4":
        pattern = "S4" if pattern == "S3" else None
    elif pattern != setup.primary_strategy:
        return setup

    if pattern is None:
        return setup
    if atr14 is None:
        return replace(setup, lifecycle_status="WAITING_15M", micro=None, audit_note="AWAITING_ATR14_15M")
    stop = compute_stop_price(setup.direction, bar.adverse_extreme(setup.direction), atr14, params)
    prices = _reprice_existing(setup, stop, setup.tp1_price, params, cap_at_frozen_worst=cap_at_frozen_worst)
    if prices is None:
        return replace(setup, lifecycle_status="INVALIDATED_STOP_ZONE", audit_note="NEW_STOP_OR_RR_OUTSIDE_LIMIT")
    worst, mid_rr, worst_rr = prices
    return replace(
        setup,
        stop_price=stop,
        worst_acceptable_price=worst,
        planned_rr_at_mid=mid_rr,
        planned_rr_at_worst=worst_rr,
        lifecycle_status="ARMED_WAITING_5M",
        micro=None,
        audit_note=None,
        confirm_15m_closed_at=bar.close_at,
        confirmation_available_at=bar.available_at,
        confirmation_strategy="S3" if setup.primary_strategy == "S2" else None,
    )


def _observe_5m(setup: Opportunity, bar: Bar) -> tuple[Opportunity, bool]:
    if setup.lifecycle_status != "ARMED_WAITING_5M" or not is_5m_trigger_causally_after_15m(
        bar.open_at, setup.confirmation_available_at
    ):
        return setup, False
    micro = setup.micro
    first_allowed = max(setup.created_at, setup.confirmation_available_at)
    gap = micro.last_close_at != bar.open_at if micro is not None else bar.open_at - first_allowed >= M5
    if gap:
        # A gap may contain the first touch or invalidate either test.
        return replace(setup, micro=None, lifecycle_status="WAITING_15M", audit_note="MISSING_5M_SEQUENCE"), False
    direction = setup.direction
    side = sign(direction)
    near, far = setup.anchor.edges(direction)
    low = side * bar.adverse_extreme(direction)
    high = side * bar.favorable_extreme(direction)
    close = side * bar.close
    reclaim = setup.primary_strategy in {"S3", "S4"} or setup.confirmation_strategy == "S3"
    support_edge = far if setup.primary_strategy == "S2" else near
    touched = setup.anchor.touches(bar)

    if setup.primary_strategy == "S2" and close <= support_edge:
        return replace(
            setup,
            lifecycle_status="WAITING_15M",
            micro=None,
            audit_note="FIRST_5M_RETEST_FAILED",
        ), False
    if reclaim and close < support_edge:
        return replace(
            setup,
            lifecycle_status="WAITING_15M",
            micro=None,
            audit_note="RECLAIM_FAILED_5M",
        ), False

    if micro is None or micro.phase == "SEEK_TEST":
        qualifies = (
            touched and close > support_edge if reclaim or setup.primary_strategy == "S2" else side * bar.open > close
        )
        phase = ("FIRST_TEST" if reclaim else "READY") if qualifies else "SEEK_TEST"
        next_micro = MicroStructure(bar.close_at, low, high, phase)
        return replace(setup, micro=next_micro), False
    if micro.phase == "READY":
        triggered = close > micro.trigger_level and close > support_edge
        return replace(setup, micro=replace(micro, last_close_at=bar.close_at)), triggered
    if micro.phase == "FIRST_TEST":
        if not touched and low > far:
            next_micro = replace(micro, last_close_at=bar.close_at, trigger_level=high, phase="BETWEEN_TESTS")
        else:
            next_micro = replace(micro, last_close_at=bar.close_at, test_extreme=min(low, micro.test_extreme))
        return replace(setup, micro=next_micro), False
    if touched:
        if close > support_edge and low >= micro.test_extreme:
            next_micro = replace(micro, last_close_at=bar.close_at, phase="READY")
        else:
            next_micro = MicroStructure(bar.close_at, low, high, "FIRST_TEST")
    else:
        next_micro = replace(micro, last_close_at=bar.close_at, trigger_level=max(high, micro.trigger_level))
    return replace(setup, micro=next_micro), False


def _recover_frozen_setup(
    setup: Opportunity,
    bars_15m: Sequence[Bar],
    bars_5m: Sequence[Bar],
    atr14: Decimal,
    params: RuleParams,
    window: EventWindowState,
    traversed: Sequence[AnchorZone],
) -> Opportunity | None:
    valid_until = min(setup.valid_until, window.valid_until, window.expiry_for(setup.created_at))
    if window.as_of >= valid_until or any(zone.low <= setup.tp1_price <= zone.high for zone in traversed):
        return None
    # A cancelled order's targets and stop may have been crossed while its
    # ledger was idle. Check bars after the last evaluated, applicable terms.
    since = max(setup.created_at, setup.evaluated_at or setup.created_at, setup.confirmation_available_at or setup.created_at)
    side = sign(setup.direction)
    if any(
        side * b.favorable_extreme(setup.direction) >= side * setup.tp1_price
        or side * b.adverse_extreme(setup.direction) <= side * setup.stop_price
        for series in (bars_15m, bars_5m) for b in series if b.open_at >= since
    ):
        return None
    recovered = replace(
        setup,
        lifecycle_status="WAITING_15M",
        confirmation_strategy=None,
        confirm_15m_closed_at=None,
        confirmation_available_at=None,
        micro=None,
        evaluated_at=None,
        audit_note=None,
    )
    bar = bars_15m[-1]
    if bar.open_at >= since and (setup.confirm_15m_closed_at is None or bar.close_at > setup.confirm_15m_closed_at):
        prior = bars_15m[-2] if len(bars_15m) > 1 else None
        recovered = _confirm_existing(recovered, bar, prior, atr14, params, cap_at_frozen_worst=True)
    # Restart the causal clock after recovery so the prior H1 break is consumed once.
    return replace(recovered, created_at=window.as_of, valid_until=valid_until)


def _has_untraded_path(
    anchor: AnchorZone,
    direction: Direction,
    pattern: str | None,
    bar: Bar,
    m5: Sequence[Bar],
    latest: Decimal,
    stop: Decimal,
    tp1: Decimal,
) -> bool:
    side = sign(direction)
    if max(side * latest, side * bar.favorable_extreme(direction)) >= side * tp1:
        return False
    return not any(
        side * item.favorable_extreme(direction) >= side * tp1
        or side * item.adverse_extreme(direction) <= side * stop
        or (pattern == "S2" and anchor.touches(item))
        for item in m5
        if item.open_at >= bar.close_at
    )


@fixed_decimal
def evaluate_playbooks(
    strategy_day: date,
    decision: DirectionDecision,
    bars_15m: BarInputs,
    bars_5m: BarInputs,
    level_interactions: Mapping[str, Sequence[Mapping[str, Any]]],
    as_of: datetime,
    *,
    atr14_15m: Decimal | None,
    h4_state: H4State | None = None,
    event_window: EventWindowState | None = None,
    previous_opportunities: Sequence[Opportunity] = (),
    ema26_15m: Decimal | None = None,
    option_price_map: Mapping[str, Any] | None = None,
    option_map_available_at: datetime | None = None,
    intraday_range_extended: bool = False,
    s1_structure_pricing: bool = True,
    params: RuleParams = DEFAULT_RULES,
) -> PlaybookEvaluation:
    """Publish setups from the latest 15m evidence and carry already settled candidates.

    The 5m series supplies a visible price reference. Historical simulated entries
    are produced by settling already-published opportunities. Frozen historical
    replays use the original publication rules with s1_structure_pricing=False.
    """
    cutoff = utc(as_of)
    event_window = event_window or evaluate_event_window(cutoff, ())
    if event_window.as_of != cutoff:
        raise ValueError("event window cutoff differs from playbook cutoff")
    m15 = closed_bars(bars_15m, cutoff, M15)
    m5 = closed_bars(bars_5m, cutoff, M5)
    if not m15:
        return PlaybookEvaluation((), ())
    bar = m15[-1]
    prior = m15[-2] if len(m15) >= 2 else None
    latest = m5[-1].close if m5 and m5[-1].close_at >= bar.close_at else bar.close
    active_rows = tuple(level_interactions["active_levels"])
    spent_rows = tuple(level_interactions["traversed_levels"])
    if option_price_map is not None and option_map_available_at is not None and utc(option_map_available_at) <= cutoff:
        spot_rows = mapped_option_levels(option_price_map, option_map_available_at)
        mapped = evaluate_level_interactions(
            spot_rows,
            tuple(
                {
                    "close_at": item.close_at,
                    "available_at": item.available_at,
                    "open": item.open,
                    "low": item.low,
                    "high": item.high,
                    "close": item.close,
                }
                for item in m15
            ),
            cutoff,
        )
        active_rows += tuple(mapped["active_levels"])
        spent_rows += tuple(mapped["traversed_levels"])
    active = tuple(filter(None, (_level(row, cutoff, s1_structure_pricing) for row in active_rows)))
    spent = tuple(filter(None, (_level(row, cutoff, s1_structure_pricing) for row in spent_rows)))
    spent_ids = {zone.level_id for zone in spent}
    active = tuple(zone for zone in active if zone.level_id not in spent_ids)
    anchors = {zone.level_id: zone for zone in (*active, *spent) if zone.role != "target"}

    h4_obstacle = h4_state.h4_major_obstacle if h4_state is not None else None
    can_publish = strategy_day == resolve_strategy_day(cutoff) and cutoff < event_window.valid_until
    can_detect = can_publish and resolve_strategy_day(bar.close_at) == strategy_day and not is_quiet_hours(bar.close_at)
    eligible = {}
    for setup in previous_opportunities:
        if not (
            can_publish
            and setup.strategy_day == strategy_day
            and setup.direction in decision.directions
            and setup.primary_strategy in decision.strategies
            and setup.lifecycle_status in PENDING
            and setup.created_at <= cutoff < min(setup.valid_until, event_window.expiry_for(setup.created_at))
        ):
            continue
        effective_rules = replace(params, estimated_cost_usd_per_oz=setup.estimated_cost_usd)
        setup, h4_ok = _apply_h4_obstacle(
            setup,
            h4_state,
            params,
            bars_15m=m15,
            latest=latest,
            traversed=spent,
            s1_structure_pricing=s1_structure_pricing,
        )
        if not h4_ok:
            continue
        if intraday_range_extended and not _has_extended_range_space(
            setup.direction,
            setup.entry_zone_low,
            setup.entry_zone_high,
            setup.stop_price,
            setup.tp1_price,
            latest,
            effective_rules,
        ):
            continue
        eligible[setup.opportunity_id] = setup

    cancelled_h1: dict[str, Opportunity] = {}
    consumed = set()
    for setup in previous_opportunities:
        if setup.lifecycle_status == "CANCELLED_H1_BROKEN" and setup.trigger_5m_closed_at is None:
            cancelled_h1[setup.opportunity_id] = setup
        else:
            consumed.add(setup.opportunity_id)
    pre_frozen_bands: set[tuple[Direction, Decimal, Decimal]] = set()
    observations = []
    ordered_anchors = sorted(anchors.values(), key=lambda zone: (abs(latest - (zone.low + zone.high) / 2), zone.level_id))
    for current_anchor in ordered_anchors:
        for direction in ("long", "short"):
            anchor = current_anchor
            pattern = _pattern(anchor, direction, prior, bar)
            if pattern is not None and direction not in decision.directions:
                observations.append(MarketObservation(anchor.level_id, direction, pattern, bar.close_at))
            if not can_detect or direction not in decision.directions or atr14_15m is None:
                continue
            key = opportunity_id(strategy_day, anchor.level_id, direction)
            if key in consumed:
                continue
            recovered_from = cancelled_h1.get(key)
            preserve_s1 = s1_structure_pricing and recovered_from is not None and (
                recovered_from.primary_strategy == "S1" or pattern == "S1"
            )
            if preserve_s1:
                if recovered_from.primary_strategy not in decision.strategies or recovered_from.created_at > cutoff:
                    continue
                anchor = recovered_from.anchor
                pattern = _pattern(anchor, direction, prior, bar)
            side = sign(direction)
            near, far = anchor.edges(direction)
            if "S4" in decision.strategies:
                bounds = decision.h1_range_bounds
                edge = bounds[0] if side == 1 else bounds[1]
                pattern = "S4" if pattern == "S3" and anchor.low <= edge <= anchor.high else None
                if pattern is None:
                    continue
            else:
                bounds = None
            if event_window.phase == "EVENT_POST_EVAL" and bar.close_at < event_window.event.post_eval_at:
                continue
            if pattern is None:
                support = "support" if direction == "long" else "resistance"
                if anchor.role != support or anchor.level_id in spent_ids:
                    continue
                if s1_structure_pricing and recovered_from is None and "S1" not in decision.strategies:
                    continue
                # Allow pre-frozen pullback plans (S1 WAITING_15M) when spot is above support
                # (or below resistance for shorts) within a realistic intraday pullback radius.
                pullback_reach = max(Decimal("4") * atr14_15m, Decimal("45"))
                if not near <= side * latest <= far + pullback_reach:
                    continue
                band_key = (direction, anchor.low, anchor.high)
                if band_key in pre_frozen_bands:
                    continue
            elif pattern not in decision.strategies:
                continue

            if preserve_s1:
                if pattern is not None and pattern != recovered_from.primary_strategy:
                    continue
                effective_rules = replace(params, estimated_cost_usd_per_oz=recovered_from.estimated_cost_usd)
                setup = _recover_frozen_setup(recovered_from, m15, m5, atr14_15m, effective_rules, event_window, spent)
                if setup is None:
                    continue
                setup, h4_ok = _apply_h4_obstacle(setup, h4_state, params, bars_15m=m15, latest=latest, traversed=spent)
                if not h4_ok or setup.lifecycle_status not in PENDING:
                    continue
                if not _has_untraded_path(anchor, direction, pattern, bar, m5, latest, setup.stop_price, setup.tp1_price):
                    continue
                if intraday_range_extended and not _has_extended_range_space(
                    direction,
                    setup.entry_zone_low,
                    setup.entry_zone_high,
                    setup.stop_price,
                    setup.tp1_price,
                    latest,
                    effective_rules,
                ):
                    continue
                eligible[key] = setup
                if pattern is None:
                    pre_frozen_bands.add((direction, anchor.low, anchor.high))
                continue

            structure_band = s1_structure_pricing and (pattern == "S1" or (pattern is None and recovered_from is None))
            swing = _stop_swing(pattern, direction, m15, bar)
            if pattern is None:
                # Set the provisional stop beyond the pullback zone before 15m confirmation.
                planned_stop_offset = min(
                    max(atr14_15m, Decimal("6")),
                    params.max_stop_distance_usd - Decimal("1"),
                )
                swing_limit = near if structure_band or side == 1 else -near
                if swing is None or near - side * swing > params.max_stop_distance_usd or side * swing >= swing_limit:
                    swing = side * (near - planned_stop_offset)
            if swing is None:
                continue
            entry_near = far if pattern == "S2" else near
            entry_far = max(far, side * bar.favorable_extreme(direction)) if pattern else far
            price_near = entry_near
            if structure_band:
                expected_role = "support" if side == 1 else "resistance"
                if anchor.role != expected_role or anchor.s1_body_edge is None or anchor.s1_body_edge <= 0:
                    continue
                entry_far = side * anchor.s1_body_edge
                if entry_far <= entry_near:
                    continue
                price_near = entry_near.quantize(PRICE_CENT, rounding=ROUND_CEILING)
            low, high = (price_near, entry_far) if side == 1 else (-entry_far, -price_near)
            untouched_h4 = (
                h4_obstacle
                if h4_obstacle is not None
                and not _h4_obstacle_traversed(
                    direction,
                    h4_obstacle,
                    m15,
                    since=anchor.published_at,
                    latest=latest,
                    traversed=spent,
                )
                else None
            )
            targets = _targets(direction, side * entry_near, anchor, active, bounds, spent, h4_obstacle=untouched_h4)
            if targets is None:
                continue
            tp1, tp2 = targets
            stop = compute_stop_price(direction, swing, atr14_15m, params)
            if not _has_untraded_path(anchor, direction, pattern, bar, m5, latest, stop, tp1):
                continue
            prices = _execution_prices(direction, low, high, stop, tp1, params, structure_band=structure_band)
            if prices is None:
                continue
            worst, mid_rr, worst_rr = prices
            if structure_band:
                low, high = (low, worst) if side == 1 else (worst, high)
            if intraday_range_extended and not _has_extended_range_space(
                direction, low, high, stop, tp1, latest, params
            ):
                continue
            rearm_fresh = (
                pattern is not None
                and (
                    recovered_from is None
                    or recovered_from.confirm_15m_closed_at is None
                    or bar.close_at > recovered_from.confirm_15m_closed_at
                )
            )
            if pattern is None:
                pre_frozen_bands.add((direction, anchor.low, anchor.high))
            eligible[key] = Opportunity(
                key,
                strategy_day,
                anchor,
                direction,
                pattern or (recovered_from.primary_strategy if recovered_from is not None else "S1"),
                cutoff,
                event_window.valid_until,
                low,
                high,
                stop,
                tp1,
                tp2,
                worst,
                mid_rr,
                worst_rr,
                params.estimated_cost_usd_per_oz,
                lifecycle_status="ARMED_WAITING_5M" if rearm_fresh else "WAITING_15M",
                confirm_15m_closed_at=bar.close_at if rearm_fresh else None,
                confirmation_available_at=bar.available_at if rearm_fresh else None,
                h4_aligned=decision.h4_aligned,
                ema26_15m=ema26_15m,
            )

    def rank(setup: Opportunity):
        priority = setup.planned_rr_at_mid is not None and setup.planned_rr_at_mid >= params.priority_rr
        confirmed = setup.confirm_15m_closed_at is not None
        mid = (setup.entry_zone_low + setup.entry_zone_high) / 2
        return (
            priority,
            setup.h4_aligned,
            confirmed,
            setup.confirm_15m_closed_at or setup.created_at,
            -abs(latest - mid),
        )

    ranked = sorted(eligible.values(), key=lambda setup: setup.opportunity_id)
    ranked.sort(key=rank, reverse=True)
    return PlaybookEvaluation(
        tuple(
            replace(setup, role_rank="primary" if index == 0 else "secondary")
            for index, setup in enumerate(ranked[: params.max_candidates_per_batch])
        ),
        tuple(observations),
    )
