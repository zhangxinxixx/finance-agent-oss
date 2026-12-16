from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from apps.output.gold_session_research import verified_session_bundle
from apps.worker import gold_session_evidence as evidence
from apps.worker.pipelines import gold_session_research as job
from database.models.analysis import ensure_analysis_tables
from database.models.report import ReportBase, ReportItem

FRIDAY = date(2026, 12, 11)


def stamp(hhmm):
    return datetime.fromisoformat(f"2026-12-11T{hhmm}:00+08:00")


def test_dst_and_session_weekends():
    assert job.session_window(date(2026, 7, 1))[1].astimezone(job.BJT).hour == 21
    assert job.session_window(FRIDAY)[1].astimezone(job.BJT).hour == 22
    saturday = stamp("12:00") + timedelta(days=1)
    assert job.prepare(None, None, saturday) == ("outside_session", None)
    assert job.resolve_strategy_day(stamp("00:30") + timedelta(days=1)) == FRIDAY


def test_edition_key_uses_evidence_identity():
    sample = {"trade_date": "2026-12-10", "phase": "FINAL", "sources": {"PG62": {"sha256": "a"}, "PG64": {"sha256": "b"}}}
    assert job.edition_key(sample) == job.edition_key(dict(sample, available_at="later"))
    assert job.edition_key(sample) != job.edition_key(dict(sample, phase="PRELIMINARY"))
    assert job.edition_key(sample) != job.edition_key(dict(sample, sources={**sample["sources"], "PG64": {"sha256": "c"}}))


def test_registered_daily_routes_only_to_pa(monkeypatch, tmp_path):
    from apps.llm.gateway import LLMGateway
    from apps.worker import session_pa

    report = SimpleNamespace(report_id="existing")
    monkeypatch.setattr(job, "prepare", lambda *_a, **_kw: ("daily_registered", report))
    monkeypatch.setattr(LLMGateway, "for_report", Mock(side_effect=AssertionError))
    refresh = Mock(return_value={"status": "no_new_close"})
    monkeypatch.setattr(session_pa, "refresh_session_pa", refresh)
    db = Mock()
    assert job.run(db, tmp_path, dry_run=True)["status"] == "daily_registered"
    refresh.assert_not_called()
    assert job.run(db, tmp_path)["status"] == "no_new_close"
    assert refresh.call_args.args[2] is report


def test_official_archive_clocks_require_time_and_offset():
    bls = {"source_key": "bls_calendar", "ics": """BEGIN:VEVENT
DTSTART;TZID=US-Eastern:20261215T083000
SUMMARY:Producer Price Index
END:VEVENT
BEGIN:VEVENT
DTSTART:20261216
SUMMARY:Date only
END:VEVENT"""}
    [(title, t)] = list(evidence._archive_clocks(bls))
    assert title == "Producer Price Index" and job.bjt(t) == "2026-12-15T21:30:00+08:00"
    bea = {"source_key": "bea_calendar", "payload": {"info": "metadata", "Gross Domestic Product": {
        "release_dates": ["2026-07-30", "2026-07-30T08:30:00", "2026-07-30T12:30:00+00:00"]}}}
    assert [job.bjt(t) for _, t in evidence._archive_clocks(bea)] == ["2026-07-30T20:30:00+08:00"]


@pytest.mark.parametrize("time, expected", [("2026-12-11T15:16:00+08:00", True),
                                             ("2026-12-12T00:16:00+08:00", True),
                                             ("2026-12-10T23:16:00+08:00", False)])
def test_settlement_clock_survives_midnight(monkeypatch, tmp_path, time, expected):
    monkeypatch.setattr(evidence, "verified_open_interest", lambda *_: {"binding_id": "proof"})
    raw = dict(phase="FINAL", trade_date="2026-12-10", available_at=time, sources={})
    monkeypatch.setattr(evidence, "read_settlement_metrics", lambda *_: raw)
    assert bool(evidence.settlement_at(None, tmp_path, FRIDAY, stamp("02:00") + timedelta(days=1))) == expected


