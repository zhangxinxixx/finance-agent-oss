import json
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, localcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from apps.analysis.strategy.intraday_v1.clock_and_day import resolve_slot_schedule_utc
from apps.analysis.strategy.intraday_v1.models import M5, S1_WICK_BODY_RULE, closed_bars
from apps.analysis.strategy.intraday_v11.models import fingerprint
from apps.api.schemas.intraday_plan import IntradayAblationReportResponse
from apps.api.services.intraday_plan_service import get_intraday_ablation_report
from apps.api.services.page_data_boundary import project_intraday_payload
from apps.evaluation.replay.intraday_v1_validation import (
    Arm,
    PERIODS,
    _map_for_slot,
    _market_clock,
    run_ablation,
    visible_bulletin,
)
from apps.features.options.spot_option_map import build_spot_option_price_map
from apps.worker.pipelines import intraday_candidate_monitor
from database.models import IntradayPlanBatch, IntradayVisibilitySnapshot, MarketCandle
from scripts import run_intraday_v1_ablation as replay_cli
from scripts.run_intraday_v1_ablation import (
    INGEST_RULE,
    LEGACY_RULE,
    _archived_frames,
    database_days,
    fixture_days,
    main,
)


@pytest.mark.parametrize("code", ["EUROPE_PRE", "NY_PRE", "EVENT_POST_EVAL"])
def test_preliminary_selected_even_if_same_release_final_claims_early_visibility(code):
    day = next(fixture_days(1))
    morning = day.slots[0]
    at = resolve_slot_schedule_utc(day.strategy_day).get(code, day.slots[2].as_of + M5 * 3)
    prelim, final = morning.bulletins
    final = replace(
        final,
        available_at=at,
        decision={
            **final.decision,
            "published_at": at,
            "key_levels": [dict(role="call_wall", expiry_scope="DEC26", strike=3900)],
        },
    )
    both = (final, prelim)
    assert visible_bulletin(both, code, at) == prelim
    assert visible_bulletin((final,), code, at) is None
    prior = replace(
        final,
        trade_date=final.trade_date - timedelta(days=1),
        available_at=at - timedelta(days=1),
        decision={**final.decision, "published_at": at - timedelta(days=1)},
    )
    mislabeled = replace(final, available_at=at - timedelta(days=1))
    assert visible_bulletin((prelim, mislabeled), code, at) == prelim
    assert visible_bulletin((prior, final), code, at) == prior
    five = [vars(b) for b in closed_bars(day.bars["5m"], at, M5)]
    slot = replace(morning, slot=code, as_of=at, bulletins=both)
    mapped, _ = _map_for_slot(slot, five)
    assert mapped["edition"] == "PRELIMINARY"
    assert mapped["calculated_spot_zones"][0]["mapped_spot_price"] == D("3517")
    leaked = build_spot_option_price_map(final.decision, five, at)
    assert _map_for_slot(replace(slot, frozen_map=leaked, map_available_at=at), five) == (None, None)
    review = day.slots[-1]
    assert visible_bulletin(both, review.slot, review.as_of) == final
    assert (
        visible_bulletin((replace(final, available_at=review.as_of + M5), prelim), review.slot, review.as_of) == prelim
    )


@pytest.mark.parametrize("frame", list(PERIODS))
def test_market_clock_pins_both_clocks_source_and_revisions(frame):
    day = next(fixture_days(1))
    slot = day.slots[0]
    old = max((r for r in day.bars[frame] if r["close_at"] <= slot.as_of), key=lambda r: r["close_at"])
    later = {**old, "available_at": slot.as_of + M5, "high": "5000"}
    wrong_source = {**old, "source": "futures", "high": "9999"}
    future_close = {
        **old,
        "open_at": slot.as_of,
        "close_at": slot.as_of + PERIODS[frame],
        "available_at": slot.as_of,
        "is_closed": False,
        "high": "9999",
    }
    rows = {**day.bars, frame: [*day.bars[frame], later, wrong_source, future_close]}
    observed = {}
    for at, _, bars, _ in _market_clock(replace(day, bars=rows)):
        for series in bars.values():
            assert all(b["available_at"] <= at and b["close_at"] <= at for b in series)
        if at in (slot.as_of, slot.as_of + M5):
            observed[at] = next(r["high"] for r in bars[frame] if r["close_at"] == old["close_at"])
    assert observed == {slot.as_of: D(old["high"]), slot.as_of + M5: D("5000")}


