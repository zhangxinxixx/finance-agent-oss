"""Frozen intraday decisions, cross-slot ledgers and point-in-time evidence."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Boolean, Date, DateTime, Index, Integer, Numeric, String, UniqueConstraint, false, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .analysis import JSONB_COMPAT


class IntradayPlanBase(DeclarativeBase):
    """Dedicated declarative base for intraday plan tables managed by 0039+."""


class IntradayPlanBatch(IntradayPlanBase):
    __tablename__ = "intraday_plan_batches"
    __table_args__ = (
        UniqueConstraint("asset", "strategy_day", "sequence_no", name="uq_intraday_batch_day_sequence"),
        Index("ix_intraday_batch_day_as_of", "asset", "strategy_day", "as_of"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    batch_id: Mapped[str] = mapped_column(String(96), unique=True)
    asset: Mapped[str] = mapped_column(String(16))
    strategy_day: Mapped[date] = mapped_column(Date)
    sequence_no: Mapped[int] = mapped_column(Integer)
    slot_code: Mapped[str] = mapped_column(String(32))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    macro_bias: Mapped[str] = mapped_column(String(24))
    h4_trend: Mapped[str] = mapped_column(String(24))
    h1_regime: Mapped[str] = mapped_column(String(32))
    h1_protection_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    h1_recovery_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    allowed_direction: Mapped[str] = mapped_column(String(24))
    cme_trade_date: Mapped[date | None] = mapped_column(Date)
    cme_edition: Mapped[str | None] = mapped_column(String(16))
    cme_sync_basis: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    intraday_range_extended: Mapped[bool] = mapped_column(Boolean, server_default=false())
    previous_settlement_json: Mapped[dict] = mapped_column(JSONB_COMPAT)
    option_map_json: Mapped[dict] = mapped_column(JSONB_COMPAT)
    decision_card_json: Mapped[dict] = mapped_column(JSONB_COMPAT)
    input_manifest_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IntradayOpportunity(IntradayPlanBase):
    __tablename__ = "intraday_opportunities"
    __table_args__ = (
        Index("ix_intraday_opportunity_day_status", "asset", "strategy_day", "lifecycle_status"),
        Index("ix_intraday_opportunity_created_batch", "created_batch_id"),
    )

    opportunity_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    asset: Mapped[str] = mapped_column(String(16))
    strategy_day: Mapped[date] = mapped_column(Date)
    anchor_zone_id: Mapped[str] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(16))
    role_rank: Mapped[str] = mapped_column(String(16))
    primary_strategy: Mapped[str] = mapped_column(String(8))
    confirmation_strategy: Mapped[str | None] = mapped_column(String(8))
    lifecycle_status: Mapped[str] = mapped_column(String(40))
    entry_zone_low: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    entry_zone_high: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    worst_acceptable_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    stop_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    tp1_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    tp2_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Numeric(8, 2), server_default="0.00")
    planned_rr_at_mid: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    planned_rr_at_worst: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    confirm_15m_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger_5m_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger_reference_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    invalidation_rule_json: Mapped[dict] = mapped_column(JSONB_COMPAT)
    created_batch_id: Mapped[str] = mapped_column(String(96))
    last_updated_batch_id: Mapped[str] = mapped_column(String(96))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class IntradaySimulatedPosition(IntradayPlanBase):
    __tablename__ = "intraday_simulated_positions"
    __table_args__ = (Index("ix_intraday_position_day_status", "asset", "strategy_day", "status"),)

    position_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    opportunity_id: Mapped[str] = mapped_column(String(64), unique=True)
    asset: Mapped[str] = mapped_column(String(16))
    strategy_day: Mapped[date] = mapped_column(Date)
    direction: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32))
    entry_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    initial_stop_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    current_stop_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    tp1_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    tp2_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    tp1_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    remaining_weight: Mapped[Decimal] = mapped_column(Numeric(4, 2), server_default="1.00")
    realized_r: Mapped[Decimal] = mapped_column(Numeric(8, 3), server_default="0.000")
    manual_fill_json: Mapped[dict | None] = mapped_column(JSONB_COMPAT)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class IntradayVisibilitySnapshot(IntradayPlanBase):
    __tablename__ = "intraday_visibility_snapshots"
    __table_args__ = (Index("ix_intraday_visibility_day_as_of", "asset", "strategy_day", "as_of"),)

    snapshot_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    asset: Mapped[str] = mapped_column(String(16))
    strategy_day: Mapped[date] = mapped_column(Date)
    batch_id: Mapped[str | None] = mapped_column(String(96))
    opportunity_id: Mapped[str | None] = mapped_column(String(64))
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    visibility_kind: Mapped[str] = mapped_column(String(32))
    macro_visibility_json: Mapped[dict] = mapped_column(JSONB_COMPAT)
    cme_visibility_json: Mapped[dict] = mapped_column(JSONB_COMPAT)
    market_bars_hash_json: Mapped[dict] = mapped_column(JSONB_COMPAT)
    input_manifest_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
