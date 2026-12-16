"""SQLite contract tests for the typed FedWatch result store.

All inputs are synthetic and deliberately labelled as such; these tests do not
claim current CME availability or research publication eligibility.
"""

from __future__ import annotations

from copy import deepcopy

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from apps.features.macro.fedwatch import build_fedwatch_factors
from database.models.fedwatch_results import (
    FedWatchResult,
    FedWatchResultComparison,
    FedWatchResultDistribution,
    FedWatchResultInput,
    FedWatchResultMeeting,
    ensure_fedwatch_result_tables,
)
from database.queries.fedwatch_results import (
    FedWatchResultConflictError,
    get_latest_fedwatch_result,
    save_fedwatch_result,
)
from tests.features.test_fedwatch import NOW, TARGET, snapshot


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    ensure_fedwatch_result_tables(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _factor(*, with_target: bool = True):
    source = snapshot()
    return source, build_fedwatch_factors(
        source,
        as_of=NOW,
        target_reference=TARGET if with_target else None,
    )


def _bindings(source):
    return [{
        "input_kind": "dwd_context",
        "dwd_table": "dwh_fedwatch_context",
        "dwd_record_id": "synthetic-context-1",
        "source_snapshot_id": source["snapshot_id"],
        "version_sha256": "b" * 64,
        "content_hash": source["content_hash"],
        "source_as_of": source["as_of"],
        "collected_at": source["collected_at"],
        "source_ref": {"source": "synthetic_fixture", "is_source_evidence": False},
    }]


def _save(db, source, factor, **kwargs):
    return save_fedwatch_result(
        db,
        factor,
        snapshot=source,
        input_bindings=_bindings(source),
        **kwargs,
    )


def test_roundtrip_uses_named_domain_grains_and_keeps_null_distinct_from_zero(db):
    source, factor = _factor()
    _save(db, source, factor)
    db.commit()

    meeting = db.scalars(select(FedWatchResultMeeting)).first()
    distribution = db.scalars(select(FedWatchResultDistribution)).first()
    comparison = db.scalars(select(FedWatchResultComparison)).first()
    assert meeting is not None
    assert distribution is not None
    assert comparison is not None
    assert float(meeting.expected_rate_pct) == pytest.approx(4.025)
    assert float(distribution.probability) == pytest.approx(0.4)
    assert float(comparison.expected_rate_delta_bp) == pytest.approx(5)
    assert meeting.expected_cuts_25bp == 0
    assert meeting.expected_change_bp is not None

    view = get_latest_fedwatch_result(db, as_of=NOW)
    assert view["market_implied_path"]["next_meeting"]["expected_rate_pct"] == pytest.approx(4.025)
    assert view["market_implied_path"]["next_meeting"]["prob_above_current_target"] == pytest.approx(0.6)
    assert view["market_implied_path"]["next_meeting"]["comparisons"]["1d"]["expected_rate_delta_bp"] == pytest.approx(5)
    assert view["repricing"]["direction"] == "hawkish"


def test_missing_official_target_retains_market_values_without_fabricated_target_fields(db):
    source, factor = _factor(with_target=False)
    _save(db, source, factor)
    db.commit()

    meeting = db.scalars(select(FedWatchResultMeeting)).first()
    assert meeting.expected_change_bp is None
    assert meeting.expected_cuts_25bp is None
    assert meeting.expected_hikes_25bp is None
    assert meeting.prob_above_current_target is None
    assert float(meeting.expected_rate_pct) == pytest.approx(4.025)
    view = get_latest_fedwatch_result(db, as_of=NOW)
    assert view["official_policy"]["status"] == "missing"
    assert view["market_implied_path"]["next_meeting"]["expected_change_bp"] is None
    assert view["market_implied_path"]["next_meeting"]["expected_rate_pct"] == pytest.approx(4.025)


def test_same_raw_under_different_rules_is_independent_and_same_identity_conflicts(db):
    source, first = _factor()
    first_saved = _save(db, source, first)
    second = deepcopy(first)
    second["repricing"]["rule_version"] = "fedwatch_repricing.v2"
    second_saved = _save(db, source, second)
    assert first_saved["result_id"] != second_saved["result_id"]
    assert db.scalar(select(func.count()).select_from(FedWatchResult)) == 2

    conflict = deepcopy(first)
    conflict["market_implied_path"]["next_meeting"]["expected_rate_pct"] = 4.125
    with pytest.raises(FedWatchResultConflictError, match="conflicting content"):
        _save(db, source, conflict)
    assert db.scalar(select(func.count()).select_from(FedWatchResult)) == 2


def test_idempotence_aliases_are_execution_metadata_and_transaction_is_caller_owned(db):
    source, factor = _factor()
    first = _save(db, source, factor, aliases=[("run", "synthetic-run-1")])
    second = _save(db, source, deepcopy(factor), aliases=[("feature", "synthetic-feature-1")])
    assert first["result_id"] == second["result_id"]
    assert second["idempotent"] is True
    assert db.in_transaction()
    assert db.scalar(select(func.count()).select_from(FedWatchResultInput)) == 1
    db.rollback()
    assert db.scalar(select(func.count()).select_from(FedWatchResult)) == 0


def test_unproven_compatibility_write_is_never_read_as_typed_result(db):
    source, factor = _factor()
    save_fedwatch_result(db, factor, snapshot=source, allow_unproven=True)
    db.commit()
    row = db.scalars(select(FedWatchResult)).one()
    assert row.input_identity_status == "unproven"
    assert get_latest_fedwatch_result(db, as_of=NOW) is None


def test_newer_unproven_candidate_blocks_older_proven_current_result(db):
    source, factor = _factor()
    _save(db, source, factor)
    newer = deepcopy(factor)
    newer["as_of"] = "2026-09-28T12:01:00Z"
    save_fedwatch_result(db, newer, snapshot=source, allow_unproven=True)
    db.commit()

    # The current read must not fall back to the older proven result.
    assert get_latest_fedwatch_result(db, as_of="2026-09-28T12:02:00Z") is None


def test_timezone_and_finite_numeric_validation_happens_before_write(db):
    source, factor = _factor()
    factor["market_implied_path"]["next_meeting"]["expected_rate_pct"] = float("nan")
    with pytest.raises(ValueError, match="finite JSON"):
        _save(db, source, factor)
    assert db.scalar(select(func.count()).select_from(FedWatchResult)) == 0


def test_sqlite_helper_enforces_append_only_rows(db):
    source, factor = _factor()
    _save(db, source, factor)
    db.commit()
    row = db.scalars(select(FedWatchResult)).one()
    row.status = "tampered"
    with pytest.raises(DatabaseError, match="immutable"):
        db.flush()
    db.rollback()

    row = db.scalars(select(FedWatchResult)).one()
    db.delete(row)
    with pytest.raises(DatabaseError, match="immutable"):
        db.flush()
