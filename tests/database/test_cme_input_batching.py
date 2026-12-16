"""Isolated PostgreSQL evidence for bounded input loading and exact lineage."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from math import ceil

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import _input_refs, persist_structure_result
from database.models.cme_evidence import CmeSelectedEvidenceBinding
from database.models.cme_results import CmeResultInput
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_results import CmeResultShapeError, canonical_hash
from tests.database.test_cme_results import pg as result_pg, seed
from tests.worker.test_cme_persistence import ingest

pg = result_pg


@contextmanager
def select_queries(engine):
    statements = []

    def capture(connection, cursor, statement, parameters, context, many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def test_cold_input_query_growth_is_chunk_bounded_not_per_fact(pg, record_testsuite_property):
    engine, _ = pg
    with Session(engine) as db:
        _, _, facts = seed(db, days=5)
        ids = {day: [{"warehouse_fact_id": fact.id, "trade_date": day} for fact in rows] for day, rows in facts.items()}
        db.commit()
    current_day = max(ids)
    small = {day: rows[:2] for day, rows in ids.items()}
    counts = []
    outputs = []
    for history in (small, ids):
        # A cold Session and scalar IDs prevent external strong ORM references
        # from concealing per-row reloads through SQLAlchemy's weak identity map.
        with Session(engine) as db, select_queries(engine) as queries:
            output = _input_refs(db, history[current_day], history, None, history[current_day][:2])
            outputs.append(len(output[0]))
        counts.append(len(queries))
    record_testsuite_property("input_ref_sizes", str(outputs))
    record_testsuite_property("input_select_counts", str(counts))
    assert outputs[1] > 20 * outputs[0]
    # Permit normal chunk growth and constant bookkeeping; do not pin an exact
    # total SELECT count or planner/ORM implementation detail.
    assert counts[1] <= counts[0] + ceil(sum(map(len, ids.values())) / 400) + 2
    assert counts[1] < sum(map(len, ids.values())) / 10


def test_cold_batching_preserves_role_order_semantic_hash_and_typed_idempotence(pg):
    engine, _ = pg
    with Session(engine) as db:
        snapshot, _, facts = seed(db)
        ids = {day: [{"warehouse_fact_id": fact.id, "trade_date": day} for fact in rows] for day, rows in facts.items()}
        db.commit()
    current = ids[snapshot.trade_date]
    reference = [row for day in sorted(ids)[:2] for row in ids[day][:2]]
    with Session(engine) as db:
        before = _input_refs(db, current, ids, None, reference)
        first = persist_structure_result(db, snapshot, input_rows=current, history_rows=ids, reference_rows=reference)
        first_id = first.id
        first_hashes = (first.identity_hash, first.input_set_hash, first.content_hash)
        before_fact_ids = [fact.id for fact in before[4]]
        db.commit()
    reversed_history = {day: list(reversed(ids[day])) for day in reversed(ids)}
    with Session(engine) as db:
        after = _input_refs(db, list(reversed(current)), reversed_history, None, list(reversed(reference)))
        assert before[:4] == after[:4]
        assert before_fact_ids == [fact.id for fact in after[4]]
        assert canonical_hash(before[1]) == canonical_hash(after[1])
        second = persist_structure_result(
            db,
            snapshot,
            input_rows=list(reversed(current)),
            history_rows=reversed_history,
            reference_rows=list(reversed(reference)),
        )
        assert second.id == first_id
        assert (second.identity_hash, second.input_set_hash, second.content_hash) == first_hashes
        persisted = list(db.scalars(select(CmeResultInput).where(CmeResultInput.result_id == first_id)))
        assert len(persisted) == len(before[0])
    for role in ("current", "history", "reference"):
        assert [ref["ordinal"] for ref in after[0] if ref["role"] == role] == list(
            range(sum(ref["role"] == role for ref in after[0]))
        )


def test_batching_retains_bound_evidence_receipt_pit_and_rejects_forged_inputs(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        ingest(db, monkeypatch, tmp_path)
        facts = list(db.scalars(select(CmeOptionFact).order_by(CmeOptionFact.id)))
        rows = [{"warehouse_fact_id": fact.id} for fact in facts]
        binding = db.scalar(select(CmeSelectedEvidenceBinding))
        binding_id = binding.id
        day = facts[0].trade_date.isoformat()
        batch = db.get(LoadBatch, facts[0].batch_id)
        # Stay later than the evidence created by this test, regardless of
        # the calendar date on which the regression is executed.
        batch.as_of = datetime.now(UTC) + timedelta(days=2)
        expected_known = batch.as_of
        db.commit()
    bindings = {day: {"binding_id": binding_id}}
    with Session(engine) as db, select_queries(engine) as queries:
        refs, semantic, checks, known, _ = _input_refs(db, rows, {}, bindings, rows)
        assert all(ref["input_known_at"] == expected_known for ref in refs)
        assert set(known) == {expected_known}
        assert checks[binding_id] and {check.status for check in checks[binding_id]} == {"pass"}
        assert all(item["edition"] is not None for item in semantic if item["role"] == "current")
        assert all(item["edition"] is None for item in semantic if item["role"] == "reference")
        assert {ref["binding_id"] for ref in refs if ref["role"] == "current"} == {binding_id}
        assert {ref["binding_id"] for ref in refs if ref["role"] == "reference"} == {None}
        assert all(ref["guard_fingerprint"] for ref in refs if ref["role"] == "current")
    assert len(queries) < len(rows) * 2
    invalid = (
        ([{"warehouse_fact_id": -1}], "missing DWD fact"),
        ([dict(rows[0], version_sha256="f" * 64)], "DWD version_sha256"),
        ([dict(rows[0], raw_sha256="f" * 64)], "DWD raw_sha256"),
        ([dict(rows[0], open_interest=999999)], "financial field"),
        (rows[:-1], "exactly cover binding facts"),
        ([rows[0], rows[0]], "duplicate input fact"),
        ([{}], "warehouse_fact_id"),
    )
    with Session(engine) as db:
        for candidate, message in invalid:
            with pytest.raises(CmeResultShapeError, match=message):
                _input_refs(db, candidate, {}, bindings)
        # Read-only validation errors do not take ownership of the caller's
        # transaction, and the next valid invocation revalidates its own inputs.
        assert len(_input_refs(db, rows, {}, bindings)[0]) == len(rows)
        assert db.in_transaction()
