"""Collect and ingest the CME bulletin independently of research pipelines."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.scheduler.cme_refresh import cme_collection_lock, refresh_cme_bulletin  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage-root", default="storage")
    parser.add_argument("--catch-up", action="store_true", help="One manual update outside scheduled windows.")
    args = parser.parse_args(argv)
    root = Path(args.storage_root).resolve()
    lock_dir = root / "monitoring" / "cme_collection"
    with cme_collection_lock(root) as acquired:
        if not acquired:
            print(json.dumps({"status": "collection_busy", "research_triggered": False}))
            return 0
        try:
            result = refresh_cme_bulletin(storage_root=root, catch_up=args.catch_up)
        except Exception as exc:
            # Keep actionable diagnostics private; never print credentials in the journal.
            failure = lock_dir / f"failure-{uuid4()}.json"
            with failure.open("x", encoding="utf-8") as stream:
                failure.chmod(0o600)
                json.dump({"error_type": type(exc).__name__, "detail": str(exc)}, stream)
            print(json.dumps({"status": "error", "error_type": type(exc).__name__, "research_triggered": False}))
            return 1
    print(json.dumps({key: result.get(key) for key in (
        "status", "trade_date", "version_type", "inserted_rows", "existing_rows", "total_rows",
        "request_count", "research_triggered", "pending_finals",
    )}))
    if result["status"] == "partial" and result.get("pending_finals"):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
