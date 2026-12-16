"""Allow a decision to reuse exact typed inputs frozen in the same transaction."""

from alembic import op
import sqlalchemy as sa


revision = "20261213_0041"
down_revision = "20261212_0040"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name == "sqlite":
        op.execute(
            "ALTER TABLE cme_result_version ADD COLUMN input_owner_result_id VARCHAR(36) "
            "CONSTRAINT fk_cme_result_input_owner REFERENCES cme_result_version(id) ON DELETE RESTRICT"
        )
    else:
        op.add_column("cme_result_version", sa.Column("input_owner_result_id", sa.String(36)))
        op.create_foreign_key(
            "fk_cme_result_input_owner", "cme_result_version", "cme_result_version",
            ["input_owner_result_id"], ["id"], ondelete="RESTRICT",
        )
    op.create_index(
        "ix_cme_result_version_input_owner_result_id", "cme_result_version", ["input_owner_result_id"]
    )
    if op.get_bind().dialect.name == "sqlite":
        return
    op.execute("""
        CREATE FUNCTION cme_decision_input_owner_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE owner cme_result_version%ROWTYPE;
        BEGIN
            IF TG_TABLE_NAME = 'cme_result_input' THEN
                IF EXISTS (SELECT 1 FROM cme_result_version
                            WHERE (id = NEW.result_id AND input_owner_result_id IS NOT NULL)
                               OR input_owner_result_id = NEW.result_id) THEN
                    RAISE EXCEPTION 'CME shared decision inputs are frozen' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.input_owner_result_id IS NULL THEN
                RETURN NEW;
            END IF;
            SELECT * INTO owner FROM cme_result_version WHERE id = NEW.input_owner_result_id;
            IF NOT FOUND OR NEW.result_kind <> 'cme_options_decision' OR owner.id = NEW.id
                OR owner.input_owner_result_id IS NOT NULL
                OR owner.created_transaction_id IS DISTINCT FROM txid_current()
                OR NULLIF(NEW.history_input_set_hash, '') IS NULL
                OR ROW(owner.result_kind, owner.structure_result_id, owner.previous_structure_result_id,
                       owner.input_set_hash, owner.history_input_set_hash, owner.schema_version,
                       owner.algorithm_version, owner.namespace, owner.asset, owner.domain, owner.product_code,
                       owner.business_date, owner.trade_date, owner.source_phase, owner.mode, owner.price_input_version,
                       owner.input_known_at)
                   IS DISTINCT FROM
                   ROW(NEW.result_kind, NEW.structure_result_id, NEW.previous_structure_result_id,
                       NEW.input_set_hash, NEW.history_input_set_hash, NEW.schema_version,
                       NEW.algorithm_version, NEW.namespace, NEW.asset, NEW.domain, NEW.product_code,
                       NEW.business_date, NEW.trade_date, NEW.source_phase, NEW.mode, NEW.price_input_version,
                       NEW.input_known_at)
                OR NOT EXISTS (SELECT 1 FROM cme_result_input WHERE result_id = owner.id AND role = 'current')
                OR EXISTS (SELECT 1 FROM cme_result_input WHERE result_id = owner.id
                             AND (role NOT IN ('current', 'history') OR binding_id IS NULL
                                  OR binding_status IS DISTINCT FROM 'matched' OR source_generation IS NULL
                                  OR selection_fingerprint IS NULL OR guard_fingerprint IS NULL)) THEN
                RAISE EXCEPTION 'invalid CME decision input owner' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER cme_decision_input_owner_guard BEFORE INSERT ON cme_result_version
        FOR EACH ROW WHEN (NEW.input_owner_result_id IS NOT NULL)
        EXECUTE FUNCTION cme_decision_input_owner_guard()
    """)
    op.execute("""
        CREATE TRIGGER cme_decision_input_owner_guard BEFORE INSERT ON cme_result_input
        FOR EACH ROW EXECUTE FUNCTION cme_decision_input_owner_guard()
    """)


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Do not let a writer commit a new owner between the check and DROP COLUMN.
        op.execute("LOCK TABLE cme_result_version, cme_result_input IN ACCESS EXCLUSIVE MODE")
    if bind.execute(sa.text(
        "SELECT 1 FROM cme_result_version WHERE input_owner_result_id IS NOT NULL LIMIT 1"
    )).first() is not None:
        raise RuntimeError("Cannot discard shared CME decision input ownership")
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER cme_decision_input_owner_guard ON cme_result_input")
        op.execute("DROP TRIGGER cme_decision_input_owner_guard ON cme_result_version")
        op.execute("DROP FUNCTION cme_decision_input_owner_guard()")
        op.drop_constraint("fk_cme_result_input_owner", "cme_result_version", type_="foreignkey")
    op.drop_index("ix_cme_result_version_input_owner_result_id", table_name="cme_result_version")
    op.drop_column("cme_result_version", "input_owner_result_id")
