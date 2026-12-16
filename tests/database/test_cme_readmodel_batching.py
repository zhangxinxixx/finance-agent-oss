"""Isolated SELECT-count and failure regressions, without a PostgreSQL service.

These fixtures exercise the reader against real SQLite rows/SQL, not producer
qualification or PostgreSQL constraints/MVCC. The disposable PG suite remains
responsible for those guarantees.
"""
from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_publication import (
    CmeAnalysisAttempt, CmePublicationEvent, CmePublicationHead,
    CmePublicationSource, CmePublicationVisibility,
)
from database.models.cme_results import CmeResultVersion
from database.models.cme_serving import CmeServingDocument
from database.queries.cme_publication import head_key_for_result, read_publications
from database.queries.cme_readmodel import read_cme_published_document
from tests.database.test_cme_evidence_foundation import NOW, REPORT, TRADE
from tests.database.test_cme_publication import result_header
from tests.database.test_cme_readmodel import capture, documents_for

CLOCK = NOW + timedelta(days=1)
MODELS = (CmePublicationHead, CmePublicationEvent, CmePublicationSource,
          CmePublicationVisibility, CmeSourceSelectionGuard, CmeResultVersion,
          CmeServingDocument, CmeAnalysisAttempt)


def register(db, result, *, audience="page", generation=1, predecessor=None, action="publish"):
    key = head_key_for_result(result, audience=audience)
    event_id = str(uuid4())
    head = db.get(CmePublicationHead, key.key)
    if head is None:
        head = CmePublicationHead(head_key=key.key, **asdict(key), updated_at=NOW)
        db.add(head)
    head.generation = generation
    head.latest_event_id = event_id
    blocked = action in {"revoke", "block"}
    head.effective_result_id = None if blocked else result.id
    head.active_barrier_id = event_id if blocked else None
    entry = CmePublicationEvent(id=event_id, head_key=key.key, generation=generation,
        expected_generation=generation-1, predecessor_event_id=predecessor,
        request_key=event_id, intent_hash="a"*64, event_hash="b"*64, action=action,
        result_id=result.id if action == "publish" else None,
        effective_result_id=head.effective_result_id, active_barrier_id=head.active_barrier_id,
        qualification="accepted", published_at=NOW)
    db.add(entry)
    db.add(CmePublicationVisibility(event_id=event_id, observed_committed_at=NOW,
        event_hash=entry.event_hash, generation=generation, observer_version="fixture"))
    if action == "publish":
        # Two source rows per event expose accidental event duplication in the
        # joined read; HOLD must still find these original frozen sources.
        for day in (TRADE, TRADE-timedelta(days=1)):
            db.add(CmePublicationSource(event_id=event_id, product_code="OG", trade_date=day,
                source_generation=1, source_fingerprint="c"*64))
    return key, entry


@pytest.fixture
def prepared():
    engine = create_engine("sqlite://")
    # Intentionally install only tables read by the API. No runtime warehouse,
    # typed child trees, migrations, files or credentials participate.
    for model in MODELS:
        model.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as db, db.begin():
        structure = result_header()
        variants = [result_header(variant=day, structure_id=structure.id) for day in range(1, 21)]
        for result in [structure, *variants]:
            result.persisted_at = NOW
        db.add_all([structure, *variants])
        for day in (TRADE, TRADE-timedelta(days=1)):
            db.add(CmeSourceSelectionGuard(product_code="OG", trade_date=day, source_generation=1,
                selected_report_date=REPORT, selected_receipt_id=1, selected_fingerprint="c"*64,
                status="ready", updated_at=NOW))
        keys, events = [], {}
        for result in [structure, *variants]:
            key, entry = register(db, result)
            keys.append(key)
            events[key] = entry.id
        gold, entry = register(db, structure, audience="gold_input")
        events[gold] = entry.id
        keys.append(gold)
        db.add(CmeAnalysisAttempt(id=str(uuid4()), scope_key=keys[0].scope_key, attempt_seq=1,
            producer="fixture", request_key="fixture", run_id="run-current", status="succeeded",
            started_at=NOW, finished_at=NOW, result_id=structure.id))
        db.flush()
        documents_for(db, structure, variants)
        for document in db.scalars(select(CmeServingDocument)):
            document.generated_at = NOW
    try:
        yield engine, structure, variants, keys, events
    finally:
        engine.dispose()


