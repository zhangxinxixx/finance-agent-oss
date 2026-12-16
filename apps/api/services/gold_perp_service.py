"""Point-in-time gold perpetual read models. CVD starts at the requested window."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from database.models.task import TaskRun
from database.queries.gold_perp import SERIES, SYMBOL, content_id, latest_reference, market_rows


def _view(row):
    return {
        column.name: getattr(row, column.name)
        for column in row.__table__.columns if column.name != "raw_path"
    }


def _last_attempt(session, task_type, as_of):
    run = session.scalar(select(TaskRun).where(
        TaskRun.task_type == task_type, TaskRun.ended_at <= as_of,
    ).order_by(TaskRun.ended_at.desc(), TaskRun.id.desc()).limit(1))
    return {
        "run_id": str(run.id), "status": run.status.value, "ended_at": run.ended_at,
        "error": run.error_summary,
    } if run else None


def manual_gold_reading(session, as_of, *, kind, task_type):
    snapshot = latest_reference(session, as_of, kind=kind)
    if snapshot:
        snapshot.pop("raw_path", None)
    attempt = _last_attempt(session, task_type, as_of)
    if attempt:
        attempt.pop("error")
    return {"snapshot": snapshot, "last_attempt": attempt}


def latest_gold_perp(session, as_of):
    series = {}
    # The freshness budget is for sampled market observations. Settlements and
    # liquidations are discrete events with no promised next event time.
    freshness_seconds = {"kline": 300, "oi": 900, "trade": 120, "orderbook": 120}
    for kind in SERIES:
        rows = market_rows(session, kind, as_of=as_of, limit=1)
        if not rows:
            series[kind] = {"status": "unavailable", "observation": None}
            continue
        row = rows[0]
        age = int((as_of - row.event_time).total_seconds())
        ttl = freshness_seconds.get(kind)
        if row.capture_mode == "archive":
            status = "historical"
        elif ttl is None:
            status = "last_event"
        else:
            status = "fresh" if age <= ttl else "stale"
        series[kind] = {"status": status, "age_seconds": age, "observation": _view(row)}

    attempts = {}
    for source, modes in (("binance", ("live", "archive")), ("bybit", ("live", "archive")),
                          ("coinglass", ("reference",))):
        for mode in modes:
            attempts[f"{source}_{mode}"] = _last_attempt(session, f"gold_perp_{source}_{mode}", as_of)
    return {
        "symbol": SYMBOL, "contract": "linear_perpetual", "as_of": as_of,
        "units": {"price": "USDT/XAU", "quantity": "XAU", "quote_volume": "USDT",
                  "open_interest": "XAU", "open_interest_quote": "quote notional",
                  "funding_rate": "fraction per settlement"},
        "series": series, "last_completed_attempts": attempts, "coinglass_reference": latest_reference(session, as_of),
    }


def gold_perp_history(session, kind, *, as_of, end, limit):
    rows = market_rows(session, kind, as_of=as_of, end=end, limit=limit)
    return {"series": kind, "symbol": SYMBOL, "exchange": SERIES[kind][0], "as_of": as_of,
            "status": "available" if rows else "unavailable", "items": [_view(row) for row in rows]}


def gold_orderflow(session, *, as_of, end, minutes, limit):
    end = end or as_of
    end = end.replace(minute=end.minute - end.minute % minutes, second=0, microsecond=0)
    period = timedelta(minutes=minutes)
    start = end - limit * period
    rows = market_rows(session, "kline", as_of=as_of, start=start, end=end)
    by_minute = {row.event_time: row for row in rows}
    buckets = []
    cvd = Decimal(0)
    for index in range(limit):
        opened = start + index * period
        candles = [by_minute[at] for i in range(minutes) if (at := opened + timedelta(minutes=i)) in by_minute]
        complete = len(candles) == minutes
        buy = sell = delta = None
        if complete:
            buy = sum(row.taker_buy_volume for row in candles)
            sell = sum(row.volume for row in candles) - buy
            delta = buy - sell
            if cvd is not None:
                cvd += delta
        else:
            cvd = None
        buckets.append({
            "open_time": opened, "observed_minutes": len(candles),
            "status": "complete" if complete else "partial" if candles else "missing",
            "taker_buy_volume": buy, "taker_sell_volume": sell, "delta": delta, "cvd": cvd,
            "input_fact_ids": [row.fact_id for row in candles],
        })
    return {
        "symbol": SYMBOL, "exchange": "binance", "interval_minutes": minutes, "unit": "XAU",
        "start": start, "end_exclusive": end, "as_of": as_of,
        "status": "available" if len(rows) == limit * minutes else "partial" if rows else "unavailable",
        "snapshot_id": content_id([minutes, start.isoformat(), [r.fact_id for r in rows]]) if rows else None,
        "items": buckets,
    }