@pytest.mark.parametrize(("cost", "trigger_r", "direct_r"), [(None, "2.750", "5"), ("0.50", "2.625", "4.60")])
def test_four_confirmations_include_two_distinct_misses_and_expiry_at_zero(cost, trigger_r, direct_r):
    # Entry 3505, S=3501, half exits at 3515/3517. A $0.50 cost is charged once per ounce.
    kwargs = {} if cost is None else {"estimated_cost_usd_per_oz": D(cost)}
    days = list(fixture_days(4))
    days[-1] = _complete_expiry(days[-1])
    with localcontext() as context:
        context.prec = 4
        exp = run_ablation(days, days=4, **kwargs).experiments[2]
    assert exp["estimated_cost_usd_per_oz"] == D(cost or "0.00")
    assert exp["cost_assumption"] == ("ZERO_COST" if cost is None else "ESTIMATED_COST")
    assert exp["net_return_validation"] == "NOT_VALIDATED"
    assert (
        exp["total_15m_opportunities"],
        exp["triggered_5m_count"],
        exp["missed_to_tp1_zero_r_count"],
        exp["price_missed_zero_r_count"],
        exp["expired_zero_r_count"],
    ) == (4, 1, 1, 1, 1)
    assert exp["avg_entry_improvement_usd"] == 1
    wait, direct = exp["arms"]["trigger_5m"], exp["arms"]["direct_15m"]
    assert wait["total_15m_opportunities"] == direct["total_15m_opportunities"] == 4
    assert wait["net_r"] == D(trigger_r)
    assert wait["mean_r_over_all_15m_opportunities"] == D(trigger_r) / 4
    assert wait["mean_r_over_scorable_opportunities"] == D(trigger_r) / 4
    assert list(wait["net_r_per_day"].values()) == [D(trigger_r), 0, 0, 0]
    assert wait["win_rate"] == D("0.25") and wait["max_drawdown_r"] == 0
    assert wait["win_rate_over_scorable_closed_trades"] == 1
    assert wait["scorable_untriggered_opportunity_count"] == 3
    assert wait["scorable_closed_trade_count"] == 1
    assert wait["position_status_counts"] == {"CLOSED_AT_TP2": 1}
    assert exp["matched_scorable_opportunity_count"] == 4
    assert direct["trade_count"] == 4 and direct["win_rate"] == D("0.75")
    assert direct["position_status_counts"] == {"CLOSED_AT_TP2": 3, "STOPPED_OUT": 1}
    assert direct["net_r"] == D(direct_r) and direct["mean_r_over_all_15m_opportunities"] == D(direct_r) / 4


def _complete_expiry(day):
    # Move expiry into a fully observed interval. The direct arm stops out on
    # the boundary bar, which arrives too late to trigger the waiting arm.
    slot = day.slots[0]
    deadline = slot.as_of + 4 * M5
    slot = replace(slot, events=[dict(event_time=deadline + timedelta(minutes=30), available_at=slot.as_of)])
    stop = dict(
        source="fixture_5m",
        open_at=deadline - M5,
        close_at=deadline,
        available_at=deadline,
        open="3506",
        high="3507",
        low="3500",
        close="3501",
    )
    return replace(day, slots=[slot], through=deadline, bars={**day.bars, "5m": [*day.bars["5m"], stop]})


def test_replaced_plan_and_unsettled_position_are_not_mature_zeros_or_later_weekend_gaps():
    at = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    day = at.date()
    setup = SimpleNamespace(strategy_day=day, created_at=at, valid_until=at + 6 * M5)
    arm = Arm(initial={"displaced": setup, "open": setup})
    arm.statuses["displaced"] = "REPLACED_BY_BATCH"
    arm.positions["open"] = SimpleNamespace(closed_at=None)
    closes = {at + i * M5: at + i * M5 for i in range(1, 7)}
    later = at + timedelta(days=3)
    outcomes, excluded = arm.score({day: at + 6 * M5, later.date(): later}, closes)
    assert outcomes == {}
    assert excluded == {"REPLACED_BY_BATCH": 1, "UNSETTLED_POSITION": 1}


def test_partial_tp1_position_has_no_closed_return():
    day = next(fixture_days(1))
    deadline = day.slots[0].as_of + 3 * M5
    bars = {
        frame: [dict(row, high="3516", close="3515") if row["close_at"] == deadline else row for row in day.bars[frame]]
        for frame in ("15m", "5m")
    }
    day = replace(day, through=deadline, bars={**day.bars, **bars})
    exp = run_ablation([day], days=1).experiments[2]
    wait = exp["arms"]["trigger_5m"]
    assert wait["candidate_opportunity_count"] == 1
    assert wait["triggered_opportunity_count"] == wait["open_position_count"] == 1
    assert wait["position_status_counts"] == {"TRAILING_AFTER_TP1": 1}
    assert wait["scorable_opportunity_count"] == wait["closed_trade_count"] == 0
    assert wait["unscorable_reason_counts"] == {"UNSETTLED_POSITION": 1}
    assert wait["net_r"] is wait["max_drawdown_r"] is wait["win_rate_over_scorable_closed_trades"] is None
    assert wait["mean_r_over_scorable_opportunities"] is wait["win_rate_over_scorable_opportunities"] is None
    assert list(wait["net_r_per_day"].values()) == [None]
    assert exp["matched_scorable_opportunity_count"] == exp["expired_zero_r_count"] == 0


