"""Preview, capture or replay official policy evidence. No scheduler, model or publisher."""

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sys

from dotenv import dotenv_values
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle
from apps.worker.pipelines.policy_liquidity import run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=["preview", "refresh", "verify"], default="preview")
    parser.add_argument("--storage-root", type=Path, default=Path("storage"))
    parser.add_argument("--warehouse-env", type=Path)
    parser.add_argument(
        "--receipts", type=Path, help="verify and parse an existing capture instead of contacting official sources"
    )
    parser.add_argument("--version", help="reproduce an exact historical version")
    args = parser.parse_args(argv)
    if args.version and args.action != "verify" or args.receipts and args.action == "verify":
        parser.error("use --version only for verify and --receipts only for preview/refresh")
    root = args.storage_root.expanduser().resolve()
    if args.action == "verify" or args.action == "preview" and not args.receipts:
        result = run(None, root, action=args.action, version=args.version)
    else:
        env = dotenv_values(args.warehouse_env) if args.warehouse_env else os.environ
        engine = create_engine(
            env["DATABASE_URL"],
            isolation_level="REPEATABLE READ",
            connect_args=dict(options="-c default_transaction_read_only=on -c statement_timeout=40000"),
        )
        try:
            with Session(engine) as db:
                result = run(
                    db,
                    root,
                    action=args.action,
                    manifest=json.loads(args.receipts.read_bytes()) if args.receipts else None,
                )
        except Exception as exc:
            if args.action == "refresh":
                now = datetime.now(UTC)
                path = root / "features/policy_liquidity/failures" / f"{now:%Y%m%dT%H%M%S%fZ}.json"
                write_immutable_artifact_bundle(
                    [
                        immutable_json_item(
                            path,
                            dict(
                                as_of=now.isoformat(),
                                status="FAILED",
                                error=type(exc).__name__,
                                detail=str(exc)[:180] if isinstance(exc, ValueError) else None,
                            ),
                        )
                    ],
                    storage_root=root,
                )
            raise
        finally:
            engine.dispose()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result.get("status") == "UNAVAILABLE")


if __name__ == "__main__":
    raise SystemExit(main())
