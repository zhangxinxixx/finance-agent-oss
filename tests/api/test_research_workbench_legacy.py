"""Committed old-schema fixtures, not copies of the user's private research."""

from copy import deepcopy
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from uuid import UUID, uuid4

from alembic import command
import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from apps.api.services.research_workbench_service import get_research_workbench, WorkbenchReadError
from database.migrations.runtime import build_alembic_config
from database.models.analysis import AnalysisSnapshot, AgentOutput
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@pytest.fixture
def archive(tmp_path):
    url = f"sqlite:///{tmp_path / 'legacy.sqlite'}"
    command.upgrade(build_alembic_config(url), "20261021_0015")
    engine = create_engine(url)
    run = str(uuid4())
    sid = f"XAUUSD:2026-01-04:{run}"
    report_id = f"gold_macro_daily:{run}"
    at = datetime(2026, 1, 4, 8, tzinfo=UTC)
    payload = {
        "snapshot_id": sid,
        "run_id": run,
        "asset": "XAUUSD",
        "trade_date": "2026-01-04",
        "snapshot_time": at.isoformat(),
        "input_snapshot_ids": {},
        **{key: {"status": "unavailable"} for key in ["macro", "options", "positioning", "technical", "news"]},
        "daily_research": {
            "passport": [
                {
                    "symbol": "REAL10Y",
                    "value": 1.25,
                    "unit": "%",
                    "status": "fresh",
                    "observation_date": "2026-01-03",
                    "source_refs": [{"source": "synthetic", "retrieved_at": "2026-01-04T07:00:00Z"}],
                },
                {"symbol": "CPI", "value": None, "unit": "index", "status": "unavailable", "source_refs": []},
            ]
        },
        "gold_workflow": {
            "macro_causal": {
                "forward_reasoning": {
                    "chains": [
                        {
                            "id": "policy_to_gold",
                            "status": "partial",
                            "hypothesis": "已存机制",
                            "next_observation": "已存下一检查",
                            "falsification": "已存反证",
                            "steps": [],
                            "causal_effect_identified": False,
                        }
                    ]
                }
            }
        },
    }
    narrative = "# 隔离合成研究\n\n" + "保持原始段落与条件。\n\n" * 600 + "原文末段保留。"
    agent_payload = {
        "snapshot_id": sid,
        "agent_name": "gold_macro_daily_research",
        "module": "gold_macro_daily_report",
        "version": "2.0",
        "status": "partial",
        "report_id": report_id,
        "created_at": at.isoformat(),
        "output_mode": "candidate",
        "publish_allowed": False,
        "summary": "已存综合判断",
        "narrative": narrative,
        "watchlist": ["宏观方向", "原存待核项"],
        "input_payload": {
            "daily_research_assessment": {"drivers": ["已存驱动"], "counterevidence": ["已存反证"]},
            "research_synthesis": {"analysis": {"convergence_transition": ["若同窗条件成立，才调整研究判断。"]}},
        },
    }
    with Session(engine) as db:
        task = TaskRun(
            id=UUID(run), name="legacy-test", task_type="premarket", status=TaskStatus.success, trade_date="2026-01-04"
        )
        db.add(task)
        snap = AnalysisSnapshot(
            snapshot_id=sid,
            run_id=run,
            asset="XAUUSD",
            trade_date=date(2026, 1, 4),
            snapshot_time=at,
            status="partial",
            input_snapshot_ids={},
            source_refs=[],
            payload=payload,
            payload_sha256=digest(payload),
            artifact_path="synthetic/legacy-snapshot.json",
            **{key: payload[key] for key in ["macro", "options", "positioning", "technical", "news"]},
        )
        db.add(snap)
        db.flush()
        agent = AgentOutput(
            snapshot_id=sid,
            analysis_snapshot_db_id=snap.id,
            asset="XAUUSD",
            trade_date=snap.trade_date,
            run_id=run,
            agent_name="gold_macro_daily_research",
            module="gold_macro_daily_report",
            version="2.0",
            status="success",
            bias="neutral",
            confidence=0,
            summary=agent_payload["summary"],
            payload=agent_payload,
            payload_sha256=digest(agent_payload),
        )
        report = ReportItem(
            report_id=report_id,
            family="gold_macro_daily_markdown",
            title="Synthetic archive",
            asset="XAUUSD",
            trade_date=snap.trade_date,
            run_id=run,
            snapshot_id=sid,
            data_status="partial",
            lifecycle_status="generated",
            report_metadata={"output_mode": "candidate", "publish_allowed": False},
        )
        db.add_all([agent, report])
        db.commit()
        ids = dict(run=run, sid=sid, report=report_id, agent=agent.id, snapshot=snap.id)
    yield engine, ids, narrative
    engine.dispose()


