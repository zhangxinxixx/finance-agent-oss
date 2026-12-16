import json

import httpx
import pytest

from apps.collectors.market.paxg_spot import CoinbaseSpot, KrakenSpot, fetch_coinbase_l3

TIME = "2026-11-28T07:02:29.436743Z"
EPOCH = 1795849349.436743


def cb(kind, **fields):
    return json.dumps({"type": kind, "product_id": "PAXG-USD", **fields})


def cb_ack(names=("level2_50", "matches", "heartbeat")):
    channels = [{"name": name, "product_ids": ["PAXG-USD"]} for name in names]
    return json.dumps({"type": "subscriptions", "channels": channels})


def kr_ack(channel):
    result = {"channel": channel, "symbol": "PAXG/USD", "snapshot": True}
    if channel == "book":
        result["depth"] = 100
    return json.dumps({"method": "subscribe", "success": True, "result": result})


def kr_trade(kind, *ids):
    trades = [
        {"symbol": "PAXG/USD", "trade_id": trade_id, "side": "buy", "price": 11, "qty": 0.5, "timestamp": TIME}
        for trade_id in ids
    ]
    return json.dumps({"channel": "trade", "type": kind, "data": trades})


# Literal wire numbers retain trailing zeroes required by the CRC. Re-encoding
# the snapshot through Python floats changes the checksum.
KR_BOOK = """{"channel":"book","type":"snapshot","data":[{"symbol":"PAXG/USD",
"bids":[{"price":9.90,"qty":2.0000},{"price":10.00,"qty":0.0100}],
"asks":[{"price":10.20,"qty":2.0000},{"price":10.10,"qty":1.2000}],
"checksum":3339220928,"timestamp":"2026-11-28T07:02:29.436743Z"}]}"""
KR_UPDATE = """{"channel":"book","type":"update","data":[{"symbol":"PAXG/USD",
"bids":[{"price":10.00,"qty":0}],
"asks":[{"price":10.20,"qty":0.51},{"price":10.20,"qty":0.3500},
{"price":10.30,"qty":1.0000},{"price":10.10,"qty":0.0000}],
"checksum":370884234,"timestamp":"2026-11-28T07:02:29.436743Z"}]}"""


def test_coinbase_real_ack_alias_full_depth_and_live_taker_side():
    spot = CoinbaseSpot()
    assert spot.url == "wss://ws-feed.exchange.coinbase.com"
    assert spot.subscriptions() == [
        {
            "type": "subscribe",
            "channels": ["heartbeat", "level2_batch", "matches"],
            "product_ids": ["PAXG-USD"],
        }
    ]
    assert spot.feed(cb_ack(), 1) == []
    bids = [[str(px), "4"] for px in range(1, 121)]
    (initial,) = spot.feed(cb("snapshot", bids=bids, asks=[["130", "2"], ["125", "3"]]), 1)
    assert initial["reset"] and initial["time"] is None
    assert initial["bids"] == [(px, 4) for px in range(120, 0, -1)]
    assert initial["asks"] == [(125, 3), (130, 2)]
    assert not spot.ready
    assert spot.feed(cb("last_match", trade_id=40), 2) == []
    assert spot.ready

    changes = [["buy", "120", "0"], ["sell", "125", ".3"], ["sell", "125", ".5"]]
    (book,) = spot.feed(cb("l2update", time=TIME, changes=changes), 3)
    assert book["bids"][0] == (119, 4) and book["asks"][0] == (125, 0.5)
    assert book["time"] == EPOCH and not book["reset"]
    for trade_id, maker, taker in [(41, "sell", "buy"), (42, "buy", "sell")]:
        frame = cb("match", trade_id=trade_id, side=maker, size="0.5", price="125", time=TIME)
        assert spot.feed(frame, 3) == [
            {"kind": "trade", "id": str(trade_id), "side": taker, "price": 125.0, "size": 0.5, "time": EPOCH}
        ]
        assert spot.feed(frame, 3) == []
    assert spot.feed(cb("heartbeat", last_trade_id=42), 3) == []


