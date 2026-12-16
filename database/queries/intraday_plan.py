"""Intraday plan storage. Writers take full rows as keywords; the caller owns the transaction."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import Numeric, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from database.models.intraday_plan import (
    IntradayOpportunity,
    IntradayPlanBatch,
    IntradaySimulatedPosition,
    IntradayVisibilitySnapshot,
)


def _store(session, model, key, values, *, mutable=()):
    """Insert once by business key, then reconcile a concurrent insert or retry."""
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[session.get_bind().dialect.name]
    for field, value in values.items():
        if isinstance(value, datetime):
            if value.utcoffset() is None:
                raise ValueError(f"{field} requires a timezone-aware timestamp")
            values[field] = value.astimezone(UTC)
        elif value is not None and isinstance(model.__table__.c[field].type, Numeric):
            values[field] = Decimal(str(value))

    stmt = insert(model).values(**values).on_conflict_do_nothing(index_elements=[key])
    inserted = session.scalar(stmt.returning(model))
    if inserted is not None:
        return inserted

    row = session.scalars(
        select(model).where(key == values[key.key]).with_for_update().execution_options(populate_existing=True)
    ).one()
    changes = {}
    for field, value in values.items():
        saved = getattr(row, field)
        if isinstance(saved, datetime) and saved.tzinfo is None:
            saved = saved.replace(tzinfo=UTC)  # SQLite returns stored UTC without its offset.
        if saved == value:
            continue
        if field not in mutable:
            raise ValueError(f"{model.__tablename__} {values[key.key]} conflicts on immutable field {field}")
        changes[field] = value
    for field, value in changes.items():
        setattr(row, field, value)
    session.flush()
    return row


def upsert_intraday_plan_batch(session: Session, **values) -> IntradayPlanBatch:
    """Freeze one batch; a retry must agree with the stored decision."""
    return _store(session, IntradayPlanBatch, IntradayPlanBatch.batch_id, values)


def get_latest_intraday_plan_batch(
    session: Session,
    asset: str,
    strategy_day: date | None = None,
) -> IntradayPlanBatch | None:
    batch = IntradayPlanBatch
    query = select(batch).where(batch.asset == asset)
    if strategy_day is not None:
        query = query.where(batch.strategy_day == strategy_day)
    return session.scalar(
        query.order_by(batch.strategy_day.desc(), batch.as_of.desc(), batch.sequence_no.desc()).limit(1)
    )


def list_intraday_plan_batches_by_day(session: Session, asset: str, strategy_day: date) -> list[IntradayPlanBatch]:
    batch = IntradayPlanBatch
    return list(
        session.scalars(
            select(batch)
            .where(
                batch.asset == asset,
                batch.strategy_day == strategy_day,
            )
            .order_by(batch.sequence_no)
        )
    )


def upsert_intraday_opportunity(session: Session, **values) -> IntradayOpportunity:
    return _store(
        session,
        IntradayOpportunity,
        IntradayOpportunity.opportunity_id,
        values,
        mutable=(
            "role_rank",
            "primary_strategy",
            "confirmation_strategy",
            "lifecycle_status",
            "entry_zone_low",
            "entry_zone_high",
            "worst_acceptable_price",
            "stop_price",
            "tp1_price",
            "tp2_price",
            "estimated_cost_usd",
            "planned_rr_at_mid",
            "planned_rr_at_worst",
            "confirm_15m_closed_at",
            "trigger_5m_closed_at",
            "trigger_reference_price",
            "valid_until",
            "invalidation_rule_json",
            "last_updated_batch_id",
        ),
    )


def _day_opportunities(asset: str, strategy_day: date):
    opp = IntradayOpportunity
    return (
        select(opp)
        .where(opp.asset == asset, opp.strategy_day == strategy_day)
        .order_by(
            opp.role_rank,
            opp.opportunity_id,
        )
    )


def list_intraday_opportunities_by_day(session: Session, asset: str, strategy_day: date) -> list[IntradayOpportunity]:
    return list(session.scalars(_day_opportunities(asset, strategy_day)))


def list_active_intraday_opportunities(session: Session, asset: str, strategy_day: date) -> list[IntradayOpportunity]:
    query = _day_opportunities(asset, strategy_day).where(
        IntradayOpportunity.lifecycle_status.in_(("WAITING_15M", "ARMED_WAITING_5M"))
    )
    return list(session.scalars(query))


def upsert_intraday_simulated_position(session: Session, **values) -> IntradaySimulatedPosition:
    """Carry a position between slots while preserving its opening terms and manual journal."""
    return _store(
        session,
        IntradaySimulatedPosition,
        IntradaySimulatedPosition.position_id,
        values,
        mutable=(
            "status",
            "current_stop_price",
            "tp1_hit_at",
            "remaining_weight",
            "realized_r",
        ),
    )


def get_open_intraday_positions(
    session: Session,
    asset: str,
    strategy_day: date | None = None,
) -> list[IntradaySimulatedPosition]:
    position = IntradaySimulatedPosition
    query = select(position).where(position.asset == asset, position.status.in_(("OPEN", "TRAILING_AFTER_TP1")))
    if strategy_day is not None:
        query = query.where(position.strategy_day == strategy_day)
    return list(session.scalars(query.order_by(position.opened_at, position.position_id)))


def update_manual_fill_journal(
    session: Session,
    position_id: str,
    manual_fill_json: dict,
) -> IntradaySimulatedPosition | None:
    """Update only the manual journal of an existing position."""
    model = IntradaySimulatedPosition
    stmt = update(model).where(model.position_id == position_id).values(manual_fill_json=manual_fill_json)
    return session.scalar(stmt.returning(model).execution_options(populate_existing=True))


def record_intraday_visibility_snapshot(session: Session, **values) -> IntradayVisibilitySnapshot:
    """Freeze the evidence actually visible at the cutoff, including its bulletin edition."""
    return _store(session, IntradayVisibilitySnapshot, IntradayVisibilitySnapshot.snapshot_key, values)


def list_visibility_snapshots_by_day(
    session: Session, asset: str, strategy_day: date
) -> list[IntradayVisibilitySnapshot]:
    snapshot = IntradayVisibilitySnapshot
    return list(
        session.scalars(
            select(snapshot)
            .where(
                snapshot.asset == asset,
                snapshot.strategy_day == strategy_day,
            )
            .order_by(snapshot.as_of, snapshot.snapshot_key)
        )
    )