@pytest.mark.parametrize("late", [False, True])
def test_missing_or_late_5m_cannot_count_as_a_score_even_with_coarse_exit(late):
    day = next(fixture_days(1))
    at = day.slots[0].as_of
    first = at + M5
    later = at + 4 * M5
    rows = [row for row in day.bars["5m"] if row["close_at"] != first]
    if late:
        rows.append(dict(next(row for row in day.bars["5m"] if row["close_at"] == first), available_at=later))
    exp = run_ablation([replace(day, through=later, bars={**day.bars, "5m": rows})], days=1).experiments[2]
    direct = exp["arms"]["direct_15m"]
    assert direct["triggered_opportunity_count"] == direct["closed_trade_count"] == 1
    assert direct["scorable_closed_trade_count"] == direct["scorable_opportunity_count"] == 0
    assert direct["unscorable_reason_counts"] == {"VISIBILITY_EVIDENCE_MISSING" if late else "MISSING_5M_BARS": 1}
    assert direct["net_r"] is direct["win_rate"] is direct["mean_r_over_matched_scorable_opportunities"] is None


def test_expiry_requires_complete_5m_path_and_does_not_require_a_fill():
    day = list(fixture_days(4))[-1]
    incomplete = run_ablation([day], days=1).experiments[2]
    wait = incomplete["arms"]["trigger_5m"]
    assert wait["opportunity_status_counts"] == {"EXPIRED_QUIET_HOURS": 1}
    assert wait["unscorable_reason_counts"] == {"MISSING_5M_BARS": 1}
    assert incomplete["expired_zero_r_count"] == 0
    assert wait["mean_r_over_scorable_opportunities"] is None

    complete = run_ablation([_complete_expiry(day)], days=1).experiments[2]
    wait = complete["arms"]["trigger_5m"]
    assert wait["candidate_opportunity_count"] == wait["scorable_untriggered_opportunity_count"] == 1
    assert wait["triggered_opportunity_count"] == wait["scorable_closed_trade_count"] == 0
    assert wait["net_r"] is wait["win_rate_over_scorable_closed_trades"] is None
    assert wait["mean_r_over_scorable_opportunities"] == wait["win_rate_over_scorable_opportunities"] == 0
    assert complete["expired_zero_r_count"] == 1


def test_before_expiry_is_not_a_mature_zero():
    day = _complete_expiry(list(fixture_days(4))[-1])
    day = replace(day, through=day.through - timedelta(microseconds=1))
    exp = run_ablation([day], days=1).experiments[2]
    wait = exp["arms"]["trigger_5m"]
    assert wait["unscorable_reason_counts"] == {"NOT_YET_DUE": 1}
    assert exp["pending_at_window_end_count"] == 1
    assert exp["expired_zero_r_count"] == wait["scorable_opportunity_count"] == 0
    assert wait["mean_r_over_scorable_opportunities"] is None


def test_5m_bar_first_seen_at_expiry_cannot_certify_a_mature_zero():
    day = _complete_expiry(list(fixture_days(4))[-1])
    rows = [
        dict(row, available_at=day.through) if row["close_at"] == day.through - M5 else row
        for row in day.bars["5m"]
    ]
    exp = run_ablation([replace(day, bars={**day.bars, "5m": rows})], days=1).experiments[2]
    wait = exp["arms"]["trigger_5m"]
    assert wait["opportunity_status_counts"] == {"EXPIRED_QUIET_HOURS": 1}
    assert wait["unscorable_reason_counts"] == {"VISIBILITY_EVIDENCE_MISSING": 1}
    assert exp["expired_zero_r_count"] == 0


def test_paired_entry_comparison_excludes_opportunity_censored_in_one_arm():
    closed, _, missed = fixture_days(3)
    at = missed.slots[0].as_of
    bars = {**missed.bars, "5m": [row for row in missed.bars["5m"] if row["close_at"] != at + 3 * M5]}
    exp = run_ablation([closed, replace(missed, bars=bars)], days=2).experiments[2]
    wait, direct = exp["arms"]["trigger_5m"], exp["arms"]["direct_15m"]
    assert exp["total_15m_opportunities"] == 2 and exp["matched_scorable_opportunity_count"] == 1
    assert wait["scorable_opportunity_count"] == 2 and direct["scorable_opportunity_count"] == 1
    assert wait["mean_r_over_scorable_opportunities"] == D("2.75") / 2
    assert wait["mean_r_over_matched_scorable_opportunities"] == D("2.75")
    assert direct["mean_r_over_matched_scorable_opportunities"] == 2
    assert direct["mean_r_over_all_15m_opportunities"] is direct["win_rate"] is None


