"""Append observations and read exchange revisions visible at a research cutoff."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Numeric, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, aliased

from database.models.analysis import FeatureSnapshot
from database.models.gold_perp import (
    GoldPerpFunding, GoldPerpKline, GoldPerpLiquidation, GoldPerpOI, GoldPerpOrderbook, GoldPerpTrade,
)

SYMBOL = "XAUUSDT"
# Bybit's liquidation feed has no exchange trade ID. The parser identifies the
# message and the occurrence within it, including genuinely identical events.
SERIES = {
    "kline": ("binance", GoldPerpKline, ("event_time",)),
    "oi": ("binance", GoldPerpOI, ("event_time", "interval")),
    "funding": ("binance", GoldPerpFunding, ("event_time",)),
    "trade": ("bybit", GoldPerpTrade, ("trade_id",)),
    "orderbook": ("bybit", GoldPerpOrderbook, ("event_time", "update_id")),
    "liquidation": ("bybit", GoldPerpLiquidation, ("event_key",)),
}


def _decimal_text(value):
    text = format(Decimal(value), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _timestamp(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Gold perpetual observations require timezone-aware timestamps")
    return value.astimezone(UTC)


def content_id(data):
    body = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(body).hexdigest()


def immutable_insert(session, table, key):
    dialect = session.get_bind().dialect.name
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[dialect]
    return insert(table).on_conflict_do_nothing(index_elements=[key])


def reference_is_partial(snapshot):
    return (None in snapshot["metrics"].values() or snapshot.get("summary_partial") is True
            or snapshot.get("funding_status") == "partial"
            or ("distribution" in snapshot and not snapshot["distribution"]))


def _snapshot_payload(snapshot):
    payload = dict(snapshot)
    for key in ("observed_at", "retrieved_at"):
        payload[key] = _timestamp(datetime.fromisoformat(payload[key])).isoformat(timespec="microseconds")
    return payload


def save_reference(session, snapshot, *, run_id):
    """CoinGlass supplies an already aggregated snapshot, stored independently of venue facts."""
    payload = _snapshot_payload(snapshot)
    identity = [payload["observed_at"], payload["reference_market"], payload["metrics"]]
    if "positioning" in payload:
        identity.extend([payload["positioning"], payload["distribution"], payload["funding_status"],
                         payload.get("funding_coverage"), payload["range_status"], payload.get("summary_partial")])
    snapshot_id = "coinglass-xau:" + content_id(identity)
    return _save_snapshot(session, payload, run_id, snapshot_id, "coinglass_reference", reference_is_partial(payload))


def save_gate_flow(session, snapshot, *, run_id, partial, trades_ref):
    """The live, unclosed row and retrieval time don't change a frozen 24-hour window."""
    def numbers(values):
        return {k: float(v) if isinstance(v, Decimal) else v for k, v in values.items()}

    payload = _snapshot_payload(snapshot)
    payload["points"] = [numbers(point) for point in snapshot["points"]]
    payload["totals"] = numbers(snapshot["totals"])
    identity = [payload[key] for key in ("instrument", "end", "points", "totals", "footprint")]
    snapshot_id = "gate-xau-24h:" + content_id(identity)
    return _save_snapshot(session, payload, run_id, snapshot_id, "gate_flow_24h", partial, trades_ref)


def _save_snapshot(session, payload, run_id, snapshot_id, kind, partial, trades_ref=None):
    refs = [{key: payload[key] for key in ("source", "source_url", "raw_path", "retrieved_at")}]
    if trades_ref is not None:
        refs.append(trades_ref)
        received = _timestamp(datetime.fromisoformat(trades_ref["retrieved_at"])).isoformat(timespec="microseconds")
        payload["retrieved_at"] = max(payload["retrieved_at"], received)
    table = FeatureSnapshot.__table__
    stmt = immutable_insert(session, table, "snapshot_id").values(
        snapshot_id=snapshot_id, domain="gold_perp", snapshot_kind=kind,
        asset="XAU", trade_date=datetime.fromisoformat(payload["observed_at"]).date(),
        run_id=run_id, status="partial" if partial else "available",
        payload=payload, payload_sha256=content_id(payload),
        source_refs=refs,
    ).returning(table.c.snapshot_id)
    return snapshot_id, session.scalar(stmt) is not None


