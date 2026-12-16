from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from apps.llm.cli_runner import CLISessionConfig, CLISessionGateway
from apps.worker.pipelines.gold_macro_daily import generate_gold_macro_daily, prepare_gold_macro_daily
from database.models.analysis import LLMCallAudit, ensure_analysis_tables
from tests.analysis.test_gold_detailed_report import response as daily_response_template
from tests.analysis.test_input_validation import valid_snapshot


def _setup_audit_db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ensure_analysis_tables(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr("database.models.engine.SessionLocal", factory)
    monkeypatch.setenv("FINANCE_AGENT_ENABLE_LLM_AUDIT_IN_TESTS", "1")
    return engine, factory


def test_cli_session_config_rejects_invalid_backend_and_fallbacks() -> None:
    with pytest.raises(ValueError, match="unsupported CLI backend"):
        CLISessionConfig(backend="claude")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="never permits fallback"):
        CLISessionConfig(backend="codex", fallback_providers=("gemini",))


@pytest.mark.parametrize("backend", ["codex", "gemini", "agy"])
def test_cli_gateway_builds_readonly_commands_parses_jsonl_and_audits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    engine, factory = _setup_audit_db(monkeypatch)
    seen_calls: list[dict] = []

    def fake_runner(cmd, **kwargs):
        seen_calls.append({"cmd": cmd, **kwargs})
        bundle_dir = Path(kwargs["cwd"])
        assert (bundle_dir / "INDEX.md").is_file()
        assert (bundle_dir / "manifest.json").is_file()
        payload_out = {"status": "ok", "checks": [{"id": 0, "passed": True, "reason": "ok"}]}
        if backend == "codex":
            jsonl = "\n".join([
                json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "cat 00_meta_and_catalog.json"}}),
                json.dumps({"type": "turn.completed", "usage": {"input_tokens": 120, "output_tokens": 35}}),
            ])
            out_idx = cmd.index("-o") + 1
            Path(cmd[out_idx]).write_text(f"```json\n{json.dumps(payload_out)}\n```", encoding="utf-8")
        else:
            jsonl = "\n".join([
                json.dumps({"type": "message", "role": "assistant", "delta": False, "content": json.dumps(payload_out)}),
                json.dumps({"type": "result", "response": f"```json\n{json.dumps(payload_out)}\n```", "usage": {"prompt_tokens": 90, "completion_tokens": 25}, "path": "01_passport_and_rates.json"}),
            ])
        return SimpleNamespace(returncode=0, stdout=jsonl, stderr="")

    gateway = CLISessionGateway(
        CLISessionConfig(backend=backend, model="test-model", reasoning_effort="high", bundle_root=tmp_path / "sessions"),
        subprocess_runner=fake_runner,
    )
    resp = gateway.chat_sync(
        [{"role": "system", "content": "system prompt"}, {"role": "user", "content": json.dumps({"big": "x" * 2500})}],
        json_mode=True,
        audit_context={"caller": "test.cli", "input_payload": {"snapshot_id": "s1", "trade_date": "2026-12-02"}},
    )
    assert resp.provider == f"cli:{backend}"
    assert resp.model == "test-model"
    assert json.loads(resp.content)["status"] == "ok"
    from apps.llm.reader_style import READER_STYLE
    assert "system prompt\n\n" + READER_STYLE in seen_calls[0]["input"]
    cmd = seen_calls[0]["cmd"]
    if backend == "codex":
        assert "exec" in cmd and "-s" in cmd and "read-only" in cmd and "--ephemeral" in cmd
    else:
        assert "--mode" in cmd and "plan" in cmd and "--sandbox" in cmd

    with factory() as db:
        audit = db.get(LLMCallAudit, resp.audit_id)
        assert audit is not None
        ctx = audit.context or {}
        assert ctx["execution_mode"] == "cli_session"
        assert "input_payload" not in ctx
        assert ctx["bundle_sha256"]
        assert audit.usage["total_tokens"] == (155 if backend == "codex" else 115)
    engine.dispose()


