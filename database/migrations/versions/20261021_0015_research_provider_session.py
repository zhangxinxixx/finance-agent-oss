"""Allow complete TradingView provider trading-session calendars."""

import sqlalchemy as sa
from alembic import op

revision = "20261021_0015"
down_revision = "20261012_0014"
branch_labels = None
depends_on = None

_TABLE = "dwh_research_market_chart_series"
_COLUMN = "provider_session"
_LEGACY_LENGTH = 128


def upgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        batch.alter_column(
            _COLUMN,
            existing_type=sa.String(length=_LEGACY_LENGTH),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade() -> None:
    too_long = op.get_bind().scalar(
        sa.text(f"SELECT COUNT(*) FROM {_TABLE} WHERE length({_COLUMN}) > {_LEGACY_LENGTH}")
    )
    if too_long:
        raise RuntimeError("Cannot shrink TradingView provider sessions: values longer than 128 characters exist")
    with op.batch_alter_table(_TABLE) as batch:
        batch.alter_column(
            _COLUMN,
            existing_type=sa.Text(),
            type_=sa.String(length=_LEGACY_LENGTH),
            existing_nullable=True,
        )
