"""Write the Phase 4 research ADS from a deterministic fixture or a SELECT-only database session."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from apps.analysis.strategy.intraday_v1.clock_and_day import (
    quiet_hours_cutoff_utc,
    resolve_slot_schedule_utc,
    resolve_strategy_day,
)
from apps.analysis.strategy.intraday_v1.models import H1, M5, M15, S1_WICK_BODY_RULE, spot_swing_levels, utc
from apps.analysis.strategy.intraday_v11.models import fingerprint
from apps.api.services._storage import report_storage_root
from apps.api.services.page_data_boundary import project_intraday_payload
from apps.evaluation.replay.intraday_v1_validation import (
    Bulletin,
    EVIDENCE_PERIODS,
    PERIODS,
    ReplayDay,
    ResearchSlot,
    frozen_evidence_mismatch,
    run_ablation,
    visible_bulletin,
)
from apps.features.market_data.canonical_candles import is_xauusd_compatible_row
from apps.governance.artifact_io import write_json_atomically
from apps.worker.pipelines.intraday_candidate_monitor import read_spot_bars, spot_source, visible_bars
from database.models import IntradayPlanBatch, IntradayVisibilitySnapshot, MarketCandle
from database.models.cme_publication import CmePublicationEvent, CmePublicationVisibility
from database.models.cme_results import CmeResultVersion
from database.models.macro_results import MacroResult
from database.models.macro_serving import MacroPublication
from database.queries.cme_readmodel import read_cme_published_document
from database.queries.macro_serving import read_macro_document
from database.queries.warehouse_read import list_completed_warehouse_candles
from database.models.warehouse import CandleFact


def fixture_days(days):
    """Eight synthetic session paths cycle through fills, misses, vetoes and expiries."""
    day = date(2026, 11, 2)
    for index in range(days):
        while day.weekday() >= 5:
            day += timedelta(days=1)
        slots = resolve_slot_schedule_utc(day)
        at = slots["ASIA_OPEN"]
        scenario = index % 8
        bars = {frame: [] for frame in PERIODS}

        def add(frame, end, opening, high, low, close):
            bars[frame].append(
                dict(
                    source=f"fixture_{frame}",
                    open_at=end - PERIODS[frame],
                    close_at=end,
                    available_at=end,
                    open=str(opening),
                    high=str(high),
                    low=str(low),
                    close=str(close),
                )
            )

        # A causal 1h break of structure after a confirmed high and higher low.
        hourly = [
            (3508, 3500, 3504),
            (3506, 3498, 3502),
            (3504, 3490, 3499),
            (3510, 3499, 3508),
            (3516, 3505, 3513),
            (3520, 3510, 3516),
            (3517, 3509, 3511),
            (3514, 3505, 3508),
            (3510, "3501.50", 3507),
            (3513, 3505, 3511),
            (3518, 3509, 3515),
            (3524, 3512, 3522),
        ]
        hour = at.replace(minute=0)
        for i, (high, low, close) in enumerate(hourly):
            add("1h", hour - (len(hourly) - 1 - i) * H1, close, high, low, close)
        add("4h", hour, 3504, 3524, 3490, 3506)
        for i in range(16, 0, -1):
            add("15m", at - i * M15, 3505, 3507, 3504, 3506)
        add("15m", at, 3504, 3507, "3501.50", 3506)
        add("5m", at - M15, 3505, 3507, 3504, 3506)
        add("5m", at, 3505, 3507, 3504, 3506)
        # S1 pulls back, then breaks the micro high. A bar reaching TP1 first cannot fill.
        segments = [(3504, "3504.5", 3503, "3503.5"), ("3503.5", 3505, 3503, 3505), (3505, 3525, 3504, 3524)]
        if scenario == 1:
            segments = [(3506, 3525, 3505, 3524)] * 3
        elif scenario == 2:
            segments[1] = (3504, 3510, 3503, 3509)
        elif scenario == 3:
            segments = [(3505, 3506, 3505, 3506)] * 3
        elif scenario in (5, 7):
            segments[-1] = (3505, 3506, 3500, 3501)
        for i, (opening, high, low, close) in enumerate(segments, 1):
            add("5m", at + i * M5, opening, high, low, close)
        add(
            "15m",
            at + M15,
            segments[0][0],
            max(Decimal(str(b[1])) for b in segments),
            min(Decimal(str(b[2])) for b in segments),
            segments[-1][-1],
        )
        if scenario == 3:
            add("15m", quiet_hours_cutoff_utc(day), 3506, 3507, 3500, 3501)
        pullback_id = f"1h-low-{(hour - 3 * H1).isoformat()}"
        pullback = next(level for level in spot_swing_levels(bars, at) if level["level_id"] == pullback_id)
        levels = [pullback]
        for key, price in (("resistance-1", 3517), ("resistance-2", 3523)):
            levels.append(dict(
                level_id=key, zone_low=price, zone_high=price, initial_role="target",
                reference_price=3506, published_at=at - M15 * 2,
            ))
        business = day - timedelta(days=1)
        # GC 3516 - synchronized spot 3506 gives $10 basis. The near edge is K - 10 - 2.
        strike = 3522 if scenario == 6 else 3527
        bulletins = []
        for edition, seen in (("PRELIMINARY", at - M15), ("FINAL", slots["NY_MORNING_REVIEW"])):
            document = dict(
                edition=edition,
                bulletin_trade_date=str(business),
                published_at=seen,
                underlying_gc_contract="GCZ26",
                option_expiry="DEC26",
                price_context=dict(report_p0=3516, report_p0_timestamp=at - M15, report_p0_source="gc_settlement"),
                key_levels=[dict(role="call_wall", expiry_scope="DEC26", strike=strike)],
            )
            bulletins.append(Bulletin(seen, business, edition, document))
        bias = "BEARISH" if scenario in (4, 5) else "BULLISH"
        yield ReplayDay(
            day,
            quiet_hours_cutoff_utc(day),
            "fixture",
            bars,
            [ResearchSlot(time, slot, bias, at, levels, bulletins) for slot, time in slots.items()],
        )
        day += timedelta(days=1)


def _db_time(stamp):
    return stamp.replace(tzinfo=UTC) if isinstance(stamp, datetime) and stamp.tzinfo is None else utc(stamp)


def _macro_at(db, at):
    pub = db.scalar(
        select(MacroPublication)
        .where(
            MacroPublication.asset == "XAUUSD",
            MacroPublication.channel == "market",
            MacroPublication.requested_at <= at,
            MacroPublication.analysis_cutoff <= at,
        )
        .order_by(
            MacroPublication.trade_date.desc(), MacroPublication.requested_at.desc(), MacroPublication.event_seq.desc()
        )
        .limit(1)
    )
    if not pub or pub.status != "ready":
        return None, None
    record = db.get(MacroResult, pub.result_id)
    if not record or not record.publishable:
        return None, None
    doc = read_macro_document(db, result_id=record.result_id, document_kind="conclusion")
    if not doc:
        return None, None
    available = max(pub.requested_at, record.input_known_at, record.persisted_at, record.computed_at, doc.generated_at)
    if available > at or doc.body.get("missing_inputs") or doc.body.get("market_phase") == "unavailable":
        return None, None
    bias = {"偏多": "BULLISH", "中性偏多": "BULLISH", "中性": "NEUTRAL", "偏空": "BEARISH", "中性偏空": "BEARISH"}
    return bias.get(doc.body["bias"], "CONFLICTED"), available


def _db_bulletins(db, at, slot):
    """Use the qualified historical page bundle, including the pre-final edition boundary."""
    doc = read_cme_published_document(db, kind="decision", published_as_of=at)
    if doc.status != "available":
        return ()

    def bulletin(document, cutoff):
        body = document.content
        edition = body.get("edition") or body.get("meta", {}).get("edition") or body["data_quality"]["cme_status"]
        if isinstance(edition, list):
            edition = edition[0] if len(edition) == 1 else None
        edition = "PRELIMINARY" if edition == "PRELIM" else edition
        receipt = db.scalar(
            select(func.min(CmePublicationVisibility.observed_committed_at))
            .join(CmePublicationEvent, CmePublicationVisibility.event_id == CmePublicationEvent.id)
            .where(CmePublicationEvent.result_id == document.result_id)
        )
        first_seen = cutoff
        if receipt:
            observed = max(document.generated_at, receipt)
            if observed < cutoff:
                proof = read_cme_published_document(
                    db, kind="decision", trade_date=document.trade_date, published_as_of=observed
                )
                if proof.status == "available" and proof.result_id == document.result_id:
                    first_seen = observed
        return Bulletin(
            first_seen, document.trade_date, edition, {**body, "bulletin_trade_date": str(document.trade_date)}
        )

    current = bulletin(doc, at)
    if visible_bulletin((current,), slot, at) or current.edition != "FINAL":
        return (current,)
    first_final = db.scalar(
        select(func.min(CmePublicationEvent.published_at))
        .join(CmeResultVersion, CmeResultVersion.id == CmePublicationEvent.result_id)
        .where(
            CmeResultVersion.trade_date == doc.trade_date,
            CmeResultVersion.product_code == "OG",
            CmeResultVersion.source_phase == "FINAL",
            CmePublicationEvent.action == "publish",
            CmePublicationEvent.published_at <= at,
        )
    )
    if first_final:
        before = first_final - timedelta(microseconds=1)
        previous = read_cme_published_document(db, kind="decision", published_as_of=before)
        if previous.status == "available":
            return (bulletin(previous, before),)
    return ()


def _database_bars(db, start, end, frames=PERIODS):
    bars = {}
    for frame in frames:
        period = EVIDENCE_PERIODS[frame]
        source = spot_source(frame)
        query = (
            select(MarketCandle)
            .where(
                MarketCandle.asset == "XAUUSD",
                MarketCandle.timeframe == frame,
                MarketCandle.source == source,
                MarketCandle.open_time >= start - period * 360 - timedelta(days=7),
                MarketCandle.open_time <= end - period,
                MarketCandle.created_at <= end,
                MarketCandle.updated_at <= end,
            )
            .order_by(MarketCandle.open_time)
        )
        bars[frame] = _spot_rows(db.scalars(query), period)
    return bars


def _spot_rows(rows, period):
    series = []
    for row in rows:
        ref = row.source_ref or {}
        if not is_xauusd_compatible_row(row) or ref.get("quality_status") in {"invalid", "rejected", "quarantined"}:
            continue
        close = _db_time(row.open_time) + period
        stamps = (row.created_at, row.updated_at, ref.get("retrieved_at"), ref.get("available_at"))
        known = max([close, *(_db_time(t) for t in stamps if t is not None)])
        series.append(
            dict(
                source=row.source,
                close_at=close,
                available_at=known,
                is_closed=ref.get("is_closed", True),
                **{k: Decimal(str(getattr(row, k))) for k in ("open", "high", "low", "close")},
            )
        )
    return series


INGEST_RULE = "first_ingest_clock"
LEGACY_RULE = "legacy_revision_clock"
# Before 4c3fa0ef the monitor froze three frames, then four with daily ATR.
LEGACY_MONITOR_FRAMES = ({"1h", "15m", "5m"}, {"1h", "15m", "5m", "1d"})
SEALED_BAR_FIELDS = {"source", "open_at", "close_at", "available_at", "open", "high", "low", "close"}


def _revision_clock_bars(db, asset, at, frames):
    """Reproduce the pre-0ca16078 reader on the warehouse revisions visible at the cutoff."""
    series = {}
    for frame in frames:
        period = EVIDENCE_PERIODS[frame]
        rows = list_completed_warehouse_candles(
            db,
            asset=asset,
            timeframe=frame,
            source=spot_source(frame),
            as_of=at,
            bar_duration=period,
            limit=360,
            start_time=at - period * 360 - timedelta(days=7),
        )
        visible = []
        for row in rows:
            ref = row.source_ref or {}
            if not is_xauusd_compatible_row(row) or ref.get("quality_status") in {"invalid", "rejected", "quarantined"}:
                continue
            start = _db_time(row.open_time)
            clocks = (row.created_at, row.updated_at, ref.get("retrieved_at"))
            available = max([start + period, *(_db_time(t) for t in clocks if t is not None)])
            if available > at:
                continue
            ohlc = {k: getattr(row, k) for k in ("open", "high", "low", "close")}
            if not all(v is not None and math.isfinite(float(v)) for v in ohlc.values()):
                continue
            if frame == "4h" and visible and start < visible[-1]["close_at"]:
                visible.pop()
            visible.append(
                dict(
                    open_time=start,
                    close_at=start + period,
                    available_at=available,
                    **{k: Decimal(str(v)) for k, v in ohlc.items()},
                )
            )
        series[frame] = visible
    return series


def _restore_sealed_bars(saved, at, frames):
    if saved.keys() - frames:
        raise ValueError(f"unsealed period in archived bars at {at.isoformat()}")
    for series in saved.values():
        for bar in series:
            if bar.keys() != SEALED_BAR_FIELDS or not utc(bar["close_at"]) <= utc(bar["available_at"]) <= at:
                raise ValueError(f"invalid archived bar at {at.isoformat()}")
    restored = visible_bars(saved, at, saved)
    if any(len(rows) != len(saved[frame]) for frame, rows in restored.items()):
        raise ValueError(f"duplicate archived bar at {at.isoformat()}")
    return restored


def _archived_frames(db, at, batch, monitor, *, sealed_bar_evidence=None):
    frames = tuple(dict.fromkeys((*batch, *monitor)))
    # The clock was selected by one producer for the entire snapshot. A mixture
    # of individually matching frames from different versions is not a seal.
    readers = [(LEGACY_RULE, _revision_clock_bars)]
    if monitor.keys() not in LEGACY_MONITOR_FRAMES:
        readers.insert(0, (INGEST_RULE, read_spot_bars))
    historical = (sealed_bar_evidence or {}).get(at.isoformat(), {})
    for rule, reader in readers:
        bars = visible_bars(reader(db, "XAUUSD", at, frames), at, frames)
        mismatch = frozen_evidence_mismatch(bars, batch, monitor, "twelvedata_xauusd")
        if mismatch and rule in historical:
            # Backups may retain revisions removed by business-date retention.
            # Recheck the complete batch and monitor proofs under one clock.
            bars.update(_restore_sealed_bars(historical[rule], at, frames))
            mismatch = frozen_evidence_mismatch(bars, batch, monitor, "twelvedata_xauusd")
        if mismatch is None:
            pinned = {f: [dict(row, source=spot_source(f)) for row in bars[f]] for f in frames}
            return pinned, dict.fromkeys(frames, rule)
    raise ValueError(f"{mismatch} at {at.isoformat()} (no applicable production clock matched)")


def _frozen_slot(batch, snapshot):
    at = _db_time(snapshot.as_of)
    if (
        batch.input_manifest_hash != snapshot.input_manifest_hash
        or _db_time(batch.as_of) != at
        or batch.asset != snapshot.asset
        or batch.strategy_day != snapshot.strategy_day
    ):
        raise ValueError("frozen batch identity mismatch")
    macro, cme = snapshot.macro_visibility_json, snapshot.cme_visibility_json
    entry_rule = batch.decision_card_json.get("current_judgment", {}).get("s1_new_entry_rule")
    if entry_rule not in (None, S1_WICK_BODY_RULE):
        raise ValueError(f"unknown frozen S1 entry rule {entry_rule!r}")
    mapping = batch.option_map_json
    if mapping.get("edition") != cme.get("edition") or mapping.get("bulletin_trade_date") != cme.get("trade_date"):
        raise ValueError("frozen CME identity mismatch")
    # The lifecycle partitions contain both spot and mapped zones. Only the former
    # belong to the pure spot arm. Recompute interactions at each replay cutoff.
    interactions = mapping.get("level_interactions", {})
    levels = [
        {
            k: row[k]
            for k in (
                "level_id", "zone_low", "zone_high", "initial_role", "published_at", "reference_price",
                "s1_body_edge", "s1_candle_close_at",
            )
            if k in row
        }
        for partition in ("active_levels", "traversed_levels")
        for row in interactions.get(partition, ())
        if not row["level_id"].startswith("cme-")
    ]
    macro_inputs = [
        macro,
        macro.get("dxy_intraday") or {},
        macro.get("xauusd_intraday") or {},
        *(macro.get("nominal_yield_intraday") or {}).values(),
    ]
    clocks = [utc(row["available_at"]) for row in macro_inputs if row.get("available_at")]
    return ResearchSlot(
        at,
        batch.slot_code,
        macro.get("macro_bias"),
        max(clocks, default=None),
        levels,
        events=macro.get("major_events", ()),
        frozen_map=mapping,
        map_available_at=utc(cme["published_at"]) if cme.get("published_at") else None,
        bar_manifest=snapshot.market_bars_hash_json,
        intraday_range_extended=batch.intraday_range_extended,
        interim_review=bool(batch.decision_card_json.get("what_changed", {}).get("review_of_batch_id")),
        s1_structure_pricing=entry_rule == S1_WICK_BODY_RULE,
    )


def database_days(db: Session, days: int, *, now=None, sealed_bar_evidence=None):
    """Read the last N observed XAUUSD strategy days, including warmup needed by their frozen cutoffs."""
    now = utc(now or datetime.now(UTC))
    times = (
        select(MarketCandle.open_time)
        .where(
            MarketCandle.asset == "XAUUSD",
            MarketCandle.timeframe == "5m",
            MarketCandle.source == "twelvedata_xauusd_5m",
            MarketCandle.open_time <= now - M5,
            MarketCandle.created_at <= now,
            MarketCandle.updated_at <= now,
        )
        .order_by(MarketCandle.open_time.desc())
        .execution_options(yield_per=512)
    )
    dates = set()
    with db.scalars(times) as result:
        for stamp in result:
            day = resolve_strategy_day(_db_time(stamp))
            if day not in dates and len(dates) == days:
                break
            dates.add(day)
    tables = set(inspect(db.connection()).get_table_names())
    if IntradayVisibilitySnapshot.__tablename__ in tables:
        dates.update(
            db.scalars(
                select(IntradayVisibilitySnapshot.strategy_day)
                .distinct()
                .where(IntradayVisibilitySnapshot.asset == "XAUUSD", IntradayVisibilitySnapshot.as_of <= now)
                .order_by(IntradayVisibilitySnapshot.strategy_day.desc())
                .limit(days)
            )
        )
    for day in sorted(dates)[-days:]:
        start = quiet_hours_cutoff_utc(day - timedelta(days=1))
        end = min(now, quiet_hours_cutoff_utc(day))
        frozen, monitors = {}, {}
        if IntradayVisibilitySnapshot.__tablename__ in tables:
            snapshots = db.scalars(
                select(IntradayVisibilitySnapshot)
                .where(
                    IntradayVisibilitySnapshot.asset == "XAUUSD",
                    IntradayVisibilitySnapshot.strategy_day == day,
                    IntradayVisibilitySnapshot.as_of <= end,
                )
                .order_by(IntradayVisibilitySnapshot.as_of)
            )
            # BAR_CLOSE can share its cutoff with BATCH. Read the parent seals
            # first so monitor identity does not depend on database tie ordering.
            snapshots = list(snapshots)
            parents = {s.batch_id: s for s in snapshots if s.visibility_kind == "BATCH"}
            for snap in snapshots:
                if snap.visibility_kind == "BATCH":
                    batch = db.scalars(
                        select(IntradayPlanBatch).where(IntradayPlanBatch.batch_id == snap.batch_id)
                    ).one()
                    if snap.market_bars_hash_json.keys() != EVIDENCE_PERIODS.keys():
                        raise ValueError(f"incomplete or unknown frozen batch periods at {snap.as_of}")
                    key = (_db_time(snap.as_of), batch.slot_code)
                    if key in frozen:
                        raise ValueError(f"duplicate frozen batch at {key}")
                    frozen[key] = _frozen_slot(batch, snap)
                elif snap.visibility_kind == "BAR_CLOSE":
                    at = _db_time(snap.as_of)
                    parent = parents.get(snap.batch_id)
                    evidence = snap.market_bars_hash_json
                    if (
                        parent is None
                        or _db_time(parent.as_of) > at
                        or fingerprint([parent.input_manifest_hash, evidence]) != snap.input_manifest_hash
                    ):
                        raise ValueError(f"frozen monitor manifest mismatch at {at.isoformat()}")
                    hashes = {k: v for k, v in evidence.items() if k != "ledger"}
                    if hashes.keys() not in (*LEGACY_MONITOR_FRAMES, EVIDENCE_PERIODS.keys()):
                        raise ValueError(f"incomplete or unknown frozen monitor periods at {at.isoformat()}")
                    if monitors.setdefault(at, hashes) != hashes:
                        raise ValueError("conflicting frozen trigger evidence")
        slots = []
        if frozen:
            slots = list(frozen.values())
        else:
            for slot, at in resolve_slot_schedule_utc(day).items():
                if at <= end:
                    bias, known = _macro_at(db, at) if MacroPublication.__tablename__ in tables else (None, None)
                    bulletins = _db_bulletins(db, at, slot)
                    slots.append(ResearchSlot(at, slot, bias, known, bulletins=bulletins))
        archived, rules = {}, {}
        sealed_batches = {slot.as_of: slot.bar_manifest for slot in frozen.values()}
        has_archive = CandleFact.__tablename__ in tables
        if has_archive:
            for at in sorted(sealed_batches.keys() | monitors.keys()):
                archived[at], rules[at] = _archived_frames(
                    db, at, sealed_batches.get(at, {}), monitors.get(at, {}), sealed_bar_evidence=sealed_bar_evidence
                )
        # Daily bars are only proof inputs. Without an archive the sealed daily
        # series, like the intraday series, must still match the visible market rows.
        need_daily = not has_archive and (frozen or any("1d" in hashes for hashes in monitors.values()))
        bars = _database_bars(db, start, end, EVIDENCE_PERIODS if need_daily else PERIODS)
        yield ReplayDay(day, end, "twelvedata_xauusd", bars, slots, monitors, archived, rules)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=20, help="number of most recent observed strategy days")
    parser.add_argument("--asset", choices=["XAUUSD"], default="XAUUSD")
    parser.add_argument(
        "--cost-usd", type=Decimal, default=Decimal("0.00"), help="estimated USD per ounce (default: ZERO_COST)"
    )
    parser.add_argument("--as-of", help="historical replay cutoff as an ISO 8601 timestamp with a UTC offset")
    parser.add_argument(
        "--sealed-bar-evidence",
        type=Path,
        help="JSON tapes exported from a historical warehouse backup, keyed by UTC ISO cutoff, clock rule, and period",
    )
    parser.add_argument(
        "--output-dir", type=Path, help="override the ADS storage root (the outputs/ hierarchy is retained)"
    )
    parser.add_argument("--fixture-mode", action="store_true", help="use labeled, deterministic synthetic data")
    args = parser.parse_args(argv)
    if args.days < 1 or not args.cost_usd.is_finite() or args.cost_usd < 0:
        parser.error("days must be positive and cost must be finite and nonnegative")
    if args.as_of is not None and args.fixture_mode:
        parser.error("--as-of applies to historical replay only")
    if args.sealed_bar_evidence is not None and args.fixture_mode:
        parser.error("--sealed-bar-evidence applies to historical replay only")
    try:
        cutoff = utc(args.as_of) if args.as_of is not None else None
    except ValueError:
        parser.error("--as-of requires an ISO 8601 timestamp with a UTC offset")
    scope = dict(days=args.days, estimated_cost_usd_per_oz=args.cost_usd)
    if args.fixture_mode:
        report = run_ablation(fixture_days(args.days), **scope, dataset_kind="synthetic_fixture")
    else:
        sealed_bar_evidence = None
        if args.sealed_bar_evidence is not None:
            sealed_bar_evidence = json.loads(args.sealed_bar_evidence.read_text(encoding="utf-8"), parse_float=Decimal)
        url = os.environ.get("DATABASE_URL")
        if not url:
            parser.error("DATABASE_URL is required for historical replay")
        target = make_url(url)
        if target.get_backend_name() == "sqlite" and target.database not in (None, ":memory:"):
            # mode=ro also prevents SQLite creating a database for a mistyped filename.
            database = target.database
            if not database.startswith("file:"):
                database = Path(database).resolve().as_uri()
            target = target.set(database=database).update_query_dict({"mode": "ro", "uri": "true"})
        engine = create_engine(target)
        try:
            with engine.connect() as connection:
                if connection.dialect.name == "postgresql":
                    connection = connection.execution_options(
                        isolation_level="REPEATABLE READ", postgresql_readonly=True
                    )
                elif connection.dialect.name == "sqlite":
                    connection.exec_driver_sql("PRAGMA query_only = ON")
                with Session(connection, autoflush=False) as db:
                    data = database_days(db, args.days, now=cutoff, sealed_bar_evidence=sealed_bar_evidence)
                    report = run_ablation(data, **scope, dataset_kind="database")
        finally:
            engine.dispose()
    root = (args.output_dir or report_storage_root()).resolve()
    destination = root / "outputs" / "intraday_plan" / args.asset / "ablation" / f"{args.days}d" / "latest.json"
    if not destination.resolve().is_relative_to(root):
        raise ValueError("report destination escapes storage root")
    payload = report.model_dump(mode="json")
    if project_intraday_payload(payload) != payload:
        raise ValueError("ablation report crosses the ADS boundary")
    write_json_atomically(destination, payload)
    print(f"{report.status} {report.reason or ''} {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
