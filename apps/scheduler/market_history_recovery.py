"""Repair recent completed provider bars missed while the host was offline."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

from apps.collectors.technical.spot_history import collect_spot_history
from apps.collectors.twelvedata import TwelveDataClient, TwelveDataQuotaError
from apps.governance.artifact_io import write_json_atomically
from apps.scheduler.market_hours import xauusd_collection_is_open
from apps.scheduler.twelvedata_refresh import (
    PROVIDER_GRACE_SECONDS, _minute_quota_exhausted, _twelvedata_dispatch_lock,
    persist_twelvedata_bars,
)
from database.models.engine import SessionLocal
from database.queries.warehouse_read import (
    list_completed_warehouse_candles, list_warehouse_macro_observations,
)

DAY = timedelta(days=1)
FIVE_MINUTES = timedelta(minutes=5)
DAILY_SOURCE = "twelvedata_xauusd_daily"
logger = logging.getLogger(__name__)


class HistoryRecoveryError(RuntimeError):
    """A recovery failure with a safe operator-facing reason."""


def completed_history_window(now: datetime) -> tuple[set[datetime], set[datetime]]:
    """Two 23-hour trading sessions of 5m bars, plus five completed weekday closes."""
    if now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    before = now.astimezone(UTC) - timedelta(seconds=PROVIDER_GRACE_SECONDS)
    latest = before.replace(minute=before.minute // 5 * 5, second=0, microsecond=0)
    intraday = set()
    while len(intraday) < 2 * 23 * 12:
        latest -= FIVE_MINUTES
        if xauusd_collection_is_open(latest):
            intraday.add(latest)
    day = datetime.combine(before.date(), time.min, tzinfo=UTC)
    daily = set()
    while len(daily) < 5:
        day -= DAY
        if day.weekday() < 5:
            daily.add(day)
    return intraday, daily


def _stored_candles(session, opens, *, timeframe, source, duration, now):
    rows = list_completed_warehouse_candles(
        session, asset="XAUUSD", timeframe=timeframe, source=source, as_of=now,
        bar_duration=duration, start_time=min(opens), end_time=max(opens) + duration,
        limit=int((max(opens) - min(opens)) / duration) + 1,
    )
    return {row.open_time: row.close for row in rows}


def _missing_coverage(session, now):
    intraday, daily = completed_history_window(now)
    short_bars = _stored_candles(session, intraday, timeframe="5m", source="twelvedata_xauusd_5m",
                                 duration=FIVE_MINUTES, now=now)
    day_bars = _stored_candles(session, daily, timeframe="1d", source=DAILY_SOURCE, duration=DAY, now=now)
    points = list_warehouse_macro_observations(
        session, source_key=DAILY_SOURCE, symbol="XAUUSD", start_date=min(daily).date(),
        end_date=max(daily).date(), as_of=now, limit=(max(daily) - min(daily)).days + 1,
    )
    closes = {datetime.combine(row.observation_date, time.min, tzinfo=UTC): row.value
              for row in points if row.value is not None}
    return {"5m": intraday - short_bars.keys(), "1d": daily - (day_bars.keys() & closes.keys())}, day_bars, closes


def _require_loaded(receipt, expected):
    if receipt.get("status") != "loaded" or receipt.get("processed") != expected or receipt.get("raw_blocked"):
        raise HistoryRecoveryError(f"warehouse did not load {expected} records: {receipt.get('error_codes')}")


def _recover_intraday(root, missing):
    last = max(missing)
    size = int((last - min(missing)) / FIVE_MINUTES) + 2
    result = TwelveDataClient(storage_root=root).fetch_time_series(
        interval="5min", outputsize=size, end_at=last + FIVE_MINUTES - timedelta(seconds=1),
    )
    bars = [bar for bar in result.candles if bar.open_time in missing]
    if bars:
        with SessionLocal.begin() as session:
            receipt, _, _ = persist_twelvedata_bars(
                session, timeframe="5m", bars=bars, result=result, storage_root=root,
                primary_limit=int((result.retrieved_at - min(missing)) / FIVE_MINUTES) + 1,
            )
            _require_loaded(receipt, len(bars))
    return {bar.open_time for bar in bars}, result.credits_left


def _recover_daily(root, missing, day_bars, closes):
    from apps.worker.pipelines.macro import _persist_daily_spot_bars, persist_macro_points

    last = max(missing)
    history = collect_spot_history(
        retrieved_date=last.date().isoformat(), storage_root=root,
        daily_end_at=last + DAY - timedelta(seconds=1),
    )
    ref = history.source_refs[0]
    if ref.get("error_type") == "TwelveDataQuotaError":
        raise TwelveDataQuotaError("history quota exhausted")
    if ref.get("error_type"):
        raise HistoryRecoveryError(f"daily history failed: {ref['error_type']}")
    bars = [bar for bar in history.daily_bars if bar.open_time in missing]
    for bar in bars:
        if any(bar.open_time in stored and stored[bar.open_time] != bar.close for stored in (day_bars, closes)):
            raise HistoryRecoveryError(f"provider close conflicts with stored close on {bar.open_time.date()}")
    missing_bars = [bar for bar in bars if bar.open_time not in day_bars]
    missing_dates = {bar.open_time.date().isoformat() for bar in bars if bar.open_time not in closes}
    points = [point for point in history.points if point.date in missing_dates]
    with SessionLocal.begin() as session:
        if missing_bars:
            receipt = _persist_daily_spot_bars(session, missing_bars, history.daily_bar_ref, storage_root=root)
            _require_loaded(receipt, len(missing_bars))
        if missing_dates:
            persist_macro_points(session, storage_root=root, all_points=points,
                                 all_refs=history.source_refs, run_id=None)
            _require_loaded(session.info["macro_warehouse_ingestion"], len(missing_dates))
    return {bar.open_time for bar in bars}, history.daily_bar_ref.get("credits_left")


def reconcile_history(storage_root: Path, *, dry_run: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    retry_file = storage_root / "monitoring" / "market_history_recovery" / "provider_gaps.json"
    with _twelvedata_dispatch_lock() as acquired:
        if not acquired:
            return {"status": "dispatch_busy", "requests": 0}
        with SessionLocal() as session:
            missing, day_bars, closes = _missing_coverage(session, now)
            quota_exhausted = _minute_quota_exhausted(session, now)
        conflicts = sorted(t.date().isoformat() for t in day_bars.keys() & closes.keys() if day_bars[t] != closes[t])
        previous = json.loads(retry_file.read_text()) if retry_file.exists() else {}
        retries = {}
        results = {}
        requests = 0
        failed = bool(conflicts)
        for frame, gaps in missing.items():
            old = previous.get(frame, {})
            deferred = {item for item in gaps if item.isoformat() in old
                        and datetime.fromisoformat(old[item.isoformat()]) > now}
            pending = gaps - deferred
            retries[frame] = {item.isoformat(): old[item.isoformat()] for item in deferred}
            info = results[frame] = {
                "missing": len(gaps), "provider_wait": len(deferred), "recovered": 0,
                "first_missing": min(gaps).isoformat() if gaps else None,
                "last_missing": max(gaps).isoformat() if gaps else None,
            }
            if frame == "1d" and conflicts:
                info["conflicting_closes"] = conflicts
            if dry_run or not pending:
                continue
            if quota_exhausted:
                info["error"] = "minute_quota_exhausted"
                failed = True
                continue
            requests += 1
            try:
                if frame == "5m":
                    recovered, credits = _recover_intraday(storage_root, pending)
                else:
                    recovered, credits = _recover_daily(storage_root, pending, day_bars, closes)
            except Exception as exc:
                # The frame transaction rolls back. The other frame can still advance.
                # Record the exception class in the public service journal, never provider credentials.
                info["error"] = str(exc) if isinstance(exc, HistoryRecoveryError) else type(exc).__name__
                logger.error("XAUUSD historical %s recovery failed (%s)", frame, info["error"])
                quota_exhausted = isinstance(exc, TwelveDataQuotaError)
                failed = True
                continue
            quota_exhausted = credits == 0
            unavailable = pending - recovered
            retries[frame].update({item.isoformat(): (now + DAY).isoformat() for item in unavailable})
            info["recovered"] = len(recovered)
            info["provider_wait"] += len(unavailable)
        if not dry_run and (any(retries.values()) or previous) and retries != previous:
            write_json_atomically(retry_file, retries)
        status = "dry_run" if dry_run else "failed" if failed else "provider_pending" if any(retries.values()) else "ok"
        return {"status": status, "requests": requests, "intervals": results}
