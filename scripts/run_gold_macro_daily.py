"""Run one explicitly authorized manual/noon candidate through the same worker.

DATABASE_URL must name the intended existing registry. This command does not
collect data, migrate a database, publish a report or enable a schedule.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("manual", "morning", "noon"))
    parser.add_argument("--at", required=True, help="Timezone-aware actual cutoff, or weekday morning slot")
    parser.add_argument("--snapshot-id", help="Existing registered frozen snapshot; required for manual")
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--storage-root", type=Path, required=True)
    parser.add_argument("--prior-report-root", type=Path, required=True)
    parser.add_argument("--provider", help="Explicit existing configured provider")
    parser.add_argument("--authorize-model", action="store_true")
    parser.add_argument("--execution-mode", choices=("api", "cli"), default="api")
    parser.add_argument("--cli-backend", choices=("codex", "gemini", "agy"), default="codex")
    parser.add_argument("--cli-model", help="Optional model override for CLI session backend")
    parser.add_argument("--cli-effort", help="Override the configured report reasoning effort")
    parser.add_argument("--stream", action="store_true", help="Only for providers with verified Chat Completions SSE support")
    parser.add_argument("--recover", action="store_true")
    parser.add_argument("--allow-reviewed-candidate-prior", action="store_true")
    parser.add_argument("--allow-repairs", action="store_true")
    parser.add_argument("--allow-review-revision", action="store_true")
    args = parser.parse_args(argv)
    if not os.getenv("DATABASE_URL"):
        parser.error("DATABASE_URL must explicitly select the existing registry")
    if args.mode == "manual" and not args.snapshot_id:
        parser.error("manual mode requires --snapshot-id")
    if args.mode != "manual" and args.snapshot_id:
        parser.error("the schedule selects its timely snapshot from the registry")
    if args.authorize_model and args.execution_mode == "api" and not args.provider:
        parser.error("--authorize-model requires --provider in api mode")
    if args.stream and (not args.authorize_model or args.execution_mode != "api"):
        parser.error("--stream requires --authorize-model with --execution-mode api")

    from sqlalchemy import select
    from database.models.analysis import AnalysisSnapshot
    from database.models.engine import SessionLocal
    from apps.worker.pipelines.gold_macro_daily_scheduled import (
        run_manual_gold_macro_daily, run_scheduled_gold_macro_daily,
    )

    gateway = None
    if args.authorize_model:
        if args.execution_mode == "cli":
            from apps.llm.cli_runner import CLISessionConfig, CLISessionGateway
            gateway = CLISessionGateway(
                CLISessionConfig.for_report(
                    backend=args.cli_backend,
                    model=args.cli_model,
                    reasoning_effort=args.cli_effort or (None if args.cli_backend == "codex" and not args.cli_model else "high"),
                    bundle_root=args.storage_root / "outputs" / "gold_macro_daily_cli_sessions",
                )
            )
        else:
            from apps.llm.gateway import LLMGateway
            gateway = LLMGateway.for_report(args.provider, stream=True if args.stream else None)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    with SessionLocal() as db:
        common = dict(
            source_root=args.source_root,
            storage_root=args.storage_root,
            prior_report_root=args.prior_report_root,
            gateway=gateway,
            recover=args.recover,
            allow_reviewed_candidates=args.allow_reviewed_candidate_prior,
            allow_repairs=args.allow_repairs,
            allow_review_revision=args.allow_review_revision,
        )
        if args.mode == "manual":
            row = db.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.snapshot_id == args.snapshot_id))
            if row is None:
                parser.error("registered snapshot not found")
            result = run_manual_gold_macro_daily(db, analysis_cutoff=args.at, snapshot=row.payload, **common)
        else:
            result = run_scheduled_gold_macro_daily(db, scheduled_for=args.at, use_warehouse_noon=True, **common)
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result["status"] == "generated" else 2


if __name__ == "__main__":
    raise SystemExit(main())
