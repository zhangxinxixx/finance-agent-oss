"""Bounded Bybit V5 linear XAUUSDT collection and explicit daily trade replay."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import islice
from pathlib import Path
from time import monotonic
from urllib.request import urlopen
from uuid import uuid4

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

from apps.runtime.immutable_artifact import immutable_text_item, write_immutable_artifact_bundle

SYMBOL = "XAUUSDT"
WS_URL = "wss://stream.bybit.com/v5/public/linear"
TRADE = f"publicTrade.{SYMBOL}"
BOOK = f"orderbook.50.{SYMBOL}"
LIQUIDATION = f"allLiquidation.{SYMBOL}"
ARCHIVE_URL = f"https://public.bybit.com/trading/{SYMBOL}"
ARCHIVE_ROWS = 2000
_RAW = Path("raw/bybit_gold")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def _number(value: str, *, zero: bool = False) -> Decimal:
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        raise ValueError(f"Invalid Bybit decimal string: {value!r}")
    number = Decimal(value)
    if not zero and not number:
        raise ValueError("Expected positive Bybit decimal")
    return number


def _integer(value: int, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"Expected positive integer for Bybit {field}: {value!r}")
    return value


def _milliseconds(value: int) -> datetime:
    # Live Bybit V5 times are Unix milliseconds. Reject seconds or microseconds.
    if not 10**12 <= _integer(value, "timestamp") < 10**13:
        raise ValueError(f"Invalid Bybit millisecond timestamp: {value!r}")
    return _EPOCH + timedelta(milliseconds=value)


def _market_fields(symbol: str, side: str, price: str, size: str) -> None:
    if symbol != SYMBOL or side not in ("Buy", "Sell"):
        raise ValueError(f"Invalid Bybit symbol/side: {symbol!r}, {side!r}")
    _number(price)
    _number(size)


def _trade(trade_id: str, event_time: datetime, side: str, price: str, size: str) -> dict:
    if not isinstance(trade_id, str) or not trade_id.strip():
        raise ValueError(f"Invalid Bybit trade ID: {trade_id!r}")
    return dict(event_time=event_time, trade_id=trade_id, side=side, price=price, quantity=size)


def _events(message: dict, topic: str) -> list[dict]:
    if message["type"] != "snapshot" or not isinstance(message["data"], list):
        raise ValueError(f"Invalid Bybit event envelope for {topic}")
    if topic == LIQUIDATION:
        # V5 has no liquidation ID. Hash the entire exchange message, including ts,
        # then its member index so equal events within one push retain multiplicity.
        packet = json.dumps(message, sort_keys=True, separators=(",", ":")).encode()
        packet_hash = hashlib.sha256(packet).digest()
    rows = []
    for index, event in enumerate(message["data"]):
        side, price, size = event["S"], event["p"], event["v"]
        _market_fields(event["s"], side, price, size)
        at = _milliseconds(event["T"])
        if topic == TRADE:
            rows.append(_trade(event["i"], at, side, price, size))
        else:
            key = hashlib.sha256(packet_hash + str(index).encode("ascii")).hexdigest()
            rows.append(dict(event_time=at, event_key=key, side=side, bankruptcy_price=price, quantity=size))
    return rows


class _Book:
    """One connection's book. A missing update ends the stream before publication."""

    def __init__(self) -> None:
        self.update_id = 0
        self.sequence = 0
        self.bids: dict[Decimal, tuple[str, str]] = {}
        self.asks: dict[Decimal, tuple[str, str]] = {}
        self.event_time: datetime

    def apply(self, message: dict) -> None:
        data = message["data"]
        if data["s"] != SYMBOL or message["type"] not in ("snapshot", "delta"):
            raise ValueError("Invalid Bybit orderbook symbol/type")
        update_id = _integer(data["u"], "update ID")
        sequence = _integer(data["seq"], "cross sequence")
        reset = message["type"] == "snapshot" or update_id == 1
        if reset:
            self.bids.clear()
            self.asks.clear()
        elif not self.update_id:
            raise ValueError("Bybit orderbook delta before snapshot")
        elif update_id != self.update_id + 1 or sequence < self.sequence:
            raise ValueError(
                f"Discontinuous Bybit book: u {self.update_id} -> {update_id}, seq {self.sequence} -> {sequence}"
            )

        for side, updates, reverse in ((self.bids, data["b"], True), (self.asks, data["a"], False)):
            if not isinstance(updates, list):
                raise ValueError("Invalid Bybit orderbook levels")
            for level in updates:
                if not isinstance(level, list) or len(level) != 2:
                    raise ValueError(f"Invalid Bybit orderbook level: {level!r}")
                price = _number(level[0])
                if _number(level[1], zero=not reset):
                    side[price] = (level[0], level[1])
                else:
                    side.pop(price, None)
            if len(side) > 50:
                for price in sorted(side, reverse=reverse)[50:]:
                    del side[price]
        if self.bids and self.asks and max(self.bids) >= min(self.asks):
            raise ValueError("Crossed Bybit orderbook")
        self.event_time = _milliseconds(message["cts"])
        self.update_id, self.sequence = update_id, sequence

    def row(self) -> dict:
        return dict(
            event_time=self.event_time,
            update_id=self.update_id,
            sequence=self.sequence,
            bids=[list(self.bids[p]) for p in sorted(self.bids, reverse=True)],
            asks=[list(self.asks[p]) for p in sorted(self.asks)],
        )


