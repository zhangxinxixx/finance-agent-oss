"""Exact decision input sharing and the independent publication gate on PostgreSQL."""

from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models.cme_results import CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.queries.cme_publication import PublicationBlocked, _validate_inputs
from database.queries.cme_results import CmeResultConflict, load_result_inputs, persist_result
from tests.database.test_cme_publication import result_header
from tests.database.test_cme_publication_batching import pg as pg, source


def _decision(structure, lookback, **overrides):
    result = result_header(variant=lookback, structure_id=structure.id)
    result.history_input_set_hash = "2" * 64
    for name, value in overrides.items():
        setattr(result, name, value)
    return result


def _persist(session, prototype, inputs, checks=(), payload=None):
    header = {
        column.name: getattr(prototype, column.name)
        for column in CmeResultVersion.__table__.c
        if column.name not in {"id", "content_hash", "created_transaction_id", "persisted_at"}
    }
    return persist_result(session, header=header, payload=payload or {}, inputs=inputs,
                          checks=checks, share_decision_inputs=True)


def _seed(session):
    rows, checks, source_expectation = source(session, 0)
    fields = {column.name for column in CmeResultInput.__table__.c} - {"id", "result_id"}
    inputs = [
        {field: dict(row, binding_status="matched", role="current", ordinal=ordinal).get(field) for field in fields}
        for ordinal, row in enumerate(rows)
    ]
    structure = result_header()
    session.add(structure)
    session.flush()
    return structure, inputs, [check.id for check in checks], source_expectation


def test_exact_input_rows_share_but_independent_checks_and_identity_are_retained(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        structure, inputs, checks, expectation = _seed(session)
        owner = _persist(session, _decision(structure, 1), inputs, checks)
        prototype = _decision(structure, 2)
        shared = _persist(session, prototype, list(reversed(inputs)), checks[:-1])
        assert shared.input_owner_result_id == owner.id
        assert shared.id != owner.id and shared.identity_hash != owner.identity_hash
        assert shared.content_hash == owner.content_hash
        assert _persist(session, prototype, inputs, checks[:-1]).id == shared.id
        with pytest.raises(CmeResultConflict, match="different content"):
            _persist(session, prototype, inputs, checks[:-1], payload={"status": "available"})

        session.expunge_all()
        owner, shared = [session.get(CmeResultVersion, item.id) for item in (owner, shared)]
        loaded = load_result_inputs(session, [shared])[shared.id]  # Physical owner is outside the request.
        assert [{field: getattr(row, field) for field in inputs[0]} for row in loaded] == inputs
        assert session.scalar(select(func.count()).select_from(CmeResultInput)) == 2
        assert session.scalar(select(func.count()).select_from(CmeResultCheckRef).where(
            CmeResultCheckRef.result_id == shared.id)) == len(checks) - 1
        _validate_inputs(session, [owner], [expectation])
        with pytest.raises(PublicationBlocked, match="coverage is incomplete"):
            _validate_inputs(session, [owner, shared], [expectation])
        missing = _persist(session, _decision(structure, 3), ())
        with pytest.raises(PublicationBlocked, match="no typed inputs"):
            _validate_inputs(session, [owner, missing], [expectation])


def test_equal_hashes_do_not_share_changed_lineage_order_or_behavior(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        structure, inputs, checks, _ = _seed(session)
        owner = _persist(session, _decision(structure, 1), inputs, checks)
        previous_structure, other_structure = result_header(), result_header()
        session.add_all([previous_structure, other_structure])
        session.flush()
        cases = [
            (_decision(structure, 2), [dict(inputs[0], raw_path="reimport.pdf"), inputs[1]]),
            (_decision(structure, 3), [dict(row, ordinal=1 - row["ordinal"]) for row in inputs]),
            (_decision(structure, 4), [inputs[0], dict(inputs[1], role="history")]),
            (_decision(structure, 5), [inputs[0], dict(inputs[1], binding_id=None)]),
            (_decision(structure, 6, algorithm_version="test.v2"), inputs),
            (_decision(structure, 7, previous_structure_result_id=previous_structure.id), inputs),
            (_decision(other_structure, 8), inputs),
            (_decision(structure, 9, history_input_set_hash="3" * 64), inputs),
        ]
        for prototype, changed in cases:
            decision = _persist(session, prototype, changed, checks)
            assert decision.input_set_hash == owner.input_set_hash
            assert decision.input_owner_result_id is None
        assert session.scalar(select(func.count()).select_from(CmeResultInput)) == 18


def test_postgres_freezes_shared_membership_and_rejects_invalid_owners(pg):
    engine, config = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, inputs, checks, _ = _seed(session)
        other_structure = result_header()
        session.add(other_structure)
        session.flush()
        no_evidence = _persist(session, _decision(structure, 1), ())
        owner = _persist(session, _decision(structure, 2), inputs, checks)
        shared = _persist(session, _decision(structure, 3), inputs, checks)
        assert shared.input_owner_result_id == owner.id
        invalid_owners = [
            _decision(structure, 4, input_owner_result_id=no_evidence.id),
            _decision(structure, 5, input_owner_result_id=shared.id),
            _decision(other_structure, 6, input_owner_result_id=owner.id),
            _decision(structure, 7, input_owner_result_id=str(uuid4())),
            _decision(structure, 8, input_owner_result_id=structure.id),
        ]
        for invalid in invalid_owners:
            with pytest.raises(IntegrityError, match="invalid CME decision input owner"), session.begin_nested():
                session.add(invalid)
                session.flush()
        for result in (owner, shared):
            with pytest.raises(IntegrityError, match="shared decision inputs are frozen"), session.begin_nested():
                session.add(CmeResultInput(result_id=result.id, **dict(inputs[0], role="history")))
                session.flush()
        with pytest.raises(IntegrityError, match="immutable CME result"), session.begin_nested():
            session.execute(update(CmeResultVersion).where(CmeResultVersion.id == shared.id)
                            .values(input_owner_result_id=None))
    with Session(engine) as session, session.begin():
        with pytest.raises(IntegrityError, match="invalid CME decision input owner"), session.begin_nested():
            session.add(_decision(structure, 9, input_owner_result_id=owner.id))
            session.flush()
        later = _persist(session, _decision(structure, 10), inputs, checks)
        assert later.input_owner_result_id is None

    with pytest.raises(RuntimeError, match="Cannot discard shared CME decision input ownership"):
        command.downgrade(config, "20261212_0040")
