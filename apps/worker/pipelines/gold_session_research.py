"""One daily research narrative with separately versioned, read-only intraday PA updates."""
from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from apps.analysis.strategy.intraday_v1.clock_and_day import resolve_strategy_day
from apps.worker.gold_session_evidence import (
    BJT, FAMILY, NY, bjt, calendar, edition_key, headlines, macro_evidence, morning,
    option_evidence, settlement_at, spot,
)
from apps.worker.pipelines.intraday_candidate_monitor import spot_source
from database.models.report import ReportItem

PROMPT = Path(__file__).resolve().parents[2] / "analysis/prompts/gold_session_research.md"
QUARTER = timedelta(minutes=15)
CALLER = "gold_session_research"
LABELS = {"first": "日内综合", "replay": "美盘综合复盘"}


def session_window(day):
    return (datetime.combine(day, time(10), BJT), datetime.combine(day, time(9), NY),
            datetime.combine(day, time(17), NY))


def current_report(db, day, cutoff):
    return db.scalar(select(ReportItem).where(
        ReportItem.asset == "XAUUSD", ReportItem.family == FAMILY, ReportItem.trade_date == day,
        ReportItem.lifecycle_status == "generated", ReportItem.created_at <= cutoff,
    ).order_by(ReportItem.created_at.desc()).limit(1))


def prepare(db, root, cutoff, *, replay=False):
    day = resolve_strategy_day(cutoff)
    start, ny, end = session_window(day)
    if day.weekday() >= 5 or not start <= cutoff < end:
        return "outside_session", None
    if not replay:
        existing = current_report(db, day, cutoff)
        if existing is not None:
            return "daily_registered", existing
    s = settlement_at(db, root, day, cutoff)
    if not s:
        return "waiting_for_current_cme", None
    key = edition_key(s)
    events = calendar(db, root, start, cutoff)
    bars = spot(db, cutoff, "15m", start - timedelta(hours=5))
    if not bars or not timedelta(0) <= cutoff - datetime.fromisoformat(bars[-1]["close_at"]) <= QUARTER:
        return "waiting_for_fresh_15m", None
    macro = morning(db, day, cutoff, root)
    if not macro:
        return "waiting_for_verified_morning", None
    label = "replay" if replay else "first"
    # A late final or corrected bulletin must not create another paid daily narrative.
    identity = f"{CALLER}/{day}"
    if replay:
        digest = sha256((key + "|replay" + bjt(cutoff)).encode()).hexdigest()
        identity += "/" + digest
    run_id = str(uuid5(NAMESPACE_URL, identity))
    roll = dict(edition=key, phase=s["phase"], available_at=s["available_at"])
    packet = dict(trade_date=str(day), research_cutoff=bjt(cutoff), ny_review=bjt(ny), market_close=bjt(end),
                  triggers=[label], session=roll, label=LABELS[label], historical_replay=replay,
                  report_id=f"{CALLER}:{run_id}", run_id=run_id, macro=macro, settlement=s,
                  major_events=events,
                  spot_source="Twelve Data XAU/USD, 美元/盎司，所列均为已收盘，缺时段不补齐",
                  spot={"15m": bars, "5m": spot(db, cutoff, "5m", cutoff - timedelta(hours=2)),
                        "1h": spot(db, cutoff, "1h", cutoff - timedelta(days=3)),
                        "4h": spot(db, cutoff, "4h", cutoff - timedelta(days=7))},
                  macro_data=macro_evidence(db, cutoff), headlines=headlines(db, start, cutoff))
    if any(e["source"] == "fomc_calendar" and datetime.fromisoformat(e["at"]).astimezone(NY).date() == day
           for e in events):
        from apps.features.macro.fomc_editions import latest_fomc_brief

        fed = latest_fomc_brief(root, cutoff, meeting_date=day)
        if fed:
            packet["fomc"] = {k: fed.get(k) for k in (
                "meeting_date", "decision_at", "press_at", "as_of", "phase", "official", "pricing",
                "projection_comparison", "run_id", "calendar_url")}
    return "ready", packet


def complete_packet(root, packet):
    s = packet["settlement"]
    packet["options"] = option_evidence(root, s, datetime.fromisoformat(packet["research_cutoff"]))
    return packet


def messages(packet):
    return [dict(role="system", content=PROMPT.read_text(encoding="utf-8")),
            dict(role="user", content=json.dumps(packet, ensure_ascii=False, allow_nan=False, separators=(",", ":")))]


def generate(db, packet, gateway):
    from apps.worker.research_markdown import audited_generation

    return audited_generation(db, packet, gateway, caller=CALLER, prompt=messages(packet))


