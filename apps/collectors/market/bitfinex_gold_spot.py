"""Anonymous Bitfinex v2 XAUT/USD R0 and public trades, one connection per segment.

R0 subscribes to 100 *orders* per side. An ID can leave and re-enter that
window. A removal may reflect a fill, cancellation or depth-window change.
Its size is the last visible size. Its lifetime measures only the current
uninterrupted appearance and is unknown for IDs present in the snapshot.
"""

from __future__ import annotations

import json
import math
import zlib
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from itertools import zip_longest


_SYMBOL = "tXAUT:USD"
_DEPTH = 100
_BOOK_PARAMS = {"prec": "R0", "freq": "F0", "len": str(_DEPTH)}
_FLAGS = 32768 | 65536 | 131072  # TIMESTAMP, SEQ_ALL and OB_CHECKSUM
_CHANNELS = ("book", "trades")
_CHANNEL_TIMEOUT = 45  # Three Bitfinex heartbeat intervals, per channel.


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"invalid Bitfinex {field}: {value!r}")
    return value


def _number(value: object, field: str) -> Decimal:
    if type(value) not in (int, Decimal):
        raise ValueError(f"invalid Bitfinex {field}: {value!r}")
    number = Decimal(value)
    if not math.isfinite(float(number)) or (number and not float(number)):
        raise ValueError(f"unrepresentable Bitfinex {field}: {value!r}")
    return number


@dataclass(frozen=True, slots=True)
class _Order:
    id: int
    price: Decimal
    amount: Decimal
    first_seen: float | None
    large_entry_distance_bps: float | None = None

    @property
    def side(self) -> str:
        return "bid" if self.amount > 0 else "ask"


def _order_fields(row: list) -> tuple[int, Decimal, Decimal]:
    if not isinstance(row, list) or len(row) != 3:
        raise ValueError(f"invalid Bitfinex R0 order: {row!r}")
    order_id = _positive_int(row[0], "order ID")
    price, amount = _number(row[1], "order price"), _number(row[2], "order amount")
    if price < 0 or not amount:
        raise ValueError(f"invalid Bitfinex R0 price or amount: {row!r}")
    return order_id, price, amount


def _trade(row: list) -> dict:
    if not isinstance(row, list) or len(row) != 4:
        raise ValueError(f"invalid Bitfinex trade: {row!r}")
    trade_id = _positive_int(row[0], "trade ID")
    mts = _positive_int(row[1], "trade time")
    amount, price = _number(row[2], "trade amount"), _number(row[3], "trade price")
    if not amount or price <= 0:
        raise ValueError(f"invalid Bitfinex trade price or amount: {row!r}")
    return {
        "kind": "trade",
        "id": str(trade_id),
        "time": mts / 1000,
        "side": "buy" if amount > 0 else "sell",
        "size": float(abs(amount)),
        "price": float(price),
    }


def _checksum_amount(amount: Decimal) -> str:
    # The exchange joins JavaScript numbers, e.g. 0.000001 but 1e-7.
    number = amount.normalize()
    if -6 <= number.adjusted() < 21:
        return format(number, "f")
    return format(number, "e")


