from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.data_layer.cme_evidence_ingestion import refresh_cme_source_scopes
from database.models.cme import CmeOptionRow, CmeParseRun, CmeRawFile
from database.models.cme_evidence import CmeSelectedEvidenceBinding, CmeSourceSelectionGuard
from database.models.cme_observations import (
    CmeObservationDocument,
    CmeObservationOpenInterest,
    CmeObservationVersion,
)
from database.models.warehouse import LoadBatch
from database.queries.cme_evidence import persist_parse_evidence
from database.queries.cme_observations import (
    CmeObservationReadError,
    read_cme_observation,
    read_cme_observation_document,
)
from tests.database.test_cme_evidence_foundation import REPORT, TRADE, seed
from tests.helpers.warehouse import create_collection_schema


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_collection_schema(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def _materialize(session, *, open_interest=10, suffix="a", phase="FINAL"):
    raw, batch, fact, header, totals, coverage = seed(session, suffix=suffix, actual=open_interest)
    fact.open_interest = open_interest
    fact.version_type = fact.parse_status = fact.quality_status = phase
    batch.quality_status = phase
    header["phase"] = phase
    if open_interest is None:
        for row in totals + coverage:
            if row["field_code"] == "open_interest":
                row.update(observed_value=None, presence="missing")
    else:
        next(row for row in totals if row["field_code"] == "open_interest")["observed_value"] = open_interest
        next(row for row in coverage if row["field_code"] == "open_interest")["observed_value"] = open_interest
    evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
    session.add(CmeParseRun(
        raw_file_id=raw.id,
        status=phase,
        detail_rows_count=1,
        notes_json=json.dumps({"parse_evidence_edition": evidence.edition_fingerprint}),
        created_at=datetime.now(UTC),
    ))
    session.flush()
    return refresh_cme_source_scopes(session, {("OG", TRADE)})[0]


def _copy_receipt(session, source, **updates):
    values = {
        column.name: getattr(source, column.name)
        for column in LoadBatch.__table__.columns
        if column.name != "id"
    }
    values.update(updates)
    receipt = LoadBatch(**values)
    session.add(receipt)
    session.flush()
    return receipt


@pytest.mark.parametrize("open_interest", [10, 0, None])
def test_projection_preserves_complete_zero_and_missing_open_interest(db, open_interest):
    with Session(db) as session, session.begin():
        summary = _materialize(session, open_interest=open_interest)
        version = session.get(CmeObservationVersion, summary["observation_version_id"])
        item = session.scalar(select(CmeObservationOpenInterest).where(
            CmeObservationOpenInterest.version_id == version.id))
        assert item.contract_count == 1
        assert item.open_interest == open_interest
        assert item.missing_open_interest_count == (1 if open_interest is None else 0)
        assert version.projection_status == "available"
        assert version.reason == ("CME_TOTAL_UNKNOWN" if open_interest is None else None)
        observed = read_cme_observation_document(session).content["observed_open_interest"][0]
        assert observed == {
            "expiry": "NOV26", "side": "CALL", "contracts": 1,
            "open_interest": open_interest,
        }


def test_same_source_retry_is_idempotent_and_does_not_rewrite_persisted_time(db):
    with Session(db) as session, session.begin():
        first = _materialize(session)
        version = session.get(CmeObservationVersion, first["observation_version_id"])
        persisted = version.persisted_at
        document = session.get(CmeObservationDocument, (version.id, "cme_options_observation.v1"))
        document_identity = (
            document.content_sha256, document.generated_at, document.persisted_at
        )
        second = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]
        assert second["observation_version_id"] == version.id
        assert session.scalar(select(func.count()).select_from(CmeObservationVersion)) == 1
        assert session.get(CmeObservationVersion, version.id).persisted_at == persisted
        document = session.get(CmeObservationDocument, (version.id, "cme_options_observation.v1"))
        assert (
            document.content_sha256, document.generated_at, document.persisted_at
        ) == document_identity


def test_semantically_identical_new_receipt_reuses_immutable_observation_version(db):
    with Session(db) as session, session.begin():
        first = _materialize(session)
        version = session.get(CmeObservationVersion, first["observation_version_id"])
        original_receipt_id = version.selected_receipt_id
        original_binding_id = version.binding_id
        persisted_available_at = version.available_at
        document = session.get(CmeObservationDocument, (version.id, "cme_options_observation.v1"))
        document_identity = (
            document.content_sha256,
            document.generated_at,
            document.persisted_at,
            document.body_text,
        )
        old_receipt = session.scalar(select(LoadBatch).order_by(LoadBatch.id.desc()))
        replacement = _copy_receipt(session, old_receipt, as_of=old_receipt.as_of + timedelta(minutes=1))

        second = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]

        assert replacement.id != original_receipt_id
        assert second["source_generation"] == first["source_generation"]
        assert second["source_fingerprint"] == first["source_fingerprint"]
        assert second["observation_version_id"] == version.id
        assert session.scalar(select(func.count()).select_from(CmeObservationVersion)) == 1
        session.refresh(version)
        assert version.selected_receipt_id == original_receipt_id
        assert version.binding_id == original_binding_id
        assert version.available_at == persisted_available_at
        document = session.get(CmeObservationDocument, (version.id, "cme_options_observation.v1"))
        assert (
            document.content_sha256,
            document.generated_at,
            document.persisted_at,
            document.body_text,
        ) == document_identity
        assert session.scalar(select(func.count()).select_from(CmeObservationDocument)) == 1


