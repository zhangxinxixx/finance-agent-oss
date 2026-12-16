import json
from math import nan
from statistics import correlation, fmean

import pytest

from apps.features.market.spot_microstructure import MinuteFeatures, compare_markets


def book(bids, asks, reset=False):
    return {"kind": "book", "reset": reset, "bids": bids, "asks": asks}


def trade(trade_id, side, price, size, exchange_time=0):
    return {"kind": "trade", "id": trade_id, "side": side, "price": price, "size": size, "time": exchange_time}


def test_snapshot_depth_microprice_and_silent_minute():
    features = MinuteFeatures("kraken_paxg_usd")
    assert features.finish()["delta_base"] is None
    features.apply(
        book(
            [[99.99, 2], [99.95, 3], [99.90, 5], [99.80, 7]],
            [{"price": "100.01", "size": "1"}, [100.05, 2], [100.10, 3], [100.25, 4]],
            reset=True,
        ),
        59.9,
    )
    seed = features.finish()
    assert seed["ofi_base"] is None
    row = features.finish()
    assert row["segment_start_received_at"] == 59.9
    assert row["mid"] == 100
    assert row["spread_bps"] == pytest.approx(2)
    assert row["microprice"] == pytest.approx((100.01 * 2 + 99.99) / 3)
    assert row["bbo_imbalance"] == pytest.approx(1 / 3)
    assert row["obi"] == pytest.approx((17 - 10) / 27)
    assert row["bid_depth_5bps"] == 5
    assert row["ask_depth_5bps"] == 3
    assert row["imbalance_5bps"] == 0.25
    assert row["bid_depth_10bps"] == 10
    assert row["ask_depth_10bps"] == 6
    assert row["bid_depth_25bps"] is None
    assert row["ask_depth_25bps"] == 10
    assert row["imbalance_25bps"] is None
    assert row["ofi_base"] == row["delta_base"] == row["cvd_base"] == 0
    assert row["delta_fraction"] is None
    assert row["visible_removal_count"] is None
    assert row["cancel_ratio"] is None


def test_cont_ofi_and_cvd_across_minute_but_never_across_segments_or_quote_resets():
    agg = MinuteFeatures("coinbase_paxg_usd")
    agg.apply(book([[99, 4]], [[101, 5]], True), 59)
    agg.apply(trade("1", "buy", 101, 3), 59.5)
    agg.finish()
    # Same quote sizes (+2 bid, -3 ask), then both prices improve,
    # then both prices recede. Contributions +5, +6, -6.
    agg.apply(book([[99, 6]], [[101, 2]]), 60)
    agg.apply(book([[99.5, 7]], [[100.5, 1]]), 60.5)
    agg.apply(book([[99.1, 5]], [[101.5, 3]]), 61)
    agg.apply(trade("1", "buy", 101, 3), 61.5)
    agg.apply(trade("2", "sell", 99.1, 2, exchange_time=57), 62)
    row = agg.finish()
    assert row["ofi_base"] == 5
    assert row["trade_count"] == 1
    assert row["delta_base"] == -2
    assert row["cvd_base"] == 1
    assert row["delta_fraction"] == -1
    agg.apply(book([[50, 10]], [[51, 20]], True), 123)
    reread = agg.finish()
    assert reread["ofi_base"] is None
    assert reread["passive_bid"]["pulled_base"] is None
    assert reread["mid"] == 50.5
    assert agg.finish()["ofi_base"] == 0
    fresh = MinuteFeatures("coinbase_paxg_usd")
    fresh.apply(trade("1", "sell", 100, 4), 300)
    row = fresh.finish()
    assert row["cvd_base"] == -4
    assert row["mid"] is row["ofi_base"] is None


def test_empty_or_crossed_book_clears_old_quote_without_losing_observed_trades():
    agg = MinuteFeatures("m")
    agg.apply(book([[99, 1]], [[101, 3]], True), 11)
    agg.finish()
    agg.apply(book([], [[101, 4]]), 61)
    assert agg.finish()["mid"] is None
    agg.apply(trade("x", "buy", 100, 1), 121)
    agg.apply(book([[103, 1]], [[102, 1]]), 122)
    row = agg.finish()
    assert row["ofi_base"] is None
    assert row["spread_bps"] is None
    assert row["delta_base"] == 1
    agg.apply(book([[99, 1]], [[101, 3]]), 181)
    assert agg.finish()["ofi_base"] is None