def read(archive, **kwargs):
    engine, ids, _ = archive
    with Session(engine) as db:
        return get_research_workbench(db, mode="frozen_research", snapshot_id=ids["sid"], run_id=ids["run"], **kwargs)


def test_old_schema_read_has_real_contents_without_backlink_or_new_tables(archive, monkeypatch):
    engine, ids, narrative = archive
    assert "research_workbench_results" not in inspect(engine).get_table_names()
    statements = []

    def guard(connection, cursor, statement, *args):
        assert statement.lstrip().upper().startswith(("SELECT", "PRAGMA")), statement
        statements.append(statement)

    def forbidden(*args, **kwargs):
        raise AssertionError("read attempted a write")

    event.listen(Engine, "before_cursor_execute", guard)
    try:
        monkeypatch.setattr(Session, "flush", forbidden)
        monkeypatch.setattr(Session, "commit", forbidden)
        result = read(archive)
    finally:
        event.remove(Engine, "before_cursor_execute", guard)
    assert statements
    assert result.status == "partial" and result.execution_allowed is False
    assert len(result.factors) == 23 and result.factors[0].facts[0].value == 1.25
    assert all(f.impact_label == "unknown" and f.consumption_status == "unknown" for f in result.factors)
    assert result.sections.summary.title == "已存综合判断"
    assert result.sections.summary.change is None
    assert result.sections.summary.next_verification == "若同窗条件成立，才调整研究判断。"
    assert result.sections.saved_assessment["watchlist"] == ["宏观方向", "原存待核项"]
    assert result.sections.causal_chain[0]["nodes"][1]["value"] == "已存机制"
    assert result.legacy_source.narrative.markdown == narrative
    assert result.legacy_source.narrative.content_hash == sha256(narrative.encode()).hexdigest()
    assert result.delivery is None and result.legacy_source.publish_allowed is False


@pytest.mark.parametrize(
    "mutation,reason",
    [
        ("task", "legacy_task_binding_mismatch"),
        ("snapshot_hash", "legacy_snapshot_hash_mismatch"),
        ("agent_hash", "legacy_agent_hash_mismatch"),
        ("agent_fk", "legacy_agent_binding_mismatch"),
        ("report", "legacy_report_binding_mismatch"),
        ("publish", "legacy_candidate_contract_missing"),
        ("future", "legacy_snapshot_time_invalid"),
        ("failed", "legacy_research_not_completed"),
    ],
)
def test_source_conflicts_close_legacy_read(archive, mutation, reason):
    engine, ids, _ = archive
    with Session(engine) as db:
        snap = db.get(AnalysisSnapshot, ids["snapshot"])
        agent = db.get(AgentOutput, ids["agent"])
        if mutation == "task":
            db.get(TaskRun, UUID(ids["run"])).snapshot_id = "different"
        elif mutation == "snapshot_hash":
            snap.payload_sha256 = "0" * 64
        elif mutation == "agent_hash":
            agent.payload_sha256 = "0" * 64
        elif mutation == "agent_fk":
            agent.analysis_snapshot_db_id = None
        elif mutation == "report":
            db.get(ReportItem, ids["report"]).snapshot_id = "different"
        elif mutation == "publish":
            body = deepcopy(agent.payload)
            body["publish_allowed"] = True
            agent.payload = body
            agent.payload_sha256 = digest(body)
        elif mutation == "future":
            body = deepcopy(snap.payload)
            body["snapshot_time"] = "2099-01-01T00:00:00+00:00"
            snap.payload = body
            snap.payload_sha256 = digest(body)
            snap.snapshot_time = datetime(2099, 1, 1, tzinfo=UTC)
        elif mutation == "failed":
            db.get(TaskRun, UUID(ids["run"])).status = TaskStatus.failed
        db.commit()
    with pytest.raises(WorkbenchReadError) as exc:
        read(archive)
    assert exc.value.reason == reason