def test_database_reconstruction_without_research_seal_counts_activity_only():
    exp = run_ablation(fixture_days(1), days=1, dataset_kind="database").experiments[2]
    for arm in exp["arms"].values():
        assert (
            arm["candidate_opportunity_count"] == arm["triggered_opportunity_count"] == arm["closed_trade_count"] == 1
        )
        assert arm["unscorable_reason_counts"] == {"VISIBILITY_EVIDENCE_MISSING": 1}
        assert arm["scorable_opportunity_count"] == arm["scorable_closed_trade_count"] == 0
        assert arm["net_r"] is arm["mean_r_over_scorable_opportunities"] is None


def test_cli_exact_ads_round_trip_and_four_comparisons(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts/run_intraday_v1_ablation.py"
    subprocess.run(
        [
            sys.executable,
            str(script),
            "--fixture-mode",
            "--days",
            "8",
            "--asset",
            "XAUUSD",
            "--output-dir",
            str(tmp_path),
        ],
        cwd=tmp_path,
        check=True,
    )
    target = tmp_path / "outputs/intraday_plan/XAUUSD/ablation/8d/latest.json"
    payload = json.loads(target.read_bytes())
    assert payload["schema_version"] == "intraday_plan.ablation_ads.v1"
    assert (
        payload["status"] == "available" and payload["asset"] == "XAUUSD" and payload["is_trade_instruction"] is False
    )
    model = IntradayAblationReportResponse.model_validate_json(target.read_bytes())
    assert model == get_intraday_ablation_report(days=8, storage_root=tmp_path)
    assert project_intraday_payload(payload) == payload == model.model_dump(mode="json")

    def check_keys(value):
        if isinstance(value, dict):
            assert {"path", "file_path", "raw_path", "artifact_path"}.isdisjoint(value)
            for item in value.values():
                check_keys(item)
        if isinstance(value, list):
            for item in value:
                check_keys(item)

    check_keys(payload)
    macro, options, entry, cadence = model.experiments
    assert [exp["name"] for exp in model.experiments] == [
        "macro_filter_ablation",
        "option_map_ablation",
        "entry_5m_vs_15m_ablation",
        "four_slot_vs_legacy_highfreq_ablation",
    ]
    assert all(exp["dataset_kind"] == "synthetic_fixture" for exp in model.experiments)
    assert all(exp["statistics_basis"] == "scorable_opportunities.v1" for exp in model.experiments)
    assert macro["filtered_winning_opportunities_count"] == macro["filtered_losing_opportunities_count"] == 1
    assert D(macro["filtered_winning_r"]) == D("2.75") and D(macro["filtered_losing_r"]) == -1
    assert D(macro["arms"]["macro_filter_off"]["max_drawdown_r"]) == 2
    assert options["target_changed_count"] == 6 and options["rejected_by_option_wall_count"] == 1
    assert D(options["arms"]["spot_only"]["net_r"]) == D("6.5")
    assert D(options["arms"]["with_option_map"]["net_r"]) == D("1.75")
    assert entry["total_15m_opportunities"] == 6
    plan, rolling = cadence["arms"]["intraday_plan_v1"], cadence["arms"]["legacy_highfreq_baseline"]
    assert plan["duplicate_alert_count"] == 0 and rolling["duplicate_alert_count"] > 0
    assert plan["actionable_opportunity_count"] == rolling["actionable_opportunity_count"] == 2
    daily = plan["net_r_per_day"]
    assert len(daily) == 8 and sum(D(value) for value in daily.values() if value is not None) == D(plan["net_r"])


def test_raw_clock_cannot_publish_a_new_four_slot_setup_between_batches():
    day = next(fixture_days(1))
    # Schedule stays fixed. Move the confirmation and its outcome one quarter later.
    start = day.slots[0].as_of
    rows = {}
    for frame, series in day.bars.items():
        rows[frame] = [
            {**r, **{k: r[k] + M5 * 3 for k in ("open_at", "close_at", "available_at")}}
            if r["close_at"] >= start and frame in {"5m", "15m"}
            else r
            for r in series
        ]
    previous = next(r for r in day.bars["15m"] if r["close_at"] == start - M5 * 3)
    rows["15m"].append({**previous, **{key: previous[key] + M5 * 3 for key in ("open_at", "close_at", "available_at")}})
    cadence = run_ablation([replace(day, bars=rows)], days=1).experiments[-1]["arms"]
    assert cadence["intraday_plan_v1"]["trade_count"] == 0
    assert cadence["legacy_highfreq_baseline"]["trade_count"] == 1

    review = replace(day.slots[0], as_of=start + 3 * M5, interim_review=True)
    with_review = replace(day, bars=rows, slots=[*day.slots, review])
    experiment = run_ablation([with_review], days=1).experiments[-1]
    assert experiment["coverage"]["interim_reviews_verified"] == 1
    assert experiment["coverage"]["research_slots"] == len(day.slots)
    assert experiment["arms"] == cadence


@pytest.mark.parametrize("current_pricing", [False, True], ids=["legacy-publication", "wick-body-publication"])
def test_database_replays_frozen_batch_select_only_and_rejects_later_revision(tmp_path, monkeypatch, current_pricing):
    day = next(fixture_days(1))
    slot = day.slots[0]
    archive = tmp_path / "archive.db"
    archive_url = f"sqlite:///{archive}"
    engine = create_engine(archive_url)
    for model in (MarketCandle, IntradayPlanBatch, IntradayVisibilitySnapshot):
        model.__table__.create(engine)
    proofs = {}
    with Session(engine) as db:
        for frame, series in day.bars.items():
            source = f"twelvedata_xauusd_{frame}"
            for r in series:
                db.add(
                    MarketCandle(
                        asset="XAUUSD",
                        timeframe=frame,
                        source=source,
                        open_time=r["open_at"],
                        created_at=r["available_at"],
                        updated_at=r["available_at"],
                        source_ref={"provider_symbol": "XAU/USD"},
                        **{k: float(r[k]) for k in ("open", "high", "low", "close")},
                    )
                )
            visible = [vars(b) for b in closed_bars(series, slot.as_of, PERIODS[frame])]
            proofs[frame] = dict(source=source, count=len(visible), sha256=fingerprint(visible))
        proofs["1d"] = dict(source="twelvedata_xauusd_daily", count=0, sha256=fingerprint([]))
        fields = dict(
            batch_id="frozen-asia",
            asset="XAUUSD",
            strategy_day=day.strategy_day,
            as_of=slot.as_of,
            input_manifest_hash="a" * 64,
        )
        frozen_levels = TypeAdapter(list[dict]).dump_python(slot.spot_levels, mode="json")
        if not current_pricing:
            for level in frozen_levels:
                level.pop("s1_body_edge", None)
                level.pop("s1_candle_close_at", None)
        db.add(
            IntradayPlanBatch(
                **fields,
                sequence_no=1,
                slot_code="ASIA_OPEN",
                macro_bias="BULLISH",
                h4_trend="UNKNOWN",
                h1_regime="UPTREND_PROTECTED",
                allowed_direction="LONG_ONLY",
                previous_settlement_json={},
                decision_card_json={"current_judgment": {"s1_new_entry_rule": S1_WICK_BODY_RULE}} if current_pricing else {},
                option_map_json={"edition": "NONE", "level_interactions": {"active_levels": frozen_levels}},
            )
        )
        db.add(
            IntradayVisibilitySnapshot(
                **fields,
                snapshot_key="asia",
                visibility_kind="BATCH",
                macro_visibility_json=dict(macro_bias="BULLISH", available_at=slot.as_of.isoformat()),
                cme_visibility_json={"edition": "NONE"},
                market_bars_hash_json=proofs,
            )
        )
        monitor = {**{f: proof["sha256"] for f, proof in proofs.items()}, "ledger": {}}
        db.add(
            IntradayVisibilitySnapshot(
                **{**fields, "input_manifest_hash": fingerprint([fields["input_manifest_hash"], monitor])},
                snapshot_key="monitor",
                visibility_kind="BAR_CLOSE",
                macro_visibility_json={},
                cme_visibility_json={},
                market_bars_hash_json=monitor,
            )
        )
        db.commit()
    with engine.connect() as connection, Session(connection) as db:
        connection.exec_driver_sql("PRAGMA query_only = ON")
        statements = []
        event.listen(connection, "before_cursor_execute", lambda c, cur, sql, *args: statements.append(sql))
        data = list(database_days(db, 1, now=day.through))
        assert len(data) == 1 and [s.slot for s in data[0].slots] == ["ASIA_OPEN"]
        replay_slot = data[0].slots[0]
        assert replay_slot.s1_structure_pricing is current_pricing
        assert ("s1_body_edge" in replay_slot.spot_levels[0]) is current_pricing
        report = run_ablation(data, days=1, dataset_kind="database")
        assert report.status == "available"
        assert report.experiments[0]["coverage"]["frozen_slots"] == 1
        assert report.experiments[2]["arms"]["trigger_5m"]["net_r"] == D("3.75")
        assert statements and all(s.lstrip().upper().startswith("SELECT") for s in statements)

    before = archive.read_bytes()
    monkeypatch.setenv("DATABASE_URL", archive_url)
    main(["--days", "1", "--as-of", slot.as_of.isoformat(), "--output-dir", str(tmp_path)])
    assert before == archive.read_bytes()
    early = get_intraday_ablation_report(days=1, storage_root=tmp_path).experiments[2]
    assert early["observation_cutoffs_utc"] == {str(day.strategy_day): slot.as_of.isoformat()}
    assert early["arms"]["trigger_5m"]["unscorable_reason_counts"] == {"NOT_YET_DUE": 1}
    assert early["arms"]["trigger_5m"]["closed_trade_count"] == 0

    corrupted = {**proofs, "5m": {**proofs["5m"], "sha256": "0" * 64}}
    bad = replace(data[0], slots=[replace(data[0].slots[0], bar_manifest=corrupted)])
    with pytest.raises(ValueError, match="frozen 5m evidence mismatch"):
        run_ablation([bad], days=1)
    engine.dispose()  # Close the pooled SQLite query-only connection before editing the fixture.
    with Session(engine) as db:
        snap = db.get(IntradayVisibilitySnapshot, "monitor")
        snap.market_bars_hash_json = {**monitor, "1d": "f" * 64}
        db.commit()
        with pytest.raises(ValueError, match="frozen monitor manifest mismatch"):
            list(database_days(db, 1, now=day.through))
        snap.input_manifest_hash = fingerprint([fields["input_manifest_hash"], snap.market_bars_hash_json])
        db.commit()
        with pytest.raises(ValueError, match="frozen monitor 1d evidence mismatch"):
            run_ablation(database_days(db, 1, now=day.through), days=1)
    engine.dispose()


def test_no_evidence_and_default_destination(tmp_path, monkeypatch):
    empty = run_ablation([], days=20)
    assert empty.status == "unavailable" and empty.reason and empty.experiments == []
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    main(["--fixture-mode", "--cost-usd", "0.50"])
    ads = get_intraday_ablation_report(storage_root=tmp_path)
    assert ads.days == 20 and ads.experiments[0]["estimated_cost_usd_per_oz"] == "0.50"


def test_pinned_bar_prefix_precedes_mutable_reconstruction_and_monitor_is_verified():
    day = next(fixture_days(1))
    slot = day.slots[0]
    at = slot.as_of
    original = day.bars["5m"]
    digest = fingerprint([vars(b) for b in closed_bars(original, at, M5)])
    modified = [{**row, "high": "3900"} if row["close_at"] == at else row for row in original]
    data = replace(
        day,
        bars={**day.bars, "5m": modified},
        frozen_bars={at: {"5m": original}},
        monitor_hashes={at: {"5m": digest}},
    )
    report = run_ablation([data], days=1)
    assert report.experiments[2]["arms"]["trigger_5m"]["net_r"] == D("2.75")
    with pytest.raises(ValueError, match="frozen monitor 5m evidence mismatch"):
        run_ablation([replace(data, frozen_bars={})], days=1)


def _backfilled_rows(updated_after_close):
    """Three contiguous 5m rows. updated_at models a periodic backfill touching an old bar."""
    base = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)
    rows = []
    for index in range(3):
        opened = base + index * M5
        closed = opened + M5
        rows.append(
            SimpleNamespace(
                asset="XAUUSD",
                source="twelvedata_xauusd_5m",
                source_ref={"provider_symbol": "XAU/USD"},
                raw_path=None,
                open_time=opened,
                created_at=closed + timedelta(seconds=30),
                updated_at=closed + updated_after_close,
                open=3750.0 + index,
                high=3752.0 + index,
                low=3749.0 + index,
                close=3751.0 + index,
            )
        )
    return rows, base + 4 * M5


