"""Two public USD-M feeds for XAUUSDT: displayed top 20 and taker aggregates."""

import json
import math
import time
from contextlib import ExitStack, contextmanager
from queue import Empty, Full, Queue
from threading import Event, Thread

from websockets.sync.client import connect

# Research freshness budget for the 100 ms displayed-depth feed. Executions
# are event-driven; silence on the trade socket alone is a valid observation.
MAX_DEPTH_SILENCE_SECONDS = 10


@contextmanager
def binance_socket(urls):
    """Receive from both official channel families; loss of either ends the segment."""
    queue = Queue(maxsize=512)
    done = Event()

    def forward(socket):
        while not done.is_set():
            try:
                item = socket.recv(timeout=1)
            except TimeoutError:
                continue
            except Exception as exc:
                item = exc
            enqueued = time.monotonic()
            while not done.is_set():
                try:
                    queue.put((enqueued, item), timeout=0.5)
                    break
                except Full:
                    continue
            if isinstance(item, Exception):
                break

    class Feed:
        def recv(self, *, timeout):
            try:
                enqueued, item = queue.get(timeout=timeout)
            except Empty:
                raise TimeoutError from None
            if isinstance(item, Exception):
                raise item
            if time.monotonic() - enqueued > MAX_DEPTH_SILENCE_SECONDS:
                raise ValueError("Binance receiver backlog exceeded the depth freshness budget")
            return item

    with ExitStack() as stack:
        sockets = [stack.enter_context(connect(url, open_timeout=10, close_timeout=2)) for url in urls]
        threads = [Thread(target=forward, args=(s,), daemon=True) for s in sockets]
        for thread in threads:
            thread.start()
        try:
            yield Feed()
        finally:
            done.set()
            for thread in threads:
                thread.join(timeout=2)


class BinanceComparison:
    urls = (
        "wss://fstream.binance.com/public/ws/xauusdt@depth20@100ms",
        "wss://fstream.binance.com/market/ws/xauusdt@aggTrade",
    )

    def __init__(self):
        self.book_id = None
        self.trade_id = None

    @property
    def ready(self):
        return self.book_id is not None and self.trade_id is not None

    def subscriptions(self):
        return []

    def feed(self, frame, received_at):
        data = json.loads(frame)
        if data["s"] != "XAUUSDT" or data.get("st", 1) != 1:
            raise ValueError("Binance USD-M instrument mismatch")
        at = data["T"] / 1000
        if data["e"] == "aggTrade":
            ident = data["a"]
            if ident == self.trade_id:
                return []
            if self.trade_id is not None and ident != self.trade_id + 1:
                raise ValueError("gap in Binance aggregate trade IDs")
            price, size = float(data["p"]), float(data["q"])
            if not (
                math.isfinite(price) and math.isfinite(size) and price > 0 and size > 0 and type(data["m"]) is bool
            ):
                raise ValueError("invalid aggregate trade")
            self.trade_id = ident
            return [
                {
                    "kind": "trade",
                    "id": str(ident),
                    "side": "sell" if data["m"] else "buy",
                    "price": price,
                    "size": size,
                    "time": at,
                }
            ]
        if data["e"] != "depthUpdate":
            raise ValueError("unexpected Binance stream")
        reset = self.book_id is None
        if not reset and data["pu"] != self.book_id:
            raise ValueError("gap in Binance depth updates")
        bids, asks = [[(float(p), float(q)) for p, q in data[k]] for k in ("b", "a")]
        if not bids or not asks or len(bids) > 20 or len(asks) > 20 or bids[0][0] >= asks[0][0]:
            raise ValueError("invalid partial book")
        if any(not math.isfinite(v) or v <= 0 for pair in bids + asks for v in pair):
            raise ValueError("invalid Binance depth level")
        self.book_id = data["u"]
        return [{"kind": "book", "reset": reset, "time": at, "bids": bids, "asks": asks}]
