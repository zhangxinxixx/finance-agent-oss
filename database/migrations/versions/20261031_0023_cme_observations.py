"""Add immutable typed CME observation versions and expiry/side aggregates.

The migration does not replay storage or infer historical observations.  A
background CME refresh must materialize each source generation explicitly.
Historical 0022 evidence, results, publications and documents are untouched.
"""

from alembic import op
import sqlalchemy as sa


revision = "20261031_0023"
down_revision = "20261026_0022"
branch_labels = None
depends_on = None

TABLES = ("cme_observation_version", "cme_observation_open_interest")
DOWNSTREAM_DATA_TABLES = (
    "cme_result_version", "cme_publication_event", "cme_publication_visibility",
    "cme_analysis_attempt", "cme_export_job", "cme_serving_document",
)


def _immutability_trigger(table):
    op.execute(sa.text(f"""
        CREATE TRIGGER {table}_immutable
        BEFORE UPDATE OR DELETE ON {table}
        FOR EACH ROW EXECUTE FUNCTION cme_evidence_reject_mutation()
    """))


def _sqlite_immutability_triggers(table):
    for action in ("UPDATE", "DELETE"):
        op.execute(sa.text(f"""
            CREATE TRIGGER {table}_immutable_{action.lower()}
            BEFORE {action} ON {table}
            BEGIN SELECT RAISE(ABORT, 'immutable CME observation'); END
        """))


def upgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    collisions = sorted(set(TABLES) & names)
    if collisions:
        raise RuntimeError("refusing existing CME observation tables; preserve their data: " + ", ".join(collisions))

    op.create_table(
        "cme_observation_version",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("snapshot_id", sa.String(255), nullable=False),
        sa.Column("product_code", sa.String(16), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("source_phase", sa.String(16), nullable=True),
        sa.Column("source_generation", sa.BigInteger(), nullable=False),
        sa.Column("source_fingerprint", sa.String(64), nullable=False),
        sa.Column("selection_fingerprint", sa.String(64), nullable=True),
        sa.Column("projection_status", sa.String(16), nullable=False),
        sa.Column("guard_status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(128), nullable=True),
        sa.Column("selected_receipt_id", sa.Integer(), nullable=True),
        sa.Column("binding_id", sa.String(36), nullable=True),
        sa.Column("evidence_id", sa.String(36), nullable=True),
        sa.Column("source_raw_id", sa.String(36), nullable=True),
        sa.Column("raw_sha256", sa.String(64), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("persisted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("group_count", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.CheckConstraint("schema_version='cme_options_observation.v1'", name="ck_cme_observation_schema"),
        sa.CheckConstraint("source_generation >= 0", name="ck_cme_observation_generation"),
        sa.CheckConstraint("length(source_fingerprint)=64", name="ck_cme_observation_source_hash"),
        sa.CheckConstraint("length(content_hash)=64", name="ck_cme_observation_content_hash"),
        sa.CheckConstraint("projection_status IN ('available','unavailable')", name="ck_cme_observation_status"),
        sa.CheckConstraint("guard_status IN ('pending','ready','blocked')", name="ck_cme_observation_guard_status"),
        sa.CheckConstraint("source_phase IS NULL OR source_phase IN ('PRELIMINARY','FINAL')",
                           name="ck_cme_observation_phase"),
        sa.CheckConstraint("row_count >= 0 AND group_count >= 0", name="ck_cme_observation_counts"),
        sa.CheckConstraint("binding_id IS NULL OR evidence_id IS NOT NULL",
                           name="ck_cme_observation_binding_evidence"),
        sa.CheckConstraint(
            "(projection_status='available' AND report_date IS NOT NULL AND source_phase IS NOT NULL "
            "AND selection_fingerprint IS NOT NULL AND selected_receipt_id IS NOT NULL "
            "AND source_raw_id IS NOT NULL AND raw_sha256 IS NOT NULL AND retrieved_at IS NOT NULL "
            "AND available_at IS NOT NULL AND row_count > 0 AND group_count > 0) "
            "OR (projection_status='unavailable' AND row_count=0 AND group_count=0)",
            name="ck_cme_observation_availability",
        ),
        sa.ForeignKeyConstraint(["selected_receipt_id"], ["dwh_load_batch.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["binding_id"], ["cme_selected_evidence_binding.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evidence_id"], ["cme_parse_evidence.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_raw_id"], ["cme_raw_files.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_id", name="uq_cme_observation_snapshot"),
        sa.UniqueConstraint("product_code", "trade_date", "source_generation", "source_fingerprint",
                            name="uq_cme_observation_source_version"),
    )
    op.create_index("ix_cme_observation_scope_date", "cme_observation_version",
                    ["product_code", "trade_date"], unique=False)
    op.create_table(
        "cme_observation_open_interest",
        sa.Column("version_id", sa.String(36), nullable=False),
        sa.Column("expiry", sa.String(8), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("expiry_ordinal", sa.BigInteger(), nullable=False),
        sa.Column("contract_count", sa.BigInteger(), nullable=False),
        sa.Column("missing_open_interest_count", sa.BigInteger(), nullable=False),
        sa.Column("open_interest", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("side IN ('CALL','PUT')", name="ck_cme_observation_oi_side"),
        sa.CheckConstraint(
            "expiry_ordinal >= 0 AND contract_count > 0 AND missing_open_interest_count >= 0 "
            "AND missing_open_interest_count <= contract_count",
            name="ck_cme_observation_oi_counts",
        ),
        sa.CheckConstraint(
            "(missing_open_interest_count=0 AND open_interest IS NOT NULL AND open_interest >= 0) "
            "OR (missing_open_interest_count>0 AND open_interest IS NULL)",
            name="ck_cme_observation_oi_missing",
        ),
        sa.ForeignKeyConstraint(["version_id"], ["cme_observation_version.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("version_id", "expiry", "side"),
        sa.UniqueConstraint("version_id", "expiry", "side", name="uq_cme_observation_oi_group"),
        sa.UniqueConstraint("version_id", "expiry_ordinal", "side", name="uq_cme_observation_oi_order"),
    )
    if op.get_bind().dialect.name == "postgresql":
        _immutability_trigger("cme_observation_open_interest")
        _immutability_trigger("cme_observation_version")
    elif op.get_bind().dialect.name == "sqlite":
        _sqlite_immutability_triggers("cme_observation_open_interest")
        _sqlite_immutability_triggers("cme_observation_version")


def downgrade() -> None:
    bind = op.get_bind()
    names = set(sa.inspect(bind).get_table_names())
    # SQLite DDL is non-transactional.  Refuse before dropping our empty tables
    # when the following 0021 downgrade would reject populated result/ledger
    # data, preserving an all-or-nothing downgrade attempt across revisions.
    for table in (*TABLES, *DOWNSTREAM_DATA_TABLES):
        if table in names and bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} LIMIT 1)")):
            raise RuntimeError("refusing to drop populated CME observation/result tables")
    if bind.dialect.name == "postgresql":
        for table in reversed(TABLES):
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table}"))
    op.drop_table("cme_observation_open_interest")
    op.drop_index("ix_cme_observation_scope_date", table_name="cme_observation_version")
    op.drop_table("cme_observation_version")