def _warehouse(monkeypatch, rows):
    def read(db, **query):
        assert query["as_of"] >= query["start_time"] and query["limit"] == 360
        return rows[query["timeframe"]]

    monkeypatch.setattr(intraday_candidate_monitor, "list_completed_warehouse_candles", read)
    monkeypatch.setattr(replay_cli, "list_completed_warehouse_candles", read)


def _expected_seal(rows, at, frame, clock):
    period = intraday_candidate_monitor.PERIODS[frame]
    series = [
        dict(
            open_at=r.open_time,
            close_at=r.open_time + period,
            available_at=getattr(r, clock),
            **{k: D(str(getattr(r, k))) for k in ("open", "high", "low", "close")},
        )
        for r in rows
    ]
    visible = [vars(b) for b in closed_bars(series, at, period)]
    return dict(source=intraday_candidate_monitor.spot_source(frame), count=len(visible), sha256=fingerprint(visible))


@pytest.mark.parametrize(("clock", "rule"), [("created_at", INGEST_RULE), ("updated_at", LEGACY_RULE)])
def test_full_seal_uses_production_clock_and_only_visible_rows(monkeypatch, clock, rule):
    rows, at = _backfilled_rows(timedelta(minutes=2))
    rows[-1].created_at = rows[-1].updated_at = at + M5
    # The frozen readers use the warehouse clocks, not mutable input annotations.
    rows[0].source_ref.update(available_at=(at + M5).isoformat(), is_closed=False)
    _warehouse(monkeypatch, {"5m": rows})
    proof = _expected_seal(rows, at, "5m", clock)
    pinned, rules = _archived_frames(None, at, {"5m": proof}, {"5m": proof["sha256"]})
    assert rules == {"5m": rule}
    assert len(pinned["5m"]) == proof["count"] == 2
    assert all(r["available_at"] <= at and r["source"] == proof["source"] for r in pinned["5m"])


