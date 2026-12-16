"""Gold consumes committed materialized CME publications, never CME files."""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from apps.analysis.gold_policy.cme_options_loader import load_cme_options_published
from apps.analysis.gold_policy.feature_snapshot import build_feature_snapshot
from apps.analysis.gold_policy.runtime_inputs import prepare_gold_policy_formal_options_inputs
from apps.features.options.bulletin_dates import eligible_cme_bulletin_dates
from tests.analysis.test_gold_cme_options_loader import _payload
from tests.database.test_cme_evidence_foundation import pg as evidence_pg
from tests.database.test_cme_document_identity_phase import phase_publication as phase_fixture

pg = evidence_pg
phase_publication = phase_fixture
DAY = date(2026, 8, 7)
CUTOFF = datetime(2026, 8, 7, 23, tzinfo=UTC)


def _document(payload=None, *, status="available", reason="published"):
    return SimpleNamespace(
        status=status, reason=reason, result_id="immutable-result-id", run_id="producer-run",
        content=payload if payload is not None else _payload(), generated_at=CUTOFF - timedelta(hours=1),
    )


def _mock_reader(monkeypatch, implementation):
    monkeypatch.setattr("database.queries.cme_readmodel.read_cme_published_document", implementation)


@pytest.mark.parametrize("phase,quality", [("FINAL", "accepted"), ("PRELIM", "observe")])
def test_gold_reader_pins_audience_cutoff_and_has_no_filesystem_access(monkeypatch, phase, quality):
    calls = []

    def read(session, **kwargs):
        calls.append((session, kwargs))
        return _document(json.dumps(_payload(status=phase)))

    _mock_reader(monkeypatch, read)
    session = object()
    with monkeypatch.context() as forbid:
        def forbidden(*args, **kwargs):
            raise AssertionError("Gold CME inputs cannot read files")
        forbid.setattr(Path, "read_text", forbidden)
        forbid.setattr(Path, "read_bytes", forbidden)
        result = load_cme_options_published(session=session, trade_date=DAY, decision_as_of=CUTOFF)
    assert (result.status, result.source_status, result.quality) == ("available", phase, quality)
    assert result.artifact_path is None and result.result_id == "immutable-result-id"
    assert calls == [(session, dict(kind="snapshot", trade_date=DAY, audience="gold_input", published_as_of=CUTOFF))]
    with pytest.raises(TypeError):
        result.payload["trade_date"] = "changed"


def test_missing_current_date_uses_only_existing_t_minus_one_policy(monkeypatch):
    calls = []
    payload = _payload()
    payload["trade_date"] = "2026-08-06"
    payload["data_source"]["report_date"] = "2026-08-06"

    def read(session, **kwargs):
        calls.append(kwargs["trade_date"])
        return _document(status="missing", reason="publication_missing") if len(calls) == 1 else _document(payload)

    _mock_reader(monkeypatch, read)
    result = load_cme_options_published(session=object(), trade_date=DAY, decision_as_of=CUTOFF)
    assert result.status == "available"
    assert result.payload["trade_date"] == "2026-08-06"
    assert calls == [DAY, date(2026, 8, 6)]


@pytest.mark.parametrize("reason", [
    "active_barrier", "source_changed", "document_not_ready", "schema_not_ready", "document_identity_mismatch",
])
def test_blocked_current_publication_cannot_fall_back_to_prior_or_files(monkeypatch, reason):
    calls = []

    def read(session, **kwargs):
        calls.append(kwargs)
        return _document(status="blocked", reason=reason)

    _mock_reader(monkeypatch, read)
    result = load_cme_options_published(session=object(), trade_date=DAY, decision_as_of=CUTOFF)
    assert (result.status, result.reason_code) == ("blocked", reason)
    assert len(calls) == 1 and result.payload is None


@pytest.mark.parametrize("header,body_phase,missing,quality", [
    ("FINAL", "FINAL", False, "accepted"),
    ("PRELIMINARY", "PRELIM", False, "observe"),
    ("PRELIMINARY", "PRELIMINARY", False, "observe"),
    ("PRELIMINARY", "FINAL", False, None),
    ("FINAL", "PRELIM", False, None),
    ("FINAL", "UNKNOWN", False, None),
    ("FINAL", "PRELIM_assumed", False, None),
    ("FINAL", None, True, None),
    (None, "FINAL", False, None),
    ("UNKNOWN", "FINAL", False, None),
    ("PRELIM_assumed", "FINAL", False, None),
])
def test_gold_qualification_uses_phase_checked_document(
    phase_publication, header, body_phase, missing, quality,
):
    session, structure, document, reads = phase_publication(
        header_phase=header, body_phase=body_phase, missing_phase=missing,
        payload=_payload(), day=DAY, generated_at=CUTOFF - timedelta(hours=1))
    original = vars(document).copy()
    result = load_cme_options_published(session=session, trade_date=DAY, decision_as_of=CUTOFF)
    assert len(reads) == 1  # A blocked current date cannot borrow an older publication.
    assert result.quality == quality
    if quality is None:
        assert (result.status, result.reason_code) == ("blocked", "document_identity_mismatch")
        assert result.payload is None and result.source_status is None
    else:
        assert (result.status, result.source_status, result.result_id) == ("available", body_phase, structure.id)
        assert result.reason_code == (
            "cme_options_publication_final" if quality == "accepted" else "cme_options_publication_prelim_observe")
    assert vars(document) == original


