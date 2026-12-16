"""Receive-time features for individual tokenized-gold spot markets.

One instance per gap-free book + trades subscription. The caller closes UTC
minutes BEFORE applying events at their right edge, discards partial minutes
and starts a new instance after a gap. A book event is a reconstructed,
ordered snapshot of the visible ladder. A reset seeds a new quote baseline.
Prices are quote currency per native base token, sizes are native base tokens.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from itertools import combinations
from statistics import fmean, median

_BANDS = (5, 10, 25)
_HORIZONS = (1, 5, 15)
_PASSIVE_RATIOS = ("refill_at_trades_per_base", "pull_at_trades_per_base", "absorption_fraction", "impact_bps_per_base")
_SIGNALS = (
    "obi",
    "spread_bps",
    "ofi_base",
    "delta_base",
    "delta_fraction",
    "microprice_offset_bps",
    "cvd_divergence_15m",
    "visible_lifetime_mean_s",
    *(f"imbalance_{bps}bps" for bps in _BANDS),
    *(f"passive_{side}.{key}" for side in ("bid", "ask") for key in _PASSIVE_RATIOS),
)
_MIN_TRAIN = 30
_MIN_TEST = 10


def _positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("Expected a finite positive price or size")
    return number


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _imbalance(bid_size, ask_size):
    return _ratio(bid_size - ask_size, bid_size + ask_size)


def _levels(rows, side):
    levels = {}
    previous = None
    for row in rows:
        price, size = (row["price"], row["size"]) if isinstance(row, dict) else row
        price = _positive(price)
        if previous is not None and (price >= previous if side == "bid" else price <= previous):
            raise ValueError(f"Expected unique {side} prices ordered best first")
        levels[price] = _positive(size)
        previous = price
    return levels


@dataclass
class _Book:
    bids: dict[float, float]
    asks: dict[float, float]

    @property
    def bid(self):
        return next(iter(self.bids))

    @property
    def ask(self):
        return next(iter(self.asks))

    @property
    def mid(self):
        return (self.bid + self.ask) / 2


def _ofi(old, new):
    # Cont, Kukanov & Stoikov, eq. (1). Equality includes both terms.
    return (
        (new.bids[new.bid] if new.bid >= old.bid else 0)
        - (old.bids[old.bid] if new.bid <= old.bid else 0)
        - (new.asks[new.ask] if new.ask <= old.ask else 0)
        + (old.asks[old.ask] if new.ask >= old.ask else 0)
    )


def _covers(price, boundary, side, partial_tail):
    if price == boundary:
        return not partial_tail
    return price > boundary if side == "bid" else price < boundary


def _ladder_changes(before, after, side, partial_tail):
    """Net visible size change by price within BOTH ladders' depth of view."""
    old_tail = next(reversed(before))
    new_tail = next(reversed(after))
    boundary = max(old_tail, new_tail) if side == "bid" else min(old_tail, new_tail)
    changes = {}
    for price in before.keys() | after.keys():
        if not _covers(price, boundary, side, partial_tail):
            continue
        change = after.get(price, 0.0) - before.get(price, 0.0)
        if change:
            changes[price] = change
    return changes, boundary


