import json
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from apps.features.research.gold_period import build_period_evidence
from apps.llm.audit import canonical_sha256
from apps.llm.reader_style import with_reader_style
from apps.output.gold_session_research import verified_period_bundle, verified_session_bundle
from apps.worker import gold_period_evidence as evidence
from apps.worker.pipelines import gold_period_review as job
from database.models.analysis import LLMCallAudit, ensure_analysis_tables
from database.models.report import ReportBase, ReportItem
from database.models.task import TaskRun, TaskStatus, ensure_task_tables

DAY = date(2026, 12, 11)
AS_OF = datetime(2026, 12, 13, 3, tzinfo=UTC)


def packet_for(cadence, *, comparison=False):
    caller, run, rid = job.identity(DAY, cadence, comparison=comparison)
    row = dict(
        sha256="e" * 64,
        fact=8,
        o=10,
        h=11,
        l=8,
        c=9.25,
        open_at="2026-12-12T05:55:00+08:00",
        close_at="2026-12-12T06:00:00+08:00",
        retrieved_at="2026-12-12T17:22:00+08:00",
    )
    return dict(
        schema="gold_period_review.v2" if cadence == "weekly" else "gold_period_review.v1",
        **({"comparison_of": job.identity(DAY, cadence)[2]} if comparison else {}),
        cadence=cadence,
        research_cutoff=AS_OF.isoformat(),
        market_close=row["close_at"],
        trade_date=str(DAY),
        report_id=rid,
        run_id=str(run),
        report_type=caller,
        candles={"5m": [row]},
        observations={},
        price=build_period_evidence([row], DAY, cadence, AS_OF),
        historical_replay=False,
        sources=[],
        options=None,
        fedwatch=None,
        calendar=[],
    )


def body_for(cadence="daily"):
    return "\n\n".join(
        line + "\n\n收盘 9.25，等待下一次验证。"
        for line in job.prompt_for(packet_for(cadence)).read_text().splitlines()
        if line.startswith("## ")
    )


@pytest.fixture
def harness(monkeypatch):
    engine = create_engine("sqlite://")
    ReportBase.metadata.create_all(engine)
    ensure_task_tables(engine)
    ensure_analysis_tables(engine)
    with Session(engine, expire_on_commit=False) as db:
        model = "gpt-6.3-astra"
        gateway = Mock()
        gateway.config.get_provider.return_value = SimpleNamespace(
            default_model=model, default_reasoning_effort="xhigh"
        )

        def respond(*, messages, audit_context, max_retries, request_timeout):
            assert max_retries == 0
            assert json.loads(messages[1]["content"])["evidence_sha256"] == canonical_sha256(
                audit_context["input_payload"]
            )
            body = body_for(audit_context["input_payload"]["cadence"])
            call = LLMCallAudit(
                call_id=audit_context["run_id"],
                status="success",
                caller=audit_context["caller"],
                model_resolved=model,
                reasoning_effort_resolved="xhigh",
                request_messages=with_reader_style(messages),
                request_sha256=canonical_sha256(with_reader_style(messages)),
                response_text=body,
                response_sha256=sha256(body.encode()).hexdigest(),
                run_id=audit_context["run_id"],
                report_id=audit_context["report_id"],
                snapshot_id=audit_context["snapshot_id"],
                trade_date=DAY,
                created_at=AS_OF,
            )
            db.add(call)
            db.commit()
            return SimpleNamespace(audit_id=call.id)

        gateway.chat_sync.side_effect = respond
        monkeypatch.setattr(job.LLMGateway, "for_report", Mock(return_value=gateway))
        monkeypatch.setattr(job, "prepare", lambda *a, **kw: packet_for(kw["cadence"], comparison=kw["comparison"]))
        yield db, gateway