def latest_reference(session, as_of, *, kind="coinglass_reference"):
    cutoff = _timestamp(as_of).isoformat(timespec="microseconds")
    observed = FeatureSnapshot.payload["observed_at"].as_string()
    retrieved = FeatureSnapshot.payload["retrieved_at"].as_string()
    row = session.scalar(select(FeatureSnapshot).where(
        FeatureSnapshot.domain == "gold_perp", FeatureSnapshot.snapshot_kind == kind,
        FeatureSnapshot.asset == "XAU", observed <= cutoff, retrieved <= cutoff,
    ).order_by(observed.desc(), retrieved.desc(), FeatureSnapshot.snapshot_id.desc()).limit(1))
    return {"snapshot_id": row.snapshot_id, "status": row.status, **row.payload} if row else None


def save_batch(session: Session, batch: dict, *, exchange: str, run_id: str, mode: str) -> int:
    kind = batch["kind"]
    venue, model, _ = SERIES[kind]
    if venue != exchange:
        raise ValueError(f"{kind} does not belong to {exchange}")
    table = model.__table__
    receipt = {
        "exchange": exchange, "symbol": SYMBOL, "run_id": run_id, "capture_mode": mode,
        "source_url": batch["source_url"], "raw_path": batch["raw_path"],
        "retrieved_at": _timestamp(batch["retrieved_at"]),
    }
    records = []
    for row in batch["rows"]:
        event_time = _timestamp(row["event_time"])
        values = {
            k: _decimal_text(v) if v is not None and isinstance(table.c[k].type, Numeric) else v
            for k, v in row.items() if k != "event_time"
        }
        fact_id = content_id([exchange, SYMBOL, kind, event_time.isoformat(), values])
        records.append({**values, **receipt, "fact_id": fact_id, "event_time": event_time})
    if not records:
        return 0
    stmt = immutable_insert(session, table, "fact_id").returning(table.c.fact_id)
    return len(session.scalars(stmt, records).all())


def market_rows(
    session: Session, kind: str, *, as_of: datetime, start: datetime | None = None,
    end: datetime | None = None, limit: int | None = None,
):
    """Return each event once, newest first. Event range is [start, end)."""
    exchange, model, identity = SERIES[kind]
    rules = [model.exchange == exchange, model.symbol == SYMBOL, model.retrieved_at <= as_of]
    finished = as_of - timedelta(minutes=1) if kind == "kline" else as_of
    rules.append(model.event_time <= finished)
    if start is not None:
        rules.append(model.event_time >= start)
    if end is not None:
        rules.append(model.event_time < end)
    if limit == 1:
        return session.scalars(select(model).where(*rules).order_by(
            model.event_time.desc(), model.retrieved_at.desc(), model.fact_id.desc(),
        ).limit(1)).all()
    if limit is not None:
        # Prune high-frequency tick history with the venue/symbol/time index
        # before selecting the visible revision of each event.
        timestamps = select(model.event_time).where(*rules).distinct().order_by(model.event_time.desc()).limit(limit)
        rules.append(model.event_time.in_(timestamps))
    rank = func.row_number().over(
        partition_by=[getattr(model, key) for key in identity],
        order_by=(model.retrieved_at.desc(), model.fact_id.desc()),
    ).label("version_rank")
    ranked = select(model, rank).where(*rules).subquery()
    event = aliased(model, ranked)
    stmt = select(event).where(ranked.c.version_rank == 1).order_by(event.event_time.desc(), event.fact_id.desc())
    return session.scalars(stmt.limit(limit)).all()
