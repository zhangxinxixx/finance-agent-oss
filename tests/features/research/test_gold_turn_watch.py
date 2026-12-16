from datetime import UTC, datetime, timedelta

from apps.features.research.turn_watch import BAR, freeze_turn_watch, review_turn_watch
from apps.renderer.markdown.factor_response import factor_report_appendix


START = datetime(2026, 12, 11, 4, tzinfo=UTC)


def bars_at(start=START):
    values = [(100, 101, 99), (100, 101.1, 99.3), (100.5, 102.121, 99.4),
              (100, 101, 99.1), (99.5, 100.4, 98.118), (100.2, 100.9, 99.1),
              (100, 101, 99.2)]
    return [{"close_time": (start + i*BAR).isoformat(), "open": close, "close": close,
             "high": high, "low": low} for i, (close, high, low) in enumerate(values)]


def test_nearest_intact_swing_known_after_two_right_bars_and_outward_rounding():
    bars = bars_at()
    assert freeze_turn_watch(bars, START+3*BAR)["levels"] == []
    assert [level["price"] for level in freeze_turn_watch(bars, START+4*BAR)["levels"]] == ["102.13"]
    watch = freeze_turn_watch(bars, START+6*BAR)
    assert [(level["side"], level["price"], level["confirmed_at"]) for level in watch["levels"]] == [
        ("high", "102.13", bars[4]["close_time"]), ("low", "98.11", bars[6]["close_time"])]
    assert not freeze_turn_watch(bars, START+8*BAR)["levels"]
    # A previously broken high does not become a fresh breakout call when price returns below it.
    after = [{**bars[-1], "close": cl, "high": max(cl, 101),
              "close_time": (START+i*BAR).isoformat()} for i, cl in [(7, 103), (8, 100)]]
    assert [level["side"] for level in freeze_turn_watch(bars+after, START+8*BAR)["levels"]] == ["low"]


def test_missing_trading_bars_cut_off_earlier_levels_but_scheduled_maintenance_keeps_them():
    bars = bars_at(datetime(2026, 12, 10, 20, 30, tzinfo=UTC))
    # Last pre-maintenance close at 22:00 UTC; first next regular close at 23:15.
    resumed = {**bars[-1], "close_time": "2026-12-10T23:15:00+00:00"}
    def watch(last):
        return freeze_turn_watch(bars+[last], datetime.fromisoformat(last["close_time"]))
    assert len(watch(resumed)["levels"]) == 2
    assert watch({**resumed, "close_time": "2026-12-10T23:30:00+00:00"})["levels"] == []


def test_post_publication_close_reclaim_and_missing_bar_disclosed_separately():
    bars = bars_at()
    watch = freeze_turn_watch(bars, START+6*BAR)
    issued = START+8*BAR+timedelta(minutes=4)
    prior = {"available_at": issued.isoformat(), "watch": watch,
             "report_id": "gold_macro_daily:old", "primary_sha256": "a"*64}
    # Wick crosses both levels at every timestamp. Only close prices can confirm.
    follow = [{"close_time": (START+i*BAR).isoformat(), "close": cl, "high": 110, "low": 88}
              for i, cl in [(7, 110), (8, 90), (9, 102.13), (10, 102.13001),
                            (11, 102.13), (13, 101), (14, 98.1), (15, 105)]]
    review = review_turn_watch(prior, follow, START+14*BAR)
    assert (review["expected"], review["observed"]) == (6, 5)
    high, low = review["levels"]
    assert high["confirmed"] == {"at": (START+10*BAR).isoformat(), "close": 102.13001}
    assert high["reversed"] == {"at": (START+13*BAR).isoformat(), "close": 101}
    assert low["confirmed"]["at"] == (START+14*BAR).isoformat() and low["reversed"] is None
    body, figure = factor_report_appendix({"turn_watch": watch, "turn_review": review})
    assert figure is None and "缺 1 根" in body and "突破失效" in body and "102.13001" in body
    assert "/reports/gold_macro_daily%3Aold" in body
    partial = review_turn_watch(prior, [], START+14*BAR)
    assert partial["observed"] == 0 and partial["levels"][0]["confirmed"] is None
    assert "等待可核对的收盘" in factor_report_appendix({"turn_watch": watch, "turn_review": partial})[0]


def test_already_above_at_publication_and_gap_never_count_as_fresh_cross():
    watch = freeze_turn_watch(bars_at(), START+6*BAR)
    issued = START+8*BAR+timedelta(minutes=4)
    prior = {"available_at": issued.isoformat(), "watch": watch,
             "report_id": "gold_macro_daily:later", "primary_sha256": "b"*64}
    follow = [{"close_time": (START+i*BAR).isoformat(), "close": cl}
              for i, cl in [(8, 104), (9, 105), (10, 100), (12, 104), (13, 100), (14, 104)]]
    before = review_turn_watch(prior, follow, START+12*BAR)
    assert before["levels"][0]["already_beyond"] and before["levels"][0]["confirmed"] is None
    assert "发布前已收在上方" in factor_report_appendix({"turn_watch": watch, "turn_review": before})[0]
    after = review_turn_watch(prior, follow, START+14*BAR)
    assert after["levels"][0]["confirmed"] == {"at": (START+14*BAR).isoformat(), "close": 104}
