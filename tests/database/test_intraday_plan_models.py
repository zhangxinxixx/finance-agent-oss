from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config
from database.models import (
    AnalysisBase,
    IntradayOpportunity,
    IntradayPlanBase,
    IntradayPlanBatch,
    IntradaySimulatedPosition,
    IntradayVisibilitySnapshot,
    MarketCandle,
)
from database.queries import intraday_plan as repo


DAY = date(2026, 12, 7)
ASSET = "XAUUSD"
AS_OF = datetime(2026, 12, 7, 8, 30, tzinfo=timezone(timedelta(hours=8)))
MODELS = (IntradayPlanBatch, IntradayOpportunity, IntradaySimulatedPosition, IntradayVisibilitySnapshot)
CANDLE_INDEX = "ix_market_candle_asset_timeframe_open_time"
PARENT = "20261128_0038"


def batch(**changes):
    return (
        dict(
            batch_id="batch-1",
            asset=ASSET,
            strategy_day=DAY,
            sequence_no=1,
            slot_code="ASIA_OPEN",
            as_of=AS_OF,
            macro_bias="BULLISH",
            h4_trend="UP",
            h1_regime="TREND",
            allowed_direction="LONG",
            previous_settlement_json={},
            option_map_json={},
            decision_card_json={"playbooks": []},
            input_manifest_hash="a" * 64,
        )
        | changes
    )


def opportunity(**changes):
    return (
        dict(
            opportunity_id="opp-1",
            asset=ASSET,
            strategy_day=DAY,
            anchor_zone_id="zone-1",
            direction="LONG",
            role_rank="primary",
            primary_strategy="S2",
            lifecycle_status="WAITING_15M",
            entry_zone_low=Decimal("3608.01"),
            entry_zone_high=Decimal("3612.00"),
            worst_acceptable_price=Decimal("3612.00"),
            stop_price=Decimal("3595.00"),
            tp1_price=Decimal("3640.00"),
            planned_rr_at_mid=Decimal("2.00"),
            planned_rr_at_worst=Decimal("1.65"),
            valid_until=AS_OF + timedelta(hours=12),
            invalidation_rule_json={"timeframe": "1h"},
            created_batch_id="batch-1",
            last_updated_batch_id="batch-1",
        )
        | changes
    )


def position(**changes):
    return (
        dict(
            position_id="pos-1",
            opportunity_id="opp-1",
            asset=ASSET,
            strategy_day=DAY,
            direction="LONG",
            status="OPEN",
            entry_price=Decimal("3610.09"),
            opened_at=AS_OF,
            initial_stop_price=Decimal("3595.00"),
            current_stop_price=Decimal("3595.00"),
            tp1_price=Decimal("3640.00"),
        )
        | changes
    )