def _save(root: Path, relative: Path, content: str) -> str:
    write_immutable_artifact_bundle([immutable_text_item(root / relative, content)], storage_root=root)
    return relative.as_posix()


def _batch(kind: str, url: str, path: str, retrieved: datetime, rows: list[dict]) -> dict:
    return dict(kind=kind, source_url=url, raw_path=path, retrieved_at=retrieved, rows=rows, error=None)


def _windows(socket: ClientConnection, deadline: float) -> Iterator[list[tuple[datetime, str]]]:
    next_ping = monotonic() + 20
    while (now := monotonic()) < deadline:
        if now >= next_ping:
            socket.send('{"op":"ping"}')
            next_ping = now + 20
        end = min(now + 1, deadline)
        frames = []
        try:
            while (remaining := end - monotonic()) > 0:
                frame = socket.recv(timeout=remaining, decode=True)
                frames.append((datetime.now(UTC), frame))
        except TimeoutError:
            pass  # The receive timeout is the sampling boundary.
        except (ConnectionClosed, OSError):
            if frames:
                yield frames
            raise
        yield frames


def _decode_window(frames: list[tuple[datetime, str]], stream_id: str, book: _Book) -> tuple[bool, dict]:
    subscribed = False
    book_changed = False
    rows = {"trade": [], "liquidation": [], "orderbook": []}
    for _, frame in frames:
        message = json.loads(frame)
        if "op" in message:
            if message["op"] == "subscribe":
                if message.get("success") is not True or message.get("req_id") != stream_id:
                    raise ValueError(f"Bybit subscription rejected or mismatched: {message}")
                subscribed = True
            elif (message["op"], message.get("ret_msg")) != ("ping", "pong") or message.get("success") is not True:
                raise ValueError(f"Unexpected Bybit control message: {message}")
            continue
        _milliseconds(message["ts"])
        topic = message["topic"]
        if topic == BOOK:
            book.apply(message)
            book_changed = True
        elif topic in (TRADE, LIQUIDATION):
            rows["trade" if topic == TRADE else "liquidation"].extend(_events(message, topic))
        else:
            raise ValueError(f"Unexpected Bybit topic: {topic!r}")
    if book_changed:
        rows["orderbook"].append(book.row())
    return subscribed, rows