def test_directional_refill_pull_absorption_and_impact_have_inspectable_denominators():
    agg = MinuteFeatures("kraken")
    agg.apply(book([[99, 10], [98, 1]], [[101, 10], [102, 1]], True), 59)
    agg.finish()
    agg.apply(trade("a", "sell", 99, 4), 61)
    agg.apply(book([[99, 12], [98, 1]], [[101, 10], [102, 1]]), 62)
    agg.apply(trade("b", "buy", 101, 2), 63)
    agg.apply(book([[99, 12], [98, 1]], [[102, 1], [103, 15]]), 64)
    agg.apply(trade("c", "buy", 102, 1), 65)
    agg.apply(trade("d", "sell", 99, 2), 66)
    agg.apply(book([[99, 11], [98, 1]], [[102, 5], [103, 15]]), 67)
    # Unbracketed trade at the right edge.
    agg.apply(trade("e", "sell", 99, 2), 119)
    row = agg.finish()
    bid, ask = row["passive_bid"], row["passive_ask"]
    assert bid["added_base"] == 2
    assert bid["pulled_base"] == 1
    assert bid["matched_aggressor_base"] == 4
    assert bid["matched_aggressor_fraction"] == 4 / 8
    assert bid["refill_at_trades_per_base"] == 2 / 4
    assert bid["absorption_fraction"] == 1
    assert bid["impact_bps_per_base"] == 0
    assert ask["matched_aggressor_fraction"] == 2 / 3
    assert ask["added_base"] == 4  # Newly visible 103 was beyond the old outer boundary.
    assert ask["pulled_base"] == 10
    assert ask["pull_at_trades_per_base"] == 10 / 2
    assert ask["absorption_fraction"] == 0
    assert ask["impact_bps_per_base"] == 50 / 2
    assert ask["matched_intervals"] == 1
    # New minute cannot attribute a shared price change to its trades alone.
    agg.apply(trade("f", "buy", 102, 2), 120)
    agg.apply(book([[99, 11]], [[102, 7], [103, 15]]), 121)
    agg.apply(trade("g", "sell", 97, 1), 122)  # Outside mutual visibility.
    agg.apply(book([[99, 13]], [[102, 7], [103, 15]]), 123)
    next_row = agg.finish()
    for side in ("passive_bid", "passive_ask"):
        assert next_row[side]["matched_aggressor_base"] == 0
        assert next_row[side]["impact_bps_per_base"] is None
    closes = {120: 2000, 180: 2001, 240: 1999}
    combined = compare_markets({"kraken": [(120, row), (180, next_row)]}, closes)["markets"]["kraken"]
    assert combined["passive_bid"]["matched_aggressor_fraction"] == 4 / 9
    assert combined["passive_ask"]["impact_bps_per_base"] == 25
    signals = combined["xauusd_forward"]["1"]["signals"]
    assert signals["delta_base"]["n"] == 2
    assert signals["passive_ask.absorption_fraction"]["n"] == 1


def test_visible_lifetimes_weight_orders_and_keep_censored_samples_unknown():
    agg = MinuteFeatures("bitfinex_xaut_usd")
    rows = []
    for minute, seconds in enumerate(((6, 12, None), (0,)), start=1):
        for seq, lifetime in enumerate(seconds):
            agg.apply(
                {
                    "kind": "removal",
                    "order_id": f"{minute}.{seq}",
                    "side": "bid",
                    "price": 99,
                    "size": 1,
                    "visible_seconds": lifetime,
                },
                minute * 60 - 1,
            )
        rows.append((minute * 60, agg.finish()))
    assert rows[0][1]["visible_lifetime_mean_s"] == 9
    assert rows[1][1]["visible_lifetime_mean_s"] == 0
    report = compare_markets({"bitfinex_xaut_usd": rows, "unavailable": []}, {})
    assert report["markets"]["bitfinex_xaut_usd"]["orders"] == {
        "fast_large_screen_minutes": 2,
        "fast_large_removals": 0,
        "approached_without_observed_trade": 0,
        "approached_fraction_of_fast_large": None,
        "minutes_with_order_ids": 2,
        "visible_removals": 4,
        "visible_lifetime_n": 3,
        "visible_lifetime_mean_s": 6,
        "cancel_ratio": None,
    }
    empty = report["markets"]["unavailable"]
    assert empty["first_close_epoch"] is empty["missing_minutes_between_closes"] is None
    assert empty["orders"]["visible_removals"] is None
    assert empty["stability"]["ofi_base"]["median"] is None
    json.dumps(report, allow_nan=False)


def test_r0_cannot_certify_the_outermost_order_price_or_unobserved_order_ids():
    agg = MinuteFeatures("bitfinex_xaut_usd")
    agg.apply(book([[99.99, 2], [99.95, 1]], [[100.01, 2], [100.10, 1]], True), 59)
    seed = agg.finish()
    assert seed["bid_depth_5bps"] is None
    assert seed["ask_depth_5bps"] == 2
    assert seed["visible_removal_count"] is None
    agg.apply(trade(10, "sell", 99.95, 1), 61)
    agg.apply(book([[99.99, 2], [99.95, 3]], [[100.01, 2], [100.10, 1]]), 62)
    bid = agg.finish()["passive_bid"]
    assert bid["added_base"] == bid["matched_aggressor_base"] == 0
    assert bid["absorption_fraction"] is None


