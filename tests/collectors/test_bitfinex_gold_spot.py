import json

import pytest

from apps.collectors.market.bitfinex_gold_spot import BitfinexSpot


BOOK = 109495
TRADES = 109496
MTS = 1795849330313
RECEIPT = MTS / 1000 + 0.125
FLAGS = 32768 + 65536 + 131072
HELLO = {"event": "info", "version": 2, "platform": {"status": 1}}
CONF = {"event": "conf", "status": "OK", "flags": FLAGS}
BOOK_ACK = {
    "event": "subscribed",
    "channel": "book",
    "chanId": BOOK,
    "pair": "XAUT:USD",
    "symbol": "tXAUT:USD",
    "prec": "R0",
    "len": "100",
    "freq": "F0",
}
TRADE_ACK = {
    "event": "subscribed",
    "channel": "trades",
    "chanId": TRADES,
    "pair": "XAUT:USD",
    "symbol": "tXAUT:USD",
}
HISTORICAL_TRADE = [2019592981, 1795848104549, -0.1428863, 3648.8]
ORDERS = [
    [303, 3651.2, -0.2],
    [302, 3651.2, -0.1],
    [105, 3649.1, 1e-7],
    [102, 3651, 0.5],
    [101, 3651, 0.1],
    [304, 3652, -0.000001],
]


def feed(client, message, elapsed=0):
    return client.feed(json.dumps(message), RECEIPT + elapsed)


def subscribe():
    client = BitfinexSpot()
    for event in (HELLO, CONF, BOOK_ACK, TRADE_ACK):
        assert feed(client, event) == []
    return client


def synchronized():
    client = subscribe()
    feed(client, [TRADES, [HISTORICAL_TRADE], 1, MTS])
    feed(client, [BOOK, ORDERS, 2, MTS])
    assert client.ready
    return client


@pytest.mark.parametrize("trade_seen", [True, False])
def test_short_lived_large_order_screen_retains_observable_trade_context(trade_seen):
    client = synchronized()
    feed(client, [BOOK, [8888, 3652, -25], 3, MTS], 1)
    feed(client, [BOOK, [102, 3651.1, 0.5], 4, MTS], 1.2)
    seq = 5
    if trade_seen:
        feed(client, [TRADES, "te", [9999999999, MTS, 0.1, 3652], seq, MTS], 1.3)
        seq += 1
    removal, _ = feed(client, [BOOK, [8888, 0, -1], seq, MTS], 1.6)
    ctx = removal["fast_large_order"]
    assert ctx["entry_distance_bps"] > ctx["exit_distance_bps"]
    assert ctx["approached_without_observed_trade"] is (not trade_seen)
    assert ctx["same_price_aggressor_base_observed"] == (0.1 if trade_seen else 0)


def test_public_subscriptions_and_readiness_wait_for_both_snapshots():
    client = BitfinexSpot()
    assert client.url == "wss://api-pub.bitfinex.com/ws/2"
    conf, book, trades = client.subscriptions()
    assert conf == {"event": "conf", "flags": FLAGS}
    assert book == {
        "event": "subscribe",
        "channel": "book",
        "symbol": "tXAUT:USD",
        "prec": "R0",
        "freq": "F0",
        "len": "100",
    }
    assert trades == {"event": "subscribe", "channel": "trades", "symbol": "tXAUT:USD"}
    for event in (HELLO, CONF, BOOK_ACK):
        assert feed(client, event) == []
    assert feed(client, [BOOK, ORDERS, 1, MTS]) == [
        {
            "kind": "book",
            "time": MTS / 1000,
            "reset": True,
            "bids": [(3651, 0.6), (3649.1, 1e-7)],
            "asks": [(3651.2, 0.3), (3652, 0.000001)],
        }
    ]
    assert feed(client, TRADE_ACK) == []
    assert feed(client, [TRADES, "hb", 2, MTS]) == []
    assert not client.ready
    assert feed(client, [TRADES, [HISTORICAL_TRADE], 3, MTS]) == []
    assert client.ready