@pytest.mark.parametrize("cadence", ["daily", "weekly"])
def test_preflight_one_call_register_idempotently_and_detect_changes(harness, tmp_path, cadence):
    db, gateway = harness
    kw = dict(day=DAY, cadence=cadence)
    assert job.run(db, tmp_path, **kw)["status"] == "ready"
    assert not any(tmp_path.iterdir()) and db.scalar(select(TaskRun)) is None
    with pytest.raises(ValueError, match="settings"):
        job.run(db, tmp_path, action="draft", expected_model="different", **kw)
    gateway.chat_sync.assert_not_called()
    draft = job.run(db, tmp_path, action="draft", **kw)
    assert job.run(db, tmp_path, action="draft", **kw)["new_model_calls"] == 0
    assert db.get(ReportItem, draft["report_id"]) is None
    result = job.run(db, tmp_path, action="register", **kw)
    assert result["new_model_calls"] == 0 and result["status"] == "generated"
    item = db.get(ReportItem, result["report_id"])
    assert item.report_metadata["publish_allowed"] is False and item.report_metadata["execution_ready"] is False
    assert len(item.artifacts) == 2 and verified_period_bundle(item, item.artifacts, tmp_path)
    assert not verified_session_bundle(item, item.artifacts, tmp_path)
    assert db.scalar(select(TaskRun)).status == TaskStatus.success
    assert job.run(db, tmp_path, action="register", **kw)["status"] == "already_registered"
    assert gateway.chat_sync.call_count == 1
    primary = Path(result["path"])
    assert "9.25" in primary.read_text() and "17:22" in primary.read_text()
    primary.with_name("frozen_inputs.json").write_text("{}")
    assert not verified_period_bundle(item, item.artifacts, tmp_path)
    with pytest.raises(ValueError, match="stored edition"):
        job.run(db, tmp_path, action="draft", **kw)


def test_mismatched_edition_cannot_consume_other_model_output(harness, tmp_path):
    db, gateway = harness
    kw = dict(day=DAY, cadence="daily")
    draft = job.run(db, tmp_path, action="draft", **kw)
    edited = tmp_path / "edited.json"
    patch = dict(report_id="different", source_sha256=draft["source_sha256"], body=body_for())
    edited.write_text(json.dumps(patch))
    with pytest.raises(ValueError, match="editorial revision"):
        job.run(db, tmp_path, action="register", edited=edited, **kw)
    assert db.scalar(select(TaskRun)).status == TaskStatus.failed
    assert db.scalar(select(ReportItem)) is None
    edited.write_text(json.dumps({**patch, "report_id": draft["report_id"]}))
    result = job.run(db, tmp_path, action="register", edited=edited, **kw)
    assert result["new_model_calls"] == 0 and gateway.chat_sync.call_count == 1


def test_missing_and_failed_calls_are_not_retried_or_registered(harness, tmp_path):
    db, gateway = harness
    kw = dict(day=DAY, cadence="weekly")
    with pytest.raises(ValueError, match="missing matching draft"):
        job.run(db, tmp_path, action="register", **kw)
    gateway.chat_sync.side_effect = RuntimeError("connection lost")
    with pytest.raises(RuntimeError, match="connection lost"):
        job.run(db, tmp_path, action="draft", **kw)
    task = db.scalar(select(TaskRun))
    assert task.status == TaskStatus.failed and "connection lost" in task.error_summary
    assert job.run(db, tmp_path, action="draft", **kw)["new_model_calls"] == 0
    with pytest.raises(ValueError, match="missing original"):
        job.run(db, tmp_path, action="register", **kw)
    assert gateway.chat_sync.call_count == 1 and db.scalar(select(ReportItem)) is None


def test_early_bars_and_later_quotes_do_not_replace_a_missing_close(monkeypatch, tmp_path):
    row = packet_for("daily")["candles"]["5m"][0]
    row = {**row, "open_at": "2026-12-12T06:00:00+08:00", "close_at": "2026-12-12T06:05:00+08:00"}
    monkeypatch.setattr(evidence, "spot", lambda *a: [row])
    monkeypatch.setattr(evidence, "datetime", type("Clock", (datetime,), {"now": staticmethod(lambda *_: AS_OF)}))
    with pytest.raises(ValueError, match="missing verified"):
        evidence.prepare(None, tmp_path, day=DAY, cadence="daily", cutoff=AS_OF)
    with pytest.raises(ValueError, match="trading weekday"):
        job.identity(date(2026, 12, 10), "weekly")


