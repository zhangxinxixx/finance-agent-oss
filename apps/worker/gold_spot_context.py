"""Independent reference prices, spot L3 samples and derivatives context for the study."""

import json
import math
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from apps.collectors.market.binance_gold import iter_binance_gold
from apps.collectors.market.paxg_spot import fetch_coinbase_l3
from apps.collectors.market.tradingview_chart import collect_tradingview_chart
from apps.parsers.market.tradingview_chart import MAX_REFERENCE_HISTORY_BARS
from apps.worker.gold_spot_store import GC, REFERENCE, REFERENCE_SCHEMA, compressed, note


def _mark_gap(db, manifest, ticker, previous_close, next_close):
    first = max(manifest["start"], previous_close + 60 if previous_close is not None else manifest["start"])
    last = min(next_close - 60, manifest["end"] + (900 if ticker == REFERENCE else 0))
    if first <= last:
        db.execute(
            "INSERT OR IGNORE INTO reference_gap(ticker,first_close,last_close) VALUES (?,?,?)", (ticker, first, last)
        )


def prepare_reference_history(db, manifest):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_gap'").fetchone():
        return
    # A legacy writer may already have advanced past a gap. Distinguish
    # separate collection receipts from a session break within one source response.
    # Own DDL and discovery in the same SQLite transaction, including on restart.
    db.executescript("BEGIN;\n" + REFERENCE_SCHEMA)
    for ticker, end, previous in db.execute("""
        SELECT ticker,end,previous FROM (
            SELECT ticker,end,raw_path,lag(end) OVER history AS previous,lag(raw_path) OVER history AS prior_raw
            FROM reference_bar WINDOW history AS (PARTITION BY ticker ORDER BY end)
        ) WHERE previous IS NULL OR (prior_raw!=raw_path AND end>previous+60)
    """):
        _mark_gap(db, manifest, ticker, previous, end)


def _store_reference(db, manifest, series, *, history):
    ticker = series["ticker"]
    source = f"{ticker}_history" if history else ticker
    if series["status"] != "available":
        note(db, source, "unavailable", str(series.get("error") or series["status"]))
        return
    received = datetime.fromisoformat(series["retrieved_at"]).timestamp()
    delay = series["delay_seconds"]
    raw = series["source_refs"][0]["raw_path"]
    rows = []
    for bar in series["bars"]:
        end = int(datetime.fromisoformat(bar["time"]).timestamp()) + 60
        if end + delay <= received and end % 60 == 0 and bar["close"] > 0:
            rows.append((ticker, end, bar["close"], received, delay, series["front_contract"], raw))
    with db:
        db.execute("INSERT OR REPLACE INTO reference_feed VALUES (?,?,?,?)", (ticker, received, delay, raw))
        if rows:
            first, last = rows[0][1], rows[-1][1]  # The chart parser orders observations by time.
            if not history:
                prior = db.execute("SELECT max(end) FROM reference_bar WHERE ticker=?", (ticker,)).fetchone()[0]
                _mark_gap(db, manifest, ticker, prior, first)
                selected = rows
            else:
                ranges = db.execute(
                    "SELECT first_close,last_close FROM reference_gap WHERE ticker=? AND status='pending'", (ticker,)
                ).fetchall()
                selected = [r for r in rows if any(a <= r[1] <= b for a, b in ranges)]
                if ticker == GC:
                    # A current front-contract identifier does not date the roll inside a historical gap.
                    selected = [(t, e, c, at, d, None, ref) for t, e, c, at, d, _, ref in selected]
            db.executemany(
                "INSERT INTO reference_bar VALUES (?,?,?,?,?,?,?) ON CONFLICT(ticker,end) DO NOTHING", selected
            )
            if history:
                db.execute(
                    """
                    UPDATE reference_gap SET oldest_available=?,newest_available=?,raw_path=?,
                        status=CASE WHEN last_close>? THEN 'pending'
                                    WHEN first_close<? THEN 'outside_available_history' ELSE 'provider_window_checked' END
                    WHERE ticker=? AND status='pending'
                """,
                    (first, last, raw, last, first, ticker),
                )
    note(db, source, "captured" if rows else "no_completed_bars", f"{len(rows)} closed minute receipts; {raw}")


