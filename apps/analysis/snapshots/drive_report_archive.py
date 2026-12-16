"""Read a private mirror of Drive raw bytes and files.get metadata.

Layout under the caller's prior_report_root:
drive_reports/{daily,weekly}/<manifest Drive ID>/ holds the original named
Markdown and publish manifest. drive_metadata.json records both Drive titles.
"""
import json
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path


DRIVE_BASIS = "drive_report_and_publish_manifest_revision"


class ArchiveRejected(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise ArchiveRejected(reason)


def _instant(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ArchiveRejected("drive_archive_invalid_timestamp") from exc
    _require(parsed.tzinfo is not None, "drive_archive_invalid_timestamp")
    return parsed.astimezone(timezone.utc)


def _read(root, path, limit):
    path = path.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ArchiveRejected("artifact_missing_or_storage_escape")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) <= limit, "body_oversized")
    return data


def read_drive_context(root: Path, cadence: str, manifest_id: str, max_bytes: int, *, frozen_artifact_ref=None):
    """Prove identity, intact body, research eligibility and revision availability."""
    _require(cadence in {"daily", "weekly"} and isinstance(manifest_id, str) and manifest_id not in {"", ".", ".."}
             and Path(manifest_id).name == manifest_id, "drive_manifest_identity_mismatch")
    root = root.resolve()
    folder = root / "drive_reports" / cadence / manifest_id
    try:
        receipt_bytes = _read(root, folder / "drive_metadata.json", 64_000)
        receipt = json.loads(receipt_bytes)
        report, record = receipt["report"], receipt["manifest"]
        for title in (report["title"], record["title"]):
            _require(isinstance(title, str) and Path(title).name == title and title not in {"", ".", ".."},
                     "drive_manifest_identity_mismatch")
        report_path, manifest_path = folder / report["title"], folder / record["title"]
        legacy_report = folder / "report.md"
        if (frozen_artifact_ref == str(legacy_report.relative_to(root))
                or (not report_path.exists() and not manifest_path.exists())):
            report_path, manifest_path = legacy_report, folder / "manifest.json"
        manifest_bytes = _read(root, manifest_path, 256_000)
        manifest = json.loads(manifest_bytes)
        raw = _read(root, report_path, max_bytes)
        body = raw.decode("utf-8")
        _require(body.strip(), "body_empty")
        report_type = f"gold_macro_{cadence}"
        _require(manifest["report_type"] == report_type and manifest["producer"] == "ChatGPT"
                 and manifest["schema_version"] == "1.0" and manifest["publish_status"] == "complete"
                 and not manifest.get("pending_uploads"), "drive_manifest_not_complete")
        if cadence == "daily":
            eligible = manifest["quality_bounds"]["report_eligible"]
            entries, role = manifest["files"], "main_report"
            parent = manifest["destination"]["month_folder_id"]
            cutoff_value = manifest["as_of"]
            trade_date = manifest["report_date"]
        else:
            eligible = manifest["quality_bounds"]["formal_report_usable"]
            entries, role = manifest["deliverables"], "complete_markdown_report"
            cutoff_value = manifest["as_of"]["research_cutoff"]
            trade_date = manifest["as_of"]["market_close_date"]
        _require(eligible is True, "drive_report_ineligible")
        main_entries = [entry for entry in entries if entry["role"] == role]
        _require(len(main_entries) == 1, "primary_main_markdown_not_unique")
        main = main_entries[0]
        digest = sha256(raw).hexdigest()
        if cadence == "daily":
            file_id = main["drive_id"]
            readback = (main["exact_byte_match"] is True and main["remote_readback_sha256"] == digest
                        and main["remote_readback_bytes"] == len(raw))
        else:
            file_id, parent = main["google_drive_file_id"], main["google_drive_parent_id"]
            readback = main["remote_raw_byte_readback"] is True
        _require(readback and main["sha256"] == digest and main["bytes"] == len(raw),
                 "drive_report_readback_mismatch")
        name = main["name"]
        _require(isinstance(file_id, str) and file_id and report["id"] == file_id
                 and file_id != manifest_id and record["id"] == manifest_id
                 and name.endswith(".md") and name == report["title"] == manifest["source_report"]["name"]
                 and record["title"] == name[:-3] + "__publish.json"
                 and parent and report["parent_ids"] == record["parent_ids"] == [parent]
                 and main["mime_type"] == report["mime_type"] == "text/markdown"
                 and record["mime_type"] == "application/json" and int(record["size"]) == len(manifest_bytes)
                 and int(report["size"]) == len(raw), "drive_manifest_identity_mismatch")
        actual, generated, published = map(_instant, (cutoff_value, manifest["generated_at"], manifest["published_at"]))
        _require(actual <= generated <= published, "drive_report_time_order_invalid")
        available = published
        for meta in (record, report):
            created, modified = _instant(meta["created_time"]), _instant(meta["modified_time"])
            _require(created <= modified, "drive_report_time_order_invalid")
            available = max(available, modified)
        trade_date = date.fromisoformat(trade_date).isoformat()
    except ArchiveRejected:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, OSError, RuntimeError) as exc:
        raise ArchiveRejected("drive_archive_invalid_or_unreadable") from exc
    artifact = str(report_path.relative_to(root))
    ref = {"source": "verified_prior_report_context", "source_ref": file_id, "asset": "XAUUSD",
           "provider": "google_drive", "manifest_id": manifest_id,
           "published_at": manifest["published_at"], "report_modified_at": report["modified_time"],
           "manifest_modified_at": record["modified_time"],
           "url": f"https://drive.google.com/file/d/{file_id}/view",
           "manifest_sha256": sha256(manifest_bytes).hexdigest(),
           "metadata_sha256": sha256(receipt_bytes).hexdigest(),
           "artifact_ref": artifact, "sha256": digest, "report_type": report_type}
    return {"status": "verified", "asset": "XAUUSD", "cadence": cadence, "report_id": file_id,
            "manifest_id": manifest_id, "report_type": report_type, "trade_date": trade_date,
            "actual_cutoff": actual.isoformat(), "generated_at": generated.isoformat(),
            "available_at": available.isoformat(), "availability_basis": DRIVE_BASIS,
            "body": body, "body_utf8_bytes": len(raw), "verified_body_sha256": digest,
            "artifact_ref": artifact, "source_refs": [ref], "data_category": "historical_opinion",
            "model_input_status": "included_full_body", "accepted_authority": False, "formal_state_authority": False}
