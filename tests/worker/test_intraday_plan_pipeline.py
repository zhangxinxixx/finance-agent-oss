from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D, localcontext
from zoneinfo import ZoneInfo

import pytest
from dagster import DefaultScheduleStatus, Definitions, build_schedule_context
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from apps.analysis.strategy.intraday_v1.clock_and_day import resolve_slot_schedule_utc
from apps.analysis.strategy.intraday_v1.models import S1_WICK_BODY_RULE
from apps.event_sla.sla_orchestrator import dispatch_intraday_event_batches
from apps.worker.pipelines import intraday_plan_pipeline as pipeline
from apps.worker.pipelines.intraday_candidate_monitor import monitor_intraday_candidates_on_bar_close, read_spot_bars
from database.models.warehouse import WarehouseBase
from database.models.intraday_plan import (
    IntradayOpportunity,
    IntradayPlanBase,
    IntradayPlanBatch,
    IntradaySimulatedPosition,
    IntradayVisibilitySnapshot,
)

DAY = date(2026, 12, 7)
SLOTS = resolve_slot_schedule_utc(DAY)
M = timedelta(minutes=1)
T = datetime(2026, 12, 7, 13, 30, tzinfo=UTC)
CPI = dict(
    event_id="us-cpi",
    title="Consumer Price Index (CPI)",
    event_time=T,
    available_at=T - timedelta(days=1),
    source_key="bls_calendar",
    verification_status="official_confirmed",
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    IntradayPlanBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def bar(end, opening, high, low, close):
    return dict(close_at=end, open=opening, high=high, low=low, close=close)


def market_fixture(at):
    hourly = [
        (3508, 3500, 3504),
        (3506, 3498, 3502),
        (3504, 3490, 3499),
        (3510, 3499, 3508),
        (3516, 3505, 3513),
        (3520, 3510, 3516),
        (3517, 3509, 3511),
        (3514, 3505, 3508),
        (3510, 3500, 3506),
        (3513, 3505, 3511),
        (3518, 3509, 3515),
        (3524, 3512, 3522),
    ]
    h_end = SLOTS["ASIA_OPEN"].replace(minute=0)
    history = [bar(h_end + (i - 11) * 60 * M, close, high, low, close) for i, (high, low, close) in enumerate(hourly)]
    for i in range(1, 20):
        history.append(bar(h_end + i * 60 * M, 3522, 3524, 3510, 3522))
    setup = [
        (3495, 3497, 3493, 3496),
        (3495, 3496, 3492, 3494),
        (3494, 3495, D("3490.5"), 3493),
        (3494, 3498, 3493, 3496),
        (3497, 3500, 3495, 3499),
        (3499, 3508, 3498, 3504),
    ]
    return {
        "1h": history,
        "4h": [bar(h_end + (i - 20) * 240 * M, 3500, 3510, 3490, 3500) for i in range(21)],
        "1d": [bar(h_end - timedelta(days=i), 3500, 3520, 3490, 3502) for i in range(1, 22)],
        "15m": [bar(at - i * 15 * M, 3496, 3499, 3494, 3496) for i in range(6, 23)]
        + [bar(at + (i - 5) * 15 * M, *values) for i, values in enumerate(setup)],
        "5m": [bar(at, 3500, 3508, 3498, 3504)],
    }


def level(name, price, role, at):
    return dict(
        level_id=name,
        zone_low=price,
        zone_high=price,
        initial_role=role,
        reference_price=3500,
        published_at=at - 24 * 60 * M,
    )


def bulletin(edition, at):
    return {
        "edition": edition,
        "published_at": at,
        "bulletin_trade_date": "2026-12-04",
        "status": "available",
        "key_levels": [{"role": "call_wall", "strike": 3565 if edition == "FINAL" else 3560}],
        "price_context": {"report_p0": 3520, "report_p0_timestamp": SLOTS["ASIA_OPEN"]},
    }


def readers(market, levels):
    def daily(db, asset, cutoff):
        assert cutoff == SLOTS["ASIA_OPEN"]
        return {
            "macro_bias": "BULLISH",
            "status": "available",
            "dominant_driver": "daily baseline",
            "revision_triggers": ["macro/H1 disagreement"],
            "real_yield_daily": {"symbol": "DFII10", "value": 1.8, "available_at": cutoff - 60 * M},
        }

    def options(db, cutoff):
        pre = bulletin("PRELIMINARY", SLOTS["EUROPE_PRE"])
        if cutoff >= SLOTS["NY_MORNING_REVIEW"]:
            return bulletin("FINAL", SLOTS["NY_MORNING_REVIEW"]), pre
        return (pre if cutoff >= SLOTS["EUROPE_PRE"] else None), None

    return dict(
        bar_reader=lambda db, asset, at, frames: {f: market[f] for f in frames},
        daily_macro_reader=daily,
        options_reader=options,
        level_reader=lambda bars, at: levels,
    )


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def batch(db, slot, dependencies, events=()):
    return pipeline.run_intraday_plan_batch(db, slot_code=slot, as_of=SLOTS[slot], major_events=events, **dependencies)


def monitor(db, at, deps, events=()):
    return monitor_intraday_candidates_on_bar_close(db, as_of=at, bar_reader=deps["bar_reader"], major_events=events)


def test_four_slots_freeze_editions_settle_and_carry_original_r(db):
    asia, europe, ny, review = (SLOTS[k] for k in ("ASIA_OPEN", "EUROPE_PRE", "NY_PRE", "NY_MORNING_REVIEW"))
    market = market_fixture(asia)
    market["5m"] += [
        bar(asia + 5 * M, 3502, 3503, 3500, 3501),
        bar(asia + 10 * M, 3501, 3505, 3501, 3504),
        bar(europe, 3507, 3510, 3506, 3509),
        bar(ny - 10 * M, 3510, 3520, 3509, 3518),
        bar(ny - 5 * M, 3518, 3529, 3517, 3528),
        bar(ny, 3528, 3532, 3527, 3530),
        bar(review - 5 * M, 3529, 3532, 3528, 3530),
        bar(review, 3530, 3534, 3529, 3533),
        bar(review + 5 * M, 3534, 3562, 3531, 3560),
    ]
    deps = readers(
        market,
        [
            level("break", 3500, "resistance", asia),
            level("tp1", 3530, "target", asia),
            level("tp2", 3560, "target", asia),
        ],
    )
    first = batch(db, "ASIA_OPEN", deps)
    assert first.decision_card_json["playbooks"][0]["lifecycle_status"] == "ARMED_WAITING_5M"
    pa = deepcopy(first.decision_card_json["pa_analysis"])
    assert pa["origin"] == "frozen" and pa["batch_id"] == first.batch_id
    assert datetime.fromisoformat(pa["as_of"]) == asia
    frames = {row["timeframe"]: row for row in pa["timeframes"]}
    assert frames["15m"]["confirmations"][0]["state"] == "confirmed"
    assert frames["5m"]["confirmations"][0]["state"] == "waiting"
    assert all(datetime.fromisoformat(c["close_at"]) <= asia for row in frames.values() for c in row["candles"])
    assert frames["5m"]["candles"][-1]["close"] == 3504
    db.commit()
    eu = batch(db, "EUROPE_PRE", deps)
    assert eu.cme_edition == "PRELIMINARY" and eu.cme_sync_basis == D(16)
    assert eu.previous_settlement_json["opportunities"][0]["lifecycle_status"] == "TRIGGERED"
    us = batch(db, "NY_PRE", deps)
    pos = us.decision_card_json["active_position"]
    assert pos["status"] == "TRAILING_AFTER_TP1" and D(pos["remaining_weight"]) == D("0.5")
    end = batch(db, "NY_MORNING_REVIEW", deps)
    db.commit()
    assert end.strategy_day == DAY and review.astimezone(ZoneInfo("Asia/Shanghai")).day == 8
    assert end.sequence_no == 4 and end.cme_edition == "FINAL"
    assert end.option_map_json["edition_revision_diff"]["material_change"]
    assert end.decision_card_json["action_now"]["state"] == "POSITION_MANAGEMENT"
    assert (
        end.decision_card_json["active_position"]["initial_r_usd"]
        == eu.decision_card_json["active_position"]["initial_r_usd"]
    )
    with localcontext(prec=50):
        assert D(pos["initial_r_usd"]) == D(pos["entry_price"]) - D(pos["initial_stop_price"])
    assert count(db, IntradaySimulatedPosition) == count(db, IntradayOpportunity) == 1
    assert monitor(db, review + 5 * M, deps)["positions"][pos["position_id"]] == "CLOSED_AT_TP2"
    assert batch(db, "ASIA_OPEN", deps).id == first.id
    assert first.decision_card_json["pa_analysis"] == pa
    assert batch(db, "EUROPE_PRE", deps).cme_edition == "PRELIMINARY"
    assert count(db, IntradayPlanBatch) == 4
    assert count(db, IntradayVisibilitySnapshot) == 5
    assert db.scalars(select(IntradaySimulatedPosition)).one().remaining_weight == 0


@pytest.mark.parametrize(("price", "expected"), [(3504, "TRIGGERED"), (3511, "PATTERN_CONFIRMED_PRICE_MISSED")])
def test_cpi_warning_post_eval_and_causal_5m_price(db, price, expected):
    warning, post = T - 30 * M, T + 15 * M
    market = market_fixture(post)
    market["5m"] += [
        bar(warning, 3497, 3500, 3494, 3499),
        bar(post + 5 * M, 3502, 3503, 3500, 3501),
        bar(post + 10 * M, 3501, max(price, 3505), 3501, price),
    ]
    deps = readers(market, [level("tp1", 3530, "target", post)])
    deps["reaction_reader"] = lambda db, b, at: {
        symbol: dict(open=start, close=end, open_at=T, close_at=post, available_at=post)
        for symbol, start, end in [("DXY", 103, 102), ("US02Y", 4.3, 4.2), ("US10Y", 4.4, 4.3), ("DFII10", 2, 5)]
    }
    batch(db, "ASIA_OPEN", deps, [CPI])

    def dispatch(at):
        return dispatch_intraday_event_batches(db, as_of=at, major_events=[CPI], **deps)

    assert dispatch(warning - M)["status"] == "not_due"
    pre = dispatch(warning)
    assert dispatch(warning + 5 * M)["batch_id"] == pre["batch_id"]
    card = (
        db.scalars(select(IntradayPlanBatch).where(IntradayPlanBatch.batch_id == pre["batch_id"]))
        .one()
        .decision_card_json
    )
    assert card["action_now"]["state"] == "EVENT_PAUSE_WINDOW" and card["playbooks"] == []
    assert D(card["what_changed"]["event"]["pre_event_high"]) == 3500
    assert D(card["what_changed"]["event"]["pre_event_low"]) == 3494
    assert dispatch(post - M)["slot_code"] == "EVENT_PRE_WARNING"
    first = market["15m"].pop()
    assert dispatch(post)["status"] == "awaiting_event_bar"
    market["15m"].append(first)
    evaluated = dispatch(post)
    assert evaluated["slot_code"] == "EVENT_POST_EVAL"
    assert dispatch(post + 5 * M)["batch_id"] == evaluated["batch_id"]
    snapshot = db.scalars(
        select(IntradayVisibilitySnapshot).where(IntradayVisibilitySnapshot.batch_id == evaluated["batch_id"])
    ).one()
    macro = snapshot.macro_visibility_json
    assert macro["real_yield_daily"]["symbol"] == "DFII10"
    assert set(macro["nominal_yield_intraday"]) == {"US02Y", "US10Y"}
    assert macro["macro_bias"] == "BULLISH" and macro["mode"] == "event_reassessment"
    setup = db.scalars(select(IntradayOpportunity)).one()
    assert setup.confirm_15m_closed_at.replace(tzinfo=UTC) == post
    # T04 records the first retest and requires a subsequent breakout close.
    assert monitor(db, post + 5 * M, deps, [CPI])["opportunities"][setup.opportunity_id] == "ARMED_WAITING_5M"
    assert setup.invalidation_rule_json["setup"]["micro"]["phase"] == "READY"
    assert monitor(db, post + 10 * M, deps, [CPI])["opportunities"][setup.opportunity_id] == expected
    assert setup.trigger_5m_closed_at.replace(tzinfo=UTC) == post + 10 * M
    assert count(db, IntradaySimulatedPosition) == int(expected == "TRIGGERED")
    assert count(db, IntradayPlanBatch) == 3
    trigger = db.scalars(
        select(IntradayVisibilitySnapshot).where(IntradayVisibilitySnapshot.visibility_kind == "BAR_CLOSE")
    ).one()
    assert trigger.market_bars_hash_json["ledger"]["setup"]["lifecycle_status"] == expected


@pytest.mark.parametrize(
    ("opening", "high", "low", "close", "expected"),
    [(3501, 3531, 3500, 3529, "MISSED_TARGET_REACHED_EARLY"), (3501, 3502, 3488, 3490, "INVALIDATED_STOP_ZONE")],
)
def test_pending_stop_and_target_before_entry(db, opening, high, low, close, expected):
    at = SLOTS["ASIA_OPEN"]
    market = market_fixture(at)
    market["5m"].append(bar(at + 5 * M, opening, high, low, close))
    deps = readers(market, [level("break", 3500, "resistance", at), level("tp", 3530, "target", at)])
    batch(db, "ASIA_OPEN", deps)
    assert list(monitor(db, at + 5 * M, deps)["opportunities"].values()) == [expected]
    assert count(db, IntradaySimulatedPosition) == 0


def test_rollback_all_writes_on_snapshot_failure(db, monkeypatch):
    at = SLOTS["ASIA_OPEN"]
    deps = readers(market_fixture(at), [level("break", 3500, "resistance", at), level("tp", 3530, "target", at)])

    def fail(*args, **kwargs):
        raise RuntimeError("snapshot failed")

    monkeypatch.setattr(pipeline, "record_intraday_visibility_snapshot", fail)
    with pytest.raises(RuntimeError, match="snapshot failed"), db.begin():
        batch(db, "ASIA_OPEN", deps)
    for model in (IntradayOpportunity, IntradayPlanBatch, IntradayVisibilitySnapshot, IntradaySimulatedPosition):
        assert count(db, model) == 0


def test_bar_reader_rejects_other_sources_future_closes_and_later_ingestion(db):
    from tests.data_layer.test_warehouse_read import _candle_fact

    WarehouseBase.metadata.create_all(db.get_bind())
    at = SLOTS["ASIA_OPEN"]
    src = "twelvedata_xauusd_5m"
    for idx, (start, source, known, value) in enumerate(
        [
            (at - 5 * M, src, at, 3500),
            (at - 5 * M, src, at + M, 3501),
            (at - 10 * M, src, at + M, 3502),
            (at - 15 * M, "other", at, 3503),
            (at, src, at, 3504),
        ],
        1,
    ):
        _candle_fact(db, fact_id=idx, source=source, opened=start, available_at=known, close=value, version=str(idx))
    db.commit()
    bars = read_spot_bars(db, "XAUUSD", at, ["5m"])["5m"]
    assert [(r["close_at"], r["close"]) for r in bars] == [(at, 3500)]


@pytest.mark.parametrize(("day", "hours"), [(DAY, ("14:25", "00:25")), (date(2026, 7, 6), ("13:25", "23:25"))])
def test_dagster_schedules_use_scheduled_ticks_and_dst(day, hours, monkeypatch, db):
    from dagster_finance.definitions import defs
    from dagster_finance.schedules import intraday_plan_schedule as schedules

    Definitions.validate_loadable(defs)
    repository = defs.get_repository_def()
    assert repository.has_job("intraday_plan_batch_job") and repository.has_job("intraday_candidate_monitor_job")
    times = resolve_slot_schedule_utc(day)
    monkeypatch.setattr(schedules, "read_intraday_major_events", lambda db, at: [])
    for slot, at in times.items():
        sch = repository.get_schedule_def(f"intraday_{slot.lower()}_schedule")
        assert sch.default_status == DefaultScheduleStatus.STOPPED
        timezone = "America/Chicago" if slot in {"EUROPE_PRE", "NY_MORNING_REVIEW"} else "Asia/Shanghai"
        assert sch.execution_timezone == timezone
        with build_schedule_context(scheduled_execution_time=at, resources={"db_session": db}) as context:
            config = sch.evaluate_tick(context).run_requests[0].run_config["ops"]["intraday_plan_batch_op"]["config"]
        assert config["as_of"] == at.isoformat() and config["slot_code"] == slot
    assert (
        tuple(
            times[k].astimezone(ZoneInfo("Asia/Shanghai")).strftime("%H:%M")
            for k in ("EUROPE_PRE", "NY_MORNING_REVIEW")
        )
        == hours
    )
    at = times["NY_PRE"]
    monkeypatch.setattr(
        schedules,
        "read_intraday_major_events",
        lambda db, at: [{**CPI, "event_time": at + 15 * M, "available_at": at - 60 * M}],
    )
    with build_schedule_context(scheduled_execution_time=at, resources={"db_session": db}) as context:
        assert "pre-warning" in schedules.intraday_ny_pre_schedule.evaluate_tick(context).skip_message


@pytest.mark.parametrize(
    "changes",
    [
        {"event_time": None},
        {"source_key": "news_rumor"},
        {"country": "GB"},
        {"available_at": T},
        {"title": "Oil inventories"},
        {"event_status": "cancelled"},
    ],
)
def test_dispatch_only_known_official_timed_us_major_events(db, changes):
    assert dispatch_intraday_event_batches(db, as_of=T - 30 * M, major_events=[{**CPI, **changes}]) == {
        "status": "not_due"
    }


@pytest.mark.parametrize("reason", ["CANCELLED_H1_BROKEN", "EXPIRED_QUIET_HOURS"])
def test_broken_hourly_guard_and_quiet_expiry(db, reason):
    at = SLOTS["ASIA_OPEN"]
    market = market_fixture(at)
    deps = readers(market, [level("break", 3500, "resistance", at), level("tp", 3530, "target", at)])
    batch(db, "ASIA_OPEN", deps)
    if reason == "CANCELLED_H1_BROKEN":
        cutoff = at.replace(hour=1, minute=0)
        market["1h"] = [b for b in market["1h"] if b["close_at"] != cutoff]
        market["1h"].append(bar(cutoff, 3504, 3505, 3493, 3498))
    else:
        cutoff = at.replace(hour=18, minute=0)
    assert list(monitor(db, cutoff, deps)["opportunities"].values()) == [reason]


def test_stop_then_later_batch_does_not_reopen_simulated_position(db):
    at = SLOTS["ASIA_OPEN"]
    market = market_fixture(at)
    market["5m"] += [
        bar(at + 5 * M, 3502, 3503, 3500, 3501),
        bar(at + 10 * M, 3501, 3505, 3501, 3504),
        bar(at + 15 * M, 3504, 3504, 3480, 3490),
    ]
    deps = readers(market, [level("break", 3500, "resistance", at), level("tp", 3530, "target", at)])
    batch(db, "ASIA_OPEN", deps)
    monitor(db, at + 10 * M, deps)
    monitor(db, at + 15 * M, deps)
    pos = db.scalars(select(IntradaySimulatedPosition)).one()
    assert pos.status == "STOPPED_OUT" and pos.realized_r == -1
    frozen = batch(db, "EUROPE_PRE", deps)
    assert frozen.decision_card_json["active_position"] is None and count(db, IntradaySimulatedPosition) == 1
    assert frozen.previous_settlement_json["positions"][0]["status"] == "STOPPED_OUT"


def test_delayed_bar_not_skipped_by_first_sensor_tick(db):
    at = SLOTS["ASIA_OPEN"]
    market = market_fixture(at)
    market["5m"] += [
        {**bar(at + 5 * M, 3502, 3503, 3500, 3501), "available_at": at + 7 * M},
        bar(at + 10 * M, 3501, 3505, 3501, 3504),
    ]
    deps = readers(market, [level("break", 3500, "resistance", at), level("tp", 3530, "target", at)])
    batch(db, "ASIA_OPEN", deps)
    monitor(db, at + 6 * M, deps)
    monitor(db, at + 7 * M, deps)
    assert list(monitor(db, at + 10 * M, deps)["opportunities"].values()) == ["TRIGGERED"]


@pytest.mark.parametrize(
    ("trigger_price", "outcome"),
    [(D("3501.80"), "TRIGGERED"), (D("3502.01"), "PATTERN_CONFIRMED_PRICE_MISSED")],
)
def test_idle_monitor_freezes_newly_confirmed_hourly_level_once(db, trigger_price, outcome):
    asia = SLOTS["ASIA_OPEN"]
    market = market_fixture(asia)
    # The low on the 01:00 UTC close needs the next two closed 1h bars.
    pivot_at = asia + 30 * M
    pivot = next(b for b in market["1h"] if b["close_at"] == pivot_at)
    pivot["low"] = 3501
    confirmed_at = pivot_at + 120 * M
    for minutes in range(5, 151, 5):
        candle = bar(asia + minutes * M, 3506, 3508, 3505, 3507)
        market["5m"].append(candle)
        if minutes % 15 == 0:
            market["15m"].append(candle)
    deps = readers(market, [])
    original = batch(db, "ASIA_OPEN", deps)
    original_hash = original.input_manifest_hash
    assert original.decision_card_json["playbooks"] == []
    monitor(db, confirmed_at - 15 * M, deps)
    assert count(db, IntradayPlanBatch) == 1

    at = confirmed_at + M
    result = monitor(db, at, deps)
    db.commit()
    review = db.scalars(select(IntradayPlanBatch).where(IntradayPlanBatch.sequence_no == 2)).one()
    frozen_books = deepcopy(review.decision_card_json["playbooks"])
    changes = review.decision_card_json["what_changed"]
    assert review.slot_code == original.slot_code and changes["review_of_batch_id"] == original.batch_id
    assert "1h 新确认支撑 3501.00" in changes["new_evidence"]
    new_level = next(x for x in review.option_map_json["level_interactions"]["active_levels"]
                     if x["level_id"] == f"1h-low-{pivot_at.isoformat()}")
    assert datetime.fromisoformat(new_level["published_at"]) == confirmed_at
    assert datetime.fromisoformat(new_level["s1_candle_close_at"]) == pivot_at
    assert D(new_level["s1_body_edge"]) == 3522
    assert new_level["zone_low"] == new_level["zone_high"]
    assert review.decision_card_json["current_judgment"]["s1_new_entry_rule"] == S1_WICK_BODY_RULE
    new_order = next(b for b in review.decision_card_json["playbooks"] if b["anchor_zone_id"] == new_level["level_id"])
    numbers = new_order["execution_numbers"]
    assert (D(numbers["entry_zone_low"]), D(numbers["entry_zone_high"])) == (D("3501"), D("3502"))
    assert D(numbers["worst_acceptable_price"]) == D(numbers["entry_zone_high"])
    assert D(numbers["planned_rr_at_worst"]) == D("1.5")
    assert result["opportunities"][new_order["opportunity_id"]] == "WAITING_15M"
    assert result["positions"] == {}
    assert original.input_manifest_hash == original_hash and original.decision_card_json["playbooks"] == []

    monitor(db, at, deps)
    monitor(db, at + M, deps)
    assert count(db, IntradayPlanBatch) == count(db, IntradayVisibilitySnapshot) == 2
    assert count(db, IntradaySimulatedPosition) == 0

    # A later 15m candle retests the original point. A subsequent 5m close
    # breaks the micro high. Even after the stop tightens the entry cap is 3502.
    path = [
        (3507, 3507, 3504, 3505), (3505, 3506, 3503, 3504), (3504, 3505, 3502, 3503),
        ("3501.20", "3501.60", 3501, "3501.30"), ("3501.30", "3501.50", "3501.10", "3501.20"),
        ("3501.20", "3501.90", "3501.10", "3501.65"), ("3501.65", "3501.70", "3501.10", "3501.20"),
        ("3501.20", "3502.10", "3501.10", trigger_price),
    ]
    for i, ohlc in enumerate(path, 1):
        market["5m"].append(bar(confirmed_at + i * 5 * M, *ohlc))
    market["15m"].extend([
        bar(confirmed_at + 15 * M, 3507, 3507, 3502, 3503),
        bar(confirmed_at + 30 * M, "3501.20", "3501.90", 3501, "3501.65"),
    ])
    key = new_order["opportunity_id"]
    assert monitor(db, confirmed_at + 30 * M, deps)["opportunities"][key] == "ARMED_WAITING_5M"
    end = confirmed_at + 40 * M
    assert monitor(db, end, deps)["opportunities"][key] == outcome
    monitor(db, end, deps)
    db.commit()
    row = db.scalars(select(IntradayOpportunity).where(IntradayOpportunity.opportunity_id == key)).one()
    assert row.entry_zone_high == row.worst_acceptable_price == D("3502")
    assert row.created_batch_id == review.batch_id
    positions = list(db.scalars(select(IntradaySimulatedPosition)))
    if outcome == "TRIGGERED":
        assert len(positions) == 1 and positions[0].entry_price == trigger_price
    else:
        assert positions == []
    assert review.decision_card_json["playbooks"] == frozen_books


def test_idle_monitor_recovers_stale_slot_only_on_fresh_evidence(db):
    asia = SLOTS["ASIA_OPEN"]
    market = market_fixture(asia)
    market["5m"] = []
    spent_id = "event-prior-resistance"
    deps = readers(market, [level(spent_id, 3506, "resistance", asia)])
    original = batch(db, "ASIA_OPEN", deps)
    original_seal = db.scalars(select(IntradayVisibilitySnapshot)).one()
    assert original_seal.market_bars_hash_json["5m"]["count"] == 0
    assert original.option_map_json["level_interactions"]["traversed_levels"][0]["level_id"] == spent_id
    now = asia + 15 * M
    # The new tape alone cannot reproduce the earlier crossing above 3506.
    market["15m"] = [bar(now, 3504, 3505, 3503, 3504)]
    market["5m"].append({**bar(now, 3504, 3505, 3503, 3504), "available_at": now + M})
    monitor(db, now, deps)
    assert count(db, IntradayPlanBatch) == 1
    monitor(db, now + M, deps)
    monitor(db, now + 2 * M, deps)
    review = db.scalars(select(IntradayPlanBatch).where(IntradayPlanBatch.sequence_no == 2)).one()
    assert review.decision_card_json["what_changed"]["new_evidence"] == [
        "5m、15m 和 1h 行情已恢复，按当前已收盘 K 线重新评估。"
    ]
    seal = db.scalars(select(IntradayVisibilitySnapshot).where(IntradayVisibilitySnapshot.batch_id == review.batch_id)).one()
    assert seal.batch_id != original.batch_id and seal.market_bars_hash_json["5m"]["count"] == 1
    assert seal.macro_visibility_json == original_seal.macro_visibility_json
    assert seal.cme_visibility_json == original_seal.cme_visibility_json
    levels = review.option_map_json["level_interactions"]
    assert spent_id in {r["level_id"] for r in levels["traversed_levels"]}
    assert spent_id not in {r["level_id"] for r in levels["active_levels"]}
    assert count(db, IntradayPlanBatch) == 2


def test_idle_monitor_preserves_official_event_and_next_slot_boundaries(db):
    asia = SLOTS["ASIA_OPEN"]
    release = asia + 45 * M
    event = {**CPI, "event_time": release, "available_at": asia - M}
    market = market_fixture(asia)
    market["5m"] = []
    deps = readers(market, [])
    batch(db, "ASIA_OPEN", deps, [event])
    for at in (release - 15 * M, release + 15 * M, SLOTS["EUROPE_PRE"]):
        market["15m"].append(bar(at, 3504, 3508, 3503, 3507))
        market["5m"].append(bar(at, 3506, 3508, 3505, 3507))
        # Even a later calendar read without the release cannot erase the frozen pause.
        assert monitor(db, at + M, deps) == {"opportunities": {}, "positions": {}}
    assert count(db, IntradayPlanBatch) == 1
    assert count(db, IntradayOpportunity) == 0


@pytest.mark.parametrize(("frame", "kind"), [("1h", "low"), ("4h", "high")])
def test_s1_body_edge_comes_from_the_visible_pivot_candle(frame, kind):
    period = pipeline.PERIODS[frame]
    end = SLOTS["EUROPE_PRE"]
    pivot_at = end - 2 * period
    series = [bar(end - n * period, 3504, 3510, 3500, 3506) for n in (4, 3, 2, 1, 0)]
    # The pivot is a down candle. The adjacent confirmation bars have different bodies.
    series[2] = bar(pivot_at, 3508, 3518 if kind == "high" else 3509, 3491 if kind == "low" else 3501, 3502)
    visible_at = end + M
    series[-1]["available_at"] = visible_at
    # A later revision of the same origin bar must not alter this cutoff.
    series.append({**series[2], "open": 3505, "close": 3504, "available_at": visible_at + M})
    tape = {"1h": [], "4h": [], "1d": [], frame: series}
    source_id = f"{frame}-{kind}-{pivot_at.isoformat()}"
    def levels(at):
        visible = pipeline.visible_bars(tape, at, tape)
        return {row["level_id"]: row for row in pipeline.spot_levels(visible, at)}
    assert source_id not in levels(visible_at - timedelta(microseconds=1))
    source = levels(visible_at)[source_id]
    assert source["s1_candle_close_at"] == pivot_at and source["published_at"] == visible_at
    assert source["s1_body_edge"] == (D(3502) if kind == "low" else D(3508))
    assert source["zone_high"] == source["zone_low"] == (D(3491) if kind == "low" else D(3518))
    assert levels(visible_at + M)[source_id]["s1_body_edge"] == (D(3504) if kind == "low" else D(3505))


def test_daily_s1_edges_use_the_latest_closed_and_available_daily_candle():
    at = SLOTS["ASIA_OPEN"]
    tape = {"1h": [], "4h": [], "1d": [
        bar(at - timedelta(days=1), 3512, 3520, 3495, 3501),
        {**bar(at, 3502, 3545, 3485, 3517), "available_at": at + M},
    ]}
    visible = pipeline.visible_bars(tape, at, tape)
    support, resistance = pipeline.spot_levels(visible, at)
    assert (support["zone_low"], support["s1_body_edge"]) == (D(3495), D(3501))
    assert (resistance["s1_body_edge"], resistance["zone_high"]) == (D(3512), D(3520))
    assert support["s1_candle_close_at"] == resistance["s1_candle_close_at"] == at - timedelta(days=1)


def test_real_calendar_archive_supplies_clock_only_for_timed_ics(tmp_path):
    import json
    from apps.event_sla.sla_orchestrator import _with_release_clock, official_intraday_events

    archive = tmp_path / "release.json"
    archive.write_text(
        json.dumps(
            {
                "source_key": "bls_calendar",
                "ics": "BEGIN:VEVENT\nSUMMARY:Consumer Price Index\nDTSTART;TZID=America/New_York:20261207T083000\nEND:VEVENT\n"
                "BEGIN:VEVENT\nSUMMARY:Employment Situation\nDTSTART;VALUE=DATE:20261207\nEND:VEVENT",
            }
        )
    )
    row = {
        **CPI,
        "title": "Consumer Price Index",
        "start_date": "2026-12-07",
        "event_time": None,
        "time_precision": "day",
        "event_status": "scheduled",
        "time_status": "unavailable",
        "source_refs": [{"source_key": "bls_calendar", "raw_path": "release.json"}],
    }
    timed = _with_release_clock(row, tmp_path, {})
    assert official_intraday_events([timed], T - 30 * M)[0]["event_time"] == T
    assert _with_release_clock({**row, "title": "Employment Situation"}, tmp_path, {})["event_time"] is None


def test_bea_archive_file_timestamp_is_not_a_release_or_a_reason_to_skip_the_batch(tmp_path):
    import json
    from apps.event_sla.sla_orchestrator import _with_release_clock

    archive = tmp_path / "schedule.json"
    archive.write_text(json.dumps({
        "source_key": "bea_calendar",
        "payload": {
            "file_last_updated": "2026-12-10T11:53:17.821027",
            "Gross Domestic Product": {"release_dates": ["2026-12-10T13:30:00+00:00"]},
            "Personal Income and Outlays": {"release_dates": ["2026-12-10"]},
        },
    }))
    row = {"event_status": "scheduled", "start_date": "2026-12-10", "event_time": None,
           "source_refs": [{"source_key": "bea_calendar", "raw_path": archive.name}]}
    cache = {}
    timed = _with_release_clock({**row, "title": "Gross Domestic Product"}, tmp_path, cache)
    assert timed["event_time"].isoformat() == "2026-12-10T13:30:00+00:00"
    for title in ("Personal Income and Outlays", "file_last_updated"):
        assert _with_release_clock({**row, "title": title}, tmp_path, cache)["event_time"] is None


def test_jobs_execute_with_default_readers_on_isolated_db(tmp_path):
    from dagster_finance.definitions import defs
    from dagster_finance.resources.db import DbSessionResource
    from database.models.calendar_results import CalendarResultBase
    from tests.helpers.warehouse import create_collection_schema

    url = f"sqlite:///{tmp_path / 'intraday.sqlite'}"
    engine = create_engine(url)
    create_collection_schema(engine)
    CalendarResultBase.metadata.create_all(engine)
    IntradayPlanBase.metadata.create_all(engine)
    for name, op_name, config in [
        (
            "intraday_plan_batch_job",
            "intraday_plan_batch_op",
            {"as_of": SLOTS["ASIA_OPEN"].isoformat(), "slot_code": "ASIA_OPEN"},
        ),
        ("intraday_candidate_monitor_job", "intraday_candidate_monitor_op", {"as_of": SLOTS["NY_PRE"].isoformat()}),
    ]:
        run = (
            defs.get_repository_def()
            .get_job(name)
            .execute_in_process(
                resources={"db_session": DbSessionResource(database_url=url)},
                run_config={"ops": {op_name: {"config": config}}},
            )
        )
        assert run.success
    with Session(engine) as check:
        assert count(check, IntradayPlanBatch) == count(check, IntradayVisibilitySnapshot) == 1
        frozen = check.scalars(select(IntradayPlanBatch)).one()
        assert frozen.allowed_direction == "NONE" and frozen.decision_card_json["playbooks"] == []
    engine.dispose()


def test_half_position_trails_a_confirmed_15m_swing_then_exits(db):
    at = SLOTS["ASIA_OPEN"]
    market = market_fixture(at)
    market["5m"] += [
        bar(at + 5 * M, 3502, 3503, 3500, 3501),
        bar(at + 10 * M, 3501, 3505, 3501, 3504),
        bar(at + 15 * M, 3510, 3532, 3505, 3531),
    ]
    deps = readers(
        market,
        [level("break", 3500, "resistance", at), level("tp", 3530, "target", at), level("tp2", 3560, "target", at)],
    )
    batch(db, "ASIA_OPEN", deps)
    monitor(db, at + 10 * M, deps)
    monitor(db, at + 15 * M, deps)
    pos = db.scalars(select(IntradaySimulatedPosition)).one()
    initial_stop = pos.initial_stop_price
    assert pos.remaining_weight == D("0.50")
    for i, low in enumerate((3524, 3522, 3520, 3523, 3524), 2):
        stamp = at + i * 15 * M
        market["15m"].append(bar(stamp, 3526, 3530, low, 3526))
        monitor(db, stamp, deps)
    assert pos.current_stop_price == D("3519.50") and pos.initial_stop_price == initial_stop
    market["5m"].append(bar(stamp + 5 * M, 3525, 3527, 3519, 3521))
    monitor(db, stamp + 5 * M, deps)
    assert pos.remaining_weight == 0 and pos.status == "CLOSED_BY_TRAIL"
    realized = pos.realized_r
    monitor(db, stamp + 5 * M, deps)
    assert pos.realized_r == realized


def test_bar_sensor_dedupes_the_same_committed_candle(db):
    from dagster import build_sensor_context
    from dagster_finance.schedules import intraday_plan_schedule as schedules
    from database.models.analysis import MarketCandle

    MarketCandle.__table__.create(db.get_bind())
    at = datetime.now(UTC) - 15 * M
    db.add(
        MarketCandle(
            asset="XAUUSD",
            source="twelvedata_xauusd_5m",
            timeframe="5m",
            open_time=at,
            open=3500,
            high=3510,
            low=3490,
            close=3501,
            created_at=at + 5 * M,
            updated_at=at + 5 * M,
        )
    )
    db.commit()
    with build_sensor_context(resources={"db_session": db}) as context:
        result = schedules.intraday_bar_close_sensor.evaluate_tick(context)
        assert len(result.run_requests) == 1
        cursor = result.cursor
    with build_sensor_context(resources={"db_session": db}, cursor=cursor) as context:
        assert schedules.intraday_bar_close_sensor.evaluate_tick(context).skip_message


def test_daily_reader_uses_published_macro_and_point_in_time_tips(db):
    from database.queries.macro_serving import persist_macro_publication
    from database.models.warehouse import MetricDimension
    from tests.database.test_macro_serving import _seed_result, _persist_conclusion, _persist_snapshot, NOW
    from tests.data_layer.test_warehouse_read import _macro_fact
    from tests.helpers.warehouse import create_collection_schema

    create_collection_schema(db.get_bind())
    daily = _seed_result(db)
    _persist_snapshot(db, daily.result_id)
    _persist_conclusion(db, daily.result_id)
    persist_macro_publication(
        db,
        channel="market",
        asset="XAUUSD",
        trade_date=daily.trade_date,
        run_id="run-001",
        requested_at=NOW,
        analysis_cutoff=NOW,
        status="ready",
        result_id=daily.result_id,
        feature_snapshot_id="feature-001",
    )
    fact = _macro_fact(db, fact_id=10001, value=1.9, retrieved_at=NOW, version="f", frequency="daily")
    # The warehouse helper normally seeds a nominal DGS10 metric. Bind this
    # observation to its own real-yield metric without changing the macro fixture.
    source = db.get(MetricDimension, fact.metric_id).source_id
    tips = MetricDimension(source_id=source, symbol="DFII10", unit="percent", frequency="daily")
    db.add(tips)
    db.flush()
    fact.metric_id = tips.id
    db.commit()
    cutoff = max(daily.persisted_at, NOW)
    view = pipeline.read_daily_macro(db, "XAUUSD", cutoff)
    assert view["result_id"] == daily.result_id and view["real_yield_daily"]["symbol"] == "DFII10"
    assert view["real_yield_daily"]["value"] == 1.9
    assert pipeline.read_daily_macro(db, "XAUUSD", NOW - M)["status"] == "baseline_unavailable"


def test_reaction_reader_uses_closed_timestamped_nominal_bars(db):
    from database.models.warehouse_research_market import (
        ResearchMarketBatch,
        ResearchMarketChartSeries,
        ResearchMarketBar,
    )

    WarehouseBase.metadata.create_all(db.get_bind())
    end = T + 15 * M
    for i, (symbol, seconds, seen, delay) in enumerate(
        [
            ("US02Y", 900, end, 0),
            ("US10Y", 900, end, 600),
            ("DXY", 900, end + M, 0),
            ("DFII10", 900, end, 0),
        ],
        1,
    ):
        parent = ResearchMarketBatch(
            run_id=f"run-{i}",
            kind="cross_asset",
            content_sha256=str(i) * 64,
            retrieved_at=seen,
            has_schema_version=False,
            has_retrieved_at=True,
            has_parsed_path=False,
            has_chart_parsed_path=False,
            has_scanner_error=False,
            has_observations=False,
            has_chart_series=True,
            has_execution_chart_series=False,
            has_series=False,
            has_source_refs=False,
            has_limitations=False,
            audit_task_run_id="fixture",
            audit_task_step_id="fixture",
        )
        db.add(parent)
        db.flush()
        series = ResearchMarketChartSeries(
            batch_id=parent.id,
            has_metadata=True,
            collection_key="chart_series",
            ordinal=0,
            ticker="TVC:" + symbol,
            status="available",
            resolution_seconds=seconds,
            retrieved_at=seen,
            delay_seconds=delay,
        )
        db.add(series)
        db.flush()
        db.add(ResearchMarketBar(series_id=series.id, ordinal=0, bar_time=T, open=4, high=4.1, low=3.9, close=3.95))
    db.flush()
    event = {"open_at": T, "close_at": end, "open": 3500, "close": 3504, "available_at": end}
    reaction = pipeline.read_event_reaction(db, event, end)
    assert set(reaction) == {"US02Y"}
    assert pipeline.event_macro({}, reaction, event, end)["status"] == "reaction_incomplete"
    later = pipeline.read_event_reaction(db, event, end + M)
    assert set(later) == {"DXY", "US02Y"}
    assert pipeline.event_macro({}, later, event, end + M)["macro_bias"] == "BULLISH"


def test_legacy_event_clock_dispatches_both_phases_from_bound_official_archive(db, tmp_path, monkeypatch):
    import json
    from dataclasses import replace
    from sqlalchemy.orm import sessionmaker
    from apps.collectors.news.bls import _parse_bls_ics
    from apps.event_sla.sla_orchestrator import read_intraday_major_events
    from apps.features.news.official_calendar import build_official_calendar_snapshot
    from apps.scheduler import automation_orchestration as automation
    from database.models import engine as database_engine
    from database.models.calendar_results import CalendarResultBase
    from database.queries.calendar_results import persist_calendar_snapshot
    from database.queries.warehouse_news import list_warehouse_news_items
    from tests.data_layer.test_news_warehouse_context import add_fact
    from tests.data_layer.test_warehouse_read import _candle_fact
    from tests.helpers.warehouse import create_collection_schema

    create_collection_schema(db.get_bind())
    CalendarResultBase.metadata.create_all(db.get_bind())
    release = T.replace(year=2099)
    known = datetime(2099, 12, 6, 16, 5, tzinfo=UTC)  # 00:05 on Dec 7 in Beijing
    ics = "BEGIN:VEVENT\nSUMMARY:Consumer Price Index\nDTSTART;TZID=America/New_York:20991207T083000\nEND:VEVENT"
    archive = tmp_path / "bls.json"
    archive.write_text(json.dumps({"source_key": "bls_calendar", "fetched_at": known.isoformat(), "ics": ics}))
    item = replace(_parse_bls_ics(calendar_text=ics, fetched_at=known.isoformat())[0], raw_path=archive.name)
    add_fact(db, item)
    bindings = {}
    items = list_warehouse_news_items(db, "run-1", output_bindings=bindings)
    payload = build_official_calendar_snapshot(items, as_of=known.isoformat())
    assert payload["events"][0]["time_precision"] == "day"
    persist_calendar_snapshot(
        db, payload=payload, source_bindings=bindings, run_id="run-1",
        business_date=known.astimezone(ZoneInfo("Asia/Shanghai")).date(), requested_at=known
    )
    confirming = _candle_fact(
        db, fact_id=101, source="twelvedata_xauusd_15m", opened=release, close=3504, available_at=release + 15 * M
    )
    confirming.timeframe = "15m"
    db.commit()
    monkeypatch.setattr(database_engine, "SessionLocal", sessionmaker(db.get_bind()))
    monkeypatch.delenv("FINANCE_AGENT_STORAGE_ROOT", raising=False)
    assert read_intraday_major_events(db, known - M, storage_root=tmp_path) == []
    visible = read_intraday_major_events(db, known + M, storage_root=tmp_path)
    assert [item["event_time"] for item in visible] == [release]
    monkeypatch.setenv("FINANCE_AGENT_INTRADAY_EVENT_BATCHES_ENABLED", "1")
    monkeypatch.setattr(automation, "run_event_sla_pipeline", lambda **kwargs: {})
    monkeypatch.setattr(automation, "run_automation_orchestrator", lambda **kwargs: {})
    for at, slot in [(release - 30 * M, "EVENT_PRE_WARNING"), (release + 15 * M, "EVENT_POST_EVAL")]:
        result = automation.run_event_sla_orchestration(observed_at=at, storage_root=tmp_path)
        assert result["intraday_event_batch"]["slot_code"] == slot
    assert count(db, IntradayPlanBatch) == 2


def test_monitor_invalidates_pending_setup_when_range_extends_between_batches(db):
    asia = SLOTS["ASIA_OPEN"]
    market = market_fixture(asia)
    # Daily ATR14 from market_fixture["1d"] is 30 (high=3520, low=3490), so 1.3 * ATR14 = 39.
    deps = readers(
        market,
        [
            level("break", 3500, "resistance", asia),
            level("tp1", 3530, "target", asia),
            level("tp2", 3560, "target", asia),
        ],
    )
    first = batch(db, "ASIA_OPEN", deps)
    assert first.intraday_range_extended is False
    opp_id = first.decision_card_json["playbooks"][0]["opportunity_id"]
    db.commit()

    # Between batches, intraday 5m range expands to 3488..3529 (41 > 39) while close at 3507 leaves <1.5R to 3530.
    market["5m"].insert(0, bar(asia - 15 * M, 3495, 3498, 3488, 3494))
    market["5m"].append(bar(asia + 5 * M, 3504, 3529, 3502, 3507))
    res1 = monitor(db, asia + 5 * M, deps)
    assert res1["opportunities"][opp_id] == "INVALIDATED_STOP_ZONE"
    assert res1["positions"] == {}
    assert count(db, IntradaySimulatedPosition) == 0

    # Even if a later 5m bar pulls back to an otherwise actionable entry (3504), no position may open.
    market["5m"].append(bar(asia + 10 * M, 3507, 3508, 3501, 3504))
    res2 = monitor(db, asia + 10 * M, deps)
    assert res2["positions"] == {}
    assert count(db, IntradaySimulatedPosition) == 0


def test_read_spot_bars_drops_older_4h_provider_grid_shift_overlap(db):
    from tests.data_layer.test_warehouse_read import _candle_fact

    WarehouseBase.metadata.create_all(db.get_bind())
    t0 = datetime(2026, 10, 4, 9, 0, tzinfo=UTC)
    t1 = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)  # 3h later: TwelveData Sunday 4h grid shift
    t2 = datetime(2026, 10, 4, 16, 0, tzinfo=UTC)
    for idx, start in enumerate((t0, t1, t2), 1):
        row = _candle_fact(
            db,
            fact_id=200 + idx,
            source="twelvedata_xauusd_4h",
            opened=start,
            available_at=start + timedelta(hours=4),
            close=3500 + idx,
            version=str(idx),
        )
        row.timeframe = "4h"
    db.commit()
    cutoff = t2 + timedelta(hours=4)
    bars = read_spot_bars(db, "XAUUSD", cutoff, ["4h"])["4h"]
    assert [b["open_time"] for b in bars] == [t1, t2]


