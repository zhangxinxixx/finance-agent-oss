"""Coordinate a single privately stored, finite gold order-flow study."""

import fcntl
import json
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import partial
from pathlib import Path
from threading import Event

import httpx

from apps.features.market.spot_microstructure import compare_markets, price_lead_lag
from apps.worker.gold_spot_context import (
    L3Survival,
    binance_context,
    derivative_book,
    prepare_reference_history,
    references,
)
from apps.worker.gold_spot_store import (
    GC,
    MARKETS,
    REFERENCE,
    atomic_json,
    connect,
    note,
    read_manifest,
    status,
    utc,
)
from apps.worker.gold_spot_stream import record_market, stream_adapters

log = logging.getLogger(__name__)
SNAPSHOT_CLOSE_TOLERANCE = 1.0


def _snapshot_series(product, samples, cutoff):
    signals, close_prices = {}, {}
    previous_source_at = None
    for sample in samples:
        received, source_at = sample["received"], sample["event_time"]
        end = math.ceil(received / 60) * 60
        if source_at is None or end > cutoff or not source_at <= received <= end or end - source_at > 60:
            continue
        if previous_source_at is not None and source_at <= previous_source_at:
            continue
        previous_source_at = source_at
        obs = json.loads(sample["data"])
        signals[end] = {
            "market": product,
            "spread_bps": obs["spread_bps"],
            "mid": obs["mid"],
            "bbo_imbalance": obs["bbo_imbalance"],
            "microprice_offset_bps": 10000 * (obs["microprice"] / obs["mid"] - 1),
            "source_at": source_at,
            "received_at": received,
            "cutoff": end,
            "source_age_at_cutoff_s": end - source_at,
        }
        if end - source_at <= SNAPSHOT_CLOSE_TOLERANCE:
            close_prices[end] = obs["mid"]
    return signals, [(t, p, product) for t, p in close_prices.items()]


def _tail_coverage(db, end):
    return dict(
        db.execute(
            "SELECT ticker,count(*) FROM reference_bar WHERE (ticker=? AND end BETWEEN ? AND ?) "
            "OR (ticker=? AND end=?) GROUP BY ticker",
            (REFERENCE, end, end + 900, GC, end),
        )
    )


def _reference_delay(db, ticker):
    row = db.execute("SELECT delay_seconds FROM reference_feed WHERE ticker=?", (ticker,)).fetchone()
    if row is None:  # A study collected by the original writer already has fact-local publication delays.
        row = db.execute(
            "SELECT delay_seconds FROM reference_bar WHERE ticker=? ORDER BY end DESC LIMIT 1", (ticker,)
        ).fetchone()
    return row[0] if row is not None else 0


def _final_reference_due(db, end):
    return end + max(900 + _reference_delay(db, REFERENCE), _reference_delay(db, GC)) + 60


def _final_references(db, manifest, stop):
    end = manifest["end"]
    due = _final_reference_due(db, end)
    eligible_attempts = 0
    while eligible_attempts < 3:
        if stop.wait(max(0, due - time.time())):
            return False
        references(db, manifest)
        ready = _final_reference_due(db, end)
        counts = _tail_coverage(db, end)
        if counts.get(REFERENCE) == 16 and counts.get(GC) == 1:
            return True
        if time.time() < ready:
            # Wait shifts are bounded by the provider delay validated by the parser.
            due = ready
            continue
        eligible_attempts += 1
        if time.time() >= ready + 180:
            return True
        due = max(time.time() + 60, ready + 60)
    return True