@dataclass
class _PassiveSide:
    added: float = 0.0
    pulled: float = 0.0
    matches: int = 0
    volume: float = 0.0
    refill_at_trades: float = 0.0
    pull_at_trades: float = 0.0
    absorbed: float = 0.0
    signed_move: float = 0.0

    def observe(self, before, after, side, trades, mid_move_bps, partial_tail):
        changes, boundary = _ladder_changes(before, after, side, partial_tail)
        self.added += sum(change for change in changes.values() if change > 0)
        self.pulled -= sum(change for change in changes.values() if change < 0)
        if not trades:
            return
        deepest_trade = min(trades) if side == "bid" else max(trades)
        if not _covers(deepest_trade, boundary, side, partial_tail):
            return
        self.matches += 1
        self.volume += sum(trades.values())
        signed_move = -mid_move_bps if side == "bid" else mid_move_bps
        self.signed_move += signed_move
        for price, volume in trades.items():
            change = changes.get(price, 0.0)
            self.refill_at_trades += max(change, 0.0)
            self.pull_at_trades += max(-change, 0.0)
            if change > 0 and signed_move <= 0:
                self.absorbed += volume

    def summary(self, flow_observed, aggressor_volume):
        volume = self.volume if flow_observed else None
        return {
            "added_base": self.added if flow_observed else None,
            "pulled_base": self.pulled if flow_observed else None,
            "matched_intervals": self.matches if flow_observed else None,
            "matched_aggressor_base": volume,
            "matched_aggressor_fraction": _ratio(volume, aggressor_volume) if flow_observed else None,
            "pull_at_trades_per_base": _ratio(self.pull_at_trades, volume),
            "refill_at_trades_per_base": _ratio(self.refill_at_trades, volume),
            "absorption_fraction": _ratio(self.absorbed, volume),
            "impact_bps_per_base": _ratio(self.signed_move, volume),
        }


def _closing_quote(book, partial_tail):
    result = dict.fromkeys(
        (
            "bid",
            "ask",
            "mid",
            "spread_bps",
            "microprice",
            "microprice_offset_bps",
            "visible_bid_base",
            "visible_ask_base",
            "obi",
            "bbo_imbalance",
        )
    )
    for bps in _BANDS:
        result.update(dict.fromkeys((f"bid_depth_{bps}bps", f"ask_depth_{bps}bps", f"imbalance_{bps}bps")))
    if book is None:
        return result
    bid, ask, mid = book.bid, book.ask, book.mid
    bid_size, ask_size = book.bids[bid], book.asks[ask]
    micro = (ask * bid_size + bid * ask_size) / (bid_size + ask_size)
    bids, asks = sum(book.bids.values()), sum(book.asks.values())
    result.update(
        bid=bid,
        ask=ask,
        mid=mid,
        spread_bps=10_000 * (ask - bid) / mid,
        microprice=micro,
        microprice_offset_bps=10_000 * (micro - mid) / mid,
        visible_bid_base=bids,
        visible_ask_base=asks,
        obi=_imbalance(bids, asks),
        bbo_imbalance=_imbalance(bid_size, ask_size),
    )
    for bps in _BANDS:
        width = mid * bps / 10_000
        low, high = mid - width, mid + width
        bid_depth = ask_depth = None
        if _covers(low, next(reversed(book.bids)), "bid", partial_tail):
            bid_depth = sum((v for p, v in book.bids.items() if p >= low), 0.0)
        if _covers(high, next(reversed(book.asks)), "ask", partial_tail):
            ask_depth = sum((v for p, v in book.asks.items() if p <= high), 0.0)
        result[f"bid_depth_{bps}bps"] = bid_depth
        result[f"ask_depth_{bps}bps"] = ask_depth
        if bid_depth is not None and ask_depth is not None:
            result[f"imbalance_{bps}bps"] = _imbalance(bid_depth, ask_depth)
    return result