def test_changes_by_order_id_and_uninterrupted_visible_lifetimes():
    client = synchronized()
    (moved,) = feed(client, [BOOK, [303, 3651.3, -0.125], 3, MTS], 2)
    assert moved["asks"] == [(3651.2, 0.1), (3651.3, 0.125), (3652, 0.000001)]
    assert not moved["reset"]
    initial, book = feed(client, [BOOK, [303, 0, -1], 4, MTS], 4)
    assert initial == {
        "kind": "removal",
        "order_id": "303",
        "side": "ask",
        "time": MTS / 1000,
        "price": 3651.3,
        "size": 0.125,
        "visible_seconds": None,
    }
    assert book["asks"] == [(3651.2, 0.1), (3652, 0.000001)]

    feed(client, [BOOK, [303, 3651.4, -1.5], 5, MTS], 6)
    feed(client, [BOOK, [303, 3651.3, -1.25], 6, MTS], 7.5)
    reappeared, _ = feed(client, [BOOK, [303, 0, -1], 7, MTS], 10.25)
    assert (reappeared["visible_seconds"], reappeared["price"], reappeared["size"]) == (4.25, 3651.3, 1.25)


def test_trade_taker_side_execution_time_and_dedup_including_snapshot_overlap():
    client = synchronized()
    assert feed(client, [TRADES, "te", HISTORICAL_TRADE, 3, MTS]) == []
    buy = [2019592982, MTS - 100, 0.125, 3651.3]
    sell = [2019592983, MTS - 95, -0.005, 3651.1]
    assert feed(client, [TRADES, "te", buy, 4, MTS]) == [
        {
            "kind": "trade",
            "id": "2019592982",
            "time": (MTS - 100) / 1000,
            "side": "buy",
            "size": 0.125,
            "price": 3651.3,
        }
    ]
    assert feed(client, [BOOK, "hb", 5, MTS]) == []
    assert feed(client, [TRADES, "tu", buy, 6, MTS]) == []
    assert feed(client, [TRADES, "tu", sell, 7, MTS]) == [
        {
            "kind": "trade",
            "id": "2019592983",
            "time": (MTS - 95) / 1000,
            "side": "sell",
            "size": 0.005,
            "price": 3651.1,
        }
    ]
    assert feed(client, [TRADES, "te", sell, 8, MTS]) == []


def test_r0_checksum_interleaves_orders_sorted_by_price_and_id_with_signed_amounts():
    client = synchronized()
    # Exchange-format CRC32 of 101:0.1:302:-0.1:102:0.5:303:-0.2:105:1e-7:304:-0.000001.
    assert feed(client, [BOOK, "cs", -1188221868, 3, MTS]) == []
    feed(client, [BOOK, [303, 3651.3, -0.125], 4, MTS])
    with pytest.raises(ValueError, match="checksum mismatch"):
        feed(client, [BOOK, "cs", -1188221868, 5, MTS])
    assert not client.ready


def test_checksum_uses_first_25_orders_on_each_side_even_at_the_same_price():
    client = subscribe()
    rows = [[i, 3650, 1] for i in range(26, 0, -1)] + [[90, 3651, -1]]
    feed(client, [BOOK, rows, 1, MTS])
    # IDs 1 and 90 are interleaved first, followed by bids 2 through 25.
    assert feed(client, [BOOK, "cs", -112689083, 2, MTS]) == []
    feed(client, [BOOK, [26, 3650, 2], 3, MTS])
    assert feed(client, [BOOK, "cs", -112689083, 4, MTS]) == []