def test_explicit_modern_result_does_not_use_legacy(archive):
    with pytest.raises(WorkbenchReadError) as exc:
        read(archive, result_id=str(uuid4()))
    assert exc.value.status_code == 503


def test_future_reported_fact_does_not_enter_displayed_values(archive):
    engine, ids, _ = archive
    with Session(engine) as db:
        row = db.get(AnalysisSnapshot, ids["snapshot"])
        payload = deepcopy(row.payload)
        payload["daily_research"]["passport"][0]["source_refs"][0]["retrieved_at"] = "2026-01-05T00:00:00Z"
        row.payload = payload
        row.payload_sha256 = digest(payload)
        db.commit()
    fact = read(archive).factors[0].facts[0]
    assert fact.value is None and fact.missing_reason == "archived_evidence_after_cutoff"


def test_invalid_reported_observation_date_does_not_enter_displayed_values(archive):
    engine, ids, _ = archive
    with Session(engine) as db:
        row = db.get(AnalysisSnapshot, ids["snapshot"])
        payload = deepcopy(row.payload)
        payload["daily_research"]["passport"][0]["observation_date"] = "2026-01-03T09:00:00Z"
        row.payload = payload
        row.payload_sha256 = digest(payload)
        db.commit()
    fact = read(archive).factors[0].facts[0]
    assert fact.value is None and fact.missing_reason == "archived_observation_date_unverified"


def test_rejected_lineage_does_not_enter_displayed_values(archive):
    engine, ids, _ = archive
    with Session(engine) as db:
        row = db.get(AnalysisSnapshot, ids["snapshot"])
        payload = deepcopy(row.payload)
        payload["daily_research"]["passport"][0]["lineage_status"] = "rejected"
        row.payload = payload
        row.payload_sha256 = digest(payload)
        db.commit()
    result = read(archive)
    fact = result.factors[0].facts[0]
    assert fact.value is None and fact.missing_reason == "archived_value_unavailable"
    assert result.sections.daily_comparison["series"][1]["points"] == []


def test_malformed_daily_research_closes_without_attribute_error(archive):
    engine, ids, _ = archive
    with Session(engine) as db:
        row = db.get(AnalysisSnapshot, ids["snapshot"])
        payload = deepcopy(row.payload)
        payload["daily_research"] = ["malformed"]
        row.payload = payload
        row.payload_sha256 = digest(payload)
        db.commit()
    with pytest.raises(WorkbenchReadError) as exc:
        read(archive)
    assert exc.value.status_code == 503
    assert exc.value.reason == "research_delivery_schema_unavailable"


@pytest.mark.parametrize("status,expected", [("fresh", 0), ("unavailable", None)])
def test_zero_is_not_missing_but_unavailable_zero_is_not_adopted(archive, status, expected):
    engine, ids, _ = archive
    with Session(engine) as db:
        row = db.get(AnalysisSnapshot, ids["snapshot"])
        payload = deepcopy(row.payload)
        payload["daily_research"]["passport"][0].update(value=0, status=status)
        row.payload = payload
        row.payload_sha256 = digest(payload)
        db.commit()
    assert read(archive).factors[0].facts[0].value == expected