def test_daily_macro_falls_back_to_partial_coordinator_output_when_tips_available(db):
    from database.models.analysis import AgentOutput
    from database.models.warehouse import MetricDimension
    from tests.data_layer.test_warehouse_read import _macro_fact
    from tests.helpers.warehouse import create_collection_schema

    create_collection_schema(db.get_bind())
    AgentOutput.__table__.create(db.get_bind(), checkfirst=True)
    as_of = SLOTS["EUROPE_PRE"]
    fact = _macro_fact(db, fact_id=10099, value=2.89, retrieved_at=as_of - 60 * M, version="tips-1", frequency="daily")
    source = db.get(MetricDimension, fact.metric_id).source_id
    tips = MetricDimension(source_id=source, symbol="DFII10", unit="percent", frequency="daily")
    db.add(tips)
    db.flush()
    fact.metric_id = tips.id
    db.add(
        AgentOutput(
            asset="XAUUSD",
            trade_date=DAY,
            run_id="run-test-1",
            snapshot_id="snap-2026-12-07",
            agent_name="coordinator_agent",
            module="coordinator",
            payload_sha256="sha-test-1",
            status="partial",
            bias="neutral",
            confidence=0.6,
            summary="## 一句话结论\n**当前区间消化，官方 TIPS 实际利率 2.89% 缓和 1bp。**",
            payload={
                "invalidation_conditions": [
                    "宏观 前置失效条件：Unavailable macro symbols: REAL_10Y.",
                    "同口径实际利率变化反向，或观察日落后于待解释的价格窗口",
                ]
            },
            created_at=as_of - 30 * M,
        )
    )
    db.commit()
    macro = pipeline.read_daily_macro(db, "XAUUSD", as_of)
    assert macro["macro_bias"] == "NEUTRAL"
    assert macro["status"] == "research_baseline_aligned"
    assert macro["dominant_driver"] == "当前区间消化，官方 TIPS 实际利率 2.89% 缓和 1bp。"
    assert macro["revision_triggers"] == ["同口径实际利率变化反向，或观察日落后于待解释的价格窗口"]
