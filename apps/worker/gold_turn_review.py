"""Carry a released research edition's chart levels into the next edition."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import isfinite
from pathlib import Path

from sqlalchemy import inspect, or_, select

from apps.analysis.snapshots.report_continuity import _resolve_local_path
from apps.features.market_data.canonical_candles import is_xauusd_compatible_row
from apps.features.research.factor_response import bound_factor_study, study_digest
from apps.features.research.turn_watch import BAR, SOURCE, freeze_turn_watch, review_turn_watch
from apps.runtime.output_disposition import is_output_purged
from apps.scheduler.market_hours import xauusd_collection_is_open
from database.models.report import ReportArtifact, ReportItem
from database.queries.warehouse_read import list_completed_warehouse_candles


def registered_turn_watch(snapshot, body_sha256):
    study = bound_factor_study(snapshot)
    watch = (study or {}).get("turn_watch")
    if watch is None:
        return {}
    return {"gold_turn_watch": watch, "gold_turn_binding": study_digest(
        [snapshot["snapshot_id"], snapshot["run_id"], body_sha256, watch])}


def _previous_watch(db, cutoff, run_id, storage_root):
    # Join the same primary Markdown that the report reader opens.
    if storage_root is None or not inspect(db.connection()).has_table(ReportItem.__tablename__):
        return None
    item, art = ReportItem, ReportArtifact
    eligible = select(item, art).join(art, art.report_id == item.report_id).where(
        item.asset == "XAUUSD", item.run_id != run_id,
        item.lifecycle_status.in_(("generated", "published", "snapshot_bound", "exported")),
        item.data_status.in_(("live", "partial", "available")),
        or_(item.family.in_(("final_report_markdown", "observation_report_markdown")),
            (item.family == "gold_macro_daily_markdown") & (item.report_metadata["delivery_mode"].as_string().in_(("scheduled_morning", "scheduled_noon")))),
        item.created_at >= cutoff - timedelta(days=7), item.created_at < cutoff, item.updated_at < cutoff,
        art.is_primary.is_(True), art.artifact_type == "analysis_md", art.storage_backend == "local_fs",
        art.created_at < cutoff, art.updated_at < cutoff, or_(art.generated_at.is_(None), art.generated_at < cutoff),
    ).order_by(item.created_at.desc(), item.report_id).limit(1)
    record = db.execute(eligible).first()
    if record is None:
        return None
    report, primary = record
    if is_output_purged(report) or is_output_purged(primary):
        return None
    meta = report.report_metadata
    watch = meta.get("gold_turn_watch")
    if not watch or not watch["levels"]:
        return None
    if study_digest([report.snapshot_id, report.run_id, primary.sha256, watch]) != meta.get("gold_turn_binding"):
        return None
    clocks = [report.created_at, report.updated_at, primary.created_at, primary.updated_at, primary.generated_at]
    available = max(t.astimezone(UTC) if t.tzinfo else t.replace(tzinfo=UTC) for t in clocks if t is not None)
    if datetime.fromisoformat(watch["as_of"]) > available:
        return None
    path = _resolve_local_path(Path(storage_root), primary.file_path)
    if path is None or sha256(path.read_bytes()).hexdigest() != primary.sha256:
        return None
    return {"report_id": report.report_id, "available_at": available.isoformat(),
            "watch": watch, "primary_sha256": primary.sha256}


def gold_turn_evidence(db, cutoff, *, run_id, storage_root):
    prior = _previous_watch(db, cutoff, run_id, storage_root)
    # Four calendar days cover the last 96 trading bars across a regular weekend.
    start = cutoff - timedelta(days=4)
    if prior:
        start = min(start, datetime.fromisoformat(prior["available_at"]) - BAR)
    rows = list_completed_warehouse_candles(
        db, asset="XAUUSD", source=SOURCE, timeframe="15m", bar_duration=BAR, as_of=cutoff,
        start_time=start, limit=7 * 96 + 2, require_loaded_by_cutoff=True,
    )
    bars, lineage = [], []
    for row in rows:
        at = row.open_time + BAR
        received = (row.source_ref or {}).get("retrieved_at")
        if (not is_xauusd_compatible_row(row) or not row.raw_path or not xauusd_collection_is_open(row.open_time)
                or row.open_time.minute % 15 or row.open_time.second or row.open_time.microsecond
                or not isinstance(received, datetime) or not at <= received <= cutoff
                or row.source_ref.get("quality_status") not in {None, "accepted", "accepted_fallback", "available", "valid", "ok", "success"}
                or not all(isfinite(v) and v > 0 for v in (row.open, row.high, row.low, row.close))
                or not row.low <= min(row.open, row.close) <= max(row.open, row.close) <= row.high):
            continue
        bars.append({"close_time": at.isoformat(), "open": row.open, "high": row.high,
                     "low": row.low, "close": row.close})
        lineage.append([at.isoformat(), row.warehouse_fact_id, row.version_sha256])
    return freeze_turn_watch(bars, cutoff), review_turn_watch(prior, bars, cutoff) if prior else None, lineage
