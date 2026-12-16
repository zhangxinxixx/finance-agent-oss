"""Bybit linear perpetual comparator using the existing gold book and trade decoder."""

import json
from uuid import uuid4

from apps.collectors.market.bybit_gold import BOOK, LIQUIDATION, TRADE, WS_URL, _Book, _events


class BybitComparison:
    url = WS_URL

    def __init__(self):
        self.book = _Book()
        self.request = uuid4().hex
        self.subscribed = False

    @property
    def ready(self):
        return self.subscribed and bool(self.book.update_id)

    def subscriptions(self):
        return [{"req_id": self.request, "op": "subscribe", "args": [BOOK, TRADE, LIQUIDATION]}]

    def feed(self, frame, received_at):
        msg = json.loads(frame)
        if "op" in msg:
            if msg["op"] == "subscribe" and msg.get("req_id") == self.request and msg.get("success") is True:
                self.subscribed = True
                return []
            if msg.get("op") == "ping" and msg.get("ret_msg") == "pong":
                return []
            raise ValueError(f"Bybit subscription/control failure: {str(msg)[:180]}")
        topic = msg["topic"]
        if topic == BOOK:
            self.book.apply(msg)
            row = self.book.row()
            return [
                {
                    "kind": "book",
                    "bids": row["bids"],
                    "asks": row["asks"],
                    "time": row["event_time"].timestamp(),
                    "reset": msg["type"] == "snapshot" or row["update_id"] == 1,
                }
            ]
        if topic not in (TRADE, LIQUIDATION):
            raise ValueError(f"unexpected Bybit topic {topic}")
        result = []
        for event in _events(msg, topic):
            if topic == TRADE:
                result.append(
                    {
                        "kind": "trade",
                        "id": event["trade_id"],
                        "side": event["side"].lower(),
                        "size": float(event["quantity"]),
                        "price": float(event["price"]),
                        "time": event["event_time"].timestamp(),
                    }
                )
            else:
                result.append(
                    {
                        "kind": "liquidation",
                        "id": event["event_key"],
                        "position_side": event["side"],
                        "size": float(event["quantity"]),
                        "bankruptcy_price": float(event["bankruptcy_price"]),
                        "time": event["event_time"].timestamp(),
                    }
                )
        return result