def render(packet, audit):
    from apps.analysis.options.llm_conclusion import parse_llm_response

    body = parse_llm_response(audit.response_text)
    parts = re.split(r"^## (.+)$", body, flags=re.M)
    expected = re.findall(r"^## (.+)$", PROMPT.read_text(), re.M)
    if parts[1::2] != expected or any(not value.strip() for value in parts[2::2]):
        raise ValueError("incomplete session analysis")
    if re.search(r"金十|jin10|暂不支持|不能证明|不能确认", body, re.I):
        raise ValueError("unreviewed source or stock disclaimer in session report")
    s = packet["settlement"]
    cutoff = datetime.fromisoformat(packet["research_cutoff"]).astimezone(BJT)
    phase = "终版" if s["phase"] == "FINAL" else "初版"
    stamp = datetime.fromisoformat(s["available_at"]).astimezone(BJT)
    title = f"黄金{packet['label']}｜{cutoff:%Y-%m-%d %H:%M}"
    header = (f"# {title}\n\n北京时间截至 **{cutoff:%Y-%m-%d %H:%M:%S}**，"
              f"CME {s['trade_date']} 第 {s['bulletin']} 号{phase}公报于 {stamp:%m-%d %H:%M:%S} 完成核验。")
    if packet["historical_replay"]:
        header += f" 本文为 {audit.created_at.astimezone(BJT):%Y-%m-%d %H:%M} 生成的历史复盘。"
    morning = packet["macro"]
    observed = datetime.fromisoformat(morning["analysis_cutoff"])
    registered = datetime.fromisoformat(morning["registered_at"])
    header += (f"\n\n早报取数截至 {observed:%m-%d %H:%M}，于 {registered:%m-%d %H:%M} 入库。"
               "入库前的走势只用于事后对照。")
    return title, f"{header}\n\n{body}\n", parts[2].strip().split("\n\n")[0]


def register(db, root, packet, audit):
    from apps.worker.research_markdown import store_research_bundle

    title, markdown, summary = render(packet, audit)
    s = packet["settlement"]
    refs = [dict(source_key=k, sha256=v["sha256"], url=v["url"], data_date=s["trade_date"])
            for k, v in s["sources"].items()]
    for role in ("macro", "previous"):
        if packet.get(role):
            refs.append(dict(source_key=role, sha256=packet[role]["sha256"], ref=packet[role]["report_id"]))
    last = packet["spot"]["15m"][-1]
    refs.append(dict(source_key=spot_source("15m"), sha256=last["sha256"], captured_at=last["close_at"]))
    result = store_research_bundle(
        db, root, packet, audit, caller=CALLER, family=FAMILY, title=title, markdown=markdown,
        summary=summary, refs=refs, metadata={"session": packet["session"], "triggers": packet["triggers"]})
    db.commit()
    return {**result, "triggers": packet["triggers"]}


def run(db, root, *, replay_at=None, dry_run=False):
    import fcntl
    from apps.llm.gateway import LLMGateway
    from database.models.analysis import LLMCallAudit

    root = root.resolve()
    output = root / "outputs" / CALLER
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".session.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cutoff = replay_at or datetime.now(UTC)
        if cutoff.utcoffset() is None or cutoff > datetime.now(UTC):
            raise ValueError("research cutoff must be an elapsed, timezone-aware instant")
        status, packet = prepare(db, root, cutoff, replay=replay_at is not None)
        if status == "daily_registered":
            if dry_run:
                return {"status": status, "report_id": packet.report_id}
            from apps.worker.session_pa import refresh_session_pa
            return refresh_session_pa(db, root, packet, cutoff)
        if packet is None:
            return {"status": status, "as_of": bjt(cutoff)}
        rid = packet["report_id"]
        existing = db.get(ReportItem, rid)
        if existing is not None:
            from apps.output.gold_session_research import verified_session_bundle
            if not verified_session_bundle(existing, existing.artifacts, root):
                raise ValueError("registered session report does not match its frozen bundle")
            return dict(status="already_registered", report_id=rid)
        if dry_run:
            return dict(status=status, report_id=rid, triggers=packet["triggers"],
                        cme_available_at=packet["settlement"]["available_at"])
        prior = db.scalar(select(LLMCallAudit).where(LLMCallAudit.report_id == rid, LLMCallAudit.caller == CALLER)
                          .order_by(LLMCallAudit.created_at.desc()).limit(1))
        gateway = LLMGateway.for_report(db=db, stream=False, timeout=900)
        if prior:
            frozen = json.loads(prior.request_messages[1]["content"])
            if (frozen["report_id"] != rid or frozen["session"] != packet["session"]
                    or frozen["macro"]["sha256"] != packet["macro"]["sha256"]
                    or frozen["research_cutoff"] > packet["research_cutoff"]):
                raise ValueError("existing session audit differs from verified sources")
            packet = frozen
        else:
            db.rollback()
            complete_packet(root, packet)
        audit = generate(db, packet, gateway)
        result = register(db, root, packet, audit)
        from apps.worker.session_pa import refresh_session_pa
        report = db.get(ReportItem, result["report_id"])
        result["price_action"] = refresh_session_pa(db, root, report, cutoff, initial=True)
        return result
