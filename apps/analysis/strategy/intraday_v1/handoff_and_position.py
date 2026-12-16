"""Settle frozen opportunities, advance simulated positions and project the decision card."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal

from ..intraday_v11.models import fixed_decimal
from .clock_and_day import EventWindowState, is_quiet_hours
from .direction_arbiter import PROTECTED, DirectionDecision, H1State, H4State
from .execution_math import (
    DEFAULT_RULES,
    ZERO_COST,
    RuleParams,
    atr14_from_closed_bars,
    evaluate_live_quote_against_setup,
)
from .models import M5, M15, Bar, BarInputs, Direction, Swing, closed_bars, confirmed_swings, sign, utc
from .playbooks import (
    PENDING,
    Opportunity,
    PlaybookEvaluation,
    _apply_h4_obstacle,
    _confirm_existing,
    _has_extended_range_space,
    _observe_5m,
)

LIVE_POSITION_STATUSES = frozenset({"OPEN", "TRAILING_AFTER_TP1"})


@dataclass(frozen=True)
class SimulatedPosition:
    position_id: str
    opportunity_id: str
    strategy_day: date
    direction: Direction
    entry_price: Decimal
    opened_at: datetime
    initial_stop_price: Decimal
    current_stop_price: Decimal
    initial_r_usd: Decimal
    tp1_price: Decimal
    tp2_price: Decimal | None
    estimated_cost_usd: Decimal = ZERO_COST
    tp1_partial_weight: Decimal = Decimal("0.50")
    status: str = "OPEN"
    tp1_hit_at: datetime | None = None
    remaining_weight: Decimal = Decimal("1.00")
    realized_r: Decimal = Decimal("0.00")
    closed_at: datetime | None = None
    evaluated_at: datetime | None = None
    stop_effective_at: datetime | None = None
    audit_note: str | None = None


@dataclass(frozen=True)
class Settlement:
    opportunities: tuple[Opportunity, ...]
    opened_positions: tuple[SimulatedPosition, ...]


def _m15_bucket_start(stamp: datetime) -> datetime:
    epoch_s = int(stamp.timestamp())
    return datetime.fromtimestamp((epoch_s // 900) * 900, tz=UTC)


def _floor_m5(stamp: datetime) -> datetime:
    epoch_s = int(stamp.timestamp())
    return datetime.fromtimestamp((epoch_s // 300) * 300, tz=UTC)


def _has_contiguous_5m_prefix(
    bar: Bar,
    fine: dict[datetime, Bar],
    start_at: datetime,
) -> bool:
    cursor = max(_m15_bucket_start(bar.open_at), _floor_m5(start_at))
    while cursor < bar.open_at:
        piece = fine.get(cursor)
        if piece is None or piece.available_at > bar.available_at:
            return False
        cursor += M5
    return True


def _post_entry_5m_covered(coarse: Bar, fine: dict[datetime, Bar], start_at: datetime) -> bool:
    cursor = max(coarse.open_at, _floor_m5(start_at))
    while cursor < coarse.close_at:
        piece = fine.get(cursor)
        if piece is None or piece.available_at > coarse.available_at:
            return False
        cursor += M5
    return True


def _bar_timeline(m15: tuple[Bar, ...], m5: tuple[Bar, ...]):
    """5m OHLC resolves timing only when all three bars cover a 15m interval."""
    fine = {bar.open_at: bar for bar in m5}
    uncovered_15m: list[Bar] = []
    timeline = []
    for bar in m15:
        covered = all(
            (piece := fine.get(bar.open_at + i * M5)) is not None and piece.available_at <= bar.available_at
            for i in range(3)
        )
        if not covered:
            uncovered_15m.append(bar)
        timeline.append((bar.available_at, 0, bar.close_at, bar, not covered))
    for bar in m5:
        in_uncovered = any(coarse.open_at <= bar.open_at < coarse.close_at for coarse in uncovered_15m)
        timeline.append((bar.available_at, 1, bar.close_at, bar, not in_uncovered))
    return sorted(timeline), fine, tuple(uncovered_15m)


def _touched_prices(direction: Direction, bar: Bar, stop: Decimal, target: Decimal) -> tuple[bool, bool]:
    side = sign(direction)
    return (
        side * bar.adverse_extreme(direction) <= side * stop,
        side * bar.favorable_extreme(direction) >= side * target,
    )


def _allowed_at(setup: Opportunity, h1: H1State, at: datetime) -> bool:
    if h1.transitions:
        regime = next((change.regime for change in reversed(h1.transitions) if change.at <= at), "UNCLEAR")
    else:
        regime = h1.h1_regime
    expected = "BOUNDED_RANGE" if setup.primary_strategy == "S4" else PROTECTED[setup.direction]
    return regime == expected


def _break_at(setup: Opportunity, h1: H1State, at: datetime) -> bool:
    if h1.transitions:
        relevant = [
            change
            for change in h1.transitions
            if setup.direction == change.direction and setup.created_at <= change.at <= at
        ]
        if any(change.regime == "PROTECTION_BROKEN" and change.at > setup.created_at for change in relevant):
            return True
        at_creation = [change for change in relevant if change.at == setup.created_at]
        return bool(at_creation) and at_creation[-1].regime == "PROTECTION_BROKEN"
    return h1.h1_regime == "PROTECTION_BROKEN" and h1.protected_direction in {None, setup.direction}


def _effective_params(setup: Opportunity, params: RuleParams) -> RuleParams:
    return replace(params, estimated_cost_usd_per_oz=setup.estimated_cost_usd)


def _open_position(setup: Opportunity, bar: Bar, params: RuleParams) -> SimulatedPosition:
    return SimulatedPosition(
        f"sim-{setup.opportunity_id}",
        setup.opportunity_id,
        setup.strategy_day,
        setup.direction,
        bar.close,
        bar.available_at,
        setup.stop_price,
        setup.stop_price,
        abs(bar.close - setup.stop_price),
        setup.tp1_price,
        setup.tp2_price,
        setup.estimated_cost_usd,
        params.tp1_partial_weight,
    )


@fixed_decimal
def settle_previous_opportunities(
    previous_opportunities: Sequence[Opportunity],
    bars_15m: BarInputs,
    bars_5m: BarInputs,
    h1_state: H1State,
    event_window: EventWindowState,
    as_of: datetime,
    params: RuleParams = DEFAULT_RULES,
    *,
    previous_positions: Sequence[SimulatedPosition] = (),
    atr14_15m: Decimal | None = None,
    direction_decision: DirectionDecision | None = None,
    h4_state: H4State | None = None,
    intraday_range_extended: bool = False,
    s1_structure_pricing: bool = True,
) -> Settlement:
    """Replay every pending setup in time order with a shared per-day entry ledger.

    Supply the day's prior triggered opportunities or positions, including closed
    positions, to carry the daily entry count across batches. A supplied ATR is
    for the bar closing at as_of. Earlier confirmations use their own visible prefix.
    """
    cutoff = utc(as_of)
    if event_window.as_of != cutoff:
        raise ValueError("event window cutoff differs from settlement cutoff")
    m15 = closed_bars(bars_15m, cutoff, M15)
    m5 = closed_bars(bars_5m, cutoff, M5)
    prior_m15 = {bar.close_at: bar for bar in m15}
    setups = {setup.opportunity_id: setup for setup in previous_opportunities}
    if len(setups) != len(previous_opportunities):
        raise ValueError("duplicate opportunity_id in settlement")
    entered = {pos.opportunity_id: pos.strategy_day for pos in previous_positions if pos.opened_at <= cutoff}
    entered.update(
        {
            setup.opportunity_id: setup.strategy_day
            for setup in setups.values()
            if setup.lifecycle_status == "TRIGGERED"
            and setup.trigger_5m_closed_at is not None
            and (setup.trigger_available_at or setup.trigger_5m_closed_at) <= cutoff
        }
    )
    counts = Counter(entered.values())
    opened = []
    replay = sorted(setups, key=lambda key: (setups[key].role_rank, key))
    atr_by_close = {}

    def settle_time(setup: Opportunity, at: datetime) -> Opportunity:
        expires = min(setup.valid_until, event_window.expiry_for(setup.created_at))
        if _break_at(setup, h1_state, min(at, expires)):
            return replace(setup, lifecycle_status="CANCELLED_H1_BROKEN", audit_note="H1_PROTECTION_BROKEN")
        if at >= expires or is_quiet_hours(at):
            return replace(setup, lifecycle_status="EXPIRED_QUIET_HOURS", audit_note="VALIDITY_ENDED")
        if (
            at == cutoff
            and direction_decision is not None
            and setup.direction in direction_decision.cancel_untriggered_directions
        ):
            return replace(setup, lifecycle_status="CANCELLED_H1_BROKEN", audit_note="MACRO_H1_CONFLICT")
        return setup

    latest_close = (
        m5[-1].close
        if m5 and (not m15 or m5[-1].close_at >= m15[-1].close_at)
        else (m15[-1].close if m15 else None)
    )
    if h4_state is not None and h4_state.h4_major_obstacle is not None:
        for key in replay:
            setup = setups[key]
            if setup.lifecycle_status in PENDING and key not in entered:
                updated, _ = _apply_h4_obstacle(
                    setup,
                    h4_state,
                    params,
                    bars_15m=m15,
                    latest=latest_close,
                    s1_structure_pricing=s1_structure_pricing,
                )
                setups[key] = updated

    timeline, fine, uncovered_15m = _bar_timeline(m15, m5)
    for at, kind, _, bar, use_extrema in timeline:
        for key in replay:
            setup = setups[key]
            if (
                setup.lifecycle_status not in PENDING
                or key in entered
                or bar.close_at <= (setup.evaluated_at or setup.created_at)
            ):
                continue
            setup = settle_time(setup, at)
            setups[key] = setup
            if setup.lifecycle_status not in PENDING or bar.open_at < setup.created_at:
                continue
            if kind == 1:
                enclosing_uncovered = any(
                    coarse.open_at >= setup.created_at and coarse.open_at <= bar.open_at < coarse.close_at
                    for coarse in uncovered_15m
                )
                bar_use_extrema = not enclosing_uncovered and _has_contiguous_5m_prefix(bar, fine, setup.created_at)
            else:
                bar_use_extrema = use_extrema
            if bar_use_extrema:
                stop, target = _touched_prices(setup.direction, bar, setup.stop_price, setup.tp1_price)
                if stop or target:
                    status = "INVALIDATED_STOP_ZONE" if stop else "MISSED_TARGET_REACHED_EARLY"
                    note = "SAME_BAR_STOP_BEFORE_TARGET" if stop and target else status
                    setups[key] = replace(setup, lifecycle_status=status, audit_note=note)
                    continue
            rules = _effective_params(setup, params)
            if kind == 0:
                if bar.close_at not in atr_by_close:
                    atr_by_close[bar.close_at] = (
                        atr14_15m
                        if atr14_15m is not None and bar.close_at == cutoff
                        else atr14_from_closed_bars(
                            tuple(item for item in m15 if item.close_at <= bar.close_at and item.available_at <= at)
                        )
                    )
                prior = prior_m15.get(bar.open_at)
                if prior is not None and prior.available_at > at:
                    prior = None
                setups[key] = _confirm_existing(
                    setup, bar, prior, atr_by_close[bar.close_at], rules,
                    cap_at_frozen_worst=s1_structure_pricing and setup.primary_strategy == "S1",
                )
                continue
            if not _allowed_at(setup, h1_state, at):
                continue
            if direction_decision is not None and (
                setup.direction not in direction_decision.directions
                or setup.primary_strategy not in direction_decision.strategies
            ):
                continue
            setup, triggered = _observe_5m(setup, bar)
            setups[key] = setup
            if not triggered:
                continue
            quote = evaluate_live_quote_against_setup(
                setup.direction,
                setup.entry_zone_low,
                setup.entry_zone_high,
                setup.worst_acceptable_price,
                setup.stop_price,
                setup.tp1_price,
                bar.close,
                True,
                rules,
            )
            if quote.price_status == "WAITING_FOR_ENTRY_ZONE":
                continue
            if (
                quote.price_status == "CANDIDATE_ACTIONABLE"
                and counts[setup.strategy_day] >= params.max_new_entries_per_day
            ):
                setups[key] = replace(setup, audit_note="DAILY_ENTRY_LIMIT_REACHED")
                continue
            status = "PATTERN_CONFIRMED_PRICE_MISSED"
            if quote.price_status == "CANDIDATE_ACTIONABLE":
                status = "TRIGGERED"
                counts[setup.strategy_day] += 1
                entered[key] = setup.strategy_day
                opened.append(_open_position(setup, bar, rules))
            setups[key] = replace(
                setup,
                lifecycle_status=status,
                trigger_5m_closed_at=bar.close_at,
                trigger_available_at=bar.available_at,
                trigger_reference_price=bar.close,
                audit_note=None,
            )

    for key, setup in setups.items():
        if setup.lifecycle_status in PENDING and setup.created_at <= cutoff:
            if key in entered:
                setups[key] = replace(setup, lifecycle_status="TRIGGERED", evaluated_at=cutoff)
            else:
                settled = settle_time(setup, cutoff)
                if (
                    intraday_range_extended
                    and settled.lifecycle_status in PENDING
                    and not _has_extended_range_space(
                        settled.direction,
                        settled.entry_zone_low,
                        settled.entry_zone_high,
                        settled.stop_price,
                        settled.tp1_price,
                        latest_close,
                        _effective_params(settled, params),
                    )
                ):
                    settled = replace(
                        settled,
                        lifecycle_status="INVALIDATED_STOP_ZONE",
                        audit_note="INTRADAY_RANGE_EXTENDED_RR_BELOW_MIN",
                    )
                setups[key] = replace(settled, evaluated_at=cutoff)
    return Settlement(tuple(setups.values()), tuple(opened))


def _r_at(position: SimulatedPosition, price: Decimal) -> Decimal:
    move = sign(position.direction) * (price - position.entry_price)
    return (move - position.estimated_cost_usd) / position.initial_r_usd


def _trail(
    position: SimulatedPosition,
    swings: tuple[Swing, ...],
    at: datetime,
    params: RuleParams,
) -> SimulatedPosition:
    if position.status != "TRAILING_AFTER_TP1":
        return position
    direction = position.direction
    side = sign(direction)
    swing_side = "low" if direction == "long" else "high"
    latest = next(
        (pivot for pivot in reversed(swings) if pivot.side == swing_side and pivot.available_at <= at),
        None,
    )
    if latest is None:
        return position
    proposed = latest.price - side * params.min_vol_buffer_usd
    if side * proposed <= side * position.current_stop_price:
        return position
    return replace(
        position,
        current_stop_price=proposed,
        stop_effective_at=max(latest.available_at, position.tp1_hit_at),
    )


def _advance_bar(position: SimulatedPosition, bar: Bar, *, allow_targets: bool = True) -> SimulatedPosition:
    side = sign(position.direction)
    before_tp1 = position.status == "OPEN"
    tp2 = position.tp2_price
    tp2_hit = allow_targets and tp2 is not None and side * bar.favorable_extreme(position.direction) >= side * tp2
    stop, tp1 = _touched_prices(position.direction, bar, position.current_stop_price, position.tp1_price)
    tp1 = allow_targets and tp1
    stop = stop and (position.stop_effective_at is None or bar.open_at >= position.stop_effective_at)
    if stop:
        gapped_past_stop = (
            side * bar.open < side * position.current_stop_price
            if bar.open_at >= position.opened_at
            else side * bar.favorable_extreme(position.direction) < side * position.current_stop_price
        )
        if gapped_past_stop:
            exit_price = side * min(side * bar.open, side * bar.adverse_extreme(position.direction))
        else:
            exit_price = position.current_stop_price
        if gapped_past_stop:
            note = "STOP_GAPPED_THROUGH"
        elif (before_tp1 and tp1) or tp2_hit:
            note = "SAME_BAR_STOP_BEFORE_TARGET"
        else:
            note = position.audit_note
        return replace(
            position,
            status="STOPPED_OUT" if before_tp1 else "CLOSED_BY_TRAIL",
            realized_r=position.realized_r + position.remaining_weight * _r_at(position, exit_price),
            remaining_weight=Decimal("0.00"),
            closed_at=bar.close_at,
            audit_note=note,
        )
    if before_tp1 and tp1:
        weight = position.tp1_partial_weight
        position = replace(
            position,
            status="TRAILING_AFTER_TP1",
            tp1_hit_at=bar.close_at,
            remaining_weight=position.remaining_weight - weight,
            realized_r=position.realized_r + weight * _r_at(position, position.tp1_price),
        )
    if tp2_hit and position.status == "TRAILING_AFTER_TP1":
        return replace(
            position,
            status="CLOSED_AT_TP2",
            closed_at=bar.close_at,
            realized_r=position.realized_r + position.remaining_weight * _r_at(position, tp2),
            remaining_weight=Decimal("0.00"),
        )
    return position


def _rollback_uncovered_5m_action(
    position: SimulatedPosition,
    m15: tuple[Bar, ...],
    fine: dict[datetime, Bar],
    swings: tuple[Swing, ...],
    params: RuleParams,
) -> SimulatedPosition:
    """Undo a premature 5m TP1, hold, or close when an overlapping or earlier uncovered 15m bar arrives."""
    horizon = position.closed_at or position.evaluated_at
    reopen_bar = None
    for coarse in m15:
        if coarse.close_at <= position.opened_at or _post_entry_5m_covered(coarse, fine, position.opened_at):
            continue
        in_bar_close = position.closed_at is not None and coarse.open_at < position.closed_at <= coarse.close_at
        in_bar_tp1 = position.tp1_hit_at is not None and coarse.open_at < position.tp1_hit_at < coarse.close_at
        missed_earlier_stop = False
        if horizon is not None and coarse.close_at <= horizon:
            had_tp1 = position.tp1_hit_at is not None and position.tp1_hit_at <= coarse.open_at
            stop_level = (
                position.current_stop_price
                if had_tp1 and (position.stop_effective_at is None or coarse.open_at >= position.stop_effective_at)
                else position.initial_stop_price
            )
            missed_earlier_stop = _touched_prices(position.direction, coarse, stop_level, position.tp1_price)[0]
        if in_bar_close or in_bar_tp1 or missed_earlier_stop:
            reopen_bar = coarse
            break
    if reopen_bar is None:
        return position
    restore_at = max(reopen_bar.open_at, position.opened_at)
    if position.tp1_hit_at is not None and position.tp1_hit_at <= reopen_bar.open_at:
        weight = position.tp1_partial_weight
        keep_stop = position.stop_effective_at is None or position.stop_effective_at <= reopen_bar.open_at
        restored = replace(
            position,
            status="TRAILING_AFTER_TP1",
            current_stop_price=position.current_stop_price if keep_stop else position.initial_stop_price,
            stop_effective_at=position.stop_effective_at if keep_stop else None,
            remaining_weight=Decimal("1.00") - weight,
            realized_r=weight * _r_at(position, position.tp1_price),
            closed_at=None,
            evaluated_at=restore_at,
            audit_note=None,
        )
        return _trail(restored, swings, restore_at, params)
    return replace(
        position,
        status="OPEN",
        current_stop_price=position.initial_stop_price,
        stop_effective_at=None,
        tp1_hit_at=None,
        remaining_weight=Decimal("1.00"),
        realized_r=Decimal("0.00"),
        closed_at=None,
        evaluated_at=restore_at,
        audit_note=None,
    )


@fixed_decimal
def advance_simulated_positions(
    positions: Sequence[SimulatedPosition],
    bars_15m: BarInputs,
    bars_5m: BarInputs,
    as_of: datetime,
    params: RuleParams = DEFAULT_RULES,
) -> tuple[SimulatedPosition, ...]:
    cutoff = utc(as_of)
    m15 = closed_bars(bars_15m, cutoff, M15)
    m5 = closed_bars(bars_5m, cutoff, M5)
    swings = confirmed_swings(m15)
    timeline, fine, _ = _bar_timeline(m15, m5)
    advanced = []
    for position in positions:
        if position.opened_at > cutoff:
            advanced.append(position)
            continue
        position = _rollback_uncovered_5m_action(position, m15, fine, swings, params)
        if position.status not in LIVE_POSITION_STATUSES:
            advanced.append(position)
            continue
        pos_uncovered_15m = tuple(
            coarse
            for coarse in m15
            if coarse.close_at > position.opened_at and not _post_entry_5m_covered(coarse, fine, position.opened_at)
        )
        since = position.evaluated_at or position.opened_at
        blocked_at: datetime | None = None
        for _, kind, _, bar, _ in timeline:
            if bar.close_at <= since or bar.close_at <= position.opened_at:
                continue
            allow_targets = True
            if kind == 1:
                enclosing_uncovered = any(
                    coarse.open_at <= bar.open_at < coarse.close_at for coarse in pos_uncovered_15m
                )
                if enclosing_uncovered:
                    continue
                if not _has_contiguous_5m_prefix(bar, fine, position.opened_at):
                    gap_at = max(_m15_bucket_start(bar.open_at), _floor_m5(position.opened_at))
                    blocked_at = gap_at if blocked_at is None else min(blocked_at, gap_at)
                    break
                if bar.open_at < position.opened_at:
                    allow_targets = False
            else:
                if _post_entry_5m_covered(bar, fine, position.opened_at):
                    continue
                if bar.open_at < position.opened_at:
                    allow_targets = False
            # A trailing pivot can affect a bar only if confirmed at its open.
            position = _trail(position, swings, max(bar.open_at, position.opened_at), params)
            position = _advance_bar(position, bar, allow_targets=allow_targets)
            if position.status not in LIVE_POSITION_STATUSES:
                break
        next_evaluated = cutoff if blocked_at is None else min(cutoff, blocked_at)
        advanced.append(
            replace(_trail(position, swings, next_evaluated, params), evaluated_at=max(since, next_evaluated))
        )
    return tuple(advanced)


_CONFIRM_15M = {
    "S1": "15m 回踩结构位并收回",
    "S2": "15m 实体收盘突破",
    "S3": "15m 假破边界后收回",
    "S4": "15m 区间边缘假破收回",
}
_TRIGGER_5M = {
    "S1": "5m 回调后突破微观结构",
    "S2": "5m 首次回踩守住并突破回踩结构",
    "S3": "5m 二次测试失败并突破两次测试间微观结构",
    "S4": "5m 二次测试失败并突破两次测试间微观结构",
}


def playbook_confirmation_steps(strategy: str) -> dict[str, str]:
    return {"confirmation_15m": _CONFIRM_15M[strategy], "trigger_5m": _TRIGGER_5M[strategy]}


@fixed_decimal
def build_decision_card_projection(
    as_of: datetime,
    decision: DirectionDecision,
    h4_state: H4State,
    h1_state: H1State,
    playbooks: PlaybookEvaluation,
    event_window: EventWindowState,
    *,
    previous_settlement: Settlement | None = None,
    positions: Sequence[SimulatedPosition] = (),
    live_spot_price: Decimal | None = None,
    live_quote_at: datetime | None = None,
    dominant_driver: str | None = None,
    revision_triggers: Sequence[str] = (),
    new_evidence: Sequence[str] = (),
    traversed_levels: Sequence[str] = (),
    intraday_range_extended: bool = False,
    params: RuleParams = DEFAULT_RULES,
) -> dict:
    """Build the six decision-card sections from frozen states and a closed quote."""
    cutoff = utc(as_of)
    if event_window.as_of != cutoff:
        raise ValueError("event window cutoff differs from projection cutoff")
    quote_at = utc(live_quote_at) if live_quote_at is not None else None
    if quote_at is None or quote_at > cutoff:
        quote_at, live_spot_price = None, None
    previous = previous_settlement.opportunities if previous_settlement else ()
    active = next(
        (pos for pos in positions if pos.status in LIVE_POSITION_STATUSES and pos.opened_at <= cutoff),
        None,
    )
    statuses = set()
    cards = []
    latest_event = event_window.event
    rendered = set()
    consumed = {position.opportunity_id for position in positions if position.opened_at <= cutoff}
    confirmed = {"TRIGGERED", "PATTERN_CONFIRMED_PRICE_MISSED"}
    for setup in (*playbooks.candidates, *(item for item in previous if item.lifecycle_status in confirmed)):
        if len(cards) == params.max_candidates_per_batch:
            break
        if setup.opportunity_id in rendered or setup.created_at > cutoff:
            continue
        rendered.add(setup.opportunity_id)
        effective = _effective_params(setup, params)
        expires = min(setup.valid_until, event_window.expiry_for(setup.created_at))
        pattern = (
            setup.lifecycle_status in confirmed
            and setup.trigger_5m_closed_at is not None
            and quote_at is not None
            and (setup.trigger_available_at or setup.trigger_5m_closed_at) <= quote_at
        )
        quote = (
            evaluate_live_quote_against_setup(
                setup.direction,
                setup.entry_zone_low,
                setup.entry_zone_high,
                setup.worst_acceptable_price,
                setup.stop_price,
                setup.tp1_price,
                live_spot_price,
                pattern,
                effective,
            )
            if live_spot_price is not None
            else None
        )
        allowed = (
            setup.direction in decision.directions
            and setup.primary_strategy in decision.strategies
            and cutoff < expires
            and not event_window.new_entry_paused
            and not is_quiet_hours(cutoff)
            and setup.opportunity_id not in consumed
        )
        extended_invalid = (
            intraday_range_extended
            and setup.lifecycle_status in PENDING
            and not _has_extended_range_space(
                setup.direction,
                setup.entry_zone_low,
                setup.entry_zone_high,
                setup.stop_price,
                setup.tp1_price,
                live_spot_price,
                effective,
            )
        )
        lifecycle_status = "INVALIDATED_STOP_ZONE" if extended_invalid else setup.lifecycle_status
        if extended_invalid:
            price_status = "INVALIDATED_STOP_ZONE"
        elif setup.lifecycle_status == "PATTERN_CONFIRMED_PRICE_MISSED":
            price_status = setup.lifecycle_status
        else:
            price_status = quote.price_status if quote else "WAITING_FOR_SETUP"
            if price_status == "CANDIDATE_ACTIONABLE" and not allowed:
                price_status = "WAITING_FOR_SETUP"
        statuses.add(price_status)
        confirmation = setup.confirmation_strategy or setup.primary_strategy
        cards.append(
            {
                "opportunity_id": setup.opportunity_id,
                "anchor_zone_id": setup.anchor_zone_id,
                "direction": setup.direction,
                "role_rank": setup.role_rank,
                "primary_strategy": setup.primary_strategy,
                "confirmation_strategy": setup.confirmation_strategy,
                **playbook_confirmation_steps(confirmation),
                "confirm_15m_closed_at": setup.confirm_15m_closed_at,
                "trigger_5m_closed_at": setup.trigger_5m_closed_at,
                "ema26_15m": setup.ema26_15m,
                "lifecycle_status": lifecycle_status,
                "price_status": price_status,
                "execution_numbers": {
                    "live_spot_price": live_spot_price,
                    "live_quote_at": quote_at,
                    "entry_zone_low": setup.entry_zone_low,
                    "entry_zone_high": setup.entry_zone_high,
                    "worst_acceptable_price": setup.worst_acceptable_price,
                    "stop_price": setup.stop_price,
                    "tp1_price": setup.tp1_price,
                    "tp2_price": setup.tp2_price,
                    "estimated_cost_usd_per_oz": setup.estimated_cost_usd,
                    "planned_rr_at_mid": setup.planned_rr_at_mid,
                    "planned_rr_at_worst": setup.planned_rr_at_worst,
                    "live_rr": quote.live_rr if quote else None,
                    "stop_distance_usd": quote.stop_distance_usd if quote else None,
                    "priority_2r": quote.priority_2r if quote else None,
                },
                "invalidation_and_expiry": {
                    "valid_until": expires,
                    "stop_price": setup.stop_price,
                    "stop_basis": "15m",
                    "h1_protection_level": h1_state.h1_protection_level,
                    "event_pause_start": latest_event.pause_start if latest_event else None,
                },
            }
        )
    action = decision.action_state
    if active is not None:
        action = "POSITION_MANAGEMENT"
    elif is_quiet_hours(cutoff):
        action = "SESSION_CLOSED_OR_QUIET"
    elif event_window.new_entry_paused:
        action = "EVENT_PAUSE_WINDOW"
    elif decision.directions and "CANDIDATE_ACTIONABLE" in statuses:
        action = "CANDIDATE_ACTIONABLE"
    elif decision.directions and "PATTERN_CONFIRMED_PRICE_MISSED" in statuses:
        action = "PATTERN_CONFIRMED_PRICE_MISSED"

    return {
        "action_now": {"state": action, "recovery_level": decision.h1_recovery_level, "is_trade_instruction": False},
        "what_changed": {
            "previous_settlement": [
                {
                    "opportunity_id": setup.opportunity_id,
                    "lifecycle_status": setup.lifecycle_status,
                    "audit_note": setup.audit_note,
                }
                for setup in previous
            ],
            "new_evidence": list(new_evidence),
            "traversed_levels": list(traversed_levels),
        },
        "current_judgment": {
            "macro_bias": decision.macro_bias,
            "dominant_driver": dominant_driver,
            "revision_triggers": list(revision_triggers),
            **asdict(h4_state),
            "h1_regime": h1_state.h1_regime,
            "h1_protection_level": h1_state.h1_protection_level,
            "h1_recovery_level": decision.h1_recovery_level,
            "h1_range_bounds": h1_state.h1_range_bounds,
            "allowed_direction": decision.allowed_direction,
            "intraday_range_extended": intraday_range_extended,
            "market_observations": [asdict(item) for item in playbooks.market_observations],
        },
        "playbooks": cards,
        "invalidation_and_expiry": {
            "event_pause_start": latest_event.pause_start if latest_event else None,
            "event_at": latest_event.event_at if latest_event else None,
            "valid_until": event_window.valid_until,
        },
        "active_position": asdict(active) if active else None,
    }
