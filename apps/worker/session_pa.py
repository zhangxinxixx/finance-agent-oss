"""Advance only the price-action layer of today's registered research."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path

from apps.analysis.strategy.intraday_v1.clock_and_day import (
    evaluate_event_window, is_quiet_hours, resolve_strategy_day,
)
from apps.analysis.strategy.intraday_v1.models import utc
from apps.output.gold_session_research import session_reader_markdown, verified_session_bundle
from apps.output.session_pa import FRAMES, read_pa, write_pa
from apps.runtime.output_disposition import is_output_purged
from apps.worker.gold_session_evidence import BJT, bjt, calendar, main_text, spot
from apps.worker.pipelines.intraday_candidate_monitor import PERIODS

LOOKBACK = {"4h": timedelta(days=7), "1h": timedelta(days=3), "15m": timedelta(days=1), "5m": timedelta(hours=3)}


def chart_rows(rows, frame, cutoff):
    """Keep gaps visible, including exchange breaks. Never insert a synthetic candle."""
    result = []
    last = None
    for r in rows:
        close = utc(r["close_at"])
        if not r.get("is_closed", True) or not close <= utc(r["retrieved_at"]) <= cutoff:
            continue
        if (close - utc(r["open_at"]) != PERIODS[frame] or last and utc(r["open_at"]) < last
                or not 0 < r["l"] <= min(r["o"], r["c"]) <= max(r["o"], r["c"]) <= r["h"]):
            raise ValueError(f"invalid {frame} OHLC sequence")
        result.append(dict(t=bjt(close), o=r["o"], h=r["h"], l=r["l"], c=r["c"],
                           gap=last is not None and last != utc(r["open_at"])))
        last = close
    return result


def _strategy_change(old, new):
    if not old or not (new["plans"] or old["plans"]):
        return ""
    old_by_side = {p["direction"]: p for p in old["plans"]}
    changes = []
    for p in new["plans"]:
        prev = old_by_side.pop(p["direction"], None)
        label = "向上" if p["direction"] == "long" else "向下"
        if not prev:
            changes.append(f"新增{label}预案")
        elif any(prev[k] != p[k] for k in ("entry_low", "entry_high", "stop", "tp1", "tp2")):
            changes.append(f"{label}预案按最新收盘重算，原价格组合失效")
    for side in old_by_side:
        changes.append(("向上" if side == "long" else "向下") + "预案撤销")
    return "本次复核，" + "，".join(changes) + "。" if changes else "本次复核沿用上版观察条件。"


def _hold_reason(packet, cutoff, times):
    if packet["historical_replay"]:
        return None
    event = evaluate_event_window(cutoff, [{"event_time": e["at"]} for e in packet["major_events"]])
    if event.new_entry_paused or (event.phase == "EVENT_POST_EVAL" and
            (not times["15m"] or utc(times["15m"]) - PERIODS["15m"] < event.event.event_at)):
        return "重要数据窗口内暂停评估，等发布后首根完整 15 分钟线。"
    if any(not times[k] or cutoff - utc(times[k]) >= PERIODS[k] for k in ("15m", "1h", "4h")):
        return "方向与确认周期尚未对齐，等对应周期的新收盘。"
    return None


def project(packet, narrative, previous=None):
    from apps.analysis.strategy.gold_session_pa import build_session_pa

    cutoff = utc(packet["research_cutoff"])
    charts = {key: chart_rows(packet["spot"].get(key, []), key, cutoff) for key in FRAMES}
    times = {key: rows[-1]["t"] if rows else None for key, rows in charts.items()}
    previous = previous or {}
    if previous and any(old and times[k] and times[k] < old for k, old in previous["closes"].items()):
        return None
    changed = {k for k in times if times[k] != previous.get("closes", {}).get(k)}
    hold = _hold_reason(packet, cutoff, times)
    if previous and not changed and (not hold or previous["summary"] == hold):
        return None
    historical = packet["historical_replay"]
    review = not previous or bool(changed - {"5m"})
    if review:
        result = build_session_pa(packet, narrative)
        frames = {k: dict(judgment=result["frames"][k]["judgment"], evidence=result["frames"][k]["evidence"])
                  for k in FRAMES}
        plans = result["plans"]
        status, summary = result["status"], result["summary"]
    else:
        # A five-minute chart tick must never move the strategy levels.
        plans, status, summary = previous["plans"], previous["status"], previous["summary"]
        change = previous["change"]
        frames = {k: dict(row) for k, row in previous["frames"].items()}
        if not charts["5m"]:
            frames["5m"] = dict(judgment="缺少最近的 5 分钟收盘", evidence=[])
        elif "5m" in changed:
            last = charts["5m"][-1]
            frames["5m"] = dict(judgment=f"最近 5 分钟从 {last['o']:,.2f} 至 {last['c']:,.2f}，只辅助观察",
                                evidence=[f"区间 {last['l']:,.2f}–{last['h']:,.2f}，等待下一根 15 分钟线。"])
    if hold:
        plans, status, summary = [], "paused", hold
    if review or hold:
        change = _strategy_change(previous, {"plans": plans})
    for k in FRAMES:
        if review or k == "5m":
            frames[k]["candles"] = charts[k]
    return dict(schema="session_pa.v1", frames=frames, plans=plans, status=status, summary=summary, change=change,
                historical=historical, closes=times, chart_at=times["5m"], strategy_at=times["15m"],
                direction_at=times["1h"], market_close=packet["market_close"], as_of=bjt(cutoff),
                quiet_hours=is_quiet_hours(cutoff), source="Twelve Data · XAU/USD", trade_date=packet["trade_date"])


def refresh_session_pa(db, root, item, cutoff, *, initial=False):
    """Caller holds the session worker lock. Replays use their original frozen series only."""
    if (is_output_purged(item) or any(is_output_purged(a) for a in item.artifacts)
            or not verified_session_bundle(item, item.artifacts, root)):
        raise ValueError("cannot attach PA to an unverified session")
    primary, = (a for a in item.artifacts if a.is_primary and a.artifact_type == "analysis_md")
    packet = json.loads(Path(primary.file_path).with_name("frozen_inputs.json").read_bytes())
    base = session_reader_markdown(item, item.artifacts, root)
    if not base:
        if (primary.artifact_metadata or {}).get("reader_markdown"):
            raise ValueError("invalid session reading edition")
        base = main_text(item, root)["markdown"]
    prior = read_pa(root, item, primary, base)
    if (packet["report_id"] != item.report_id or packet["trade_date"] != str(item.trade_date)
            or packet["historical_replay"] != bool(item.report_metadata.get("historical_replay"))):
        raise ValueError("PA source mismatch")
    if initial:
        if prior:
            return dict(status="already_attached")
    else:
        if (packet["historical_replay"] or resolve_strategy_day(cutoff) != item.trade_date or
                not utc(packet["research_cutoff"]) <= cutoff < utc(packet["market_close"])):
            return dict(status="outside_session")
        packet["research_cutoff"] = bjt(cutoff)
        packet["spot"] = {key: spot(db, cutoff, key, cutoff - duration) for key, duration in LOOKBACK.items()}
        start = datetime.combine(item.trade_date, datetime.min.time(), BJT)
        packet["major_events"] = calendar(db, root, start, cutoff)
    view = project(packet, base, prior[0] if prior else None)
    if not view:
        return dict(status="no_new_close", report_id=item.report_id)
    view["previous_revision"] = (primary.artifact_metadata.get("session_pa") or {}).get("data")
    view["input_versions"] = {k: [dict(fact=r["fact"], sha256=r["sha256"], retrieved_at=r["retrieved_at"])
                                      for r in rows] for k, rows in packet["spot"].items()}
    if prior and all(view["closes"][k] == prior[0]["closes"][k] for k in FRAMES if k != "5m"):
        # The new chart must cite the exact higher-timeframe data used for the retained plan.
        for k in ("15m", "1h", "4h"):
            view["input_versions"][k] = prior[0]["input_versions"][k]
    view["events"] = packet["major_events"]
    receipt = write_pa(root, item, primary, base, view)
    result = dict(status="updated", report_id=item.report_id, chart_at=view["chart_at"],
                  strategy_at=view["strategy_at"], direction_at=view["direction_at"], **receipt)
    db.commit()
    return result
