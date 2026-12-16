"""Preserve outcomes for structure replays and individual model requests."""

from alembic import op
import sqlalchemy as sa


revision = "20261128_0038"
down_revision = "20261128_0037"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    for table, columns in (
        ("xauusd_structure_jobs", (
            sa.Column("evidence_hash", sa.String(64)),
            sa.Column("evidence_version", sa.Integer()),
            sa.Column("outcome", sa.JSON()),
        )),
        ("xauusd_structure_research", (sa.Column("attempt_id", sa.String(36)),)),
    ):
        existing = {column["name"] for column in inspector.get_columns(table)}
        for column in columns:
            if column.name not in existing:
                op.add_column(table, column)


def downgrade():
    saved = op.get_bind().execute(sa.text("SELECT 1 FROM xauusd_structure_jobs WHERE outcome IS NOT NULL LIMIT 1")).first()
    if saved is not None:
        raise RuntimeError("Cannot discard recorded XAUUSD job outcomes and historical snapshots")
    op.drop_column("xauusd_structure_jobs", "outcome")
