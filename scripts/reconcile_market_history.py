"""Recover recent completed XAUUSD history after a missed market collection."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.scheduler.market_history_recovery import reconcile_history


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage-root", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Report DWD gaps without calling the provider or writing.")
    args = parser.parse_args()
    if not args.storage_root.is_dir():
        parser.error("--storage-root must name the existing market storage directory")
    result = reconcile_history(args.storage_root.resolve(), dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False))
    return int(result["status"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
