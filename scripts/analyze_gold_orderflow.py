"""Read-only, event-time study of Binance XAUUSDT and DWD gold reference bars."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.features.market.gold_orderflow_research import (  # noqa: E402
    MINUTE, coverage, lag_correlations, oi_changes, reference_returns, settled_funding, volume_deltas,
)
from apps.features.market_data.source_role_policy import qualify_market_source  # noqa: E402
from database.queries.gold_perp import market_rows  # noqa: E402
from database.queries.warehouse_read import list_completed_warehouse_candles  # noqa: E402


@contextmanager
def read_only_session(db_url: str, label: str):
    try:
        url = make_url(db_url)
        backend = url.get_backend_name()
        if backend == "sqlite" and url.database:
            uri = Path(url.database).resolve().as_uri() + "?mode=ro"
            engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True))
        elif backend == "postgresql":
            engine = create_engine(url)
        else:
            raise ValueError("unsupported URL")
    except (ValueError, SQLAlchemyError) as exc:
        raise ValueError(f"{label} requires an existing PostgreSQL or SQLite database ({type(exc).__name__})") from None
    try:
        with Session(engine, autoflush=False) as session:
            if backend == "postgresql":
                session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            else:
                session.execute(text("PRAGMA query_only=ON"))
                session.execute(text("BEGIN"))
            yield session
    except SQLAlchemyError as exc:
        cause = getattr(exc, "orig", exc)
        state = getattr(cause, "pgcode", None) or getattr(cause, "sqlite_errorname", None)
        raise ValueError(f"{label} read failed ({type(cause).__name__}, {state or 'no SQL state'})") from None
    finally:
        engine.dispose()


def _source_metadata(rows, table):
    hosts = {urlsplit(row.source_url).hostname for row in rows}
    return {
        "table": table, "event_coverage": coverage(row.event_time for row in rows),
        "capture_modes": sorted({row.capture_mode for row in rows}),
        "source_hosts": sorted(host for host in hosts if host),
        "retrieval_coverage": coverage(row.retrieved_at for row in rows),
    }


def _load_features(session, start, end, as_of):
    klines = market_rows(session, "kline", start=start, end=end, as_of=as_of)
    # OI requires both endpoints; actual settlements belong to (start, end].
    tick = timedelta(microseconds=1)
    interest = [
        row for row in market_rows(session, "oi", start=start, end=end + tick, as_of=as_of)
        if row.interval == "5m"
    ]
    funding = market_rows(session, "funding", start=start + tick, end=end + tick, as_of=as_of)
    delta, fraction = volume_deltas((row.event_time, row.volume, row.taker_buy_volume) for row in klines)
    oi = oi_changes((row.event_time, row.open_interest) for row in interest)
    rates = settled_funding((row.event_time, row.funding_rate) for row in funding)
    return (
        {"delta_base": delta, "delta_fraction": fraction, "oi_change_base": oi, "settled_funding_fraction": rates},
        {"1m_klines": _source_metadata(klines, "gold_perp_kline"), "5m_oi": _source_metadata(interest, "gold_perp_oi"),
         "settlements": _source_metadata(funding, "gold_perp_funding")},
    )


def _load_reference(session, asset, bar_minutes, start, end, as_of):
    timeframe = f"{bar_minutes}m"
    if asset == "XAUUSD":
        source, symbol, kind = f"twelvedata_xauusd_{timeframe}", "XAU/USD", "composite_otc_spot_proxy"
    else:
        source, symbol, kind = "yahoo_finance_gc_f", "GC=F", "futures_continuous_proxy"
    candles, candidate_count = [], 0
    source_roles = set()
    step = bar_minutes * MINUTE
    cursor = start
    # The existing revision-aware DWD reader permits up to 300,000 grains per query.
    while cursor < end:
        stop = min(cursor + 300_000 * step, end)
        rows = list_completed_warehouse_candles(
            session, asset=asset, timeframe=timeframe, source=source, as_of=as_of, bar_duration=step,
            start_time=cursor, end_time=stop, limit=300_000,
        )
        candidate_count += len(rows)
        for row in rows:
            ref = row.source_ref or {}
            received = ref.get("retrieved_at")
            if (
                ref.get("provider_symbol") != symbol or ref.get("instrument_type") != kind
                or ref.get("provider_timeframe") not in (None, timeframe, f"{bar_minutes}min")
                or ref.get("quality_status") not in (None, "accepted", "accepted_fallback", "accepted_validation")
                or received is None or received < row.open_time + step
                or qualify_market_source(asset=asset, source=source, source_ref=ref).quality_status == "blocked"
            ):
                continue
            candles.append((row.open_time, row.open, row.close))
            if ref.get("source_role"):
                source_roles.add(ref["source_role"])
        cursor = stop
    returns = reference_returns(candles, bar_minutes)
    return returns, {
        "asset": asset, "source": source, "provider_symbol": symbol, "instrument_type": kind,
        "source_timeframe": timeframe, "source_roles": sorted(source_roles), "candidate_candles": candidate_count,
        "eligible_opens": coverage(row[0] for row in candles), "return_ends": coverage(returns),
        "unavailable_reason": None if returns else "no_eligible_complete_reference_windows",
    }


def build_report(orderflow_url, reference_url, start, end, as_of, *, reference_minutes=15, min_pairs=30):
    if start >= end or end > as_of:
        raise ValueError("require start < end <= as-of")
    with read_only_session(orderflow_url, "orderflow database") as session:
        features, inputs = _load_features(session, start, end, as_of)
    comparisons = {}
    with read_only_session(reference_url, "reference database") as session:
        for asset in ("XAUUSD", "GC"):
            returns, metadata = _load_reference(session, asset, reference_minutes, start, end, as_of)
            comparisons[asset] = {
                **metadata, "correlations": {
                    name: lag_correlations(values, returns, min_pairs=min_pairs) for name, values in features.items()
                },
            }
    return {
        "study_start_utc": start.isoformat(), "study_end_utc": end.isoformat(), "as_of_utc": as_of.isoformat(),
        "exchange": "binance", "symbol": "XAUUSDT", "window_minutes": 15, "min_pairs": min_pairs,
        "method": {
            "clock": "UTC window opens in [start, end). Features and returns are timestamped at window end.",
            "delta": "Sum of 2 * taker-buy base volume - base volume over 15 complete minutes. "
                     "delta_fraction divides by total base volume when positive.",
            "oi": "5m native open-interest quantity at t minus quantity at t-15m, both endpoints observed.",
            "funding": "Latest actual settlement fraction in (t-15m, t], without carry-forward.",
            "return": "log(last close / first open) within one complete reference window.",
            "lag": "Pearson(feature ending at t, return ending at t+lag). Positive lag means order flow leads.",
            "interpretation": "Descriptive historical event-time association using revisions available as of the "
                              "report cutoff. Live availability, causal effects and forecast performance are untested.",
        },
        "inputs": inputs, "feature_ends": {name: coverage(values) for name, values in features.items()},
        "references": comparisons,
    }


def _timestamp(value: str):
    try:
        if len(value) == 10:
            return datetime.combine(date.fromisoformat(value), time(), UTC)
        stamp = datetime.fromisoformat(value)
        if stamp.utcoffset() is None:
            raise ValueError
        return stamp.astimezone(UTC)
    except ValueError:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD or a timezone-aware ISO timestamp") from None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=_timestamp, help="inclusive UTC window start")
    parser.add_argument("--end", required=True, type=_timestamp, help="exclusive UTC window start bound")
    parser.add_argument("--as-of", type=_timestamp, help="retrieval/revision cutoff, defaults to now")
    parser.add_argument("--orderflow-db-url", default=os.getenv("ORDERFLOW_DB_URL"), help="or ORDERFLOW_DB_URL")
    parser.add_argument("--reference-db-url", default=os.getenv("REFERENCE_DB_URL"), help="or REFERENCE_DB_URL")
    parser.add_argument("--reference-timeframe", choices=("1m", "5m", "15m"), default="15m")
    parser.add_argument("--min-pairs", type=int, default=30)
    args = parser.parse_args(argv)
    if not args.orderflow_db_url or not args.reference_db_url:
        parser.error("supply both database URLs using options or environment variables")
    if args.min_pairs < 3:
        parser.error("--min-pairs must be at least 3")
    if any(t.minute % 15 or t.second or t.microsecond for t in (args.start, args.end)):
        parser.error("--start and --end must be UTC quarter-hour boundaries")
    try:
        report = build_report(
            args.orderflow_db_url, args.reference_db_url, args.start, args.end, args.as_of or datetime.now(UTC),
            reference_minutes=int(args.reference_timeframe[:-1]), min_pairs=args.min_pairs,
        )
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