def test_cli_gateway_detects_tamper_timeout_and_nonzero_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine, factory = _setup_audit_db(monkeypatch)

    def tamper_runner(cmd, **kwargs):
        (Path(kwargs["cwd"]) / "injected.txt").write_text("tamper", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    gw = CLISessionGateway(CLISessionConfig(backend="codex", bundle_root=tmp_path / "s1"), subprocess_runner=tamper_runner)
    with pytest.raises(ValueError, match="evidence_bundle_integrity_failed"):
        gw.chat_sync([{"role": "user", "content": "hi"}], audit_context={"input_payload": {"snapshot_id": "s1"}})

    def timeout_runner(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, timeout=5, output=b'{"type":"message","path":"00_meta_and_catalog.json"}\n')

    gw_to = CLISessionGateway(CLISessionConfig(backend="gemini", bundle_root=tmp_path / "s2"), subprocess_runner=timeout_runner)
    with pytest.raises(TimeoutError, match="timed out"):
        gw_to.chat_sync([{"role": "user", "content": "hi"}], audit_context={"caller": "test.timeout"})

    def err_runner(cmd, **kwargs):
        return SimpleNamespace(returncode=2, stdout="", stderr="fatal error")

    gw_err = CLISessionGateway(CLISessionConfig(backend="agy", bundle_root=tmp_path / "s3"), subprocess_runner=err_runner)
    with pytest.raises(RuntimeError, match="exit code 2"):
        gw_err.chat_sync([{"role": "user", "content": "hi"}], audit_context={"caller": "test.err"})

    with factory() as db:
        rows = db.query(LLMCallAudit).all()
        statuses = {r.caller: r.status for r in rows}
        assert statuses["test.timeout"] == "unknown"
        assert statuses["test.err"] == "failed"
    engine.dispose()


def test_cli_gateway_end_to_end_gold_macro_daily_and_options_llm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine, _ = _setup_audit_db(monkeypatch)
    source_root = tmp_path / "source"
    source_root.mkdir()
    snap = valid_snapshot(source_root)
    snap["gold_workflow"].update(reader_report_version="gold_reader.v4", reader_presentation="gold_reader.research.v1")
    prepared = prepare_gold_macro_daily(snap, source_root=source_root)
    assert prepared["status"] == "prepared"

    observed_bundles: list[tuple[str, list[str]]] = []

    def e2e_runner(cmd, **kwargs):
        bundle_dir = Path(kwargs["cwd"])
        files = sorted(p.relative_to(bundle_dir).as_posix() for p in bundle_dir.rglob("*") if p.is_file())
        manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        bundle_kind = manifest.get("bundle_kind", "")
        observed_bundles.append((bundle_kind, files))
        if bundle_kind == "macro_causal_review":
            q_doc = json.loads((bundle_dir / "00_questions.json").read_text(encoding="utf-8"))
            answer = {"checks": [{"id": i, "passed": True, "reason": "CLI verified"} for i in range(len(q_doc))]}
        else:
            answer = daily_response_template()
            answer["reader_narrative"] = "## 一句话结论\n\nCLI 只读会话验证正文。\n\n## 市场数据表\n\n已核对。\n"
        out_idx = cmd.index("-o") + 1
        Path(cmd[out_idx]).write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 40}}), stderr="")

    cli_gw = CLISessionGateway(
        CLISessionConfig(backend="codex", model="cli-synth", bundle_root=tmp_path / "cli_sessions"),
        subprocess_runner=e2e_runner,
    )
    delivered = generate_gold_macro_daily(
        deepcopy(prepared),
        source_root=source_root,
        storage_root=tmp_path / "storage",
        gateway=cli_gw,
    )
    assert delivered["status"] == "generated"
    assert [k for k, _ in observed_bundles] == ["research_synthesis", "macro_causal_review"]
    assert "00_meta_and_catalog.json" in observed_bundles[0][1]
    assert "00_questions.json" in observed_bundles[1][1]

    # Verify invoke_options_llm uses cme_options_main packet_bundle rather than generic input_payload.
    from apps.analysis.options.llm_conclusion import invoke_options_llm
    from apps.analysis.options.main_report import PROMPT

    observed_bundles.clear()
    headings = [line for line in PROMPT.read_text(encoding="utf-8").splitlines() if line.startswith("## ")]
    cme_md = "\n\n".join(f"{h}\n内容 {i}" for i, h in enumerate(headings))

    def cme_runner(cmd, **kwargs):
        bundle_dir = Path(kwargs["cwd"])
        files = sorted(p.relative_to(bundle_dir).as_posix() for p in bundle_dir.rglob("*") if p.is_file())
        manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        observed_bundles.append((manifest.get("bundle_kind", ""), files))
        out_idx = cmd.index("-o") + 1
        Path(cmd[out_idx]).write_text(cme_md, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"type": "turn.completed", "usage": {"input_tokens": 30, "output_tokens": 20}}), stderr="")

    cme_cli = CLISessionGateway(
        CLISessionConfig(backend="codex", bundle_root=tmp_path / "cme_cli"),
        subprocess_runner=cme_runner,
    )
    cme_res = invoke_options_llm(
        {
            "trade_date": "2026-12-01",
            "snapshot_id": "cme-1",
            "cme_main_analysis": {
                "trade_date": "2026-12-01",
                "bulletin": "86",
                "stage": "PRELIMINARY",
                "contracts": {"AUG26": {"F": 3350.0, "expiry": "2026-07-28"}},
                "validation": [],
                "summary": [],
                "skew": {},
                "walls": [],
                "active_flow": [],
            },
        },
        gateway=cme_cli,
    )
    assert cme_res["provider"] == "cli:codex"
    assert observed_bundles[0][0] == "cme_options_main"
    assert "00_audit_and_contracts.json" in observed_bundles[0][1]
    engine.dispose()


