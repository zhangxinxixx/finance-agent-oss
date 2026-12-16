"""Price geometry and risk under the V1.0 execution rules."""

from dataclasses import dataclass
from decimal import Decimal

from ..intraday_v11.models import fixed_decimal
from .models import Bar, Direction, sign

ZERO_COST = Decimal("0.00")


@dataclass(frozen=True)
class RuleParams:
    max_stop_distance_usd: Decimal = Decimal("20.00")
    min_rr: Decimal = Decimal("1.50")
    priority_rr: Decimal = Decimal("2.00")
    estimated_cost_usd_per_oz: Decimal = ZERO_COST
    min_vol_buffer_usd: Decimal = Decimal("0.50")
    atr_buffer_factor: Decimal = Decimal("0.10")
    extended_range_atr_mult: Decimal = Decimal("1.30")
    max_candidates_per_batch: int = 2
    max_new_entries_per_day: int = 2
    tp1_partial_weight: Decimal = Decimal("0.50")
    range_edge_tolerance_usd: Decimal = Decimal("2.00")

    def __post_init__(self):
        positive = (
            self.max_stop_distance_usd,
            self.min_rr,
            self.priority_rr,
            self.min_vol_buffer_usd,
            self.extended_range_atr_mult,
        )
        nonnegative = (self.estimated_cost_usd_per_oz, self.atr_buffer_factor, self.range_edge_tolerance_usd)
        if any(not value.is_finite() or value <= 0 for value in positive):
            raise ValueError("positive finite risk thresholds required")
        if any(not value.is_finite() or value < 0 for value in nonnegative):
            raise ValueError("nonnegative finite execution parameters required")
        if (
            self.priority_rr < self.min_rr
            or not 0 <= self.max_candidates_per_batch <= 2
            or not 0 <= self.max_new_entries_per_day <= 2
            or not 0 < self.tp1_partial_weight < 1
        ):
            raise ValueError("invalid ranking, candidate, entry or partial-weight parameters")


DEFAULT_RULES = RuleParams()


@dataclass(frozen=True)
class LiveQuoteEvaluation:
    price_status: str
    live_rr: Decimal | None
    stop_distance_usd: Decimal
    priority_2r: bool


@fixed_decimal
def compute_stop_price(
    direction: Direction, swing_extreme_15m: Decimal, atr14_15m: Decimal, params: RuleParams = DEFAULT_RULES
) -> Decimal:
    if atr14_15m < 0:
        raise ValueError("nonnegative ATR required")
    buffer = max(params.atr_buffer_factor * atr14_15m, params.min_vol_buffer_usd)
    return swing_extreme_15m - sign(direction) * buffer


@fixed_decimal
def compute_rr(
    direction: Direction,
    entry_price: Decimal,
    stop_price: Decimal,
    target_price: Decimal,
    cost_usd: Decimal = ZERO_COST,
) -> Decimal | None:
    if cost_usd < 0:
        raise ValueError("nonnegative cost required")
    side = sign(direction)
    risk = side * (entry_price - stop_price)
    reward = side * (target_price - entry_price)
    return (reward - cost_usd) / risk if risk > 0 and reward > 0 else None


@fixed_decimal
def compute_worst_acceptable_price(
    direction: Direction,
    entry_zone_low: Decimal,
    entry_zone_high: Decimal,
    stop_price: Decimal,
    tp1_price: Decimal,
    params: RuleParams = DEFAULT_RULES,
) -> Decimal | None:
    side = sign(direction)
    near = entry_zone_low if side == 1 else -entry_zone_high
    far = entry_zone_high if side == 1 else -entry_zone_low
    stop, target = side * stop_price, side * tp1_price
    rr_cap = (target - params.estimated_cost_usd_per_oz + params.min_rr * stop) / (1 + params.min_rr)
    worst = min(far, stop + params.max_stop_distance_usd, rr_cap)
    return side * worst if worst >= near and worst > stop else None


@fixed_decimal
def evaluate_live_quote_against_setup(
    direction: Direction,
    entry_zone_low: Decimal,
    entry_zone_high: Decimal,
    worst_acceptable_price: Decimal,
    stop_price: Decimal,
    tp1_price: Decimal,
    live_spot_price: Decimal,
    pattern_confirmed: bool,
    params: RuleParams = DEFAULT_RULES,
) -> LiveQuoteEvaluation:
    side = sign(direction)
    distance = abs(live_spot_price - stop_price)
    rr = compute_rr(direction, live_spot_price, stop_price, tp1_price, params.estimated_cost_usd_per_oz)
    if not pattern_confirmed:
        status = "WAITING_FOR_SETUP"
    elif (
        side * live_spot_price > side * worst_acceptable_price
        or rr is None
        or rr < params.min_rr
        or distance > params.max_stop_distance_usd
    ):
        status = "PATTERN_CONFIRMED_PRICE_MISSED"
    elif not entry_zone_low <= live_spot_price <= entry_zone_high:
        status = "WAITING_FOR_ENTRY_ZONE"
    else:
        status = "CANDIDATE_ACTIONABLE"
    return LiveQuoteEvaluation(status, rr, distance, rr is not None and rr >= params.priority_rr)


@fixed_decimal
def compute_cash_risk_usd(
    entry_price: Decimal, stop_price: Decimal, position_oz: Decimal, cost_usd: Decimal = ZERO_COST
) -> Decimal:
    if position_oz < 0 or cost_usd < 0:
        raise ValueError("nonnegative position size and cost required")
    return (abs(entry_price - stop_price) + cost_usd) * position_oz


@fixed_decimal
def evaluate_intraday_range_extension(
    day_high: Decimal | None,
    day_low: Decimal | None,
    daily_atr14: Decimal | None,
    params: RuleParams = DEFAULT_RULES,
) -> tuple[bool, Decimal | None]:
    if None in (day_high, day_low, daily_atr14) or daily_atr14 <= 0 or day_high < day_low:
        return False, None
    multiple = (day_high - day_low) / daily_atr14
    return day_high - day_low > params.extended_range_atr_mult * daily_atr14, multiple


@fixed_decimal
def atr14_from_closed_bars(bars: tuple[Bar, ...]) -> Decimal | None:
    """Wilder ATR using the upstream series' visible 15m prefix."""
    length = 14
    if len(bars) <= length:
        return None
    ranges = [
        max(bar.high - bar.low, abs(bar.high - prior.close), abs(bar.low - prior.close))
        for prior, bar in zip(bars, bars[1:])
    ]
    atr = sum(ranges[:length], Decimal(0)) / length
    for true_range in ranges[length:]:
        atr = (atr * (length - 1) + true_range) / length
    return atr
