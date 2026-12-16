"""Drain persisted structure jobs from a standalone process."""

import argparse
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drain", required=True, action="store_true")
    parser.add_argument("--database-url")
    args = parser.parse_args()
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from apps.worker.xauusd_structure_worker import drain_structure_jobs

    while drain_structure_jobs():
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