class BitfinexSpot:
    """Call subscriptions() on each new socket. A feed error ends that segment."""

    url = "wss://api-pub.bitfinex.com/ws/2"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._configured = False
        self._failed = False
        self._channels: dict[int, str] = {}
        self._synced: set[str] = set()
        self._sequence: int | None = None
        self._last_seen: dict[str, float] = {}
        self._orders: dict[int, _Order] = {}
        self._trade_ids: set[str] = set()
        self._touch = (None, None)
        self._recent_trades = deque()

    @property
    def ready(self) -> bool:
        return not self._failed and len(self._synced) == len(_CHANNELS)

    def subscriptions(self) -> list[dict]:
        self.reset()
        return [
            {"event": "conf", "flags": _FLAGS},
            {"event": "subscribe", "channel": "book", "symbol": _SYMBOL, **_BOOK_PARAMS},
            {"event": "subscribe", "channel": "trades", "symbol": _SYMBOL},
        ]

    def feed(self, frame: str, received_at: float) -> list[dict]:
        if self._failed:
            raise ValueError("Bitfinex segment ended; reconnect and resubscribe")
        try:
            if not math.isfinite(received_at):
                raise ValueError("invalid Bitfinex frame receipt time")
            for channel in _CHANNELS:
                last_seen = self._last_seen.setdefault(channel, received_at)
                if received_at < last_seen or received_at - last_seen > _CHANNEL_TIMEOUT:
                    raise ValueError(f"Bitfinex {channel} receipt time discontinuity")
            message = json.loads(frame, parse_float=Decimal)
            if isinstance(message, dict):
                self._control(message)
                return []
            return self._data(message, received_at)
        except ValueError:
            self._failed = True
            raise

    def _control(self, message: dict) -> None:
        event = message.get("event")
        if event == "info":
            platform = message.get("platform")
            available = isinstance(platform, dict) and platform.get("status") == 1
            if "code" not in message and message.get("version") == 2 and available:
                return
            raise ValueError(f"Bitfinex unavailable or requires reconnect: {message!r}")
        if event == "conf" and message.get("status") == "OK" and message.get("flags") == _FLAGS:
            self._configured = True
            return
        if event != "subscribed" or not self._configured:
            raise ValueError(f"Bitfinex subscription or connection event: {message!r}")
        channel, chan_id = message.get("channel"), _positive_int(message.get("chanId"), "channel ID")
        if message.get("symbol") != _SYMBOL or channel not in _CHANNELS:
            raise ValueError(f"unexpected Bitfinex channel or symbol: {message!r}")
        if channel == "book" and any(message.get(field) != value for field, value in _BOOK_PARAMS.items()):
            raise ValueError(f"unexpected Bitfinex book parameters: {message!r}")
        if chan_id in self._channels or channel in self._channels.values():
            raise ValueError(f"duplicate Bitfinex channel: {message!r}")
        self._channels[chan_id] = channel

    def _data(self, message: list, received_at: float) -> list[dict]:
        if not isinstance(message, list) or len(message) not in (4, 5):
            raise ValueError("invalid sequenced Bitfinex data frame")
        channel = self._channels.get(_positive_int(message[0], "channel ID"))
        if channel is None:
            raise ValueError(f"unsubscribed Bitfinex channel ID: {message[0]}")
        sequence = _positive_int(message[-2], "sequence")
        source_time = _positive_int(message[-1], "message time") / 1000
        if self._sequence is not None and sequence != self._sequence + 1:
            raise ValueError(f"Bitfinex sequence discontinuity: {self._sequence} -> {sequence}")
        self._sequence = sequence
        fields = message[1:-2]
        synced = channel in self._synced
        if synced:
            self._last_seen[channel] = received_at
        if fields == ["hb"]:
            return []
        if not synced:
            if len(fields) != 1 or not isinstance(fields[0], list):
                raise ValueError(f"expected Bitfinex {channel} snapshot")
            if channel == "trades":
                rows = fields[0]
                self._trade_ids.update(_trade(row)["id"] for row in rows)
                if len(self._trade_ids) != len(rows):
                    raise ValueError("duplicate Bitfinex trade ID in snapshot")
                result = []
            else:
                result = [self._book_snapshot(fields[0], source_time)]
            self._synced.add(channel)
            self._last_seen[channel] = received_at
            return result
        match channel, fields:
            case "book", ["cs", checksum]:
                self._check_crc(checksum)
                return []
            case "book", [row]:
                return self._update_order(row, received_at, source_time)
            case "trades", ["te" | "tu", row]:
                trade = _trade(row)
                if trade["id"] in self._trade_ids:
                    return []
                self._trade_ids.add(trade["id"])
                self._recent_trades.append((received_at, trade))
                while self._recent_trades[0][0] < received_at - 2:
                    self._recent_trades.popleft()
                return [trade]
        raise ValueError(f"unexpected Bitfinex {channel} update: {fields!r}")

    def _book_snapshot(self, rows: list, source_time: float) -> dict:
        for row in rows:
            order_id, price, amount = _order_fields(row)
            if not price or order_id in self._orders:
                raise ValueError(f"invalid Bitfinex R0 snapshot order: {order_id}")
            self._orders[order_id] = _Order(order_id, price, amount, None)
        bid_count = sum(order.amount > 0 for order in self._orders.values())
        if max(bid_count, len(rows) - bid_count) > _DEPTH:
            raise ValueError("Bitfinex R0 snapshot exceeds subscribed depth")
        return self._book(source_time, reset=True)

    def _update_order(self, row: list, received_at: float, source_time: float) -> list[dict]:
        order_id, price, amount = _order_fields(row)
        previous = self._orders.get(order_id)
        if previous is not None and (amount > 0) != (previous.amount > 0):
            raise ValueError(f"Bitfinex R0 side mismatch for order {order_id}")
        events = []
        opposite = self._touch[1 if amount > 0 else 0]
        if price:
            first_seen = received_at if previous is None else previous.first_seen
            entry_distance = None
            if previous is None and self.ready and opposite:
                same_side = [abs(o.amount) for o in self._orders.values() if (o.amount > 0) == (amount > 0)]
                if same_side and sum(q <= abs(amount) for q in same_side) / len(same_side) >= 0.95:
                    entry_distance = float(10000 * abs(price - opposite) / opposite)
            elif previous and price == previous.price and amount == previous.amount:
                entry_distance = previous.large_entry_distance_bps
            self._orders[order_id] = _Order(order_id, price, amount, first_seen, entry_distance)
        else:
            if previous is None:
                raise ValueError(f"Bitfinex R0 removal of unknown order {order_id}")
            del self._orders[order_id]
            events.append(
                {
                    "kind": "removal",
                    "order_id": str(order_id),
                    "time": source_time,
                    "visible_seconds": None if previous.first_seen is None else received_at - previous.first_seen,
                    "side": previous.side,
                    "price": float(previous.price),
                    "size": float(abs(previous.amount)),
                }
            )
            age = events[0]["visible_seconds"]
            if opposite and previous.large_entry_distance_bps is not None and age is not None and age <= 2:
                exit_distance = float(10000 * abs(previous.price - opposite) / opposite)
                aggressor = "sell" if previous.amount > 0 else "buy"
                nearby_volume = sum(
                    trade["size"]
                    for t, trade in self._recent_trades
                    if t >= previous.first_seen
                    and trade["price"] == float(previous.price)
                    and trade["side"] == aggressor
                )
                events[0]["fast_large_order"] = {
                    "entry_distance_bps": previous.large_entry_distance_bps,
                    "exit_distance_bps": exit_distance,
                    "same_price_aggressor_base_observed": nearby_volume,
                    "approached_without_observed_trade": exit_distance < previous.large_entry_distance_bps
                    and exit_distance <= 5
                    and nearby_volume == 0,
                }
        events.append(self._book(source_time, reset=False))
        return events

    def _book(self, source_time: float, reset: bool) -> dict:
        bids, asks = {}, {}
        for order in self._orders.values():
            levels = bids if order.amount > 0 else asks
            levels[order.price] = levels.get(order.price, 0) + abs(order.amount)
        bid_prices = sorted(bids, reverse=True)
        ask_prices = sorted(asks)
        if bid_prices and ask_prices and bid_prices[0] >= ask_prices[0]:
            raise ValueError("locked or crossed Bitfinex R0 book")
        self._touch = (bid_prices[0] if bid_prices else None, ask_prices[0] if ask_prices else None)
        return {
            "kind": "book",
            "reset": reset,
            "time": source_time,
            "bids": [(float(p), float(bids[p])) for p in bid_prices],
            "asks": [(float(p), float(asks[p])) for p in ask_prices],
        }

    def _check_crc(self, expected: int) -> None:
        orders = self._orders.values()
        bids = sorted((o for o in orders if o.amount > 0), key=lambda o: (-o.price, o.id))[:25]
        asks = sorted((o for o in orders if o.amount < 0), key=lambda o: (o.price, o.id))[:25]
        parts = []
        for pair in zip_longest(bids, asks):
            for order in pair:
                if order is not None:
                    parts.extend((str(order.id), _checksum_amount(order.amount)))
        crc = zlib.crc32(":".join(parts).encode("ascii"))
        signed_crc = crc if crc < 2**31 else crc - 2**32
        if type(expected) is not int or expected != signed_crc:
            raise ValueError(f"Bitfinex R0 checksum mismatch: local {signed_crc}, exchange {expected!r}")
