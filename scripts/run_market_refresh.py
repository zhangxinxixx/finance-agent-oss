"""One-shot market collection only; never starts research or analysis."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.scheduler.twelvedata_refresh import refresh_due_twelvedata_xauusd  # noqa: E402


def refresh_session_chart(storage_root: str, now: datetime):
    """Fill only intervening 5m slots while a registered daily study is active."""
    from apps.scheduler.market_hours import xauusd_collection_is_open
    from apps.worker.pipelines.gold_session_research import current_report, resolve_strategy_day, session_window, spot
    from database.models.engine import SessionLocal

    day = resolve_strategy_day(now)
    start, _, end = session_window(day)
    if (now.minute % 15 not in (6, 11) or not start <= now < end
            or not xauusd_collection_is_open(now)):
        return {"status": "not_due"}
    close = now.replace(second=0, microsecond=0) - timedelta(minutes=1)
    with SessionLocal() as db:
        if current_report(db, day, now) is None:
            return {"status": "waiting_for_report"}
        bars = spot(db, now, "5m", close - timedelta(minutes=5))
        if bars and datetime.fromisoformat(bars[-1]["close_at"]) == close:
            return {"status": "already_collected"}
    return refresh_due_twelvedata_xauusd(now=now, storage_root=storage_root, outputsize=10)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage-root", default="storage")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--session-chart", action="store_true", help="Fill a missing 5m close for daily gold research.")
    mode.add_argument(
        "--catch-up", action="store_true",
        help="Explicit one-shot fetch of latest available bars, including outside sessions.",
    )
    args = parser.parse_args(argv)
    if args.session_chart:
        result = refresh_session_chart(args.storage_root, datetime.now(UTC))
    else:
        result = refresh_due_twelvedata_xauusd(
            storage_root=args.storage_root, catch_up=args.catch_up, outputsize=200 if args.catch_up else 10,
        )
    # Raw source paths and quota diagnostics remain in private storage, not the journal.
    print(json.dumps({
        "status": result["status"],
        "catch_up": args.catch_up,
        "executed_intervals": result.get("executed_intervals", []),
        "stopped_reason": result.get("stopped_reason"),
        "results": [{key: item.get(key) for key in (
            "interval", "status", "persisted", "request_count", "credits_left",
        )} for item in result.get("results", [])],
    }))
    return 1 if result["status"] == "partial" else 0


if __name__ == "__main__":
    raise SystemExit(main())
