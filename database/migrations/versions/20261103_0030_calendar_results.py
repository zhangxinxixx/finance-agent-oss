"""Add immutable typed official-calendar results and publication ledger.

Revision ID: 20261103_0030
Revises: 20261103_0029

This migration is intentionally frozen and self-contained.  It does not import
runtime ORM models; the external DWD fact/context identities are validated by
the DAO and are not cross-metadata foreign keys.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261103_0030"
down_revision = "20261103_0029"
branch_labels = None
depends_on = None


TABLES = (
    "calendar_result",
    "calendar_event",
    "calendar_source_binding",
    "calendar_publication_event",
)


def _install_immutability() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text(
            """
            CREATE OR REPLACE FUNCTION calendar_results_write_once()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'typed calendar results are immutable' USING ERRCODE = '23514';
            END;
            $$
            """
        ))
        for table in TABLES:
            suffix = "publication_write_once" if table == "calendar_publication_event" else "write_once"
            op.execute(sa.text(
                f'CREATE TRIGGER "{table}_{suffix}" '
                f'BEFORE UPDATE OR DELETE ON "{table}" '
                "FOR EACH ROW EXECUTE FUNCTION calendar_results_write_once()"
            ))
    elif bind.dialect.name == "sqlite":
        for table in TABLES:
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_update" '
                f'BEFORE UPDATE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed calendar results are immutable'); END"
            ))
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_delete" '
                f'BEFORE DELETE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed calendar results are immutable'); END"
            ))


def _remove_immutability() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if bind.dialect.name == "postgresql":
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_write_once" ON "{table}"'))
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_publication_write_once" ON "{table}"'))
        elif bind.dialect.name == "sqlite":
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_immutable_update"'))
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_immutable_delete"'))
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("DROP FUNCTION IF EXISTS calendar_results_write_once()"))


def _has_rows(table: str) -> bool:
    return op.get_bind().scalar(sa.text(f'SELECT 1 FROM "{table}" LIMIT 1')) is not None


def upgrade() -> None:
    op.create_table(
        "calendar_result",
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("run_id", sa.String(length=255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("schema_version", sa.String(length=128), nullable=False),
        sa.Column("rule_version", sa.String(length=128), nullable=False),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        sa.Column("feed_key", sa.String(length=128), nullable=False),
        sa.Column("source_keys", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("window_start_date", sa.Date(), nullable=False),
        sa.Column("window_end_date", sa.Date(), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("time_precision", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("event_count", sa.Integer(), nullable=False),
        sa.Column("source_binding_count", sa.Integer(), nullable=False),
        sa.Column("identity_hash", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("persisted_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(identity_hash)=64", name="ck_calendar_result_identity_hash"),
        sa.CheckConstraint("length(content_hash)=64", name="ck_calendar_result_content_hash"),
        sa.CheckConstraint(
            "status IN ('ready','empty','unknown','unavailable','failed')",
            name="ck_calendar_result_status",
        ),
        sa.CheckConstraint(
            "horizon_days >= 0 AND event_count >= 0 AND source_binding_count >= 0",
            name="ck_calendar_result_counts",
        ),
        sa.CheckConstraint(
            "time_precision IN ('day','datetime','unknown')",
            name="ck_calendar_result_time_precision",
        ),
        sa.PrimaryKeyConstraint("result_id"),
        sa.UniqueConstraint("identity_hash", name="uq_calendar_result_identity"),
    )
    op.create_index("ix_calendar_result_business_date", "calendar_result", ["business_date"], unique=False)
    op.create_index("ix_calendar_result_run_id", "calendar_result", ["run_id"], unique=False)
    op.create_index("ix_calendar_result_requested_at", "calendar_result", ["requested_at"], unique=False)
    op.create_index("ix_calendar_result_as_of", "calendar_result", ["as_of"], unique=False)
    op.create_index("ix_calendar_result_status", "calendar_result", ["status"], unique=False)
    op.create_index("ix_calendar_result_identity_hash", "calendar_result", ["identity_hash"], unique=False)

    op.create_table(
        "calendar_event",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("event_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("date_text", sa.Text(), nullable=True),
        sa.Column("is_sep", sa.Boolean(), nullable=False),
        sa.Column("event_status", sa.String(length=16), nullable=False),
        sa.Column("verification_status", sa.String(length=64), nullable=False),
        sa.Column("time_precision", sa.String(length=16), nullable=False),
        sa.Column("time_status", sa.String(length=16), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint("length(event_id)>0 AND length(title)>0", name="ck_calendar_event_identity"),
        sa.CheckConstraint(
            "time_precision IN ('day','datetime','unknown')",
            name="ck_calendar_event_time_precision",
        ),
        sa.CheckConstraint(
            "time_status IN ('available','unavailable','unknown')",
            name="ck_calendar_event_time_status",
        ),
        sa.CheckConstraint(
            "event_status IN ('scheduled','cancelled','unknown')",
            name="ck_calendar_event_status",
        ),
        sa.ForeignKeyConstraint(["result_id"], ["calendar_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id", "event_id", name="uq_calendar_event_identity"),
        sa.UniqueConstraint("result_id", "id", name="uq_calendar_event_owner"),
        sa.CheckConstraint("length(content_hash)=64", name="ck_calendar_event_content_hash"),
    )
    op.create_index("ix_calendar_event_result_id", "calendar_event", ["result_id"], unique=False)
    op.create_index("ix_calendar_event_window", "calendar_event", ["start_date", "end_date"], unique=False)

    op.create_table(
        "calendar_source_binding",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("source_ref", sa.String(length=255), nullable=False),
        sa.Column("dwd_fact_id", sa.Integer(), nullable=False),
        sa.Column("dwd_context_id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("producer_run_id", sa.Integer(), nullable=False),
        sa.Column("duplicate_key", sa.String(length=255), nullable=False),
        sa.Column("source_record_id", sa.String(length=255), nullable=False),
        sa.Column("version_sha256", sa.String(length=64), nullable=False),
        sa.Column("context_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        sa.Column("source_type", sa.String(length=64), nullable=False),
        sa.Column("feed_key", sa.String(length=128), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("raw_path", sa.Text(), nullable=True),
        sa.Column("parsed_path", sa.Text(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("binding_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint("dwd_fact_id > 0 AND dwd_context_id > 0", name="ck_calendar_source_binding_ids"),
        sa.CheckConstraint("source_id > 0 AND producer_run_id > 0", name="ck_calendar_source_binding_parents"),
        sa.CheckConstraint(
            "length(version_sha256)=64 AND length(context_sha256)=64",
            name="ck_calendar_source_binding_hashes",
        ),
        sa.CheckConstraint("length(binding_hash)=64", name="ck_calendar_source_binding_hash"),
        sa.ForeignKeyConstraint(["result_id"], ["calendar_result.result_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["result_id", "event_id"],
            ["calendar_event.result_id", "calendar_event.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "result_id", "event_id", "dwd_fact_id", "version_sha256",
            name="uq_calendar_source_binding_version",
        ),
    )
    op.create_index("ix_calendar_source_binding_result_id", "calendar_source_binding", ["result_id"], unique=False)
    op.create_index("ix_calendar_source_binding_event_id", "calendar_source_binding", ["event_id"], unique=False)
    op.create_index(
        "ix_calendar_source_binding_fact", "calendar_source_binding", ["dwd_fact_id", "version_sha256"], unique=False
    )
    op.create_index("ix_calendar_source_binding_duplicate_key", "calendar_source_binding", ["duplicate_key"], unique=False)

    op.create_table(
        "calendar_publication_event",
        sa.Column("event_seq", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("request_id", sa.String(length=255), nullable=False),
        sa.Column("run_id", sa.String(length=255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=True),
        sa.Column("identity_hash", sa.String(length=64), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','ready','failed','unavailable')",
            name="ck_calendar_publication_status",
        ),
        sa.CheckConstraint(
            "status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0",
            name="ck_calendar_publication_failure_reason",
        ),
        sa.CheckConstraint("status <> 'ready' OR result_id IS NOT NULL", name="ck_calendar_publication_ready_result"),
        sa.CheckConstraint(
            "(identity_hash IS NULL OR length(identity_hash)=64) AND "
            "(content_hash IS NULL OR length(content_hash)=64)",
            name="ck_calendar_publication_hashes",
        ),
        sa.ForeignKeyConstraint(["result_id"], ["calendar_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("event_seq"),
        sa.UniqueConstraint("id", name="uq_calendar_publication_event_id"),
    )
    op.create_index("ix_calendar_publication_event_business_date", "calendar_publication_event", ["business_date"], unique=False)
    op.create_index("ix_calendar_publication_event_request_id", "calendar_publication_event", ["request_id"], unique=False)
    op.create_index("ix_calendar_publication_event_run_id", "calendar_publication_event", ["run_id"], unique=False)
    op.create_index("ix_calendar_publication_event_requested_at", "calendar_publication_event", ["requested_at"], unique=False)
    op.create_index("ix_calendar_publication_event_status", "calendar_publication_event", ["status"], unique=False)
    op.create_index(
        "ix_calendar_publication_current", "calendar_publication_event",
        ["business_date", "requested_at", "event_seq"], unique=False,
    )

    _install_immutability()


def downgrade() -> None:
    populated = [table for table in TABLES if _has_rows(table)]
    if populated:
        raise RuntimeError("calendar_results_downgrade_refused_populated:" + ",".join(populated))
    _remove_immutability()
    for table in reversed(TABLES):
        op.drop_table(table)
