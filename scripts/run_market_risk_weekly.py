"""Read the warehouse without writes, freeze a new market risk edition, then render it offline."""

import argparse
from contextlib import ExitStack
from datetime import date
import json
import os
from pathlib import Path
import sys

from dotenv import dotenv_values
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.worker.pipelines.market_risk_weekly import identity, prepare, run
from database.models.analysis import AnalysisSnapshot, FinalAnalysisResult
from database.models.report import ReportBase
from database.models.task import Base as TaskBase


def registry(root, *, readonly):
    path = root / "market_risk_weekly" / "registry.sqlite3"
    if not path.resolve().is_relative_to(root):
        raise ValueError("registry must be inside the output root")
    if readonly:
        if not path.is_file():
            raise ValueError("weekly registry does not exist")
        return create_engine(f"sqlite:///file:{path}?mode=ro&uri=true")
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)))
    # Reuse the established task / report contracts and their lineage checks, isolated from the live service.
    for base in (ReportBase, TaskBase):
        base.metadata.create_all(engine)
    for model in (AnalysisSnapshot, FinalAnalysisResult):
        model.__table__.create(engine, checkfirst=True)
    return engine


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week-end", type=date.fromisoformat, required=True, help="Friday trading date")
    parser.add_argument("--edition", type=int, default=1, help="new editions never replace older inputs")
    parser.add_argument("--action", choices=("preview", "freeze", "generate", "verify"), default="preview")
    parser.add_argument("--storage-root", type=Path, default=Path("storage"), help="local isolated research directory")
    parser.add_argument("--source-root", type=Path, help="read-only warehouse storage")
    parser.add_argument(
        "--warehouse-env", type=Path, help="read DATABASE_URL and FRED_API_KEY without changing the environment"
    )
    parser.add_argument("--receipts", type=Path, help="verified public archive index in place of network requests")
    parser.add_argument("--notes", type=Path, help="reviewed observations and their local source hashes")
    parser.add_argument("--editorial", type=Path, help="optional written research bound to the frozen input SHA-256")
    args = parser.parse_args(argv)
    identity(args.week_end, args.edition)
    root = args.storage_root.expanduser().resolve()
    reading = args.action in {"preview", "freeze"}
    if reading and not args.source_root:
        parser.error("preview and freeze require --source-root")
    if (args.editorial and args.action != "generate") or (not reading and (args.notes or args.receipts)):
        parser.error("supply evidence only to preview/freeze and editorial only to generate")
    with ExitStack() as stack:

        def session(engine):
            stack.callback(engine.dispose)
            return stack.enter_context(Session(engine))

        def packet():
            env = dotenv_values(args.warehouse_env) if args.warehouse_env else os.environ
            warehouse = session(
                create_engine(
                    env["DATABASE_URL"],
                    isolation_level="REPEATABLE READ",
                    connect_args=dict(options="-c default_transaction_read_only=on -c statement_timeout=40000"),
                )
            )
            return prepare(
                warehouse,
                source,
                root,
                args.week_end,
                edition=args.edition,
                manifest=args.receipts,
                notes=args.notes,
                collect=args.action == "freeze",
                api_key=env.get("FRED_API_KEY"),
            )

        if reading:
            source = args.source_root.expanduser().resolve(strict=True)
            if not source.is_dir() or root.is_relative_to(source) or source.is_relative_to(root):
                parser.error("use separate input and output storage roots")
        db = session(registry(root, readonly=args.action == "verify")) if args.action != "preview" else None
        result = run(
            db,
            root,
            args.week_end,
            edition=args.edition,
            action=args.action,
            prepare_packet=packet,
            editorial=json.loads(args.editorial.read_bytes()) if args.editorial else None,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["quality"]["status"] == "UNAVAILABLE")


if __name__ == "__main__":
    raise SystemExit(main())
