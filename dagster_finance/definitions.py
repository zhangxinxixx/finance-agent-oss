"""Dagster definitions for the finance-agent pipeline.

Entry point for dagster-webserver. Defines all jobs, schedules, sensors,
and resources.
"""

from dagster import Definitions
from dagster_finance.jobs.intraday_plan_job import intraday_candidate_monitor_job, intraday_plan_batch_job
from dagster_finance.schedules.intraday_plan_schedule import (
    intraday_asia_open_schedule, intraday_bar_close_sensor, intraday_europe_pre_schedule,
    intraday_ny_pre_schedule, intraday_ny_morning_review_schedule,
)
from dagster_finance.jobs import news_refresh_job
from dagster_finance.schedules import news_refresh_4h
from dagster_finance.jobs.gold_macro_daily_job import gold_macro_daily_job
from dagster_finance.jobs.gold_macro_weekly_job import gold_macro_weekly_job
from dagster_finance.schedules.gold_macro_weekly_schedule import gold_macro_weekly_sunday
from dagster_finance.jobs.market_risk_weekly_job import market_risk_weekly_job
from dagster_finance.schedules.market_risk_weekly_schedule import market_risk_weekly_sunday
from dagster_finance.jobs.gold_perp_job import binance_gold_perp_1m, bybit_gold_perp_hourly, gold_perp_ingestion_job
from dagster_finance.schedules.gold_macro_daily_schedule import gold_macro_daily_weekday_noon

from dagster_finance.jobs.automation_orchestration_job import automation_orchestration_job
from dagster_finance.jobs.data_quality_job import data_quality_monitor_job
from dagster_finance.jobs.premarket_job import premarket_job
from dagster_finance.jobs.xauusd_shadow_job import xauusd_shadow_summary_job
from dagster_finance.schedules.automation_orchestration_schedule import (
    automation_event_sla_schedule,
    automation_hourly_schedule,
    automation_notification_retry_schedule,
    automation_pre_analysis_schedule,
)
from dagster_finance.schedules.afternoon_analysis_schedule import daily_afternoon_analysis_schedule
from dagster_finance.schedules.data_quality_schedule import data_quality_monitor_daily_schedule
from dagster_finance.schedules.premarket_schedule import premarket_daily_schedule
from dagster_finance.schedules.xauusd_shadow_schedule import xauusd_shadow_summary_daily_schedule
from dagster_finance.resources.db import DbSessionResource
from dagster_finance.jobs.fedwatch_job import fedwatch_refresh_job
from dagster_finance.jobs.fomc_brief_job import fomc_brief_job
from dagster_finance.schedules.fomc_brief_schedule import fomc_brief_watch
from dagster_finance.schedules.fedwatch_schedule import fedwatch_free_schedule
from dagster_finance.jobs.cme_settlement_job import cme_settlement_job
from dagster_finance.jobs.daily_analysis_followup_job import daily_analysis_followup_job
from dagster_finance.schedules.cme_settlement_schedule import cme_settlement_schedule
from dagster_finance.jobs.warehouse_maintenance_job import warehouse_maintenance_job
from dagster_finance.schedules.warehouse_maintenance_schedule import warehouse_maintenance_schedule
from dagster_finance.jobs.market_odds_job import market_odds_refresh_job
from dagster_finance.schedules.market_odds_schedule import market_odds_polymarket_schedule


defs = Definitions(
    jobs=[
        intraday_plan_batch_job,
        intraday_candidate_monitor_job,
        news_refresh_job,
        premarket_job,
        automation_orchestration_job,
        data_quality_monitor_job,
        xauusd_shadow_summary_job,
        fedwatch_refresh_job,
        fomc_brief_job,
        cme_settlement_job,
        warehouse_maintenance_job,
        daily_analysis_followup_job,
        gold_macro_daily_job,
        gold_macro_weekly_job,
        market_risk_weekly_job,
        gold_perp_ingestion_job,
        market_odds_refresh_job,
    ],
    sensors=[intraday_bar_close_sensor],
    schedules=[
        intraday_asia_open_schedule,
        intraday_europe_pre_schedule,
        intraday_ny_pre_schedule,
        intraday_ny_morning_review_schedule,
        binance_gold_perp_1m,
        bybit_gold_perp_hourly,
        news_refresh_4h,
        gold_macro_daily_weekday_noon,
        gold_macro_weekly_sunday,
        market_risk_weekly_sunday,
        warehouse_maintenance_schedule,
        cme_settlement_schedule,
        fedwatch_free_schedule,
        fomc_brief_watch,
        premarket_daily_schedule,
        daily_afternoon_analysis_schedule,
        data_quality_monitor_daily_schedule,
        automation_hourly_schedule,
        automation_event_sla_schedule,
        automation_pre_analysis_schedule,
        automation_notification_retry_schedule,
        xauusd_shadow_summary_daily_schedule,
        market_odds_polymarket_schedule,
    ],
    resources={
        "db_session": DbSessionResource(),
    },
)
