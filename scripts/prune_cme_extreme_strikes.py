"""Prune legacy PG64 rows by product/trade date. Preserve immutable editions and their lineage."""

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, delete, inspect, select, text
from sqlalchemy.orm import Session

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.data_layer.cme_evidence_ingestion import lock_cme_source_writes, parse_run_notes, refresh_cme_source_scopes
from apps.parsers.cme.strike_filter import (
    DEFAULT_CME_STRIKE_BAND, derive_strike_anchor, outside_strike_band, validate_strike_filter,
)
from database.models.cme import CmeOptionRow, CmeParseRun
from database.models.cme_evidence import CmeParseEvidence, CmeSourceSelectionGuard
from database.models.cme_results import CmeResultInput
from database.models.warehouse_sources import CmeOptionFact


def _rows(session, model, condition):
    raw_id = model.raw_file_id if model is CmeOptionRow else model.source_raw_id
    return session.execute(select(
        raw_id.label("raw_id"), model.version_type, model.expiry, model.option_type, model.strike,
        model.delta, model.settlement, model.open_interest,
    ).where(*condition).order_by(model.id.desc())).all()


def _anchor(ods, facts):
    # Prefer the current ODS values, then the latest stored version of each
    # contract. Do not weight contracts twice because both stores contain them.
    contracts = {}
    for row in sorted([*ods, *facts], key=lambda r: r.version_type != "FINAL"):
        contracts.setdefault((row.expiry, row.strike, row.option_type), row)
    return derive_strike_anchor(list(contracts.values()))


def _validate_fixed_range(strike_min, strike_max):
    for name, value in (("strike_min", strike_min), ("strike_max", strike_max)):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError(f"{name} must be a nonnegative integer or None")
    if strike_min is not None and strike_max is not None and strike_min > strike_max:
        raise ValueError("strike_min must not exceed strike_max")


def _outside_fixed_range(strike, strike_min, strike_max):
    return (strike_min is not None and strike < strike_min) or (strike_max is not None and strike > strike_max)


def _delete_condition(model, *, fixed_range, anchor, band, strike_min, strike_max):
    if not fixed_range:
        return ~model.strike.between(anchor - band, anchor + band)
    if strike_min is not None and strike_max is not None:
        return ~model.strike.between(strike_min, strike_max)
    return model.strike < strike_min if strike_min is not None else model.strike > strike_max


