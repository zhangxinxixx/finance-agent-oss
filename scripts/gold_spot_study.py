"""Start, resume or inspect the isolated 30-day gold-market study."""

import argparse
import json
import signal
import sys
from pathlib import Path
from threading import Event

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.worker.gold_spot_store import initialize, status  # noqa: E402
from apps.worker.gold_spot_study import run, study_report  # noqa: E402


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("init", "run", "status", "report"))
    cli.add_argument("--root", required=True, type=Path)
    cli.add_argument("--evidence", type=Path, help="new directory for compressed raw evidence (init only)")
    cli.add_argument("--days", type=int, default=30)
    cli.add_argument(
        "--cde-product", default="GOL-27JAN27-CDE", help="dated one-ounce CDE gold contract for this study"
    )
    args = cli.parse_args()
    if args.action == "init":
        if args.evidence is None:
            cli.error("init requires --evidence")
        result = initialize(args.root, args.evidence, args.days, args.cde_product)
    elif args.action == "run":
        stop = Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        run(args.root, stop)
        return
    elif args.action == "status":
        result = status(args.root)
    else:
        result = study_report(args.root, final=(args.root / "final.json").is_file())
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
