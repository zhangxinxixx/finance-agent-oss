from __future__ import annotations

import json
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from dagster import job, op
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.premarket import PREMARKET_STEP_ORDER
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep, ensure_task_tables
from dagster_finance.ops.task_run_lifecycle import (
    complete_premarket_task_run,
    ensure_premarket_task_run,
    premarket_task_run_failure_hook,
    premarket_task_run_init_op,
    premarket_task_step_success_hook,
)


def test_reexecution_uses_original_business_date_on_a_new_run() -> None:
    engine = create_engine("sqlite://")
    ensure_task_tables(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as session:
        parent, _ = ensure_premarket_task_run(session, run_id=str(uuid.uuid4()))
        parent.trade_date = "2026-12-10"
        session.commit()
        rerun, _ = ensure_premarket_task_run(session, run_id=str(uuid.uuid4()), parent_run_id=str(parent.id))
        assert rerun.id != parent.id
        assert rerun.trade_date == parent.trade_date == "2026-12-10"
        assert rerun.snapshot_id is None


def test_dagster_task_run_lifecycle_materializes_lineage_before_completion() -> None:
    engine = create_engine("sqlite://")
    ensure_task_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    run_id = str(uuid.uuid4())

    run, added = ensure_premarket_task_run(session, run_id=run_id)
    _, added_again = ensure_premarket_task_run(session, run_id=run_id)

    steps = (
        session.query(TaskStep).filter(TaskStep.task_run_id == uuid.UUID(run_id)).order_by(TaskStep.step_order).all()
    )
    assert run.status == TaskStatus.running
    assert run.trade_date == datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    from apps.worker.pipelines.macro_persistence import task_context
    assert task_context(session, run_id)["trade_date"].isoformat() == run.trade_date
    assert added == len(PREMARKET_STEP_ORDER)
    assert added_again == 0
    assert [step.name for step in steps] == list(PREMARKET_STEP_ORDER)
    assert all(step.status == StepStatus.pending for step in steps)

    completed = complete_premarket_task_run(session, run_id=run_id)

    session.refresh(completed)
    assert completed.status == TaskStatus.success
    assert completed.progress == 1.0
    assert completed.ended_at is not None
    assert {
        step.status for step in session.query(TaskStep).filter(TaskStep.task_run_id == uuid.UUID(run_id)).all()
    } == {StepStatus.success}
    assert session.query(TaskRun).filter(TaskRun.id == uuid.UUID(run_id)).count() == 1


@pytest.mark.parametrize(("readiness", "codes", "expected"), [
    ({"decision": "block", "reason_code": "downstream_readiness_missing"},
     ["research_generation_failed"], "downstream_readiness_missing"),
    ({}, ["research_body_contract_invalid", "research_body_contract_missing", "research_generation_failed"],
     "research_generation_failed"),
    ({}, ["research_body_contract_invalid", "research_review_not_accepted"], "research_body_contract_invalid"),
    ({}, ["input_validation_blocked", "research_generation_failed"], "input_validation_blocked"),
])
def test_dagster_task_run_lifecycle_preserves_blocked_composite_outcome(readiness, codes, expected) -> None:
    engine = create_engine("sqlite://")
    ensure_task_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    run_id = str(uuid.uuid4())
    ensure_premarket_task_run(session, run_id=run_id)

    completed = complete_premarket_task_run(
        session,
        run_id=run_id,
        analysis_result={
            "output_mode": "blocked",
            "premarket_readiness_gate": readiness,
            "quality_gate_decision": {"reason_codes": codes},
        },
    )

    session.refresh(completed)
    steps = session.query(TaskStep).filter(TaskStep.task_run_id == uuid.UUID(run_id)).all()
    strategy_step = next(step for step in steps if step.name == "strategy_card")
    upstream_steps = [step for step in steps if step.name != "strategy_card"]

    assert completed.status == TaskStatus.blocked
    assert completed.error_summary == expected
    assert completed.progress == len(upstream_steps) / len(steps)
    assert all(step.status == StepStatus.success for step in upstream_steps)
    assert strategy_step.status == StepStatus.blocked
    assert strategy_step.blocked_reason == expected
    assert json.loads(strategy_step.output_json) == {
        "output_mode": "blocked",
        "publish_allowed": False,
        "reason_code": expected,
    }


def test_dagster_task_run_lifecycle_persists_limited_gold_daily_report_authority() -> None:
    engine = create_engine("sqlite://")
    ensure_task_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    run_id = str(uuid.uuid4())
    run, _ = ensure_premarket_task_run(session, run_id=run_id)
    run.trade_date = "2026-08-12"
    run.snapshot_id = f"XAUUSD:2026-08-12:{run_id}"
    session.commit()

    completed = complete_premarket_task_run(
        session,
        run_id=run_id,
        analysis_result={
            "output_mode": "blocked",
            "premarket_readiness_gate": {
                "decision": "block",
                "readiness": "blocked",
                "reason_code": "downstream_readiness_not_ready",
                "can_run_daily_report": True,
                "can_run_full_analysis": False,
                "source_ref": "monitoring/2026-08-12/downstream_readiness.json",
                "observed_at": "2026-08-12T01:00:00+00:00",
            },
        },
    )

    strategy_step = session.query(TaskStep).filter_by(task_run_id=completed.id, name="strategy_card").one()
    output = json.loads(strategy_step.output_json)
    assert completed.status == TaskStatus.blocked
    assert output["publish_allowed"] is False
    assert output["gold_daily_report_authority"] == {
        "schema_version": "gold_daily_report_premarket_authority.v1",
        "authority_scope": "gold_daily_report_only",
        "run_id": run_id,
        "snapshot_id": f"XAUUSD:2026-08-12:{run_id}",
        "trade_date": "2026-08-12",
        "readiness_decision": "block",
        "readiness": "blocked",
        "reason_code": "downstream_readiness_not_ready",
        "can_run_daily_report": True,
        "can_run_full_analysis": False,
        "publish_allowed": False,
        "source_ref": "monitoring/2026-08-12/downstream_readiness.json",
        "observed_at": "2026-08-12T01:00:00+00:00",
    }


def test_dagster_task_run_lifecycle_does_not_issue_receipt_for_unbound_readiness() -> None:
    engine = create_engine("sqlite://")
    ensure_task_tables(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    run_id = str(uuid.uuid4())
    run, _ = ensure_premarket_task_run(session, run_id=run_id)
    run.trade_date = "2026-08-12"
    run.snapshot_id = f"XAUUSD:2026-08-12:{run_id}"
    session.commit()

    completed = complete_premarket_task_run(
        session,
        run_id=run_id,
        analysis_result={
            "output_mode": "blocked",
            "premarket_readiness_gate": {
                "decision": "block",
                "readiness": "blocked",
                "reason_code": "downstream_readiness_not_ready",
                "can_run_daily_report": True,
                "can_run_full_analysis": False,
                "source_ref": "monitoring/another-date/downstream_readiness.json",
                "observed_at": "2026-08-12T01:00:00+00:00",
            },
        },
    )

    strategy_step = session.query(TaskStep).filter_by(task_run_id=completed.id, name="strategy_card").one()
    assert "gold_daily_report_authority" not in json.loads(strategy_step.output_json)


def test_dagster_op_failure_records_executed_and_skipped_canonical_steps() -> None:
    from dagster import In, Nothing

    engine = create_engine("sqlite://")
    ensure_task_tables(engine)

    @op(ins={"ready": In(Nothing)})
    def macro_collect_op():
        return {"collected": True}

    @op
    def macro_feature_op(collected):
        raise ValueError("macro result belongs to another run")

    with sessionmaker(bind=engine, expire_on_commit=False)() as session:
        @job(
            resource_defs={"db_session": session},
            hooks={premarket_task_run_failure_hook, premarket_task_step_success_hook},
        )
        def failing_premarket():
            macro_feature_op(macro_collect_op(premarket_task_run_init_op()))

        result = failing_premarket.execute_in_process(raise_on_error=False)
        run = session.get(TaskRun, uuid.UUID(result.run_id))
        steps = {step.name: step for step in run.steps}
        assert result.success is False
        assert run.status == TaskStatus.failed
        assert run.error_summary == "macro result belongs to another run"
        assert steps["macro_collect"].status == StepStatus.success
        assert steps["macro_feature"].status == StepStatus.failed
        assert steps["report_render"].status == StepStatus.skipped
        assert steps["strategy_card"].status == StepStatus.skipped
        assert steps["cme_ingest"].status == StepStatus.pending
