"""Store XAUUSD structure events, evidence versions and research notes."""

from alembic import op
import sqlalchemy as sa


revision = "20261128_0037"
down_revision = "20261127_0034"
branch_labels = None
depends_on = None


def _stamp():
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("xauusd_structure_events"):
        op.create_table(
            "xauusd_structure_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("event_id", sa.String(64), nullable=False),
            sa.Column("evidence_hash", sa.String(64), nullable=False),
            sa.Column("evidence_version", sa.Integer(), nullable=False),
            sa.Column("schema_version", sa.String(64), nullable=False),
            sa.Column("source_family", sa.String(64), nullable=False),
            sa.Column("source", sa.String(64), nullable=False),
            sa.Column("kind", sa.String(32), nullable=False),
            sa.Column("direction", sa.String(16), nullable=False),
            sa.Column("timeframe", sa.String(8), nullable=False),
            sa.Column("lineage", sa.String(32), nullable=False),
            sa.Column("swing_open_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column("event_open_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column("event_close_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("swing_price", sa.Float(), nullable=False),
            sa.Column("trigger_basis", sa.Text(), nullable=False),
            sa.Column("reversal_conditions", sa.JSON(), nullable=False),
            sa.Column("evidence", sa.JSON(), nullable=False),
            sa.Column("entry_permission", sa.Boolean(), nullable=False, server_default=sa.false()),
            _stamp(),
            sa.UniqueConstraint("event_id", "evidence_hash", name="uq_xauusd_structure_event_evidence"),
        )
        op.create_index(
            "ix_xauusd_structure_event_family_time",
            "xauusd_structure_events",
            ["source_family", "available_at"],
        )
        op.create_index("ix_xauusd_structure_event_identity", "xauusd_structure_events", ["event_id"])
    if not inspector.has_table("xauusd_structure_research"):
        op.create_table(
            "xauusd_structure_research",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("event_id", sa.String(64), nullable=False),
            sa.Column("bound_event_id", sa.String(64), nullable=False),
            sa.Column("evidence_hash", sa.String(64), nullable=False),
            sa.Column("schema_version", sa.String(64), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("model", sa.String(128), nullable=True),
            sa.Column("provider", sa.String(64), nullable=True),
            sa.Column("prompt_version", sa.String(64), nullable=False),
            sa.Column("interpretation", sa.Text(), nullable=True),
            sa.Column("failure_reason", sa.String(128), nullable=True),
            sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("context", sa.JSON(), nullable=False),
            sa.Column("formal_qualification", sa.String(32), nullable=False, server_default="not_granted"),
            sa.Column("entry_permission", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("audit_id", sa.String(64), nullable=True),
            sa.Column("attempt_id", sa.String(36), nullable=True),
            _stamp(),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("event_id", "evidence_hash", name="uq_xauusd_structure_research_evidence"),
        )
        op.create_index("ix_xauusd_structure_research_event", "xauusd_structure_research", ["event_id"])
    if not inspector.has_table("xauusd_structure_heads"):
        op.create_table(
            "xauusd_structure_heads",
            sa.Column("source_family", sa.String(64), primary_key=True),
            sa.Column("schema_version", sa.String(64), nullable=False),
            sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("freshness", sa.String(16), nullable=False),
            sa.Column("stance", sa.String(32), nullable=False),
            sa.Column("structure_stance", sa.String(32), nullable=False),
            sa.Column("reason", sa.String(64), nullable=False),
            sa.Column("latest_15m_close", sa.DateTime(timezone=True), nullable=True),
            sa.Column("higher_timeframe", sa.JSON(), nullable=False),
            sa.Column("background_4h", sa.JSON(), nullable=False),
            sa.Column("timeframes", sa.JSON(), nullable=False),
            sa.Column("entry_permission", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("formal_qualification", sa.String(32), nullable=False, server_default="not_granted"),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    if not inspector.has_table("xauusd_structure_jobs"):
        op.create_table(
            "xauusd_structure_jobs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("schema_version", sa.String(64), nullable=False),
            sa.Column("source_family", sa.String(64), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("interpret", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("event_id", sa.String(64), nullable=True),
            sa.Column("evidence_hash", sa.String(64), nullable=True),
            sa.Column("evidence_version", sa.Integer(), nullable=True),
            sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
            sa.Column("error", sa.String(128), nullable=True),
            _stamp(),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index(
            "ix_xauusd_structure_job_family",
            "xauusd_structure_jobs",
            ["source_family", "created_at"],
        )
    inspector = sa.inspect(bind)
    _add_column(inspector, "xauusd_structure_research", sa.Column("attempt_id", sa.String(36), nullable=True))
    _add_column(inspector, "xauusd_structure_jobs", sa.Column("evidence_hash", sa.String(64), nullable=True))
    _add_column(inspector, "xauusd_structure_jobs", sa.Column("evidence_version", sa.Integer(), nullable=True))


def _add_column(inspector, table: str, column) -> None:
    if not inspector.has_table(table):
        return
    existing = {item["name"] for item in inspector.get_columns(table)}
    if column.name not in existing:
        op.add_column(table, column)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for name in (
        "xauusd_structure_jobs",
        "xauusd_structure_heads",
        "xauusd_structure_research",
        "xauusd_structure_events",
    ):
        if inspector.has_table(name):
            op.drop_table(name)
