from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
import json

import pytest

from apps.analysis.strategy.gold_session_pa import build_session_pa


def _rows(end, minutes, prices):
    period = timedelta(minutes=minutes)
    close = datetime.fromisoformat(end) - period * len(prices)
    rows = []
    for opening, high, low, last in prices:
        rows.append(dict(open_at=close.isoformat(), close_at=(close + period).isoformat(),
                         retrieved_at=(close + period).isoformat(), o=opening, h=high, l=low, c=last))
        close += period
    return rows


@pytest.fixture
def packet():
    return {
        "research_cutoff": "2030-01-02T18:50:00+08:00",
        "market_close": "2030-01-02T22:00:00+08:00",
        "historical_replay": True,
        "spot_source": "Twelve Data XAU/USD",
        "spot": {
            "4h": _rows("2030-01-02T16:00:00+08:00", 240, [
                (109, 113, 104, 110), (110, 115, 103, 106), (106, 109, 100, 104),
                (104, 112, 102, 110), (110, 116, 104, 112), (112, 113, 86, 94),
            ]),
            "1h": _rows("2030-01-02T18:00:00+08:00", 60, [
                (110, 113, 96, 109), (109, 112, 98, 107), (107, 109, 72, 75),
                (75, 102, 73, 99.73), (98, 101.70, 87.50, 98.88),
            ]),
            "15m": _rows("2030-01-02T18:45:00+08:00", 15, [
                (98, 99, 94, 95), (95, 106, 95, 105), (106, 113, 102, 102),
                (103, 106, 100, 100), (100, 104, 92, 97), (96, 112.68, 94, 107),
                (105, 111, 93, 93), (94, 94.50, 70, 71), (71, 78, 65, 72),
                (72, 77, 64.54, 73), (74, 86, 74, 76), (77, 80, 72.70, 74),
                (75, 85, 72.16, 84), (84, 100.24, 83, 96), (97, 98, 90, 91),
                (91, 100.60, 86, 99.73), (97.50, 101.70, 94, 98), (99, 99, 92, 94),
                (93, 94, 87.50, 92), (92, 101, 91, 98.88), (99, 106, 98.24, 103),
                (103, 104, 100.04, 101.40), (101.45, 106.42, 101.29, 105.30),
            ]),
        },
    }


def test_session_pa_waits_and_emits_two_bounded_research_plans(packet):
    original = deepcopy(packet)
    narrative = "## 下一项验证\n等待 1H 收盘验证 100.00。\n\n## 期权\nGC 5000.00。"
    result = build_session_pa(packet, narrative)

    assert result["status"] == "waiting"
    assert result["mode"] == "research"
    assert result["historical_replay"] is True
    assert result["execution_ready"] is result["trade_permission"] is False
    assert set(result["frames"]) == {"4h", "1h", "15m", "5m"}
    assert "下方" in result["frames"]["4h"]["judgment"]
    assert "下方" in result["frames"]["1h"]["judgment"]
    assert "上方" in result["frames"]["15m"]["judgment"]
    assert any("综合报告" in line for line in result["frames"]["4h"]["evidence"])
    assert result["frames"]["5m"]["judgment"] == "缺少可用收盘"
    assert [p["direction"] for p in result["plans"]] == ["long", "short"]
    for plan, side in zip(result["plans"], (1, -1)):
        low, high, worst, stop, anchor, tp1, tp2 = (
            Decimal(plan[key]) for key in ("entry_low", "entry_high", "entry_worst", "stop", "stop_anchor", "tp1", "tp2")
        )
        assert low < high
        assert worst == (high if side == 1 else low)
        risk = side * (worst - stop)
        assert risk == Decimal(plan["stop_distance_usd"]) and 0 < risk <= 20
        assert side * stop < side * anchor
        assert side * worst < side * tp1 < side * tp2
        for key, tp in (("rr1", tp1), ("rr2", tp2)):
            rr = (side * (tp - worst) - Decimal(plan["assumed_cost_usd_per_oz"])) / risk
            assert Decimal(plan[key]) >= Decimal("1.50")
            assert 0 <= rr - Decimal(plan[key]) < Decimal("0.01")
        assert plan["status"] == "waiting" and plan["trade_permission"] is False
        assert all(frame in plan["condition"] for frame in ("4H", "1H", "15m", "5m"))
        assert "50%" in plan["management"] and "收市" in plan["invalidation"]
    assert "100.00 上方" in result["plans"][0]["condition"]
    assert "100.00 下方" in result["plans"][1]["condition"]
    assert "5000.00" not in json.dumps(result, allow_nan=False)
    assert packet == original


def test_future_candles_and_late_receipts_cannot_change_frozen_research(packet):
    expected = build_session_pa(packet, "")
    packet["spot"]["4h"].extend(_rows("2030-01-02T20:00:00+08:00", 240, [(95, 180, 93, 170)]))
    late = dict(packet["spot"]["15m"][-1], h=180, c=170, retrieved_at="2030-01-02T18:51:00+08:00")
    packet["spot"]["15m"].append(late)
    assert build_session_pa(packet, "") == expected


def test_gap_is_reported_and_blocks_cross_gap_confirmation(packet):
    del packet["spot"]["15m"][-4]
    result = build_session_pa(packet, "")
    assert result["status"] == "insufficient"
    assert result["plans"] == []
    assert any("缺段" in item for item in result["frames"]["15m"]["evidence"])
    assert not any("确认摆动" in item for item in result["frames"]["15m"]["evidence"])


def test_plans_are_omitted_when_structural_stop_is_too_far(packet):
    for rows in packet["spot"].values():
        for row in rows:
            for field in "ohlc":
                row[field] *= 10
    result = build_session_pa(packet, "")
    assert result["status"] == "waiting"
    assert result["plans"] == []
    assert "结构止损" in result["summary"]


def test_futures_prices_and_expired_session_do_not_produce_plans(packet):
    futures_packet = dict(packet, spot_source="CME GC FEB27")
    assert build_session_pa(futures_packet, "")["status"] == "insufficient"
    expired_packet = dict(packet, market_close=packet["research_cutoff"])
    result = build_session_pa(expired_packet, "")
    assert result["status"] == "closed"
    assert result["plans"] == []
