"""Public PAXG spot feeds. Create one adapter per WebSocket connection.

The socket owner must time out a silent connection and discard the adapter on
close or feed error. Every book event contains the current sorted L2 book.
Coinbase sends all levels in 50 ms batches. Kraken sends up to 100 per side.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from decimal import Decimal, InvalidOperation
from itertools import chain
from zlib import crc32

import httpx


def _time(value: str) -> float:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError(f"missing source timezone in {value!r}")
    return stamp.timestamp()


def _number(raw: str | Decimal | int, *, allow_zero: bool = False) -> Decimal:
    if isinstance(raw, bool):
        raise ValueError("boolean price or quantity")
    value = Decimal(raw)
    if not value.is_finite() or value < 0 or (not allow_zero and value == 0):
        raise ValueError(f"invalid price or quantity {raw!r}")
    as_float = float(value)
    if not math.isfinite(as_float) or (value and not as_float):
        raise ValueError(f"value outside event numeric range {raw!r}")
    return value


def _id(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"invalid exchange sequence or trade ID {value!r}")
    return value


def _symbol(actual: str, expected: str) -> None:
    if actual != expected:
        raise ValueError(f"expected {expected}, received {actual}")


def _trade(trade_id: int, side: str, price, size, timestamp: str) -> dict:
    if side not in ("buy", "sell"):
        raise ValueError(f"unknown trade side {side!r}")
    return {
        "kind": "trade",
        "id": str(trade_id),
        "side": side,
        "price": float(_number(price)),
        "size": float(_number(size)),
        "time": _time(timestamp),
    }


def fetch_coinbase_l3(*, client: httpx.Client) -> tuple[bytes, int, dict[str, tuple[str, float, float]]]:
    """Return original response body, sequence and resting ID -> (buy/sell, price, size)."""
    response = client.get("https://api.exchange.coinbase.com/products/PAXG-USD/book", params={"level": 3})
    response.raise_for_status()
    payload = response.json()
    sequence = _id(payload["sequence"])
    orders = {}
    for side, key in (("buy", "bids"), ("sell", "asks")):
        rows = payload[key]
        if not isinstance(rows, list):
            raise ValueError(f"invalid Coinbase L3 {key} array")
        for price, size, order_id in rows:
            if not isinstance(order_id, str) or not order_id or order_id in orders:
                raise ValueError("missing or duplicate Coinbase L3 order ID")
            orders[order_id] = (side, float(_number(price)), float(_number(size)))
    return response.content, sequence, orders


class _SpotSession:
    channels: frozenset[str]
    depth: int | None = None
    _silence_limit = 10  # Both feeds send one-second heartbeats during inactivity.

    def __init__(self) -> None:
        self._subscribed: set[str] = set()
        self._levels: dict[str, dict[Decimal, Decimal]] = {"buy": {}, "sell": {}}
        self._have_book = False
        self._have_trades = False
        self._last_id: int | None = None
        self._last_frame_at: float | None = None
        self._failed = False

    @property
    def ready(self) -> bool:
        return not self._failed and self._have_book and self._have_trades and self._subscribed == self.channels

    def feed(self, frame: str, received_at: float) -> list[dict]:
        if self._failed:
            raise ValueError("spot feed requires a new connection")
        try:
            if self._last_frame_at is not None and received_at - self._last_frame_at > self._silence_limit:
                raise ValueError("spot feed heartbeat timeout")
            self._last_frame_at = received_at
            message = json.loads(frame, parse_float=Decimal)
            if not isinstance(message, dict):
                raise ValueError("expected a spot feed object")
            return self._message(message, received_at)
        except (ValueError, TypeError, KeyError, IndexError, InvalidOperation, OverflowError) as exc:
            self._failed = True
            raise ValueError(f"{type(self).__name__} requires resync: {exc}") from exc

    def _message(self, message: dict, received_at: float) -> list[dict]:
        raise NotImplementedError

    def _new_trade(self, trade_id: int) -> bool:
        if not self._have_trades:
            raise ValueError("live trade before initial trade snapshot")
        if self._last_id is not None:
            if trade_id <= self._last_id:
                return False
            if trade_id != self._last_id + 1:
                raise ValueError(f"trade ID gap {self._last_id} -> {trade_id}")
        self._last_id = trade_id
        return True

    def _begin_book(self, reset: bool) -> None:
        if reset:
            for levels in self._levels.values():
                levels.clear()
        elif not self._have_book:
            raise ValueError("book update before snapshot")

    def _set_level(self, side: str, price, size, reset: bool) -> None:
        levels = self._levels[side]
        price = _number(price)
        size = _number(size, allow_zero=not reset)
        if reset and price in levels:
            raise ValueError(f"duplicate snapshot level {side} {price}")
        levels.pop(price, None)
        if size:
            levels[price] = size

    def _book_event(self, reset: bool, timestamp: str | None, checksum: int | None = None) -> dict:
        bids = sorted(self._levels["buy"].items(), reverse=True)
        asks = sorted(self._levels["sell"].items())
        if not bids or not asks or bids[0][0] >= asks[0][0]:
            raise ValueError("empty or crossed spot book")
        if self.depth is not None:
            # Kraken doesn't send delete messages for levels displaced beyond depth.
            for levels, side in ((bids, "buy"), (asks, "sell")):
                for price, _ in levels[self.depth :]:
                    del self._levels[side][price]
                del levels[self.depth :]
        if checksum is not None:
            digits = "".join(
                format(number, "f").replace(".", "").lstrip("0")
                for level in chain(asks[:10], bids[:10])
                for number in level
            )
            actual = crc32(digits.encode("ascii"))
            if actual != checksum:
                raise ValueError(f"Kraken book checksum {actual} != {checksum}")
        self._have_book = True
        return {
            "kind": "book",
            "bids": [(float(p), float(q)) for p, q in bids],
            "asks": [(float(p), float(q)) for p, q in asks],
            "time": _time(timestamp) if timestamp is not None else None,
            "reset": reset,
        }


class CoinbaseSpot(_SpotSession):
    url = "wss://ws-feed.exchange.coinbase.com"
    symbol = "PAXG-USD"
    channels = frozenset({"level2_batch", "matches", "heartbeat"})

    def __init__(self) -> None:
        super().__init__()
        self._heartbeat_at: float | None = None
        self._heartbeat_id: int | None = None

    def subscriptions(self) -> list[dict]:
        return [{"type": "subscribe", "product_ids": [self.symbol], "channels": sorted(self.channels)}]

    def _message(self, message: dict, received_at: float) -> list[dict]:
        kind = message["type"]
        if kind == "error":
            raise ValueError(f"{message.get('message')}: {message.get('reason')}")
        if kind == "subscriptions":
            self._subscribed = {
                "level2_batch" if item["name"] == "level2_50" else item["name"]
                for item in message["channels"]
                if self.symbol in item["product_ids"]
            }
            if self._subscribed != self.channels:
                raise ValueError(f"incomplete Coinbase subscriptions {sorted(self._subscribed)}")
            if self._heartbeat_at is None:
                self._heartbeat_at = received_at
            return []
        _symbol(message["product_id"], self.symbol)
        if self._heartbeat_at is not None and received_at - self._heartbeat_at > self._silence_limit:
            raise ValueError("Coinbase heartbeat timeout")
        if kind == "heartbeat":
            self._heartbeat_at = received_at
            reported_id = _id(message["last_trade_id"])
            if self._heartbeat_id is None or reported_id > self._heartbeat_id:
                self._heartbeat_id = reported_id
            if self._last_id is not None and self._heartbeat_id > self._last_id:
                raise ValueError(f"heartbeat reports missing trades {self._last_id} -> {self._heartbeat_id}")
            return []
        if kind == "last_match":
            if self._have_trades:
                raise ValueError("unexpected Coinbase last_match during live stream")
            self._last_id = _id(message["trade_id"])
            if self._heartbeat_id is not None and self._heartbeat_id > self._last_id:
                raise ValueError("initial Coinbase trade is behind heartbeat")
            self._have_trades = True
            return []
        if kind == "match":
            trade_id = _id(message["trade_id"])
            if not self._new_trade(trade_id):
                return []
            taker_side = {"buy": "sell", "sell": "buy"}[message["side"]]
            return [_trade(trade_id, taker_side, message["price"], message["size"], message["time"])]
        if kind in ("snapshot", "l2update"):
            reset = kind == "snapshot"
            self._begin_book(reset)
            if reset:
                for side, key in (("buy", "bids"), ("sell", "asks")):
                    for price, size in message[key]:
                        self._set_level(side, price, size, reset)
            else:
                for side, price, size in message["changes"]:
                    self._set_level(side, price, size, reset)
            return [self._book_event(reset, message.get("time"))]
        raise ValueError(f"unexpected Coinbase message {kind!r}")


class KrakenSpot(_SpotSession):
    url = "wss://ws.kraken.com/v2"
    symbol = "PAXG/USD"
    channels = frozenset({"book", "trade"})
    depth = 100

    def subscriptions(self) -> list[dict]:
        return [
            {
                "method": "subscribe",
                "params": {
                    "channel": "book",
                    "symbol": [self.symbol],
                    "snapshot": True,
                    "depth": self.depth,
                },
            },
            {"method": "subscribe", "params": {"channel": "trade", "symbol": [self.symbol], "snapshot": True}},
        ]

    def _message(self, message: dict, received_at: float) -> list[dict]:
        if "method" in message:
            if message["method"] != "subscribe" or message.get("success") is not True:
                raise ValueError(f"Kraken {message['method']}: {message.get('error')}")
            result = message["result"]
            _symbol(result["symbol"], self.symbol)
            channel = result["channel"]
            if channel not in self.channels or result["snapshot"] is not True:
                raise ValueError(f"unexpected Kraken subscription {result}")
            if channel == "book" and result["depth"] != self.depth:
                raise ValueError(f"unexpected Kraken subscription {result}")
            self._subscribed.add(channel)
            return []
        channel = message["channel"]
        if channel == "heartbeat":
            return []
        if channel == "status":
            (status,) = message["data"]
            if status["system"] != "online":
                raise ValueError(f"Kraken system is {status['system']}")
            return []
        kind = message["type"]
        if kind not in ("snapshot", "update"):
            raise ValueError(f"unexpected Kraken message {kind!r}")
        reset = kind == "snapshot"
        if channel == "book":
            (book,) = message["data"]
            _symbol(book["symbol"], self.symbol)
            self._begin_book(reset)
            for side, key in (("buy", "bids"), ("sell", "asks")):
                levels = book[key] if reset else book.get(key, [])
                for level in levels:
                    self._set_level(side, level["price"], level["qty"], reset)
            return [self._book_event(reset, book.get("timestamp"), _id(book["checksum"]))]
        if channel == "trade":
            if reset and self._have_trades:
                raise ValueError("unexpected Kraken trade snapshot during live stream")
            events = []
            for item in message["data"]:
                _symbol(item["symbol"], self.symbol)
                trade_id = _id(item["trade_id"])
                if reset:
                    if self._last_id is None or trade_id > self._last_id:
                        self._last_id = trade_id
                elif self._new_trade(trade_id):
                    events.append(_trade(trade_id, item["side"], item["price"], item["qty"], item["timestamp"]))
            if reset:
                self._have_trades = True
            return events
        raise ValueError(f"unexpected Kraken channel {channel!r}")