@pytest.mark.parametrize("mutation", ["future", "wrong_date", "bad_source", "bad_json"])
def test_invalid_persisted_content_is_blocked_without_repair_or_reconstruction(monkeypatch, mutation):
    payload = _payload()
    if mutation == "future":
        payload["generated_at"] = (CUTOFF + timedelta(seconds=1)).isoformat()
    elif mutation == "wrong_date":
        payload["trade_date"] = "2026-08-05"
    elif mutation == "bad_source":
        payload["data_source"]["source_url"] = "https://example.invalid/cme.pdf"
    else:
        payload = "{invalid"
    _mock_reader(monkeypatch, lambda *args, **kwargs: _document(payload))
    result = load_cme_options_published(session=object(), trade_date=DAY, decision_as_of=CUTOFF)
    assert (result.status, result.reason_code) == ("blocked", "cme_options_document_invalid")


def test_database_error_is_explicit_and_never_uses_storage(monkeypatch):
    def read(*args, **kwargs):
        raise OperationalError("isolated failure", {}, Exception("offline"))

    _mock_reader(monkeypatch, read)
    result = load_cme_options_published(session=object(), trade_date=DAY, decision_as_of=CUTOFF)
    assert (result.status, result.reason_code) == ("blocked", "cme_options_database_unavailable")


def test_owned_session_is_read_only_and_closes_without_commit(monkeypatch):
    statements, lifecycle = [], []

    class OwnedSession:
        def __enter__(self):
            lifecycle.append("entered")
            return self

        def __exit__(self, *args):
            lifecycle.append("closed")

        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        def execute(self, statement):
            statements.append(str(statement))

        def commit(self):
            raise AssertionError("the Gold reader must not commit")

    monkeypatch.setattr("database.models.engine.SessionLocal", OwnedSession)
    _mock_reader(monkeypatch, lambda *args, **kwargs: _document())
    result = load_cme_options_published(trade_date=DAY, decision_as_of=CUTOFF)
    assert result.status == "available"
    assert statements == ["SET TRANSACTION READ ONLY"]
    assert lifecycle == ["entered", "closed"]


def _current(day):
    fixture = Path(__file__).parents[1] / "fixtures/gold_policy/readiness_v2/ready.json"
    payload = json.loads(fixture.read_text())["input"]
    return build_feature_snapshot(json.loads(json.dumps(payload).replace("2025-01-17", day.isoformat())))


def _ingest_pg(db, monkeypatch, root, phase, bulletin):
    from apps.data_layer.warehouse_sources import load_source_warehouse
    from apps.features.options.black76 import black76_price
    from apps.parsers.cme import pdf_parser
    from apps.worker.pipelines.cme import CmePipelineState
    from database.queries.cme import ingest_cme_parse_result
    from tests.data_layer.test_cme_evidence_ingestion import Document

    expiry = (bulletin + timedelta(days=100)).strftime("%b%y").upper()
    words, y = [], 130
    for side in ("CALL", "PUT"):
        words += [(10, y, "OG"), (30, y, side), (10, y + 20, expiry)]
        y += 40
        total = 0
        for strike in (4000, 4200, 4400):
            oi = 1000 if (side == "CALL" and strike == 4400) or (side == "PUT" and strike == 4000) else 100
            total += oi
            words += [
                (10, y, str(strike)), (330, y, str(black76_price(4200, strike, .2, .2, side))),
                (400, y, ".5"), (460, y, "0"), (490, y, "3"), (520, y, "2"),
                (545, y, str(oi)), (565, y, "-"), (580, y, "2"),
            ]
            y += 20
        words += [(10, y, "TOTAL"), (460, y, "0"), (490, y, "9"), (520, y, "6"),
                  (545, y, str(total)), (565, y, "-"), (580, y, "6")]
        y += 30

    def document(_):
        doc = Document(words, phase)
        stamp = bulletin.strftime("%a, %b %d, %Y")
        doc.pages[0].get_text = lambda kind: [] if kind == "words" else f"{stamp} {phase} BULLETIN #1"
        return doc

    monkeypatch.setattr(pdf_parser.fitz, "open", document)
    path = root / "official.pdf"
    path.write_bytes(repr((phase, bulletin)).encode())
    parsed = pdf_parser.parse_pg64_pdf(path)
    loaded = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=parsed,
                                    source_url="https://www.cmegroup.com/bulletin.pdf")
    db.commit()
    load_source_warehouse(db, "cme-options", record_ids=[loaded.raw_file_id], dry_run=False)
    db.commit()
    return CmePipelineState(parse_result=parsed, ingest_result=loaded)