@pytest.mark.parametrize(("clock", "rule"), [("created_at", INGEST_RULE), ("updated_at", LEGACY_RULE)])
def test_sealed_4h_grid_shift_retains_history_and_later_grid_bar(monkeypatch, clock, rule):
    rows, start = _backfilled_rows(timedelta(minutes=2))
    period = timedelta(hours=4)
    for offset, row in zip((0, 4, 7), rows, strict=True):
        row.source = "twelvedata_xauusd_4h"
        row.open_time = start + timedelta(hours=offset)
        row.created_at = row.open_time + period
        row.updated_at = row.created_at + M5
    at = start + 3 * period
    _warehouse(monkeypatch, {"4h": rows})
    proof = _expected_seal([rows[0], rows[2]], at, "4h", clock)
    pinned, rules = _archived_frames(None, at, {"4h": proof}, {})
    assert rules == {"4h": rule}
    assert [r["open_at"] for r in pinned["4h"]] == [rows[0].open_time, rows[2].open_time]


@pytest.mark.parametrize("frames", replay_cli.LEGACY_MONITOR_FRAMES)
def test_historical_monitor_only_uses_periods_and_clock_that_version_produced(monkeypatch, frames):
    rows, at = _backfilled_rows(timedelta(minutes=2))
    sources = {f: rows if f == "5m" else [] for f in frames}
    _warehouse(monkeypatch, sources)
    monitor = {f: _expected_seal(r, at, f, "updated_at")["sha256"] for f, r in sources.items()}
    pinned, rules = _archived_frames(None, at, {}, monitor)
    assert pinned.keys() == frames and set(rules.values()) == {LEGACY_RULE}
    monitor["5m"] = _expected_seal(rows, at, "5m", "created_at")["sha256"]
    with pytest.raises(ValueError, match="frozen monitor 5m evidence mismatch"):
        _archived_frames(None, at, {}, monitor)


