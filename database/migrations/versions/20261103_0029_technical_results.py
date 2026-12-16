"""Add immutable typed technical results and publication events.

Revision ID: 20261103_0029
Revises: 20261103_0028

The revision stores named technical outputs and exact DWD candle bindings.  It
does not reinterpret legacy JSON snapshots and does not install any strategy
or Gold key-level authority.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261103_0029"
down_revision = "20261103_0028"
branch_labels = None
depends_on = None

_TABLES = ["technical_result", "technical_result_input", "technical_result_level", "technical_publication"]


def _install_immutability() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("""
            CREATE OR REPLACE FUNCTION technical_result_write_once()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'typed technical results are immutable' USING ERRCODE = '23514';
            END;
            $$
        """))
        for table in _TABLES:
            op.execute(sa.text(
                f'CREATE TRIGGER "{table}_write_once" BEFORE UPDATE OR DELETE ON "{table}" '
                "FOR EACH ROW EXECUTE FUNCTION technical_result_write_once()"
            ))
    elif bind.dialect.name == "sqlite":
        for table in _TABLES:
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_update" BEFORE UPDATE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed technical results are immutable'); END"
            ))
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_delete" BEFORE DELETE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed technical results are immutable'); END"
            ))


def _remove_immutability() -> None:
    bind = op.get_bind()
    for table in _TABLES:
        if bind.dialect.name == "postgresql":
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_write_once" ON "{table}"'))
        elif bind.dialect.name == "sqlite":
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_immutable_update"'))
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_immutable_delete"'))
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("DROP FUNCTION IF EXISTS technical_result_write_once()"))


def _has_rows(table: str) -> bool:
    return op.get_bind().scalar(sa.text(f'SELECT 1 FROM "{table}" LIMIT 1')) is not None


def upgrade() -> None:
    op.create_table(
        "technical_result",
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("asset", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=16), nullable=False),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        sa.Column("instrument_type", sa.String(length=64), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("observation_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("analysis_cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("research_snapshot_id", sa.String(length=255), nullable=True),
        sa.Column("research_report_id", sa.String(length=255), nullable=True),
        sa.Column("schema_version", sa.String(length=128), nullable=False),
        sa.Column("rule_version", sa.String(length=128), nullable=False),
        sa.Column("input_set_hash", sa.String(length=64), nullable=False),
        sa.Column("identity_hash", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("quality_status", sa.String(length=16), nullable=False),
        sa.Column("quality_reason", sa.Text(), nullable=True),
        sa.Column("source_status", sa.String(length=16), nullable=False),
        sa.Column("source_reason", sa.Text(), nullable=True),
        sa.Column("input_identity_status", sa.String(length=16), nullable=False),
        sa.Column("publishable", sa.Boolean(), nullable=False),
        sa.Column("input_known_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("persisted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reference_price", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("open", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("high", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("low", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("close", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("previous_close", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("daily_change", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("daily_range", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("ma20", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("ma50", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("rsi14", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("atr14", sa.Numeric(precision=38, scale=12), nullable=True),
        sa.Column("trend", sa.String(length=16), nullable=False),
        sa.Column("volatility", sa.String(length=16), nullable=False),
        sa.Column("indicator_method", sa.Text(), nullable=False),
        sa.Column("rsi14_note", sa.Text(), nullable=False),
        sa.Column("atr14_note", sa.Text(), nullable=False),
        sa.Column("structure_status", sa.String(length=16), nullable=False),
        sa.Column("structure_as_of", sa.Date(), nullable=True),
        sa.Column("structure_previous_date", sa.Date(), nullable=True),
        sa.Column("history_sessions", sa.Integer(), nullable=True),
        sa.CheckConstraint("input_identity_status IN ('proven','unproven')", name="ck_technical_result_input_identity"),
        sa.CheckConstraint("quality_status IN ('pass','fail','unknown')", name="ck_technical_result_quality"),
        sa.CheckConstraint("source_status IN ('accepted','observe','blocked','unknown')", name="ck_technical_result_source_status"),
        sa.CheckConstraint("status IN ('ready','failed','unavailable')", name="ck_technical_result_status"),
        sa.CheckConstraint("timeframe = '1d'", name="ck_technical_result_timeframe"),
        sa.CheckConstraint("publishable = false OR (status='ready' AND quality_status='pass' AND input_identity_status='proven')", name="ck_technical_result_publishable"),
        sa.CheckConstraint("length(identity_hash)=64", name="ck_technical_result_identity_hash"),
        sa.CheckConstraint("length(input_set_hash)=64", name="ck_technical_result_input_hash"),
        sa.CheckConstraint("length(content_hash)=64", name="ck_technical_result_content_hash"),
        sa.PrimaryKeyConstraint("result_id"),
        sa.UniqueConstraint("identity_hash", name="uq_technical_result_identity"),
    )
    op.create_index("ix_technical_result_scope_date", "technical_result", ["asset", "timeframe", "trade_date"])
    op.create_index("ix_technical_result_research_snapshot_id", "technical_result", ["research_snapshot_id"])
    op.create_index("ix_technical_result_research_report_id", "technical_result", ["research_report_id"])

    op.create_table(
        "technical_result_input",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("warehouse_fact_id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=True),
        sa.Column("source_record_id", sa.String(length=255), nullable=False),
        sa.Column("version_sha256", sa.String(length=64), nullable=False),
        sa.Column("asset", sa.String(length=32), nullable=False),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        sa.Column("timeframe", sa.String(length=16), nullable=False),
        sa.Column("open_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("open", sa.Numeric(precision=38, scale=12), nullable=False),
        sa.Column("high", sa.Numeric(precision=38, scale=12), nullable=False),
        sa.Column("low", sa.Numeric(precision=38, scale=12), nullable=False),
        sa.Column("close", sa.Numeric(precision=38, scale=12), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("source_reference", sa.Text(), nullable=True),
        sa.Column("raw_path", sa.Text(), nullable=True),
        sa.Column("source_status", sa.String(length=16), nullable=False),
        sa.Column("instrument_type", sa.String(length=64), nullable=False),
        sa.CheckConstraint("role IN ('current','history')", name="ck_technical_result_input_role"),
        sa.CheckConstraint("ordinal >= 0", name="ck_technical_result_input_ordinal"),
        sa.CheckConstraint("timeframe = '1d'", name="ck_technical_result_input_timeframe"),
        sa.ForeignKeyConstraint(["result_id"], ["technical_result.result_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["warehouse_fact_id"], ["dwh_fact_candle.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["dwh_load_batch.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id", "role", "ordinal", name="uq_technical_result_input_order"),
        sa.UniqueConstraint("result_id", "warehouse_fact_id", name="uq_technical_result_input_fact"),
    )
    op.create_index("ix_technical_result_input_result_id", "technical_result_input", ["result_id"])
    op.create_index("ix_technical_result_input_warehouse_fact_id", "technical_result_input", ["warehouse_fact_id"])

    op.create_table(
        "technical_result_level",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("price", sa.Numeric(precision=38, scale=12), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("level_date", sa.Date(), nullable=False),
        sa.Column("evaluation_date", sa.Date(), nullable=False),
        sa.Column("window_start", sa.Date(), nullable=True),
        sa.Column("window_end", sa.Date(), nullable=True),
        sa.Column("basis", sa.String(length=128), nullable=False),
        sa.Column("formal_state_line", sa.Boolean(), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name="ck_technical_result_level_ordinal"),
        sa.ForeignKeyConstraint(["result_id"], ["technical_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id", "ordinal", name="uq_technical_result_level_order"),
    )
    op.create_index("ix_technical_result_level_result_id", "technical_result_level", ["result_id"])

    op.create_table(
        "technical_publication",
        sa.Column("event_seq", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("asset", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=16), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("run_id", sa.String(length=255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("analysis_cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result_id", sa.String(length=36), nullable=True),
        sa.Column("research_snapshot_id", sa.String(length=255), nullable=True),
        sa.Column("research_report_id", sa.String(length=255), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint("channel IN ('market','research')", name="ck_technical_publication_channel"),
        sa.CheckConstraint("status IN ('pending','ready','failed','unavailable')", name="ck_technical_publication_status"),
        sa.CheckConstraint("status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0", name="ck_technical_publication_failure_reason"),
        sa.ForeignKeyConstraint(["result_id"], ["technical_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("event_seq"),
        sa.UniqueConstraint("id"),
    )
    for name, columns in (
        ("ix_technical_publication_channel", ["channel"]),
        ("ix_technical_publication_asset", ["asset"]),
        ("ix_technical_publication_trade_date", ["trade_date"]),
        ("ix_technical_publication_run_id", ["run_id"]),
        ("ix_technical_publication_result_id", ["result_id"]),
        ("ix_technical_publication_research_snapshot_id", ["research_snapshot_id"]),
    ):
        op.create_index(name, "technical_publication", columns)

    _install_immutability()


def downgrade() -> None:
    if any(_has_rows(table) for table in _TABLES):
        raise RuntimeError("refusing to downgrade populated typed technical results")
    _remove_immutability()
    for table in reversed(_TABLES):
        op.drop_table(table)