def test_quote_stability_uses_only_adjacent_same_book_segments():
    rows = [
        (t * 60, {"ofi_base": value, "book_start_received_at": seed})
        for t, value, seed in [(0, 1, 0), (1, 2, 0), (2, 4, 0), (5, 200, 0), (6, -1, 310), (7, 10, 310)]
    ]
    market = compare_markets({"m": rows[::-1]}, {})["markets"]["m"]
    assert market["missing_minutes_between_closes"] == 2
    stability = market["stability"]["ofi_base"]
    assert stability["n"] == 6
    assert stability["lag1_pairs"] == 3
    assert stability["mean_absolute_minute_change"] == pytest.approx((1 + 2 + 11) / 3)


def test_xauusd_requires_every_actual_reference_minute_including_endpoints():
    friday, monday = 60_000, 60_000 + 3 * 24 * 3600
    prices = {friday + n * 60: 100 + n for n in (0, 1, 3, 4, 5)}
    prices.update({monday + n * 60: 200 + n for n in range(7)})
    prices[monday + 60] = nan
    rows = [(t, {"delta_base": 0, "cvd_base": 10_000}) for t in prices]
    data = compare_markets({"m": rows}, prices)["markets"]["m"]["xauusd_forward"]
    # Friday has (0,1), (3,4), (4,5). Monday has (2,3) through (5,6).
    assert data["1"]["reference_pairs"] == 7
    assert data["1"]["signals"]["delta_base"]["n"] == 7
    assert data["1"]["signals"]["obi"]["n"] == 0
    assert data["5"]["reference_pairs"] == data["15"]["reference_pairs"] == 0
    assert "cvd_base" not in data["1"]["signals"]
    fit = data["1"]["signals"]["delta_base"]
    assert fit["pearson"] is None
    assert fit["status"] == "insufficient_samples"
    assert fit["model_rmse_bps"] is fit["baseline_rmse_bps"] is None


def test_holdout_purges_train_labels_and_uses_only_training_mean_baseline():
    # Synthetic returns have a known OLS mapping in the training period.
    closes = {0: 100.0}
    rows = []
    count = 600
    cutoff = count * 7 // 10
    for i in range(count):
        x = (i % 7) - 3
        rows.append((i * 60, {"delta_base": x, "obi": 0.1, "cvd_base": 1000 - x}))
        bps = (2 if i < cutoff else 12) + 3 * x
        closes[(i + 1) * 60] = closes[i * 60] * (1 + bps / 10_000)
    data = compare_markets({"A": rows[::-1], "B": [(0, {"delta_base": -999})]}, closes)["markets"]
    horizons = data["A"]["xauusd_forward"]
    assert data["B"]["xauusd_forward"]["1"]["signals"]["delta_base"]["n"] == 1
    for h in (1, 5, 15):
        reports = horizons[str(h)]
        n = count - h + 1
        split = n * 7 // 10
        fit = reports["signals"]["delta_base"]
        assert reports["test_start_epoch"] == split * 60
        assert fit["n"] == n
        assert fit["train_n"] == split - h
        assert fit["test_n"] == len(range(split, n, h))
        assert fit["status"] == "evaluated"
        expected_r = correlation(
            [r["delta_base"] for _, r in rows[:n]],
            [closes[(i + h) * 60] / closes[i * 60] - 1 for i in range(n)],
        )
        assert fit["pearson"] == pytest.approx(expected_r)
    fit = horizons["1"]["signals"]["delta_base"]
    assert fit["slope"] == pytest.approx(3)
    assert fit["intercept_bps"] == pytest.approx(2)
    assert fit["model_rmse_bps"] == pytest.approx(10)
    mean_train = fmean(2 + 3 * x["delta_base"] for _, x in rows[: cutoff - 1])
    expected_baseline = fmean((12 + 3 * x["delta_base"] - mean_train) ** 2 for _, x in rows[cutoff:]) ** 0.5
    assert fit["baseline_rmse_bps"] == pytest.approx(expected_baseline)
    constant = horizons["1"]["signals"]["obi"]
    assert constant["status"] == "constant_training_feature"
    assert constant["pearson"] is constant["model_rmse_bps"] is None
    json.dumps(data, allow_nan=False)


@pytest.mark.parametrize("rows", [[(61, {})], [(60, {}), (60, {})], [(60, {"market": "other"})]])
def test_ambiguous_market_rows_are_rejected(rows):
    with pytest.raises(ValueError):
        compare_markets({"m": rows}, {})


def test_cvd_price_extreme_uses_only_preceding_contiguous_segment():
    from apps.features.market.spot_microstructure import _price_cvd_divergence

    rows = [(i * 60, {"mid": 3600 + i, "cvd_base": i, "segment_start_received_at": 1}) for i in range(15)]
    rows.extend(
        [
            (900, {"mid": 3620, "cvd_base": 3, "segment_start_received_at": 1}),
            (1020, {"mid": 3630, "cvd_base": 0, "segment_start_received_at": 1}),
        ]
    )
    signals = [r["cvd_divergence_15m"] for _, r in _price_cvd_divergence(rows)]
    assert signals == [None] * 15 + [-1, None]
