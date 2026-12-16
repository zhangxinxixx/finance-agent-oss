"""Frozen additive CME source evidence foundation; no existing writer is changed."""

from alembic import op
import sqlalchemy as sa

revision = "20261024_0015"
down_revision = "20261012_0014"
branch_labels = None
depends_on = None

TABLES = (
    "cme_parse_evidence",
    "cme_source_selection_guard",
    "cme_detail_field_coverage",
    "cme_selected_evidence_binding",
    "cme_total_observation",
    "cme_detail_aggregate",
    "cme_selected_evidence_fact",
    "cme_total_resolution",
    "cme_total_check",
    "cme_total_resolution_member",
)
IMMUTABLE = (
    "cme_parse_evidence",
    "cme_detail_field_coverage",
    "cme_selected_evidence_binding",
    "cme_total_observation",
    "cme_detail_aggregate",
    "cme_selected_evidence_fact",
    "cme_total_resolution",
    "cme_total_check",
    "cme_total_resolution_member",
)


def upgrade():
    bind = op.get_bind()
    op.create_table(
        "cme_parse_evidence",
        sa.Column("bundle_transaction_id", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("source_raw_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("raw_sha256", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("edition_fingerprint", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("parser_version", sa.String(length=128), nullable=False, primary_key=False),
        sa.Column("schema_version", sa.String(length=128), nullable=False, primary_key=False),
        sa.Column("config_version", sa.String(length=128), nullable=False, primary_key=False),
        sa.Column("product_code", sa.String(length=16), nullable=False, primary_key=False),
        sa.Column("trade_date", sa.Date(), nullable=False, primary_key=False),
        sa.Column("report_date", sa.Date(), nullable=False, primary_key=False),
        sa.Column("phase", sa.String(length=16), nullable=False, primary_key=False),
        sa.Column("scope", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("page_start", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("page_end", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("expected_rows", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("parsed_rows", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("skipped_rows", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("skip_reason", sa.Text(), nullable=True, primary_key=False),
        sa.Column("parse_available_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.Column("id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint(
            "length(raw_sha256)=64 AND length(edition_fingerprint)=64 AND length(content_hash)=64",
            name="ck_cme_evidence_hashes",
        ),
        sa.CheckConstraint("page_start > 0 AND page_end >= page_start", name="ck_cme_evidence_pages"),
        sa.CheckConstraint("phase IN ('PRELIMINARY','FINAL')", name="ck_cme_evidence_phase"),
        sa.CheckConstraint(
            "expected_rows >= 0 AND parsed_rows >= 0 AND skipped_rows >= 0 AND parsed_rows + skipped_rows = expected_rows",
            name="ck_cme_evidence_rows",
        ),
        sa.ForeignKeyConstraint(["source_raw_id"], ["cme_raw_files.id"], name=None, ondelete="RESTRICT"),
        sa.UniqueConstraint("raw_sha256", "edition_fingerprint", name="uq_cme_evidence_edition"),
    )
    op.create_index("ix_cme_parse_evidence_source_raw_id", "cme_parse_evidence", ["source_raw_id"])
    op.create_table(
        "cme_source_selection_guard",
        sa.Column("product_code", sa.String(length=16), nullable=False, primary_key=True),
        sa.Column("trade_date", sa.Date(), nullable=False, primary_key=True),
        sa.Column("source_generation", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("selected_report_date", sa.Date(), nullable=True, primary_key=False),
        sa.Column("selected_receipt_id", sa.Integer(), nullable=True, primary_key=False),
        sa.Column("selected_fingerprint", sa.String(length=64), nullable=True, primary_key=False),
        sa.Column("status", sa.String(length=16), nullable=False, primary_key=False),
        sa.Column("reason", sa.Text(), nullable=True, primary_key=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint("source_generation >= 0", name="ck_cme_guard_generation"),
        sa.CheckConstraint("selected_fingerprint IS NULL OR length(selected_fingerprint)=64", name="ck_cme_guard_hash"),
        sa.CheckConstraint(
            "status<>'ready' OR (selected_report_date IS NOT NULL AND selected_fingerprint IS NOT NULL AND selected_receipt_id IS NOT NULL)",
            name="ck_cme_guard_ready",
        ),
        sa.CheckConstraint("status IN ('pending','ready','blocked')", name="ck_cme_guard_status"),
        sa.ForeignKeyConstraint(["selected_receipt_id"], ["dwh_load_batch.id"], name=None, ondelete="RESTRICT"),
    )
    op.create_table(
        "cme_detail_field_coverage",
        sa.Column("evidence_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("scope", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("expiry", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("strike", sa.Numeric(precision=24, scale=8), nullable=False, primary_key=False),
        sa.Column("side", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("source_page", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("row_locator", sa.String(length=128), nullable=False, primary_key=False),
        sa.Column("field_code", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("observed_value", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("presence", sa.String(length=16), nullable=False, primary_key=False),
        sa.Column("included", sa.Boolean(), nullable=False, primary_key=False),
        sa.Column("skip_reason", sa.Text(), nullable=True, primary_key=False),
        sa.Column("id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint(
            "side IN ('CALL','PUT') AND strike >= 0 AND source_page > 0", name="ck_cme_coverage_contract"
        ),
        sa.CheckConstraint(
            "field_code IN ('outcry_volume','globex_volume','pnt_volume','open_interest','oi_change')",
            name="ck_cme_coverage_field",
        ),
        sa.CheckConstraint(
            "presence IN ('present','missing','unparsed','ambiguous','skipped')", name="ck_cme_coverage_presence"
        ),
        sa.CheckConstraint("included OR skip_reason IS NOT NULL", name="ck_cme_coverage_skip"),
        sa.CheckConstraint(
            "(presence='present' AND observed_value IS NOT NULL) OR (presence<>'present' AND observed_value IS NULL)",
            name="ck_cme_coverage_value_presence",
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["cme_parse_evidence.id"], name=None, ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "evidence_id", "scope", "source_page", "row_locator", "field_code", name="uq_cme_detail_coverage"
        ),
    )
    op.create_index("ix_cme_detail_field_coverage_evidence_id", "cme_detail_field_coverage", ["evidence_id"])
    op.create_table(
        "cme_selected_evidence_binding",
        sa.Column("evidence_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("selected_receipt_id", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("selection_fingerprint", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("fact_count", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("source_generation", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("input_known_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.Column("status", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("reason", sa.Text(), nullable=True, primary_key=False),
        sa.Column("id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint("fact_count >= 0 AND source_generation >= 0", name="ck_cme_binding_count"),
        sa.CheckConstraint("length(selection_fingerprint)=64", name="ck_cme_binding_hash"),
        sa.CheckConstraint("status IN ('matched','unknown','rejected')", name="ck_cme_binding_status"),
        sa.ForeignKeyConstraint(["evidence_id"], ["cme_parse_evidence.id"], name=None, ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["selected_receipt_id"], ["dwh_load_batch.id"], name=None, ondelete="RESTRICT"),
        sa.UniqueConstraint("id", "evidence_id", name="uq_cme_binding_evidence"),
        sa.UniqueConstraint(
            "selected_receipt_id", "selection_fingerprint", "evidence_id", name="uq_cme_selected_evidence"
        ),
    )
    op.create_index(
        "ix_cme_selected_evidence_binding_selected_receipt_id", "cme_selected_evidence_binding", ["selected_receipt_id"]
    )
    op.create_index("ix_cme_selected_evidence_binding_evidence_id", "cme_selected_evidence_binding", ["evidence_id"])
    op.create_table(
        "cme_total_observation",
        sa.Column("evidence_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("scope", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("expiry", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("side", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("total_role", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("source_page", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("row_locator", sa.String(length=128), nullable=False, primary_key=False),
        sa.Column("occurrence_ordinal", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("field_code", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("observed_value", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("presence", sa.String(length=16), nullable=False, primary_key=False),
        sa.Column("reason", sa.Text(), nullable=True, primary_key=False),
        sa.Column("id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint(
            "field_code IN ('outcry_volume','globex_volume','pnt_volume','open_interest','oi_change')",
            name="ck_cme_total_field",
        ),
        sa.CheckConstraint("source_page > 0 AND occurrence_ordinal >= 0", name="ck_cme_total_location"),
        sa.CheckConstraint(
            "field_code='oi_change' OR observed_value IS NULL OR observed_value >= 0", name="ck_cme_total_nonnegative"
        ),
        sa.CheckConstraint(
            "presence IN ('present','missing','unparsed','ambiguous','skipped')", name="ck_cme_total_presence"
        ),
        sa.CheckConstraint("side IN ('CALL','PUT')", name="ck_cme_total_side"),
        sa.CheckConstraint(
            "(presence='present' AND observed_value IS NOT NULL) OR (presence<>'present' AND observed_value IS NULL)",
            name="ck_cme_total_value_presence",
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["cme_parse_evidence.id"], name=None, ondelete="RESTRICT"),
        sa.UniqueConstraint("evidence_id", "id", name="uq_cme_total_evidence_id"),
        sa.UniqueConstraint(
            "evidence_id", "id", "scope", "expiry", "side", "total_role", "field_code", name="uq_cme_total_group_id"
        ),
        sa.UniqueConstraint("evidence_id", "occurrence_ordinal", "field_code", name="uq_cme_total_occurrence"),
    )
    op.create_index("ix_cme_total_observation_evidence_id", "cme_total_observation", ["evidence_id"])
    op.create_table(
        "cme_detail_aggregate",
        sa.Column("binding_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("scope", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("expiry", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("side", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("rule_version", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("outcry_volume", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("globex_volume", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("pnt_volume", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("open_interest", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("oi_change", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint("row_count >= 0", name="ck_cme_aggregate_rows"),
        sa.ForeignKeyConstraint(["binding_id"], ["cme_selected_evidence_binding.id"], name=None, ondelete="RESTRICT"),
        sa.UniqueConstraint("binding_id", "id", "scope", "expiry", "side", name="uq_cme_aggregate_binding"),
        sa.UniqueConstraint("binding_id", "scope", "expiry", "side", "rule_version", name="uq_cme_detail_aggregate"),
    )
    op.create_index("ix_cme_detail_aggregate_binding_id", "cme_detail_aggregate", ["binding_id"])
    op.create_table(
        "cme_selected_evidence_fact",
        sa.Column("binding_id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("warehouse_fact_id", sa.Integer(), nullable=False, primary_key=True),
        sa.Column("batch_id", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("source_record_id", sa.String(length=255), nullable=False, primary_key=False),
        sa.Column("version_sha256", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("source_page", sa.Integer(), nullable=False, primary_key=False),
        sa.Column("row_locator", sa.String(length=128), nullable=False, primary_key=False),
        sa.ForeignKeyConstraint(["warehouse_fact_id"], ["dwh_fact_cme_option.id"], name=None, ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["dwh_load_batch.id"], name=None, ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["binding_id"], ["cme_selected_evidence_binding.id"], name=None, ondelete="RESTRICT"),
        sa.UniqueConstraint("binding_id", "source_page", "row_locator", name="uq_cme_binding_row"),
        sa.UniqueConstraint("binding_id", "source_record_id", "version_sha256", name="uq_cme_binding_source_version"),
    )
    op.create_index("ix_cme_selected_evidence_fact_batch_id", "cme_selected_evidence_fact", ["batch_id"])
    op.create_table(
        "cme_total_resolution",
        sa.Column("evidence_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("scope", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("expiry", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("side", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("total_role", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("field_code", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("rule_version", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("candidate_count", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("distinct_value_count", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("selected_observation_id", sa.String(length=36), nullable=True, primary_key=False),
        sa.Column("resolved_value", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("status", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("reason", sa.Text(), nullable=True, primary_key=False),
        sa.Column("id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint(
            "candidate_count >= 0 AND distinct_value_count >= 0 AND distinct_value_count <= candidate_count",
            name="ck_cme_resolution_counts",
        ),
        sa.CheckConstraint(
            "field_code IN ('outcry_volume','globex_volume','pnt_volume','open_interest','oi_change')",
            name="ck_cme_resolution_field",
        ),
        sa.CheckConstraint(
            "status IN ('single','identical_duplicate','missing','incomplete','conflict')",
            name="ck_cme_resolution_status",
        ),
        sa.CheckConstraint(
            "(status IN ('single','identical_duplicate') AND resolved_value IS NOT NULL AND selected_observation_id IS NOT NULL AND distinct_value_count=1) OR (status NOT IN ('single','identical_duplicate') AND resolved_value IS NULL AND selected_observation_id IS NULL)",
            name="ck_cme_resolution_value",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "selected_observation_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_observation.evidence_id",
                "cme_total_observation.id",
                "cme_total_observation.scope",
                "cme_total_observation.expiry",
                "cme_total_observation.side",
                "cme_total_observation.total_role",
                "cme_total_observation.field_code",
            ],
            name=None,
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["evidence_id"], ["cme_parse_evidence.id"], name=None, ondelete="RESTRICT"),
        sa.UniqueConstraint("evidence_id", "id", name="uq_cme_resolution_evidence"),
        sa.UniqueConstraint(
            "evidence_id",
            "id",
            "scope",
            "expiry",
            "side",
            "total_role",
            "field_code",
            name="uq_cme_resolution_group_id",
        ),
        sa.UniqueConstraint(
            "evidence_id",
            "scope",
            "expiry",
            "side",
            "total_role",
            "field_code",
            "rule_version",
            name="uq_cme_total_resolution",
        ),
    )
    op.create_index("ix_cme_total_resolution_evidence_id", "cme_total_resolution", ["evidence_id"])
    op.create_table(
        "cme_total_check",
        sa.Column("binding_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("evidence_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("aggregate_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("scope", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("expiry", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("side", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("total_role", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("resolution_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.Column("field_code", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("expected", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("actual", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("diff", sa.BigInteger(), nullable=True, primary_key=False),
        sa.Column("tolerance", sa.BigInteger(), nullable=False, primary_key=False),
        sa.Column("status", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("reason", sa.Text(), nullable=True, primary_key=False),
        sa.Column("id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, primary_key=False),
        sa.CheckConstraint(
            "(status='unknown' AND diff IS NULL) OR (expected IS NOT NULL AND actual IS NOT NULL AND diff IS NOT NULL AND diff=actual-expected AND ((status='pass' AND diff=0) OR (status='fail' AND diff<>0)))",
            name="ck_cme_check_arithmetic",
        ),
        sa.CheckConstraint(
            "field_code IN ('outcry_volume','globex_volume','pnt_volume','open_interest','oi_change')",
            name="ck_cme_check_field",
        ),
        sa.CheckConstraint("status IN ('pass','fail','unknown')", name="ck_cme_check_status"),
        sa.CheckConstraint("tolerance=0", name="ck_cme_check_tolerance"),
        sa.ForeignKeyConstraint(
            ["binding_id", "aggregate_id", "scope", "expiry", "side"],
            [
                "cme_detail_aggregate.binding_id",
                "cme_detail_aggregate.id",
                "cme_detail_aggregate.scope",
                "cme_detail_aggregate.expiry",
                "cme_detail_aggregate.side",
            ],
            name=None,
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["binding_id", "evidence_id"],
            ["cme_selected_evidence_binding.id", "cme_selected_evidence_binding.evidence_id"],
            name=None,
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "resolution_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_resolution.evidence_id",
                "cme_total_resolution.id",
                "cme_total_resolution.scope",
                "cme_total_resolution.expiry",
                "cme_total_resolution.side",
                "cme_total_resolution.total_role",
                "cme_total_resolution.field_code",
            ],
            name=None,
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("aggregate_id", "field_code", name="uq_cme_total_check"),
    )
    op.create_index("ix_cme_total_check_evidence_id", "cme_total_check", ["evidence_id"])
    op.create_index("ix_cme_total_check_binding_id", "cme_total_check", ["binding_id"])
    op.create_table(
        "cme_total_resolution_member",
        sa.Column("resolution_id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("observation_id", sa.String(length=36), nullable=False, primary_key=True),
        sa.Column("scope", sa.String(length=64), nullable=False, primary_key=False),
        sa.Column("expiry", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("side", sa.String(length=8), nullable=False, primary_key=False),
        sa.Column("total_role", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("field_code", sa.String(length=32), nullable=False, primary_key=False),
        sa.Column("evidence_id", sa.String(length=36), nullable=False, primary_key=False),
        sa.ForeignKeyConstraint(
            ["evidence_id", "resolution_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_resolution.evidence_id",
                "cme_total_resolution.id",
                "cme_total_resolution.scope",
                "cme_total_resolution.expiry",
                "cme_total_resolution.side",
                "cme_total_resolution.total_role",
                "cme_total_resolution.field_code",
            ],
            name=None,
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "observation_id", "scope", "expiry", "side", "total_role", "field_code"],
            [
                "cme_total_observation.evidence_id",
                "cme_total_observation.id",
                "cme_total_observation.scope",
                "cme_total_observation.expiry",
                "cme_total_observation.side",
                "cme_total_observation.total_role",
                "cme_total_observation.field_code",
            ],
            name=None,
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_cme_total_resolution_member_evidence_id", "cme_total_resolution_member", ["evidence_id"])
    if bind.dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION cme_evidence_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'CME evidence is immutable' USING ERRCODE = '23514';
        END $$""")
        op.execute("""CREATE FUNCTION cme_evidence_require_bundle_transaction() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM cme_parse_evidence
                WHERE id=NEW.evidence_id AND bundle_transaction_id = txid_current()) THEN
                RAISE EXCEPTION 'CME parse children must be frozen in the header transaction' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$""")
        op.execute("""CREATE FUNCTION cme_evidence_stamp_transaction() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            NEW.bundle_transaction_id := txid_current();
            RETURN NEW;
        END $$""")
        op.execute(
            "CREATE TRIGGER cme_bundle_transaction BEFORE INSERT ON cme_parse_evidence FOR EACH ROW EXECUTE FUNCTION cme_evidence_stamp_transaction()"
        )
        for name in IMMUTABLE:
            op.execute(
                f'CREATE TRIGGER cme_immutable BEFORE UPDATE OR DELETE ON "{name}" FOR EACH ROW EXECUTE FUNCTION cme_evidence_reject_mutation()'
            )
        for name in ("cme_total_observation", "cme_detail_field_coverage"):
            op.execute(
                f'CREATE TRIGGER cme_bundle_frozen BEFORE INSERT ON "{name}" FOR EACH ROW EXECUTE FUNCTION cme_evidence_require_bundle_transaction()'
            )


def downgrade():
    bind = op.get_bind()
    # Hold the complete table set before checking emptiness: concurrent writes cannot
    # commit between the check and DROP.
    if bind.dialect.name == "postgresql":
        quoted = ", ".join(chr(34) + name + chr(34) for name in TABLES)
        bind.execute(sa.text(f"LOCK TABLE {quoted} IN ACCESS EXCLUSIVE MODE"))
    # Never drop collected evidence or coordination state as an ordinary rollback.
    for name in TABLES:
        if bind.execute(sa.text(f'SELECT 1 FROM "{name}" LIMIT 1')).first() is not None:
            raise RuntimeError(
                "refusing to drop populated CME evidence/guard tables; retain schema and roll back application"
            )
    for name in reversed(TABLES):
        op.drop_table(name)
    if bind.dialect.name == "postgresql":
        op.execute("DROP FUNCTION cme_evidence_reject_mutation()")
        op.execute("DROP FUNCTION cme_evidence_require_bundle_transaction()")
        op.execute("DROP FUNCTION cme_evidence_stamp_transaction()")
