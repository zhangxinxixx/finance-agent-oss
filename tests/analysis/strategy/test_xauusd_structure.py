"""Causal 15m follow-through stays separate from confirmed 1h swings."""

from datetime import UTC, datetime, timedelta

from apps.analysis.strategy.xauusd_structure import project_structure


def _bar(open_time, high, low, close, open_=None):
    return {
        "open_time": open_time,
        "open": close if open_ is None else open_,
        "high": high,
        "low": low,
        "close": close,
    }


def _grid(start, step, count, price):
    return [
        _bar(start + step * index, price + 0.3, price - 0.3, price)
        for index in range(count)
    ]


def _apply(bars, start, step, edits):
    for open_time, high, low, close in edits:
        index = int((open_time - start) / step)
        bars[index] = _bar(open_time, high, low, close)
    return bars


def _events(result, kind):
    return [item for item in result["events"] if item["kind"] == kind]


def test_one_hourly_close_does_not_confirm_every_older_15m_swing():
    start = datetime(2026, 11, 26, 20, 0, tzinfo=UTC)
    step = timedelta(minutes=15)
    # End at the 01:30 UTC failure. Later default bars would open a new swing and
    # hide the failed break of the latest 15m swing.
    bars = _grid(start, step, 23, 3500)
    # Two already-confirmed 15m highs, both broken before the later hourly close.
    _apply(bars, start, step, [
        (datetime(2026, 11, 26, 20, 30, tzinfo=UTC), 3520, 3498, 3508),
        (datetime(2026, 11, 26, 21, 15, tzinfo=UTC), 3524, 3510, 3522),
        (datetime(2026, 11, 26, 23, 45, tzinfo=UTC), 3566, 3558, 3562),
        (datetime(2026, 11, 27, 0, 0, tzinfo=UTC), 3568, 3560, 3564),
        (datetime(2026, 11, 27, 0, 15, tzinfo=UTC), 3574.11, 3564, 3570),
        (datetime(2026, 11, 27, 0, 30, tzinfo=UTC), 3570, 3562, 3566),
        (datetime(2026, 11, 27, 0, 45, tzinfo=UTC), 3568, 3560, 3564),
        (datetime(2026, 11, 27, 1, 0, tzinfo=UTC), 3572, 3566, 3570),
        (datetime(2026, 11, 27, 1, 15, tzinfo=UTC), 3578, 3571, 3576.48),
        (datetime(2026, 11, 27, 1, 30, tzinfo=UTC), 3576, 3571, 3572.34),
    ])
    hourly = _grid(datetime(2026, 11, 26, 18, 0, tzinfo=UTC), timedelta(hours=1), 8, 3560)
    _apply(hourly, datetime(2026, 11, 26, 18, 0, tzinfo=UTC), timedelta(hours=1), [
        (datetime(2026, 11, 26, 20, 0, tzinfo=UTC), 3570, 3554, 3564),
        (datetime(2026, 11, 26, 21, 0, tzinfo=UTC), 3578, 3560, 3572),
        (datetime(2026, 11, 26, 22, 0, tzinfo=UTC), 3585.51, 3568, 3576),
        (datetime(2026, 11, 26, 23, 0, tzinfo=UTC), 3580, 3566, 3574),
        (datetime(2026, 11, 27, 0, 0, tzinfo=UTC), 3578, 3564, 3580),
        (datetime(2026, 11, 27, 1, 0, tzinfo=UTC), 3594, 3576, 3591.46),
    ])
    result = project_structure(
        bars_15m=bars,
        bars_1h=hourly,
        bars_4h=[],
        as_of=datetime(2026, 11, 27, 2, 0, tzinfo=UTC),
        source_family="twelvedata_xauusd",
    )

    breaks = _events(result, "breakout_15m")
    assert len(breaks) >= 2
    assert any(item["evidence"]["swing"]["price"] == 3574.11 for item in breaks)
    failure = _events(result, "failed_break_15m")
    assert any(item["evidence"]["bar"]["close"] == 3572.34 for item in failure)
    assert all(item["evidence"]["lineage"] == "15m_follow_through" for item in failure)
    confirmations = _events(result, "confirmation_1h")
    assert [item["evidence"]["swing"]["price"] for item in confirmations] == [3585.51]
    assert confirmations[0]["evidence"]["bar"]["close"] == 3591.46
    assert confirmations[0]["evidence"]["lineage"] == "independent_1h_swing"
    assert confirmations[0]["evidence"]["follows_15m"] is False
    assert confirmations[0]["timeframe"] == "1h"
    assert result["higher_timeframe"]["follows_15m"] is False
    assert result["higher_timeframe"]["swing_price"] == 3585.51
    assert result["entry_permission"] is False
    assert result["stance"] == "veto"
    assert all(item["evidence"]["entry_permission"] is False for item in result["events"])


def test_same_hourly_rule_holds_for_unrelated_prices_and_does_not_repeat():
    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    step = timedelta(minutes=15)
    bars = _grid(start, step, 20, 100)
    _apply(bars, start, step, [
        (start + step * 2, 110, 99, 104),
        (start + step * 5, 112, 103, 111),
        (start + step * 8, 120, 108, 114),
        (start + step * 11, 122, 112, 121),
    ])
    hour = timedelta(hours=1)
    hourly = _grid(start, hour, 8, 100)
    _apply(hourly, start, hour, [
        (start + hour * 2, 130, 100, 118),
        (start + hour * 5, 140, 120, 136),
        (start + hour * 6, 142, 130, 138),
    ])
    first = project_structure(
        bars_15m=bars, bars_1h=hourly, bars_4h=None,
        as_of=start + hour * 8, source_family="twelvedata_xauusd",
    )
    confirmations = _events(first, "confirmation_1h")
    assert confirmations
    assert {item["evidence"]["swing"]["price"] for item in confirmations}.isdisjoint(
        {item["evidence"]["swing"]["price"] for item in _events(first, "breakout_15m")}
    )
    identities = [item["event_id"] for item in confirmations]
    assert len(identities) == len(set(identities))
    again = project_structure(
        bars_15m=bars, bars_1h=hourly, bars_4h=[],
        as_of=start + hour * 8, source_family="twelvedata_xauusd",
    )
    assert [item["event_id"] for item in _events(again, "confirmation_1h")] == identities


def test_unconfirmed_hourly_swing_and_other_source_family_are_not_used():
    start = datetime(2026, 3, 2, 0, 0, tzinfo=UTC)
    hour = timedelta(hours=1)
    # Pivot at hour 2 has only one bar on the right, so it is not confirmed.
    hourly = _grid(start, hour, 4, 200)
    _apply(hourly, start, hour, [
        (start + hour * 2, 210, 198, 205),
        (start + hour * 3, 214, 206, 213),
    ])
    bars = _grid(start, timedelta(minutes=15), 16, 200)
    result = project_structure(
        bars_15m=bars, bars_1h=hourly, bars_4h=[],
        as_of=start + hour * 4, source_family="twelvedata_xauusd",
    )
    assert _events(result, "confirmation_1h") == []
    assert result["higher_timeframe"]["status"] == "waiting"
    other = project_structure(
        bars_15m=bars, bars_1h=hourly, bars_4h=[],
        as_of=start + hour * 4, source_family="other_spot",
    )
    assert other["events"] == [] or all(
        item["evidence"]["source_family"] == "other_spot" for item in other["events"]
    )
    if result["events"] and other["events"]:
        assert {item["event_id"] for item in result["events"]}.isdisjoint(
            {item["event_id"] for item in other["events"]}
        )
