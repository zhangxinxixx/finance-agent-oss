"""Materialize read-only chart projections from the exact market versions sealed by older batches."""

import argparse
import os
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.analysis.strategy.intraday_v1.pa_analysis import build_pa_analysis
from apps.output.intraday_pa import save_verified_pa
from apps.worker.pipelines.intraday_candidate_monitor import PERIODS, db_utc
from database.models.intraday_plan import IntradayPlanBatch, IntradayVisibilitySnapshot
from scripts.run_intraday_v1_ablation import _archived_frames, _frozen_slot


def build_day(db: Session, day: date, root: Path) -> list[Path]:
    stmt = select(IntradayPlanBatch, IntradayVisibilitySnapshot).join(
        IntradayVisibilitySnapshot, IntradayVisibilitySnapshot.batch_id == IntradayPlanBatch.batch_id
    ).where(
        IntradayPlanBatch.asset == "XAUUSD", IntradayPlanBatch.strategy_day == day,
        IntradayVisibilitySnapshot.visibility_kind == "BATCH",
    ).order_by(IntradayPlanBatch.as_of)
    paths = []
    for batch, seal in db.execute(stmt):
        card = batch.decision_card_json
        if "pa_analysis" in card:
            continue
        _frozen_slot(batch, seal)
        proofs = seal.market_bars_hash_json
        if proofs.keys() != PERIODS.keys():
            raise ValueError(f"incomplete frozen periods for {batch.batch_id}")
        cutoff = db_utc(batch.as_of)
        bars, _ = _archived_frames(db, cutoff, proofs, {})
        analysis = build_pa_analysis(
            batch_id=batch.batch_id, cutoff=cutoff, judgment=card["current_judgment"],
            books=card["playbooks"], option_map=batch.option_map_json, proofs=proofs, bars=bars,
        )
        analysis["origin"] = "verified_archive"
        paths.append(save_verified_pa(root, analysis, batch.input_manifest_hash, proofs))
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--storage-root", type=Path, required=True)
    args = parser.parse_args()
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect().execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True) as con, Session(con) as db:
        for path in build_day(db, args.day, args.storage_root):
            print(path)


if __name__ == "__main__":
    main()