def test_new_final_source_generation_appends_without_rewriting_preliminary_version(db):
    with Session(db) as session:
        with session.begin():
            first = _materialize(session, suffix="a", phase="PRELIMINARY")
        with session.begin():
            second = _materialize(session, suffix="b", phase="FINAL")
            versions = list(session.scalars(select(CmeObservationVersion).order_by(
                CmeObservationVersion.source_generation)))
            assert [row.id for row in versions] == [
                first["observation_version_id"], second["observation_version_id"],
            ]
            assert [row.source_phase for row in versions] == ["PRELIMINARY", "FINAL"]
            assert [row.source_generation for row in versions] == [1, 2]
            documents = list(session.scalars(select(CmeObservationDocument).order_by(
                CmeObservationDocument.version_id)))
            assert len(documents) == 2
            assert {row.version_id for row in documents} == {row.id for row in versions}
            assert len({json.loads(row.body_text)["snapshot_id"] for row in documents}) == 2


def test_bad_new_source_materializes_unavailable_generation_instead_of_old_projection(db):
    with Session(db) as session:
        with session.begin():
            first = _materialize(session)
        with session.begin():
            bad = CmeRawFile(
                source="cme", section="PG64", raw_path="bad.pdf", sha256="b" * 64,
                report_date=(REPORT + timedelta(days=1)).isoformat(), bytes=1,
                retrieved_at=datetime(2026, 10, 25, 3, tzinfo=UTC),
            )
            session.add(bad)
            session.flush()
            session.add(CmeParseRun(raw_file_id=bad.id, status="BROKEN", created_at=bad.retrieved_at))
            session.add(CmeOptionRow(
                raw_file_id=bad.id, trade_date=TRADE.isoformat(), report_date=bad.report_date,
                version_type="BROKEN", product_code="OG", expiry="DEC26", strike=4100,
                option_type="CALL", open_interest=99,
            ))
            session.add(LoadBatch(
                dataset="cme-options", source_cursor=bad.id, transform_version="fixture.v1",
                status="loaded", quality_status="BROKEN", audit_task_run_id="bad-fixture",
                audit_task_step_id="ingest", processed=1, inserted=1, rejected=0,
                as_of=bad.retrieved_at,
            ))
            session.flush()
            summary = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]
            blocked = session.get(CmeObservationVersion, summary["observation_version_id"])
            assert blocked.id != first["observation_version_id"]
            assert blocked.projection_status == "unavailable"
            assert blocked.reason == "CME_PHASE_UNKNOWN"
            assert blocked.group_count == blocked.row_count == 0
            assert session.scalar(select(func.count()).select_from(CmeObservationDocument)) == 1
        with pytest.raises(CmeObservationReadError, match="source_not_ready"):
            read_cme_observation(session)
        with pytest.raises(CmeObservationReadError, match="source_not_ready"):
            read_cme_observation_document(session)


def test_same_raw_good_bad_good_receipts_append_distinct_auditable_versions(db):
    with Session(db) as session, session.begin():
        first = _materialize(session)
        original = session.get(CmeObservationVersion, first["observation_version_id"])
        good_receipt = session.scalar(select(LoadBatch).order_by(LoadBatch.id.desc()))
        good_values = {
            column.name: getattr(good_receipt, column.name)
            for column in LoadBatch.__table__.columns
            if column.name != "id"
        }

        _copy_receipt(
            session,
            good_receipt,
            status="partial",
            rejected=1,
            error_code="DWH_CME_RAW_REGISTRATION_REJECTED",
        )
        blocked = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]
        session.add(LoadBatch(**good_values))
        session.flush()
        restored = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]

        versions = list(session.scalars(select(CmeObservationVersion).order_by(
            CmeObservationVersion.source_generation)))
        assert [row.source_generation for row in versions] == [
            first["source_generation"], blocked["source_generation"], restored["source_generation"],
        ]
        assert [row.projection_status for row in versions] == ["available", "unavailable", "available"]
        assert len({row.snapshot_id for row in versions}) == 3
        assert versions[0].id == original.id
        assert versions[0].raw_sha256 == versions[2].raw_sha256
        assert versions[1].reason == "DWD_CME_QUALITY_BLOCKED"
        assert all(row.guard_status != "ready" for row in versions)
        documents = list(session.scalars(select(CmeObservationDocument)))
        assert {row.version_id for row in documents} == {versions[0].id, versions[2].id}
        assert len({row.content_sha256 for row in documents}) == 2


def test_projection_rolls_back_with_guard_and_binding(db):
    with Session(db) as session:
        with pytest.raises(RuntimeError, match="rollback fixture"):
            with session.begin():
                _materialize(session)
                raise RuntimeError("rollback fixture")
    with Session(db) as session:
        assert session.scalar(select(func.count()).select_from(CmeObservationVersion)) == 0
        assert session.scalar(select(func.count()).select_from(CmeObservationDocument)) == 0
        assert session.scalar(select(func.count()).select_from(CmeSelectedEvidenceBinding)) == 0
        assert session.scalar(select(func.count()).select_from(CmeSourceSelectionGuard)) == 0