class MinuteFeatures:
    """Accumulate normalized events for one market and one continuous WS segment."""

    def __init__(self, market: str):
        self.market = market
        self._book = None
        self._segment_start = None
        self._book_start = None
        self._trade_ids = set()
        self._prior_minute_trades = False
        self._cvd = 0.0
        self._partial_tail = market.lower().startswith("bitfinex")
        self._tracks_orders = False
        self._start_minute()

    def _start_minute(self):
        self._opening_book = self._book is not None
        self._broken = False
        self._transitions = 0
        self._ofi = 0.0
        self._volume = {"buy": 0.0, "sell": 0.0}
        self._trade_count = 0
        self._pending = {"buy": {}, "sell": {}}
        self._sides = {"bid": _PassiveSide(), "ask": _PassiveSide()}
        self._removals = self._known_lifetimes = 0
        self._fast_large = self._approached = 0
        self._lifetime_sum = 0.0

    def apply(self, event: dict, received_at: float):
        kind = event["kind"]
        if kind == "book":
            self._apply_book(event, received_at)
        elif kind == "trade":
            self._apply_trade(event)
        elif kind == "removal":
            if event["order_id"] in (None, "") or event["side"] not in ("bid", "ask"):
                raise ValueError("Expected an identified visible order removal")
            seconds = event["visible_seconds"]
            if seconds is not None:
                seconds = float(seconds)
                if not math.isfinite(seconds) or seconds < 0:
                    raise ValueError("Invalid visible order lifetime")
                self._lifetime_sum += seconds
                self._known_lifetimes += 1
            self._tracks_orders = True
            self._removals += 1
            if event.get("fast_large_order") is not None:
                self._fast_large += 1
                self._approached += int(event["fast_large_order"]["approached_without_observed_trade"])
        else:
            raise ValueError(f"Unknown normalized event kind: {kind!r}")
        if self._segment_start is None:
            self._segment_start = received_at

    def _apply_trade(self, event):
        trade_id = event["id"]
        if trade_id is None or trade_id == "":
            raise ValueError("Missing trade identity")
        if trade_id in self._trade_ids:
            return
        side = event["side"]
        price, size = _positive(event["price"]), _positive(event["size"])
        self._volume[side] += size
        self._trade_ids.add(trade_id)
        self._trade_count += 1
        self._cvd += size if side == "buy" else -size
        if self._book is not None:
            pending = self._pending[side]
            pending[price] = pending.get(price, 0.0) + size

    def _apply_book(self, event, received_at):
        old = self._book
        bids, asks = _levels(event["bids"], "bid"), _levels(event["asks"], "ask")
        new = _Book(bids, asks) if bids and asks and next(iter(bids)) < next(iter(asks)) else None
        if new is None or old is None or event.get("reset", False):
            # A seed or missing quote has no observable predecessor.
            if old is not None or new is None:
                self._broken = True
            self._book_start = received_at if new is not None else None
        else:
            self._transitions += 1
            self._ofi += _ofi(old, new)
            move = 10_000 * (new.mid - old.mid) / old.mid
            buys, sells = self._pending["buy"], self._pending["sell"]
            pure_buys = buys if not sells and not self._prior_minute_trades else {}
            pure_sells = sells if not buys and not self._prior_minute_trades else {}
            self._sides["ask"].observe(old.asks, new.asks, "ask", pure_buys, move, self._partial_tail)
            self._sides["bid"].observe(old.bids, new.bids, "bid", pure_sells, move, self._partial_tail)
        self._book = new
        self._prior_minute_trades = False
        self._pending["buy"].clear()
        self._pending["sell"].clear()

    def finish(self) -> dict:
        """Emit one summary, clearing minute flows while preserving segment state."""
        observed = self._segment_start is not None
        book_flow = self._book is not None and not self._broken and (self._opening_book or self._transitions > 0)
        buy, sell = self._volume["buy"], self._volume["sell"]
        delta = buy - sell
        summary = {
            "market": self.market,
            "segment_start_received_at": self._segment_start,
            "book_start_received_at": self._book_start,
            **_closing_quote(self._book, self._partial_tail),
            "book_transitions": self._transitions,
            "ofi_base": self._ofi if book_flow else None,
            "trade_count": self._trade_count if observed else None,
            "buy_base": buy if observed else None,
            "sell_base": sell if observed else None,
            "delta_base": delta if observed else None,
            "delta_fraction": _ratio(delta, buy + sell),
            "cvd_base": self._cvd if observed else None,
            "passive_bid": self._sides["bid"].summary(book_flow, sell),
            "passive_ask": self._sides["ask"].summary(book_flow, buy),
            "visible_removal_count": self._removals if observed and self._tracks_orders else None,
            "visible_lifetime_n": self._known_lifetimes if observed and self._tracks_orders else None,
            "visible_lifetime_mean_s": _ratio(self._lifetime_sum, self._known_lifetimes),
            "cancel_ratio": None,
            "fast_large_removals": self._fast_large if self._tracks_orders else None,
            "approached_no_observed_trade_removals": self._approached if self._tracks_orders else None,
        }
        if any(self._pending.values()):
            self._prior_minute_trades = True
        self._start_minute()
        return summary


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _pearson(x, y):
    if len(x) < 3 or min(x) == max(x) or min(y) == max(y):
        return None
    mx, my = fmean(x), fmean(y)
    dx = [v - mx for v in x]
    dy = [v - my for v in y]
    norm = math.sqrt(math.fsum(a * a for a in dx)) * math.sqrt(math.fsum(b * b for b in dy))
    if not norm:
        return None
    r = math.fsum(a * b for a, b in zip(dx, dy)) / norm
    return max(-1.0, min(1.0, r))


