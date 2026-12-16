"""Causal 4H/1H structure, protection interaction and macro arbitration."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from ..intraday_v11.models import fixed_decimal
from .execution_math import DEFAULT_RULES, RuleParams
from .models import H1, H4, M15, Bar, BarInputs, Direction, Swing, closed_bars, confirmed_swings, sign

PROTECTED = {"long": "UPTREND_PROTECTED", "short": "DOWNTREND_PROTECTED"}


@dataclass(frozen=True)
class H4State:
    h4_trend: str = "UNKNOWN"
    h4_major_obstacle: Decimal | None = None


@dataclass(frozen=True)
class H1Transition:
    at: datetime
    regime: str
    direction: Direction
    protection: Decimal


@dataclass(frozen=True)
class H1State:
    h1_regime: str = "UNCLEAR"
    h1_protection_level: Decimal | None = None
    h1_recovery_level: Decimal | None = None
    h1_range_bounds: tuple[Decimal, Decimal] | None = None
    sweep_reclaim_candidate: bool = False
    protected_direction: Direction | None = None
    transitions: tuple[H1Transition, ...] = ()


@dataclass(frozen=True)
class DirectionDecision:
    macro_bias: str
    allowed_direction: str
    strategies: tuple[str, ...]
    directions: tuple[Direction, ...]
    action_state: str
    h1_recovery_level: Decimal | None = None
    cancel_untriggered_directions: tuple[Direction, ...] = ()
    h4_aligned: bool = False
    h1_range_bounds: tuple[Decimal, Decimal] | None = None


def alternating_swings(swings: tuple[Swing, ...]) -> list[Swing]:
    sequence: list[Swing] = []
    for pivot in swings:
        if sequence and sequence[-1].side == pivot.side:
            more_extreme = (
                pivot.price > sequence[-1].price if pivot.side == "high" else pivot.price < sequence[-1].price
            )
            if more_extreme:
                sequence[-1] = pivot
        else:
            sequence.append(pivot)
    return sequence


def _bos(bar: Bar, prior: Bar, known: list[Swing], direction: Direction) -> tuple[Swing, Swing] | None:
    target_side = "high" if direction == "long" else "low"
    target = next((pivot for pivot in reversed(known) if pivot.side == target_side), None)
    if target is None:
        return None
    guard = next((pivot for pivot in reversed(known) if pivot.side != target_side), None)
    side = sign(direction)
    if (
        guard is not None
        and guard.pivot_at > target.pivot_at
        and side * prior.close <= side * target.price < side * bar.close
    ):
        return target, guard
    return None


def _range_bounds(
    swings: list[Swing],
    bars: tuple[Bar, ...],
    tolerance: Decimal,
) -> tuple[Decimal, Decimal] | None:
    if len(swings) < 4:
        return None
    edges = swings[-4:]
    lows = [p.price for p in edges if p.side == "low"]
    highs = [p.price for p in edges if p.side == "high"]
    low, high = min(lows), max(highs)
    if (
        max(lows) - low <= tolerance
        and high - min(highs) <= tolerance
        and min(highs) - max(lows) > 2 * tolerance
        and all(low <= bar.close <= high for bar in bars if bar.close_at >= edges[-1].pivot_at)
    ):
        return low, high
    return None


@fixed_decimal
def analyze_h1_structure(
    bars_1h: BarInputs,
    bars_15m: BarInputs,
    as_of: datetime,
    params: RuleParams = DEFAULT_RULES,
) -> H1State:
    """Track the protection swing of each BOS, then require two-stage recovery."""
    hourly = closed_bars(bars_1h, as_of, H1)
    retests = closed_bars(bars_15m, as_of, M15)
    return _analyze_hourly(hourly, retests, params)


def _analyze_hourly(
    hourly: tuple[Bar, ...],
    retests: tuple[Bar, ...],
    params: RuleParams,
) -> H1State:
    swings = confirmed_swings(hourly)
    timeline = sorted(
        [(bar.close_at, 0, bar.available_at, bar) for bar in hourly]
        + [(bar.close_at, 1, bar.available_at, bar) for bar in retests]
    )
    regime, direction, guard, reclaim = "UNCLEAR", None, None, None
    sweep = False
    transitions = []
    broken_pivots = set()
    prior = None
    for _, kind, at, bar in timeline:
        if kind == 1:
            if regime != "PROTECTION_BROKEN" or reclaim is None or bar.open_at < reclaim:
                continue
            side = sign(direction)
            if side * bar.close < side * guard.price:
                reclaim = None
            elif side * bar.adverse_extreme(direction) <= side * guard.price < side * bar.close:
                regime = PROTECTED[direction]
                transitions.append(H1Transition(at, regime, direction, guard.price))
                reclaim = None
            continue

        if prior is not None and bar.close_at <= prior.close_at:
            continue
        previous, prior = prior, bar
        if guard is not None:
            side = sign(direction)
            if side * bar.close < side * guard.price:
                if regime != "PROTECTION_BROKEN":
                    transitions.append(H1Transition(at, "PROTECTION_BROKEN", direction, guard.price))
                regime, sweep, reclaim = "PROTECTION_BROKEN", False, None
            elif regime == "PROTECTION_BROKEN":
                if side * bar.close > side * guard.price and reclaim is None:
                    reclaim = bar.close_at
            else:
                sweep = side * bar.adverse_extreme(direction) < side * guard.price < side * bar.close
        if previous is None:
            continue
        # Only check contiguous bars during normal trend continuation; allow a fresh BOS
        # across session gaps or after PROTECTION_BROKEN so structure cannot deadlock forever.
        if regime != "PROTECTION_BROKEN" and previous.close_at != bar.open_at:
            continue
        known = alternating_swings(tuple(pivot for pivot in swings if pivot.available_at <= bar.open_at))
        directions = (
            ("long", "short")
            if (direction is None or regime == "PROTECTION_BROKEN")
            else (direction,)
        )
        for potential in directions:
            evidence = _bos(bar, previous, known, potential)
            if evidence is not None and evidence[0] not in broken_pivots:
                target, new_guard = evidence
                if (
                    regime == "PROTECTION_BROKEN"
                    and potential == direction
                    and guard is not None
                    and new_guard.pivot_at <= guard.pivot_at
                ):
                    continue
                guard = new_guard
                broken_pivots.add(target)
                direction, regime, sweep, reclaim = potential, PROTECTED[potential], False, None
                transitions.append(H1Transition(at, regime, direction, guard.price))
                break

    bounds = None
    if regime == "UNCLEAR":
        bounds = _range_bounds(alternating_swings(swings), hourly, params.range_edge_tolerance_usd)
        if bounds is not None:
            regime = "BOUNDED_RANGE"
    protection = guard.price if guard else None
    return H1State(
        regime,
        protection,
        protection if regime == "PROTECTION_BROKEN" else None,
        bounds,
        sweep,
        direction,
        tuple(transitions),
    )


@fixed_decimal
def analyze_h4_structure(
    bars_4h: BarInputs,
    as_of: datetime,
    direction: Direction | None = None,
) -> H4State:
    bars = closed_bars(bars_4h, as_of, H4)
    swings = alternating_swings(confirmed_swings(bars))
    highs = [pivot.price for pivot in swings if pivot.side == "high"]
    lows = [pivot.price for pivot in swings if pivot.side == "low"]
    h4_trend = "UNKNOWN"
    if len(highs) >= 2 and len(lows) >= 2:
        h4_trend = "TRANSITION"
        if highs[-1] > highs[-2] and lows[-1] > lows[-2] and bars[-1].close >= lows[-1]:
            h4_trend = "BULLISH"
        elif highs[-1] < highs[-2] and lows[-1] < lows[-2] and bars[-1].close <= highs[-1]:
            h4_trend = "BEARISH"
    obstacle = None
    if direction is None:
        direction = {"BULLISH": "long", "BEARISH": "short"}.get(h4_trend)
    if direction is not None and bars:
        side = sign(direction)
        swing_side = "high" if direction == "long" else "low"
        prices = [
            side * pivot.price
            for pivot in swings
            if pivot.side == swing_side
            and side * pivot.price > side * bars[-1].close
            and all(
                side * bar.favorable_extreme(direction) <= side * pivot.price
                for bar in bars
                if bar.close_at > pivot.pivot_at
            )
        ]
        if prices:
            obstacle = side * min(prices)
    return H4State(h4_trend, obstacle)


@fixed_decimal
def arbitrate_direction(
    macro_bias: str,
    h4_state: H4State,
    h1_state: H1State,
    live_spot_price: Decimal | None = None,
    params: RuleParams = DEFAULT_RULES,
) -> DirectionDecision:
    macro_direction = {"BULLISH": "long", "BEARISH": "short", "NEUTRAL": None, "CONFLICTED": None}[macro_bias]
    h1_direction = next((side for side, regime in PROTECTED.items() if regime == h1_state.h1_regime), None)
    if macro_bias == "CONFLICTED":
        return DirectionDecision(macro_bias, "NONE", (), (), "NO_TRADE")
    broken = h1_state.h1_regime == "PROTECTION_BROKEN"
    if broken or (macro_direction and h1_direction and macro_direction != h1_direction):
        recovery = h1_state.h1_recovery_level if broken else h1_state.h1_protection_level
        cancelled = tuple(dict.fromkeys(filter(None, (macro_direction, h1_state.protected_direction))))
        return DirectionDecision(macro_bias, "NONE", (), (), "WAIT_H1_RECOVERY", recovery, cancelled)
    if h1_direction:
        allowed, trend = ("LONG_ONLY", "BULLISH") if h1_direction == "long" else ("SHORT_ONLY", "BEARISH")
        return DirectionDecision(
            macro_bias,
            allowed,
            ("S1", "S2", "S3"),
            (h1_direction,),
            "WAITING_FOR_SETUP",
            h4_aligned=h4_state.h4_trend == trend,
        )
    if macro_bias == "NEUTRAL" and h1_state.h1_regime == "BOUNDED_RANGE" and h1_state.h1_range_bounds:
        low, high = h1_state.h1_range_bounds
        directions = ()
        if live_spot_price is not None:
            if abs(live_spot_price - low) <= params.range_edge_tolerance_usd:
                directions = ("long",)
            elif abs(live_spot_price - high) <= params.range_edge_tolerance_usd:
                directions = ("short",)
        return DirectionDecision(
            macro_bias,
            "RANGE_EDGES",
            ("S4",) if directions else (),
            directions,
            "WAITING_FOR_SETUP",
            h1_range_bounds=(low, high),
        )
    return DirectionDecision(macro_bias, "NONE", (), (), "NO_TRADE")
