import csv
import gzip
import hashlib
import io
import json
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

import pytest

from apps.collectors.market import bybit_gold as bybit

MS = 1_800_000_000_000
AT = datetime(2027, 1, 15, 8, tzinfo=UTC)
EVENT = {"T": MS, "s": "XAUUSDT", "S": "Buy", "v": "0.025", "p": "120.10"}


def book(u=5, seq=125, bids=None, asks=None, kind="snapshot"):
    return {
        "topic": bybit.BOOK, "type": kind, "ts": MS + 1, "cts": MS,
        "data": {
            "s": "XAUUSDT", "u": u, "seq": seq,
            "b": [["100", "1"], ["99", "2"]] if bids is None else bids,
            "a": [["102", "1"], ["101", "2"]] if asks is None else asks,
        },
    }


def events(topic, *data):
    return {"topic": topic, "type": "snapshot", "ts": MS + 1, "data": list(data)}


class Feed:
    """Scripted wire messages and monotonic time, including actual recv timeouts."""

    def __init__(self, monkeypatch, messages):
        self.messages = list(messages)
        self.now = 0.0
        self.sent = []
        monkeypatch.setattr(bybit, "monotonic", lambda: self.now)
        monkeypatch.setattr(bybit, "connect", lambda *_args, **_kwargs: nullcontext(self))

    def send(self, frame):
        self.sent.append(json.loads(frame))

    def recv(self, timeout, decode):
        assert decode is True
        if not self.messages or self.messages[0][0] > self.now + timeout:
            self.now += timeout
            raise TimeoutError
        self.now, message = self.messages.pop(0)
        if isinstance(message, Exception):
            raise message
        if message == "ack":
            message = {"op": "subscribe", "success": True, "req_id": self.sent[0]["req_id"]}
        return json.dumps(message)


def test_websocket_ack_after_snapshot_batches_raw_and_retains_liquidation_multiplicity(tmp_path, monkeypatch):
    trades = events(bybit.TRADE, {**EVENT, "i": "match-1"}, {**EVENT, "i": "match-2", "S": "Sell"})
    liquidations = events(bybit.LIQUIDATION, EVENT, EVENT)
    delta = book(6, 5834, [["100.00", "0"], ["98", "3"]], [["102", "7"]], "delta")
    feed = Feed(monkeypatch, [
        (0.1, book()), (0.2, trades), (1.1, delta), (1.2, "ack"), (1.3, liquidations),
        (2.1, dict(reversed(list(liquidations.items())))),
    ])
    iterator = bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=3)
    first = next(iterator)
    assert feed.now == 2 and feed.sent[0]["args"] == [bybit.TRADE, bybit.BOOK, bybit.LIQUIDATION]
    batches = [first, *iterator]
    assert all(batch["retrieved_at"].utcoffset() == timedelta(0) and batch["error"] is None for batch in batches)
    assert all(batch["source_url"] == bybit.WS_URL and not Path(batch["raw_path"]).is_absolute() for batch in batches)
    trades, = [b["rows"] for b in batches if b["kind"] == "trade"]
    assert trades == [
        dict(event_time=AT, side=side, trade_id=tid, quantity="0.025", price="120.10")
        for side, tid in [("Buy", "match-1"), ("Sell", "match-2")]
    ]
    books = [b["rows"][0] for b in batches if b["kind"] == "orderbook"]
    assert books[0]["bids"] == [["100", "1"], ["99", "2"]]
    assert books[1] == dict(
        event_time=AT, update_id=6, sequence=5834, bids=[["99", "2"], ["98", "3"]], asks=[["101", "2"], ["102", "7"]]
    )
    first_push, replay = [b["rows"] for b in batches if b["kind"] == "liquidation"]
    assert replay == first_push and first_push[0]["event_key"] != first_push[1]["event_key"]
    assert first_push[0] == dict(
        event_key=first_push[0]["event_key"], event_time=AT, side="Buy", bankruptcy_price="120.10", quantity="0.025"
    )
    paths = sorted({tmp_path / b["raw_path"] for b in batches})
    assert [p.name for p in paths] == [f"{i:08}.ndjson" for i in range(3)]
    assert len({p.parent for p in paths}) == 1
    received = []
    for i, path in enumerate(paths):
        metadata, *records = map(json.loads, path.read_text().splitlines())
        assert metadata == dict(source_url=bybit.WS_URL, subscription=feed.sent[0], part=i)
        received.extend(json.loads(record["frame"]) for record in records)
    assert received[0] == book() and received[2] == delta and len(received) == 6


