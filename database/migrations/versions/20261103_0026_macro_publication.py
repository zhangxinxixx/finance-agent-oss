"""Add macro serving documents and append-only publication events.

Revision ID: 20261103_0026
Revises: 20261102_0025

This revision is additive.  Existing 0025 rows are retained; the new
``value_field`` column defaults to the 0025 meaning ``value`` and is omitted
from the legacy canonical hash.  No facts or documents are backfilled.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261103_0026"
down_revision = "20261102_0025"
branch_labels = None
depends_on = None


SERVING_TABLE = "macro_serving_document"
PUBLICATION_TABLE = "macro_publication"


def _drop_input_immutability() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text(
            'DROP TRIGGER IF EXISTS "macro_result_input_write_once" ON "macro_result_input"'
        ))
    elif bind.dialect.name == "sqlite":
        op.execute(sa.text('DROP TRIGGER IF EXISTS "macro_result_input_immutable_update"'))
        op.execute(sa.text('DROP TRIGGER IF EXISTS "macro_result_input_immutable_delete"'))


def _install_input_immutability() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text(
            'CREATE TRIGGER "macro_result_input_write_once" '
            'BEFORE UPDATE OR DELETE ON "macro_result_input" '
            "FOR EACH ROW EXECUTE FUNCTION macro_result_write_once()"
        ))
    elif bind.dialect.name == "sqlite":
        op.execute(sa.text(
            'CREATE TRIGGER "macro_result_input_immutable_update" '
            'BEFORE UPDATE ON "macro_result_input" '
            "BEGIN SELECT RAISE(ABORT, 'macro typed results are immutable'); END"
        ))
        op.execute(sa.text(
            'CREATE TRIGGER "macro_result_input_immutable_delete" '
            'BEFORE DELETE ON "macro_result_input" '
            "BEGIN SELECT RAISE(ABORT, 'macro typed results are immutable'); END"
        ))


def _install_serving_guards() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("""
            CREATE FUNCTION macro_serving_write_once()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP <> 'INSERT' THEN
                    RAISE EXCEPTION 'macro serving documents are immutable' USING ERRCODE = '23514';
                END IF;
                IF NEW.content_sha256 <> encode(sha256(convert_to(NEW.body_text, 'UTF8')), 'hex') THEN
                    RAISE EXCEPTION 'macro serving document content hash mismatch' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$
        """))
        op.execute(sa.text(
            f'CREATE TRIGGER "{SERVING_TABLE}_write_once" '
            f'BEFORE INSERT OR UPDATE OR DELETE ON "{SERVING_TABLE}" '
            'FOR EACH ROW EXECUTE FUNCTION macro_serving_write_once()'
        ))
        op.execute(sa.text("""
            CREATE FUNCTION macro_publication_write_once()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'macro publication events are append-only' USING ERRCODE = '23514';
            END;
            $$
        """))
        op.execute(sa.text(
            f'CREATE TRIGGER "{PUBLICATION_TABLE}_write_once" '
            f'BEFORE UPDATE OR DELETE ON "{PUBLICATION_TABLE}" '
            'FOR EACH ROW EXECUTE FUNCTION macro_publication_write_once()'
        ))
    elif bind.dialect.name == "sqlite":
        op.execute(sa.text(
            f'CREATE TRIGGER "{SERVING_TABLE}_immutable_update" '
            f'BEFORE UPDATE ON "{SERVING_TABLE}" '
            "BEGIN SELECT RAISE(ABORT, 'macro serving documents are immutable'); END"
        ))
        op.execute(sa.text(
            f'CREATE TRIGGER "{SERVING_TABLE}_immutable_delete" '
            f'BEFORE DELETE ON "{SERVING_TABLE}" '
            "BEGIN SELECT RAISE(ABORT, 'macro serving documents are immutable'); END"
        ))
        op.execute(sa.text(
            f'CREATE TRIGGER "{PUBLICATION_TABLE}_immutable_update" '
            f'BEFORE UPDATE ON "{PUBLICATION_TABLE}" '
            "BEGIN SELECT RAISE(ABORT, 'macro publication events are append-only'); END"
        ))
        op.execute(sa.text(
            f'CREATE TRIGGER "{PUBLICATION_TABLE}_immutable_delete" '
            f'BEFORE DELETE ON "{PUBLICATION_TABLE}" '
            "BEGIN SELECT RAISE(ABORT, 'macro publication events are append-only'); END"
        ))


def _upgrade_input_binding() -> None:
    bind = op.get_bind()
    # The old trigger must not block SQLite's batch table recreation.  It is
    # restored with the same guard after the two additive columns exist.
    _drop_input_immutability()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("macro_result_input", recreate="always") as batch:
            batch.add_column(sa.Column(
                "value_field", sa.String(length=16), nullable=False, server_default="value"
            ))
            batch.add_column(sa.Column("previous_reference_period", sa.String(length=64), nullable=True))
            batch.create_check_constraint(
                "ck_macro_input_value_field",
                "value_field IN ('value','previous_value')",
            )
    else:
        op.add_column(
            "macro_result_input",
            sa.Column("value_field", sa.String(length=16), nullable=False, server_default="value"),
        )
        op.add_column(
            "macro_result_input",
            sa.Column("previous_reference_period", sa.String(length=64), nullable=True),
        )
        op.create_check_constraint(
            "ck_macro_input_value_field",
            "macro_result_input",
            "value_field IN ('value','previous_value')",
        )
        op.alter_column("macro_result_input", "value_field", server_default=None)
    _install_input_immutability()


def upgrade() -> None:
    _upgrade_input_binding()
    op.create_table(
        SERVING_TABLE,
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("document_kind", sa.String(length=64), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("template_version", sa.String(length=128), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(document_kind)>0 AND length(template_version)>0 AND length(content_type)>0",
            name="ck_macro_serving_document_template",
        ),
        sa.CheckConstraint(
            "length(content_sha256)=64 AND lower(content_sha256)=content_sha256",
            name="ck_macro_serving_document_hash",
        ),
        sa.ForeignKeyConstraint(["result_id"], ["macro_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "result_id", "document_kind", "template_version",
            name="uq_macro_serving_document_identity",
        ),
    )
    op.create_index(op.f("ix_macro_serving_document_result_id"), SERVING_TABLE, ["result_id"], unique=False)

    op.create_table(
        PUBLICATION_TABLE,
        sa.Column("event_seq", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("asset", sa.String(length=32), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("run_id", sa.String(length=255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("analysis_cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=True),
        sa.Column("feature_snapshot_id", sa.String(length=255), nullable=True),
        sa.Column("research_snapshot_id", sa.String(length=255), nullable=True),
        sa.Column("research_report_id", sa.String(length=255), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint("channel IN ('market','research')", name="ck_macro_publication_channel"),
        sa.CheckConstraint(
            "status IN ('pending','ready','failed','unavailable')",
            name="ck_macro_publication_status",
        ),
        sa.CheckConstraint(
            "status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0",
            name="ck_macro_publication_failure_reason",
        ),
        sa.ForeignKeyConstraint(["result_id"], ["macro_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("event_seq"),
        sa.UniqueConstraint("id", name="uq_macro_publication_id"),
    )
    for column in ("channel", "asset", "trade_date", "run_id", "requested_at", "status", "result_id",
                   "feature_snapshot_id", "research_snapshot_id", "research_report_id"):
        op.create_index(op.f(f"ix_macro_publication_{column}"), PUBLICATION_TABLE, [column], unique=False)
    _install_serving_guards()


def _has_rows(table: str) -> bool:
    return op.get_bind().scalar(sa.text(f'SELECT 1 FROM "{table}" LIMIT 1')) is not None


def downgrade() -> None:
    # All new objects are immutable/append-only.  Refuse to discard any
    # document, event, or typed result while rolling below this revision.
    if any(_has_rows(table) for table in (SERVING_TABLE, PUBLICATION_TABLE, "macro_result", "macro_result_input")):
        raise RuntimeError("refusing to downgrade populated macro serving/publication/results")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{SERVING_TABLE}_write_once" ON "{SERVING_TABLE}"'))
        op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{PUBLICATION_TABLE}_write_once" ON "{PUBLICATION_TABLE}"'))
        op.execute(sa.text("DROP FUNCTION IF EXISTS macro_serving_write_once()"))
        op.execute(sa.text("DROP FUNCTION IF EXISTS macro_publication_write_once()"))
    elif bind.dialect.name == "sqlite":
        op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{SERVING_TABLE}_immutable_update"'))
        op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{SERVING_TABLE}_immutable_delete"'))
        op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{PUBLICATION_TABLE}_immutable_update"'))
        op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{PUBLICATION_TABLE}_immutable_delete"'))
    for index in (
        "ix_macro_publication_research_report_id", "ix_macro_publication_research_snapshot_id",
        "ix_macro_publication_feature_snapshot_id", "ix_macro_publication_result_id",
        "ix_macro_publication_status", "ix_macro_publication_requested_at", "ix_macro_publication_run_id",
        "ix_macro_publication_trade_date", "ix_macro_publication_asset", "ix_macro_publication_channel",
    ):
        op.drop_index(index, table_name=PUBLICATION_TABLE)
    op.drop_index("ix_macro_serving_document_result_id", table_name=SERVING_TABLE)
    op.drop_table(PUBLICATION_TABLE)
    op.drop_table(SERVING_TABLE)

    _drop_input_immutability()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("macro_result_input", recreate="always") as batch:
            batch.drop_constraint("ck_macro_input_value_field", type_="check")
            batch.drop_column("previous_reference_period")
            batch.drop_column("value_field")
    else:
        op.drop_constraint("ck_macro_input_value_field", "macro_result_input", type_="check")
        op.drop_column("macro_result_input", "previous_reference_period")
        op.drop_column("macro_result_input", "value_field")
    _install_input_immutability()