@pytest.mark.parametrize("phase,quality", [("FINAL", "accepted"), ("PRELIMINARY", "observe")])
def test_real_postgres_worker_gold_publication_pit_and_no_file_fallback(pg, monkeypatch, tmp_path, phase, quality):
    from apps.worker.pipelines.cme import run_cme_step
    from database.models.cme_evidence import CmeSourceSelectionGuard
    from database.models.cme_results import CmeResultVersion
    from database.queries.cme_publication import (
        SourceExpectation, freeze_head_expectations, head_key_for_result, transition_publication,
    )

    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        bulletin = eligible_cme_bulletin_dates(datetime.now(UTC).date())[-1]
        state = _ingest_pg(db, monkeypatch, tmp_path, phase, bulletin)
        summary = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="gold-db-consumer")
        info = summary["persistence"]
        record = db.get(CmeResultVersion, info["result_id"])
        # Consume the preceding eligible session, with an actually committed
        # publication. No artificial historical commit time is claimed.
        cutoff = datetime.now(UTC) + timedelta(seconds=1)
        current = _current(cutoff.date())
        with monkeypatch.context() as forbid:
            def forbidden(*args, **kwargs):
                raise AssertionError("Gold formal input must be DB-only")
            forbid.setattr(Path, "read_bytes", forbidden)
            forbid.setattr(Path, "read_text", forbidden)
            loaded = load_cme_options_published(session=db, trade_date=cutoff.date(), decision_as_of=cutoff)
            runtime = prepare_gold_policy_formal_options_inputs(
                storage_root=tmp_path, current=current, decision_as_of=cutoff, db=db)
        assert (loaded.status, loaded.quality, loaded.result_id) == ("available", quality, record.id)
        assert loaded.payload["trade_date"] == bulletin.isoformat()
        assert runtime.summary()["result_id"] == record.id
        assert runtime.summary()["artifact_path"] is None
        assert runtime.snapshot.options_snapshot_id == "cme_result:" + record.id
        # Correct SHA and IDs cannot promote PRELIM to FINAL, or relabel FINAL.
        # Simulate corrupt/imported data only inside a rollback-only savepoint
        # in this disposable schema; normal PG writes remain immutable.
        import hashlib
        from sqlalchemy import text
        from database.queries.cme_serving import get_serving_document
        document = get_serving_document(db, result_id=record.id, kind="snapshot")
        bad = json.loads(document.body_text)
        bad["data_source"]["status"] = "FINAL" if phase == "PRELIMINARY" else "PRELIM"
        encoded = json.dumps(bad)
        savepoint = db.begin_nested()
        try:
            db.execute(text("ALTER TABLE cme_serving_document DISABLE TRIGGER cme_serving_write_once"))
            db.execute(text("UPDATE cme_serving_document SET body_text=:body, content_sha256=:sha WHERE id=:id"),
                       {"body": encoded, "sha": hashlib.sha256(encoded.encode()).hexdigest(), "id": document.id})
            db.execute(text("ALTER TABLE cme_serving_document ENABLE TRIGGER cme_serving_write_once"))
            rejected = load_cme_options_published(session=db, trade_date=cutoff.date(), decision_as_of=cutoff)
            assert (rejected.status, rejected.reason_code, rejected.quality) == (
                "blocked", "document_identity_mismatch", None)
        finally:
            savepoint.rollback()
        before = cutoff.replace(hour=0, minute=0, second=0, microsecond=0)
        assert load_cme_options_published(session=db, trade_date=cutoff.date(), decision_as_of=before).status != "available"
        # A Gold revoke is authoritative even while page and all export files
        # remain available. There is no page-head or filesystem fallback.
        gold = head_key_for_result(record, audience="gold_input")
        guard = db.get(CmeSourceSelectionGuard, (record.product_code, record.trade_date))
        transition_publication(
            db, key=gold, action="revoke", result_id=record.id,
            source_expectations=[SourceExpectation(guard.product_code, guard.trade_date,
                guard.source_generation, guard.selected_fingerprint)],
            expectation=freeze_head_expectations(db, [gold])[gold], request_key="gold-only-revoke", reason="manual_review",
        )
        db.commit()
        assert Path(summary["json_path"]).is_file()
        assert load_cme_options_published(
            session=db, trade_date=cutoff.date(), decision_as_of=datetime.now(UTC) + timedelta(seconds=1),
        ).status == "blocked"
