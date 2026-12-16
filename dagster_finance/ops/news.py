"""Dagster ops for the news pipeline.

Wraps existing step functions from apps.worker.pipelines.news.
"""

from pathlib import Path

from dagster import In, Nothing, Out, Output, op

from dagster_finance.resources.storage import StorageConfig as NewsConfig

from apps.worker.pipelines.news import NewsPipelineState, record_calendar_publication_failure, run_news_step
from dagster_finance.ops.summary_status import raise_for_failed_summary
from apps.worker.news_artifact_registration import persist_dagster_news_summary


@op(
    ins={"task_run_ready": In(Nothing)},
    out={"state": Out(NewsPipelineState, description="Initialized news state")},
    tags={"pipeline": "news", "step": "init"},
)
def news_init_op(context) -> Output[NewsPipelineState]:
    state = NewsPipelineState(standalone_refresh=context.job_name == "news_refresh_job")
    context.log.info("News pipeline state initialized")
    return Output(state, output_name="state")


@op(
    required_resource_keys={"db_session"},
    tags={"pipeline": "news", "step": "news_collect"},
)
def news_collect_op(context, state: NewsPipelineState, config: NewsConfig) -> NewsPipelineState:
    storage = Path(config.storage_root)
    run_id = context.run_id
    context.log.info("Starting news_collect")
    summary = run_news_step(
        "news_collect", state,
        storage_root=storage, run_id=run_id, db_session=context.resources.db_session,
    )
    context.log.info(f"news_collect done: {summary.get('status', 'ok')}")
    raise_for_failed_summary("news_collect", summary)
    persist_dagster_news_summary(context.resources.db_session, run_id=run_id, summary=summary, storage_root=storage)
    context.resources.db_session.commit()
    return state


@op(
    required_resource_keys={"db_session"},
    tags={"pipeline": "news", "step": "news_feature"},
)
def news_feature_op(context, state: NewsPipelineState, config: NewsConfig) -> NewsPipelineState:
    storage = Path(config.storage_root)
    run_id = context.run_id
    db = context.resources.db_session
    context.log.info("Starting news_feature")
    try:
        summary = run_news_step(
            "news_feature", state,
            storage_root=storage, run_id=run_id, db_session=db,
        )
        raise_for_failed_summary("news_feature", summary)
        persist_dagster_news_summary(db, run_id=run_id, summary=summary, storage_root=storage)
        db.commit()
    except Exception as exc:
        # This op owns the transaction. Keep failed feature writes rolled back,
        # then commit the failure barrier before Dagster closes its Session.
        db.rollback()
        record_calendar_publication_failure(
            state, db_session=db, run_id=run_id, reason=f"{type(exc).__name__}: {exc}",
        )
        db.commit()
        raise
    context.log.info(f"news_feature done: {summary.get('status', 'ok')}")
    return state


@op(
    required_resource_keys={"db_session"},
    tags={"pipeline": "news", "step": "news_brief"},
)
def news_brief_op(context, state: NewsPipelineState, config: NewsConfig) -> NewsPipelineState:
    storage = Path(config.storage_root)
    run_id = context.run_id
    context.log.info("Starting news_brief")
    summary = run_news_step(
        "news_brief", state,
        storage_root=storage, run_id=run_id,
    )
    context.log.info(f"news_brief done: {summary.get('status', 'ok')}")
    raise_for_failed_summary("news_brief", summary)
    persist_dagster_news_summary(context.resources.db_session, run_id=run_id, summary=summary, storage_root=storage)
    context.resources.db_session.commit()
    return state