def test_rejects_tampering_or_mixed_clocks_across_proofs_and_periods(monkeypatch):
    rows, at = _backfilled_rows(timedelta(minutes=2))
    daily = SimpleNamespace(**vars(rows[0]))
    daily.source = "twelvedata_xauusd_daily"
    daily.open_time -= timedelta(days=1)
    _warehouse(monkeypatch, {"5m": rows, "1d": [daily]})
    ingest = _expected_seal(rows, at, "5m", "created_at")
    legacy = _expected_seal(rows, at, "5m", "updated_at")
    assert ingest["sha256"] != legacy["sha256"]
    for bad in (dict(sha256="0" * 64), dict(count=9), dict(source="other"), dict(last_available_at=at)):
        with pytest.raises(ValueError, match="frozen 5m evidence mismatch"):
            _archived_frames(None, at, {"5m": {**legacy, **bad}}, {})
    with pytest.raises(ValueError, match="evidence mismatch"):
        _archived_frames(None, at, {"5m": ingest}, {"5m": legacy["sha256"]})
    with pytest.raises(ValueError, match="evidence mismatch"):
        _archived_frames(None, at, {"5m": ingest, "1d": _expected_seal([daily], at, "1d", "updated_at")}, {})


def test_backup_recovers_a_pruned_daily_revision_under_the_sealed_clock(monkeypatch):
    rows, at = _backfilled_rows(timedelta(minutes=2))
    daily = SimpleNamespace(**vars(rows[0]))
    daily.source = "twelvedata_xauusd_daily"
    daily.open_time = at - timedelta(days=2)
    _warehouse(monkeypatch, {"5m": rows, "1d": [daily]})
    old = SimpleNamespace(**vars(daily))
    old.updated_at = at - M5
    tape = dict(
        source=old.source,
        open_at=old.open_time.isoformat(),
        close_at=(old.open_time + timedelta(days=1)).isoformat(),
        available_at=old.updated_at.isoformat(),
        **{key: str(getattr(old, key)) for key in ("open", "high", "low", "close")},
    )
    batch = {"5m": _expected_seal(rows, at, "5m", "updated_at"), "1d": _expected_seal([old], at, "1d", "updated_at")}
    monitor = {"5m": batch["5m"]["sha256"]}
    with pytest.raises(ValueError, match="frozen 1d evidence mismatch"):
        _archived_frames(None, at, batch, monitor)

    evidence = {at.isoformat(): {LEGACY_RULE: {"1d": [tape]}}}
    pinned, rules = _archived_frames(None, at, batch, monitor, sealed_bar_evidence=evidence)
    assert rules == dict.fromkeys(batch, LEGACY_RULE)
    assert pinned["1d"][0]["available_at"] == old.updated_at
    with pytest.raises(ValueError, match="frozen monitor 5m evidence mismatch"):
        _archived_frames(None, at, batch, {"5m": "0" * 64}, sealed_bar_evidence=evidence)
    tape["available_at"] = daily.updated_at.isoformat()
    with pytest.raises(ValueError, match="frozen 1d evidence mismatch"):
        _archived_frames(None, at, batch, monitor, sealed_bar_evidence=evidence)
    tape["available_at"] = (at + M5).isoformat()
    with pytest.raises(ValueError, match="invalid archived bar"):
        _archived_frames(None, at, batch, monitor, sealed_bar_evidence=evidence)


