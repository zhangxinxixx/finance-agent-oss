"""Weekday morning candidate schedule. Stopped until an approved Canary enables it."""
import os

from dagster import DefaultScheduleStatus, RunRequest, SkipReason, schedule

from apps.worker.pipelines.gold_macro_daily_scheduled import research_slot
from dagster_finance.jobs.gold_macro_daily_job import gold_macro_daily_job


@schedule(job=gold_macro_daily_job, cron_schedule='0 10 * * 1-5', execution_timezone='Asia/Shanghai',
          name='gold_macro_daily_weekday_noon', description='黄金宏观早报 · 工作日北京时间 10:00', default_status=DefaultScheduleStatus.STOPPED)
def gold_macro_daily_weekday_noon(context):
    at = context.scheduled_execution_time
    try:
        cutoff, key = research_slot(at.isoformat() if at else '')
    except ValueError:
        return SkipReason('No valid weekday morning tick')
    paths = {key: os.environ.get('FINANCE_AGENT_MACRO_DAILY_' + key.upper())
             for key in ('storage_root', 'source_root', 'prior_report_root')}
    if not all(paths.values()):
        return SkipReason('Explicit macro daily directories are not configured')
    provider = os.environ.get('FINANCE_AGENT_MACRO_DAILY_PROVIDER')
    enabled = os.environ.get('FINANCE_AGENT_MACRO_DAILY_MODEL_AUTHORIZED') == '1'
    execution_mode = (os.environ.get('FINANCE_AGENT_MACRO_DAILY_EXECUTION_MODE') or 'api').strip().lower()
    if enabled and execution_mode == 'api' and not provider:
        return SkipReason('Authorized model provider is not configured')
    resource_config = {'enabled': enabled}
    if provider:
        resource_config['provider'] = provider
    if execution_mode == 'cli':
        resource_config['execution_mode'] = 'cli'
        cli_backend = os.environ.get('FINANCE_AGENT_MACRO_DAILY_CLI_BACKEND')
        if cli_backend:
            resource_config['cli_backend'] = cli_backend
        cli_model = os.environ.get('FINANCE_AGENT_MACRO_DAILY_CLI_MODEL')
        if cli_model:
            resource_config['cli_model'] = cli_model
        cli_effort = os.environ.get('FINANCE_AGENT_MACRO_DAILY_CLI_EFFORT')
        if cli_effort:
            resource_config['cli_effort'] = cli_effort
    return RunRequest(run_key=key, tags={'research_slot': key, 'scheduled_for': cutoff.isoformat()},
        run_config={'ops': {'gold_macro_daily_noon_op': {'config': {
            'scheduled_for': cutoff.isoformat(), 'use_warehouse_noon': True, **paths}}},
                    'resources': {'macro_daily_gateway': {'config': resource_config}}})