@pytest.mark.parametrize(
    "message, match",
    [
        ([BOOK, "hb", 2, MTS], "sequence discontinuity"),
        ([TRADES, "hb", 4, MTS], "sequence discontinuity"),
        ([89, "hb", 3, MTS], "unsubscribed"),
        ([TRADES, "hb"], "sequenced"),
        ([BOOK, [999, 0, -1], 3, MTS], "unknown order"),
        ([BOOK, [303, 0, 1], 3, MTS], "side mismatch"),
        ([BOOK, [303, -15, -0.1], 3, MTS], "price or amount"),
        ([BOOK, [303, 3650, 0], 3, MTS], "price or amount"),
        ([BOOK, [303, 3650, -1], 3, MTS], "locked or crossed"),
        ([BOOK, [True, 3650, 1], 3, MTS], "order ID"),
        ([BOOK, [[900, 3650, 1]], 3, MTS], "R0 order"),
        ([TRADES, "te", [1000, MTS, 1, "3648"], 3, MTS], "trade price"),
        ([TRADES, "tu", [1000, MTS, 0, 3648], 3, MTS], "trade price or amount"),
        ([TRADES, "te", [1000, MTS, 1, float("nan")], 3, MTS], "trade price"),
        ([TRADES, [HISTORICAL_TRADE], 3, MTS], "unexpected Bitfinex trades update"),
        ([BOOK, "hb", 3, None], "message time"),
        ({"event": "unsubscribed", "chanId": BOOK, "status": "OK"}, "connection event"),
    ],
)
def test_invalid_stream_ends_segment_until_reconnect(message, match):
    client = synchronized()
    with pytest.raises(ValueError, match=match):
        feed(client, message)
    assert not client.ready
    with pytest.raises(ValueError, match="segment ended"):
        feed(client, [TRADES, "hb", 3, MTS])


@pytest.mark.parametrize(
    "message",
    [
        {"event": "error", "code": 10300, "msg": "subscribe: invalid symbol"},
        {"event": "info", "version": 2, "platform": {"status": 0}},
        *({"event": "info", "code": code} for code in (20051, 20060, 20061)),
        {**CONF, "status": "ERROR"},
        {**CONF, "flags": 65536},
        {**BOOK_ACK, "symbol": "tXAUT:UST"},
        {**BOOK_ACK, "len": "25"},
        {**BOOK_ACK, "prec": "P0"},
        {**BOOK_ACK, "freq": "F1"},
    ],
)
def test_subscription_identity_and_service_state(message):
    client = BitfinexSpot()
    feed(client, CONF)
    with pytest.raises(ValueError):
        feed(client, message)
    assert not client.ready


@pytest.mark.parametrize(
    "channel,payload",
    [
        (BOOK, [[10, 3650, 1], [10, 3651, 1]]),
        (BOOK, [[10, 0, 1]]),
        (BOOK, [[10, 3650, 1], [11, 3650, -1]]),
        (BOOK, [[i + 1, 3650, 1] for i in range(101)]),
        (BOOK, [10, 3650, 1]),
        (TRADES, [[2000, MTS, 1, 0]]),
        (TRADES, [HISTORICAL_TRADE, HISTORICAL_TRADE]),
    ],
)
def test_invalid_first_snapshot(channel, payload):
    client = subscribe()
    with pytest.raises(ValueError):
        feed(client, [channel, payload, 1, MTS])
    assert not client.ready


def test_books_cannot_keep_a_silent_trade_channel_alive():
    client = synchronized()
    assert feed(client, [BOOK, "hb", 3, MTS], 15) == []
    assert feed(client, [BOOK, "hb", 4, MTS], 30) == []
    with pytest.raises(ValueError, match="trades receipt time discontinuity"):
        feed(client, [BOOK, "hb", 5, MTS], 46)
    assert not client.ready


def test_reconnect_starts_new_channel_sequences_and_left_censors_surviving_id():
    client = synchronized()
    feed(client, [BOOK, [999, 3649, 2], 3, MTS])
    with pytest.raises(ValueError, match="20051"):
        feed(client, {"event": "info", "code": 20051})
    client.subscriptions()
    assert not client.ready
    for event in (HELLO, CONF, {**BOOK_ACK, "chanId": 21}, {**TRADE_ACK, "chanId": 22}):
        feed(client, event, 50)
    (book,) = feed(client, [21, [[999, 3649, 2]], 1, MTS], 50)
    assert book["bids"] == [(3649, 2)] and book["reset"]
    assert feed(client, [22, [], 2, MTS], 50) == []
    assert client.ready
    removal, empty = feed(client, [21, [999, 0, 1], 3, MTS], 51)
    assert removal["visible_seconds"] is None and removal["side"] == "bid"
    assert empty["bids"] == [] and empty["asks"] == []
