"""Preserve typed original-article and republication evidence in DWD news."""

from alembic import op
import sqlalchemy as sa


revision = "20261212_0040"
down_revision = "20261207_0039"
branch_labels = None
depends_on = None

NEWS_TABLES = ("dwh_news_item_context", "dwh_news_item_source_ref")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in NEWS_TABLES:
        # Revision 20261010_0010 creates these tables from current metadata on fresh installs.
        existing = {column["name"] for column in inspector.get_columns(table)}
        for column in (sa.Column("original_url", sa.Text()), sa.Column("is_republication", sa.Boolean())):
            if column.name not in existing:
                op.add_column(table, column)


def downgrade() -> None:
    bind = op.get_bind()
    for name in NEWS_TABLES:
        table = sa.table(name, sa.column("original_url"), sa.column("is_republication"))
        retained = sa.select(sa.literal(1)).where(
            table.c.original_url.is_not(None) | table.c.is_republication.is_not(None)
        ).limit(1)
        if bind.execute(retained).first() is not None:
            raise RuntimeError("Cannot discard recorded DWD news attribution")
    for table in NEWS_TABLES:
        op.drop_column(table, "is_republication")
        op.drop_column(table, "original_url")
