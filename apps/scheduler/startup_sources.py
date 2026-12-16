"""Current-window inputs for the one-shot WSL startup refresh."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from apps.collectors.fred.collector import collect_fred_series
from apps.collectors.treasury.rates import collect_treasury_rate_curves
from apps.collectors.twelvedata import TwelveDataClient
from apps.features.options.bulletin_dates import eligible_cme_bulletin_dates
from apps.monitoring.system_health import read_snapshot
from apps.scheduler import twelvedata_refresh as market
from apps.scheduler.cme_refresh import CHICAGO, last_cme_collection_window, refresh_cme_bulletin
from apps.scheduler.market_history_recovery import _require_loaded
from apps.scheduler.market_hours import NEW_YORK, xauusd_collection_is_open
from apps.scheduler.rate_publication_dates import h15_due_date, treasury_due_date
from database.models.engine import SessionLocal
from database.models.task import TaskRun, TaskStatus
from database.models.warehouse import LoadBatch, SourceDimension
from database.models.warehouse_sources import CmeOptionFact
from database.queries.data_source_status import get_data_source_status
from database.queries.task_clock import task_instant
from database.queries.warehouse_read import list_completed_warehouse_candles, list_warehouse_macro_observations

BEIJING = ZoneInfo("Asia/Shanghai")
YIELDS = ("DGS10", "DFII10")
MONITOR_UNIT = "finance-agent-system-monitor.service"


def plan_market(db, now: datetime, root: Path) -> dict:
    if not xauusd_collection_is_open(now):
        return {"status": "market_closed"}
    # Leave the normal quarter-hour dispatch its slot (including its :30s start).
    next_tick = now.replace(minute=now.minute // 15 * 15 + 1, second=30, microsecond=0)
    if abs(now - next_tick) < timedelta(seconds=30):
        return {"status": "scheduled_window"}
    cutoff = now.astimezone(UTC) - timedelta(seconds=market.PROVIDER_GRACE_SECONDS)
    current_day = now.astimezone(BEIJING).date()
    due = {}
    for interval, (frame, seconds) in market.TWELVE_DATA_INTERVALS.items():
        # The live 4h release also uses UTC boundaries. Never backfill an earlier Beijing day.
        opened = datetime.fromtimestamp((int(cutoff.timestamp()) // seconds - 1) * seconds, UTC)
        if opened.astimezone(BEIJING).date() != current_day:
            continue
        if not any(xauusd_collection_is_open(opened + timedelta(hours=h)) for h in range(0, seconds, 3600)):
            continue
        bars = list_completed_warehouse_candles(
            db, asset="XAUUSD", timeframe=frame, source=f"twelvedata_xauusd_{frame}",
            start_time=opened, end_time=opened + timedelta(seconds=seconds), as_of=now,
            bar_duration=timedelta(seconds=seconds), limit=1, require_loaded_by_cutoff=True,
        )
        if not bars or bars[0].open_time != opened:
            due[interval] = opened.isoformat()
    if not due:
        return {"status": "current"}
    # The active release records attempted_at on a rejected provider request.
    row = get_data_source_status(db, market.TWELVE_DATA_SOURCE_KEY)
    metadata = (row.source_metadata or {}) if row else {}
    intervals = metadata.get("intervals", {})
    if market._minute_quota_exhausted(db, now) or any(
        info.get("credits_left") == 0 and info.get("attempted_at")
        and datetime.fromisoformat(info["attempted_at"]).replace(second=0, microsecond=0)
        == now.replace(second=0, microsecond=0) for info in intervals.values()
    ):
        return {"status": "quota_exhausted"}
    # Count archived attempts (including errors), not just successful inserts.
    archive = root / "raw/market/twelvedata" / now.astimezone(UTC).date().isoformat()
    remaining = metadata.get("daily_request_budget", 800) - sum(1 for _ in archive.glob("*.json"))
    if remaining <= 0:
        return {"status": "quota_exhausted"}
    plan = {"status": "due", "targets": due, "request_limit": remaining}
    # Respect the live release's 1h cooldown for unscheduled 4h requests.
    four_hour = intervals.get("4h", {})
    attempted = market._parse_datetime(four_hour.get("attempted_at") or four_hour.get("retrieved_at"))
    if "4h" in due and attempted and now - attempted < timedelta(hours=1):
        plan["deferred"] = {"4h": "four_hour_cooldown"}
    return plan


def collect_bar(root: Path, interval: str, target: str, run_id: str) -> dict:
    frame, seconds = market.TWELVE_DATA_INTERVALS[interval]
    opened = datetime.fromisoformat(target)
    result = TwelveDataClient(storage_root=root).fetch_time_series(
        interval=interval, outputsize=1, end_at=opened + timedelta(seconds=seconds - 1),
    )
    bars = [bar for bar in result.candles if bar.open_time == opened]
    if not bars:
        return {"status": "provider_pending", "credits_left": result.credits_left}
    with SessionLocal.begin() as db:
        receipt, fallback, comparison = market.persist_twelvedata_bars(
            db, timeframe=frame, bars=bars, result=result, storage_root=root, primary_limit=20,
        )
        _require_loaded(receipt, len(bars))
        if not receipt["raw_ready"] or receipt["rejected"]:
            raise ValueError("DWD_CANDLE_INCOMPLETE")
        summary = dict(status="ok", run_id=run_id, timeframe=frame, interval=interval, persisted=len(bars),
                       request_count=1, retrieved_at=result.retrieved_at.isoformat(), raw_path=result.raw_path,
                       latest_closed_open_time=target, expected_open_time=target, warehouse=receipt,
                       fallback_count=len(fallback), fallback_open_times=fallback,
                       comparison=market._comparison_summary(comparison),
                       credit_scope="minute", credits_left=result.credits_left, credits_used=result.credits_used)
        summary["diagnostics_path"] = market._archive_diagnostics(root, summary, collected_at=result.retrieved_at)
        market._record_status(db, summary=summary, collected_at=result.retrieved_at)
    return {"status": "ok", "credits_left": result.credits_left, "batches": receipt["load_batch_ids"]}


def plan_cme(db, now: datetime, root: Path) -> dict:
    from apps.analysis.options.settlement_publication import read_settlement_metrics
    from apps.features.options.verified_open_interest import verified_open_interest
    from apps.worker.pipelines.cme_archive import DEFAULT_SECTION_FILE, collected_bulletin
    from database.queries.cme_readmodel import read_cme_published_document

    local = now.astimezone(CHICAGO)
    window = last_cme_collection_window(now).astimezone(CHICAGO)
    sessions = eligible_cme_bulletin_dates(local.date())
    if window.date() != local.date() or local.date() not in sessions:
        return {"status": "outside_publication_window"}
    if len(sessions) != 2:
        return {"status": "calendar_unavailable"}
    if local.hour in {0, 1, 10, 11} and local.minute == 15:
        return {"status": "scheduled_window"}
    trade_date = sessions[-1]
    phase = "FINAL" if window.hour == 10 else "PRELIMINARY"
    query = (select(CmeOptionFact.id)
             .join(SourceDimension, SourceDimension.id == CmeOptionFact.source_id)
             .join(LoadBatch, LoadBatch.id == CmeOptionFact.batch_id)
             .where(SourceDimension.source_key == "cme_daily_bulletin", CmeOptionFact.product_code == "OG",
                    CmeOptionFact.trade_date == trade_date, CmeOptionFact.retrieved_at <= now,
                    LoadBatch.status == "loaded", LoadBatch.load_time <= now, LoadBatch.rejected == 0,
                    LoadBatch.error_code.is_(None)))
    if phase == "FINAL":
        query = query.where(CmeOptionFact.version_type == "FINAL")
    if db.scalar(query.limit(1)) is not None:
        raw = collected_bulletin(db, root, DEFAULT_SECTION_FILE, now)
        if raw and raw.report_date == trade_date.isoformat():
            interest = verified_open_interest(db, now)
            if not interest or interest["source_sha256"] != raw.sha256:
                return {"status": "unconfirmed"}
            saved = read_cme_published_document(db, kind="snapshot", trade_date=raw.report_date)
            if saved.status == "available" and read_settlement_metrics(root, interest, now):
                inputs = saved.content["data_source"]["input_snapshot_ids"]
                if isinstance(inputs, dict) and inputs.get("raw_file_sha256") == raw.sha256:
                    return {"status": "current"}
            return {"status": "due", "targets": {"cme_structure": raw.report_date}}
    return {"status": "due", "targets": {phase: trade_date.isoformat()}}


def collect_cme(root: Path, phase: str, target: str, now: datetime) -> dict:
    from apps.analysis.options.settlement_publication import publish_settlement_metrics
    from apps.worker.pipelines.cme_archive import DEFAULT_SECTION_FILE, collected_bulletin
    from scripts.run_cme_settlement import publish_structure

    receipt = {}
    if phase != "cme_structure":
        receipt = refresh_cme_bulletin(storage_root=root, now=now, catch_up=True,
                                      expected_trade_date=date.fromisoformat(target), require_final=phase == "FINAL")
        if receipt["status"] != "collected":
            return {"status": receipt["status"], "trade_date": receipt.get("trade_date")}
    with SessionLocal() as db:
        raw = collected_bulletin(db, root, DEFAULT_SECTION_FILE, datetime.now(UTC))
    if not raw or raw.report_date != target or (receipt and receipt["sha256"] != raw.sha256):
        raise ValueError("CME_STARTUP_EDITION_MISMATCH")
    settlement, _ = publish_settlement_metrics(root, raw)
    structure = publish_structure(root, raw)
    return {"status": "ok", "collection_id": receipt.get("run_id"), "edition": settlement["phase"],
            "trade_date": raw.report_date, "source_sha256": raw.sha256, "structure": structure}


def plan_yields(db, now: datetime) -> dict:
    ny_day = now.astimezone(NEW_YORK).date()
    due = {}
    for source, day in (("treasury_rates", treasury_due_date(now)), ("fred", h15_due_date(now))):
        dates = []
        for symbol in YIELDS:
            rows = list_warehouse_macro_observations(
                db, symbol=symbol, source_key=source, start_date=day, end_date=ny_day, as_of=now,
                require_loaded_by_cutoff=True,
            )
            dates.append({row.observation_date for row in rows if row.value is not None})
        if not set.intersection(*dates):
            due[source] = day.isoformat()
    return {"status": "due", "targets": due} if due else {"status": "current"}


def collect_yields(root: Path, source: str, target: str, now: datetime, run_id: str) -> dict:
    from apps.worker.pipelines.macro import persist_macro_points

    collect = {"treasury_rates": collect_treasury_rate_curves, "fred": collect_fred_series}[source]
    today = now.astimezone(NEW_YORK).date().isoformat()
    data = collect(storage_root=root, retrieved_date=today, symbols=YIELDS)
    # FRED also returns a series history. Persist just one current, aligned nominal/real pair.
    dates = set.intersection(*({p.date for p in data.points if p.symbol == symbol and target <= p.date <= today}
                               for symbol in YIELDS))
    if not dates:
        return {"status": "provider_pending" if data.points else "unavailable"}
    observed = max(dates)
    points = [p for p in data.points if p.date == observed]
    with SessionLocal.begin() as db:
        loaded, _ = persist_macro_points(db, storage_root=root, all_points=points,
                                         all_refs=data.source_refs, run_id=run_id)
        receipt = db.info["macro_warehouse_ingestion"]
        _require_loaded(receipt, len(points))
        if loaded != len(YIELDS) or not receipt["raw_ready"] or receipt["rejected"]:
            raise ValueError("DWD_YIELDS_INCOMPLETE")
    return {"status": "ok", "date": observed, "batches": receipt["load_batch_ids"]}


def plan_news(db, now: datetime) -> dict:
    local = now.astimezone(BEIJING)
    slot = local.replace(hour=local.hour // 4 * 4, minute=0, second=0, microsecond=0)
    if local - slot < timedelta(minutes=2) or slot + timedelta(hours=4) - local <= timedelta(minutes=10):
        return {"status": "scheduled_window"}
    started = task_instant(db, TaskRun.started_at)
    if db.scalar(select(TaskRun.id).where(
        TaskRun.task_type.in_(("news_refresh", "startup_news")),
        started.between(slot.astimezone(UTC), now),
        TaskRun.status.in_((TaskStatus.success, TaskStatus.partial_success)),
    ).limit(1)):
        return {"status": "current"}
    # A crashed process may leave yesterday's TaskRun marked running. Do not
    # overwrite it or assume it stopped just because its heartbeat is old.
    open_runs = db.execute(select(TaskRun.id, (started >= slot.astimezone(UTC)).label("recent")).where(
        TaskRun.task_type.in_(("news_refresh", "premarket")),
        TaskRun.status.in_((TaskStatus.pending, TaskStatus.running)),
    )).all()
    if open_runs:
        if any(r.recent is not False for r in open_runs):
            return {"status": "in_flight"}
        ids = {str(r.id) for r in open_runs}
        response = httpx.post(
            os.getenv("DAGSTER_GRAPHQL_URL", "http://127.0.0.1:3333/graphql"),
            json={"query": """query CheckRuns($ids: [String]) {
                runsOrError(filter: {runIds: $ids}) { ... on Runs { results { runId status } } }
            }""", "variables": {"ids": sorted(ids)}}, timeout=3, trust_env=False,
        )
        response.raise_for_status()
        data = response.json()
        if data.get("errors"):
            raise ValueError("dagster_runs_unavailable")
        results = data["data"]["runsOrError"]["results"]
        if any(r["status"] not in {"FAILURE", "CANCELED", "SUCCESS"} for r in results):
            return {"status": "in_flight"}
        if {r["runId"] for r in results} != ids:
            return {"status": "unconfirmed"}
    return {"status": "due", "targets": {"news_collect": slot.isoformat(), "news_feature": slot.isoformat()}}


def plan_feed(db, job, root, now):
    """Honor the existing collectors' own polling intervals and scheduled windows."""
    if db.scalar(select(TaskRun.id).where(
        TaskRun.task_type == f"{job}_refresh",
        TaskRun.status.in_((TaskStatus.pending, TaskStatus.running)),
    ).limit(1)):
        return {"status": "in_flight"}
    if job == "fedwatch":
        from apps.worker.fedwatch import fedwatch_settings
        from database.queries.warehouse_fedwatch import get_latest_fedwatch_attempt

        latest = get_latest_fedwatch_attempt(db, as_of=now.isoformat())
        if latest:
            last = datetime.fromisoformat(latest["collected_at"])
            if now - last < timedelta(minutes=fedwatch_settings()["poll_interval_minutes"]):
                return {"status": "current" if latest["parse_status"] == "ok" else "cooldown"}
        # The morning pipeline already runs this collector.
        local = now.astimezone(BEIJING)
        if local.hour == 8 and 20 <= local.minute <= 40:
            return {"status": "scheduled_window"}
    else:
        from apps.worker.market_odds import refresh_polymarket_market_odds

        preview = refresh_polymarket_market_odds(db, storage_root=root, now=now, dry_run=True)
        if not preview["due"]:
            return {"status": "current"}
        interval_hours = max(1, preview["poll_interval_minutes"] // 60)
        if now.hour % interval_hours == 0 and 10 <= now.minute <= 16:
            return {"status": "scheduled_window"}
    return {"status": "due"}


def run_feed(db, job, root):
    """Both Dagster workers own their TaskRun and persist before network I/O."""
    if job == "fedwatch":
        from dagster_finance.jobs.fedwatch_job import run_fedwatch_refresh

        result = run_fedwatch_refresh(db, storage_root=root)
        status = "success" if result["source_health"]["status"] == "fresh" else "partial_success"
    else:
        from dagster_finance.jobs.market_odds_job import run_market_odds_refresh

        result = run_market_odds_refresh(db, storage_root=root)
        status = {"ok": "success", "partial": "partial_success", "skipped": "current"}.get(result["status"], "failed")
    return {"status": status, "run_id": result["task_run_id"], "snapshot_id": result.get("snapshot_id")}


def plan_monitor(root: Path, now: datetime) -> dict:
    try:
        snapshot = read_snapshot(root, "system_monitor")
    except FileNotFoundError:
        snapshot = None
    if snapshot and timedelta(0) <= now - datetime.fromisoformat(snapshot["checked_at"]) < timedelta(hours=1):
        return {"status": "current", "health": snapshot["status"]}
    return {"status": "due", "targets": {"system_monitor": now.isoformat()}}


def collect_monitor(root: Path, now: datetime) -> dict:
    # systemd coalesces a simultaneous activation of this exact oneshot service.
    subprocess.run(["systemctl", "--user", "start", MONITOR_UNIT], check=True, timeout=120)
    report = read_snapshot(root, "system_monitor")
    if datetime.fromisoformat(report["checked_at"]) < now:
        return {"status": "stale_monitor"}
    return {"status": "ok", "health": report["status"], "checked_at": report["checked_at"]}