@pytest.mark.parametrize(
    "bad,reason",
    [
        (cb("heartbeat", last_trade_id=42), "heartbeat reports missing trades"),
        (cb("match", trade_id=42), "trade ID gap"),
        (cb("l2update", changes=[["sell", "11", "-1"]]), "invalid price or quantity"),
        (cb("l2update", changes=[["sell", "10", "1"]]), "crossed spot book"),
        (cb("l2update", changes=[["buy", "10", "0"]]), "empty or crossed"),
        (cb("l2update", product_id="BTC-USD", changes=[]), "expected PAXG-USD"),
        (cb_ack(("level2_50", "matches")), "incomplete Coinbase subscriptions"),
        (
            '{"type":"error","message":"Failed to subscribe","reason":"full channels now require authentication"}',
            "require authentication",
        ),
        (cb("match", trade_id=41, side="sell", size="2", price="NaN", time=TIME), "invalid price"),
        ("{", "requires resync"),
    ],
)
def test_coinbase_invalid_frame_invalidates_ready_session(bad, reason):
    spot = CoinbaseSpot()
    for frame in [cb_ack(), cb("last_match", trade_id=40), cb("snapshot", asks=[[11, 2]], bids=[[10, 1]])]:
        spot.feed(frame, 0)
    assert spot.ready
    with pytest.raises(ValueError, match=reason):
        spot.feed(bad, 1)
    assert not spot.ready
    with pytest.raises(ValueError, match="new connection"):
        spot.feed(cb("heartbeat", last_trade_id=40), 2)


def test_coinbase_high_water_on_heartbeat_before_initial_match_and_heartbeat_silence():
    spot = CoinbaseSpot()
    spot.feed(cb("heartbeat", last_trade_id=42), 1)
    spot.feed(cb("heartbeat", last_trade_id=40), 2)
    with pytest.raises(ValueError, match="behind heartbeat"):
        spot.feed(cb("last_match", trade_id=41), 3)
    spot = CoinbaseSpot()
    spot.feed(cb_ack(), 0)
    spot.feed(cb("snapshot", asks=[[11, 2]], bids=[[10, 1]]), 7)
    with pytest.raises(ValueError, match="heartbeat timeout"):
        spot.feed(cb("l2update", changes=[["buy", "10", "2"]]), 11)


@pytest.mark.parametrize(
    "adapter,frame",
    [
        (CoinbaseSpot, cb("l2update", changes=[])),
        (KrakenSpot, KR_UPDATE),
    ],
)
def test_update_requires_snapshot(adapter, frame):
    with pytest.raises(ValueError, match="before snapshot"):
        adapter().feed(frame, 0)


@pytest.mark.parametrize(
    "adapter,frame",
    [
        (CoinbaseSpot, cb("match", trade_id=41)),
        (KrakenSpot, kr_trade("update", 41)),
    ],
)
def test_trade_requires_initial_watermark(adapter, frame):
    with pytest.raises(ValueError, match="before initial trade snapshot"):
        adapter().feed(frame, 0)


def test_silence_breaks_kraken_session_even_when_next_frame_is_a_heartbeat():
    spot = KrakenSpot()
    spot.feed('{"channel":"heartbeat"}', 0)
    with pytest.raises(ValueError, match="heartbeat timeout"):
        spot.feed('{"channel":"heartbeat"}', 11)


