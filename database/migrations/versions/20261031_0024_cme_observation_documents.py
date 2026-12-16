"""Add immutable prepared documents for typed CME observations.

The migration creates an empty derived projection only.  Existing 0023
versions, hashes and timestamps are retained and require an explicit
background replay before a document becomes readable.
"""

from alembic import op
import sqlalchemy as sa


revision = "20261031_0024"
down_revision = "20261031_0023"
branch_labels = None
depends_on = None

TABLE = "cme_observation_document"


def _immutability_trigger():
    op.execute(sa.text(f"""
        CREATE TRIGGER {TABLE}_immutable
        BEFORE UPDATE OR DELETE ON {TABLE}
        FOR EACH ROW EXECUTE FUNCTION cme_evidence_reject_mutation()
    """))


def _sqlite_immutability_triggers():
    for action in ("UPDATE", "DELETE"):
        op.execute(sa.text(f"""
            CREATE TRIGGER {TABLE}_immutable_{action.lower()}
            BEFORE {action} ON {TABLE}
            BEGIN SELECT RAISE(ABORT, 'immutable CME observation document'); END
        """))


def upgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if TABLE in names:
        raise RuntimeError("refusing existing CME observation document table; preserve its data")
    op.create_table(
        TABLE,
        sa.Column("version_id", sa.String(36), nullable=False),
        sa.Column("template_version", sa.String(64), nullable=False),
        sa.Column("content_type", sa.String(128), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("persisted_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(template_version)>0 AND length(content_type)>0",
            name="ck_cme_observation_document_template",
        ),
        sa.CheckConstraint(
            "content_type='application/json'",
            name="ck_cme_observation_document_content_type",
        ),
        sa.CheckConstraint(
            "length(content_sha256)=64 AND lower(content_sha256)=content_sha256",
            name="ck_cme_observation_document_hash",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"], ["cme_observation_version.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("version_id", "template_version"),
        sa.UniqueConstraint(
            "version_id", "template_version", name="uq_cme_observation_document_identity"
        ),
    )
    if op.get_bind().dialect.name == "postgresql":
        _immutability_trigger()
    elif op.get_bind().dialect.name == "sqlite":
        _sqlite_immutability_triggers()


def downgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {TABLE} LIMIT 1)")):
        raise RuntimeError("refusing to drop populated CME observation document table")
    if bind.dialect.name == "postgresql":
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {TABLE}_immutable ON {TABLE}"))
    op.drop_table(TABLE)
