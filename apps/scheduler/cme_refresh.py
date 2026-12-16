"""Independent CME PG64 acquisition and ingestion, without research execution."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from apps.collectors.cme.downloader import DEFAULT_SECTION_FILE, download_cme_pdf
from apps.data_layer.collection_ingestion import ingest_collection_records, warehouse_availability
from apps.parsers.cme.pdf_parser import parse_pg64_pdf
from apps.scheduler.collection_lock import collection_lock
from database.models.engine import SessionLocal
from database.queries.cme import ingest_cme_parse_result
from database.queries.data_source_status import get_data_source_status, upsert_data_source_status

CHICAGO = ZoneInfo("America/Chicago")
PUBLICATION_WINDOWS = (0, 10)
PUBLICATION_HOURS = {hour + attempt for hour in PUBLICATION_WINDOWS for attempt in (0, 1)}


def cme_collection_lock(root: Path):
    """Share the collector's nonblocking lock with the weekly catch-up."""
    return collection_lock(root, "cme_collection")


def last_cme_collection_window(at: datetime) -> datetime:
    """Start of the latest scheduled publication check; its bounded retry belongs to the same window."""
    if at.utcoffset() is None:
        raise ValueError("collection clock must include a timezone")
    local = at.astimezone(CHICAGO)
    day = local.date()
    while True:
        if day.weekday() < 5:
            for hour in reversed(PUBLICATION_WINDOWS):
                opening = datetime.combine(day, time(hour, 15), CHICAGO)
                if opening <= local:
                    return opening.astimezone(UTC)
        day -= timedelta(days=1)


def cme_collection_is_due(at: datetime) -> bool:
    """Weekday preliminary/final windows plus one bounded retry for each.

    CME publishes around 00:00 and 10:00 Chicago time on the next business
    day. Collect at :15, retry once an hour later, and never poll weekends.
    This follows publication time rather than the gold trading-session clock.
    https://www.cmegroup.com/market-data/daily-bulletin.html
    """
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("collection clock must include a timezone")
    local = at.astimezone(CHICAGO)
    return local.weekday() < 5 and local.hour in PUBLICATION_HOURS and local.minute == 15


def refresh_cme_bulletin(
    *, storage_root: Path | str = "storage", now: datetime | None = None, catch_up: bool = False,
    expected_trade_date: date | None = None, require_final: bool = False,
) -> dict:
    collected_at = now or datetime.now(UTC)
    if not catch_up and not cme_collection_is_due(collected_at):
        return {"status": "outside_publication_window", "request_count": 0, "research_triggered": False}
    root = Path(storage_root).resolve()
    run_id = str(uuid4())
    raw = download_cme_pdf(storage_root=root, max_attempts=1)
    if expected_trade_date is not None and raw.report_date != expected_trade_date.isoformat():
        return {"status": "awaiting_bulletin", "trade_date": raw.report_date, "research_triggered": False}
    pdf_path = root / raw.raw_path
    parsed = parse_pg64_pdf(pdf_path, product="OG")
    if (
        raw.date_source != "pdf"
        or parsed.trade_date != raw.report_date
        or date.fromisoformat(parsed.trade_date) > collected_at.astimezone(CHICAGO).date()
        or parsed.status not in {"PRELIMINARY", "FINAL"}
        or not parsed.detail_rows
    ):
        raise ValueError("CME_BULLETIN_IDENTITY_INVALID")
    if require_final and parsed.status != "FINAL":
        return {"status": "awaiting_final", "trade_date": parsed.trade_date, "research_triggered": False}

    # A content-addressed parse archive retains both PRELIMINARY and FINAL.
    parsed_path = root / "parsed" / "cme" / parsed.trade_date / raw.sha256 / "OG_detail.json"
    parsed_path.parent.mkdir(parents=True, exist_ok=True)
    content = parsed.to_json() + "\n"
    try:
        with parsed_path.open("x", encoding="utf-8") as stream:
            stream.write(content)
    except FileExistsError:
        if parsed_path.read_text(encoding="utf-8") != content:
            raise ValueError("CME_PARSE_ARCHIVE_CONFLICT") from None

    with SessionLocal() as session:
        if warehouse_availability(session)["status"] != "ready":
            raise RuntimeError("DWD_CME_SCHEMA_UNAVAILABLE")
        ingest = ingest_cme_parse_result(
            session, raw_pdf_path=pdf_path, parse_result=parsed,
            source_url=raw.source_url, section=Path(DEFAULT_SECTION_FILE).stem,
        )
        warehouse = ingest_collection_records(
            session, "cme-options", record_ids=[ingest.raw_file_id], storage_root=root,
            raw_sources=[{
                "raw_path": raw.raw_path, "source_key": "cme_daily_bulletin", "source_url": raw.source_url,
                "collected_at": raw.retrieved_at, "sha256": raw.sha256, "expected_records": ingest.total_rows,
            }],
        )
        # Missing typed rows or source receipts roll back the whole ingest.
        if warehouse.get("status") != "loaded" or warehouse.get("raw_blocked") or warehouse.get("raw_ready", 0) < 1:
            raise RuntimeError("DWD_CME_COLLECTION_NOT_LOADED")
        summary = {
            "status": "collected", "run_id": run_id, "collected_at": collected_at.isoformat(),
            "trade_date": parsed.trade_date, "version_type": parsed.status, "catch_up": catch_up,
            "raw_path": raw.raw_path, "sha256": raw.sha256,
            "parsed_path": parsed_path.relative_to(root).as_posix(),
            "inserted_rows": ingest.inserted_rows, "existing_rows": ingest.existing_rows,
            "total_rows": ingest.total_rows, "warnings_count": len(parsed.warnings),
            "warehouse": warehouse, "research_triggered": False,
        }
        prior_status = get_data_source_status(session, "cme_daily_bulletin")
        metadata = dict(prior_status.source_metadata or {}) if prior_status else {}
        metadata.update({"collection_only": True, "latest_collection": summary})
        upsert_data_source_status(session, {
            "source_key": "cme_daily_bulletin", "source_name": "CME Daily Bulletin PG64",
            "source_group": "cme", "source_type": "official_bulletin", "access_method": "pdf",
            "configured": True, "raw_ingested": True, "parsed": True, "analysis_ready": False,
            "latest_raw_time": datetime.fromisoformat(raw.retrieved_at), "latest_parsed_time": collected_at,
            "latest_snapshot_id": None, "row_count": ingest.total_rows,
            "status": "ok" if parsed.status == "FINAL" else "degraded",
            "error_message": None, "last_run_id": run_id,
            "source_metadata": metadata,
        })
        session.commit()

    directory = root / "monitoring" / "cme_collection"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{run_id}.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
