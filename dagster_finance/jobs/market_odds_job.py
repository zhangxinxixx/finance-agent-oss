"""Bounded Dagster job for primary-source Polymarket market-odds refresh."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dagster import Config, job, op

from apps.worker.market_odds import refresh_polymarket_market_odds
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep, ensure_task_tables


class MarketOddsConfig(Config):
    storage_root: str = "./storage"
    force: bool = False
    scheduled_for: str | None = None


def run_market_odds_refresh(
    session,
    *,
    storage_root: Path | str,
    force: bool = False,
    scheduled_for: str | None = None,
    dagster_run_id: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Own the TaskRun/TaskStep transaction; usable by Dagster and smoke tests."""
    ensure_task_tables(session)
    run = TaskRun(
        name="Polymarket market odds refresh",
        task_type="market_odds_refresh",
        status=TaskStatus.running,
        started_at=datetime.now(UTC),
    )
    session.add(run)
    session.flush()
    step = TaskStep(
        task_run_id=run.id,
        name="polymarket_collect_feature_analyze",
        stage="collect",
        status=StepStatus.running,
        started_at=datetime.now(UTC),
        step_order=1,
        input_json=json.dumps({"dagster_run_id": dagster_run_id}) if dagster_run_id else None,
    )
    session.add(step)
    session.commit()
    try:
        result = refresh_polymarket_market_odds(
            session,
            storage_root=Path(storage_root),
            force=force,
            scheduled_for=scheduled_for,
            run_id=str(run.id),
            **kwargs,
        )
        status = result.get("status")
        if status in {"ok", "skipped"}:
            run.status = TaskStatus.success
            step.status = StepStatus.success
        elif status == "partial":
            run.status = TaskStatus.degraded
            step.status = StepStatus.success
        else:
            run.status = TaskStatus.failed
            step.status = StepStatus.failed
            step.error = str(result.get("reason") or "market_odds_refresh_failed")
        step.output_json = json.dumps(
            {
                "status": status,
                "snapshot_id": result.get("snapshot_id"),
                "item_count": result.get("item_count"),
                "accepted_item_count": result.get("accepted_item_count"),
                "headline": result.get("headline"),
                "feature_path": result.get("feature_path"),
                "analysis_path": result.get("analysis_path"),
            },
            ensure_ascii=False,
        )
        step.source_refs = json.dumps(result.get("source_refs") or [], ensure_ascii=False)
        run.snapshot_id = result.get("snapshot_id")
        step.finished_at = run.ended_at = datetime.now(UTC)
        session.commit()
        return {**result, "task_run_id": str(run.id)}
    except Exception as exc:
        session.rollback()
        run.status = TaskStatus.failed
        step.status = StepStatus.failed
        run.error_summary = step.error = f"market_odds_worker_{type(exc).__name__}"
        step.finished_at = run.ended_at = datetime.now(UTC)
        session.commit()
        raise


@op(required_resource_keys={"db_session"}, tags={"pipeline": "market_odds", "source": "polymarket"})
def market_odds_refresh_op(context, config: MarketOddsConfig):
    return run_market_odds_refresh(
        context.resources.db_session,
        storage_root=Path(config.storage_root),
        force=config.force,
        scheduled_for=config.scheduled_for,
        dagster_run_id=context.run_id,
    )


@job(tags={"pipeline": "market_odds", "source": "polymarket"})
def market_odds_refresh_job():
    market_odds_refresh_op()