def snapshot(**changes):
    return (
        dict(
            snapshot_key="vis-1",
            asset=ASSET,
            strategy_day=DAY,
            batch_id="batch-1",
            as_of=AS_OF,
            visibility_kind="BATCH",
            macro_visibility_json={"as_of": AS_OF.isoformat()},
            cme_visibility_json={"edition": "PRELIMINARY"},
            market_bars_hash_json={"5m": "b" * 64},
            input_manifest_hash="a" * 64,
        )
        | changes
    )


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    AnalysisBase.metadata.create_all(engine)
    IntradayPlanBase.metadata.create_all(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def assert_schema(engine, *, check_candle_index: bool = True):
    inspector = inspect(engine)
    for model in MODELS:
        table = model.__table__
        columns = inspector.get_columns(table.name)
        assert [(c["name"], str(c["type"]), c["nullable"]) for c in columns] == [
            (c.name, str(c.type.compile(dialect=engine.dialect)), c.nullable) for c in table.columns
        ]
        assert inspector.get_pk_constraint(table.name)["constrained_columns"] == list(table.primary_key.columns.keys())
        assert {i["name"]: i["column_names"] for i in inspector.get_indexes(table.name)} == {
            i.name: list(i.columns.keys()) for i in table.indexes
        }
    assert {tuple(k["column_names"]) for k in inspector.get_unique_constraints("intraday_plan_batches")} == {
        ("batch_id",),
        ("asset", "strategy_day", "sequence_no"),
    }
    assert [k["column_names"] for k in inspector.get_unique_constraints("intraday_simulated_positions")] == [
        ["opportunity_id"],
    ]
    if check_candle_index:
        candle_indexes = {i["name"]: i["column_names"] for i in inspector.get_indexes("market_candles")}
        assert candle_indexes[CANDLE_INDEX] == ["asset", "timeframe", "open_time"]


def test_schema_registration(session):
    from database.migrations.env import target_metadata

    assert IntradayPlanBase.metadata in target_metadata
    assert_schema(session.get_bind(), check_candle_index=False)


def test_migration_round_trip(tmp_path):
    url = f"sqlite:///{tmp_path / 'roundtrip.db'}"
    config = build_alembic_config(url)
    script = ScriptDirectory.from_config(config)
    assert len(script.get_heads()) == 1
    (migration,) = (rev for rev in script.walk_revisions() if rev.path.endswith("_intraday_plan_v1.py"))
    assert migration.down_revision == PARENT
    engine = create_engine(url)
    command.upgrade(config, migration.revision)
    assert_schema(engine)

    with Session(engine) as db, db.begin():
        for candle_id in ("a", "b"):
            db.add(
                MarketCandle(
                    id=candle_id,
                    asset=ASSET,
                    timeframe="5m",
                    open_time=AS_OF,
                    open=1,
                    high=2,
                    low=1,
                    close=2,
                    source=candle_id,
                )
            )

    command.downgrade(config, PARENT)
    inspector = inspect(engine)
    assert all(not inspector.has_table(m.__tablename__) for m in MODELS)
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PARENT
        assert connection.scalars(text("SELECT id FROM market_candles ORDER BY id")).all() == ["a", "b"]

    # This time 0039 must supply all DDL itself, as on a historical 0038 database.
    command.upgrade(config, migration.revision)
    assert_schema(engine)
    with engine.connect() as connection:
        query = (
            "SELECT id FROM market_candles WHERE asset='XAUUSD' AND timeframe='5m' "
            "ORDER BY open_time DESC LIMIT 1"
        )
        assert len(connection.scalars(text(query)).all()) == 1
        plan = connection.execute(text("EXPLAIN QUERY PLAN " + query)).all()
        assert CANDLE_INDEX in str(plan) and "TEMP B-TREE" not in str(plan)
    with Session(engine) as db, db.begin():
        repo.record_intraday_visibility_snapshot(db, **snapshot())
    with pytest.raises(RuntimeError, match="Cannot discard recorded intraday history"):
        command.downgrade(config, PARENT)
    with Session(engine) as db:
        assert db.get(IntradayVisibilitySnapshot, "vis-1").cme_visibility_json == {"edition": "PRELIMINARY"}
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == migration.revision
    engine.dispose()


def test_frozen_batches_and_day_timeline(session):
    assert repo.get_latest_intraday_plan_batch(session, ASSET) is None
    row = repo.upsert_intraday_plan_batch(session, **batch(cme_sync_basis=Decimal("-17.23")))
    assert row.cme_sync_basis == Decimal("-17.23") and row.intraday_range_extended is False
    retry = repo.upsert_intraday_plan_batch(
        session, **batch(cme_sync_basis=Decimal("-17.23"), as_of=AS_OF.astimezone(UTC))
    )
    assert retry.id == row.id
    with pytest.raises(ValueError, match="decision_card_json"):
        repo.upsert_intraday_plan_batch(session, **batch(decision_card_json={"changed": True}))
    with pytest.raises(IntegrityError), session.begin_nested():
        repo.upsert_intraday_plan_batch(session, **batch(batch_id="duplicate-sequence"))
    repo.upsert_intraday_plan_batch(session, **batch(batch_id="later", sequence_no=2))
    tomorrow = DAY + timedelta(days=1)
    repo.upsert_intraday_plan_batch(
        session, **batch(batch_id="tomorrow", strategy_day=tomorrow, as_of=AS_OF + timedelta(days=1))
    )
    repo.upsert_intraday_plan_batch(session, **batch(batch_id="other", asset="OTHER"))
    assert [b.batch_id for b in repo.list_intraday_plan_batches_by_day(session, ASSET, DAY)] == ["batch-1", "later"]
    assert repo.get_latest_intraday_plan_batch(session, ASSET, DAY).batch_id == "later"
    assert repo.get_latest_intraday_plan_batch(session, ASSET).batch_id == "tomorrow"


def test_opportunity_lifecycle_and_precision(session):
    row = repo.upsert_intraday_opportunity(session, **opportunity())
    assert str(row.estimated_cost_usd) == "0.00"
    assert repo.list_active_intraday_opportunities(session, ASSET, DAY) == [row]
    repo.upsert_intraday_opportunity(
        session,
        **opportunity(
            lifecycle_status="ARMED_WAITING_5M",
            last_updated_batch_id="batch-2",
            confirm_15m_closed_at=AS_OF,
        ),
    )
    repo.upsert_intraday_opportunity(
        session, **opportunity(opportunity_id="other", strategy_day=DAY - timedelta(days=1))
    )
    assert repo.list_active_intraday_opportunities(session, ASSET, DAY) == [row]
    repo.upsert_intraday_opportunity(
        session,
        **opportunity(
            lifecycle_status="TRIGGERED",
            last_updated_batch_id="batch-2",
            trigger_reference_price=Decimal("3610.09"),
        ),
    )
    assert repo.list_active_intraday_opportunities(session, ASSET, DAY) == []
    session.expire_all()
    assert repo.list_intraday_opportunities_by_day(session, ASSET, DAY) == [row]
    assert (row.created_batch_id, row.last_updated_batch_id, row.lifecycle_status) == (
        "batch-1",
        "batch-2",
        "TRIGGERED",
    )
    assert (row.entry_zone_low, row.planned_rr_at_worst, row.trigger_reference_price) == (
        Decimal("3608.01"),
        Decimal("1.65"),
        Decimal("3610.09"),
    )


def test_position_initial_r_and_manual_journal(session):
    row = repo.upsert_intraday_simulated_position(session, **position())
    assert str(row.remaining_weight) == "1.00" and str(row.realized_r) == "0.000"
    assert repo.get_open_intraday_positions(session, ASSET, DAY) == [row]
    with pytest.raises(IntegrityError), session.begin_nested():
        repo.upsert_intraday_simulated_position(session, **position(position_id="duplicate-opportunity"))
    with pytest.raises(ValueError, match="initial_stop_price"):
        repo.upsert_intraday_simulated_position(session, **position(initial_stop_price=Decimal("3610.09")))
    journal = {"actual_fill": "3611.00"}
    assert repo.update_manual_fill_journal(session, row.position_id, journal).manual_fill_json == journal
    assert repo.update_manual_fill_journal(session, "unknown", journal) is None
    repo.upsert_intraday_simulated_position(
        session,
        **position(
            status="TRAILING_AFTER_TP1",
            remaining_weight=Decimal("0.50"),
            realized_r=Decimal("0.995"),
            current_stop_price=Decimal("3612.05"),
            tp1_hit_at=AS_OF + timedelta(hours=1),
        ),
    )
    session.expire_all()
    assert repo.get_open_intraday_positions(session, ASSET) == [row]
    assert row.manual_fill_json == journal
    assert (row.entry_price, row.initial_stop_price, row.current_stop_price, row.remaining_weight, row.realized_r) == (
        Decimal("3610.09"),
        Decimal("3595.00"),
        Decimal("3612.05"),
        Decimal("0.50"),
        Decimal("0.995"),
    )
    repo.upsert_intraday_simulated_position(session, **position(status="CLOSED_BY_TRAIL", remaining_weight=0))
    assert repo.get_open_intraday_positions(session, ASSET) == []


def test_visibility_immutable_retries_and_rollback(session):
    later = repo.record_intraday_visibility_snapshot(
        session,
        **snapshot(
            snapshot_key="vis-2",
            as_of=AS_OF + timedelta(hours=2),
            cme_visibility_json={"edition": "FINAL"},
        ),
    )
    early = repo.record_intraday_visibility_snapshot(session, **snapshot())
    assert repo.record_intraday_visibility_snapshot(session, **snapshot()) is early
    with pytest.raises(ValueError, match="cme_visibility_json"):
        repo.record_intraday_visibility_snapshot(session, **snapshot(cme_visibility_json={"edition": "FINAL"}))
    assert early.cme_visibility_json == {"edition": "PRELIMINARY"}
    assert repo.list_visibility_snapshots_by_day(session, ASSET, DAY) == [early, later]
    assert repo.list_visibility_snapshots_by_day(session, "OTHER", DAY) == []
    repo.upsert_intraday_plan_batch(session, **batch())
    repo.upsert_intraday_opportunity(session, **opportunity())
    repo.upsert_intraday_simulated_position(session, **position())
    repo.update_manual_fill_journal(session, "pos-1", {"manual": True})
    session.rollback()
    for model in MODELS:
        assert session.scalars(select(model)).all() == []
