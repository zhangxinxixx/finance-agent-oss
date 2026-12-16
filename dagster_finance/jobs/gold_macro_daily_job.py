"""Bounded macro daily in the existing Dagster control plane; no collection."""
import os
from pathlib import Path

from dagster import Config, Field, String, Bool, job, op, resource

from apps.worker.pipelines.gold_macro_daily_scheduled import run_scheduled_gold_macro_daily
from dagster_finance.resources.db import DbSessionResource


class MacroDailyNoonConfig(Config):
    scheduled_for: str
    storage_root: str
    source_root: str
    prior_report_root: str
    recover: bool = False
    use_warehouse_noon: bool = False


@resource(config_schema={
    'enabled': Field(Bool, default_value=False),
    'provider': Field(String, is_required=False),
    'execution_mode': Field(String, default_value='api'),
    'cli_backend': Field(String, default_value='codex'),
    'cli_model': Field(String, is_required=False),
    'cli_effort': Field(String, is_required=False),
})
def macro_daily_gateway(context):
    if not context.resource_config['enabled']:
        return None
    execution_mode = str(context.resource_config.get('execution_mode') or 'api').strip().lower()
    if execution_mode == 'cli':
        from apps.llm.cli_runner import CLISessionConfig, CLISessionGateway
        storage_root = os.environ.get('FINANCE_AGENT_MACRO_DAILY_STORAGE_ROOT')
        bundle_root = Path(storage_root) / 'outputs' / 'gold_macro_daily_cli_sessions' if storage_root else None
        return CLISessionGateway(
            CLISessionConfig.for_report(
                backend=str(context.resource_config.get('cli_backend') or 'codex'),
                model=context.resource_config.get('cli_model') or None,
                reasoning_effort=context.resource_config.get('cli_effort') or None,
                bundle_root=bundle_root,
            )
        )
    from apps.llm.gateway import LLMGateway
    provider = context.resource_config.get('provider')
    if not provider:
        raise ValueError('macro_daily_requires_explicit_configured_provider')
    return LLMGateway.for_report(provider)


@op(required_resource_keys={'db_session', 'macro_daily_gateway'})
def gold_macro_daily_noon_op(context, config: MacroDailyNoonConfig):
    result = run_scheduled_gold_macro_daily(context.resources.db_session,
        scheduled_for=config.scheduled_for, source_root=Path(config.source_root),
        storage_root=Path(config.storage_root), prior_report_root=Path(config.prior_report_root),
        gateway=context.resources.macro_daily_gateway, recover=config.recover,
        use_warehouse_noon=config.use_warehouse_noon)
    context.add_output_metadata({'report_status': result['status'], 'publish_allowed': False,
                                 'report_id': result.get('report_id', 'none')})
    if result['status'] != 'generated':
        context.log.warning('Macro daily blocked: %s', result)
    else:
        context.log.info('Macro daily result: %s', result)
    return result


@job(resource_defs={'macro_daily_gateway': macro_daily_gateway, 'db_session': DbSessionResource()},
     tags={'pipeline': 'gold_macro_daily', 'publication': 'candidate'})
def gold_macro_daily_job():
    gold_macro_daily_noon_op()