def test_kraken_readiness_checksum_absolute_updates_and_trade_baseline():
    spot = KrakenSpot()
    assert spot.url == "wss://ws.kraken.com/v2"
    for request in spot.subscriptions():
        params = request["params"]
        assert request["method"] == "subscribe" and params["symbol"] == ["PAXG/USD"] and params["snapshot"]
        if params["channel"] == "book":
            assert params["depth"] == 100
        spot.feed(kr_ack(params["channel"]), 0)
    assert spot.feed(kr_trade("snapshot", 38, 39, 40), 0) == []
    assert not spot.ready
    (book,) = spot.feed(KR_BOOK, 1)
    assert spot.ready
    assert book == {
        "kind": "book",
        "bids": [(10.0, 0.01), (9.9, 2.0)],
        "asks": [(10.1, 1.2), (10.2, 2.0)],
        "reset": True,
        "time": EPOCH,
    }
    (next_book,) = spot.feed(KR_UPDATE, 2)
    assert next_book["bids"] == [(9.9, 2.0)] and next_book["asks"] == [(10.2, 0.35), (10.3, 1.0)]
    assert not next_book["reset"]
    trades = spot.feed(kr_trade("update", 40, 41, 41, 42), 2)
    assert [t["id"] for t in trades] == ["41", "42"]
    assert trades[0] == {"kind": "trade", "id": "41", "side": "buy", "size": 0.5, "price": 11.0, "time": EPOCH}
    with pytest.raises(ValueError, match="trade ID gap"):
        spot.feed(kr_trade("update", 44), 2)
    assert not spot.ready


def test_kraken_depth_eviction_and_checksum_covers_top_ten_only():
    from zlib import crc32

    def frame(kind, bids, top_bid):
        asks = [{"price": 102, "qty": 1}] if kind == "snapshot" else []
        # Ten descending integer bids with size 1 and a single ask at 102.
        digits = "1021" + "".join(f"{p}1" for p in range(top_bid, top_bid - 10, -1))
        data = {"bids": bids, "asks": asks, "checksum": crc32(digits.encode()), "symbol": "PAXG/USD"}
        return json.dumps({"channel": "book", "type": kind, "data": [data]})

    spot = KrakenSpot()
    spot.feed(frame("snapshot", [{"price": px, "qty": 1} for px in range(1, 101)], 100), 1)
    (book,) = spot.feed(frame("update", [{"price": 101, "qty": 1}], 101), 2)
    assert len(book["bids"]) == 100 and book["bids"][-1] == (2.0, 1.0)
    (book,) = spot.feed(frame("update", [{"price": 101, "qty": 0}], 100), 3)
    assert len(book["bids"]) == 99 and book["bids"][-1] == (2.0, 1.0)


@pytest.mark.parametrize(
    "bad,reason",
    [
        (KR_UPDATE.replace("370884234", "0"), "checksum"),
        (KR_BOOK.replace("1.2000", "1.2"), "checksum"),
        ('{"method":"subscribe","success":false,"error":"subscription denied"}', "subscription denied"),
        ('{"channel":"status","type":"update","data":[{"system":"maintenance"}]}', "maintenance"),
        (KR_UPDATE.replace("PAXG/USD", "BTC/USD"), "expected PAXG/USD"),
    ],
)
def test_kraken_corrupt_or_unavailable_feed_requires_resync(bad, reason):
    spot = KrakenSpot()
    spot.feed(KR_BOOK, 0)
    with pytest.raises(ValueError, match=reason):
        spot.feed(bad, 1)
    assert not spot.ready


def test_l3_preserves_original_response_sequence_and_order_ids():
    original = b'{"sequence":98,"bids":[["10.0","2","a"],["10","0.3","b"]],"asks":[["11","1.2","c"]]}\n'

    def response(request):
        assert str(request.url) == "https://api.exchange.coinbase.com/products/PAXG-USD/book?level=3"
        return httpx.Response(200, content=original)

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        assert fetch_coinbase_l3(client=client) == (
            original,
            98,
            {"a": ("buy", 10, 2), "b": ("buy", 10, 0.3), "c": ("sell", 11, 1.2)},
        )


def test_l3_rejects_duplicate_ids_and_failed_http_response():
    body = {"sequence": 1, "bids": [["10", "1", "a"]], "asks": [["12", "3", "a"]]}
    for status, error in [(200, ValueError), (429, httpx.HTTPStatusError)]:
        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(status, json=body))) as client:
            with pytest.raises(error):
                fetch_coinbase_l3(client=client)


def test_l3_rejects_invalid_side_instead_of_returning_empty_orders():
    body = {"sequence": 1, "bids": {}, "asks": []}
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body))) as client:
        with pytest.raises(ValueError, match="invalid Coinbase L3 bids array"):
            fetch_coinbase_l3(client=client)