def references(db, manifest):
    request = {
        "retrieved_date": datetime.now(UTC).date().isoformat(),
        "storage_root": manifest["evidence"],
        "resolution": "1",
    }
    latest = collect_tradingview_chart(**request, symbols=[REFERENCE, GC], bar_count=256)
    for series in latest["series"]:
        _store_reference(db, manifest, series, history=False)
    pending = [r[0] for r in db.execute("SELECT DISTINCT ticker FROM reference_gap WHERE status='pending'")]
    if pending:
        history = collect_tradingview_chart(
            **request, symbols=pending, minute_history=True, bar_count=MAX_REFERENCE_HISTORY_BARS
        )
        for series in history["series"]:
            _store_reference(db, manifest, series, history=True)


def _sample(db, manifest, market, body, received, event_time, detail):
    key = (
        Path("raw")
        / market
        / datetime.fromtimestamp(received, UTC).date().isoformat()
        / f"{int(received * 1e6)}.json.gz"
    )
    path = compressed(Path(manifest["evidence"]), key, [body])
    with db:
        db.execute(
            "INSERT INTO sample VALUES (?,?,?,?,?)",
            (market, received, event_time, path, json.dumps(detail, allow_nan=False)),
        )


class L3Survival:
    def __init__(self):
        self.previous = None

    def __call__(self, db, manifest):
        with httpx.Client(timeout=12) as client:
            body, seq, orders = fetch_coinbase_l3(client=client)
        now = time.time()
        detail = {
            "sequence": seq,
            "orders": len(orders),
            "previous_orders": None,
            "survived_orders": None,
            "unchanged_orders": None,
            "interval_seconds": None,
        }
        if self.previous:
            before, prior_seq, prior = self.previous
            if seq < prior_seq:
                self.previous = None
                raise ValueError("Coinbase L3 sequence regressed")
            if seq == prior_seq and orders != prior:
                raise ValueError("Coinbase L3 snapshot changed at identical sequence")
            if 45 <= now - before <= 90 and seq > prior_seq:
                shared = orders.keys() & prior.keys()
                detail.update(
                    previous_orders=len(prior),
                    survived_orders=len(shared),
                    unchanged_orders=sum(orders[k] == prior[k] for k in shared),
                    interval_seconds=now - before,
                )
        _sample(db, manifest, "coinbase_l3", body, now, None, detail)
        self.previous = now, seq, orders
        note(db, "coinbase_l3", "captured", f"{len(orders)} IDs; sequence {seq}")