def test_replay_records_verified_clock_once_for_shared_monitor_and_batch():
    day = next(fixture_days(1))
    at = day.slots[0].as_of
    coverage = Counter()
    batch = {}
    for frame, series in day.bars.items():
        rows = [vars(b) for b in closed_bars(series, at, PERIODS[frame])]
        batch[frame] = dict(source=f"fixture_{frame}", count=len(rows), sha256=fingerprint(rows))
    data = replace(
        day,
        slots=[replace(day.slots[0], bar_manifest=batch)],
        frozen_bars={at: {"5m": day.bars["5m"]}},
        monitor_hashes={at: {"5m": batch["5m"]["sha256"]}},
        evidence_rules={at: {"5m": INGEST_RULE}},
    )
    list(_market_clock(data, coverage))
    assert coverage[f"sealed_evidence_clock_{INGEST_RULE}"] == 1
    assert coverage[f"sealed_evidence_clock_{LEGACY_RULE}"] == 0


def test_overlapping_warmup_keeps_only_unambiguous_suffix():
    from collections import Counter

    day = next(fixture_days(1))
    last = day.bars["4h"][0]
    warmup = []
    for hours in (24, 21, 16, 12):
        warmup.append(
            {**last, **{k: last[k] - timedelta(hours=hours) for k in ("open_at", "close_at", "available_at")}}
        )
    data = replace(day, bars={**day.bars, "4h": [*warmup, last]})
    counts = Counter()
    for at, _, bars, _ in _market_clock(data, counts):
        if at == day.slots[0].as_of:
            assert [r["close_at"] for r in bars["4h"]] == [r["close_at"] for r in [*warmup[2:], last]]
    assert counts["warmup_overlap_resets_4h"] == 1


def test_cli_sqlite_is_read_only_and_does_not_create_missing_input(tmp_path, monkeypatch):
    from sqlalchemy.exc import OperationalError

    db_file = tmp_path / "history.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    with pytest.raises(OperationalError, match="unable to open database"):
        main(["--output-dir", str(tmp_path)])
    assert not db_file.exists()
    engine = create_engine(f"sqlite:///{db_file}")
    MarketCandle.__table__.create(engine)
    engine.dispose()
    before = db_file.read_bytes()
    main(["--output-dir", str(tmp_path), "--as-of", "2026-12-11T18:00:00Z"])
    assert db_file.read_bytes() == before
    report = get_intraday_ablation_report(storage_root=tmp_path)
    assert report.status == "unavailable" and report.reason == "insufficient_samples"
    assert report.experiments == []
    assert report.sample_basis["observed_strategy_days"] == 0
    assert report.sample_basis["cost_assumption"] == "ZERO_COST"
    assert report.sample_basis["net_return_validation"] == "NOT_VALIDATED"