def study_report(root, *, final=False):
    config = read_manifest(root)
    now = time.time()
    groups = {"spot": {}, "linear_perpetual": {}, "dated_futures": {}, "perpetual_snapshots": {}}
    expected = max(0, int((min(now, config["end"]) - config["start"]) // 60))
    with closing(connect(root, readonly=True)) as db:
        db.execute("BEGIN")
        closes = dict(
            db.execute(
                "SELECT end,close FROM reference_bar WHERE ticker=? AND end BETWEEN ? AND ?",
                (REFERENCE, config["start"], config["end"] + 900),
            )
        )
        common = None
        for market, (group, _) in MARKETS.items():
            if group == "spot":
                stamps = {r[0] for r in db.execute("SELECT end FROM minute WHERE market=? AND complete=1", (market,))}
                common = stamps if common is None else common.intersection(stamps)
        same_minutes = {}
        prices = {}
        snapshot_prices = {}
        for market, (group, _) in MARKETS.items():
            rows = [
                (r[0], json.loads(r[1]))
                for r in db.execute(
                    "SELECT end,metrics FROM minute WHERE market=? AND complete=1 ORDER BY end", (market,)
                )
            ]
            study = compare_markets({market: rows}, closes)
            result = study["markets"][market]
            prices[market] = [(t, v.get("mid"), v.get("book_start_received_at")) for t, v in rows]
            groups[group][market] = {
                **result,
                "coverage_fraction": len(rows) / expected if expected else None,
                "last_minute": rows[-1][1] if rows else None,
            }
            if group == "spot":
                matched = [(t, v) for t, v in rows if t in common]
                same_minutes[market] = compare_markets({market: matched}, closes)["markets"][market]
        prices[REFERENCE] = [(t, v, REFERENCE) for t, v in closes.items()]
        prices[GC] = [
            (r[0], r[1], r[2])
            for r in db.execute(
                "SELECT end,close,contract FROM reference_bar WHERE ticker=? AND contract IS NOT NULL AND end BETWEEN ? AND ?",
                (GC, config["start"], config["end"]),
            )
        ]
        for key, group in (("cde_product", "dated_futures"), ("intx_product", "perpetual_snapshots")):
            product = config[key]
            samples = list(
                db.execute(
                    "SELECT received,event_time,data FROM sample WHERE market=? AND received>=? AND received<? ORDER BY received",
                    (product, config["start"], config["end"]),
                )
            )
            signals, snapshot_prices[product] = _snapshot_series(product, samples, min(now, config["end"]))
            s = compare_markets({product: list(signals.items())}, closes)["markets"][product]
            groups[group][product] = {
                "samples": len(samples),
                "qualified_minutes": len(signals),
                "near_close_samples": len(snapshot_prices[product]),
                "last_forecast_input": next(reversed(signals.values()), None),
                "last": json.loads(samples[-1]["data"]) if samples else None,
                "xauusd_forward": s["xauusd_forward"],
            }
        previous = surviving = unchanged = intervals = 0
        for row in db.execute(
            "SELECT data FROM sample WHERE market='coinbase_l3' AND received>=? AND received<?",
            (config["start"], config["end"]),
        ):
            sample = json.loads(row[0])
            if sample["previous_orders"] is not None:
                previous += sample["previous_orders"]
                surviving += sample["survived_orders"]
                unchanged += sample["unchanged_orders"]
                intervals += 1
        archived = [
            dict(r) for r in db.execute("SELECT day,kind,count,raw_path FROM binance_archive ORDER BY day,kind")
        ]
        tail = _tail_coverage(db, config["end"])
        has_gaps = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_gap'").fetchone()
        recovery = (
            [
                dict(r)
                for r in db.execute(
                    "SELECT g.*, (SELECT count(*) FROM reference_bar b WHERE b.ticker=g.ticker AND b.end BETWEEN "
                    "g.first_close AND g.last_close) AS source_minutes_present FROM reference_gap g ORDER BY g.first_close,g.ticker"
                )
            ]
            if has_gaps
            else []
        )
    lag = price_lead_lag({**prices, **snapshot_prices})
    snapshot_pairs, stream_pairs = [], []
    for pair in lag["pairs"]:
        (
            snapshot_pairs if pair["left"] in snapshot_prices or pair["right"] in snapshot_prices else stream_pairs
        ).append(pair)
    return {
        "window_status": "elapsed" if final else "collecting",
        "start_utc": utc(config["start"]),
        "end_utc": utc(config["end"]),
        "generated_at": utc(now),
        "scheduled_minutes_elapsed": expected,
        "execution_allowed": False,
        "definitions": study["definitions"],
        "markets_by_type": groups,
        "same_minute_spot_comparison": {"minutes": len(common or ()), "markets": same_minutes},
        "price_lead_lag": {**lag, "pairs": stream_pairs},
        "snapshot_price_lead_lag": {
            "pairs": snapshot_pairs,
            "maximum_preclose_age_seconds": SNAPSHOT_CLOSE_TOLERANCE,
            "method": "Both source and receipt must be at or before the cutoff and within its last second. "
            "Returns need consecutive qualifying endpoints; these are approximate closes.",
        },
        "reference_recovery": recovery,
        "final_reference_tail": {
            "xauusd_required_closes": 16,
            "xauusd_observed_closes": tail.get(REFERENCE, 0),
            "gc_end_close_observed": bool(tail.get(GC)),
            "status": "waiting"
            if not final
            else "complete"
            if tail.get(REFERENCE) == 16 and tail.get(GC)
            else "incomplete",
        },
        "coinbase_l3": {
            "intervals_45_to_90_seconds": intervals,
            "order_exposures": previous,
            "id_survival_fraction": surviving / previous if previous else None,
            "unchanged_price_size_fraction": unchanged / previous if previous else None,
            "cancel_ratio": None,
        },
        "binance_archive": archived,
        "target": REFERENCE,
        "forward_label_reference_closes": len(closes),
    }


def _periodic(root, manifest, source, interval, collect, stop):
    with closing(connect(root)) as db:
        while time.time() < manifest["end"] and not stop.is_set():
            started = time.time()
            try:
                retry_after = collect(db, manifest)
                delay = max(interval, retry_after or 0)
                if source in (manifest["cde_product"], manifest["intx_product"]):
                    # Start the two public REST requests shortly before a UTC boundary.
                    # Actual exchange time and receipt, not scheduling, determine eligibility.
                    phase = math.ceil((started + interval / 2 + 2) / interval) * interval - 2
                    delay = max(0, phase - time.time())
            except (httpx.HTTPError, ConnectionError, TimeoutError, ValueError, KeyError) as exc:
                note(db, source, "unavailable", f"{type(exc).__name__}: {str(exc)[:450]}")
                delay = (
                    max(interval, 900)
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403, 404, 429)
                    else interval
                )
                if source == manifest["intx_product"]:
                    delay = max(delay, 1800)
            stop.wait(max(0, min(delay, manifest["end"] - time.time())))


def run(root: Path, stop: Event):
    manifest = read_manifest(root)
    with (root / "writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (root / "final.json").is_file():
            return
        marker = Path(manifest["evidence"]) / ".study-id"
        if marker.read_text().strip() != manifest["study_id"]:
            raise RuntimeError("The evidence directory belongs to another study")
        with closing(connect(root)) as db, db:
            prepare_reference_history(db, manifest)
            db.execute("UPDATE segment SET reason='writer_interrupted' WHERE stopped IS NULL AND reason IS NULL")
        stop.wait(max(0, manifest["start"] - time.time()))
        jobs = stream_adapters()
        contexts = [
            ("chart_reference", 900, references),
            ("coinbase_l3", 60, L3Survival()),
            (manifest["cde_product"], 60, partial(derivative_book, key="cde_product")),
            (manifest["intx_product"], 60, partial(derivative_book, key="intx_product")),
            ("binance_rest", 300, partial(binance_context, archived=False)),
            ("binance_archive", 3600, partial(binance_context, archived=True)),
        ]
        with ThreadPoolExecutor(max_workers=len(jobs) + len(contexts)) as pool:
            workers = [pool.submit(record_market, root, manifest, k, v, stop) for k, v in jobs.items()]
            workers += [pool.submit(_periodic, root, manifest, k, t, fn, stop) for k, t, fn in contexts]
            next_report = 0
            try:
                while not stop.is_set() and time.time() < manifest["end"]:
                    for worker in workers:
                        if worker.done():
                            worker.result()
                            if time.time() < manifest["end"]:
                                raise RuntimeError("Study worker exited before end of window")
                    current = status(root)
                    atomic_json(root / "status.json", current)
                    if time.time() >= next_report:
                        atomic_json(root / "report.json", study_report(root))
                        # Publish the first complete minute before switching to hourly reports.
                        next_report = time.time() + (
                            3600 if any(m["complete_minutes"] for m in current["markets"]) else 30
                        )
                    stop.wait(max(0, min(15, manifest["end"] - time.time())))
            except BaseException:
                stop.set()
                raise
        for worker in workers:
            worker.result()
        atomic_json(root / "status.json", status(root))
        if stop.is_set():
            return
        with closing(connect(root)) as db:
            if not _final_references(db, manifest, stop):
                return
        final = study_report(root, final=True)
        atomic_json(root / "report.json", final)
        atomic_json(root / "status.json", status(root))
        atomic_json(root / "final.json", final)
