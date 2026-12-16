"""Advance the intraday simulation from committed candles in the caller's transaction."""

from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import math

from pydantic import TypeAdapter
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from apps.analysis.strategy.intraday_v1.clock_and_day import evaluate_event_window, resolve_strategy_day
from apps.analysis.strategy.intraday_v1.direction_arbiter import (
    DirectionDecision,
    analyze_h1_structure,
    analyze_h4_structure,
)
from apps.analysis.strategy.intraday_v1.execution_math import atr14_from_closed_bars, evaluate_intraday_range_extension
from apps.analysis.strategy.intraday_v1.handoff_and_position import (
    SimulatedPosition,
    advance_simulated_positions,
    settle_previous_opportunities,
)
from apps.analysis.strategy.intraday_v1.models import M5, M15, H1, H4, closed_bars, utc
from apps.analysis.strategy.intraday_v1.playbooks import Opportunity, PENDING
from apps.analysis.strategy.intraday_v11.models import fingerprint
from apps.features.market_data.canonical_candles import is_xauusd_compatible_row
from database.models.intraday_plan import IntradayOpportunity, IntradaySimulatedPosition, IntradayVisibilitySnapshot
from database.queries.intraday_plan import (
    get_latest_intraday_plan_batch,
    get_open_intraday_positions,
    upsert_intraday_opportunity,
    upsert_intraday_simulated_position,
    record_intraday_visibility_snapshot,
)
from database.queries.warehouse_read import list_completed_warehouse_candles

PERIODS = {"5m": M5, "15m": M15, "1h": H1, "4h": H4, "1d": timedelta(days=1)}
OPPORTUNITY = TypeAdapter(Opportunity)
POSITION = TypeAdapter(SimulatedPosition)


def db_utc(timestamp):
    # SQLite's DateTime adapter drops the offset on stored UTC columns.
    return timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else utc(timestamp)


def lock_strategy_day(db, asset, day):
    if asset != "XAUUSD":
        raise ValueError("intraday V1 requires XAUUSD")
    connection = db.connection()
    if connection.dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": f"intraday_plan.v1/{asset}/{day}"},
        )
    elif connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def spot_source(frame):
    return "twelvedata_xauusd_" + ("daily" if frame == "1d" else frame)


def read_spot_bars(db, asset, as_of, frames, *, limit=360):
    bars = {}
    for frame in frames:
        duration = PERIODS[frame]
        rows = list_completed_warehouse_candles(
            db,
            asset=asset,
            timeframe=frame,
            source=spot_source(frame),
            as_of=as_of,
            bar_duration=duration,
            limit=limit,
            start_time=as_of - duration * limit - timedelta(days=7),
        )
        visible = []
        for row in rows:
            ref = row.source_ref or {}
            if not is_xauusd_compatible_row(row) or ref.get("quality_status") in {"invalid", "rejected", "quarantined"}:
                continue
            opening = db_utc(row.open_time)
            # Prefer immutable first-commit created_at so periodic backfills that bump updated_at
            # do not push historical closed bars artificially into the future.
            ingested_candidates = (
                (row.created_at,)
                if row.created_at is not None
                else tuple(t for t in (row.updated_at, ref.get("retrieved_at")) if t is not None)
            )
            available = max(opening + duration, *(db_utc(t) for t in ingested_candidates))
            if available <= as_of:
                ohlc = (row.open, row.high, row.low, row.close)
                if not all(v is not None and math.isfinite(float(v)) for v in ohlc):
                    continue
                if frame == "4h" and visible and opening < visible[-1]["close_at"]:
                    # Drop older partial provider grid-shift bar (e.g. Sunday 4h realignment).
                    visible.pop()
                visible.append(
                    dict(
                        open_time=opening,
                        close_at=opening + duration,
                        available_at=available,
                        open=Decimal(str(row.open)),
                        high=Decimal(str(row.high)),
                        low=Decimal(str(row.low)),
                        close=Decimal(str(row.close)),
                    )
                )
        bars[frame] = visible
    return bars


def visible_bars(series, cutoff, frames):
    for frame in frames:
        if any(row.get("source", spot_source(frame)) != spot_source(frame) for row in series[frame]):
            raise ValueError(f"mixed or unexpected spot source for {frame}")
    return {frame: [asdict(bar) for bar in closed_bars(series[frame], cutoff, PERIODS[frame])] for frame in frames}


def frozen_direction(batch):
    judgment = batch.decision_card_json["current_judgment"]
    return DirectionDecision(
        batch.macro_bias,
        batch.allowed_direction,
        tuple(judgment["strategies"]),
        tuple(judgment["directions"]),
        batch.decision_card_json["action_now"]["state"],
    )