def test_orderbook_keeps_top_fifty_and_resets_on_snapshot_or_restart(monkeypatch, tmp_path):
    initial = book(bids=[[str(i), "1"] for i in range(49, 99)])
    insert = book(6, 900, [["99", "3"]], [], "delta")
    restart = book(1, 2, [["85", "6.0"]], [["93", "5"]], "delta")
    fresh = book(55, 960, [["91", "1"]], [["94", "2"]])
    Feed(monkeypatch, [(0, "ack"), (0.1, initial), (0.2, insert), (1.1, restart), (2.1, fresh)])
    batches = list(bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=4))
    assert [b["kind"] for b in batches] == ["orderbook"] * 3
    first, second, third = [b["rows"][0] for b in batches]
    assert len(first["bids"]) == 50 and first["bids"][0] == ["99", "3"] and first["bids"][-1][0] == "50"
    assert second["bids"] == [["85", "6.0"]] and second["asks"] == [["93", "5"]]
    assert third["bids"] == [["91", "1"]] and third["asks"] == [["94", "2"]]


@pytest.mark.parametrize("invalid", [
    book(4, 124, kind="delta"), book(7, 999, kind="delta"), book(6, 124, kind="delta"),
    book(6, 130, [["105", "1"]], [], "delta"), book(bids=[["100", "NaN"]]),
    book(6, 140, [["100", "-1"]], [], "delta"), book(seq=True),
])
def test_bad_book_aborts_after_previous_batch_and_keeps_failed_raw(tmp_path, monkeypatch, invalid):
    Feed(monkeypatch, [(0, "ack"), (0.1, book()), (1.1, invalid)])
    iterator = bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=3)
    assert next(iterator)["rows"][0]["update_id"] == 5
    with pytest.raises(ValueError):
        next(iterator)
    files = sorted(tmp_path.rglob("*.ndjson"))
    record = json.loads(files[-1].read_text().splitlines()[-1])
    assert len(files) == 2 and json.loads(record["frame"]) == invalid


@pytest.mark.parametrize(("messages", "error", "detail"), [
    ([(0, "ack"), (0.1, book(kind="delta"))], ValueError, "before snapshot"),
    ([(0, "ack")], ValueError, "snapshot missing"),
    ([(0, book())], TimeoutError, "acknowledgement"),
    ([(0, book()), (1.1, {"op": "subscribe", "success": False, "ret_msg": "bad topic"})], ValueError, "bad topic"),
    ([(0, book()), (0.1, {"op": "subscribe", "success": True, "req_id": "foreign"})], ValueError, "mismatched"),
])
def test_subscription_and_initial_snapshot_are_required(tmp_path, monkeypatch, messages, error, detail):
    Feed(monkeypatch, messages)
    with pytest.raises(error, match=detail):
        next(bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=2))


@pytest.mark.parametrize("overrides", [
    {"s": "PAXGUSDT"}, {"S": "Long"}, {"T": True}, {"T": MS // 1000}, {"v": "0"},
    {"p": "Infinity"}, {"i": ""}, {"i": None}, {"v": 0.123},
])
def test_invalid_market_fields_never_become_evidence_rows(tmp_path, monkeypatch, overrides):
    trade = events(bybit.TRADE, {**EVENT, "i": "match", **overrides})
    Feed(monkeypatch, [(0, "ack"), (0.1, book()), (0.2, trade)])
    with pytest.raises(ValueError):
        next(bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=1))


def test_disconnect_surfaces_after_received_data_and_new_session_requires_snapshot(tmp_path, monkeypatch):
    failure = ConnectionResetError("wire lost")
    Feed(monkeypatch, [(0, "ack"), (0.1, book()), (0.2, failure)])
    iterator = bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=10)
    assert next(iterator)["kind"] == "orderbook"
    with pytest.raises(ConnectionResetError) as info:
        next(iterator)
    assert info.value is failure
    Feed(monkeypatch, [(0, "ack"), (0.1, book(6, 300, kind="delta"))])
    with pytest.raises(ValueError, match="before snapshot"):
        next(bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=1))


