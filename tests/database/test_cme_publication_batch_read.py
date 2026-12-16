"""Fresh per-call publication batches retain single-head/PIT authority on PG."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_publication import CmePublicationEvent, CmePublicationHead, CmePublicationVisibility
from database.queries.cme_evidence import advance_source_guard
from database.queries.cme_publication import (
    PublicationBlocked, confirm_publication_visibility, freeze_head_expectations, head_key_for_result,
    publish_page, publish_structure, read_publication, read_publications, transition_publication,
)
from tests.database.test_cme_evidence_foundation import REPORT, TRADE, pg as evidence_pg
from tests.database.test_cme_publication import materialize, result_header

pg = evidence_pg


def published_page(engine, *, confirm=False):
    with Session(engine, expire_on_commit=False) as writer, writer.begin():
        structure, variants, sources = materialize(writer)
        events = publish_page(writer, structure_result_id=structure.id,
            decision_result_ids=[variant.id for variant in variants], source_expectations=sources,
            request_key="batch-page")
        gold = publish_structure(writer, result_id=structure.id,
                                 source_expectations=sources, request_key="batch-gold")
        keys = [head_key_for_result(result) for result in [structure, *variants]]
        keys.append(head_key_for_result(structure, audience="gold_input"))
        result_ids = [structure.id, *[variant.id for variant in variants], structure.id]
    if confirm:
        for item in [*events, gold]:
            confirm_publication_visibility(engine, event_id=item.id)
    return structure, variants, keys, result_ids, sources, [*events, gold]


def test_empty_batch_never_opens_database_and_naive_pit_is_rejected():
    with Session() as session:
        assert read_publications(session, keys=[]) == {}
        with pytest.raises(ValueError, match="aware"):
            read_publications(session, keys=[], published_as_of=datetime.now())


def test_one_and_twenty_two_heads_use_five_read_only_queries_and_match_single_wrapper(pg):
    engine, _ = pg
    _structure, _variants, keys, identities, _sources, _events = published_page(engine)
    missing = replace(keys[0], selector_policy="not-published")
    with Session(engine, expire_on_commit=False) as reader:
        pending = result_header()
        reader.add(pending)  # no-autoflush must cover every query in the batch.
        counts = []
        for requested in ([keys[0]], [*keys, missing, keys[0]]):
            statements = []
            def capture(_connection, _cursor, sql, _parameters, _context, _many):
                statements.append(sql)
            event.listen(engine, "before_cursor_execute", capture)
            try:
                views = read_publications(reader, keys=requested)
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            assert pending in reader.new
            assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
            counts.append(len(statements))
        assert counts == [5, 5]
        assert len(views) == 23 and views[missing].status == "missing"
        for key, identity in zip(keys, identities):
            assert views[key].status == "available" and views[key].result_id == identity
            assert views[key].publication_time_evidence == "missing"
            assert views[key] == read_publication(reader, key=key)
    with Session(engine) as reader:
        assert reader.scalar(select(func.count()).select_from(CmePublicationEvent)) == 22
        assert reader.scalar(select(func.count()).select_from(CmePublicationVisibility)) == 0


def test_second_call_refreshes_cached_guard_and_pit_remains_conservative(pg):
    engine, _ = pg
    _structure, _variants, keys, _identities, sources, _events = published_page(engine, confirm=True)
    cutoff = datetime.now(UTC)
    with Session(engine, expire_on_commit=False) as reader:
        old = reader.get(CmeSourceSelectionGuard, ("OG", TRADE))
        assert {view.status for view in read_publications(reader, keys=keys).values()} == {"available"}
        with Session(engine) as writer, writer.begin():
            guard = writer.get(CmeSourceSelectionGuard, ("OG", TRADE))
            guard.status = "pending"
        assert old.status == "ready"
        assert {view.reason for view in read_publications(reader, keys=keys).values()} == {"source_not_ready"}
        # Historical qualification intentionally ignores current readiness, but
        # does not ignore a changed generation/fingerprint.
        assert {view.status for view in read_publications(reader, keys=keys, published_as_of=cutoff).values()} == {"available"}
        with Session(engine) as writer, writer.begin():
            advance_source_guard(writer, product_code="OG", trade_date=TRADE, expected_generation=1,
                expected_fingerprint=sources[0].fingerprint, selected_report_date=REPORT,
                selected_receipt_id=None, selected_fingerprint="c" * 64, status="blocked", reason="new bad FINAL")
        assert {view.reason for view in read_publications(reader, keys=keys).values()} == {"source_changed"}
        assert old.source_generation == 2
        assert {view.reason for view in read_publications(reader, keys=keys, published_as_of=cutoff).values()} == {"publication_time_unproven"}


def test_unconfirmed_revocation_blocks_only_its_head_and_cannot_be_skipped_by_pit(pg):
    engine, _ = pg
    structure, variants, keys, _identities, sources, _events = published_page(engine, confirm=True)
    before = datetime.now(UTC)
    revoked_key = keys[-2]
    with Session(engine, expire_on_commit=False) as writer, writer.begin():
        revoked = transition_publication(writer, key=revoked_key, action="revoke",
            source_expectations=sources, request_key="revoke-twentieth",
            expectation=freeze_head_expectations(writer, [revoked_key])[revoked_key],
            result_id=variants[-1].id, reason="manual rejection")
        with pytest.raises(PublicationBlocked, match="independently visible"):
            confirm_publication_visibility(engine, event_id=revoked.id)
    with Session(engine) as reader:
        current = read_publications(reader, keys=keys)
        assert current[revoked_key].reason == "active_barrier"
        assert all(current[key].status == "available" for key in keys if key != revoked_key)
        assert read_publications(reader, keys=keys, published_as_of=before)[revoked_key].status == "available"
        pit = read_publications(reader, keys=keys, published_as_of=datetime.now(UTC))
        assert pit[revoked_key].reason == "publication_time_unproven"
        assert pit[keys[-1]].result_id == structure.id
    confirm_publication_visibility(engine, event_id=revoked.id)
    with Session(engine) as reader:
        assert read_publications(reader, keys=keys, published_as_of=datetime.now(UTC))[revoked_key].reason == "active_barrier"


def test_hold_keeps_original_publish_sources_and_missing_receipts_fail_closed_for_pit(pg):
    engine, _ = pg
    structure, _variants, keys, _identities, _sources, _events = published_page(engine)
    held_key = keys[-1]
    with Session(engine, expire_on_commit=False) as writer, writer.begin():
        held = transition_publication(writer, key=held_key, action="hold", source_expectations=[],
            request_key="hold-with-no-new-sources", expectation=freeze_head_expectations(writer, [held_key])[held_key])
    with Session(engine) as reader:
        views = read_publications(reader, keys=keys)
        assert views[held_key].result_id == structure.id and views[held_key].generation == held.generation == 2
        assert views[held_key].publication_time_evidence == "missing"
        assert {view.reason for view in read_publications(reader, keys=keys, published_as_of=datetime.now(UTC)).values()} == {"publication_time_unproven"}


def test_corrupt_chain_or_missing_publish_sources_cannot_poison_other_heads(pg):
    engine, _ = pg
    structure, _variants, keys, _identities, _sources, _events = published_page(engine)
    bad_chain = replace(keys[0], selector_policy="fixture-chain-gap")
    no_sources = replace(keys[0], selector_policy="fixture-no-sources")
    # Deliberately malformed audit fixtures satisfy relational FKs but are not
    # legal publication operations; readers must still reject their authority.
    with Session(engine) as writer, writer.begin():
        for key, generation in ((bad_chain, 2), (no_sources, 1)):
            writer.add(CmePublicationHead(head_key=key.key, **asdict(key), generation=0, updated_at=datetime.now(UTC)))
            writer.flush()
            writer.add(CmePublicationEvent(id=str(uuid4()), head_key=key.key, generation=generation,
                expected_generation=generation-1, request_key="fixture", intent_hash="a" * 64,
                event_hash="b" * 64, action="publish", result_id=structure.id, effective_result_id=structure.id,
                qualification="accepted", published_at=datetime.now(UTC)))
    with Session(engine) as reader:
        views = read_publications(reader, keys=[*keys, bad_chain, no_sources])
        assert views[bad_chain].reason == "publication_chain_unproven"
        assert views[no_sources].reason == "source_binding_missing"
        assert all(views[key].status == "available" for key in keys)
