"""Ingest a local Grok delivery using the news collector and warehouse transaction."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from apps.collectors.news.grok_bot import collect_grok_bot_alerts, collect_grok_delivery
from apps.data_layer.collection_ingestion import ingest_news_collection
from apps.runtime.storage_paths import configured_storage_root
from apps.runtime.task_recorder import record_task


def _ingest(collect, storage_root):
    root = Path(storage_root or configured_storage_root() or Path(__file__).resolve().parents[1] / "storage")
    result = collect(retrieved_date=datetime.now(UTC).date().isoformat(), storage_root=root)
    duplicates = sum(ref.get("duplicate_items", 0) for ref in result.source_refs)
    pending = sum(ref.get("pending_translations", 0) for ref in result.source_refs)
    with record_task("news_collect", "导入 Grok 整理结果") as task:
        with task.session.begin_nested():
            load = ingest_news_collection(task.session, result.items, run_id=task.run_id(), storage_root=root,
                                          source_refs=result.source_refs)
            warnings = [*result.warnings, *load.get("error_codes", [])]
            if load.get("error_code"):
                warnings.append(load["error_code"])
            warnings.extend(row["reason"] for row in load.get("raw_blocked", []))
            failed = result.status == "unavailable" or load["status"] != "loaded" or bool(load.get("raw_blocked"))
            status = "failed" if failed else "partial_success" if result.status == "partial" else "success"
            task.step("grok_bot", status="failed" if failed else "success", source_refs=result.source_refs,
                      error="; ".join(warnings) or None)
            if status == "partial_success":
                task.step("grok_incomplete_rows", status="blocked", error="; ".join(warnings))
    return {"status": status, "run_id": task.run_id(), "inserted": load.get("inserted", 0),
            "skipped": duplicates + load.get("skipped", 0), "pending_translations": pending, "warnings": warnings}


def ingest_grok_alerts_file(file_path, *, storage_root=None):
    return _ingest(partial(collect_grok_bot_alerts, file_path=Path(file_path)), storage_root)


def ingest_grok_alerts_payload(payload, *, storage_root=None):
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    return _ingest(partial(collect_grok_delivery, content), storage_root)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    result = ingest_grok_alerts_file(parser.parse_args().file)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
