"""Refresh primary-source Polymarket market odds and thematic analysis.

Supports ``--dry-run`` preview, scoped ``--storage-root``, ``--force`` override,
and optional DB reference enrichment without altering historical snapshots.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.worker.market_odds import refresh_polymarket_market_odds  # noqa: E402


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Collect primary-source Polymarket gold-macro odds and generate thematic analysis."
    )
    parser.add_argument("--storage-root", default="./storage", help="Target storage root directory.")
    parser.add_argument("--dry-run", action="store_true", help="Preview due status and existing state without writing.")
    parser.add_argument("--force", action="store_true", help="Force a new collection even within poll interval.")
    parser.add_argument("--no-db", action="store_true", help="Skip DB traditional-reference lookup (filesystem only).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    storage_root = Path(args.storage_root).expanduser()
    if storage_root.exists() and not storage_root.is_dir():
        print(json.dumps({"status": "error", "error": f"invalid_storage_root: {storage_root}"}, ensure_ascii=False))
        return 2

    session = None
    if not args.no_db and not args.dry_run:
        try:
            from database.models.engine import SessionLocal

            session = SessionLocal()
        except Exception:  # noqa: BLE001
            session = None

    try:
        result = refresh_polymarket_market_odds(
            session,
            storage_root=storage_root,
            force=args.force,
            dry_run=args.dry_run,
        )
    finally:
        if session is not None:
            session.close()

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") in {"ok", "partial", "skipped", "dry_run"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