def price_lead_lag(price_series):
    """Correlate one-minute returns on a shared, unbroken price path at each lag."""
    returns = {}
    for name, prices in price_series.items():
        series, previous = {}, None
        for stamp, price, segment in sorted(prices):
            if not _finite(price) or price <= 0:
                previous = None
                continue
            if previous and previous[0] == stamp - 60 and previous[2] == segment:
                anchor = previous[3]
                series[stamp] = (math.log(price / previous[1]), anchor)
            else:
                anchor = stamp
            previous = (stamp, price, segment, anchor)
        returns[name] = series
    pairs = []
    for left, right in combinations(returns, 2):
        a, b = returns[left], returns[right]
        common = a.keys() & b.keys()
        lags = {}
        for lag in (-15, -5, -1, 0, 1, 5, 15):
            x, y = [], []
            for t in common:
                target = t + lag * 60
                if target in common and a[t][1] == a[target][1] and b[t][1] == b[target][1]:
                    x.append(a[t][0])
                    y.append(b[target][0])
            lags[str(lag)] = {"n": len(x), "pearson": _pearson(x, y) if len(x) >= 30 else None}
        pairs.append({"left": left, "right": right, "lags_minutes": lags})
    return {
        "method": "Positive lag pairs the left market return at t with the later right market return. "
        "Minutes must be consecutive within each source segment. Minimum 30 pairs.",
        "pairs": pairs,
    }


def _stability(rows, key):
    values, previous_values, next_values = [], [], []
    previous = None
    for stamp, row in rows:
        value = row.get(key)
        if not _finite(value):
            previous = None
            continue
        values.append(value)
        book_start = row.get("book_start_received_at")
        if previous and book_start is not None and (stamp - 60, book_start) == previous[:2]:
            previous_values.append(previous[2])
            next_values.append(value)
        previous = stamp, book_start, value
    changes = [abs(b - a) for a, b in zip(previous_values, next_values)]
    return {
        "n": len(values),
        "median": median(values) if values else None,
        "lag1_pairs": len(changes),
        "lag1_pearson": _pearson(previous_values, next_values),
        "mean_absolute_minute_change": fmean(changes) if changes else None,
    }


def _lifetime_stats(rows):
    removals = [r["visible_removal_count"] for _, r in rows if r.get("visible_removal_count") is not None]
    samples = [
        (r["visible_lifetime_n"], r["visible_lifetime_mean_s"])
        for _, r in rows
        if r.get("visible_lifetime_n") and _finite(r.get("visible_lifetime_mean_s"))
    ]
    count = sum(n for n, _ in samples)
    screened = [r for _, r in rows if r.get("fast_large_removals") is not None]
    fast = sum(r["fast_large_removals"] for r in screened)
    approached = sum(r["approached_no_observed_trade_removals"] for r in screened)
    return {
        "minutes_with_order_ids": len(removals),
        "visible_removals": sum(removals) if removals else None,
        "visible_lifetime_n": count if removals else None,
        "visible_lifetime_mean_s": _ratio(math.fsum(n * mean for n, mean in samples), count),
        "cancel_ratio": None,
        "fast_large_screen_minutes": len(screened),
        "fast_large_removals": fast if screened else None,
        "approached_without_observed_trade": approached if screened else None,
        "approached_fraction_of_fast_large": _ratio(approached, fast),
    }


