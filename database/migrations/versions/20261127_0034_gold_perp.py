"""Add timestamped gold perpetual observations without touching spot or CME facts."""

from alembic import op
import sqlalchemy as sa

revision = "20261127_0034"
down_revision = "20261105_0033"
branch_labels = None
depends_on = None


def _amount(name, *, nullable=False):
    return sa.Column(name, sa.Numeric(38, 16), nullable=nullable)


def _fields():
    return {
        "gold_perp_kline": [
            *(_amount(field) for field in (
                "open", "high", "low", "close", "volume", "quote_volume",
                "taker_buy_volume", "taker_buy_quote_volume",
            )),
            sa.Column("trade_count", sa.BigInteger(), nullable=False),
        ],
        "gold_perp_oi": [
            sa.Column("interval", sa.String(8), nullable=False),
            _amount("open_interest"), _amount("open_interest_quote", nullable=True),
        ],
        "gold_perp_funding": [
            _amount("funding_rate"), _amount("mark_price", nullable=True),
            sa.Column("interval_hours", sa.Integer(), nullable=True),
        ],
        "gold_perp_trades": [
            sa.Column("trade_id", sa.String(96), nullable=False),
            sa.Column("side", sa.String(4), nullable=False), _amount("price"), _amount("quantity"),
        ],
        "gold_perp_orderbook": [
            sa.Column("update_id", sa.BigInteger(), nullable=False),
            sa.Column("sequence", sa.BigInteger(), nullable=False),
            sa.Column("bids", sa.JSON(), nullable=False), sa.Column("asks", sa.JSON(), nullable=False),
        ],
        "gold_perp_liquidation": [
            sa.Column("event_key", sa.String(128), nullable=False),
            sa.Column("side", sa.String(4), nullable=False), _amount("bankruptcy_price"), _amount("quantity"),
        ],
    }


def upgrade():
    for name, fields in _fields().items():
        op.create_table(
            name,
            sa.Column("fact_id", sa.String(64), primary_key=True),
            sa.Column("exchange", sa.String(16), nullable=False),
            sa.Column("symbol", sa.String(24), nullable=False),
            sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("capture_mode", sa.String(12), nullable=False),
            sa.Column("source_url", sa.Text(), nullable=False),
            sa.Column("raw_path", sa.Text(), nullable=False),
            sa.Column("run_id", sa.String(36), nullable=False),
            *fields,
        )
        op.create_index(f"ix_{name}_time", name, ["exchange", "symbol", "event_time", "retrieved_at"])


def downgrade():
    names = list(_fields())
    for name in names:
        if op.get_bind().scalar(sa.text(f'SELECT 1 FROM "{name}" LIMIT 1')):
            raise RuntimeError("gold_perp_downgrade_refused_populated")
    for name in reversed(names):
        op.drop_table(name)
