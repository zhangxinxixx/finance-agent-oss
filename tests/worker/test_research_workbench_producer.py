"""Offline producer tests. Contract store doubles are not DB/HTTP acceptance."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import sys
from types import ModuleType, SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from apps.analysis.agents.schemas import AgentOutput, AgentBias, AgentStatus
from apps.worker.db_persistence import db_persist_agent_outputs, db_persist_analysis_snapshot
from apps.worker.research_workbench_persistence import (
    ResearchWorkbenchProducerError, db_persist_research_workbench, project_research_workbench,
)
from database.models.analysis import AnalysisBase, AgentOutput as OutputRow
from database.models.task import Base, TaskRun

NOW = datetime(2026, 11, 4, 6, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")
    monkeypatch.setattr("apps.analysis.agents.research_synthesis._call_gateway",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline: model disabled")))
    monkeypatch.setattr("apps.api.services.source_service.get_data_source_status_index", lambda: {})


def _output(snapshot_id, **kwargs):
    return AgentOutput(version="1.0", agent_name="coordinator_agent", module="coordinator",
        snapshot_id=snapshot_id, input_snapshot_ids={}, bias=AgentBias.NEUTRAL, confidence=0.0, status=AgentStatus.PARTIAL,
        summary="仅观察同窗响应", key_findings=[], risk_points=[], watchlist=["核对黄金响应"],
        invalid_conditions=[], source_refs=[{"source": "offline-test"}], created_at=NOW,
        **kwargs)


def _delivery(run_id="offline-run"):
    snapshot = {"snapshot_id": f"snapshot:{run_id}", "run_id": run_id, "asset": "XAUUSD",
        "trade_date": "2026-11-04", "snapshot_time": NOW.isoformat(), "source_refs": [],
        "daily_research": {"passport": [
            {"symbol": "REAL_10Y", "label": "实际利率", "value": 1.8, "unit": "%", "status": "fresh",
                "observation_date": "2026-11-03", "previous_date": "2026-11-02", "previous_value": 1.7,
                "source_refs": [{"source": "fred"}]},
            {"symbol": "GLD_SHARES", "value": 100, "unit": "shares", "status": "fresh", "source_refs": [{"source": "gld"}]},
            {"symbol": "DTWEXBGS", "value": 120, "unit": "index", "status": "fresh", "source_refs": [{"source": "fred"}]},
        ]},
        "gold_workflow": {"macro_causal": {"forward_reasoning": {
            "chains": [{"id": "policy_to_gold", "hypothesis": "逐环验证", "competing_explanation": "期限溢价",
                "falsification": "美元响应相反", "next_observation": "等待同窗黄金", "status": "partial"}],
            "observations": {"broad_dollar": {"value": 120, "status": "observed"}}}}}}
    selected = _output(snapshot["snapshot_id"])
    assessment = {"summary": "实际研究摘要", "drivers": ["实际利率渠道"], "counterevidence": ["黄金尚未响应"],
        "limitations": ["消费证据未保存"], "scenarios": [{"id": "up", "path": "若美元转弱"}]}
    markdown = "# 原报告\n\n原始正文，保留空白。\n"
    structured = {"title": "原报告"}
    source = {"selected_coordinator": {k: getattr(selected, k) for k in ("snapshot_id", "agent_name", "module", "version")},
        "research_assessment": assessment, "markdown": markdown, "produced_at": NOW.isoformat()}
    renderer = _output(snapshot["snapshot_id"], input_payload={"research_workbench_source": source, "structured_report": structured}).model_copy(
        update={"agent_name": "report_render_agent", "module": "report_render"})
    outputs = {"selected_coordinator": selected, "research_assessment": assessment,
        "markdown": markdown, "produced_at": NOW.isoformat(), "structured_report": structured,
        "agents": {selected.agent_name: selected, renderer.agent_name: renderer}}
    return snapshot, outputs


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    AnalysisBase.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _register(db, snapshot, outputs, tmp_path):
    db_persist_analysis_snapshot(db, snapshot, tmp_path / "snapshot.json")
    db_persist_agent_outputs(db, snapshot, outputs["agents"], snapshot["run_id"])


def _store_double(monkeypatch):
    """Only captures the integration call, without claiming immutable storage."""
    calls = []
    module = ModuleType("database.queries.research_workbench_results")
    def save(db, **kwargs):
        calls.append(deepcopy(kwargs))
        return SimpleNamespace(result_id="contract-double-result")
    module.save_research_workbench_result = save
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return calls


def test_projector_preserves_sources_without_inference():
    snapshot, outputs = _delivery()
    before = deepcopy(snapshot), deepcopy(outputs)
    payload = project_research_workbench(snapshot, outputs)
    assert (snapshot, outputs) == before
    assert payload["status"] == "partial" and payload["execution_allowed"] is False
    assert payload["reason_codes"] == ["research_identity_not_saved", "research_evidence_not_saved"]
    assert payload["fulltext"]["markdown"] == outputs["markdown"]
    assert payload["fulltext"]["content_hash"] == sha256(outputs["markdown"].encode()).hexdigest()
    assert len(payload["views"]) == 1  # conditional scenarios are not independent views
    current = payload["views"][0]
    assert current["label"] == "当前研究" and current["scenario_key"] is None and current["horizon_key"] is None
    assert current["research_identity"] is None and current["research_evidence"] is None
    assert current["factor_conclusion_ids"] == {}
    assert current["focus_factor_ids"] == ["real", "broad-dollar"]
    sections = current["sections"]
    assert sections["summary"]["title"] == "实际研究摘要"
    assert sections["counterevidence"] == ["黄金尚未响应"]
    assert sections["causal_chain"] == snapshot["gold_workflow"]["macro_causal"]["forward_reasoning"]["chains"]
    assert sections["reassessment_paths"] == outputs["research_assessment"]["scenarios"]
    assert sections["daily_comparison"][0]["previous_value"] == 1.7
    assert "usd" not in current["focus_factor_ids"] and "gld" not in current["focus_factor_ids"]


def test_explicit_saved_views_only_and_invalid_factor_rejected():
    snapshot, outputs = _delivery()
    outputs["selected_coordinator"].input_payload = {"research_workbench": {"views": [
        {"view_id": "weekly-saved", "label": "已存周视角", "horizon_key": "week",
            "sections": {"summary": {"title": "源声明的独立研究"}}}]}}
    payload = project_research_workbench(snapshot, outputs)
    assert [v["view_id"] for v in payload["views"]] == ["current", "weekly-saved"]
    outputs["selected_coordinator"].input_payload["research_workbench"]["factor_conclusion_ids"] = {"real": "fabricated"}
    with pytest.raises(ResearchWorkbenchProducerError, match="factor_conclusion_binding_invalid"):
        project_research_workbench(snapshot, outputs)


def test_quality_rejected_draft_not_revived():
    snapshot, outputs = _delivery()
    outputs["selected_coordinator"].input_payload = {"research_synthesis": {
        "quality_gate_version": "v1", "quality_eligible": False,
        "analysis": {"dominant_factor": "禁止复活的方向正文"}}}
    payload = project_research_workbench(snapshot, outputs)
    assert payload["views"][0]["sections"]["summary"]["title"] == "实际研究摘要"


def test_workbench_summary_keeps_each_adjudicated_counter():
    snapshot, outputs = _delivery()
    outputs["research_assessment"]["adjudication"] = {
        "counter_factor_ids": ["managed_money", "gld_creation_redemption"],
        "factors": [{"factor_id": "managed_money", "rationale": "净仓增加"},
                    {"factor_id": "gld_creation_redemption", "rationale": "份额增加"}],
    }
    sections = project_research_workbench(snapshot, outputs)["views"][0]["sections"]
    assert sections["summary"]["counterevidence"].splitlines() == [
        "managed_money · 净仓增加", "gld_creation_redemption · 份额增加",
    ]


@pytest.mark.parametrize("has_counters", [True, False])
def test_workbench_keeps_model_counterpoints_separate_from_adjudication(has_counters):
    from apps.analysis.agents.research_context import build_research_assessment
    from tests.analysis.test_research_adjudication import snapshot as evidence_snapshot

    snapshot, outputs = _delivery()
    evidence = evidence_snapshot(trend="bullish" if has_counters else "bearish")
    snapshot.update({**evidence, "snapshot_id": snapshot["snapshot_id"]})
    outputs["research_assessment"] = build_research_assessment(snapshot)
    outputs["selected_coordinator"].input_payload = {"research_synthesis": {
        "quality_gate_version": "v1", "quality_eligible": True,
        "analysis": {"counter_evidence": ["独立模型认为美元回落需要复核。"]},
    }}
    sections = project_research_workbench(snapshot, outputs)["views"][0]["sections"]
    model_row = sections["competing_explanations"][-1]
    assert model_row["counterevidence"] == "独立模型认为美元回落需要复核。"
    assert model_row["label"] == "模型反证" and model_row["status"] == "独立研判"
    if has_counters:
        assert len(sections["counterevidence"]) == 1
        counter = sections["counterevidence"][0]
        assert counter.startswith("spot_confirmation · ")
        assert "XAUUSD_DAILY" in counter
        assert "独立模型" not in counter
        assert sections["summary"]["counterevidence"] == counter
        assert [ref["source"] for ref in sections["source_references"]] == ["XAUUSD_DAILY"]
    else:
        assert sections["counterevidence"] == []
        assert sections["summary"]["counterevidence"] is None
        assert sections["source_references"] == []


@pytest.mark.parametrize("key,reason", [("selected_coordinator", "selected_coordinator_missing"),
    ("research_assessment", "research_assessment_missing"), ("markdown", "report_markdown_missing")])
def test_empty_sources_are_rejected(key, reason):
    snapshot, outputs = _delivery()
    outputs.pop(key)
    with pytest.raises(ResearchWorkbenchProducerError, match=reason):
        project_research_workbench(snapshot, outputs)


def test_diagnostic_is_blocked_and_never_calls_store(monkeypatch):
    calls = _store_double(monkeypatch)
    snapshot, _ = _delivery()
    outputs = {"diagnostic_result": {"status": "blocked"}, "diagnostic_reason_codes": ["spot_missing"]}
    payload = project_research_workbench(snapshot, outputs)
    assert payload["status"] == "blocked" and payload["fulltext"] is None
    assert db_persist_research_workbench(None, snapshot, outputs) == {
        "status": "blocked", "result_id": None, "reason_codes": ["spot_missing"]}
    assert not calls


def test_sink_binds_registered_sources_and_exact_retry_arguments(db, tmp_path, monkeypatch):
    calls = _store_double(monkeypatch)
    snapshot, outputs = _delivery()
    _register(db, snapshot, outputs, tmp_path)
    first = db_persist_research_workbench(db, snapshot, outputs)
    second = db_persist_research_workbench(db, snapshot, deepcopy(outputs))
    assert first == second
    assert calls[0] == calls[1]  # store still owns actual frozen conflict enforcement
    assert calls[0]["produced_at"] == NOW
    rows = {r.id: r for r in db.scalars(select(OutputRow))}
    for binding in calls[0]["source_bindings"]:
        row = rows[binding["agent_output_id"]]
        assert binding["module"] == row.module and binding["payload_sha256"] == row.payload_sha256
    assert calls[0]["payload"]["fulltext"]["markdown"] == outputs["markdown"]


@pytest.mark.parametrize("mutation,reason", [
    ("missing", "selected_coordinator_not_registered"),
    ("hash", "selected_coordinator_content_mismatch"),
    ("payload", "selected_coordinator_content_mismatch"),
    ("wrong_run", "selected_coordinator_not_registered"),
    ("renderer", "renderer_source_mismatch"),
    ("snapshot", "snapshot_content_mismatch"),
])
def test_sink_rejects_wrong_or_unregistered_sources(db, tmp_path, monkeypatch, mutation, reason):
    calls = _store_double(monkeypatch)
    snapshot, outputs = _delivery()
    _register(db, snapshot, outputs, tmp_path)
    row = db.scalar(select(OutputRow).where(OutputRow.module == "coordinator"))
    if mutation == "missing":
        db.delete(row)
    elif mutation == "hash":
        row.payload_sha256 = "0" * 64
    elif mutation == "payload":
        row.payload = {**row.payload, "summary": "wrong-source"}
    elif mutation == "wrong_run":
        row.run_id = "other-run"
    elif mutation == "renderer":
        outputs["markdown"] = "另一次writer的正文"
    elif mutation == "snapshot":
        snapshot["source_refs"] = [{"source": "substituted"}]
    db.flush()
    with pytest.raises(ResearchWorkbenchProducerError, match=reason):
        db_persist_research_workbench(db, snapshot, outputs)
    assert not calls


def test_missing_store_is_explicit(db, tmp_path, monkeypatch):
    snapshot, outputs = _delivery()
    _register(db, snapshot, outputs, tmp_path)
    monkeypatch.setitem(sys.modules, "database.queries.research_workbench_results", None)
    with pytest.raises(ResearchWorkbenchProducerError, match="research_workbench_store_unavailable"):
        db_persist_research_workbench(db, snapshot, outputs)


@pytest.mark.parametrize("changed_role", ["coordinator_agent", "report_render_agent"])
def test_frozen_retry_does_not_mutate_registered_sources(db, tmp_path, changed_role):
    snapshot, outputs = _delivery()
    _register(db, snapshot, outputs, tmp_path)
    before = {row.id: deepcopy(row.payload) for row in db.scalars(select(OutputRow))}
    # Exact re-registration is supported; changes must use a new run.
    db_persist_agent_outputs(db, snapshot, outputs["agents"], snapshot["run_id"])
    changed = deepcopy(outputs["agents"])
    changed[changed_role] = changed[changed_role].model_copy(update={"summary": "same run changed"})
    with pytest.raises(ValueError, match="research_workbench_source_retry_conflict"):
        db_persist_agent_outputs(db, snapshot, changed, snapshot["run_id"])
    assert {row.id: row.payload for row in db.scalars(select(OutputRow))} == before


def test_real_pipeline_passes_observation_projection_and_original_writer_text(db, tmp_path, monkeypatch):
    from apps.worker import composite_analysis_pipeline as pipeline
    from apps.analysis.agents.quality_gate_evaluator import QualityGateAction, QualityGateDecision
    from tests.worker.test_premarket_composite_output_integration import _make_rich_snapshot
    decision = QualityGateDecision(action=QualityGateAction.FALLBACK, review_status="needs_review",
        publish_allowed=False, fallback_recommended=True, findings=[], fallback_actions=["fallback_reanalyze"],
        source_ref_count=1, evidence_item_count=1, max_confidence=0.5)
    monkeypatch.setattr(pipeline, "evaluate_quality_gate", lambda **kw: decision)
    monkeypatch.setattr("apps.analysis.agents.fallback_executor.evaluate_quality_gate", lambda **kw: decision)
    captured = {}
    original_writer = pipeline.write_final_report
    def writer(**kwargs):
        captured.update(kwargs)
        return original_writer(**kwargs)
    monkeypatch.setattr(pipeline, "write_final_report", writer)
    _, outputs = pipeline.run_composite_analysis_pipeline(storage_root=tmp_path,
        snapshot=_make_rich_snapshot(), run_id="run-composite-rich", created_at=NOW)
    selected = outputs["selected_coordinator"]
    assert selected is outputs["agents"]["report_observation_projection"]
    assert selected is not outputs["agents"]["coordinator_agent"]
    assert outputs["markdown"] == captured["markdown"]
    source = outputs["agents"]["report_render_agent"].input_payload["research_workbench_source"]
    assert source["research_assessment"] == outputs["research_assessment"]
    assert source["selected_coordinator"]["module"] == selected.module
    assert source["markdown"] == captured["markdown"]
    assert project_research_workbench(outputs["analysis_snapshot"], outputs)["fulltext"]["markdown"] == captured["markdown"]
    calls = _store_double(monkeypatch)
    _register(db, outputs["analysis_snapshot"], outputs, tmp_path)
    db_persist_research_workbench(db, outputs["analysis_snapshot"], outputs)
    binding = calls[0]["source_bindings"][0]
    assert binding["module"] == "report_observation_projection"
    row = db.get(OutputRow, binding["agent_output_id"])
    assert row.agent_name == selected.agent_name


@pytest.mark.parametrize("publish_allowed,fail_sink", [(False, False), (True, False), (False, True), (True, True)])
def test_runner_calls_sink_after_registered_agents_independent_of_publication(db, tmp_path, monkeypatch, publish_allowed, fail_sink):
    from apps.worker import runner
    task = TaskRun(name="premarket")
    db.add(task)
    db.commit()
    snapshot, outputs = _delivery(str(task.id))
    outputs.update(agent_loop_decision=SimpleNamespace(publish_allowed=publish_allowed), strategy_card=None)
    monkeypatch.setattr(runner, "_persist_analysis_snapshot", lambda *a, **kw: (tmp_path / "snapshot.json", snapshot))
    monkeypatch.setattr(runner, "_run_composite_analysis_pipeline", lambda **kw: ({}, outputs))
    monkeypatch.setattr(runner, "_load_pre_analysis_gate", lambda **kw: {"decision": "allow"})
    monkeypatch.setattr(runner, "_load_premarket_source_status_index", lambda: {})
    monkeypatch.setattr(runner, "prepare_gold_policy_runtime_inputs", lambda **kw: None)
    for name in ("_register_run_support_artifacts", "_register_composite_output_artifacts", "_register_composite_report_registry_entries"):
        monkeypatch.setattr(runner, name, lambda *a, **kw: None)
    calls = []
    def sink(db, passed_snapshot, passed_outputs):
        assert db.scalar(select(OutputRow).where(OutputRow.module == "coordinator")) is not None
        assert passed_snapshot is snapshot and passed_outputs is outputs
        calls.append("workbench")
        if fail_sink:
            db.add(TaskRun(name="failed-workbench-write"))
            db.flush()
            raise ResearchWorkbenchProducerError("research_workbench_store_unavailable")
        return {"status": "partial", "result_id": "captured", "reason_codes": ["research_evidence_not_saved"]}
    monkeypatch.setattr(runner, "_db_persist_research_workbench", sink)
    monkeypatch.setattr(runner, "_db_persist_final_result", lambda *a, **kw: calls.append("final"))
    captured = {}
    def summaries(root, run_id, cme, macro, news):
        captured.update(macro)
        return tmp_path / "step_summaries.json"
    monkeypatch.setattr(runner, "_persist_step_summaries", summaries)
    runner.run_premarket(db, task.id, storage_root=tmp_path)
    assert calls == (["workbench", "final"] if publish_allowed else ["workbench"])
    summary = captured["db_persist_research_workbench"]
    assert summary["status"] == ("failed" if fail_sink else "partial")
    assert summary["reason_codes"] == (["research_workbench_store_unavailable"] if fail_sink else ["research_evidence_not_saved"])
    assert db.scalar(select(TaskRun).where(TaskRun.name == "failed-workbench-write")) is None


def test_conflicting_aliases_are_rejected_before_any_source_upsert(db, tmp_path):
    snapshot, outputs = _delivery()
    _register(db, snapshot, outputs, tmp_path)
    before = {row.id: deepcopy(row.payload) for row in db.scalars(select(OutputRow))}
    aliases = dict(outputs['agents'])
    first = next(iter(aliases.values()))
    aliases['conflicting-alias'] = first.model_copy(update={'summary': 'must not overwrite frozen source'})
    with pytest.raises(ValueError, match='research_workbench_duplicate_source_identity'):
        db_persist_agent_outputs(db, snapshot, aliases, snapshot['run_id'])
    assert {row.id: row.payload for row in db.scalars(select(OutputRow))} == before
    aliases['conflicting-alias'] = first
    db_persist_agent_outputs(db, snapshot, aliases, snapshot['run_id'])
    assert {row.id: row.payload for row in db.scalars(select(OutputRow))} == before