def _passive_stats(rows, side, aggressor):
    observed = [
        (r[side], r[aggressor])
        for _, r in rows
        if _finite(r.get(side, {}).get("matched_aggressor_base")) and _finite(r.get(aggressor))
    ]
    matched = sum(item["matched_aggressor_base"] for item, _ in observed)
    result = {
        "book_flow_minutes": len(observed),
        "added_base": sum(item["added_base"] for item, _ in observed) if observed else None,
        "pulled_base": sum(item["pulled_base"] for item, _ in observed) if observed else None,
        "matched_intervals": sum(item["matched_intervals"] for item, _ in observed) if observed else None,
        "matched_aggressor_base": matched if observed else None,
        "matched_aggressor_fraction": _ratio(matched, sum(volume for _, volume in observed)),
    }
    for key in _PASSIVE_RATIOS:
        numerator = math.fsum(
            item[key] * item["matched_aggressor_base"] for item, _ in observed if item["matched_aggressor_base"] > 0
        )
        result[key] = _ratio(numerator, matched)
    return result


def _validate_stamp(stamp):
    if type(stamp) is not int or stamp % 60:
        raise ValueError(f"Expected a UTC minute-close epoch second, got {stamp!r}")


def _targets(closes):
    """Build targets only along complete, positive, consecutive source closes."""
    targets = {h: {} for h in _HORIZONS}
    run = 0
    previous = None
    for end, price in sorted(closes.items()):
        _validate_stamp(end)
        if not _finite(price) or price <= 0:
            run = 0
            continue
        run = run + 1 if previous == end - 60 else 1
        for h in _HORIZONS:
            if run > h:
                start = end - h * 60
                targets[h][start] = 10_000 * (price / closes[start] - 1)
        previous = end
    return targets


def _forecast(pairs, cutoff, horizon):
    """Fit univariate OLS once on past labels and score disjoint future intervals."""
    train = [(x, y) for t, x, y in pairs if t + horizon * 60 < cutoff]
    test = []
    for t, x, y in pairs:
        if t >= cutoff and (not test or t >= test[-1][0] + horizon * 60):
            test.append((t, x, y))
    result = {
        "n": len(pairs),
        "pearson": _pearson([x for _, x, _ in pairs], [y for _, _, y in pairs]),
        "train_n": len(train),
        "test_n": len(test),
        "status": "insufficient_samples",
        "model_rmse_bps": None,
        "baseline_rmse_bps": None,
        "slope": None,
        "intercept_bps": None,
    }
    if len(train) < _MIN_TRAIN or len(test) < _MIN_TEST:
        return result
    mx, my = fmean(x for x, _ in train), fmean(y for _, y in train)
    variance = math.fsum((x - mx) ** 2 for x, _ in train)
    result["baseline_rmse_bps"] = math.sqrt(fmean((y - my) ** 2 for _, _, y in test))
    if all(x == train[0][0] for x, _ in train) or variance == 0:
        result["status"] = "constant_training_feature"
        return result
    slope = math.fsum((x - mx) * (y - my) for x, y in train) / variance
    result.update(
        status="evaluated",
        slope=slope,
        intercept_bps=my - slope * mx,
        model_rmse_bps=math.sqrt(fmean((y - my - slope * (x - mx)) ** 2 for _, x, y in test)),
    )
    return result