@pytest.mark.parametrize("bad", ["暂不支持", "不能证明", "金十", "[无关](https://example.com/)", "wrong-close"])
def test_unreviewed_claims_and_unbound_references_are_rejected(bad):
    body = body_for().replace("9.25", "9.15") if bad == "wrong-close" else body_for() + bad
    with pytest.raises(ValueError):
        job.render(packet_for("daily"), SimpleNamespace(response_text=body))


def test_notes_reject_future_observations_and_unapproved_source(tmp_path):
    path = tmp_path / "inputs.json"
    note = dict(
        url="https://example.com",
        label="来源",
        period="2026 年 12 月",
        fact="事件日历",
        retrieved_at="2026-12-13T09:25:00+08:00",
        published_bjt=None,
    )
    path.write_text(json.dumps([note]))
    assert evidence.public_notes(path, AS_OF) == [note]
    for change in (
        {"url": "https://jin10.com"},
        {"published_bjt": "2026-12-13T15:30:00+08:00"},
        {"retrieved_at": "2026-12-13T15:30:00+08:00"},
        {"url": "file:///tmp/data"},
    ):
        path.write_text(json.dumps([{**note, **change}]))
        with pytest.raises(ValueError):
            evidence.public_notes(path, AS_OF)


def test_editorial_companion_is_bound_to_registry_and_original_bytes(tmp_path):
    from apps.output.gold_session_research import archive_reader_markdown

    item = SimpleNamespace(report_id="final_report:r1", snapshot_id="s1", run_id="r1")
    src = tmp_path / "outputs/official/final_report.md"
    src.parent.mkdir(parents=True)
    src.write_text("原版")
    primary = SimpleNamespace(
        is_primary=True,
        artifact_type="analysis_md",
        report_id=item.report_id,
        file_path=str(src),
        sha256=sha256(src.read_bytes()).hexdigest(),
    )
    directory = tmp_path / "outputs/report_reader_editions/r1"
    directory.mkdir(parents=True)
    body = "当时判断及依据"
    digest = sha256(body.encode()).hexdigest()
    pointer = directory / f"{primary.sha256}.json"
    data = dict(sha256=digest, source_sha256=primary.sha256, report_id=item.report_id, snapshot_id="s1")
    (directory / f"{digest}.md").write_text(body)
    assert archive_reader_markdown(item, [primary], tmp_path) is None
    pointer.write_text(json.dumps(data))
    assert archive_reader_markdown(item, [primary], tmp_path) == body
    pointer.write_text(json.dumps(dict(data, snapshot_id="another")))
    assert archive_reader_markdown(item, [primary], tmp_path) is None
    pointer.write_text(json.dumps(data))
    src.write_text("其他版次")
    assert archive_reader_markdown(item, [primary], tmp_path) is None
    src.write_text("原版")
    (directory / f"{digest}.md").write_text("稿件已改变")
    assert archive_reader_markdown(item, [primary], tmp_path) is None


def test_merged_morning_requires_the_matching_frozen_price_evidence(tmp_path):
    from apps.output.gold_session_research import archive_reader_markdown

    item = SimpleNamespace(report_id="gold_macro_daily:r1", snapshot_id="s1", run_id="r1")
    source = tmp_path / "outputs/official/final_report.md"
    source.parent.mkdir(parents=True)
    source.write_text("早报原稿")
    primary = SimpleNamespace(
        is_primary=True,
        artifact_type="analysis_md",
        report_id=item.report_id,
        file_path=str(source),
        sha256=sha256(source.read_bytes()).hexdigest(),
    )
    structured = SimpleNamespace(
        is_primary=False, artifact_type="structured_json", report_id=item.report_id, sha256="1" * 64
    )
    directory = tmp_path / "outputs/report_reader_editions/r1"
    directory.mkdir(parents=True)
    text = "隔夜收盘复盘与今晨变化"
    digest = sha256(text.encode()).hexdigest()
    (directory / f"{digest}.md").write_text(text)
    receipt = directory / f"{primary.sha256}.json"
    facts = directory / f"{digest}.morning-evidence.json"
    proof = dict(report_id=item.report_id, snapshot_id=item.snapshot_id, structured_sha256=structured.sha256)

    def save(data):
        raw = json.dumps(data).encode()
        receipt.write_text(
            json.dumps(
                dict(
                    source_sha256=primary.sha256,
                    report_id=item.report_id,
                    snapshot_id=item.snapshot_id,
                    sha256=digest,
                    evidence_sha256=sha256(raw).hexdigest(),
                )
            )
        )
        facts.write_bytes(raw)

    artifacts = [primary, structured]
    save(proof)
    assert archive_reader_markdown(item, artifacts, tmp_path) == text
    assert archive_reader_markdown(item, [primary], tmp_path) is None
    facts.write_bytes(b"{}")
    assert archive_reader_markdown(item, artifacts, tmp_path) is None
    facts.unlink()
    assert archive_reader_markdown(item, artifacts, tmp_path) is None
    for field in ("report_id", "snapshot_id", "structured_sha256"):
        save({**proof, field: "other"})
        assert archive_reader_markdown(item, artifacts, tmp_path) is None


