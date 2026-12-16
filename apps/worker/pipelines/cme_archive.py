"""Reuse the independent PG64 collector's verified receipt within its publication window."""

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.collectors.cme.downloader import (
    DEFAULT_SECTION_FILE, CmeRawFile, build_daily_bulletin_url, bulletin_archive_path, extract_report_date_from_pdf,
)
from apps.scheduler.cme_refresh import last_cme_collection_window
from database.models.raw_source import RawSourceFile, RawSourceLoad, RawSourceLoadBatch


def bulletin_source_refs(state) -> list[dict]:
    """Carry acquisition time only from the bulletin used by the selected structure."""
    snapshot = getattr(state, "snapshot_dict", None) or {}
    if snapshot.get("selected_source_refs"):
        return list(snapshot["selected_source_refs"])
    raw = getattr(state, "raw_file", None)
    selected = getattr(state, "selected_source_refs", None) or []
    source = snapshot.get("data_source") or {}
    inputs = source.get("input_snapshot_ids") or {}
    expected = inputs.get("raw_file_sha256") if isinstance(inputs, dict) else None
    if raw is None or (expected and getattr(raw, "sha256", None) != expected):
        # A PRELIM retry can be answered by the frozen FINAL facts.
        return [r for r in selected if not expected or r["sha256"] == expected]
    ref = {"source": "cme_daily_bulletin"}
    for name in ("source_url", "raw_path", "sha256", "report_date", "retrieved_at"):
        value = getattr(raw, name, None)
        if value is not None:
            ref[name] = value
    return [ref]


def collected_bulletin(db: Session, root: Path, section_file: str, cutoff: datetime) -> CmeRawFile | None:
    if section_file != DEFAULT_SECTION_FILE:
        return None
    window = last_cme_collection_window(cutoff)
    candidates = []
    directory = root / "monitoring" / "cme_collection"
    for path in directory.glob("????????-????-????-????-????????????.json"):
        # An original receipt is written after acquisition. Its mtime only narrows
        # the scan; the producer's recorded instant determines window membership.
        if path.stat().st_mtime < window.timestamp():
            continue
        digest_record = json.loads(path.read_bytes())
        if digest_record["run_id"] != path.stem:
            raise ValueError("CME_ARCHIVE_RECEIPT_ID_MISMATCH")
        checked = datetime.fromisoformat(digest_record["collected_at"])
        if window <= checked <= cutoff:
            candidates.append((checked, path.stem, digest_record))
    if not candidates:
        return None
    receipt = max(candidates, key=lambda item: item[:2])[2]
    warehouse = receipt.get("warehouse") or {}
    if (receipt.get("version_type") not in {"PRELIMINARY", "FINAL"} or
            warehouse.get("status") != "loaded" or warehouse.get("raw_ready", 0) < 1 or warehouse.get("raw_blocked")):
        return None
    report_date = receipt["trade_date"]
    relative = bulletin_archive_path(section_file, report_date, receipt["sha256"])
    path = (root / relative).resolve()
    if receipt["raw_path"] != relative.as_posix() or not path.is_relative_to(root.resolve()):
        raise ValueError("CME_ARCHIVE_RECEIPT_PATH_MISMATCH")
    # Bind the original load and acquisition clock. A subsequent parser edition
    # can change the current ODS row count without changing the acquired PDF.
    row = db.scalar(
        select(RawSourceFile)
        .join(RawSourceLoad, RawSourceLoad.raw_file_id == RawSourceFile.id)
        .join(RawSourceLoadBatch, RawSourceLoadBatch.load_id == RawSourceLoad.id)
        .where(
            RawSourceFile.storage_root == str(root.resolve()), RawSourceFile.raw_path == relative.as_posix(),
            RawSourceFile.source_key == "cme_daily_bulletin", RawSourceFile.source_url == build_daily_bulletin_url(),
            RawSourceFile.sha256 == receipt["sha256"], RawSourceFile.state == "loaded",
            RawSourceFile.collected_at <= cutoff, RawSourceLoad.completed_at <= cutoff,
            RawSourceLoad.dataset == "cme-options", RawSourceLoad.status == "completed",
            RawSourceLoad.expected_records == receipt["total_rows"], RawSourceLoad.loaded_records == receipt["total_rows"],
            RawSourceLoad.loaded_records > 0, RawSourceLoad.rejected_records == 0,
            RawSourceLoadBatch.batch_id.in_(warehouse["load_batch_ids"]),
        )
        .order_by(RawSourceFile.collected_at, RawSourceFile.id).limit(1)
    )
    if row is None:
        return None
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    if len(raw) != row.byte_size or sha256(raw).hexdigest() != row.sha256 or extract_report_date_from_pdf(raw) != report_date:
        raise ValueError("CME_ARCHIVE_RECEIPT_CONTENT_MISMATCH")
    return CmeRawFile(
        source="cme", section=section_file, source_url=row.source_url, raw_path=relative.as_posix(),
        sha256=row.sha256, report_date=report_date, bytes=row.byte_size,
        retrieved_at=row.collected_at.isoformat(), date_source="pdf",
    )