def persist_opportunity(db, asset, setup, batch_id, observed_at, row=None):
    # Typed prices are the query projection. The checkpoint preserves unrounded
    # Decimal geometry, the causal microstructure cursor and original publication.
    state = OPPORTUNITY.dump_python(setup, mode="json")
    checkpoint = {**(row.invalidation_rule_json if row else {}), "setup": state}
    if row is not None and checkpoint == row.invalidation_rule_json:
        return row
    checkpoint["observed_at"] = observed_at.isoformat()
    fields = {
        col.name: getattr(setup, col.name)
        for col in IntradayOpportunity.__table__.columns
        if hasattr(setup, col.name) and col.name != "created_at"
    }
    return upsert_intraday_opportunity(
        db,
        **fields,
        asset=asset,
        created_batch_id=row.created_batch_id if row else batch_id,
        last_updated_batch_id=batch_id,
        invalidation_rule_json=checkpoint,
    )


def advance_ledger(
    db, *, asset, day, batch_id, bars, window, h1, decision, h4=None, intraday_range_extended=False
):
    # A reused Session may still hold a ledger row from before another worker
    # held the day lock. Refresh the mutable checkpoint under this transaction.
    query = (
        select(IntradayOpportunity)
        .where(IntradayOpportunity.asset == asset, IntradayOpportunity.strategy_day == day)
        .order_by(IntradayOpportunity.role_rank, IntradayOpportunity.opportunity_id)
        .execution_options(populate_existing=True)
    )
    rows = {row.opportunity_id: row for row in db.scalars(query)}
    prior = [OPPORTUNITY.validate_python(row.invalidation_rule_json["setup"]) for row in rows.values()]
    open_rows = get_open_intraday_positions(db, asset, day)
    positions = [
        POSITION.validate_python(rows[row.opportunity_id].invalidation_rule_json["position"]) for row in open_rows
    ]
    if any(utc(row.invalidation_rule_json["observed_at"]) > window.as_of for row in rows.values()):
        raise ValueError("cutoff precedes the persisted intraday ledger; replay into a fresh ledger")
    # A 5m writer and a 15m writer can commit the quarter-hour in either
    # order. Do not consume that interval twice or advance past its missing half.
    m5, m15, hourly = bars["5m"], bars["15m"], bars["1h"]
    through = (
        min(m5[-1]["close_at"], m15[-1]["close_at"] + M15 - M5, hourly[-1]["close_at"] + H1 - M5)
        if m5 and m15 and hourly
        else None
    )
    candidate_5m = [b for b in m5 if through and b["close_at"] <= through]
    candidate_15m = [b for b in m15 if through and b["close_at"] <= through]
    settled = settle_previous_opportunities(
        prior,
        candidate_15m,
        candidate_5m,
        h1,
        window,
        window.as_of,
        previous_positions=positions,
        direction_decision=decision,
        h4_state=h4,
        intraday_range_extended=intraday_range_extended,
    )
    settled = replace(
        settled,
        opportunities=tuple(
            replace(setup, evaluated_at=max(before.evaluated_at or before.created_at, through or before.created_at))
            if setup.lifecycle_status in PENDING
            else setup
            for before, setup in zip(prior, settled.opportunities, strict=True)
        ),
    )
    advanced = advance_simulated_positions(
        (*positions, *settled.opened_positions), bars["15m"], bars["5m"], window.as_of
    )
    for before, setup in zip(prior, settled.opportunities, strict=True):
        if before != setup:
            rows[setup.opportunity_id] = persist_opportunity(
                db, asset, setup, batch_id, window.as_of, rows[setup.opportunity_id]
            )
    # A sensor timestamp is an availability cutoff, not a consumed OHLC close.
    position_through = max((b["close_at"] for b in [*m5[-1:], *m15[-1:]]), default=None)
    previous_positions = {p.position_id: p for p in (*positions, *settled.opened_positions)}
    advanced = tuple(
        replace(
            p,
            evaluated_at=max(
                previous_positions[p.position_id].evaluated_at or p.opened_at, position_through or p.opened_at
            ),
        )
        for p in advanced
    )
    saved = {row.position_id: row for row in open_rows}
    for pos in advanced:
        owner = rows[pos.opportunity_id]
        checkpoint = POSITION.dump_python(pos, mode="json")
        if checkpoint == owner.invalidation_rule_json.get("position"):
            continue
        if pos.position_id in saved:
            row = saved[pos.position_id]
            for key in ("current_stop_price", "status", "remaining_weight", "tp1_hit_at", "realized_r"):
                setattr(row, key, getattr(pos, key))
        else:
            fields = {
                col.name: getattr(pos, col.name)
                for col in IntradaySimulatedPosition.__table__.columns
                if hasattr(pos, col.name)
            }
            upsert_intraday_simulated_position(db, asset=asset, **fields)
        owner.invalidation_rule_json = {
            **owner.invalidation_rule_json,
            "position": checkpoint,
            "observed_at": window.as_of.isoformat(),
        }
        owner.last_updated_batch_id = batch_id
    db.flush()
    transitions = {
        after.opportunity_id
        for before, after in zip(prior, settled.opportunities, strict=True)
        if before.lifecycle_status != after.lifecycle_status
    }
    transitions.update(
        p.opportunity_id
        for p in advanced
        if p.current_stop_price != previous_positions[p.position_id].current_stop_price
        or p.status != previous_positions[p.position_id].status
    )
    return settled, advanced, rows, transitions


