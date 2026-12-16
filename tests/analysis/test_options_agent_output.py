from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from apps.analysis.options.agent_output import (
    bind_options_snapshot_lineage,
    build_options_agent_output_payload,
    persist_options_agent_output,
)
from apps.analysis.options.report import render_options_report_markdown
from apps.analysis.options.snapshot import build_options_snapshot, snapshot_to_dict
from database.models.analysis import AgentOutput, ensure_analysis_tables


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "options"
SAMPLE_ROWS_PATH = FIXTURES / "sample_option_rows.json"


def _session():
    engine = create_engine("sqlite:///:memory:", echo=False)
    ensure_analysis_tables(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _snapshot_dict():
    rows = json.loads(SAMPLE_ROWS_PATH.read_text(encoding="utf-8"))
    result = build_options_snapshot(
        rows,
        trade_date="2026-05-06",
        product="OG",
        p0=4200,
        data_source_status="FINAL",
        data_source_url="https://www.cmegroup.com/daily_bulletin/current/Section64_Metals_Option_Products.pdf",
        input_snapshot_ids={"raw_file_sha256": "abc123def456ghi789"},
    )
    return snapshot_to_dict(result), render_options_report_markdown(result)


def test_build_options_agent_output_payload_binds_prompt_artifacts_and_claims(tmp_path):
    snapshot, report_markdown = _snapshot_dict()
    (tmp_path / "options_analysis.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    (tmp_path / "options_analysis.md").write_text(report_markdown, encoding="utf-8")
    (tmp_path / "options_visual_report.json").write_text("{}", encoding="utf-8")
    (tmp_path / "options_visual_report.html").write_text("<html></html>", encoding="utf-8")
    enhanced_markdown = "# CME 黄金期权结构分析报告 — 2026-05-06\n\n## 一句话结论\n4200 上方仍是方向分水岭，结构更接近防守型再平衡。\n"
    (tmp_path / "options_analysis_agent_report.md").write_text(enhanced_markdown, encoding="utf-8")

    payload = build_options_agent_output_payload(
        snapshot,
        artifact_dir=tmp_path,
        run_id="options-sample",
        llm_markdown=enhanced_markdown,
    )

    assert payload["snapshot_id"] == "options:2026-05-06:options-sample"
    assert payload["agent_name"] == "cme_options_agent"
    assert payload["module"] == "options"
    assert payload["run_id"] == "options-sample"
    assert payload["payload"]["prompt_version"] == "cme_options_agent_v1"
    assert payload["payload"]["prompt_messages"][0]["role"] == "system"
    assert "WallScore 表必须包含 dominant_side" in payload["payload"]["prompt_messages"][1]["content"]
    assert payload["payload"]["input_payload"]["options_snapshot"]["trade_date"] == "2026-05-06"
    assert payload["payload"]["llm_raw_output"] == enhanced_markdown.strip()
    assert payload["summary"] == "4200 上方仍是方向分水岭，结构更接近防守型再平衡。"
    assert payload["payload"]["deterministic_output"]["summary"] != "CME 期权只读视图 neutral（输入不完整/临时）；确信度 0.16。"
    # The fixture has no verified crossing. The agent must preserve that gap.
    assert snapshot["gex"]["netgex_aggregate"]["gamma_zero"]["price"] is None
    deterministic = payload["payload"]["deterministic_output"]
    assert any("Gamma zero price/level is missing" in item for item in deterministic["invalid_conditions"])
    assert not any(item["claim_id"].endswith(":gamma_zero") for item in payload["payload"]["claims"])
    assert payload["payload"]["artifact_refs"][-1].endswith("/options_analysis_agent_report.md")
    assert payload["payload"]["claims"]
    assert payload["payload"]["data_category"] == "external_opinion"


def test_bind_options_snapshot_lineage_uses_one_identity_for_artifact_and_agent_output():
    snapshot, _ = _snapshot_dict()

    bound = bind_options_snapshot_lineage(snapshot)

    assert bound["run_id"] == "abc123def456ghi7"
    assert bound["snapshot_id"] == "options:2026-05-06:abc123def456ghi7"
    assert bound["data_source"]["input_snapshot_ids"] == {
        "raw_file_sha256": "abc123def456ghi789",
        "options_analysis_snapshot": "options:2026-05-06:abc123def456ghi7",
    }
    assert "run_id" not in snapshot
    assert "snapshot_id" not in snapshot


def test_persist_options_agent_output_is_idempotent_and_allows_llm_enrichment(tmp_path):
    snapshot, report_markdown = _snapshot_dict()
    (tmp_path / "options_analysis.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    (tmp_path / "options_analysis.md").write_text(report_markdown, encoding="utf-8")
    (tmp_path / "options_visual_report.json").write_text("{}", encoding="utf-8")
    (tmp_path / "options_visual_report.html").write_text("<html></html>", encoding="utf-8")
    session = _session()

    first = persist_options_agent_output(snapshot, artifact_dir=tmp_path, run_id="options-sample", session=session)
    session.commit()

    enhanced_markdown = "# CME 黄金期权结构分析报告 — 2026-05-06\n\n## 一句话结论\nGamma Zero 附近仍是短线主战区，站稳 4200 才进入更强的 Call 结构区。\n"
    (tmp_path / "options_analysis_agent_report.md").write_text(enhanced_markdown, encoding="utf-8")
    second = persist_options_agent_output(
        snapshot,
        artifact_dir=tmp_path,
        run_id="options-sample",
        llm_markdown=enhanced_markdown,
        session=session,
    )
    session.commit()

    assert first["agent_output_id"] == second["agent_output_id"]
    assert first["fact_review_agent_output_id"] == second["fact_review_agent_output_id"]
    assert first["synthesis_agent_output_id"] == second["synthesis_agent_output_id"]
    assert second["fact_review_status"] == "passed"
    assert second["synthesis_status"] in {"success", "needs_review", "partial"}

    rows = session.scalars(select(AgentOutput).order_by(AgentOutput.agent_name)).all()
    assert len(rows) == 3
    fact_review_row = next(row for row in rows if row.agent_name == "fact_review_agent")
    synthesis_row = next(row for row in rows if row.agent_name == "synthesis_agent")
    row = next(row for row in rows if row.agent_name == "cme_options_agent")
    assert row.snapshot_id == "options:2026-05-06:options-sample"
    assert row.summary == "Gamma Zero 附近仍是短线主战区，站稳 4200 才进入更强的 Call 结构区。"
    assert row.payload["prompt_version"] == "cme_options_agent_v1"
    assert row.payload["llm_raw_output"] == enhanced_markdown.strip()
    assert row.payload["artifact_refs"][-1].endswith("/options_analysis_agent_report.md")
    assert row.payload["claims"]
    assert fact_review_row.payload["fact_review_status"] == "passed"
    assert fact_review_row.payload["claim_reviews"]
    assert synthesis_row.payload["prompt_version"] == "synthesis_rules_v1"


def test_verified_generation_registers_only_the_narrative_bound_to_its_audit(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    import pytest

    from apps.api.services import _storage, report_index_service
    from apps.api.services.dashboard_service import _select_latest_reports
    from apps.llm.config import LLMConfig, ProviderConfig
    from apps.llm.gateway import LLMGateway
    from database.models.analysis import LLMCallAudit
    from database.models.report import ReportItem, ensure_report_tables
    from scripts.enhance_options_report import generate_warehouse_report

    db = _session()
    ensure_report_tables(db)
    factory = sessionmaker(bind=db.bind)
    monkeypatch.setattr("database.models.engine.SessionLocal", factory)
    monkeypatch.setenv("FINANCE_AGENT_ENABLE_LLM_AUDIT_IN_TESTS", "1")
    monkeypatch.setattr(_storage, "_try_db_session", factory)
    snap, _ = _snapshot_dict()
    from apps.analysis.options.main_report import PROMPT
    from apps.analysis.options import bulletin_evidence
    import fitz

    monkeypatch.setattr(bulletin_evidence, "required_day", lambda _: snap["trade_date"])
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    pg64 = next((FIXTURES.parent / "cme_repository").glob("Section64*.pdf"))
    # Exercise real PG64 parsing and model generation. PG62 and OCR authenticity
    # are covered separately by the paired-original replay.
    pg62 = tmp_path / "fixture-pg62.pdf"
    pg62.write_bytes(b"%PDF-fixture-GC")
    with fitz.open(pg64) as doc:
        months = bulletin_evidence._calendar(doc[0], snap["trade_date"])
        legs, checks = bulletin_evidence._chain(pg64, doc, months)
    paths = {"PG62":pg62, "PG64":pg64}
    import hashlib
    sources = {section:{"url":bulletin_evidence.build_daily_bulletin_url(bulletin_evidence.SECTIONS[section]),
                        "sha256":hashlib.sha256(path.read_bytes()).hexdigest()} for section,path in paths.items()}
    evidence = dict(trade_date=snap["trade_date"], bulletin="86", stage="PRELIMINARY",
                    contracts={m:dict(F=4700,expiry=e.isoformat()) for m,e in months.items()},
                    sources=sources, validation=checks)
    monkeypatch.setattr(bulletin_evidence,"collect_pair",lambda *args:(evidence,legs,paths))
    markdown = "\n\n".join(f"{line}\n{text}" for line,text in zip([line for line in PROMPT.read_text().splitlines() if line.startswith("## ")],
                           ["GC 4700","JUN26 和 JUL26","IV 25Δ 与 10Δ","GEX","I1 I2 I3 I4","支撑与阻力",
                            "区间、向上或向下的失效条件","PG62、PG64 16 项"],strict=True))
    monkeypatch.setattr("database.queries.cme_readmodel.read_cme_published_document",
                        lambda *args, **kwargs: SimpleNamespace(status="available", content=snap, result_id="structure-1"))
    config = ProviderConfig(name="cockpit", api_key="test", base_url="http://fixture.invalid",
                            default_model="gpt-6.2-astra")
    gateway = LLMGateway(LLMConfig(default_provider="cockpit", providers={"cockpit": config}, fallback_providers=()))
    client = Mock()
    gateway._sync_clients["cockpit"] = client
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=markdown))],
        usage=SimpleNamespace(prompt_tokens=6, completion_tokens=8, total_tokens=14),
    )
    with pytest.raises(ValueError, match="differs from the verified"):
        generate_warehouse_report(db, {**snap, "trade_date": snap["trade_date"], "changed": True},
                                  storage_root=tmp_path, gateway=gateway)
    client.chat.completions.create.assert_not_called()
    generated = generate_warehouse_report(db, snap, storage_root=tmp_path, gateway=gateway)
    report = db.get(ReportItem, generated["report_id"])
    audit = db.get(LLMCallAudit, generated["audit_id"])
    assert audit.run_id == report.run_id and report.snapshot_id == audit.snapshot_id
    assert audit.usage["total_tokens"] == 14
    agent = db.get(AgentOutput, report.report_metadata["agent_output_id"])
    assert agent.payload["llm_audit_id"] == audit.id
    assert agent.payload["prompt_messages"] == audit.request_messages
    assert agent.payload["llm_raw_output"] == audit.response_text
    assert Path(next(a.file_path for a in report.artifacts if a.is_primary)).read_text() == audit.response_text
    assert len(report.artifacts) == 8
    assert len(agent.payload["report_json"]["cme_main_analysis"]["validation"]) == 16
    assert generate_warehouse_report(db,snap,storage_root=tmp_path,gateway=gateway)["reused"]
    client.chat.completions.create.assert_called_once()
    rows = report_index_service._collect_registered_reports_from_db("XAUUSD")
    assert [r["report_id"] for r in _select_latest_reports(rows)] == [report.report_id]
    # An older two-artifact research run can have a valid model audit but lacks formal evidence.
    old_metadata = report.report_metadata
    report.report_metadata = {k:v for k,v in old_metadata.items() if k!="cme_main_qualification"}
    db.commit()
    historical_rows = report_index_service._collect_registered_reports_from_db("XAUUSD")
    assert historical_rows[0]["generation_model"] == "gpt-6.2-astra"
    assert len(historical_rows)==1 and _select_latest_reports(historical_rows)==[]
    report.report_metadata = old_metadata
    # A same-run audit for a different snapshot cannot qualify the report.
    report.snapshot_id = "other-snapshot"
    db.commit()
    rows = report_index_service._collect_registered_reports_from_db("XAUUSD")
    assert len(rows) == 1 and _select_latest_reports(rows) == []