def test_failed_connection_propagates_without_switching_endpoint(tmp_path, monkeypatch):
    attempts = []
    failure = OSError("HTTP 403 from the exchange")

    def rejected(url, **kwargs):
        attempts.append(url)
        raise failure

    monkeypatch.setattr(bybit, "connect", rejected)
    with pytest.raises(OSError) as info:
        next(bybit.iter_bybit_gold(storage_root=tmp_path, duration_seconds=5))
    assert info.value is failure and attempts == [bybit.WS_URL] and not list(tmp_path.iterdir())


HEADER = "timestamp,symbol,side,size,price,trdMatchID,other\r\n"
ROW = "1800000000.1234,XAUUSDT,Sell,0.001,100.00,match-{},extra\r\n"


def test_daily_archive_streams_exact_raw_chunks_with_stable_replay(tmp_path, monkeypatch):
    lines = [ROW.format(i) for i in range(5)]
    compressed = gzip.compress((HEADER + "".join(lines)).encode())
    monkeypatch.setattr(bybit, "ARCHIVE_ROWS", 2)
    monkeypatch.setattr(bybit, "urlopen", lambda url, timeout: io.BytesIO(compressed))

    def replay():
        return list(bybit.iter_bybit_trade_archive(storage_root=tmp_path, archive_date=AT.date()))

    batches = replay()
    assert [len(b["rows"]) for b in batches] == [2, 2, 1]
    paths = [b["raw_path"] for b in batches]
    mtimes = [(tmp_path / p).stat().st_mtime_ns for p in paths]
    assert [b["raw_path"] for b in replay()] == paths and [(tmp_path / p).stat().st_mtime_ns for p in paths] == mtimes
    for i, batch in enumerate(batches):
        assert batch["error"] is None and batch["kind"] == "trade" and batch["retrieved_at"].tzinfo is UTC
        assert batch["source_url"] == "https://public.bybit.com/trading/XAUUSDT/XAUUSDT2027-01-15.csv.gz"
        content = (tmp_path / batch["raw_path"]).read_bytes().decode()
        assert content == HEADER + "".join(lines[2*i:2*i+2])
        for row, source in zip(batch["rows"], csv.DictReader(io.StringIO(content)), strict=True):
            assert row == dict(
                event_time=AT + timedelta(microseconds=123400), trade_id=source["trdMatchID"], side="Sell",
                price="100.00", quantity="0.001",
            )


def test_first_replay_batch_is_available_while_http_download_is_incomplete(tmp_path, monkeypatch):
    lines = [ROW.format(hashlib.sha256(str(i).encode()).hexdigest()) for i in range(3000)]
    payload = gzip.compress((HEADER + "".join(lines)).encode())
    response = io.BytesIO(payload)
    monkeypatch.setattr(bybit, "urlopen", lambda url, timeout: response)
    monkeypatch.setattr(bybit, "ARCHIVE_ROWS", 2)
    replay = bybit.iter_bybit_trade_archive(storage_root=tmp_path, archive_date=AT.date())
    assert len(next(replay)["rows"]) == 2
    assert 0 < response.tell() < len(payload)
    replay.close()
    assert response.closed


@pytest.mark.parametrize("text,detail", [
    (HEADER, "no trades"), ("symbol,size\n", "header"),
    (HEADER + ROW.format("a").replace("1800000000", "1800100000"), "outside"),
    (HEADER + ROW.format("a").replace("XAUUSDT", "BTCUSDT"), "symbol"),
])
def test_bad_archive_data(tmp_path, monkeypatch, text, detail):
    monkeypatch.setattr(bybit, "urlopen", lambda url, timeout: io.BytesIO(gzip.compress(text.encode())))
    with pytest.raises(ValueError, match=detail):
        list(bybit.iter_bybit_trade_archive(storage_root=tmp_path, archive_date=AT.date()))


def test_unavailable_official_archive_propagates_http_status_and_url(tmp_path, monkeypatch):
    def missing(url, timeout):
        raise HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(bybit, "urlopen", missing)
    with pytest.raises(HTTPError) as info:
        list(bybit.iter_bybit_trade_archive(storage_root=tmp_path, archive_date=date(2000, 1, 1)))
    assert info.value.code == 404 and info.value.url.endswith("/XAUUSDT2000-01-01.csv.gz")