def derivative_book(db, manifest, key):
    product = manifest[key]
    base = "https://api.coinbase.com/api/v3/brokerage/market/"
    with httpx.Client(timeout=12) as client:
        meta_response = client.get(base + "products/" + product)
        meta_response.raise_for_status()
        meta = meta_response.json()
        contract = meta["future_product_details"]
        if meta["product_id"] != product or meta["product_type"] != "FUTURE":
            raise ValueError("Coinbase futures identity mismatch")
        if key == "cde_product":
            if (
                contract["venue"] != "cde"
                or contract["contract_root_unit"] != "CDEGLD"
                or float(contract["contract_size"]) != 1
                or datetime.fromisoformat(contract["contract_expiry"]).timestamp() <= time.time()
            ):
                raise ValueError("expected an unexpired one-ounce CDE gold contract")
        elif contract["contract_code"] != "PAXG" or contract["contract_expiry_type"] != "PERPETUAL":
            raise ValueError("expected PAXG perpetual")
        response = client.get(base + "product_book", params={"product_id": product, "limit": 30})
        response.raise_for_status()
        now = time.time()
        book = response.json()["pricebook"]
        if book["product_id"] != product:
            raise ValueError("Coinbase pricebook identity mismatch")
        bids, asks = [[(float(r["price"]), float(r["size"])) for r in book[side]] for side in ("bids", "asks")]
        if not bids or not asks or any(not math.isfinite(v) or v <= 0 for pair in bids + asks for v in pair):
            raise ValueError("empty or invalid Coinbase derivative book")
        bid, ask = max(bids), min(asks)
        if bid[0] >= ask[0]:
            raise ValueError("crossed Coinbase derivative book")
        mid = (bid[0] + ask[0]) / 2
        tb, ta = bid[1], ask[1]
        at = datetime.fromisoformat(book["time"]).timestamp()
        extras = {
            "product_id": product,
            "root_unit": contract["contract_root_unit"],
            "contract_size": contract["contract_size"],
            "contract_expiry": contract.get("contract_expiry"),
            "bid": bid[0],
            "ask": ask[0],
            "mid": mid,
            "bid_levels": len(bids),
            "ask_levels": len(asks),
            "bbo_imbalance": (tb - ta) / (tb + ta),
            "microprice": (ask[0] * tb + bid[0] * ta) / (tb + ta),
            "spread_bps": 1e4 * (ask[0] - bid[0]) / mid,
        }
        _sample(db, manifest, product, response.content, now, at, extras)
        note(db, product, "captured", f"{len(bids)}/{len(asks)} displayed levels; book timestamp {book['time']}")


def binance_context(db, manifest, *, archived):
    now = datetime.now(UTC)
    day = None
    if archived:
        # Retry missing field families independently. The funding archive is
        # monthly and may be published later than the daily OI/volume archive.
        first = datetime.fromtimestamp(manifest["start"], UTC).date()
        last = min(now.date() - timedelta(days=1), datetime.fromtimestamp(manifest["end"] - 1, UTC).date())
        if last < first:
            note(db, "binance_archive", "waiting", "No completed UTC study day yet")
            return
        complete = {r[0] for r in db.execute("SELECT day FROM binance_archive GROUP BY day HAVING COUNT(*)=3")}
        # Cover new daily publications before revisiting dates with unpublished funding.
        sampled = {r[0] for r in db.execute("SELECT DISTINCT day FROM binance_archive")}
        dates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        candidates = [d for d in dates if d.isoformat() not in complete]
        if not candidates:
            return
        day = next((d for d in candidates if d.isoformat() not in sampled), candidates[0])
    errors, denials = [], []
    captured = 0
    for batch in iter_binance_gold(storage_root=Path(manifest["evidence"]), archive_date=day):
        if batch.get("error"):
            errors.append(f"{batch['kind']}: {batch['error']}")
            denials.append(batch.get("http_status"))
            continue
        captured += 1
        rows = batch["rows"]
        received = batch["retrieved_at"].timestamp()
        with db:
            if archived:
                db.execute(
                    "INSERT OR IGNORE INTO binance_archive VALUES (?,?,?,?,?)",
                    (day.isoformat(), batch["kind"], batch["raw_path"], len(rows), received),
                )
            if batch["kind"] == "kline":
                db.executemany(
                    "INSERT OR IGNORE INTO binance_minute VALUES (?,?,?,?)",
                    [
                        (int(r["event_time"].timestamp()) + 60, str(r["volume"]), str(r["taker_buy_volume"]), received)
                        for r in rows
                    ],
                )
            else:
                last_row = rows[-1]
                db.execute(
                    "INSERT OR IGNORE INTO sample VALUES (?,?,?,?,?)",
                    (
                        "binance_" + batch["kind"],
                        received,
                        last_row["event_time"].timestamp(),
                        batch["raw_path"],
                        json.dumps(last_row, default=str),
                    ),
                )
    source = "binance_archive" if archived else "binance_rest"
    if errors:
        note(db, source, "partial" if captured else "unavailable", " | ".join(errors)[:450])
        if not archived and not captured and all(code in (401, 403, 451) for code in denials):
            return 86400
    else:
        note(db, source, "captured", str(day or "live"))
