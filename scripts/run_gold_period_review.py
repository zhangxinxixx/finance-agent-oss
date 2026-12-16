"""Preview a completed trading period, create one paid draft, or register a checked local edition."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import sys

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.worker.pipelines.gold_period_review import run
from database.models.engine import SessionLocal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage-root", type=Path, required=True)
    parser.add_argument("--period", choices=("daily", "weekly"), required=True)
    parser.add_argument("--trade-date", type=date.fromisoformat, required=True)
    parser.add_argument("--as-of", type=datetime.fromisoformat)
    parser.add_argument("--notes", type=Path, help="verified public observations, JSON")
    parser.add_argument("--action", choices=("preview", "draft", "register"), default="preview")
    parser.add_argument("--edited", type=Path, help="editorial JSON bound to report_id and source_sha256")
    parser.add_argument("--expect-model")
    parser.add_argument("--expect-effort")
    parser.add_argument(
        "--comparison", action="store_true", help="One separate weekly comparison, excluded from scheduled continuity"
    )
    args = parser.parse_args()
    with SessionLocal() as db:
        result = run(
            db,
            args.storage_root,
            day=args.trade_date,
            cadence=args.period,
            cutoff=args.as_of,
            notes=args.notes,
            action=args.action,
            edited=args.edited,
            expected_model=args.expect_model,
            expected_effort=args.expect_effort,
            comparison=args.comparison,
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in {"ready", "draft", "generated", "already_registered"} else 1


if __name__ == "__main__":
    sys.exit(main())
