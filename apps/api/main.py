"""FastAPI application assembly."""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from apps.api.routes import (
    data_source_routes,
    research_workbench_routes,
    fedwatch_routes,
    gold_perp_routes,
    gold_spot_study_routes,
    agent_analysis_read_routes,
    agent_governance_read_routes,
    agent_governance_write_routes,
    event_flow_routes,
    evaluation_routes,
    execution_read_routes,
    frontend_compat_routes,
    health_routes,
    jin10_report_routes,
    llm_audit_routes,
    knowledge_routes,
    intraday_plan_routes,
    live_strategy_routes,
    xauusd_structure_routes,
    macro_routes,
    market_monitor_routes,
    market_odds_routes,
    operations_routes,
    orchestration_routes,
    options_routes,
    premarket_routes,
    playbook_routes,
    processing_monitor_routes,
    reports_routes,
    review_routes,
    settings_read_routes,
    settings_write_routes,
    source_trace_routes,
    system_evolution_routes,
    grok_routes,
    system_status_routes,
)

from apps.api.services import readiness_service
from apps.api.services.system_status_service import database_reachable as _database_reachable
from apps.api.services.page_data_boundary import PageDataBoundaryMiddleware
from apps.api.services.read_model_trace import (
    ReadModelTraceMiddleware,
    configure_read_model_trace_logging,
)
from database.migrations.runtime import run_database_migrations

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Startup / shutdown lifecycle — replaces deprecated on_event handlers."""
    # ── Startup ──
    configure_read_model_trace_logging()
    from database.models.engine import SessionLocal

    readiness_service.reset_startup_migration_state()
    if _database_reachable():
        bind = SessionLocal.kw.get("bind")
        try:
            database_url = None
            if bind is not None:
                database_url = bind.url.render_as_string(hide_password=False)
            run_database_migrations(database_url)
        except Exception as exc:
            observed = readiness_service.observed_revisions_after_failure(bind) if bind is not None else None
            readiness_service.record_startup_migration_result(False, error_code=type(exc).__name__, observed_revisions=observed)
            logger.error("Startup Alembic migration failed (%s)", type(exc).__name__)
        else:
            readiness_service.record_startup_migration_result(True)

        # 初始化所有已知数据源状态到 data_source_status 表（供调度中心/数据接入消费）
        try:
            from apps.api.services.ds_status_init import init_data_source_status
            init_data_source_status()
        except Exception:
            logger.exception("Failed to init data source status records")

    yield


app = FastAPI(title="finance-agent", version="0.1.0", lifespan=lifespan)
app.add_middleware(PageDataBoundaryMiddleware)
app.add_middleware(ReadModelTraceMiddleware)


app.include_router(health_routes.router)
app.include_router(execution_read_routes.router)
app.include_router(data_source_routes.router)
app.include_router(review_routes.router)
app.include_router(source_trace_routes.router)
app.include_router(market_monitor_routes.router)
app.include_router(reports_routes.router)
app.include_router(market_odds_routes.router)
app.include_router(operations_routes.router)
app.include_router(orchestration_routes.router)
app.include_router(macro_routes.router)
app.include_router(options_routes.router)
app.include_router(event_flow_routes.router)
app.include_router(evaluation_routes.router)
app.include_router(playbook_routes.router)
app.include_router(knowledge_routes.router)
app.include_router(intraday_plan_routes.router)
app.include_router(live_strategy_routes.router)
app.include_router(xauusd_structure_routes.router)
app.include_router(settings_read_routes.router)
app.include_router(settings_write_routes.router)
app.include_router(jin10_report_routes.router)
app.include_router(llm_audit_routes.router)
app.include_router(processing_monitor_routes.router)
app.include_router(premarket_routes.router)
app.include_router(agent_governance_read_routes.router)
app.include_router(agent_governance_write_routes.router)
app.include_router(grok_routes.router)
app.include_router(system_status_routes.router)
app.include_router(agent_analysis_read_routes.router)
app.include_router(system_evolution_routes.router)
app.include_router(research_workbench_routes.router)
app.include_router(fedwatch_routes.router)
app.include_router(gold_perp_routes.router)
app.include_router(gold_spot_study_routes.router)
app.include_router(frontend_compat_routes.router)


@app.middleware("http")
async def log_http_requests(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    logger.info(
        "HTTP request completed",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response
