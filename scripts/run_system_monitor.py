"""Run one local monitor cycle and persist its state transition."""

import argparse
import json
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.monitoring.system_health import DEFAULT_SCHEDULES, EXIT_CODES, collect_system_health, persist_system_health
from apps.monitoring.daily_operations import build_daily_operations, close_schedule_state, persist_daily_operations
from apps.monitoring.system_health import storage_directory
from database.models.engine import SessionLocal


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage-root", type=Path)
    parser.add_argument("--ignore-unit-prefix", action="append", default=[])
    parser.add_argument("--expected-schedule", action="append", help="repeat to specify the expected RUNNING schedules")
    parser.add_argument("--stale-minutes", type=int, default=45)
    parser.add_argument("--warehouse-max-minutes", type=int, default=60)
    args = parser.parse_args(argv)
    if min(args.stale_minutes, args.warehouse_max_minutes) <= 0:
        parser.error("freshness thresholds must be positive")
    report = collect_system_health(storage_root=args.storage_root, ignore_prefixes=args.ignore_unit_prefix,
                                   schedules=args.expected_schedule or DEFAULT_SCHEDULES, stale_minutes=args.stale_minutes,
                                   warehouse_max_minutes=args.warehouse_max_minutes)
    report = persist_system_health(report, storage_root=args.storage_root)
    root = storage_directory(args.storage_root)
    with SessionLocal() as db:
        daily = build_daily_operations(db, root, report, close_timer=close_schedule_state(report),
                                       warehouse_max_minutes=args.warehouse_max_minutes)
    persist_daily_operations(root, daily)
    print(json.dumps({key: report[key] for key in ("checked_at", "status", "state_changed", "affected_modules")}))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
