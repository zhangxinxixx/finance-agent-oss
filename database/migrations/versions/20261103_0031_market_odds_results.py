"""Frozen external market odds evidence store. No runtime model imports.

Revision: 20261103_0031; parent: real calendar revision 20261103_0030.
"""

from alembic import op
import sqlalchemy as sa

revision = "20261103_0031"
down_revision = "20261103_0030"
branch_labels = None
depends_on = None

TABLES = (
    "market_odds_request",
    "market_odds_result",
    "market_odds_alias",
    "market_odds_document",
    "market_odds_point",
    "market_odds_publication",
    "market_odds_source_binding",
    "market_odds_comparison",
    "market_odds_field_origin",
    "market_odds_outcome_member",
    "market_odds_validation_flag",
    "market_odds_qualification_check",
)


def upgrade():
    op.create_table(
        "market_odds_request",
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("request_id", sa.String(255), nullable=False),
        sa.Column("run_id", sa.String(255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("business_date", "request_id"),
        sa.UniqueConstraint("business_date", "request_id", "run_id", "requested_at"),
    )
    op.create_table(
        "market_odds_result",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("domain", sa.String(32), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("parse_id", sa.String(255), nullable=False),
        sa.Column("parse_hash", sa.String(64), nullable=False),
        sa.Column("result_version", sa.String(128), nullable=False),
        sa.Column("schema_version", sa.String(128), nullable=False),
        sa.Column("parser_version", sa.String(128), nullable=False),
        sa.Column("qualification_version", sa.String(128), nullable=False),
        sa.Column("article_id", sa.String(255), nullable=False),
        sa.Column("feature_id", sa.String(255), nullable=False),
        sa.Column("parser_run_id", sa.String(255), nullable=False),
        sa.Column("report_id", sa.String(255), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("feature_schema_version", sa.String(255), nullable=True),
        sa.Column("source_verification_status", sa.String(32), nullable=False),
        sa.Column("extraction_status", sa.String(32), nullable=False),
        sa.Column("panel_count", sa.Integer(), nullable=True),
        sa.Column("source_kind", sa.String(64), nullable=False),
        sa.Column("data_category", sa.String(32), nullable=False),
        sa.Column("provider_role", sa.String(32), nullable=False),
        sa.Column("point_count", sa.Integer(), nullable=False),
        sa.Column("binding_count", sa.Integer(), nullable=False),
        sa.Column("input_set_hash", sa.String(64), nullable=False),
        sa.Column("identity_hash", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("policy_version", sa.String(128), nullable=False),
        sa.Column("policy_evidence_binding_id", sa.String(255), nullable=True),
        sa.Column("max_spread", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("min_liquidity", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("sum_tolerance", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.PrimaryKeyConstraint("result_id"),
        sa.CheckConstraint("domain = 'external_evidence'"),
        sa.CheckConstraint("source_kind = 'jin10_external_market_odds'"),
        sa.CheckConstraint("data_category = 'external_opinion' AND provider_role = 'supplemental_source'"),
        sa.CheckConstraint(
            "length(identity_hash)=64 AND length(input_set_hash)=64 AND length(content_hash)=64 AND length(parse_hash)=64"
        ),
        sa.CheckConstraint("point_count >= 0 AND binding_count >= 0"),
        sa.CheckConstraint("computed_at >= generated_at"),
        sa.CheckConstraint("panel_count IS NULL OR panel_count >= 0"),
        sa.CheckConstraint(
            "source_verification_status IN ('unknown','single_source','multi_source_supported','conflicted')"
        ),
        sa.CheckConstraint("extraction_status IN ('unknown','accepted','needs_review','rejected')"),
        sa.UniqueConstraint("identity_hash"),
    )
    op.create_index("ix_market_odds_result_business_date", "market_odds_result", ["business_date"], unique=False)
    op.create_table(
        "market_odds_alias",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.String(255), nullable=False),
        sa.PrimaryKeyConstraint("result_id", "kind"),
        sa.CheckConstraint("kind IN ('report','feature','parser_run')"),
        sa.ForeignKeyConstraint(["result_id"], ["market_odds_result.result_id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_market_odds_alias_value", "market_odds_alias", ["value"], unique=False)
    op.create_table(
        "market_odds_document",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("template_version", sa.String(128), nullable=False),
        sa.Column("parent_content_hash", sa.String(64), nullable=False),
        sa.Column("document_hash", sa.String(64), nullable=False),
        sa.Column("json_document", sa.Text(), nullable=False),
        sa.Column("markdown_document", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("result_id"),
        sa.ForeignKeyConstraint(["result_id"], ["market_odds_result.result_id"], ondelete="RESTRICT"),
    )
    op.create_table(
        "market_odds_point",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("point_id", sa.String(255), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.String(255), nullable=False),
        sa.Column("panel_id", sa.String(255), nullable=False),
        sa.Column("asset", sa.String(128), nullable=False),
        sa.Column("event", sa.String(255), nullable=False),
        sa.Column("predicate", sa.String(255), nullable=False),
        sa.Column("target_numeric", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("target_text", sa.Text(), nullable=True),
        sa.Column("unit", sa.String(128), nullable=True),
        sa.Column("horizon_start", sa.Date(), nullable=True),
        sa.Column("horizon_end", sa.Date(), nullable=True),
        sa.Column("probability", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=False),
        sa.Column("probability_raw", sa.Text(), nullable=False),
        sa.Column("probability_semantics", sa.String(255), nullable=False),
        sa.Column("extraction_status", sa.String(32), nullable=False),
        sa.Column("extraction_confidence", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=False),
        sa.Column("original_text", sa.Text(), nullable=False),
        sa.Column("outcome_label", sa.Text(), nullable=True),
        sa.Column("direction", sa.String(16), nullable=True),
        sa.Column("validation_flags_known", sa.Boolean(), nullable=False),
        sa.Column("anchor_kind", sa.String(16), nullable=False),
        sa.Column("anchor_page_no", sa.Integer(), nullable=True),
        sa.Column("anchor_figure_id", sa.String(255), nullable=True),
        sa.Column("anchor_json_locator", sa.Text(), nullable=True),
        sa.Column("bbox_x1", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("bbox_y1", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("bbox_x2", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("bbox_y2", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("platform_id", sa.String(128), nullable=True),
        sa.Column("contract_id", sa.String(255), nullable=True),
        sa.Column("outcome_id", sa.String(255), nullable=True),
        sa.Column("settlement_rule_version", sa.String(128), nullable=True),
        sa.Column("settlement_rule_hash", sa.String(64), nullable=True),
        sa.Column("quote_basis", sa.String(128), nullable=True),
        sa.Column("quote_observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("time_basis", sa.String(128), nullable=True),
        sa.Column("quote_origin", sa.String(32), nullable=False),
        sa.Column("set_id", sa.String(255), nullable=True),
        sa.Column("mutually_exclusive", sa.Boolean(), nullable=True),
        sa.Column("exhaustive", sa.Boolean(), nullable=True),
        sa.Column("expected_outcomes_known", sa.Boolean(), nullable=False),
        sa.Column("bid", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("ask", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("volume", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("liquidity", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=True),
        sa.Column("readable", sa.Boolean(), nullable=False),
        sa.Column("eligibility", sa.String(16), nullable=False),
        sa.Column("signature", sa.String(64), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("result_id", "point_id"),
        sa.CheckConstraint(
            "(anchor_kind='json' AND anchor_json_locator IS NOT NULL AND anchor_page_no IS NULL AND anchor_figure_id IS NULL AND bbox_x1 IS NULL AND bbox_y1 IS NULL AND bbox_x2 IS NULL AND bbox_y2 IS NULL) OR (anchor_kind='figure' AND anchor_figure_id IS NOT NULL AND anchor_json_locator IS NULL)"
        ),
        sa.CheckConstraint("target_numeric IS NULL OR target_text IS NULL"),
        sa.CheckConstraint("anchor_page_no IS NULL OR anchor_page_no > 0"),
        sa.CheckConstraint("anchor_kind IN ('figure','json')"),
        sa.CheckConstraint("eligibility IN ('eligible','unknown','rejected')"),
        sa.CheckConstraint("quote_origin IN ('secondary_report','primary_quote','unproven')"),
        sa.CheckConstraint("extraction_status IN ('accepted','needs_review','rejected')"),
        sa.CheckConstraint("direction IS NULL OR direction IN ('up','down','neutral','event')"),
        sa.CheckConstraint(
            "CAST(extraction_confidence AS NUMERIC) >= 0 AND CAST(extraction_confidence AS NUMERIC) <= 1"
        ),
        sa.CheckConstraint("CAST(probability AS NUMERIC) >= 0 AND CAST(probability AS NUMERIC) <= 1"),
        sa.ForeignKeyConstraint(["result_id"], ["market_odds_result.result_id"], ondelete="RESTRICT"),
    )
    op.create_table(
        "market_odds_publication",
        sa.Column("event_seq", sa.Integer(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("request_id", sa.String(255), nullable=False),
        sa.Column("event_key", sa.String(255), nullable=False),
        sa.Column("run_id", sa.String(255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("event_seq"),
        sa.ForeignKeyConstraint(
            ["business_date", "request_id", "run_id", "requested_at"],
            [
                "market_odds_request.business_date",
                "market_odds_request.request_id",
                "market_odds_request.run_id",
                "market_odds_request.requested_at",
            ],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("status IN ('pending','ready','failed','unavailable')"),
        sa.CheckConstraint("status <> 'ready' OR result_id IS NOT NULL"),
        sa.CheckConstraint("status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0"),
        sa.ForeignKeyConstraint(["result_id"], ["market_odds_result.result_id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("business_date", "request_id", "event_key"),
    )
    op.create_index(
        "ix_market_odds_latest", "market_odds_publication", ["business_date", "requested_at", "event_seq"], unique=False
    )
    op.create_table(
        "market_odds_source_binding",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("binding_id", sa.String(255), nullable=False),
        sa.Column("record_kind", sa.String(16), nullable=False),
        sa.Column("record_id", sa.String(255), nullable=True),
        sa.Column("raw_file_id", sa.String(36), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("source_key", sa.String(128), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("locator", sa.Text(), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("verification", sa.String(16), nullable=False),
        sa.Column("binding_hash", sa.String(64), nullable=False),
        sa.Column("raw_file_collected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw_load_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("news_fact_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("result_id", "binding_id"),
        sa.CheckConstraint("record_kind IN ('raw_file','raw_load','news_fact','unregistered')"),
        sa.CheckConstraint("verification IN ('verified','unproven')"),
        sa.CheckConstraint("role IN ('report','primary_quote','qualification_rule')"),
        sa.CheckConstraint(
            "(record_kind='unregistered' AND raw_file_collected_at IS NULL AND raw_load_completed_at IS NULL AND news_fact_fetched_at IS NULL) OR "
            "(record_kind='raw_file' AND raw_file_collected_at IS NOT NULL AND raw_load_completed_at IS NULL AND news_fact_fetched_at IS NULL) OR "
            "(record_kind='raw_load' AND raw_file_collected_at IS NOT NULL AND raw_load_completed_at IS NOT NULL AND news_fact_fetched_at IS NULL) OR "
            "(record_kind='news_fact' AND raw_file_collected_at IS NULL AND raw_load_completed_at IS NULL AND news_fact_fetched_at IS NOT NULL)"
        ),
        sa.CheckConstraint(
            "(verification='unproven' AND record_kind='unregistered' AND record_id IS NULL AND raw_file_id IS NULL AND role='report') OR (verification='verified' AND record_id IS NOT NULL AND length(sha256)=64)"
        ),
        sa.ForeignKeyConstraint(["result_id"], ["market_odds_result.result_id"], ondelete="RESTRICT"),
    )
    op.create_table(
        "market_odds_comparison",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("point_id", sa.String(255), nullable=False),
        sa.Column("previous_result_id", sa.String(36), nullable=False),
        sa.Column("previous_point_id", sa.String(255), nullable=False),
        sa.Column("change_pp", sa.Numeric(38, 18).with_variant(sa.String(80), "sqlite"), nullable=False),
        sa.Column("signature", sa.String(64), nullable=False),
        sa.Column("qualification_version", sa.String(128), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("result_id", "point_id"),
        sa.CheckConstraint("status='adopted'"),
        sa.ForeignKeyConstraint(
            ["previous_result_id", "previous_point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_table(
        "market_odds_field_origin",
        sa.Column("field", sa.String(128), nullable=False),
        sa.Column("binding_id", sa.String(255), nullable=False),
        sa.Column("locator", sa.Text(), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("point_id", sa.String(255), nullable=False),
        sa.PrimaryKeyConstraint("field", "result_id", "point_id"),
        sa.ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["result_id", "binding_id"],
            ["market_odds_source_binding.result_id", "market_odds_source_binding.binding_id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_table(
        "market_odds_outcome_member",
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("outcome_id", sa.String(255), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("point_id", sa.String(255), nullable=False),
        sa.PrimaryKeyConstraint("ordinal", "result_id", "point_id"),
        sa.ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("result_id", "point_id", "outcome_id"),
    )
    op.create_table(
        "market_odds_qualification_check",
        sa.Column("code", sa.String(128), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("version", sa.String(128), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("point_id", sa.String(255), nullable=False),
        sa.PrimaryKeyConstraint("code", "result_id", "point_id"),
        sa.CheckConstraint("status IN ('pass','unknown','reject')"),
        sa.ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_table(
        "market_odds_validation_flag",
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("point_id", sa.String(255), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("flag", sa.String(255), nullable=False),
        sa.PrimaryKeyConstraint("result_id", "point_id", "ordinal"),
        sa.CheckConstraint("ordinal >= 0 AND ordinal < 128"),
        sa.ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
    )
    _install_immutability()


def _install_immutability():
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            sa.text("""CREATE FUNCTION market_odds_write_once() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'market odds rows are immutable' USING ERRCODE = '23514';
            END; $$""")
        )
        for table in TABLES:
            op.execute(
                sa.text(
                    f'CREATE TRIGGER "{table}_immutable" BEFORE UPDATE OR DELETE ON "{table}" '
                    "FOR EACH ROW EXECUTE FUNCTION market_odds_write_once()"
                )
            )
    elif op.get_bind().dialect.name == "sqlite":
        for table in TABLES:
            for operation in ("UPDATE", "DELETE"):
                op.execute(
                    sa.text(
                        f'CREATE TRIGGER "{table}_immutable_{operation.lower()}" '
                        f'BEFORE {operation} ON "{table}" BEGIN '
                        "SELECT RAISE(ABORT, 'market odds rows are immutable'); END"
                    )
                )


def downgrade():
    # Check every table before any DDL. env.py also owns a real SQLite DDL
    # transaction so an upstream populated-domain refusal restores this revision.
    if any(op.get_bind().scalar(sa.text(f'SELECT 1 FROM "{table}" LIMIT 1')) is not None for table in TABLES):
        raise RuntimeError("market_odds_downgrade_refused_populated")
    for table in reversed(TABLES):
        op.drop_table(table)
    if op.get_bind().dialect.name == "postgresql":
        op.execute(sa.text("DROP FUNCTION market_odds_write_once()"))
