"""Source phase identity and consumers, with no PostgreSQL or runtime data."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from database.queries.cme_document_identity import identity_matches
from database.queries.cme_serving import CONTENT_TYPES
from tests.database.test_cme_publication import result_header
from tests.database.test_cme_readmodel import TRADE, identity_body


KINDS = ("snapshot", "decision", "visual_json")
INVALID_PHASES = (None, "", "UNKNOWN", "PRELIM_assumed", "final", {}, [])


def set_body_phase(body, kind, phase, *, missing=False):
    owner, key = {
        "snapshot": (body.get("data_source"), "status"),
        "decision": (body.get("data_quality"), "cme_status"),
        "visual_json": (body, "data_source_status"),
    }[kind]
    if missing:
        owner.pop(key)
    else:
        owner[key] = phase


def phase_identity(kind, header_phase):
    structure = result_header()
    decision = result_header(variant=5, structure_id=structure.id)
    structure.source_phase = decision.source_phase = header_phase
    return structure, decision, identity_body(kind, structure, decision)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("header,body_phase", [
    ("FINAL", "FINAL"), ("PRELIMINARY", "PRELIM"), ("PRELIMINARY", "PRELIMINARY"),
    ("PRELIM", "PRELIM"), ("PRELIM", "PRELIMINARY"),
])
def test_explicit_matching_phases_preserve_body_and_header(kind, header, body_phase):
    structure, decision, body = phase_identity(kind, header)
    set_body_phase(body, kind, body_phase)
    original = deepcopy(body)
    result = decision if kind == "decision" else structure
    assert identity_matches(body, kind=kind, result=result, structure=structure)
    assert body == original
    assert structure.source_phase == decision.source_phase == header


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("header,body_phase", [("PRELIMINARY", "FINAL"), ("FINAL", "PRELIM")])
def test_both_directions_of_phase_mislabeling_are_rejected(kind, header, body_phase):
    structure, decision, body = phase_identity(kind, header)
    set_body_phase(body, kind, body_phase)
    result = decision if kind == "decision" else structure
    assert not identity_matches(body, kind=kind, result=result, structure=structure)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("phase", INVALID_PHASES)
def test_invalid_body_phase_is_rejected(kind, phase):
    structure, decision, body = phase_identity(kind, "FINAL")
    set_body_phase(body, kind, phase)
    result = decision if kind == "decision" else structure
    assert not identity_matches(body, kind=kind, result=result, structure=structure)


@pytest.mark.parametrize("kind", KINDS)
def test_missing_body_phase_is_rejected(kind):
    structure, decision, body = phase_identity(kind, "FINAL")
    set_body_phase(body, kind, None, missing=True)
    result = decision if kind == "decision" else structure
    assert not identity_matches(body, kind=kind, result=result, structure=structure)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("phase", INVALID_PHASES)
def test_invalid_header_phase_cannot_qualify_even_when_body_agrees(kind, phase):
    structure, decision, body = phase_identity(kind, phase)
    result = decision if kind == "decision" else structure
    assert not identity_matches(body, kind=kind, result=result, structure=structure)
    set_body_phase(body, kind, "FINAL")
    assert not identity_matches(body, kind=kind, result=result, structure=structure)


@pytest.mark.parametrize("kind", KINDS)
def test_missing_header_phase_is_rejected(kind):
    structure, decision, body = phase_identity(kind, "FINAL")
    del structure.source_phase
    del decision.source_phase
    result = decision if kind == "decision" else structure
    assert not identity_matches(body, kind=kind, result=result, structure=structure)


@pytest.mark.parametrize("phase", ("PRELIMINARY", *INVALID_PHASES))
def test_decision_header_must_match_parent_phase(phase):
    structure, decision, body = phase_identity("decision", "FINAL")
    decision.source_phase = phase
    set_body_phase(body, "decision", phase)
    assert not identity_matches(body, kind="decision", result=decision, structure=structure)


@pytest.fixture
def phase_publication(monkeypatch):
    """Run the actual reader/hash/identity path with mocked ledger SELECTs only.

    This fixture does not prove PostgreSQL publication, source or PIT behavior.
    """
    from database.queries import cme_readmodel as reader

    def prepare(*, kind="snapshot", header_phase="FINAL", body_phase="FINAL", payload=None,
                day=TRADE, generated_at=None, missing_phase=False):
        generated = generated_at or datetime(2026, 10, 24, tzinfo=UTC)
        structure, decision, body = phase_identity(kind, header_phase)
        variants = [result_header(variant=i, structure_id=structure.id) for i in range(1, 21)]
        variants[4] = decision
        for record in (structure, *variants):
            record.business_date = record.trade_date = day
            record.source_phase = header_phase
            record.computed_at = record.input_known_at = record.persisted_at = generated
        body = identity_body(kind, structure, decision) if payload is None else deepcopy(payload)
        if kind == "snapshot":
            body["snapshot_id"] = structure.id
        set_body_phase(body, kind, body_phase, missing=missing_phase)
        encoded = json.dumps(body)
        document = SimpleNamespace(body_text=encoded, content_sha256=sha256(encoded.encode()).hexdigest(),
                                   content_type=CONTENT_TYPES[kind], generated_at=generated)
        selected, reads = [], []

        def publications(_session, *, day, audience, cutoff, clock):
            keys = [reader._key(day, audience=audience)]
            if audience == "page":
                keys += [reader._key(day, audience=audience, lookback=i) for i in range(1, 21)]
            reads.append((keys, cutoff))
            selected[:] = [structure if key.variant_key == "NONE"
                           else variants[int(key.variant_key.split(":")[1]) - 1] for key in keys]
            views = {key: SimpleNamespace(status="available", result_id=record.id)
                     for key, record in zip(keys, selected)}
            return day, keys, views, {record.id: record for record in selected}

        monkeypatch.setattr(reader, "_schema_ready", lambda _: True)
        monkeypatch.setattr(reader, "_publication_snapshot", publications)
        monkeypatch.setattr(reader, "_document_and_attempt", lambda *_args, **_kwargs: (document, None))
        session = SimpleNamespace(no_autoflush=nullcontext(), scalars=lambda _: selected, scalar=lambda _: None)
        return session, structure, document, reads

    return prepare


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("header,body_phase,missing,expected", [
    ("FINAL", "FINAL", False, "available"),
    ("PRELIMINARY", "PRELIM", False, "available"),
    ("PRELIMINARY", "FINAL", False, "blocked"),
    ("FINAL", "PRELIM", False, "blocked"),
    ("FINAL", "UNKNOWN", False, "blocked"),
    ("FINAL", "PRELIM_assumed", False, "blocked"),
    ("FINAL", None, True, "blocked"),
])
def test_reader_checks_phase_after_valid_hash_without_rewriting_document(
    phase_publication, kind, header, body_phase, missing, expected,
):
    from database.queries.cme_readmodel import read_cme_published_document

    session, structure, document, _ = phase_publication(
        kind=kind, header_phase=header, body_phase=body_phase, missing_phase=missing)
    original = vars(document).copy()
    for audience in (("page",) if kind == "decision" else ("page", "gold_input")):
        view = read_cme_published_document(session, kind=kind, trade_date=TRADE, audience=audience)
        assert view.status == expected
        assert view.structure_result_id == structure.id
        if expected == "blocked":
            assert view.reason == "document_identity_mismatch" and view.content is None
        else:
            assert view.content == json.loads(document.body_text)
    assert vars(document) == original