def test_no_model_when_no_fresh_15m(monkeypatch, tmp_path):
    monkeypatch.setattr(job, "settlement_at", lambda *_: {"phase": "PRELIMINARY", "trade_date": "2026-12-10",
                        "sources": {k: {"sha256": "proof"} for k in ("PG62", "PG64")}})
    monkeypatch.setattr(job, "spot", lambda *_: [{"close_at": stamp("18:15").isoformat()}])
    monkeypatch.setattr(job, "calendar", lambda *_: [])
    assert job.prepare(Mock(), tmp_path, stamp("22:00"), replay=True) == ("waiting_for_fresh_15m", None)


def test_registration_keeps_research_private_and_detects_file_changes(tmp_path, monkeypatch):
    from sqlalchemy.orm.attributes import set_committed_value

    from apps.output.session_pa import read_pa
    from apps.worker import session_pa

    def row(period, close):
        end = stamp(close)
        return dict(sha256=close, fact=period, open_at=(end - session_pa.PERIODS[period]).isoformat(),
                    close_at=end.isoformat(), retrieved_at=end.isoformat(), o=5, h=6, l=4, c=5)

    engine = create_engine("sqlite://")
    ReportBase.metadata.create_all(engine)
    ensure_analysis_tables(engine)
    run = str(uuid4())
    packet = dict(run_id=run, report_id=job.CALLER+":"+run, label="日内综合", trade_date=str(FRIDAY),
                  session={"edition": "a"}, research_cutoff=stamp("15:20").isoformat(), historical_replay=False,
                  macro={"sha256": "a", "report_id": "morning", "registered_at": stamp("10:20").isoformat(),
                         "analysis_cutoff": stamp("10:00").isoformat()}, previous=None, triggers=["first"],
                  settlement=dict(phase="PRELIMINARY", trade_date="2026-12-10", bulletin="238", sources={},
                                  available_at=stamp("15:16").isoformat()),
                  market_close=stamp("23:00").isoformat(), spot_source="Twelve Data XAU/USD", major_events=[],
                  spot={k: [row(k, t)] for k, t in (("4h", "12:00"), ("1h", "15:00"),
                                                     ("15m", "15:15"), ("5m", "15:15"))})
    text = "\n".join(line+"\n正文" for line in job.PROMPT.read_text().splitlines() if line.startswith("## "))
    audit = SimpleNamespace(model_resolved="gpt-6.3-astra", reasoning_effort_resolved="xhigh", id="audit",
                            response_text=text, created_at=stamp("15:27"))
    with Session(engine, expire_on_commit=False) as db:
        result = job.register(db, tmp_path, packet, audit)
        item = db.get(ReportItem, result["report_id"])
        assert item.report_metadata["publish_allowed"] is False and not item.report_metadata["execution_ready"]
        assert verified_session_bundle(item, item.artifacts, tmp_path)
        assert len(item.artifacts) == 2
        # SQLite drops offsets on read. Supply the aware registration time returned by PostgreSQL.
        set_committed_value(item, "created_at", audit.created_at)
        initial = session_pa.refresh_session_pa(db, tmp_path, item, stamp("15:20"), initial=True)
        assert initial["status"] == "updated"
        original = Path(result["path"]).read_text()
        updated = {**packet["spot"], "5m": [row("5m", "15:20")]}
        monkeypatch.setattr(session_pa, "spot", lambda db, now, key, start: updated[key])
        monkeypatch.setattr(session_pa, "calendar", lambda *_: [])
        receipt = session_pa.refresh_session_pa(db, tmp_path, item, stamp("15:23"))
        assert receipt["chart_at"] == stamp("15:20").isoformat()
        assert receipt["strategy_at"] == initial["strategy_at"]
        primary = next(a for a in item.artifacts if a.is_primary)
        latest, body = read_pa(tmp_path, item, primary, original)
        assert latest["previous_revision"] == initial["revision"] and receipt["revision"] != initial["revision"]
        assert Path(initial["markdown"]).read_text() != body
        assert Path(result["path"]).read_text() == original
        assert verified_session_bundle(item, item.artifacts, tmp_path)
        assert session_pa.refresh_session_pa(db, tmp_path, item, stamp("15:24"))["status"] == "no_new_close"
        Path(result["path"]).write_text("tampered")
        assert not verified_session_bundle(item, item.artifacts, tmp_path)
    audit.response_text = "## 核心判断\n不完整"
    with pytest.raises(ValueError, match="incomplete"):
        job.render(packet, audit)


