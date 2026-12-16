"""Add immutable typed COT and official ETF results.

Revision ID: 20261103_0028
Revises: 20261103_0027

This migration is intentionally self-contained.  It does not import runtime
model definitions, builders, or mutable metadata.  The compatibility JSON
branches in 0025 remain audit history until a producer supplies exact input
bindings to these tables.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261103_0028"
down_revision = "20261103_0027"
branch_labels = None
depends_on = None

_TABLES = [
    "flow_result",
    "flow_result_attempt",
    "flow_result_alias",
    "flow_result_input",
    "flow_etf_observation",
    "flow_cot_report",
    "flow_cot_group",
    "flow_cot_diagnostic",
]


def _install_immutability() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("""
            CREATE OR REPLACE FUNCTION flow_result_write_once()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'typed flow results are immutable' USING ERRCODE = '23514';
            END;
            $$
        """))
        for table in _TABLES:
            op.execute(sa.text(
                f'CREATE TRIGGER "{table}_write_once" BEFORE UPDATE OR DELETE ON "{table}" '
                "FOR EACH ROW EXECUTE FUNCTION flow_result_write_once()"
            ))
    elif bind.dialect.name == "sqlite":
        for table in _TABLES:
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_update" BEFORE UPDATE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed flow results are immutable'); END"
            ))
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_delete" BEFORE DELETE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed flow results are immutable'); END"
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
        op.execute(sa.text("DROP FUNCTION IF EXISTS flow_result_write_once()"))


def _has_rows(table: str) -> bool:
    return op.get_bind().scalar(sa.text(f'SELECT 1 FROM "{table}" LIMIT 1')) is not None


def upgrade() -> None:
    op.create_table(
        "flow_result",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("flow_kind", sa.String(32), nullable=False),
        sa.Column("asset", sa.String(32), nullable=False),
        sa.Column("semantic_key", sa.String(128), nullable=False),
        sa.Column("instrument_scope", sa.String(64), nullable=False),
        sa.Column("report_type", sa.String(32), nullable=True),
        sa.Column("frequency", sa.String(32), nullable=True),
        sa.Column("observation_date", sa.Date(), nullable=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("previous_report_date", sa.Date(), nullable=True),
        sa.Column("parent_macro_result_id", sa.String(36), nullable=True),
        sa.Column("publication_channel", sa.String(16), nullable=False),
        sa.Column("parent_research_snapshot_id", sa.String(255), nullable=True),
        sa.Column("schema_version", sa.String(128), nullable=False),
        sa.Column("rule_version", sa.String(128), nullable=False),
        sa.Column("producer_version", sa.String(128), nullable=True),
        sa.Column("input_set_hash", sa.String(64), nullable=False),
        sa.Column("semantic_identity_hash", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("input_identity_status", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("source_health_status", sa.String(32), nullable=False),
        sa.Column("research_publishability", sa.String(16), nullable=False),
        sa.Column("strategy_eligibility", sa.String(16), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("input_known_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("persisted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("execution_run_id", sa.String(255), nullable=True),
        sa.CheckConstraint("flow_kind IN ('official_etf', 'cot')", name="ck_flow_result_kind"),
        sa.CheckConstraint("publication_channel IN ('market', 'research')", name="ck_flow_result_channel"),
        sa.CheckConstraint("input_identity_status IN ('proven', 'unproven')", name="ck_flow_result_input_identity"),
        sa.CheckConstraint("status IN ('ready', 'partial', 'unavailable', 'failed')", name="ck_flow_result_status"),
        sa.CheckConstraint("research_publishability IN ('publishable', 'blocked', 'unknown')", name="ck_flow_result_research_publishability"),
        sa.CheckConstraint("strategy_eligibility IN ('eligible', 'blocked', 'unknown')", name="ck_flow_result_strategy_eligibility"),
        sa.CheckConstraint("length(input_set_hash)=64", name="ck_flow_result_input_hash"),
        sa.CheckConstraint("length(semantic_identity_hash)=64", name="ck_flow_result_identity_hash"),
        sa.CheckConstraint("length(content_hash)=64", name="ck_flow_result_content_hash"),
        sa.PrimaryKeyConstraint("result_id"),
        sa.UniqueConstraint("semantic_identity_hash", name="uq_flow_result_semantic_identity"),
    )
    op.create_index("ix_flow_result_kind_as_of", "flow_result", ["flow_kind", "observation_date", "as_of"])
    op.create_index("ix_flow_result_parent_identity", "flow_result", ["parent_macro_result_id", "publication_channel"])
    op.create_index("ix_flow_result_parent_research", "flow_result", ["parent_research_snapshot_id"])

    op.create_table(
        "flow_result_attempt",
        sa.Column("attempt_id", sa.String(36), nullable=False),
        sa.Column("flow_kind", sa.String(32), nullable=False),
        sa.Column("semantic_key", sa.String(128), nullable=False),
        sa.Column("report_type", sa.String(32), nullable=True),
        sa.Column("parent_macro_result_id", sa.String(36), nullable=True),
        sa.Column("publication_channel", sa.String(16), nullable=False),
        sa.Column("parent_research_snapshot_id", sa.String(255), nullable=True),
        sa.Column("execution_run_id", sa.String(255), nullable=True),
        sa.Column("result_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("flow_kind IN ('official_etf', 'cot')", name="ck_flow_attempt_kind"),
        sa.CheckConstraint("publication_channel IN ('market', 'research')", name="ck_flow_attempt_channel"),
        sa.CheckConstraint("status IN ('ready', 'unavailable', 'failed')", name="ck_flow_attempt_status"),
        sa.CheckConstraint("status <> 'ready' OR result_id IS NOT NULL", name="ck_flow_attempt_ready_result"),
        sa.ForeignKeyConstraint(["result_id"], ["flow_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("attempt_id"),
    )
    op.create_index("ix_flow_attempt_parent_latest", "flow_result_attempt", ["flow_kind", "parent_macro_result_id", "publication_channel", "attempted_at"])
    op.create_index("ix_flow_attempt_run", "flow_result_attempt", ["execution_run_id", "flow_kind", "report_type"])
    op.create_index("ix_flow_attempt_result_id", "flow_result_attempt", ["result_id"])

    op.create_table(
        "flow_result_alias",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("alias_kind", sa.String(16), nullable=False),
        sa.Column("alias_value", sa.String(255), nullable=False),
        sa.CheckConstraint("alias_kind IN ('run', 'feature', 'research', 'publication')", name="ck_flow_result_alias_kind"),
        sa.ForeignKeyConstraint(["result_id"], ["flow_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("alias_kind", "alias_value", name="uq_flow_result_alias_value"),
        sa.UniqueConstraint("result_id", "alias_kind", "alias_value", name="uq_flow_result_alias"),
    )
    op.create_index("ix_flow_result_alias_result_id", "flow_result_alias", ["result_id"])

    op.create_table(
        "flow_result_input",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("input_key", sa.String(255), nullable=False),
        sa.Column("input_kind", sa.String(64), nullable=False),
        sa.Column("role", sa.String(64), nullable=False),
        sa.Column("source_table", sa.String(128), nullable=True),
        sa.Column("source_record_id", sa.String(255), nullable=True),
        sa.Column("macro_fact_id", sa.Integer(), nullable=True),
        sa.Column("source_snapshot_id", sa.String(255), nullable=True),
        sa.Column("version_sha256", sa.String(64), nullable=True),
        sa.Column("raw_sha256", sa.String(64), nullable=True),
        sa.Column("value_field", sa.String(16), nullable=False),
        sa.Column("selected_value", sa.Numeric(38, 12), nullable=True),
        sa.Column("observed_date", sa.Date(), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("raw_path", sa.Text(), nullable=True),
        sa.Column("binding_status", sa.String(16), nullable=False),
        sa.Column("source_ref", sa.JSON(), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name="ck_flow_result_input_ordinal"),
        sa.CheckConstraint("binding_status IN ('proven', 'unproven', 'rejected')", name="ck_flow_result_input_binding"),
        sa.CheckConstraint("length(version_sha256)=64 OR version_sha256 IS NULL", name="ck_flow_result_input_version"),
        sa.CheckConstraint("value_field IN ('value', 'previous_value')", name="ck_flow_result_input_value_field"),
        sa.ForeignKeyConstraint(["result_id"], ["flow_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id", "ordinal", name="uq_flow_result_input_order"),
        sa.UniqueConstraint("result_id", "input_key", name="uq_flow_result_input_key"),
    )
    op.create_index("ix_flow_result_input_result_id", "flow_result_input", ["result_id"])
    op.create_index("ix_flow_result_input_macro_fact", "flow_result_input", ["macro_fact_id"])

    op.create_table(
        "flow_etf_observation",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("source_key", sa.String(128), nullable=False),
        sa.Column("source_kind", sa.String(128), nullable=False),
        sa.Column("fund_name", sa.String(255), nullable=False),
        sa.Column("ticker", sa.String(32), nullable=False),
        sa.Column("fund_scope", sa.String(64), nullable=False),
        sa.Column("region", sa.String(64), nullable=False),
        sa.Column("date_alignment", sa.String(64), nullable=False),
        *[sa.Column(name, sa.Numeric(38, 12), nullable=True) for name in (
            "shares_outstanding", "shares_delta", "shares_previous_value", "shares_weekly_anchor_value", "shares_weekly_delta",
            "gold_holdings_tonnes", "gold_holdings_tonnes_delta", "gold_holdings_tonnes_previous_value",
            "gold_holdings_tonnes_weekly_anchor_value", "gold_holdings_tonnes_weekly_delta", "gold_holdings_ounces",
            "gold_holdings_ounces_delta", "gold_holdings_ounces_previous_value", "nav_per_share", "total_net_assets_usd",
            "total_net_asset_value_usd", "single_fund_holdings_change_tonnes",
        )],
        *[sa.Column(name, sa.Date(), nullable=True) for name in (
            "shares_reported_on", "shares_previous_reported_on", "shares_weekly_anchor_date", "gold_holdings_tonnes_reported_on",
            "gold_holdings_tonnes_previous_reported_on", "gold_holdings_tonnes_weekly_anchor_date", "gold_holdings_ounces_previous_reported_on",
            "nav_reported_on", "total_net_assets_reported_on", "total_net_asset_value_reported_on",
        )],
        sa.Column("single_fund_holdings_change_kind", sa.String(64), nullable=False),
        sa.Column("provider_role", sa.String(64), nullable=False),
        sa.Column("verification_status", sa.String(64), nullable=False),
        sa.Column("source_tier", sa.String(64), nullable=False),
        sa.Column("missing_data", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["result_id"], ["flow_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id", name="uq_flow_etf_result"),
    )
    op.create_index("ix_flow_etf_result_id", "flow_etf_observation", ["result_id"])

    op.create_table(
        "flow_cot_report",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("report_type", sa.String(32), nullable=False),
        sa.Column("readiness", sa.String(16), nullable=False),
        sa.Column("freshness_status", sa.String(16), nullable=False),
        sa.Column("quality_status", sa.String(16), nullable=False),
        sa.Column("alignment_status", sa.String(16), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("previous_report_date", sa.Date(), nullable=True),
        sa.Column("open_interest_value", sa.Numeric(38, 12), nullable=True),
        sa.Column("open_interest_previous", sa.Numeric(38, 12), nullable=True),
        sa.Column("open_interest_delta", sa.Numeric(38, 12), nullable=True),
        sa.Column("open_interest_unit", sa.String(32), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.CheckConstraint("report_type IN ('futures_only', 'combined')", name="ck_flow_cot_report_type"),
        sa.ForeignKeyConstraint(["result_id"], ["flow_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id", "report_type", name="uq_flow_cot_report_type"),
        sa.UniqueConstraint("result_id", "id", name="uq_flow_cot_report_owner"),
    )
    op.create_index("ix_flow_cot_report_result_id", "flow_cot_report", ["result_id"])

    op.create_table(
        "flow_cot_group",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("report_id", sa.String(36), nullable=False),
        sa.Column("group_name", sa.String(32), nullable=False),
        *[sa.Column(name, sa.Numeric(38, 12), nullable=True) for name in (
            "latest_long", "latest_short", "latest_net", "previous_long", "previous_short", "previous_net",
            "delta_long", "delta_short", "delta_net",
        )],
        sa.Column("unit", sa.String(32), nullable=False),
        sa.CheckConstraint("group_name IN ('managed_money', 'producer_merchant', 'swap_dealers', 'other_reportables')", name="ck_flow_cot_group_name"),
        sa.ForeignKeyConstraint(["result_id"], ["flow_result.result_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["result_id", "report_id"], ["flow_cot_report.result_id", "flow_cot_report.id"], ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("report_id", "group_name", name="uq_flow_cot_group_name"),
    )
    op.create_index("ix_flow_cot_group_result_id", "flow_cot_group", ["result_id"])
    op.create_index("ix_flow_cot_group_report_id", "flow_cot_group", ["report_id"])

    op.create_table(
        "flow_cot_diagnostic",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("report_type", sa.String(32), nullable=True),
        sa.Column("group_name", sa.String(32), nullable=True),
        sa.Column("diagnostic_code", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("classification", sa.String(64), nullable=True),
        sa.Column("classification_status", sa.String(32), nullable=True),
        sa.Column("window_key", sa.String(32), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("limitation", sa.Text(), nullable=True),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name="ck_flow_cot_diagnostic_ordinal"),
        sa.ForeignKeyConstraint(["result_id"], ["flow_result.result_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_id", "ordinal", name="uq_flow_cot_diagnostic_order"),
    )
    op.create_index("ix_flow_cot_diagnostic_result_id", "flow_cot_diagnostic", ["result_id"])
    _install_immutability()


def downgrade() -> None:
    # Refuse a destructive downgrade.  This keeps typed history and its
    # 0027 parent intact until an explicit archival operation is designed.
    for table in _TABLES:
        if _has_rows(table):
            raise RuntimeError("refusing destructive downgrade of populated 0028 flow result tables")
    _remove_immutability()
    for table in (
        "flow_cot_diagnostic", "flow_cot_group", "flow_cot_report", "flow_etf_observation",
        "flow_result_attempt",
        "flow_result_input", "flow_result_alias", "flow_result",
    ):
        op.drop_table(table)