def monitor_intraday_candidates_on_bar_close(
    db: Session,
    *,
    asset: str = "XAUUSD",
    as_of: datetime,
    bar_reader=read_spot_bars,
    major_events=None,
):
    """Advance the ledger, or review fresh structure when the current plan is idle."""
    from apps.event_sla.sla_orchestrator import official_intraday_events, read_intraday_major_events
    from apps.worker.pipelines.intraday_plan_pipeline import review_idle_intraday_plan

    cutoff = utc(as_of)
    day = resolve_strategy_day(cutoff)
    lock_strategy_day(db, asset, day)
    latest = get_latest_intraday_plan_batch(db, asset, day)
    if latest is None or db_utc(latest.as_of) > cutoff:
        return {"opportunities": {}, "positions": {}}
    pending = db.scalar(
        select(IntradayOpportunity.opportunity_id)
        .where(
            IntradayOpportunity.asset == asset,
            IntradayOpportunity.strategy_day == day,
            IntradayOpportunity.lifecycle_status.in_(PENDING),
        )
        .limit(1)
    )
    if not pending:
        open_positions = get_open_intraday_positions(db, asset)
        if not open_positions:
            review = review_idle_intraday_plan(db, latest, cutoff, bar_reader, major_events)
            if review is not None:
                return {
                    "review_batch_id": review.batch_id,
                    "opportunities": {b["opportunity_id"]: b["lifecycle_status"] for b in review.decision_card_json["playbooks"]},
                    "positions": {},
                }
        if not any(pos.strategy_day == day for pos in open_positions):
            return {"opportunities": {}, "positions": {}}
    frames = ("4h", "1h", "15m", "5m", "1d")
    bars = visible_bars(bar_reader(db, asset, cutoff, frames), cutoff, frames)
    day_bars = [b for b in bars["5m"] if resolve_strategy_day(b["open_at"]) == day]
    day_high = max((b["high"] for b in day_bars), default=None)
    day_low = min((b["low"] for b in day_bars), default=None)
    daily_atr = atr14_from_closed_bars(closed_bars(bars["1d"], cutoff, PERIODS["1d"]))
    extended, _ = evaluate_intraday_range_extension(day_high, day_low, daily_atr)
    events = (
        read_intraday_major_events(db, cutoff)
        if major_events is None
        else official_intraday_events(major_events, cutoff)
    )
    window = evaluate_event_window(cutoff, events)
    h1 = analyze_h1_structure(bars["1h"], bars["15m"], cutoff)
    h4 = analyze_h4_structure(bars["4h"], cutoff)
    decision = frozen_direction(latest)
    settled, positions, rows, transitions = advance_ledger(
        db,
        asset=asset,
        day=day,
        batch_id=latest.batch_id,
        bars=bars,
        window=window,
        h1=h1,
        decision=decision,
        h4=h4,
        intraday_range_extended=extended,
    )
    if transitions:
        frozen = db.scalars(
            select(IntradayVisibilitySnapshot).where(
                IntradayVisibilitySnapshot.batch_id == latest.batch_id,
                IntradayVisibilitySnapshot.visibility_kind == "BATCH",
            )
        ).one()
        bar_hashes = {frame: fingerprint(series) for frame, series in bars.items()}
        for key in sorted(transitions):
            evidence = {**bar_hashes, "ledger": rows[key].invalidation_rule_json}
            record_intraday_visibility_snapshot(
                db,
                asset=asset,
                strategy_day=day,
                batch_id=latest.batch_id,
                opportunity_id=key,
                as_of=cutoff,
                visibility_kind="BAR_CLOSE",
                snapshot_key=fingerprint([key, cutoff]),
                macro_visibility_json=frozen.macro_visibility_json,
                cme_visibility_json=frozen.cme_visibility_json,
                market_bars_hash_json=evidence,
                input_manifest_hash=fingerprint([frozen.input_manifest_hash, evidence]),
            )
    return {
        "opportunities": {s.opportunity_id: s.lifecycle_status for s in settled.opportunities},
        "positions": {p.position_id: p.status for p in positions},
    }
