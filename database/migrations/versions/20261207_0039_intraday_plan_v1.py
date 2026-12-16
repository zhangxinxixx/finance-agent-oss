"""Persist frozen intraday plans, opportunity and simulated position ledgers."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "20261207_0039"
down_revision = "20261128_0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "intraday_plan_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("batch_id", sa.String(96), nullable=False),
        sa.Column("asset", sa.String(16), nullable=False),
        sa.Column("strategy_day", sa.Date(), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("slot_code", sa.String(32), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("macro_bias", sa.String(24), nullable=False),
        sa.Column("h4_trend", sa.String(24), nullable=False),
        sa.Column("h1_regime", sa.String(32), nullable=False),
        sa.Column("h1_protection_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("h1_recovery_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("allowed_direction", sa.String(24), nullable=False),
        sa.Column("cme_trade_date", sa.Date(), nullable=True),
        sa.Column("cme_edition", sa.String(16), nullable=True),
        sa.Column("cme_sync_basis", sa.Numeric(10, 2), nullable=True),
        sa.Column("intraday_range_extended", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("previous_settlement_json", json_type, nullable=False),
        sa.Column("option_map_json", json_type, nullable=False),
        sa.Column("decision_card_json", json_type, nullable=False),
        sa.Column("input_manifest_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("asset", "strategy_day", "sequence_no", name="uq_intraday_batch_day_sequence"),
        sa.UniqueConstraint("batch_id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_intraday_batch_day_as_of",
        "intraday_plan_batches",
        ["asset", "strategy_day", "as_of"],
        if_not_exists=True,
    )
    op.create_table(
        "intraday_opportunities",
        sa.Column("opportunity_id", sa.String(64), primary_key=True),
        sa.Column("asset", sa.String(16), nullable=False),
        sa.Column("strategy_day", sa.Date(), nullable=False),
        sa.Column("anchor_zone_id", sa.String(64), nullable=False),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("role_rank", sa.String(16), nullable=False),
        sa.Column("primary_strategy", sa.String(8), nullable=False),
        sa.Column("confirmation_strategy", sa.String(8), nullable=True),
        sa.Column("lifecycle_status", sa.String(40), nullable=False),
        sa.Column("entry_zone_low", sa.Numeric(12, 2), nullable=False),
        sa.Column("entry_zone_high", sa.Numeric(12, 2), nullable=False),
        sa.Column("worst_acceptable_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("stop_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("tp1_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("tp2_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("estimated_cost_usd", sa.Numeric(8, 2), nullable=False, server_default="0.00"),
        sa.Column("planned_rr_at_mid", sa.Numeric(8, 2), nullable=False),
        sa.Column("planned_rr_at_worst", sa.Numeric(8, 2), nullable=False),
        sa.Column("confirm_15m_closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trigger_5m_closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trigger_reference_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("invalidation_rule_json", json_type, nullable=False),
        sa.Column("created_batch_id", sa.String(96), nullable=False),
        sa.Column("last_updated_batch_id", sa.String(96), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    op.create_index(
        "ix_intraday_opportunity_created_batch",
        "intraday_opportunities",
        ["created_batch_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_intraday_opportunity_day_status",
        "intraday_opportunities",
        ["asset", "strategy_day", "lifecycle_status"],
        if_not_exists=True,
    )
    op.create_table(
        "intraday_simulated_positions",
        sa.Column("position_id", sa.String(64), primary_key=True),
        sa.Column("opportunity_id", sa.String(64), nullable=False),
        sa.Column("asset", sa.String(16), nullable=False),
        sa.Column("strategy_day", sa.Date(), nullable=False),
        sa.Column("direction", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("entry_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("initial_stop_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("current_stop_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("tp1_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("tp2_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("tp1_hit_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remaining_weight", sa.Numeric(4, 2), nullable=False, server_default="1.00"),
        sa.Column("realized_r", sa.Numeric(8, 3), nullable=False, server_default="0.000"),
        sa.Column("manual_fill_json", json_type, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("opportunity_id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_intraday_position_day_status",
        "intraday_simulated_positions",
        ["asset", "strategy_day", "status"],
        if_not_exists=True,
    )
    op.create_table(
        "intraday_visibility_snapshots",
        sa.Column("snapshot_key", sa.String(64), primary_key=True),
        sa.Column("asset", sa.String(16), nullable=False),
        sa.Column("strategy_day", sa.Date(), nullable=False),
        sa.Column("batch_id", sa.String(96), nullable=True),
        sa.Column("opportunity_id", sa.String(64), nullable=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("visibility_kind", sa.String(32), nullable=False),
        sa.Column("macro_visibility_json", json_type, nullable=False),
        sa.Column("cme_visibility_json", json_type, nullable=False),
        sa.Column("market_bars_hash_json", json_type, nullable=False),
        sa.Column("input_manifest_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        if_not_exists=True,
    )
    op.create_index(
        "ix_intraday_visibility_day_as_of",
        "intraday_visibility_snapshots",
        ["asset", "strategy_day", "as_of"],
        if_not_exists=True,
    )


def downgrade() -> None:
    tables = (
        "intraday_visibility_snapshots",
        "intraday_simulated_positions",
        "intraday_opportunities",
        "intraday_plan_batches",
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Keep a concurrent writer from filling an empty table before DROP.
        bind.exec_driver_sql(f"LOCK TABLE {', '.join(tables)} IN ACCESS EXCLUSIVE MODE")
    for name in tables:
        if bind.scalar(sa.select(1).select_from(sa.table(name)).limit(1)) is not None:
            raise RuntimeError(f"Cannot discard recorded intraday history in {name}")
    for name in tables:
        op.drop_table(name)
