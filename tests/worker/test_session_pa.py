from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.analysis.strategy import gold_session_pa
from apps.output.session_pa import reader_pa, write_pa
from apps.worker import session_pa


def when(hhmm):
    return datetime.fromisoformat(f"2026-12-11T{hhmm}:00+08:00")


def candle(period, end, **override):
    row = dict(open_at=(when(end) - session_pa.PERIODS[period]).isoformat(), close_at=when(end).isoformat(),
               retrieved_at=when(end).isoformat(), o=1, h=3, l=1, c=2)
    return {**row, **override}


@pytest.fixture
def packet():
    return dict(research_cutoff=when("16:33").isoformat(), market_close=when("23:00").isoformat(),
                major_events=[], historical_replay=False, trade_date="2026-12-11", spot_source="Twelve Data XAU/USD",
                spot={p: [candle(p, "16:00" if p.endswith("h") else "16:30")] for p in session_pa.FRAMES})


def test_tick_5m_preserves_strategy_15m_reviews_and_hourly_changes_direction(packet, monkeypatch):
    calls = []
    def review(*_):
        calls.append(1)
        return dict(frames={p: {"judgment": p, "evidence": []} for p in session_pa.FRAMES},
                    status="waiting", summary=str(len(calls)),
                    plans=[dict(direction="long", entry_low="1", entry_high="2", stop="0.9", tp1="4", tp2="5")])

    monkeypatch.setattr(gold_session_pa, "build_session_pa", review)
    prior = session_pa.project(packet, "")
    assert session_pa.project(packet, "", prior) is None
    # A re-read of the same 15m close can contain additional history. It must
    # not silently replace the version associated with the old plan on a 5m tick.
    packet["spot"]["15m"].insert(0, candle("15m", "16:15"))
    packet["spot"]["5m"].append(candle("5m", "16:35"))
    packet["research_cutoff"] = when("16:38").isoformat()
    chart = session_pa.project(packet, "", prior)
    assert chart["chart_at"] == when("16:35").isoformat()
    assert chart["frames"]["15m"] == prior["frames"]["15m"]
    assert len(calls) == 1 and chart["plans"] == prior["plans"] and chart["strategy_at"] == prior["strategy_at"]
    assert session_pa.project(packet, "", chart) is None
    packet["research_cutoff"] = when("16:48").isoformat()
    delayed = session_pa.project(packet, "", chart)
    assert delayed["plans"] == [] and delayed["status"] == "paused"
    assert session_pa.project(packet, "", delayed) is None
    packet["spot"]["15m"].append(candle("15m", "16:45"))
    quarter = session_pa.project(packet, "", delayed)
    assert len(calls) == 2 and quarter["strategy_at"] == when("16:45").isoformat()
    assert quarter["direction_at"] == prior["direction_at"] and quarter["plans"]
    packet["research_cutoff"] = when("17:03").isoformat()
    for k in ["1h", "15m", "5m"]:
        packet["spot"][k].append(candle(k, "17:00"))
    hour = session_pa.project(packet, "", quarter)
    assert len(calls) == 3 and hour["direction_at"] == hour["strategy_at"] == hour["chart_at"] == when("17:00").isoformat()
    assert session_pa.project(packet, "", hour) is None


def test_pre_warning_and_off_grid_release_require_full_15m(packet):
    packet["major_events"] = [dict(at=when("16:32").isoformat())]
    assert session_pa.project(packet, "")["status"] == "paused"
    packet["research_cutoff"] = when("16:48").isoformat()
    packet["spot"]["15m"].append(candle("15m", "16:45"))
    assert session_pa.project(packet, "")["status"] == "paused"
    packet["research_cutoff"] = when("17:03").isoformat()
    for k in ("15m", "1h"):
        packet["spot"][k].append(candle(k, "17:00"))
    assert session_pa.project(packet, "")["status"] == "insufficient"


def test_chart_clocks_gaps_and_revisions(packet):
    rows = [candle("5m", "16:05"), candle("5m", "16:15"), candle("5m", "16:20", is_closed=False),
            candle("5m", "16:25", retrieved_at=when("16:50").isoformat()), candle("5m", "16:40")]
    result = session_pa.chart_rows(rows, "5m", when("16:33"))
    assert [r["gap"] for r in result] == [False, True]
    with pytest.raises(ValueError, match="OHLC"):
        session_pa.chart_rows([candle("5m", "16:15", c=4)], "5m", when("16:33"))
    view = session_pa.project(packet, "")
    packet["spot"]["15m"] = [candle("15m", "16:15")]
    assert session_pa.project(packet, "", view) is None


@pytest.mark.parametrize("base", ["## 日内短线走势分析\n\n原文\n\n## 下一项验证\n\n收盘", "原文无固定章节"])
def test_strategy_archive_is_separate_and_bound_to_exact_report(tmp_path, packet, base):
    item = SimpleNamespace(asset="XAUUSD", trade_date=date(2026, 12, 11), run_id=str(uuid4()),
                           report_id="session", report_metadata={"historical_replay": False})
    primary = SimpleNamespace(artifact_metadata={"old": True}, sha256="abc")
    receipt = write_pa(tmp_path, item, primary, base, session_pa.project(packet, base))
    data, body = reader_pa(tmp_path, item, primary, base)
    assert primary.artifact_metadata["old"] and not data["execution_ready"]
    assert body.startswith("# 黄金日内短线")
    assert "原文" not in body and "下一项验证" not in body
    assert item.report_id in body and "2026-12-11 16:33" in body
    assert "15 分钟" in body and "12-11 16:30" in body
    assert data["revision"] == receipt["revision"] and Path(receipt["markdown"]).read_text() == body
    with pytest.raises(ValueError, match="different source"):
        reader_pa(tmp_path, item, primary, "另一稿")
    Path(receipt["markdown"]).write_text("tampered")
    with pytest.raises(ValueError, match="hash mismatch"):
        reader_pa(tmp_path, item, primary, base)


def test_5m_outage_does_not_freeze_15m_or_mask_lost_direction(packet):
    previous = session_pa.project(packet, "")
    packet["research_cutoff"] = when("16:48").isoformat()
    packet["spot"]["5m"] = []
    packet["spot"]["15m"].append(candle("15m", "16:45"))
    new = session_pa.project(packet, "", previous)
    assert new["chart_at"] is None and new["strategy_at"] == when("16:45").isoformat()
    packet["spot"]["1h"] = []
    blocked = session_pa.project(packet, "", new)
    assert blocked["direction_at"] is None and blocked["status"] == "paused" and not blocked["plans"]
