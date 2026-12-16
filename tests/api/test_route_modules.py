"""Regression tests for API route modularization."""

from __future__ import annotations

from fastapi.routing import APIRoute


def _route_endpoint_map():
    from apps.api.main import app

    return {
        route.path: route.endpoint
        for route in app.routes
        if isinstance(route, APIRoute)
    }


def _route_method_endpoint_map():
    from apps.api.main import app

    return {
        (route.path, method): route.endpoint
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }


def test_pure_service_routes_do_not_depend_on_fastapi_main() -> None:
    from pathlib import Path

    for route_file in Path("apps/api/routes").glob("*.py"):
        source = route_file.read_text(encoding="utf-8")
        assert "from apps.api import main" not in source, route_file
        assert "data_service" not in source, route_file


def test_app_registers_modular_execution_and_source_trace_routes() -> None:
    from apps.api.routes.execution_read_routes import (
        api_artifact_detail as modular_api_artifact_detail,
        api_run_artifacts as modular_api_run_artifacts,
        api_run_detail as modular_api_run_detail,
        api_run_events as modular_api_run_events,
        api_run_logs as modular_api_run_logs,
        api_run_steps as modular_api_run_steps,
        api_runs as modular_api_runs,
    )
    from apps.api.routes.source_trace_routes import (
        api_source_trace_by_artifact as modular_api_source_trace_by_artifact,
        api_source_trace_by_report as modular_api_source_trace_by_report,
        api_source_trace_by_strategy as modular_api_source_trace_by_strategy,
        api_source_trace_detail as modular_api_source_trace_detail,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/runs"] is modular_api_runs
    assert route_map["/api/runs/{run_id}"] is modular_api_run_detail
    assert route_map["/api/runs/{run_id}/steps"] is modular_api_run_steps
    assert route_map["/api/runs/{run_id}/logs"] is modular_api_run_logs
    assert route_map["/api/runs/{run_id}/artifacts"] is modular_api_run_artifacts
    assert route_map["/api/artifacts/{artifact_id}"] is modular_api_artifact_detail
    assert route_map["/api/runs/{run_id}/events"] is modular_api_run_events
    assert route_map["/api/source-trace/by-report/{report_id}"] is modular_api_source_trace_by_report
    assert route_map["/api/source-trace/by-strategy/{strategy_card_id}"] is modular_api_source_trace_by_strategy
    assert route_map["/api/source-trace/by-artifact/{artifact_id}"] is modular_api_source_trace_by_artifact
    assert route_map["/api/source-trace/{snapshot_id}"] is modular_api_source_trace_detail


def test_app_registers_modular_data_source_and_ingestion_routes() -> None:
    from apps.api.routes.data_source_routes import (
        api_data_source_health as modular_api_data_source_health,
        api_data_source_health_latest as modular_api_data_source_health_latest,
        api_data_source_history as modular_api_data_source_history,
        api_data_sources_registry as modular_api_data_sources_registry,
        api_data_sources_status as modular_api_data_sources_status,
        api_data_status_summary as modular_api_data_status_summary,
        api_ingestion_manual_upload as modular_api_ingestion_manual_upload,
        api_ingestion_source_retry as modular_api_ingestion_source_retry,
        api_ingestion_source_test as modular_api_ingestion_source_test,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/data-sources/status"] is modular_api_data_sources_status
    assert route_map["/api/data-sources/registry"] is modular_api_data_sources_registry
    assert route_map["/api/data-status/summary"] is modular_api_data_status_summary
    assert route_map["/api/data-sources/health/latest"] is modular_api_data_source_health_latest
    assert route_map["/api/data-sources/health"] is modular_api_data_source_health
    assert route_map["/api/data-sources/{source_key}/history"] is modular_api_data_source_history
    assert route_map["/api/ingestion/sources/{source_key}/retry"] is modular_api_ingestion_source_retry
    assert route_map["/api/ingestion/sources/{source_key}/test"] is modular_api_ingestion_source_test
    assert route_map["/api/ingestion/manual-upload"] is modular_api_ingestion_manual_upload


def test_app_registers_modular_review_routes() -> None:
    from apps.api.routes.review_routes import (
        api_review_approve as modular_api_review_approve,
        api_review_detail as modular_api_review_detail,
        api_review_reject as modular_api_review_reject,
        api_review_rerun as modular_api_review_rerun,
        api_review_use_fallback as modular_api_review_use_fallback,
        api_reviews as modular_api_reviews,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/reviews"] is modular_api_reviews
    assert route_map["/api/reviews/{review_id}"] is modular_api_review_detail
    assert route_map["/api/reviews/{review_id}/approve"] is modular_api_review_approve
    assert route_map["/api/reviews/{review_id}/reject"] is modular_api_review_reject
    assert route_map["/api/reviews/{review_id}/rerun"] is modular_api_review_rerun
    assert route_map["/api/reviews/{review_id}/use-fallback"] is modular_api_review_use_fallback


def test_app_registers_accepted_report_and_strategy_card_routes() -> None:
    from apps.api.routes.reports_routes import (
        api_final_report as modular_api_final_report,
        api_final_report_latest as modular_api_final_report_latest,
    )
    from apps.api.routes.live_strategy_routes import (
        api_strategy_card as modular_api_strategy_card,
        api_strategy_card_assets as modular_api_strategy_card_assets,
        api_strategy_card_detail as modular_api_strategy_card_detail,
        api_strategy_card_latest as modular_api_strategy_card_latest,
        api_strategy_cards as modular_api_strategy_cards,
        api_strategy_cards_latest as modular_api_strategy_cards_latest,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/final-report/latest"] is modular_api_final_report_latest
    assert route_map["/api/final-report"] is modular_api_final_report
    assert route_map["/api/strategy-card/latest"] is modular_api_strategy_card_latest
    assert route_map["/api/strategy-card"] is modular_api_strategy_card
    assert route_map["/api/strategy-cards"] is modular_api_strategy_cards
    assert route_map["/api/strategy-cards/assets"] is modular_api_strategy_card_assets
    assert route_map["/api/strategy-cards/latest"] is modular_api_strategy_cards_latest
    assert route_map["/api/strategy-cards/{strategy_card_id}"] is modular_api_strategy_card_detail


def test_app_registers_modular_live_strategy_routes() -> None:
    from apps.api.routes.live_strategy_routes import (
        api_live_strategy_latest as modular_api_live_strategy_latest,
        api_live_strategy_recompute_preview as modular_api_live_strategy_recompute_preview,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/live-strategy/latest"] is modular_api_live_strategy_latest
    assert (
        route_map["/api/live-strategy/recompute-preview"]
        is modular_api_live_strategy_recompute_preview
    )


def test_app_registers_modular_market_monitor_routes() -> None:
    from apps.api.routes.market_monitor_routes import (
        api_market_funds_summary as modular_api_market_funds_summary,
        api_market_monitor as modular_api_market_monitor,
        api_market_monitor_history as modular_api_market_monitor_history,
        api_market_structure_summary as modular_api_market_structure_summary,
    )

    route_map = _route_endpoint_map()

    assert "/api/market/tickers" not in route_map
    assert "/api/market/flows/latest" not in route_map
    assert route_map["/api/market/monitor"] is modular_api_market_monitor
    assert route_map["/api/market/monitor/history"] is modular_api_market_monitor_history
    assert route_map["/api/market/funds/summary"] is modular_api_market_funds_summary
    assert route_map["/api/market/structure/summary"] is modular_api_market_structure_summary


def test_app_registers_modular_report_routes() -> None:
    from apps.api.routes.reports_routes import (
        api_report_analysis as modular_api_report_analysis,
        api_report_analysis_inputs as modular_api_report_analysis_inputs,
        api_report_artifact_asset as modular_api_report_artifact_asset,
        api_report_artifacts as modular_api_report_artifacts,
        api_report_detail as modular_api_report_detail,
        api_report_evidence as modular_api_report_evidence,
        api_report_source as modular_api_report_source,
        api_report_visual as modular_api_report_visual,
        api_reports_dates as modular_api_reports_dates,
        api_reports_index as modular_api_reports_index,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/reports/index"] is modular_api_reports_index
    assert route_map["/api/reports/dates"] is modular_api_reports_dates
    assert route_map["/api/reports/{report_id}"] is modular_api_report_detail
    assert route_map["/api/reports/{report_id}/artifacts"] is modular_api_report_artifacts
    assert route_map["/api/reports/{report_id}/source"] is modular_api_report_source
    assert route_map["/api/reports/{report_id}/analysis"] is modular_api_report_analysis
    assert route_map["/api/reports/{report_id}/asset/{artifact_type}/{asset_path:path}"] is modular_api_report_artifact_asset
    assert route_map["/api/reports/{report_id}/visual"] is modular_api_report_visual
    assert route_map["/api/reports/{report_id}/evidence"] is modular_api_report_evidence
    assert route_map["/api/reports/{report_id}/analysis-inputs"] is modular_api_report_analysis_inputs


def test_app_registers_modular_market_odds_routes() -> None:
    from apps.api.routes.market_odds_routes import (
        api_latest_external_market_odds as modular_api_latest_external_market_odds,
    )

    route_map = _route_endpoint_map()

    assert "/api/market-odds/snapshot" not in route_map
    assert "/api/market-odds/report" not in route_map
    assert route_map["/api/market-odds/external/latest"] is modular_api_latest_external_market_odds


def test_app_registers_modular_operations_routes() -> None:
    from apps.api.routes.operations_routes import (
        api_dashboard_summary as modular_api_dashboard_summary,
        api_run_all_collectors as modular_api_run_all_collectors,
        api_scheduler_overview as modular_api_scheduler_overview,
        api_tasks as modular_api_tasks,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/tasks"] is modular_api_tasks
    assert route_map["/api/scheduler/overview"] is modular_api_scheduler_overview
    assert route_map["/api/scheduler/run-all-collectors"] is modular_api_run_all_collectors
    assert route_map["/api/dashboard/summary"] is modular_api_dashboard_summary


def test_app_registers_modular_orchestration_routes() -> None:
    from apps.api.routes.orchestration_routes import (
        api_orchestration_latest as modular_api_orchestration_latest,
        api_orchestration_manual_review_action as modular_api_orchestration_manual_review_action,
        api_orchestration_manual_review as modular_api_orchestration_manual_review,
        api_orchestration_notification_plan as modular_api_orchestration_notification_plan,
    )

    route_map = _route_endpoint_map()
    method_route_map = _route_method_endpoint_map()

    assert route_map["/api/orchestration/latest"] is modular_api_orchestration_latest
    assert route_map["/api/orchestration/notification-plan"] is modular_api_orchestration_notification_plan
    assert route_map["/api/orchestration/manual-review"] is modular_api_orchestration_manual_review
    assert method_route_map[("/api/orchestration/manual-review/action", "POST")] is modular_api_orchestration_manual_review_action


def test_app_registers_modular_macro_routes() -> None:
    from apps.api.routes.macro_routes import (
        api_market_macro_latest as modular_api_market_macro_latest,
        api_market_macro_liquidity_latest as modular_api_market_macro_liquidity_latest,
    )

    route_map = _route_endpoint_map()

    assert "/api/macro/latest" not in route_map
    assert "/api/macro/report" not in route_map
    assert "/api/macro/liquidity/latest" not in route_map
    assert route_map["/api/market/macro/latest"] is modular_api_market_macro_latest
    assert route_map["/api/market/macro/liquidity/latest"] is modular_api_market_macro_liquidity_latest


def test_app_registers_modular_options_routes() -> None:
    from apps.api.routes.options_routes import (
        api_options_dates as modular_api_options_dates,
        api_options_report as modular_api_options_report,
        api_options_snapshot as modular_api_options_snapshot,
        api_options_visual_report as modular_api_options_visual_report,
        api_options_visual_report_latest as modular_api_options_visual_report_latest,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/options/snapshot"] is modular_api_options_snapshot
    assert route_map["/api/options/report"] is modular_api_options_report
    assert route_map["/api/options/dates"] is modular_api_options_dates
    assert route_map["/api/options/visual-report/latest"] is modular_api_options_visual_report_latest
    assert route_map["/api/options/visual-report"] is modular_api_options_visual_report


def test_app_registers_modular_event_flow_routes() -> None:
    from apps.api.routes.event_flow_routes import (
        api_event_flow_brief_ignore as modular_api_event_flow_brief_ignore,
        api_event_flow_brief_link as modular_api_event_flow_brief_link,
        api_event_flow_briefs as modular_api_event_flow_briefs,
        api_event_flow_event_detail as modular_api_event_flow_event_detail,
        api_event_flow_event_impact as modular_api_event_flow_event_impact,
        api_event_flow_event_market_reaction as modular_api_event_flow_event_market_reaction,
        api_event_flow_event_review as modular_api_event_flow_event_review,
        api_event_flow_events as modular_api_event_flow_events,
        api_event_flow_overview as modular_api_event_flow_overview,
        api_event_flow_report_input_exclude as modular_api_event_flow_report_input_exclude,
        api_event_flow_report_input_include as modular_api_event_flow_report_input_include,
        api_event_flow_report_inputs as modular_api_event_flow_report_inputs,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/events/flow/overview"] is modular_api_event_flow_overview
    assert route_map["/api/events/briefs"] is modular_api_event_flow_briefs
    assert route_map["/api/events"] is modular_api_event_flow_events
    assert route_map["/api/events/report-inputs"] is modular_api_event_flow_report_inputs
    assert route_map["/api/events/{event_id}"] is modular_api_event_flow_event_detail
    assert route_map["/api/events/{event_id}/impact"] is modular_api_event_flow_event_impact
    assert route_map["/api/events/{event_id}/market-reaction"] is modular_api_event_flow_event_market_reaction
    assert route_map["/api/events/briefs/{brief_id}/link"] is modular_api_event_flow_brief_link
    assert route_map["/api/events/briefs/{brief_id}/ignore"] is modular_api_event_flow_brief_ignore
    assert route_map["/api/events/report-inputs/{input_id}/include"] is modular_api_event_flow_report_input_include
    assert route_map["/api/events/report-inputs/{input_id}/exclude"] is modular_api_event_flow_report_input_exclude
    assert route_map["/api/events/{event_id}/review"] is modular_api_event_flow_event_review


def test_app_registers_modular_playbook_routes() -> None:
    from apps.api.routes.playbook_routes import (
        api_create_playbook as modular_api_create_playbook,
        api_playbook_detail as modular_api_playbook_detail,
        api_playbook_versions as modular_api_playbook_versions,
        api_playbooks as modular_api_playbooks,
    )

    route_map = _route_method_endpoint_map()

    assert route_map[("/api/playbooks", "POST")] is modular_api_create_playbook
    assert route_map[("/api/playbooks", "GET")] is modular_api_playbooks
    assert route_map[("/api/playbooks/{playbook_id}", "GET")] is modular_api_playbook_detail
    assert route_map[("/api/playbooks/{playbook_id}/versions", "GET")] is modular_api_playbook_versions


def test_app_registers_modular_knowledge_routes() -> None:
    from apps.api.routes.knowledge_routes import (
        api_knowledge_item as modular_api_knowledge_item,
        api_knowledge_items as modular_api_knowledge_items,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/knowledge/items"] is modular_api_knowledge_items
    assert route_map["/api/knowledge/items/{item_id}"] is modular_api_knowledge_item


def test_app_registers_modular_settings_read_routes() -> None:
    from apps.api.routes.settings_read_routes import (
        api_settings_history as modular_api_settings_history,
        api_settings_status as modular_api_settings_status,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/settings/status"] is modular_api_settings_status
    assert route_map["/api/settings/history"] is modular_api_settings_history


def test_app_registers_modular_settings_write_routes() -> None:
    from apps.api.routes.settings_write_routes import (
        api_settings_reset_preferences as modular_api_settings_reset_preferences,
        api_settings_reset_secret as modular_api_settings_reset_secret,
        api_settings_reset_source as modular_api_settings_reset_source,
        api_settings_rollback_history_event as modular_api_settings_rollback_history_event,
        api_settings_update_preferences as modular_api_settings_update_preferences,
        api_settings_update_secret as modular_api_settings_update_secret,
        api_settings_update_source as modular_api_settings_update_source,
    )

    route_map = _route_method_endpoint_map()

    assert route_map[("/api/settings/preferences", "POST")] is modular_api_settings_update_preferences
    assert route_map[("/api/settings/preferences/reset", "POST")] is modular_api_settings_reset_preferences
    assert route_map[("/api/settings/sources/{source_key}", "POST")] is modular_api_settings_update_source
    assert route_map[("/api/settings/sources/{source_key}/reset", "POST")] is modular_api_settings_reset_source
    assert route_map[("/api/settings/secrets/{source_key}", "POST")] is modular_api_settings_update_secret
    assert route_map[("/api/settings/secrets/{source_key}/reset", "POST")] is modular_api_settings_reset_secret
    assert route_map[("/api/settings/history/{audit_id}/rollback", "POST")] is modular_api_settings_rollback_history_event


def test_app_registers_modular_jin10_report_routes() -> None:
    from apps.api.routes.jin10_report_routes import (
        api_jin10_daily_report as modular_api_jin10_daily_report,
        api_jin10_daily_report_latest as modular_api_jin10_daily_report_latest,
        api_jin10_report_bundle as modular_api_jin10_report_bundle,
        api_jin10_report_bundle_asset as modular_api_jin10_report_bundle_asset,
        api_jin10_report_bundle_latest as modular_api_jin10_report_bundle_latest,
        api_jin10_web_flash_briefs as modular_api_jin10_web_flash_briefs,
        api_jin10_web_flash_briefs_latest as modular_api_jin10_web_flash_briefs_latest,
        api_jin10_weekly_report as modular_api_jin10_weekly_report,
        api_jin10_weekly_report_latest as modular_api_jin10_weekly_report_latest,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/jin10/daily-report/latest"] is modular_api_jin10_daily_report_latest
    assert route_map["/api/jin10/daily-report"] is modular_api_jin10_daily_report
    assert route_map["/api/jin10/weekly-report/latest"] is modular_api_jin10_weekly_report_latest
    assert route_map["/api/jin10/weekly-report"] is modular_api_jin10_weekly_report
    assert route_map["/api/jin10/report-bundle/latest"] is modular_api_jin10_report_bundle_latest
    assert route_map["/api/jin10/report-bundle"] is modular_api_jin10_report_bundle
    assert route_map["/api/jin10/report-bundle/{date}/{run_id}/asset/{asset_path:path}"] is modular_api_jin10_report_bundle_asset
    assert route_map["/api/jin10/web-flash-briefs/latest"] is modular_api_jin10_web_flash_briefs_latest
    assert route_map["/api/jin10/web-flash-briefs"] is modular_api_jin10_web_flash_briefs


def test_app_registers_modular_premarket_routes() -> None:
    from apps.api.routes.premarket_routes import (
        api_premarket_launch_preflight as modular_api_premarket_launch_preflight,
        api_premarket_pipeline_contract as modular_api_premarket_pipeline_contract,
        api_premarket_pipeline_readiness as modular_api_premarket_pipeline_readiness,
        get_task as modular_get_task,
        get_task_logs as modular_get_task_logs,
        trigger_premarket as modular_trigger_premarket,
    )

    route_map = _route_endpoint_map()
    route_method_map = _route_method_endpoint_map()

    assert route_map["/api/pipelines/premarket/contract"] is modular_api_premarket_pipeline_contract
    assert route_map["/api/pipelines/premarket/readiness"] is modular_api_premarket_pipeline_readiness
    assert route_map["/api/tasks/premarket/preflight"] is modular_api_premarket_launch_preflight
    assert route_method_map[("/tasks/premarket", "POST")] is modular_trigger_premarket
    assert route_method_map[("/api/tasks/premarket", "POST")] is modular_trigger_premarket
    assert route_map["/tasks/{task_id}"] is modular_get_task
    assert route_map["/api/tasks/{task_id}"] is modular_get_task
    assert route_map["/tasks/{task_id}/logs"] is modular_get_task_logs
    assert route_map["/api/tasks/{task_id}/logs"] is modular_get_task_logs


def test_app_registers_modular_health_routes() -> None:
    from apps.api.routes.health_routes import health as modular_health

    route_map = _route_endpoint_map()

    assert route_map["/health"] is modular_health
    assert route_map["/api/health"] is modular_health
    assert "/api/memory/context" not in route_map


def test_app_registers_modular_agent_governance_read_routes() -> None:
    from apps.api.routes.agent_governance_read_routes import (
        api_agent_registry_detail as modular_api_agent_registry_detail,
        api_agents_registry as modular_api_agents_registry,
        api_prompt_evolution_latest as modular_api_prompt_evolution_latest,
        api_prompt_evolution_proposal as modular_api_prompt_evolution_proposal,
        api_prompt_versions_active as modular_api_prompt_versions_active,
        api_prompt_versions_by_agent as modular_api_prompt_versions_by_agent,
        api_prompt_versions_list as modular_api_prompt_versions_list,
    )

    route_map = _route_endpoint_map()
    route_method_map = _route_method_endpoint_map()

    assert route_map["/api/agents/registry"] is modular_api_agents_registry
    assert route_map["/api/agents/registry/{agent_id}"] is modular_api_agent_registry_detail
    assert route_map["/api/agents/prompts"] is modular_api_prompt_versions_list
    assert route_method_map[("/api/agents/prompts/{agent_id}", "GET")] is modular_api_prompt_versions_by_agent
    assert route_map["/api/agents/prompts/{agent_id}/active"] is modular_api_prompt_versions_active
    assert route_map["/api/agents/prompt-evolution/proposal/{agent_id}"] is modular_api_prompt_evolution_proposal
    assert route_map["/api/governance/prompt-evolution/latest"] is modular_api_prompt_evolution_latest


def test_app_registers_modular_system_evolution_routes() -> None:
    from apps.api.routes.system_evolution_routes import (
        api_system_evolution_latest as modular_api_system_evolution_latest,
        api_system_evolution_proposal_action as modular_api_system_evolution_proposal_action,
    )

    route_map = _route_endpoint_map()
    route_method_map = _route_method_endpoint_map()

    assert route_map["/api/governance/system-evolution/latest"] is modular_api_system_evolution_latest
    assert (
        route_method_map[("/api/governance/system-evolution/proposal/action", "POST")]
        is modular_api_system_evolution_proposal_action
    )


def test_app_registers_modular_processing_monitor_routes() -> None:
    from apps.api.routes.processing_monitor_routes import (
        api_processing_overview as modular_api_processing_overview,
        api_processing_trace as modular_api_processing_trace,
        api_processing_trace_by_event as modular_api_processing_trace_by_event,
        api_processing_trace_by_input as modular_api_processing_trace_by_input,
        api_processing_trace_by_mainline as modular_api_processing_trace_by_mainline,
        api_processing_trace_by_source_ref as modular_api_processing_trace_by_source_ref,
        api_processing_trace_by_transmission_chain as modular_api_processing_trace_by_transmission_chain,
    )

    route_map = _route_endpoint_map()

    assert route_map["/api/processing/overview"] is modular_api_processing_overview
    assert route_map["/api/processing/trace/{trace_id}"] is modular_api_processing_trace
    assert route_map["/api/processing/trace-by-event/{event_id}"] is modular_api_processing_trace_by_event
    assert route_map["/api/processing/trace-by-input/{input_id}"] is modular_api_processing_trace_by_input
    assert route_map["/api/processing/trace-by-source-ref/{source_ref:path}"] is modular_api_processing_trace_by_source_ref
    assert route_map["/api/processing/trace-by-mainline/{mainline}"] is modular_api_processing_trace_by_mainline
    assert route_map["/api/processing/trace-by-chain/{chain_id}"] is modular_api_processing_trace_by_transmission_chain


def test_app_registers_modular_agent_governance_write_routes() -> None:
    from apps.api.routes.agent_governance_write_routes import (
        api_prompt_evolution_release_action as modular_api_prompt_evolution_release_action,
        api_prompt_feedback_by_agent as modular_api_prompt_feedback_by_agent,
        api_prompt_feedback_create as modular_api_prompt_feedback_create,
        api_prompt_feedback_list as modular_api_prompt_feedback_list,
        api_prompt_versions_activate as modular_api_prompt_versions_activate,
        api_prompt_versions_create as modular_api_prompt_versions_create,
    )

    route_map = _route_endpoint_map()
    route_method_map = _route_method_endpoint_map()

    assert route_method_map[("/api/agents/prompts/{agent_id}", "POST")] is modular_api_prompt_versions_create
    assert route_method_map[("/api/agents/prompts/{agent_id}/activate", "PATCH")] is modular_api_prompt_versions_activate
    assert route_method_map[("/api/agents/feedback", "POST")] is modular_api_prompt_feedback_create
    assert route_map["/api/agents/feedback/{agent_id}"] is modular_api_prompt_feedback_by_agent
    assert route_map["/api/agents/feedback"] is modular_api_prompt_feedback_list
    assert (
        route_method_map[("/api/governance/prompt-evolution/release/action", "POST")]
        is modular_api_prompt_evolution_release_action
    )


def test_app_registers_modular_agent_analysis_read_routes() -> None:
    from apps.api.routes.agent_analysis_read_routes import (
        api_agent_analysis_by_date as modular_api_agent_analysis_by_date,
        api_agent_analysis_inspect as modular_api_agent_analysis_inspect,
    )

    route_map = _route_endpoint_map()

    assert "/api/agent-analysis/latest" not in route_map
    assert "/api/agent-analysis/synthesis/latest" not in route_map
    assert route_map["/api/agent-analysis"] is modular_api_agent_analysis_by_date
    assert route_map["/api/agent-analysis/inspect"] is modular_api_agent_analysis_inspect


def test_app_registers_modular_system_status_route() -> None:
    from apps.api.routes.system_status_routes import system_status as modular_system_status

    route_map = _route_endpoint_map()

    assert route_map["/dashboard/system-status"] is modular_system_status
