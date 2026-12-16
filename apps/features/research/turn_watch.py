"""Freeze confirmed XAUUSD swing levels and check their subsequent 15-minute closes."""

from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from apps.features.research.price_action import analyze_bars
from apps.scheduler.market_hours import xauusd_collection_is_open

BAR = timedelta(minutes=15)
SOURCE = "twelvedata_xauusd_15m"


def _expected_closes(after, through):
    cursor = after.replace(minute=after.minute // 15 * 15, second=0, microsecond=0)
    while cursor + BAR <= through:
        if xauusd_collection_is_open(cursor):
            yield cursor + BAR
        cursor += BAR


def freeze_turn_watch(bars, cutoff):
    """Look back 96 bars. Swings need five consecutive bars; known market breaks can separate swings."""
    tail = [b for b in bars if datetime.fromisoformat(b["close_time"]) <= cutoff][-96:]
    last = tail[-1] if tail else None
    watch = {"source": SOURCE, "timeframe": "15m", "as_of": cutoff.isoformat(),
             "last_close_at": last["close_time"] if last else None,
             "last_close": last["close"] if last else None, "levels": []}
    if not last or cutoff - datetime.fromisoformat(last["close_time"]) > BAR:
        return watch
    pivots = []
    start = 0
    for i in range(1, len(tail) + 1):
        if i < len(tail):
            before, after = (datetime.fromisoformat(row["close_time"]) for row in tail[i-1:i+1])
            if after - before == BAR:
                continue
        pivots.extend({**p, "index": start + p["index"]} for p in analyze_bars(tail[start:i])["pivots"])
        if i < len(tail) and any(_expected_closes(before, after - BAR)):
            pivots.clear()
        start = i
    for side, rounding in (("high", ROUND_CEILING), ("low", ROUND_FLOOR)):
        candidates = []
        for pivot in pivots:
            if pivot["side"] != side:
                continue
            price = pivot["price"]
            closes = [bar["close"] for bar in tail[pivot["index"] + 1:]]
            if (side == "high" and max(closes) <= price and last["close"] < price
                    or side == "low" and min(closes) >= price and last["close"] > price):
                candidates.append(pivot)
        if candidates:
            pivot = min(reversed(candidates), key=lambda p: abs(p["price"] - last["close"]))
            level = Decimal(str(pivot["price"])).quantize(Decimal(".01"), rounding=rounding)
            watch["levels"].append({"side": side, "price": str(level), "pivot_at": pivot["pivot_time"],
                                    "pivot_price": pivot["price"], "confirmed_at": pivot["confirmed_at"]})
    return watch


def review_turn_watch(prior, bars, cutoff):
    """Record observed closes in issue order. Equal closes and wick crossings do not qualify."""
    issued = datetime.fromisoformat(prior["available_at"])
    expected = [at.isoformat() for at in _expected_closes(issued, cutoff)]
    by_time = {bar["close_time"]: bar["close"] for bar in bars}
    observed = [at for at in expected if at in by_time]
    before_issue = issued.replace(minute=issued.minute // 15 * 15, second=0, microsecond=0)
    while not xauusd_collection_is_open(before_issue - BAR):
        before_issue -= BAR
    anchor = by_time.get(before_issue.isoformat())
    results = []
    for level in prior["watch"]["levels"]:
        price, direction = float(level["price"]), 1 if level["side"] == "high" else -1
        confirmed, reversed_at = None, None
        previous_close = anchor
        already_beyond = anchor is not None and direction * (anchor - price) > 0
        for at in expected:
            close = by_time.get(at)
            if close is None:
                previous_close = None
                continue
            distance = direction * (close - price)
            point = {"at": at, "close": close}
            if confirmed is None and distance > 0 and previous_close is not None and direction * (previous_close - price) <= 0:
                confirmed = point
            elif confirmed is not None and distance < 0:
                reversed_at = point
                break
            previous_close = close
        results.append({"side": level["side"], "price": level["price"],
                        "already_beyond": already_beyond, "confirmed": confirmed, "reversed": reversed_at})
    return {"report_id": prior["report_id"], "available_at": prior["available_at"],
            "prior_cutoff": prior["watch"]["as_of"], "primary_sha256": prior["primary_sha256"],
            "anchor_at": before_issue.isoformat() if anchor is not None else None,
            "anchor_close": anchor, "last_close_at": observed[-1] if observed else None,
            "expected": len(expected), "observed": len(observed), "levels": results}
