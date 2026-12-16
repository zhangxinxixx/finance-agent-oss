"""Verify published database history survives the current warehouse release."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import Text, create_engine, inspect, select, text
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url

from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.warehouse_research_market import ResearchMarketBatch, ResearchMarketChartSeries


@pytest.fixture
def isolated_postgres():
    value = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not value:
        pytest.skip("ANALYSIS_MEMORY_POSTGRES_URL is required for PostgreSQL migration checks")
    url = make_url(value)
    assert url.get_backend_name() == "postgresql"
    schema = f"public_upgrade_ci_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    engine = create_engine(target)
    try:
        yield engine, build_alembic_config(target.render_as_string(hide_password=False))
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


def test_fresh_postgres_has_single_head_and_current_warehouse(isolated_postgres):
    engine, config = isolated_postgres
    command.upgrade(config, "head")
    assert {
        "analysis_snapshots", "analysis_states", "analysis_state_heads", "canary_approvals",
        "canary_attempts", "task_runs", "dwh_fact_macro", "dwh_fact_candle",
        "cme_observation_version", "cme_observation_open_interest", "cme_observation_document",
    } <= set(inspect(engine).get_table_names())
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all() == [
            get_repository_alembic_head()
        ]
    command.upgrade(config, "head")


@pytest.mark.parametrize("previous_revision", ["20260728_0005", "20261010_0013"])
def test_public_and_warehouse_heads_upgrade_without_losing_records(isolated_postgres, previous_revision):
    engine, config = isolated_postgres
    command.upgrade(config, previous_revision)
    historical_state = previous_revision == "20260728_0005"
    if historical_state:
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO analysis_states "
                "(id, schema_version, asset, state_scope, as_of, task_run_id, quality_gate_action, "
                "publish_allowed, accepted_output_source, input_snapshot_ids, source_refs, "
                "evidence_cursors, payload, content_hash) VALUES "
                "('historical-state', '1.1', 'XAUUSD', 'daily_close', '2026-07-28 00:00:00+00', "
                "'historical-run', 'manual_review', false, 'none', '{}'::jsonb, '[]'::jsonb, "
                "'{}'::jsonb, '{\"asset\":\"XAUUSD\"}'::jsonb, :content_hash)"
            ), {"content_hash": "a" * 64})
            connection.execute(text(
                "INSERT INTO analysis_state_heads "
                "(id, asset, state_scope, canonical_state_id, version) VALUES "
                "('historical-head', 'XAUUSD', 'daily_close', 'historical-state', 7)"
            ))
        with engine.connect() as connection:
            before = connection.execute(text(
                "SELECT id, payload::text, content_hash FROM analysis_states WHERE id='historical-state'"
            )).one()
    else:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO dwh_dim_source (source_key) VALUES ('historical-fred')"))
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        if historical_state:
            after = connection.execute(text(
                "SELECT id, payload::text, content_hash FROM analysis_states WHERE id='historical-state'"
            )).one()
            assert after == before
            assert connection.scalar(text(
                "SELECT version FROM analysis_state_heads WHERE id='historical-head'"
            )) == 7
        else:
            assert connection.scalar(text(
                "SELECT source_key FROM dwh_dim_source WHERE source_key='historical-fred'"
            )) == "historical-fred"


def _store_calendar(engine, value):
    with Session(engine) as session:
        batch = ResearchMarketBatch(
            run_id="migration-preserved-run", kind="cross_asset", content_sha256="a" * 64,
            audit_task_run_id="migration-preserved-run", audit_task_step_id="collect",
            **{column.name: False for column in ResearchMarketBatch.__table__.c
               if column.name.startswith("has_")},
        )
        session.add(batch)
        session.flush()
        series = ResearchMarketChartSeries(
            batch_id=batch.id, collection_key="chart_series", ordinal=0, ticker="OANDA:XAUUSD",
            status="available", resolution_seconds=900, has_metadata=True, provider_session=value,
        )
        session.add(series)
        session.commit()
        return series.id


@pytest.mark.parametrize("prior", ["20261012_0014", "20261021_0015", "20261025_0021"])
def test_existing_branch_upgrades_to_single_head_without_rewriting_data(isolated_postgres, prior):
    engine, config = isolated_postgres
    command.upgrade(config, prior)
    calendar = "1700-1600:1234567;" * (30 if prior == "20261021_0015" else 1)
    series_id = _store_calendar(engine, calendar)
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert list(connection.scalars(text("SELECT version_num FROM alembic_version"))) == [get_repository_alembic_head()]
        assert connection.scalar(select(ResearchMarketChartSeries.provider_session).where(
            ResearchMarketChartSeries.id == series_id)) == calendar
    column = next(c for c in inspect(engine).get_columns("dwh_research_market_chart_series")
                  if c["name"] == "provider_session")
    assert isinstance(column["type"], Text)
    assert {"cme_serving_document", "cme_result_version", "cme_total_check"} <= set(inspect(engine).get_table_names())
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_revision("20261025_0021").down_revision == "20261024_0015"
    assert scripts.get_revision("20261021_0015").down_revision == "20261012_0014"


def test_long_deployed_calendar_refuses_lossy_downgrade_atomically(isolated_postgres):
    engine, config = isolated_postgres
    command.upgrade(config, "20261021_0015")
    calendar = "1700-1600:1234567;" * 30
    series_id = _store_calendar(engine, calendar)
    command.upgrade(config, "head")
    with pytest.raises(RuntimeError, match="Cannot shrink TradingView provider sessions"):
        command.downgrade(config, "20261012_0014")
    with engine.connect() as connection:
        assert list(connection.scalars(text("SELECT version_num FROM alembic_version"))) == [get_repository_alembic_head()]
        assert connection.scalar(select(ResearchMarketChartSeries.provider_session).where(
            ResearchMarketChartSeries.id == series_id)) == calendar
    assert "cme_result_version" in inspect(engine).get_table_names()