def prune(session, *, band=DEFAULT_CME_STRIKE_BAND, strike_min=None, strike_max=None, apply=False):
    fixed_range = strike_min is not None or strike_max is not None
    if fixed_range:
        _validate_fixed_range(strike_min, strike_max)
    else:
        validate_strike_filter(None, band)
    if apply:
        if session.get_bind().dialect.name == "sqlite":
            session.execute(text("BEGIN IMMEDIATE"))
        else:
            lock_cme_source_writes(session)
    tables = set(inspect(session.connection()).get_table_names())
    scopes = set()
    for model in (CmeOptionRow, CmeOptionFact):
        for product, trade in session.execute(select(model.product_code, model.trade_date).distinct()):
            scopes.add((product, str(trade)))
    results = []
    for product, day in sorted(scopes):
        trade = date.fromisoformat(day)
        ods_scope = (CmeOptionRow.product_code == product, CmeOptionRow.trade_date == day)
        dwd_scope = (CmeOptionFact.product_code == product, CmeOptionFact.trade_date == trade)
        ods = _rows(session, CmeOptionRow, ods_scope)
        facts = _rows(session, CmeOptionFact, dwd_scope)
        key = f"{product}/{day}"
        receipts = []
        anchor = None
        if fixed_range:
            kept_ods = [r for r in ods if not _outside_fixed_range(r.strike, strike_min, strike_max)]
            kept_facts = [r for r in facts if not _outside_fixed_range(r.strike, strike_min, strike_max)]
        else:
            raw_ids = {r.raw_id for r in ods + facts}
            runs = session.scalars(select(CmeParseRun).where(CmeParseRun.raw_file_id.in_(raw_ids))
                                   .order_by(CmeParseRun.id)).all()
            receipts = [(run, parse_run_notes(run)) for run in runs]
            # Pin the first cleanup anchor in existing mutable parse receipts. A
            # median can shift after asymmetric tails are removed on the first run.
            anchor = next((notes["prune_strike_anchors"][key] for _, notes in receipts
                           if key in notes.get("prune_strike_anchors", {})), None)
            if anchor is None:
                anchor = _anchor(ods, facts)
            kept_ods = [r for r in ods if not outside_strike_band(r.strike, anchor, band)]
            kept_facts = [r for r in facts if not outside_strike_band(r.strike, anchor, band)]
        ods_count, fact_count = len(ods) - len(kept_ods), len(facts) - len(kept_facts)
        report = (
            dict(product_code=product, trade_date=day, strike_min=strike_min, strike_max=strike_max,
                 cme_option_rows=ods_count, dwh_fact_cme_option=fact_count, deleted=0)
            if fixed_range else
            dict(product_code=product, trade_date=day, anchor=anchor, band=band,
                 cme_option_rows=ods_count, dwh_fact_cme_option=fact_count, deleted=0)
        )
        results.append(report)
        if not (ods_count or fact_count):
            continue
        # Scope out captured editions and result inputs as a unit. Deleting
        # part of either could invalidate a frozen binding or historical read.
        protected = any(
            model.__tablename__ in tables and session.scalar(select(model.id).where(
                model.product_code == product, model.trade_date == trade).limit(1)) is not None
            for model in (CmeParseEvidence, CmeResultInput)
        )
        if protected:
            report["skipped_reason"] = "immutable_evidence_or_result"
            continue
        if not fixed_range:
            surviving_raw_ids = {r.raw_id for r in kept_ods + kept_facts}
            if not any(run.raw_file_id in surviving_raw_ids for run, _ in receipts):
                next_anchor = _anchor(kept_ods, kept_facts)
                if any(outside_strike_band(r.strike, next_anchor, band) for r in kept_ods + kept_facts):
                    report["skipped_reason"] = "unstable_anchor_without_parse_receipt"
                    continue
        if not apply:
            continue
        cond_kwargs = dict(fixed_range=fixed_range, anchor=anchor, band=band,
                           strike_min=strike_min, strike_max=strike_max)
        for model, scope in ((CmeOptionFact, dwd_scope), (CmeOptionRow, ods_scope)):
            report["deleted"] += session.execute(delete(model).where(
                *scope, _delete_condition(model, **cond_kwargs))).rowcount
        if not fixed_range:
            for run, notes in receipts:
                notes.setdefault("prune_strike_anchors", {})[key] = anchor
                run.notes_json = json.dumps(notes, sort_keys=True)
        if (fact_count and CmeSourceSelectionGuard.__tablename__ in tables
                and session.get(CmeSourceSelectionGuard, (product, trade)) is not None):
            refresh_cme_source_scopes(session, {(product, trade)})
    return dict(dry_run=not apply, scopes=results, deleted=sum(r["deleted"] for r in results))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"), help="Defaults to DATABASE_URL.")
    parser.add_argument("--band", type=int, default=DEFAULT_CME_STRIKE_BAND)
    parser.add_argument("--strike-min", type=int, default=None)
    parser.add_argument("--strike-max", type=int, default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Report candidates (default).")
    mode.add_argument("--apply", action="store_true", help="Delete unprotected candidates in one transaction.")
    args = parser.parse_args(argv)
    if not args.database_url or args.band < 0:
        parser.error("provide --database-url or DATABASE_URL and a nonnegative --band")
    if (args.strike_min is not None and args.strike_min < 0) or (args.strike_max is not None and args.strike_max < 0):
        parser.error("--strike-min and --strike-max must be nonnegative")
    if args.strike_min is not None and args.strike_max is not None and args.strike_min > args.strike_max:
        parser.error("--strike-min must not exceed --strike-max")
    engine = create_engine(args.database_url)
    try:
        with Session(engine) as session:
            report = prune(session, band=args.band, strike_min=args.strike_min,
                           strike_max=args.strike_max, apply=args.apply)
            if args.apply:
                session.commit()
        print(json.dumps(report, sort_keys=True))
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
