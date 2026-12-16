"""Record one instrument per connection. Only entire synchronized UTC minutes qualify."""

import json
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect as ws_connect

from apps.collectors.market.binance_gold_comparison import MAX_DEPTH_SILENCE_SECONDS
from apps.worker.gold_spot_store import Journal, connect, note


class StreamGap(ValueError):
    pass


def stream_adapters():
    from apps.collectors.market.binance_gold_comparison import BinanceComparison
    from apps.collectors.market.bitfinex_gold_spot import BitfinexSpot
    from apps.collectors.market.bybit_gold_comparison import BybitComparison
    from apps.collectors.market.paxg_spot import CoinbaseSpot, KrakenSpot

    return {
        "bitfinex_xaut_usd": BitfinexSpot,
        "coinbase_paxg_usd": CoinbaseSpot,
        "kraken_paxg_usd": KrakenSpot,
        "bybit_xauusdt": BybitComparison,
        "binance_xauusdt": BinanceComparison,
    }


class Capture:
    def __init__(self, db, evidence, market, segment, now):
        from apps.features.market.spot_microstructure import MinuteFeatures

        self.feature_type = MinuteFeatures
        self.features = MinuteFeatures(market)
        self.db, self.evidence, self.market, self.segment = db, evidence, market, segment
        self.opened = int(now // 60) * 60
        self.journal = Journal(evidence, market, segment, self.opened)
        self.ready_at = None
        self.last_book = None
        self.last_depth_received = None
        self.liquidations = 0

    def advance(self, now):
        if self.market == "binance_xauusdt" and self.last_depth_received is not None:
            if not 0 <= now - self.last_depth_received <= MAX_DEPTH_SILENCE_SECONDS:
                raise StreamGap("Binance displayed depth is stale; a fresh book and trade segment is required")
        if now < self.opened or now >= self.opened + 120:
            raise StreamGap("receive clock crossed a gap")
        if now < self.opened + 60:
            return
        full = self.ready_at is not None and self.ready_at <= self.opened
        metrics = self.features.finish() if full else None
        if full and self.market == "bybit_xauusdt":
            metrics["observed_liquidation_events"] = self.liquidations
        self.journal.finish(self.db, complete=full, metrics=metrics)
        self.opened += 60
        self.journal = Journal(self.evidence, self.market, self.segment, self.opened)
        self.liquidations = 0
        if not full:
            self.features = self.feature_type(self.market)
            if self.last_book is not None:
                self.features.apply({**self.last_book, "reset": True}, self.opened)

    def frame(self, adapter, frame, now):
        self.journal.frames.append((now, frame))
        events = adapter.feed(frame, now)
        for event in events:
            kind = event["kind"]
            if kind == "book":
                if event.get("reset"):
                    self.ready_at = None
                    self.features = self.feature_type(self.market)
                self.last_book = event
                self.last_depth_received = now
            else:
                self.journal.facts.append((now, len(self.journal.frames) - 1, event))
            if kind == "liquidation":
                self.liquidations += 1
            else:
                self.features.apply(event, now)
        if adapter.ready and self.ready_at is None:
            self.ready_at = now
        elif not adapter.ready:
            self.ready_at = None


def _connection(db, evidence, market, factory, until, stop):
    started = time.time()
    segment = uuid4().hex
    adapter = factory()
    subscriptions = adapter.subscriptions()
    endpoints = adapter.urls if market == "binance_xauusdt" else [adapter.url]
    with db:
        db.execute(
            "INSERT INTO segment(id,market,started,endpoints,subscriptions) VALUES (?,?,?,?,?)",
            (segment, market, started, json.dumps(endpoints), json.dumps(subscriptions)),
        )
    cap = Capture(db, evidence, market, segment, started)
    reason = "capture_stopped"
    try:
        if market == "binance_xauusdt":
            from apps.collectors.market.binance_gold_comparison import binance_socket

            connection = binance_socket(adapter.urls)
        else:
            connection = ws_connect(adapter.url, open_timeout=12, close_timeout=3, max_size=8 * 1024 * 1024)
        with connection as sock:
            for sub in subscriptions:
                sock.send(json.dumps(sub))
            last_frame = time.time()
            next_ping = last_frame + 20
            while not stop.is_set():
                now = time.time()
                if now - last_frame > 45 or now < last_frame:
                    raise StreamGap("connection idle or local clock discontinuity")
                if now >= until:
                    if until == cap.opened + 60:
                        cap.advance(until)
                    reason = "study_window_complete"
                    break
                cap.advance(now)
                if now - started >= 86400:
                    reason = "daily_resubscription"
                    break
                if now >= next_ping and market == "bybit_xauusdt":
                    sock.send('{"op":"ping"}')
                    next_ping = now + 20
                if not adapter.ready and now - started > 35:
                    raise StreamGap("subscription or initial snapshot incomplete")
                try:
                    frame = sock.recv(timeout=max(0.01, min(1.0, cap.opened + 60 - now)))
                except TimeoutError:
                    continue
                received = time.time()
                if received - last_frame > 45 or received < last_frame:
                    raise StreamGap("gap before received frame")
                if received >= until:
                    if until == cap.opened + 60:
                        cap.advance(until)
                    reason = "study_window_complete"
                    break
                cap.advance(received)
                was_ready = adapter.ready
                cap.frame(adapter, frame, received)
                if adapter.ready and not was_ready:
                    note(db, market, "synchronized", segment)
                last_frame = received
    except BaseException as exc:
        reason = f"{type(exc).__name__}: {str(exc)[:400]}"
        raise
    finally:
        if cap.journal.frames:
            cap.journal.finish(db, complete=False, metrics=None)
        with db:
            db.execute("UPDATE segment SET stopped=?,reason=? WHERE id=?", (time.time(), reason, segment))


def record_market(root, manifest, market, factory, stop):
    until = manifest["end"]
    failures = 0
    with closing(connect(root)) as db:
        while time.time() < until and not stop.is_set():
            started = time.time()
            try:
                _connection(db, Path(manifest["evidence"]), market, factory, until, stop)
            except (WebSocketException, OSError, ValueError, KeyError, TypeError) as exc:
                # Local persistence errors must stop the writer; network and
                # invalid provider frames resume only from a new snapshot.
                if isinstance(exc, OSError) and exc.filename:
                    raise
                note(db, market, "gap", f"{type(exc).__name__}: {str(exc)[:400]}")
                failures = 1 if time.time() - started > 120 else failures + 1
                pause = (2, 10, 30)[failures - 1] if failures <= 3 else 300
                stop.wait(max(0, min(pause, until - time.time())))
            else:
                failures = 0
