"""Immutable saved research results; leave the unmerged 0031 candidate intact.

Revision ID: 20261104_0032
Revises: 20261103_0030
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "20261104_0032"
down_revision = "20261103_0030"
branch_labels = None
depends_on = None
TABLE = "research_workbench_results"


def upgrade() -> None:
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        TABLE,
        sa.Column("result_id", sa.String(36), primary_key=True),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("snapshot_id", sa.String(255), nullable=False),
        sa.Column("run_id", sa.String(255), nullable=False),
        sa.Column("snapshot_db_id", sa.String(36), sa.ForeignKey("analysis_snapshots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("snapshot_content_hash", sa.String(64), nullable=False),
        sa.Column("asset", sa.String(32), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("producer_version", sa.String(128), nullable=False),
        sa.Column("produced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("payload", json_type, nullable=False),
        sa.Column("source_bindings", json_type, nullable=False),
        sa.Column("execution_allowed", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("snapshot_id", "run_id", name="uq_research_workbench_snapshot_run"),
        sa.CheckConstraint("schema_version = 'research_workbench_result.v1'", name="ck_research_workbench_schema"),
        sa.CheckConstraint("status IN ('ready','partial','blocked')", name="ck_research_workbench_status"),
        sa.CheckConstraint("execution_allowed = false", name="ck_research_workbench_execution"),
        sa.CheckConstraint(
            "length(content_hash)=64 AND length(snapshot_content_hash)=64", name="ck_research_workbench_hashes"
        ),
    )
    op.create_index("ix_research_workbench_asset_produced", TABLE, ["asset", "produced_at", "result_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute(sa.text("""
            CREATE FUNCTION research_workbench_results_write_once() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'research workbench results are immutable' USING ERRCODE = '23514';
            END; $$
        """))
        op.execute(sa.text(f'CREATE TRIGGER research_workbench_results_write_once BEFORE UPDATE OR DELETE ON {TABLE} '
                           'FOR EACH ROW EXECUTE FUNCTION research_workbench_results_write_once()'))
    elif op.get_bind().dialect.name == "sqlite":
        for operation in ("UPDATE", "DELETE"):
            op.execute(sa.text(
                f'CREATE TRIGGER {TABLE}_immutable_{operation.lower()} BEFORE {operation} ON {TABLE} '
                "BEGIN SELECT RAISE(ABORT, 'research workbench results are immutable'); END"
            ))


def downgrade() -> None:
    if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")) is not None:
        raise RuntimeError("research_workbench_results_downgrade_refused_populated")
    op.drop_table(TABLE)
    if op.get_bind().dialect.name == "postgresql":
        op.execute(sa.text("DROP FUNCTION research_workbench_results_write_once()"))