def request(db, **kwargs):
    return read_cme_published_document(db, **(dict(kind="snapshot", now=CLOCK) | kwargs))


@pytest.mark.parametrize("day", [TRADE, None], ids=["explicit", "latest"])
def test_one_catalog_probe_then_two_selects_and_no_body_fanout(prepared, day):
    engine, structure, variants, _keys, _events = prepared
    with Session(engine, expire_on_commit=False) as db:
        pending = result_header()
        db.add(pending)
        for kind in ("snapshot", "decision", "markdown", "html", "visual_json"):
            view, statements = capture(engine, lambda: request(db, kind=kind, trade_date=day))
            assert view.status == "available"
            assert view.result_id == (variants[4].id if kind == "decision" else structure.id)
            assert view.run_id == "run-current" and pending in db.new
            sql = [query for query, _ in statements]
            assert len(sql) == (3 if kind == "snapshot" else 2)
            assert all(query.lstrip().upper().startswith("SELECT") for query in sql)
            assert sum("sqlite_master" in query for query in sql) == int(kind == "snapshot")
            assert sum("JOIN cme_result_version" in query for query in sql) == 1
            authority, projection = sql[-2:]
            assert "cme_publication_head" in authority and "cme_serving_document" in projection
            assert "cme_serving_document" not in authority and "cme_analysis_attempt" not in authority
            assert "cme_publication_event" not in projection and "cme_publication_source" not in projection
        gold, statements = capture(engine, lambda: request(db, audience="gold_input", trade_date=day,
            published_as_of=CLOCK, run_id="run-current"))
        assert gold.status == "available" and gold.result_id == structure.id and len(statements) == 2


def test_shared_qualification_hold_chain_and_independent_gold(prepared):
    engine, structure, variants, keys, events = prepared
    with Session(engine) as db, db.begin():
        register(db, structure, audience="gold_input", action="hold", generation=2, predecessor=events[keys[-1]])
        register(db, variants[-1], action="revoke", generation=2, predecessor=events[keys[-2]])
    with Session(engine) as db:
        views = read_publications(db, keys=keys, published_as_of=CLOCK)
        assert views[keys[-1]].status == "available" and views[keys[-1]].generation == 2
        assert views[keys[-2]].reason == "active_barrier"
        assert request(db, published_as_of=CLOCK).reason == "active_barrier"
        assert request(db, audience="gold_input", published_as_of=CLOCK).result_id == structure.id
    with Session(engine) as db, db.begin():
        db.get(CmeSourceSelectionGuard, ("OG", TRADE)).source_generation = 2
    with Session(engine) as db:
        assert request(db, audience="gold_input").reason == "source_changed"
        assert request(db, audience="gold_input", published_as_of=CLOCK).reason == "publication_time_unproven"


def test_latest_date_and_version_are_chosen_before_quality_or_projection(prepared):
    engine, structure, _variants, _keys, _events = prepared
    with Session(engine, expire_on_commit=False) as db, db.begin():
        newer = result_header(quality="unknown")
        newer.persisted_at = NOW
        db.add(newer)
        register(db, newer, audience="gold_input", generation=2,
            predecessor=_events[_keys[-1]])
    with Session(engine) as db:
        for day in (TRADE, None):
            assert request(db, trade_date=day, audience="gold_input").reason == "result_quality_blocked"
    with Session(engine) as db, db.begin():
        db.get(CmeResultVersion, newer.id).quality_status = "pass"
    with Session(engine) as db:
        assert request(db, audience="gold_input").reason == "document_not_ready"
        assert request(db, audience="gold_input", run_id="run-current").reason == "run_not_current"
    with Session(engine, expire_on_commit=False) as db, db.begin():
        next_day = result_header()
        next_day.business_date = next_day.trade_date = TRADE+timedelta(days=1)
        next_day.persisted_at = NOW
        db.add(next_day)
        register(db, next_day, audience="gold_input", action="block")
    with Session(engine) as db:
        view = request(db, audience="gold_input")
        assert view.reason == "active_barrier" and view.trade_date == next_day.trade_date
        assert request(db, audience="gold_input", trade_date=TRADE).reason == "document_not_ready"
        missing = request(db, trade_date=TRADE-timedelta(days=3))
        assert missing.status == "missing" and missing.reason == "publication_missing"
        expired = request(db, now=CLOCK+timedelta(days=30))
        assert expired.status == "missing" and expired.trade_date is None
        assert request(db, trade_date=TRADE, now=CLOCK+timedelta(days=30)).result_id == structure.id


