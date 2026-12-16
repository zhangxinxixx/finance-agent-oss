"""Point-in-time XAUUSD V1 ablations. The input tape contains observations, never labels or P&L."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from apps.analysis.strategy.intraday_v1.clock_and_day import (
    evaluate_event_window,
    is_quiet_hours,
    quiet_hours_cutoff_utc,
    resolve_slot_schedule_utc,
    resolve_strategy_day,
)
from apps.analysis.strategy.intraday_v1.direction_arbiter import (
    analyze_h1_structure,
    analyze_h4_structure,
    arbitrate_direction,
)
from apps.analysis.strategy.intraday_v1.execution_math import (
    ZERO_COST,
    RuleParams,
    atr14_from_closed_bars,
    compute_rr,
    evaluate_live_quote_against_setup,
)
from apps.analysis.strategy.intraday_v1.handoff_and_position import (
    LIVE_POSITION_STATUSES,
    SimulatedPosition,
    advance_simulated_positions,
    settle_previous_opportunities,
)
from apps.analysis.strategy.intraday_v1.models import (
    H1,
    H4,
    M5,
    M15,
    closed_bars,
    decimal,
    sign,
    spot_swing_levels,
    utc,
)
from apps.analysis.strategy.intraday_v1.playbooks import PENDING, Opportunity, evaluate_playbooks, mapped_option_levels
from apps.analysis.strategy.intraday_v11.models import fingerprint, fixed_decimal
from apps.api.schemas.intraday_plan import IntradayAblationReportResponse
from apps.features.options.spot_option_map import build_spot_option_price_map
from apps.features.research.level_lifecycle import evaluate_level_interactions

PERIODS = {"5m": M5, "15m": M15, "1h": H1, "4h": H4}
EVIDENCE_PERIODS = {**PERIODS, "1d": timedelta(days=1)}
ZERO = Decimal(0)
UTC_GRID_ORIGIN = datetime(1970, 1, 1, tzinfo=UTC)
Row = dict[str, Any]


@dataclass(frozen=True)
class Bulletin:
    available_at: datetime
    trade_date: date
    edition: str
    decision: Row

    @property
    def visible_at(self):
        clocks = (self.decision.get("published_at"), self.decision.get("meta", {}).get("generated_at"))
        return max([utc(self.available_at), *(utc(stamp) for stamp in clocks if stamp is not None)])


def _edition_allowed(edition, trade_date, available, day, slot, at):
    if trade_date > day or available > at:
        return False
    if edition == "PRELIMINARY":
        return True
    if edition != "FINAL":
        return False
    # The current release usually carries yesterday's CME business date. Its date
    # alone cannot distinguish today's terminal revision from a prior visible final.
    return (slot == "NY_MORNING_REVIEW" and at >= resolve_slot_schedule_utc(day)["NY_MORNING_REVIEW"]) or (
        trade_date < day and resolve_strategy_day(available) < day
    )


def visible_bulletin(bulletins: Sequence[Bulletin], slot: str, as_of: datetime) -> Bulletin | None:
    at = utc(as_of)
    allowed = [
        b
        for b in bulletins
        if _edition_allowed(b.edition, b.trade_date, b.visible_at, resolve_strategy_day(at), slot, at)
    ]
    return max(allowed, key=lambda b: (b.trade_date, b.edition == "FINAL", b.visible_at), default=None)


@dataclass(frozen=True)
class ResearchSlot:
    as_of: datetime
    slot: str
    macro_bias: str | None
    macro_available_at: datetime | None
    # None derives causal swing levels. An explicitly empty frozen set stays empty.
    spot_levels: Sequence[Row] | None = None
    bulletins: Sequence[Bulletin] = ()
    events: Sequence[Row] = ()
    # The existing batch pins its spot map, evidence timestamp and exact input series.
    frozen_map: Row | None = None
    map_available_at: datetime | None = None
    bar_manifest: Mapping[str, Row] | None = None
    intraday_range_extended: bool = False
    interim_review: bool = False
    s1_structure_pricing: bool = True


@dataclass(frozen=True)
class ReplayDay:
    strategy_day: date
    through: datetime
    source: str  # producer family, e.g. twelvedata_xauusd
    bars: Mapping[str, Sequence[Row]]
    slots: Sequence[ResearchSlot]
    # BAR_CLOSE snapshots pin the actual trigger-time inputs too.
    monitor_hashes: Mapping[datetime, Mapping[str, str]] = field(default_factory=dict)
    frozen_bars: Mapping[datetime, Mapping[str, Sequence[Row]]] = field(default_factory=dict)
    # Which production availability clock reproduced each sealed series (audit trail, not a bypass).
    evidence_rules: Mapping[datetime, Mapping[str, str]] = field(default_factory=dict)


def _series_source(source, frame):
    return f"{source}_{'daily' if frame == '1d' else frame}"


def frozen_evidence_mismatch(bars, batch, monitor, source):
    """Compare the same normalized tape to every proof sealed at this cutoff."""
    for frame in dict.fromkeys((*batch, *monitor)):
        rows = bars[frame]
        digest = fingerprint(rows)
        if frame in batch:
            proof = batch[frame]
            if (
                proof["source"] != _series_source(source, frame)
                or len(rows) != proof["count"]
                or digest != proof["sha256"]
            ):
                return f"frozen {frame} evidence mismatch"
            for key in ("close_at", "available_at"):
                last_key = f"last_{key}"
                if last_key in proof:
                    stamp = proof[last_key]
                    if (utc(stamp) if stamp is not None else None) != (rows[-1][key] if rows else None):
                        return f"frozen {frame} evidence mismatch ({last_key})"
        if frame in monitor and monitor[frame] != digest:
            return f"frozen monitor {frame} evidence mismatch"
    return None


def _market_clock(day, coverage=None):
    """Visit availability events, retaining the latest *then visible* revision per close."""
    start = quiet_hours_cutoff_utc(day.strategy_day - timedelta(days=1))
    end = utc(day.through)
    events = defaultdict(lambda: defaultdict(list))
    scheduled = {utc(s.as_of): s for s in day.slots}
    if len(scheduled) != len(day.slots):
        raise ValueError("ambiguous research slots at the same cutoff")
    for frame in EVIDENCE_PERIODS:
        for row in day.bars.get(frame, ()):
            if (
                row["source"] != _series_source(day.source, frame)
                or row.get("asset", "XAUUSD") != "XAUUSD"
                or not row.get("is_closed", True)
            ):
                continue
            at = max(utc(row["close_at"]), utc(row["available_at"]))
            if at <= end:
                events[max(start, at)][frame].append(row)
    history = {frame: {} for frame in EVIDENCE_PERIODS}
    bars = {frame: [] for frame in EVIDENCE_PERIODS}
    for at in sorted(set(events) | scheduled.keys() | day.monitor_hashes.keys() | {end}):
        if not start <= at <= end:
            continue
        arrivals_at = dict(events.get(at, {}))
        for frame, pinned in day.frozen_bars.get(at, {}).items():
            if any(row["source"] != _series_source(day.source, frame) for row in pinned):
                raise ValueError("unexpected frozen spot source")
            history[frame].clear()
            arrivals_at[frame] = pinned
        for frame, arrivals in arrivals_at.items():
            if frame == "4h" and at == start and frame not in day.frozen_bars.get(at, {}):
                # Some historical 4h archives change bar alignment. Only the
                # unambiguous suffix may warm up a new replay. Never trim a seal.
                ends = sorted({utc(row["close_at"]) for row in arrivals})[-360:]
                overlaps = [right for left, right in zip(ends, ends[1:]) if right - left < PERIODS[frame]]
                if overlaps:
                    ends = [end for end in ends if end > overlaps[-1]]
                    if coverage is not None:
                        coverage[f"warmup_overlap_resets_{frame}"] += 1
                retained = set(ends)
                arrivals = [row for row in arrivals if utc(row["close_at"]) in retained]
            # closed_bars validates OHLC, duration, duplicate revisions and both visibility clocks.
            for bar in closed_bars(arrivals, at, EVIDENCE_PERIODS[frame]):
                history[frame][bar.close_at] = vars(bar)
            bars[frame] = [row for _, row in sorted(history[frame].items())[-360:]]
        slot = scheduled.get(at)
        batch = slot.bar_manifest if slot and slot.bar_manifest is not None else {}
        if slot and slot.bar_manifest is not None and not PERIODS.keys() <= batch.keys():
            raise ValueError(f"incomplete frozen batch evidence at {at.isoformat()}")
        monitor = day.monitor_hashes.get(at, {})
        mismatch = frozen_evidence_mismatch(bars, batch, monitor, day.source)
        if mismatch:
            raise ValueError(f"{mismatch} at {at.isoformat()}")
        if coverage is not None:
            for frame in batch.keys() | monitor.keys():
                rule = day.evidence_rules.get(at, {}).get(frame)
                if rule is not None:
                    coverage[f"sealed_evidence_clock_{rule}"] += 1
        # Daily evidence authenticates ATR inputs and never advances the execution clock by itself.
        if slot or monitor or at == end or arrivals_at.keys() != {"1d"}:
            yield at, slot, bars, arrivals_at


def _map_for_slot(slot, bars):
    at = utc(slot.as_of)
    if slot.bar_manifest is not None or slot.frozen_map is not None:
        mapped = slot.frozen_map or {}
        available = slot.map_available_at
        trade_date = mapped.get("bulletin_trade_date")
        if (
            not available
            or not trade_date
            or not _edition_allowed(
                mapped.get("edition"),
                date.fromisoformat(str(trade_date)),
                utc(available),
                resolve_strategy_day(at),
                slot.slot,
                at,
            )
        ):
            return None, None
    else:
        bulletin = visible_bulletin(slot.bulletins, slot.slot, at)
        if bulletin is None:
            return None, None
        mapped = build_spot_option_price_map(bulletin.decision, bars, at)
        if mapped["edition"] != bulletin.edition or str(mapped["bulletin_trade_date"]) != str(bulletin.trade_date):
            raise ValueError("CME decision identity differs from its visibility record")
        available = bulletin.visible_at
    basis = mapped.get("sync_basis", {})
    if basis.get("status") != "mapped":
        return None, None
    # A map cannot be dated earlier than the visible revision of its synchronized quote.
    spot_at, gc_at = utc(mapped["spot_quote_at"]), utc(mapped["gc_quote_at"])
    quote = next((row for row in bars if row["close_at"] == spot_at), None)
    if (
        not quote
        or quote["close"] != decimal(str(basis["spot_price"]))
        or max(spot_at, gc_at) > at
        or abs(spot_at - gc_at) > M5
    ):
        return None, None
    return mapped, max(utc(available), gc_at, quote["available_at"])


@dataclass(eq=False)
class Arm:
    """An independent execution ledger. Paired trials isolate each confirmed PA opportunity."""

    initial: dict[str, Opportunity] = field(default_factory=dict)
    pending: dict[str, Opportunity] = field(default_factory=dict)
    positions: dict[str, SimulatedPosition] = field(default_factory=dict)
    confirmation_prices: dict[str, Decimal] = field(default_factory=dict)
    statuses: dict[str, str] = field(default_factory=dict)
    untriggered_end: dict[str, tuple[datetime, datetime]] = field(default_factory=dict)
    close_observed_at: dict[str, datetime] = field(default_factory=dict)
    unsealed_entries: set[str] = field(default_factory=set)
    cashflows: list[tuple[datetime, str, Decimal]] = field(default_factory=list)
    alerts: Counter = field(default_factory=Counter)
    directions: dict[date, str] = field(default_factory=dict)
    flips: int = 0

    def publish(self, setup, *, sealed):
        key = setup.opportunity_id
        self.alerts[key] += 1
        if key not in self.initial:
            self.initial[key] = self.pending[key] = setup
            if not sealed:
                self.unsealed_entries.add(key)

    def observe_direction(self, decision, day):
        if len(decision.directions) == 1:
            side = decision.directions[0]
            self.flips += day in self.directions and self.directions[day] != side
            self.directions[day] = side

    def open_direct(self, setup, price, at, rules, *, sealed):
        key = setup.opportunity_id
        self.initial[key] = setup
        if not sealed:
            self.unsealed_entries.add(key)
        self.confirmation_prices[key] = price
        quote = evaluate_live_quote_against_setup(
            setup.direction,
            setup.entry_zone_low,
            setup.entry_zone_high,
            setup.worst_acceptable_price,
            setup.stop_price,
            setup.tp1_price,
            price,
            True,
            rules,
        )
        if quote.price_status != "CANDIDATE_ACTIONABLE":
            self.statuses[key] = quote.price_status
            self.untriggered_end[key] = at, at
            return
        self.positions[key] = SimulatedPosition(
            f"sim-{key}",
            key,
            setup.strategy_day,
            setup.direction,
            price,
            at,
            setup.stop_price,
            setup.stop_price,
            abs(price - setup.stop_price),
            setup.tp1_price,
            setup.tp2_price,
            rules.estimated_cost_usd_per_oz,
            rules.tp1_partial_weight,
        )

    def advance(self, at, bars, h1, decision, window, rules, *, paired, extended, s1_structure_pricing):
        # A newly available 15m candle can resolve a provisional 5m exit.
        # Supply the complete visible fine prefix so earlier covered partial exits stay covered.
        new_coarse = [bar for bar in bars["15m"] if bar["available_at"] == at]
        positions = [
            pos
            for pos in self.positions.values()
            if pos.status in LIVE_POSITION_STATUSES
            or any(bar["open_at"] < pos.closed_at <= bar["close_at"] for bar in new_coarse)
        ]
        if positions:
            for pos in advance_simulated_positions(positions, bars["15m"], bars["5m"], at, rules):
                key = pos.opportunity_id
                previous = self.positions[key]
                delta = pos.realized_r - previous.realized_r
                if delta:
                    self.cashflows.append((at, key, delta))
                if pos.closed_at != previous.closed_at or (pos.closed_at is not None and delta):
                    self.close_observed_at[key] = at
                self.positions[key] = pos
        if not self.pending:
            return
        # Experiments 1–3 hold the confirmation, S and both targets fixed. Only
        # the causal 5m trigger is under test. Cadence arms carry the full V1 ledger.
        groups = [(s,) for s in self.pending.values()] if paired else [tuple(self.pending.values())]
        for group in groups:
            settled = settle_previous_opportunities(
                group,
                bars["15m"],
                bars["5m"],
                h1,
                window,
                at,
                rules,
                previous_positions=() if paired else tuple(self.positions.values()),
                direction_decision=decision,
                intraday_range_extended=extended,
                s1_structure_pricing=s1_structure_pricing,
            )
            for setup in settled.opportunities:
                key = setup.opportunity_id
                self.statuses[key] = setup.lifecycle_status
                if setup.lifecycle_status in PENDING:
                    if paired and setup.stop_price != self.initial[key].stop_price:
                        original = self.initial[key]
                        setup = replace(
                            setup,
                            stop_price=original.stop_price,
                            worst_acceptable_price=original.worst_acceptable_price,
                            planned_rr_at_mid=original.planned_rr_at_mid,
                            planned_rr_at_worst=original.planned_rr_at_worst,
                        )
                    self.pending[key] = setup
                else:
                    del self.pending[key]
                    if setup.lifecycle_status == "EXPIRED_QUIET_HOURS":
                        expires = min(setup.valid_until, window.expiry_for(setup.created_at))
                        # A bar first visible at expiry is already ineligible to trigger.
                        before_expiry = expires - timedelta(microseconds=1)
                        self.untriggered_end[key] = before_expiry, before_expiry
                    elif setup.lifecycle_status != "TRIGGERED":
                        self.untriggered_end[key] = setup.trigger_5m_closed_at or at, at
            for pos in settled.opened_positions:
                self.positions[pos.opportunity_id] = pos

    def score(self, cutoffs, first_seen_5m):
        outcomes, excluded = {}, Counter()
        for key, setup in self.initial.items():
            if key in self.unsealed_entries:
                excluded["VISIBILITY_EVIDENCE_MISSING"] += 1
                continue
            cutoff = cutoffs[setup.strategy_day]
            position = self.positions.get(key)
            if position is not None:
                if position.closed_at is None:
                    # No exit to verify. Later days' market closures are not
                    # evidence of a hole in this position's settlement path.
                    excluded["UNSETTLED_POSITION"] += 1
                    continue
                end, observed_at = position.closed_at, self.close_observed_at[key]
            elif self.statuses.get(key) == "REPLACED_BY_BATCH":
                excluded["REPLACED_BY_BATCH"] += 1
                continue
            elif key in self.untriggered_end and self.untriggered_end[key][1] <= cutoff:
                end, observed_at = self.untriggered_end[key]
            else:
                deadline = self.pending.get(key, setup).valid_until
                reason = "NOT_YET_DUE" if cutoff < deadline else "UNSETTLED_OPPORTUNITY"
                excluded[reason] += 1
                continue

            reason = _missing_5m_evidence(setup.created_at, end, observed_at, first_seen_5m)
            if reason:
                excluded[reason] += 1
            else:
                outcomes[key] = position.realized_r if position is not None else ZERO
        return outcomes, dict(excluded)

    def stats(self, cutoffs, outcomes, excluded, *, all_opportunities=False):
        closed = outcomes.keys() & self.positions.keys()
        curve = defaultdict(Decimal)
        daily = dict.fromkeys(str(day) for day in cutoffs)
        for key in outcomes:
            daily[str(self.initial[key].strategy_day)] = ZERO
        for at, key, delta in self.cashflows:
            if key not in closed:
                continue
            curve[at] += delta
            day = str(resolve_strategy_day(at))
            daily[day] = (daily.get(day) or ZERO) + delta
        net = peak = drawdown = ZERO
        for _, change in sorted(curve.items()):
            net += change
            peak = max(net, peak)
            drawdown = max(drawdown, peak - net)
        wins = sum(outcomes[key] > 0 for key in closed)
        candidate_count = len(self.initial)
        closed_count = sum(p.closed_at is not None for p in self.positions.values())
        scored_count = len(outcomes)
        legacy_n = candidate_count if all_opportunities else closed_count
        scored_n = scored_count if all_opportunities else len(closed)
        return dict(
            candidate_opportunity_count=candidate_count,
            triggered_opportunity_count=len(self.positions),
            scorable_opportunity_count=scored_count,
            scorable_untriggered_opportunity_count=scored_count - len(closed),
            scorable_closed_trade_count=len(closed),
            unscorable_reason_counts=excluded,
            opportunity_status_counts=dict(
                Counter(
                    "TRIGGERED" if key in self.positions else self.statuses.get(key, setup.lifecycle_status)
                    for key, setup in self.initial.items()
                )
            ),
            position_status_counts=dict(Counter(p.status for p in self.positions.values())),
            net_r=net if closed else None,
            max_drawdown_r=drawdown if closed else None,
            trade_count=len(self.positions),
            closed_trade_count=closed_count,
            winning_count=wins,
            losing_count=sum(outcomes[key] < 0 for key in closed),
            win_rate=Decimal(wins) / legacy_n if legacy_n and legacy_n == scored_n else None,
            win_rate_over_scorable_closed_trades=Decimal(wins) / len(closed) if closed else None,
            win_rate_over_scorable_opportunities=Decimal(wins) / scored_count if scored_count else None,
            mean_r_over_scorable_opportunities=net / scored_count if scored_count else None,
            open_position_count=sum(p.status in LIVE_POSITION_STATUSES for p in self.positions.values()),
            actionable_opportunity_count=len(self.positions),
            net_r_per_day=daily,
        )


def _missing_5m_evidence(start, end, observed_at, first_seen):
    """Check the whole observation path, including gaps between 15m buckets."""
    close = start - (start - UTC_GRID_ORIGIN) % M5 + M5
    previous_seen = start
    late = False
    while close <= end:
        seen = first_seen.get(close)
        if seen is None:
            return "MISSING_5M_BARS"
        late |= seen < previous_seen or seen > observed_at
        previous_seen = seen
        close += M5
    return "VISIBILITY_EVIDENCE_MISSING" if late else None


def _wall_rejects(setup, wall_rows, at, bars, rules):
    side = sign(setup.direction)
    entry = setup.entry_zone_low if side == 1 else setup.entry_zone_high
    active = evaluate_level_interactions(wall_rows, bars, at)["active_levels"]
    for row in active:
        target = decimal(row["zone_low" if side == 1 else "zone_high"])
        if side * entry < side * target < side * setup.tp1_price:
            rr = compute_rr(setup.direction, entry, setup.stop_price, target, rules.estimated_cost_usd_per_oz)
            if rr is not None and rr < rules.min_rr:
                return True
    return False


@fixed_decimal
def run_ablation(
    dataset: Iterable[ReplayDay],
    *,
    days: int = 20,
    estimated_cost_usd_per_oz: Decimal = ZERO_COST,
    dataset_kind: str = "memory",
) -> IntradayAblationReportResponse:
    if days < 1:
        raise ValueError("days must be positive")
    rules = RuleParams(estimated_cost_usd_per_oz=decimal(estimated_cost_usd_per_oz))
    off, macro_on, full, spot, direct, four, rolling = (Arm() for _ in range(7))
    filtered, changed, rejected = set(), set(), set()
    mapped_targets = {}
    coverage = Counter()
    cutoffs = {}
    first_seen_5m = {}
    for day in dataset:
        if (cutoffs and day.strategy_day <= next(reversed(cutoffs))) or len(cutoffs) >= days:
            raise ValueError("supply at most days distinct strategy days in ascending order")
        cutoffs[day.strategy_day] = utc(day.through)
        context = mapping = published = frozen_direction = None
        wall_rows = []
        h1 = h4 = atr = None
        paired_close = rolling_close = None
        for at, slot, bars, changes in _market_clock(day, coverage):
            # Its seal has been checked. An interim PA update is not a scheduled
            # decision in the four-slot control arm.
            if slot and slot.interim_review:
                coverage["interim_reviews_verified"] += 1
                slot = None
            m5, m15 = bars["5m"], bars["15m"]
            if "5m" in changes:
                for bar in m5:
                    first_seen_5m.setdefault(bar["close_at"], at)
            new_confirmation = bool(
                m15 and m15[-1]["available_at"] == at and (paired_close is None or m15[-1]["close_at"] > paired_close)
            )
            if new_confirmation:
                paired_close = m15[-1]["close_at"]
            if slot:
                if resolve_strategy_day(at) != day.strategy_day:
                    raise ValueError("slot outside strategy day")
                context = slot
                mapping, published = _map_for_slot(slot, m5)
                wall_rows = mapped_option_levels(mapping, published) if mapping else []
                coverage["research_slots"] += 1
                coverage["macro_visible_slots"] += bool(
                    slot.macro_bias and slot.macro_available_at and utc(slot.macro_available_at) <= at
                )
                coverage["macro_visibility_missing_slots"] = (
                    coverage["research_slots"] - coverage["macro_visible_slots"]
                )
                coverage["mapped_slots"] += bool(mapping)
                if mapping:
                    coverage[f"mapped_{mapping['edition'].lower()}_slots"] += 1
                coverage["frozen_slots"] += slot.bar_manifest is not None
            bias = None
            if (
                context
                and context.macro_available_at is not None
                and utc(context.macro_available_at) <= utc(context.as_of)
            ):
                bias = context.macro_bias
            if h1 is None or "1h" in changes or ("15m" in changes and h1.h1_regime == "PROTECTION_BROKEN"):
                h1 = analyze_h1_structure(bars["1h"], m15, at)
            if h4 is None or "4h" in changes:
                h4 = analyze_h4_structure(bars["4h"], at)
            if "15m" in changes:
                atr = atr14_from_closed_bars(closed_bars(m15, at, M15))
            price = m5[-1]["close"] if m5 and at - m5[-1]["close_at"] < M5 else None
            reference = price
            if reference is None and m15 and m15[-1]["available_at"] == at:
                reference = m15[-1]["close"]
            pa = arbitrate_direction("NEUTRAL", h4, h1, reference)
            allowed = arbitrate_direction(bias or "CONFLICTED", h4, h1, reference)
            window = evaluate_event_window(at, context.events if context else ())
            if allowed.cancel_untriggered_directions:
                filtered.update(
                    key
                    for key, setup in macro_on.pending.items()
                    if setup.direction in allowed.cancel_untriggered_directions and setup.direction in pa.directions
                )
            for arm, direction in (
                (off, pa),
                (macro_on, allowed),
                (full, allowed),
                (spot, allowed),
                (direct, allowed),
                (four, frozen_direction or allowed),
                (rolling, allowed),
            ):
                arm.advance(
                    at,
                    bars,
                    h1,
                    direction,
                    window,
                    rules,
                    paired=arm not in (four, rolling),
                    extended=context.intraday_range_extended if context else False,
                    s1_structure_pricing=context.s1_structure_pricing if context else True,
                )
            if slot:
                frozen_direction = allowed
                four.observe_direction(allowed, day.strategy_day)
            if not (
                context
                and bias is not None
                and reference is not None
                and m15
                and bars["1h"]
                and bars["4h"]
                and at - m15[-1]["close_at"] < M15
                and at - bars["1h"][-1]["close_at"] <= H1
                and not is_quiet_hours(at)
                and not window.new_entry_paused
            ):
                continue
            if not (slot or "5m" in changes or "15m" in changes):
                continue
            # Reconstructed historical slots can describe activity. Scoring a
            # historical candidate requires the production research cutoff seal.
            sealed = dataset_kind != "database" or context.bar_manifest is not None
            levels = context.spot_levels if context.spot_levels is not None else spot_swing_levels(bars, at)
            interactions = evaluate_level_interactions(levels, m15, at)

            def candidates(direction, option_map, previous=()):
                return evaluate_playbooks(
                    day.strategy_day,
                    direction,
                    m15,
                    m5,
                    interactions,
                    at,
                    atr14_15m=atr,
                    h4_state=h4,
                    event_window=window,
                    option_price_map=option_map,
                    option_map_available_at=published if option_map else None,
                    params=rules,
                    previous_opportunities=previous,
                    intraday_range_extended=context.intraday_range_extended,
                    s1_structure_pricing=context.s1_structure_pricing,
                ).candidates

            with_map = candidates(allowed, mapping)
            if (
                price is not None
                and slot
                and not any(p.status in LIVE_POSITION_STATUSES for p in four.positions.values())
            ):
                planned = candidates(allowed, mapping, tuple(four.pending.values())) if four.pending else with_map
                for setup in planned:
                    if setup.opportunity_id in four.pending:
                        four.pending[setup.opportunity_id] = setup
                    elif setup.opportunity_id not in four.initial:
                        four.publish(setup, sealed=sealed)
                # A new batch replaces the previous pending plan. It cannot leave a
                # vetoed or displaced setup armed between two scheduled reviews.
                retained = {s.opportunity_id for s in planned}
                for key in four.pending.keys() - retained:
                    del four.pending[key]
                    four.statuses[key] = "REPLACED_BY_BATCH"
            if price is not None and m5[-1]["available_at"] == at and m5[-1]["close_at"] != rolling_close:
                rolling_close = m5[-1]["close_at"]
                rolling.observe_direction(allowed, day.strategy_day)
                if not any(p.status in LIVE_POSITION_STATUSES for p in rolling.positions.values()):
                    for setup in with_map:
                        rolling.publish(setup, sealed=sealed)
            confirm = m15[-1]
            # Direct entry is modeled only at the newly observed 15m close. A late
            # plan or a later revision must never obtain an earlier fill.
            if not new_confirmation:
                continue
            base = candidates(pa, mapping)
            spot_setups = candidates(allowed, None) if mapping else with_map

            def confirmed(items):
                return {s.opportunity_id: s for s in items if s.confirm_15m_closed_at == confirm["close_at"]}

            base, mapped, plain = confirmed(base), confirmed(with_map), confirmed(spot_setups)
            for key, setup in base.items():
                if key not in off.initial:
                    off.publish(setup, sealed=sealed)
                    if setup.direction not in allowed.directions or setup.primary_strategy not in allowed.strategies:
                        filtered.add(key)
                    else:
                        macro_on.publish(setup, sealed=sealed)
            for key, setup in mapped.items():
                if key not in full.initial:
                    full.publish(setup, sealed=sealed)
                    direct.open_direct(setup, confirm["close"], at, rules, sealed=sealed)
            for key, setup in plain.items():
                if key in spot.initial:
                    continue
                spot.publish(setup, sealed=sealed)
                if key in mapped:
                    if (setup.tp1_price, setup.tp2_price) != (mapped[key].tp1_price, mapped[key].tp2_price):
                        changed.add(key)
                    mapped_targets[key] = (setup, mapped[key])
                elif _wall_rejects(setup, wall_rows, at, m15, rules):
                    rejected.add(key)

    basis = dict(
        statistics_basis="scorable_opportunities.v1",
        dataset_kind=dataset_kind,
        estimated_cost_usd_per_oz=rules.estimated_cost_usd_per_oz,
        cost_assumption="ZERO_COST" if rules.estimated_cost_usd_per_oz == ZERO_COST else "ESTIMATED_COST",
        net_return_validation="NOT_VALIDATED",
    )
    report = dict(asset="XAUUSD", days=days, sample_basis={
        **basis, "observed_strategy_days": len(cutoffs), "coverage": dict(coverage),
    })
    if not any(arm.initial for arm in (off, full, spot, four, rolling)):
        missing_macro = coverage["research_slots"] and not coverage["macro_visible_slots"]
        return IntradayAblationReportResponse(
            **report,
            status="unavailable",
            experiments=[],
            reason="macro_evidence_unavailable" if missing_macro else "insufficient_samples",
        )

    def experiment(name, arms, **metrics):
        return dict(
            name=name,
            arms=arms,
            **metrics,
            **basis,
            strategy_days=[str(d) for d in cutoffs],
            observation_cutoffs_utc={str(d): cutoff.isoformat() for d, cutoff in cutoffs.items()},
            coverage=dict(coverage),
        )

    scores = {arm: arm.score(cutoffs, first_seen_5m) for arm in (off, macro_on, full, spot, direct, four, rolling)}

    def arm_stats(arm, *, all_opportunities=False):
        return arm.stats(cutoffs, *scores[arm], all_opportunities=all_opportunities)

    filtered_r = [
        scores[off][0][k]
        for k in off.positions
        if k in filtered and k not in macro_on.positions and k in scores[off][0]
    ]
    macro = experiment(
        "macro_filter_ablation",
        {"macro_filter_on": arm_stats(macro_on), "macro_filter_off": arm_stats(off)},
        filtered_winning_opportunities_count=sum(r > 0 for r in filtered_r),
        filtered_winning_r=sum((r for r in filtered_r if r > 0), ZERO) if filtered_r else None,
        filtered_losing_opportunities_count=sum(r < 0 for r in filtered_r),
        filtered_losing_r=sum((r for r in filtered_r if r < 0), ZERO) if filtered_r else None,
    )
    for key, (plain, mapped) in mapped_targets.items():
        pos = spot.positions.get(key)
        if not pos or full.statuses.get(key) != "PATTERN_CONFIRMED_PRICE_MISSED":
            continue
        rr = compute_rr(
            mapped.direction, pos.entry_price, mapped.stop_price, mapped.tp1_price, rules.estimated_cost_usd_per_oz
        )
        if rr is not None and rr < rules.min_rr and sign(mapped.direction) * (plain.tp1_price - mapped.tp1_price) > 0:
            rejected.add(key)
    options = experiment(
        "option_map_ablation",
        {"spot_only": arm_stats(spot), "with_option_map": arm_stats(full)},
        target_changed_count=len(changed),
        rejected_by_option_wall_count=len(rejected),
    )

    n = len(full.initial)
    entry_arms = {}
    matched = [key for key in scores[full][0] if key in scores[direct][0]]
    for name, arm in (("direct_15m", direct), ("trigger_5m", full)):
        stats = arm_stats(arm, all_opportunities=True)
        outcomes = scores[arm][0]
        entry_arms[name] = dict(
            **stats,
            total_15m_opportunities=n,
            # The legacy field denotes the entire cohort. Leave it empty if any member is censored.
            mean_r_over_all_15m_opportunities=sum(outcomes.values(), ZERO) / n if n and len(outcomes) == n else None,
            mean_r_over_matched_scorable_opportunities=(
                sum((outcomes[key] for key in matched), ZERO) / len(matched) if matched else None
            ),
        )
    misses = Counter(full.statuses[key] for key in scores[full][0].keys() - full.positions.keys())
    improvements = [
        sign(p.direction) * (direct.confirmation_prices[k] - p.entry_price) for k, p in full.positions.items()
    ]
    entry = experiment(
        "entry_5m_vs_15m_ablation",
        entry_arms,
        total_15m_opportunities=n,
        matched_scorable_opportunity_count=len(matched),
        triggered_5m_count=len(full.positions),
        missed_to_tp1_zero_r_count=misses["MISSED_TARGET_REACHED_EARLY"],
        price_missed_zero_r_count=misses["PATTERN_CONFIRMED_PRICE_MISSED"],
        expired_zero_r_count=misses["EXPIRED_QUIET_HOURS"],
        pending_at_window_end_count=len(full.pending),
        avg_entry_improvement_usd=sum(improvements, ZERO) / len(improvements) if improvements else None,
    )
    cadence = experiment(
        "four_slot_vs_legacy_highfreq_ablation",
        {
            name: dict(
                **arm_stats(arm),
                duplicate_alert_count=sum(arm.alerts.values()) - len(arm.alerts),
                intraday_direction_flip_count=arm.flips,
            )
            for name, arm in (("intraday_plan_v1", four), ("legacy_highfreq_baseline", rolling))
        },
    )
    return IntradayAblationReportResponse(**report, status="available", experiments=[macro, options, entry, cadence])