def test_monday_after_christmas_uses_latest_open_session(monkeypatch, tmp_path):
    cutoff = datetime.fromisoformat("2026-12-28T14:20:00+08:00")
    raw = dict(phase="PRELIMINARY", trade_date="2026-12-24", available_at=cutoff.isoformat(), sources={})
    monkeypatch.setattr(evidence, "verified_open_interest", lambda *_: {"binding_id": "proof"})
    monkeypatch.setattr(evidence, "read_settlement_metrics", lambda *_: raw)
    assert evidence.settlement_at(None, tmp_path, cutoff.date(), cutoff)["trade_date"] == "2026-12-24"
    raw["trade_date"] = "2026-12-23"
    assert evidence.settlement_at(None, tmp_path, cutoff.date(), cutoff) is None


def test_one_daily_after_actual_cme_readiness_across_ny_and_midnight(monkeypatch, tmp_path):
    db = Mock()
    db.scalar.return_value = None
    current = dict(phase="PRELIMINARY", trade_date="2026-12-10", available_at=stamp("15:16").isoformat(),
                   sources={k: {"sha256": k} for k in ("PG62", "PG64")})
    monkeypatch.setattr(job, "settlement_at", lambda db, root, day, t:
                        current if t >= datetime.fromisoformat(current["available_at"]) else None)
    monkeypatch.setattr(job, "calendar", lambda *a: [])
    monkeypatch.setattr(job, "spot", lambda db, t, *_: [{"close_at": (t - timedelta(minutes=3)).isoformat()}])
    monkeypatch.setattr(job, "headlines", lambda *a: [])
    monkeypatch.setattr(job, "macro_evidence", lambda *a: {})
    monkeypatch.setattr(job, "morning", lambda *a: {"report_id": "verified-morning"})
    assert job.prepare(db, tmp_path, stamp("14:00"))[0] == "waiting_for_current_cme"
    first = job.prepare(db, tmp_path, stamp("15:18"))[1]
    assert first["triggers"] == ["first"]
    current.update(phase="FINAL")
    assert job.prepare(db, tmp_path, stamp("22:03"))[1]["report_id"] == first["report_id"]
    report = SimpleNamespace(report_id=first["report_id"])
    db.scalar.return_value = report
    monkeypatch.setattr(job, "settlement_at", Mock(side_effect=AssertionError))
    for t in [stamp("15:23"), stamp("21:48"), stamp("22:00"), stamp("00:18") + timedelta(days=1)]:
        assert job.prepare(db, tmp_path, t) == ("daily_registered", report)


def test_intraday_prompt_asks_for_price_action_instead_of_position_advice():
    prompt = job.PROMPT.read_text()
    assert "## 日内决策" not in prompt
    section = prompt.split("## 日内短线走势分析")[1].split("## 下一项验证")[0]
    assert all(term in section for term in ("收盘", "回测", "15分钟", "不写仓位", "反向走势"))


def test_session_reading_edition_is_bound_to_one_report_and_original(tmp_path):
    from hashlib import sha256
    from apps.output.gold_session_research import session_reader_markdown

    item = SimpleNamespace(run_id=str(uuid4()), report_id="session-a")
    text = "## 日内短线走势分析\n正文"
    digest = sha256(text.encode()).hexdigest()
    primary = SimpleNamespace(is_primary=True, artifact_type="analysis_md", report_id="session-a",
                              sha256="source-a", artifact_metadata={})
    def read():
        return session_reader_markdown(item, [primary], tmp_path)

    assert read() is None
    primary.artifact_metadata["reader_markdown"] = {"source_sha256": "source-a", "sha256": digest}
    path = tmp_path / "outputs" / "report_reader_editions" / item.run_id / f"{digest}.md"
    assert read() is None
    path.parent.mkdir(parents=True)
    path.write_text(text)
    assert read() == text
    primary.report_id = "session-b"
    assert read() is None
    primary.report_id = item.report_id
    primary.sha256 = "source-b"
    assert read() is None
    primary.sha256 = "source-a"
    path.write_text("changed")
    assert read() is None