@pytest.mark.parametrize("defect,reason", [
    ("generation", "publication_chain_unproven"),
    ("predecessor", "publication_chain_unproven"),
    ("receipt_missing", "publication_time_unproven"),
    ("receipt_hash", "publication_time_unproven"),
    ("receipt_generation", "publication_time_unproven"),
    ("receipt_late", "publication_time_unproven"),
    ("input_known_at", "publication_time_unproven"),
    ("computed_at", "publication_time_unproven"),
    ("persisted_at", "publication_time_unproven"),
    ("guard_generation", "publication_time_unproven"),
    ("guard_fingerprint", "publication_time_unproven"),
    ("source_missing", "source_binding_missing"),
    ("generated_at", "publication_time_unproven"),
])
def test_pit_full_proof_is_shared_and_never_falls_back(prepared, defect, reason):
    engine, structure, _variants, keys, events = prepared
    with Session(engine) as db, db.begin():
        entry = db.get(CmePublicationEvent, events[keys[-1]])
        receipt = db.get(CmePublicationVisibility, entry.id)
        if defect == "generation":
            entry.generation, entry.expected_generation = 2, 1
        elif defect == "predecessor":
            entry.predecessor_event_id = "unknown"
        elif defect == "receipt_missing":
            db.delete(receipt)
        elif defect == "receipt_hash":
            receipt.event_hash = "f"*64
        elif defect == "receipt_generation":
            receipt.generation = 2
        elif defect == "receipt_late":
            receipt.observed_committed_at = CLOCK+timedelta(seconds=1)
        elif defect in {"input_known_at", "computed_at", "persisted_at"}:
            setattr(db.get(CmeResultVersion, structure.id), defect, CLOCK+timedelta(seconds=1))
        elif defect.startswith("guard_"):
            guard = db.get(CmeSourceSelectionGuard, ("OG", TRADE))
            setattr(guard, "source_generation" if defect == "guard_generation" else "selected_fingerprint",
                2 if defect == "guard_generation" else "f"*64)
        elif defect == "source_missing":
            for source in db.scalars(select(CmePublicationSource).where(CmePublicationSource.event_id == entry.id)):
                db.delete(source)
        elif defect == "generated_at":
            document = db.scalar(select(CmeServingDocument).where(
                CmeServingDocument.result_id == structure.id, CmeServingDocument.kind == "snapshot"))
            document.generated_at = CLOCK+timedelta(seconds=1)
    with Session(engine) as db:
        if defect != "generated_at":
            assert read_publications(db, keys=[keys[-1]], published_as_of=CLOCK)[keys[-1]].reason == reason
        view, statements = capture(engine, lambda: request(db, audience="gold_input", published_as_of=CLOCK))
        assert view.status == "blocked" and view.reason == reason and view.content is None
        assert len(statements) <= 3


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__tablename__)
def test_every_read_table_is_schema_checked_without_aborting_transaction(prepared, model):
    engine, _structure, _variants, _keys, _events = prepared
    model.__table__.drop(engine)
    with Session(engine) as db:
        view, statements = capture(engine, lambda: request(db))
        assert view.status == "blocked" and view.reason == "schema_not_ready"
        assert len(statements) == 1
        assert db.scalar(text("SELECT 1")) == 1
