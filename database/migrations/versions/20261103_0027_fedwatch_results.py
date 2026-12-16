"""Add immutable typed FedWatch factor results.

Revision ID: 20261103_0027
Revises: 20261103_0026

This historical migration is self-contained. It intentionally does not import
mutable runtime model definitions; the typed DDL below is frozen at revision
0027. The 0026 macro migration remains its parent and is never replaced.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261103_0027"
down_revision = "20261103_0026"
branch_labels = None
depends_on = None

_TABLE_NAMES = ["fedwatch_result","fedwatch_result_alias","fedwatch_result_confirmation","fedwatch_result_input","fedwatch_result_meeting","fedwatch_result_quality","fedwatch_result_repricing","fedwatch_result_target","fedwatch_result_comparison","fedwatch_result_confirmation_item","fedwatch_result_coverage","fedwatch_result_distribution","fedwatch_result_horizon","fedwatch_result_repricing_driver","fedwatch_result_comparison_bin"]


def _install_immutability() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("""
            CREATE OR REPLACE FUNCTION fedwatch_result_write_once()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'typed FedWatch results are immutable' USING ERRCODE = '23514';
            END;
            $$
        """))
        for table in _TABLE_NAMES:
            op.execute(sa.text(
                f'CREATE TRIGGER "{table}_write_once" BEFORE UPDATE OR DELETE ON "{table}" '
                "FOR EACH ROW EXECUTE FUNCTION fedwatch_result_write_once()"
            ))
    elif bind.dialect.name == "sqlite":
        for table in _TABLE_NAMES:
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_update" BEFORE UPDATE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed FedWatch results are immutable'); END"
            ))
            op.execute(sa.text(
                f'CREATE TRIGGER IF NOT EXISTS "{table}_immutable_delete" BEFORE DELETE ON "{table}" '
                "BEGIN SELECT RAISE(ABORT, 'typed FedWatch results are immutable'); END"
            ))


def _remove_immutability() -> None:
    bind = op.get_bind()
    for table in _TABLE_NAMES:
        if bind.dialect.name == "postgresql":
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_write_once" ON "{table}"'))
        elif bind.dialect.name == "sqlite":
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_immutable_update"'))
            op.execute(sa.text(f'DROP TRIGGER IF EXISTS "{table}_immutable_delete"'))
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("DROP FUNCTION IF EXISTS fedwatch_result_write_once()"))


def _has_rows(table: str) -> bool:
    return op.get_bind().scalar(sa.text(f'SELECT 1 FROM "{table}" LIMIT 1')) is not None


def upgrade() -> None:
    op.create_table('fedwatch_result',
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('source_snapshot_id', sa.String(length=36), nullable=False),
    sa.Column('source', sa.String(length=128), nullable=False),
    sa.Column('source_content_hash', sa.String(length=64), nullable=True),
    sa.Column('source_as_of', sa.DateTime(timezone=True), nullable=True),
    sa.Column('collected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('evaluated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('computed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('persisted_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('schema_version', sa.String(length=128), nullable=False),
    sa.Column('factor_version', sa.String(length=128), nullable=False),
    sa.Column('rule_version', sa.String(length=128), nullable=False),
    sa.Column('input_set_hash', sa.String(length=64), nullable=False),
    sa.Column('semantic_identity_hash', sa.String(length=64), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('input_identity_status', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('source_health_status', sa.String(length=32), nullable=False),
    sa.Column('source_health_reason', sa.Text(), nullable=True),
    sa.Column('source_health_actionable', sa.Boolean(), nullable=False),
    sa.Column('allowed_staleness_seconds', sa.Integer(), nullable=False),
    sa.Column('research_publishability', sa.String(length=16), nullable=False),
    sa.Column('strategy_eligibility', sa.String(length=16), nullable=False),
    sa.Column('strategy_eligibility_reason', sa.Text(), nullable=True),
    sa.Column('source_refs', sa.JSON(), nullable=False),
    sa.Column('warnings', sa.JSON(), nullable=False),
    sa.Column('factor_metadata', sa.JSON(), nullable=False),
    sa.CheckConstraint("input_identity_status IN ('proven', 'unproven')", name='ck_fedwatch_result_input_identity'),
    sa.CheckConstraint("research_publishability IN ('publishable', 'blocked', 'unknown')", name='ck_fedwatch_result_research_publishability'),
    sa.CheckConstraint("strategy_eligibility IN ('eligible', 'blocked', 'unknown')", name='ck_fedwatch_result_strategy_eligibility'),
    sa.CheckConstraint('length(content_hash)=64', name='ck_fedwatch_result_content_hash'),
    sa.CheckConstraint('length(input_set_hash)=64', name='ck_fedwatch_result_input_hash'),
    sa.CheckConstraint('length(semantic_identity_hash)=64', name='ck_fedwatch_result_identity_hash'),
    sa.PrimaryKeyConstraint('result_id'),
    sa.UniqueConstraint('semantic_identity_hash', name='uq_fedwatch_result_semantic_identity')
    )
    op.create_index(op.f('ix_fedwatch_result_source_snapshot_id'), 'fedwatch_result', ['source_snapshot_id'], unique=False)
    op.create_table('fedwatch_result_alias',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('alias_kind', sa.String(length=16), nullable=False),
    sa.Column('alias_value', sa.String(length=255), nullable=False),
    sa.CheckConstraint("alias_kind IN ('run', 'feature', 'research')", name='ck_fedwatch_result_alias_kind'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('alias_kind', 'alias_value', name='uq_fedwatch_result_alias_value'),
    sa.UniqueConstraint('result_id', 'alias_kind', 'alias_value', name='uq_fedwatch_result_alias')
    )
    op.create_index(op.f('ix_fedwatch_result_alias_result_id'), 'fedwatch_result_alias', ['result_id'], unique=False)
    op.create_table('fedwatch_result_confirmation',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('included_in_repricing_score', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', name='uq_fedwatch_result_confirmation')
    )
    op.create_index(op.f('ix_fedwatch_result_confirmation_result_id'), 'fedwatch_result_confirmation', ['result_id'], unique=False)
    op.create_table('fedwatch_result_input',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('input_kind', sa.String(length=24), nullable=False),
    sa.Column('dwd_table', sa.String(length=128), nullable=False),
    sa.Column('dwd_record_id', sa.String(length=128), nullable=False),
    sa.Column('role', sa.String(length=32), nullable=False),
    sa.Column('source_snapshot_id', sa.String(length=36), nullable=False),
    sa.Column('version_sha256', sa.String(length=64), nullable=True),
    sa.Column('content_hash', sa.String(length=64), nullable=True),
    sa.Column('source_as_of', sa.DateTime(timezone=True), nullable=True),
    sa.Column('collected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('source_url', sa.Text(), nullable=True),
    sa.Column('source_ref', sa.JSON(), nullable=False),
    sa.CheckConstraint("input_kind IN ('raw_snapshot', 'dwd_context', 'dwd_probability', 'dwd_futures', 'dwd_evidence', 'target')", name='ck_fedwatch_result_input_kind'),
    sa.CheckConstraint('ordinal >= 0', name='ck_fedwatch_result_input_ordinal'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', 'input_kind', 'dwd_table', 'dwd_record_id', name='uq_fedwatch_result_input'),
    sa.UniqueConstraint('result_id', 'ordinal', name='uq_fedwatch_result_input_order')
    )
    op.create_index(op.f('ix_fedwatch_result_input_result_id'), 'fedwatch_result_input', ['result_id'], unique=False)
    op.create_table('fedwatch_result_meeting',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('meeting_date', sa.Date(), nullable=False),
    sa.Column('source_as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('contract_refs', sa.JSON(), nullable=False),
    sa.Column('input_probability_mass', sa.Numeric(precision=20, scale=12), nullable=False),
    sa.Column('normalization_applied', sa.Boolean(), nullable=False),
    sa.Column('expected_rate_pct', sa.Numeric(precision=38, scale=12), nullable=False),
    sa.Column('implied_target_midpoint_expected_rate', sa.Numeric(precision=38, scale=12), nullable=False),
    sa.Column('expected_change_bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('equivalent_cumulative_25bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('expected_cuts_25bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('expected_hikes_25bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('prob_below_current_target', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('prob_at_current_target', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('prob_above_current_target', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('cut_probability', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('hold_probability', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('hike_probability', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.CheckConstraint('input_probability_mass >= 0', name='ck_fedwatch_result_meeting_probability_mass'),
    sa.CheckConstraint('ordinal >= 0', name='ck_fedwatch_result_meeting_ordinal'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', 'meeting_date', name='uq_fedwatch_result_meeting_date'),
    sa.UniqueConstraint('result_id', 'ordinal', name='uq_fedwatch_result_meeting_order')
    )
    op.create_index(op.f('ix_fedwatch_result_meeting_result_id'), 'fedwatch_result_meeting', ['result_id'], unique=False)
    op.create_table('fedwatch_result_quality',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('quality_status', sa.String(length=64), nullable=False),
    sa.Column('meeting_count', sa.Integer(), nullable=False),
    sa.Column('probability_row_count', sa.Integer(), nullable=False),
    sa.Column('comparison_current_count', sa.Integer(), nullable=False),
    sa.Column('comparison_1d_count', sa.Integer(), nullable=False),
    sa.Column('comparison_1w_count', sa.Integer(), nullable=False),
    sa.Column('comparison_1m_count', sa.Integer(), nullable=False),
    sa.Column('raw_response_count', sa.Integer(), nullable=False),
    sa.Column('raw_capture_count', sa.Integer(), nullable=False),
    sa.Column('available_tab_count', sa.Integer(), nullable=True),
    sa.Column('captured_tab_count', sa.Integer(), nullable=True),
    sa.Column('all_meeting_tabs_captured', sa.Boolean(), nullable=True),
    sa.Column('raw_hash_verified', sa.Boolean(), nullable=True),
    sa.Column('hash_verification_scope', sa.String(length=128), nullable=True),
    sa.Column('source_observed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('source_window_start', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ingested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('missing', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', name='uq_fedwatch_result_quality')
    )
    op.create_index(op.f('ix_fedwatch_result_quality_result_id'), 'fedwatch_result_quality', ['result_id'], unique=False)
    op.create_table('fedwatch_result_repricing',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('direction', sa.String(length=16), nullable=True),
    sa.Column('strength', sa.String(length=16), nullable=True),
    sa.Column('score', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('score_scale', sa.String(length=64), nullable=True),
    sa.Column('meeting_focus', sa.Date(), nullable=True),
    sa.Column('focus_horizon', sa.String(length=32), nullable=True),
    sa.Column('path_pattern', sa.String(length=64), nullable=True),
    sa.Column('conflicting_evidence', sa.Boolean(), nullable=True),
    sa.Column('as_of', sa.DateTime(timezone=True), nullable=True),
    sa.Column('rule_version', sa.String(length=128), nullable=False),
    sa.Column('confirmation_included_in_score', sa.Boolean(), nullable=False),
    sa.Column('delta_1d_bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('delta_1w_bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('delta_1m_bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('interpretation', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', name='uq_fedwatch_result_repricing')
    )
    op.create_index(op.f('ix_fedwatch_result_repricing_result_id'), 'fedwatch_result_repricing', ['result_id'], unique=False)
    op.create_table('fedwatch_result_target',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('lower', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('upper', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('midpoint', sa.Numeric(precision=20, scale=12), nullable=True),
    sa.Column('rate_unit', sa.String(length=32), nullable=False),
    sa.Column('effective_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('timestamp_precision', sa.String(length=32), nullable=True),
    sa.Column('availability_convention', sa.Text(), nullable=True),
    sa.Column('source_refs', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', name='uq_fedwatch_result_target')
    )
    op.create_index(op.f('ix_fedwatch_result_target_result_id'), 'fedwatch_result_target', ['result_id'], unique=False)
    op.create_table('fedwatch_result_comparison',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('meeting_id', sa.String(length=36), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('comparison_window', sa.String(length=16), nullable=False),
    sa.Column('current_source_as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('comparison_source_as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('elapsed_calendar_days', sa.Integer(), nullable=True),
    sa.Column('elapsed_seconds', sa.Numeric(precision=20, scale=3), nullable=False),
    sa.Column('expected_rate_delta_bp', sa.Numeric(precision=38, scale=12), nullable=False),
    sa.Column('cut_probability_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('hold_probability_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('hike_probability_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('prob_below_current_target_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('prob_at_current_target_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('prob_above_current_target_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('expected_change_delta_bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('target_comparison_basis', sa.Text(), nullable=False),
    sa.CheckConstraint("comparison_window IN ('1d', '1w', '1m')", name='ck_fedwatch_result_comparison_window'),
    sa.CheckConstraint('ordinal >= 0', name='ck_fedwatch_result_comparison_ordinal'),
    sa.ForeignKeyConstraint(['meeting_id'], ['fedwatch_result_meeting.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', 'meeting_id', 'comparison_window', name='uq_fedwatch_result_comparison_window'),
    sa.UniqueConstraint('result_id', 'meeting_id', 'ordinal', name='uq_fedwatch_result_comparison_order')
    )
    op.create_index(op.f('ix_fedwatch_result_comparison_meeting_id'), 'fedwatch_result_comparison', ['meeting_id'], unique=False)
    op.create_index(op.f('ix_fedwatch_result_comparison_result_id'), 'fedwatch_result_comparison', ['result_id'], unique=False)
    op.create_table('fedwatch_result_confirmation_item',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('confirmation_id', sa.String(length=36), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('canonical_key', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('as_of', sa.DateTime(timezone=True), nullable=True),
    sa.Column('age_seconds', sa.Numeric(precision=20, scale=3), nullable=True),
    sa.Column('change_bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('change_pct', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('signal', sa.String(length=16), nullable=True),
    sa.Column('aligned_with_repricing', sa.Boolean(), nullable=True),
    sa.Column('window_aligned', sa.Boolean(), nullable=True),
    sa.Column('comparison_reason', sa.Text(), nullable=True),
    sa.Column('included_in_repricing_score', sa.Boolean(), nullable=False),
    sa.Column('source_refs', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['confirmation_id'], ['fedwatch_result_confirmation.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('confirmation_id', 'canonical_key', name='uq_fedwatch_result_confirmation_item')
    )
    op.create_index(op.f('ix_fedwatch_result_confirmation_item_confirmation_id'), 'fedwatch_result_confirmation_item', ['confirmation_id'], unique=False)
    op.create_index(op.f('ix_fedwatch_result_confirmation_item_result_id'), 'fedwatch_result_confirmation_item', ['result_id'], unique=False)
    op.create_table('fedwatch_result_coverage',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('next_meeting_status', sa.String(length=16), nullable=False),
    sa.Column('next_two_status', sa.String(length=16), nullable=False),
    sa.Column('next_three_status', sa.String(length=16), nullable=False),
    sa.Column('year_end_status', sa.String(length=64), nullable=False),
    sa.Column('horizon12m_status', sa.String(length=16), nullable=False),
    sa.Column('next_meeting_id', sa.String(length=36), nullable=True),
    sa.Column('year_end_meeting_id', sa.String(length=36), nullable=True),
    sa.Column('probability_semantics', sa.Text(), nullable=False),
    sa.Column('expected_rate_definition', sa.Text(), nullable=False),
    sa.Column('meeting_action_status', sa.String(length=32), nullable=False),
    sa.Column('meeting_action_reason', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['next_meeting_id'], ['fedwatch_result_meeting.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['year_end_meeting_id'], ['fedwatch_result_meeting.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', name='uq_fedwatch_result_coverage')
    )
    op.create_index(op.f('ix_fedwatch_result_coverage_result_id'), 'fedwatch_result_coverage', ['result_id'], unique=False)
    op.create_table('fedwatch_result_distribution',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('meeting_id', sa.String(length=36), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('comparison_window', sa.String(length=16), nullable=False),
    sa.Column('source_as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('target_low', sa.Numeric(precision=20, scale=12), nullable=False),
    sa.Column('target_high', sa.Numeric(precision=20, scale=12), nullable=False),
    sa.Column('probability', sa.Numeric(precision=20, scale=12), nullable=False),
    sa.Column('policy_classification', sa.String(length=16), nullable=True),
    sa.CheckConstraint("comparison_window IN ('current', '1d', '1w', '1m')", name='ck_fedwatch_result_distribution_window'),
    sa.CheckConstraint('ordinal >= 0', name='ck_fedwatch_result_distribution_ordinal'),
    sa.CheckConstraint('probability >= 0 AND probability <= 1', name='ck_fedwatch_result_distribution_probability'),
    sa.CheckConstraint('target_low < target_high', name='ck_fedwatch_result_distribution_range'),
    sa.ForeignKeyConstraint(['meeting_id'], ['fedwatch_result_meeting.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', 'meeting_id', 'comparison_window', 'ordinal', name='uq_fedwatch_result_distribution_order'),
    sa.UniqueConstraint('result_id', 'meeting_id', 'comparison_window', 'target_low', 'target_high', name='uq_fedwatch_result_distribution_bin')
    )
    op.create_index(op.f('ix_fedwatch_result_distribution_meeting_id'), 'fedwatch_result_distribution', ['meeting_id'], unique=False)
    op.create_index(op.f('ix_fedwatch_result_distribution_result_id'), 'fedwatch_result_distribution', ['result_id'], unique=False)
    op.create_table('fedwatch_result_horizon',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('horizon_key', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('target_date', sa.Date(), nullable=False),
    sa.Column('selected_meeting_id', sa.String(length=36), nullable=True),
    sa.Column('selected_meeting_date', sa.Date(), nullable=True),
    sa.Column('gap_days', sa.Integer(), nullable=True),
    sa.Column('selection_basis', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['selected_meeting_id'], ['fedwatch_result_meeting.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('result_id', 'horizon_key', name='uq_fedwatch_result_horizon')
    )
    op.create_index(op.f('ix_fedwatch_result_horizon_result_id'), 'fedwatch_result_horizon', ['result_id'], unique=False)
    op.create_table('fedwatch_result_repricing_driver',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('repricing_id', sa.String(length=36), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('horizon', sa.String(length=32), nullable=False),
    sa.Column('meeting_date', sa.Date(), nullable=False),
    sa.Column('comparison_window', sa.String(length=16), nullable=False),
    sa.Column('current_source_as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('comparison_source_as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expected_rate_delta_bp', sa.Numeric(precision=38, scale=12), nullable=False),
    sa.Column('expected_change_delta_bp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('cut_probability_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('hold_probability_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('hike_probability_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('prob_below_current_target_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('prob_at_current_target_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('prob_above_current_target_delta_pp', sa.Numeric(precision=38, scale=12), nullable=True),
    sa.Column('weight', sa.Numeric(precision=20, scale=12), nullable=False),
    sa.ForeignKeyConstraint(['repricing_id'], ['fedwatch_result_repricing.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('repricing_id', 'ordinal', name='uq_fedwatch_result_driver_order')
    )
    op.create_index(op.f('ix_fedwatch_result_repricing_driver_repricing_id'), 'fedwatch_result_repricing_driver', ['repricing_id'], unique=False)
    op.create_index(op.f('ix_fedwatch_result_repricing_driver_result_id'), 'fedwatch_result_repricing_driver', ['result_id'], unique=False)
    op.create_table('fedwatch_result_comparison_bin',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('result_id', sa.String(length=36), nullable=False),
    sa.Column('comparison_id', sa.String(length=36), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('target_low', sa.Numeric(precision=20, scale=12), nullable=False),
    sa.Column('target_high', sa.Numeric(precision=20, scale=12), nullable=False),
    sa.Column('delta_pp', sa.Numeric(precision=38, scale=12), nullable=False),
    sa.CheckConstraint('ordinal >= 0', name='ck_fedwatch_result_comparison_bin_ordinal'),
    sa.ForeignKeyConstraint(['comparison_id'], ['fedwatch_result_comparison.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['result_id'], ['fedwatch_result.result_id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('comparison_id', 'ordinal', name='uq_fedwatch_result_comparison_bin_order'),
    sa.UniqueConstraint('comparison_id', 'target_low', 'target_high', name='uq_fedwatch_result_comparison_bin')
    )
    op.create_index(op.f('ix_fedwatch_result_comparison_bin_comparison_id'), 'fedwatch_result_comparison_bin', ['comparison_id'], unique=False)
    op.create_index(op.f('ix_fedwatch_result_comparison_bin_result_id'), 'fedwatch_result_comparison_bin', ['result_id'], unique=False)

    _install_immutability()


def downgrade() -> None:
    # Never discard populated typed results. This is scoped to 0027 tables;
    # 0026 macro publication/data remains untouched.
    if any(_has_rows(table) for table in _TABLE_NAMES):
        raise RuntimeError("refusing to downgrade populated FedWatch typed results")
    _remove_immutability()
    for table in reversed(_TABLE_NAMES):
        op.drop_table(table)