def _price_cvd_divergence(rows):
    history = deque(maxlen=15)
    for stamp, row in rows:
        mid, cvd, segment = row.get("mid"), row.get("cvd_base"), row.get("segment_start_received_at")
        direction = None
        if segment is None or not _finite(mid) or not _finite(cvd):
            history.clear()
        else:
            if history and (stamp != history[-1][0] + 60 or segment != history[-1][3]):
                history.clear()
            if len(history) == 15:
                # At tied price extremes use the most recent observation.
                high = max(reversed(history), key=lambda p: p[1])
                low = min(reversed(history), key=lambda p: p[1])
                direction = int(mid < low[1] and cvd > low[2]) - int(mid > high[1] and cvd < high[2])
            history.append((stamp, mid, cvd, segment))
        yield stamp, {**row, "cvd_divergence_15m": direction}


def compare_markets(rows_by_market: dict[str, list[tuple[int, dict]]], reference_closes: dict[int, float]) -> dict:
    """Describe each market independently. All keys in both inputs are UTC minute closes."""
    targets = _targets(reference_closes)
    markets = {}
    for market, market_rows in rows_by_market.items():
        rows = sorted(market_rows, key=lambda item: item[0])
        previous = None
        for t, row in rows:
            _validate_stamp(t)
            if t == previous or row.get("market", market) != market:
                raise ValueError(f"Duplicate minute or mismatched market at {market} {t}")
            previous = t
        rows = list(_price_cvd_divergence(rows))
        stability = {
            key: _stability(rows, key)
            for key in (
                "obi",
                "spread_bps",
                "visible_bid_base",
                "visible_ask_base",
                "visible_lifetime_mean_s",
                *(f"{side}_depth_{bps}bps" for bps in _BANDS for side in ("bid", "ask")),
                "ofi_base",
            )
        }
        horizons = {}
        for h in _HORIZONS:
            matched = [(t, row) for t, row in rows if t in targets[h]]
            cutoff = matched[len(matched) * 7 // 10][0] if matched else None
            signals = {}
            for key in _SIGNALS:
                section, _, field = key.rpartition(".")
                values = ((t, (row.get(section, {}) if section else row).get(field)) for t, row in matched)
                pairs = [(t, value, targets[h][t]) for t, value in values if _finite(value)]
                signals[key] = _forecast(pairs, cutoff, h)
            horizons[str(h)] = {"reference_pairs": len(matched), "test_start_epoch": cutoff, "signals": signals}
        elapsed = (rows[-1][0] - rows[0][0]) // 60 + 1 if rows else None
        markets[market] = {
            "minutes": len(rows),
            "first_close_epoch": rows[0][0] if rows else None,
            "last_close_epoch": rows[-1][0] if rows else None,
            "missing_minutes_between_closes": elapsed - len(rows) if rows else None,
            "orders": _lifetime_stats(rows),
            "stability": stability,
            "xauusd_forward": horizons,
            "passive_bid": _passive_stats(rows, "passive_bid", "sell_base"),
            "passive_ask": _passive_stats(rows, "passive_ask", "buy_base"),
        }
    return {"definitions": dict(_DEFINITIONS), "markets": markets}


_DEFINITIONS = {
    "scope": "Venue-specific spot and perpetual subscriptions. Dated futures sampled by REST have snapshot "
    "signals only. Markets, native units and observation resolutions remain separate.",
    "units": "Prices in market quote/base. Depth, OFI, Delta and segment CVD in market-native base tokens. "
    "Spread, impact numerator, microprice offset and XAUUSD forward returns in basis points.",
    "book": "Minute-close visible book. OBI=(visible bids-asks)/(visible bids+asks) using all published levels. "
    "bbo_imbalance uses the best queues. Microprice=(ask*bid_size+bid*ask_size)/(bid_size+ask_size). "
    "Spread and microprice offset are relative to midpoint. Display depth and batching vary by venue.",
    "bands": "Sum visible sizes within midpoint +/- 5/10/25 bps, endpoints included. Each side must reach "
    "its band edge. A fixed count of Bitfinex R0 orders can truncate the outermost price level, so "
    "that price is excluded from certified depth and ladder comparisons. Imbalance requires both sides "
    "and positive total depth.",
    "ofi": "Sum successive Cont best-quote contributions. Improved bid adds new size, worsened bid subtracts "
    "old size, unchanged bid adds size change. Subtract the mirrored ask contribution. "
    "Snapshot seeds and invalid/reset transitions cannot contribute.",
    "delta": "Aggressor buy minus sell size. delta_fraction divides by total traded size. CVD starts anew "
    "each WS segment. Zero trades requires a complete subscription minute as certified by the caller.",
    "cvd_divergence_15m": "Compare the mid with the preceding 15 consecutive minute closes in the same segment. "
    "A higher high at lower CVD is -1, a lower low at higher CVD is +1, otherwise zero. Incomplete paths are missing.",
    "ladder": "For each comparable book pair, sum positive (added) and absolute negative (pulled) net "
    "size changes by price within both visible ranges. Reductions can include executions or "
    "visibility changes. These are observations at feed resolution.",
    "passive_sides": "passive_bid faces sells, passive_ask faces buys. Match trades received within the minute "
    "between valid book observations, including the opening carried book. Require one aggressor "
    "direction and all traded prices inside joint visible range. Final unclosed and mixed intervals "
    "and intervals spanning trades from a prior minute are unmatched. matched_aggressor_fraction "
    "divides matched volume by total side volume for minutes with valid book flow. Multi-minute "
    "absorption, refill, pull and impact are weighted by matched volume.",
    "refill_pull": "Sum positive/absolute negative size changes at matched trade prices once per interval, "
    "divided by matched aggressive base volume. Observable net replenishment/depletion proxy.",
    "absorption_fraction": "Matched volume at traded prices with positive displayed refill and a flat or "
    "adverse signed mid move, divided by all matched aggressive volume on that side.",
    "impact_bps_per_base": "Sum of signed mid moves across matched intervals divided by matched aggressive "
    "base volume. Move=10000*(mid_after-mid_before)/mid_before, sign + for buys, - for sells. "
    "Descriptive association at receive-time resolution.",
    "orders": "Bitfinex R0 visible ID removals. Mean visible seconds weighted by known-lifetime removals. "
    "Unknown start times excluded. ID-removal coverage is established by the first ID-labelled "
    "removal in a segment. Aggregated ladders have no per-ID lifetime. A disappearance "
    "does not distinguish cancellation, execution or depth truncation. Cancel ratio unavailable.",
    "fast_large_screen": "Unamended R0 orders visible for <=2 seconds, sized at or above 95% of then-visible "
    "same-side orders on entry. Count when the opposite best approaches, ends within 5 bps, and no same-price "
    "contra trade was observed between entry and removal. This is a descriptive screen, not an intent or fill label.",
    "coverage": "Number of supplied complete minutes. Missing counts cover only first through last supplied "
    "close. Venue availability, subscription identity and complete-minute certification are upstream.",
    "stability": "Median over finite minute closes/flows. Lag-1 Pearson and mean absolute change use pairs "
    "exactly 60s apart in the same valid book segment. Each statistic reports its sample count.",
    "forecast": "Target=10000*(XAUUSD_close[t+h]/XAUUSD_close[t]-1), requiring every actual 1m reference "
    "close from t to t+h. Full-sample Pearson (min 3, nonconstant inputs) is descriptive. "
    "Cut chronologically at 70% of paired timestamps per market/horizon. Train single-feature OLS "
    "only on labels ending strictly before the split. Score non-overlapping test intervals against "
    "the training-mean baseline using RMSE. Require >=30 training and >=10 disjoint test pairs. "
    "No inference of causality, trading viability or venue superiority from these diagnostics.",
}