def iter_bybit_gold(*, storage_root: Path, duration_seconds: int) -> Iterator[dict]:
    """Yield confirmed events and the latest observed book per one-second receive window."""
    _integer(duration_seconds, "collection duration")
    stream_id = uuid4().hex
    directory = _RAW / "websocket" / datetime.now(UTC).date().isoformat() / stream_id
    subscribe = dict(req_id=stream_id, op="subscribe", args=[TRADE, BOOK, LIQUIDATION])
    book = _Book()
    pending = []
    acknowledged = False
    part = 0
    with connect(WS_URL, open_timeout=10, close_timeout=2) as socket:
        socket.send(json.dumps(subscribe))
        start = monotonic()
        for frames in _windows(socket, start + duration_seconds):
            if frames:
                # Numbered siblings replay one connection in arrival order from 00000000.
                records = [json.dumps({"source_url": WS_URL, "subscription": subscribe, "part": part})]
                records.extend(json.dumps({"received_at": at.isoformat(), "frame": frame}) for at, frame in frames)
                path = _save(storage_root, directory / f"{part:08}.ndjson", "\n".join(records) + "\n")
                part += 1
                try:
                    subscribed, rows = _decode_window(frames, stream_id, book)
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid Bybit frame in {path}: {exc}") from exc
                acknowledged |= subscribed
                pending.extend(_batch(k, WS_URL, path, frames[-1][0], v) for k, v in rows.items() if v)
            if acknowledged:
                yield from pending
                pending.clear()
            elif monotonic() >= start + 10:
                raise TimeoutError("Bybit subscription acknowledgement timed out")
    if not acknowledged:
        raise TimeoutError("Bybit subscription acknowledgement missing from collection window")
    if not book.update_id:
        raise ValueError("Bybit orderbook snapshot missing from collection window")


def iter_bybit_trade_archive(*, storage_root: Path, archive_date: date) -> Iterator[dict]:
    """Replay a single official UTC trading day in bounded, verbatim CSV chunks."""
    if type(archive_date) is not date:
        raise ValueError("Expected a single UTC archive date")
    day = archive_date.isoformat()
    url = f"{ARCHIVE_URL}/{SYMBOL}{day}.csv.gz"
    directory = _RAW / "trade_archive" / day
    with urlopen(url, timeout=30) as response, gzip.GzipFile(fileobj=response) as gzip_file:
        with io.TextIOWrapper(gzip_file, encoding="utf-8", newline="") as source:
            header = source.readline()
            fields = next(csv.reader([header]))
            required = {"timestamp", "symbol", "side", "size", "price", "trdMatchID"}
            if len(fields) != len(set(fields)) or not required.issubset(fields):
                raise ValueError(f"Invalid Bybit archive header at {url}: {fields!r}")
            part = 0
            while lines := list(islice(source, ARCHIVE_ROWS)):
                retrieved = datetime.now(UTC)
                content = header + "".join(lines)
                digest = hashlib.sha256(content.encode()).hexdigest()
                path = _save(storage_root, directory / f"{part:06}-{digest}.csv", content)
                rows = []
                for record in csv.DictReader(lines, fieldnames=fields, strict=True):
                    if None in record or None in record.values():
                        raise ValueError(f"Invalid Bybit archive row at {path}")
                    price, size, side = record["price"], record["size"], record["side"]
                    _market_fields(record["symbol"], side, price, size)
                    seconds = _number(record["timestamp"])
                    at = _EPOCH + timedelta(microseconds=int(seconds * 1_000_000))
                    if at.date() != archive_date:
                        raise ValueError(f"Trade timestamp outside Bybit archive day at {path}: {at}")
                    rows.append(_trade(record["trdMatchID"], at, side, price, size))
                if not rows:
                    raise ValueError(f"Bybit archive chunk has no trades at {path}")
                yield _batch("trade", url, path, retrieved, rows)
                part += 1
            if not part:
                raise ValueError(f"Bybit archive has no trades at {url}")