def test_cli_bundle_mode_unblocks_over_200k_snapshot_and_preserves_revision_feedback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime, timedelta
    from hashlib import sha256

    engine, _ = _setup_audit_db(monkeypatch)
    source_root = tmp_path / "source"
    source_root.mkdir()
    snap = valid_snapshot(source_root)
    snap["gold_workflow"].update(reader_report_version="gold_reader.v4", reader_presentation="gold_reader.research.v1")
    snap["mainstream_news"] = {
        "status": "available",
        "data": {
            "documents": [
                {
                    "document_id": f"macro-doc-{i}",
                    "title": f"Fed policy real rate and Treasury auction report {i}",
                    "publisher": "Reuters",
                    "evidence_scope": "publisher_body",
                    "eligible_current_news": True,
                    "published_at": snap["snapshot_time"],
                    "text_blocks": [
                        f"Article {i} lead: Federal Reserve officials noted real Treasury yields DFII10 shifted ({i}). "
                        + (f"factor_{i}_{j} " * 120)
                        for j in range(4)
                    ],
                }
                for i in range(60)
            ]
        },
    }

    cutoff_dt = datetime.fromisoformat(snap["snapshot_time"].replace("Z", "+00:00"))
    prior_cut = (cutoff_dt - timedelta(days=1)).isoformat()
    contexts: dict[str, dict] = {}
    for cadence, body_char in (("daily", "日"), ("weekly", "周")):
        rel_path = Path("priors") / f"{cadence}.md"
        full_path = source_root / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        body_text = f"# {cadence}\n" + (body_char * 31000)
        raw_bytes = body_text.encode("utf-8")
        full_path.write_bytes(raw_bytes)
        contexts[cadence] = {
            "status": "verified",
            "asset": "XAUUSD",
            "cadence": cadence,
            "report_id": f"rep-{cadence}",
            "run_id": f"run-{cadence}",
            "snapshot_id": f"snap-{cadence}",
            "trade_date": (cutoff_dt - timedelta(days=1)).date().isoformat(),
            "actual_cutoff": prior_cut,
            "generated_at": prior_cut,
            "available_at": prior_cut,
            "availability_basis": "report_and_artifact_registry_revision",
            "family": "final_report_markdown",
            "report_type": "final_report",
            "body": body_text,
            "body_utf8_bytes": len(raw_bytes),
            "verified_body_sha256": sha256(raw_bytes).hexdigest(),
            "artifact_ref": rel_path.as_posix(),
            "source_refs": [{"source": "fixture"}],
            "model_input_status": "included_full_body",
            "data_category": "historical_opinion",
            "formal_state_authority": False,
            "accepted_authority": False,
        }
    snap["prior_report_contexts"] = {
        "schema_version": "gold_report_context.v1",
        "asset": "XAUUSD",
        "current_snapshot_id": snap["snapshot_id"],
        "cutoff": snap["snapshot_time"],
        "status": "verified",
        "contexts": contexts,
    }
    snap["gold_workflow"].update({"macro_causal": {"oversize_marker": "X" * 25000}})

    api_blocked = prepare_gold_macro_daily(snap, source_root=source_root, bundle_mode=False)
    assert api_blocked["status"] == "blocked"
    assert api_blocked["reason"] == "research_input_budget_exceeded"

    prepared = prepare_gold_macro_daily(snap, source_root=source_root, bundle_mode=True)
    assert prepared["status"] == "prepared"
    assert prepared["model_input"]["input_contract"]["size_limit_chars"] == 1_000_000

    seen_prompts: list[tuple[str, str]] = []
    call_count = {"gen": 0, "rev": 0}

    def rev_runner(cmd, **kwargs):
        bundle_dir = Path(kwargs["cwd"])
        manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        bundle_kind = manifest.get("bundle_kind", "")
        seen_prompts.append((bundle_kind, kwargs["input"]))
        if bundle_kind == "macro_causal_review":
            call_count["rev"] += 1
            q_doc = json.loads((bundle_dir / "00_questions.json").read_text(encoding="utf-8"))
            if call_count["rev"] == 1:
                answer = {"checks": [{"id": i, "passed": i != 0, "reason": "need clarification"} for i in range(len(q_doc))]}
            else:
                answer = {"checks": [{"id": i, "passed": True, "reason": "CLI revision verified"} for i in range(len(q_doc))]}
        else:
            assert (bundle_dir / "01_clean_research_brief.md").is_file()
            call_count["gen"] += 1
            answer = daily_response_template()
            answer["macro_answers"] = {k: "基于证据。" for k in ("growth", "inflation", "reaction", "policy", "treasury", "oil", "response", "residual")}
            answer["macro_narrative"] = {k: "当前证据有限。" for k in ("growth", "inflation", "labor", "fed", "treasury", "term_premium", "fiscal", "dollar", "liquidity", "credit", "oil")}
            answer["dominant_shocks"] = {"primary": "实际利率观察", "secondary": "美元波动", "counter": "缺失待补"}
            answer["reader_narrative"] = "## 一句话结论\n\n" + ("超20万输入与大篇幅输出验证正文。" * 1800)
        out_idx = cmd.index("-o") + 1
        Path(cmd[out_idx]).write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"type": "turn.completed", "usage": {"input_tokens": 80, "output_tokens": 50}}), stderr="")

    cli_gw = CLISessionGateway(
        CLISessionConfig(backend="codex", model="cli-synth", bundle_root=tmp_path / "cli_big"),
        subprocess_runner=rev_runner,
    )
    delivered = generate_gold_macro_daily(
        deepcopy(prepared),
        source_root=source_root,
        storage_root=tmp_path / "storage",
        gateway=cli_gw,
        allow_repairs=True,
        allow_review_revision=True,
    )
    assert delivered["status"] == "generated"
    assert call_count == {"gen": 2, "rev": 2}
    # Second generation call (revision turn) compacted raw JSON but preserved revision feedback.
    rev_gen_prompt = [p for k, p in seen_prompts if k == "research_synthesis"][1]
    assert "请针对以下审阅意见修订整份JSON" in rev_gen_prompt
    assert "X" * 1000 not in rev_gen_prompt
    engine.dispose()