def test_comparison_requires_existing_week_and_is_not_a_scheduled_edition(harness, tmp_path):
    db, gateway = harness
    kw = dict(day=DAY, cadence="weekly")
    with pytest.raises(ValueError, match="original verified"):
        job.run(db, tmp_path, action="draft", comparison=True, **kw)
    with pytest.raises(ValueError, match="only a weekly"):
        job.run(db, tmp_path, day=DAY, cadence="daily", action="draft", comparison=True)
    gateway.chat_sync.assert_not_called()
    job.run(db, tmp_path, action="draft", **kw)
    original = job.run(db, tmp_path, action="register", **kw)
    path = Path(original["path"])
    before = {f.name: f.read_bytes() for f in path.parent.iterdir() if f.is_file()}
    with pytest.raises(ValueError, match="separate"):
        job.run(db, tmp_path, action="scheduled", comparison=True, **kw)
    preview = job.run(db, tmp_path, action="preview", comparison=True, **kw)
    assert preview["report_id"] != original["report_id"] and gateway.chat_sync.call_count == 1
    draft = job.run(db, tmp_path, action="draft", comparison=True, **kw)
    trial = job.run(db, tmp_path, action="register", comparison=True, **kw)
    assert trial["report_id"] == draft["report_id"] == preview["report_id"]
    assert "对照稿" in Path(trial["path"]).read_text()
    item = db.get(ReportItem, trial["report_id"])
    assert item.report_metadata["comparison_of"] == original["report_id"]
    assert not item.report_metadata["publish_allowed"] and not item.report_metadata["execution_ready"]
    assert verified_period_bundle(item, item.artifacts, tmp_path)
    assert job.run(db, tmp_path, action="draft", comparison=True, **kw)["new_model_calls"] == 0
    assert job.run(db, tmp_path, action="draft", **kw)["report_id"] == original["report_id"]
    assert gateway.chat_sync.call_count == 2
    tasks = list(db.scalars(select(TaskRun)))
    assert sorted(t.task_type for t in tasks) == ["gold_macro_weekly", "gold_macro_weekly_comparison"]
    assert before == {f.name: f.read_bytes() for f in path.parent.iterdir() if f.is_file()}


def test_weekly_prompt_and_projection_keep_the_original_draft_replay():
    old = {**packet_for("weekly"), "schema": "gold_period_review.v1"}
    current = packet_for("weekly")
    daily = packet_for("daily")
    assert job.messages(old)[0] == job.messages(daily)[0]
    prompt = job.messages(current)[0]["content"]
    assert "美联储与美债拐点" in prompt and "周一验证" in prompt and "不凭空打分" in prompt
    assert "收盘复盘" not in prompt and "3,729" not in prompt
    assert "美联储与美债拐点" not in job.messages(daily)[0]["content"]
    assert job.render(old, SimpleNamespace(response_text=body_for(), created_at=AS_OF))[0].startswith("黄金宏观周报")
    with pytest.raises(ValueError, match="incomplete period"):
        job.render(current, SimpleNamespace(response_text=body_for(), created_at=AS_OF))
