"""Publication evidence on an explicitly configured disposable PostgreSQL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_publication import (
    CmeAttemptHead,
    CmeExportJob,
    CmePublicationEvent,
    CmePublicationHead,
    CmePublicationVisibility,
)
from database.models.cme_results import CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.queries.cme_evidence import (
    SourceSelectionConflict,
    advance_source_guard,
    bind_selected_evidence,
    persist_parse_evidence,
    reconcile_binding,
    selection_fingerprint,
    source_selection_fingerprint,
)
from database.queries.cme_publication import (
    HeadExpectation,
    PublicationBlocked,
    PublicationConflict,
    SourceExpectation,
    begin_attempt,
    claim_export,
    confirm_publication_visibility,
    enqueue_export,
    finish_attempt,
    finish_export,
    freeze_head_expectations,
    head_key_for_result,
    list_unconfirmed_publication_events,
    publish_page,
    publish_structure,
    read_publication,
    transition_publication,
)
from tests.database.test_cme_evidence_foundation import NOW, REPORT, TRADE, pg as evidence_pg, seed

pg = evidence_pg


def result_header(*, variant=None, structure_id=None, tag=None, quality="pass"):
    identity = tag or uuid4().hex
    return CmeResultVersion(
        id=str(uuid4()),
        namespace="cme",
        asset="XAUUSD",
        domain="options",
        result_kind="cme_options_decision" if variant else "cme_options_structure",
        business_date=TRADE,
        product_code="OG",
        trade_date=TRADE,
        variant_key=f"lookback:{variant}:report_only" if variant else "NONE",
        structure_result_id=structure_id,
        lookback_days=variant,
        mode="report_only",
        price_input_version="NONE",
        identity_hash=identity.ljust(64, "0"),
        content_hash=identity.ljust(64, "1"),
        input_set_hash="i" * 64,
        parameter_hash="p" * 64,
        schema_version="v1",
        algorithm_version="test.v1",
        quality_status=quality,
        status="partial" if variant else "available",
        source_phase="FINAL",
        computed_at=NOW,
        input_known_at=NOW,
    )


def materialize(session, *, decisions=True, bad_twentieth=False):
    _, batch, fact, header, totals, coverage = seed(session)
    evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
    guard_fingerprint = source_selection_fingerprint([fact], batch, evidence, qualification_status="qualified")
    advance_source_guard(
        session,
        product_code="OG",
        trade_date=TRADE,
        expected_generation=0,
        expected_fingerprint=None,
        selected_report_date=REPORT,
        selected_receipt_id=batch.id,
        selected_fingerprint=guard_fingerprint,
        status="pending",
    )
    binding = bind_selected_evidence(
        session,
        evidence_id=evidence.id,
        selected_receipt_id=batch.id,
        expected_generation=1,
        expected_guard_fingerprint=guard_fingerprint,
        fact_locations={fact.id: (64, "DETAIL-1")},
        input_known_at=NOW,
    )
    checks = reconcile_binding(session, binding_id=binding.id)
    structure = result_header()
    session.add(structure)
    session.flush()
    session.add(
        CmeResultInput(
            result_id=structure.id,
            role="current",
            ordinal=0,
            warehouse_fact_id=fact.id,
            batch_id=fact.batch_id,
            source_record_id=fact.source_record_id,
            version_sha256=fact.version_sha256,
            source_raw_id=fact.source_raw_id,
            raw_sha256=fact.raw_sha256,
            product_code=fact.product_code,
            trade_date=fact.trade_date,
            report_date=fact.report_date,
            phase=fact.version_type,
            input_known_at=NOW,
            source_generation=1,
            selection_fingerprint=selection_fingerprint([fact]),
            guard_fingerprint=guard_fingerprint,
            binding_id=binding.id,
        )
    )
    for check in checks:
        session.add(CmeResultCheckRef(result_id=structure.id, total_check_id=check.id))
    variants = []
    if decisions:
        for lookback in range(1, 21):
            decision = result_header(
                variant=lookback,
                structure_id=structure.id,
                quality="fail" if lookback == 20 and bad_twentieth else "pass",
            )
            session.add(decision)
            variants.append(decision)
    session.flush()
    return structure, variants, [SourceExpectation("OG", TRADE, 1, guard_fingerprint)]


def clone_structure(session, old):
    replacement = result_header()
    session.add(replacement)
    session.flush()
    for row in session.scalars(select(CmeResultInput).where(CmeResultInput.result_id == old.id)):
        values = {c.name: getattr(row, c.name) for c in CmeResultInput.__table__.c if c.name not in {"id", "result_id"}}
        session.add(CmeResultInput(result_id=replacement.id, **values))
    for row in session.scalars(select(CmeResultCheckRef).where(CmeResultCheckRef.result_id == old.id)):
        session.add(CmeResultCheckRef(result_id=replacement.id, total_check_id=row.total_check_id))
    session.flush()
    return replacement


def test_page_atomic_twenty_variants_and_gold_independent_audience(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, variants, sources = materialize(session)
        gold = publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="gold-1")
        assert gold.qualification == "accepted"
        with pytest.raises(PublicationBlocked, match="twenty"):
            publish_page(
                session,
                structure_result_id=structure.id,
                decision_result_ids=[v.id for v in variants[:-1]],
                source_expectations=sources,
                request_key="incomplete-page",
            )
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 1
        events = publish_page(
            session,
            structure_result_id=structure.id,
            decision_result_ids=[v.id for v in variants],
            source_expectations=sources,
            request_key="page-1",
        )
        assert len(events) == 21
        assert len({event.head_key for event in events}) == 21
        assert {event.generation for event in events} == {1}
        guard = session.get(CmeSourceSelectionGuard, ("OG", TRADE))
        assert guard.source_generation == 1 and guard.status == "ready"
        key = head_key_for_result(structure, audience="page")
    with Session(engine, expire_on_commit=False) as session:
        assert read_publication(session, key=key).result_id == structure.id
        assert session.scalar(select(func.count()).select_from(CmePublicationHead)) == 22


def test_twentieth_quality_failure_retains_audit_without_any_page_publication(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, variants, sources = materialize(session, bad_twentieth=True)
        with pytest.raises(PublicationBlocked, match="quality"):
            publish_page(
                session,
                structure_result_id=structure.id,
                decision_result_ids=[v.id for v in variants],
                source_expectations=sources,
                request_key="bad-20",
            )
    with Session(engine, expire_on_commit=False) as session:
        assert session.scalar(select(func.count()).select_from(CmeResultVersion)) == 21
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
        assert session.scalar(select(CmeSourceSelectionGuard.status)) == "pending"


def test_twentieth_sql_failure_rolls_back_entire_page(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, variants, sources = materialize(session)
        structure_id, variant_ids = structure.id, [v.id for v in variants]
    with engine.begin() as connection:
        connection.execute(
            text("""CREATE FUNCTION fail_twentieth() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
            IF EXISTS (SELECT 1 FROM cme_publication_head WHERE head_key=NEW.head_key
                AND variant_key='lookback:20:report_only') THEN
                RAISE EXCEPTION 'injected twentieth failure' USING ERRCODE='23514';
            END IF; RETURN NEW; END $$""")
        )
        connection.execute(
            text(
                "CREATE TRIGGER fail_twentieth BEFORE INSERT ON cme_publication_event FOR EACH ROW EXECUTE FUNCTION fail_twentieth()"
            )
        )
    with pytest.raises(IntegrityError):
        with Session(engine, expire_on_commit=False) as session, session.begin():
            publish_page(
                session,
                structure_result_id=structure_id,
                decision_result_ids=variant_ids,
                source_expectations=sources,
                request_key="sql-bad-20",
            )
    with Session(engine, expire_on_commit=False) as session:
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
        assert session.scalar(select(func.count()).select_from(CmePublicationHead)) == 0
        assert session.scalar(select(CmeSourceSelectionGuard.status)) == "pending"
        assert session.scalar(select(func.count()).select_from(CmeResultVersion)) == 21


def test_attempt_sequence_late_completion_and_idempotent_request_are_independent(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        first = begin_attempt(session, key=key, producer="worker", request_key="run-1")
        second = begin_attempt(session, key=key, producer="worker", request_key="run-2")
        assert (first.attempt_seq, second.attempt_seq) == (1, 2)
        assert begin_attempt(session, key=key, producer="worker", request_key="run-1").id == first.id
        finish_attempt(session, attempt_id=second.id, status="failed", error_code="ordinary")
        finish_attempt(session, attempt_id=first.id, status="succeeded", result_id=structure.id)
        head = session.get(CmeAttemptHead, key.scope_key)
        assert head.latest_attempt_id == second.id and head.latest_attempt_seq == 2
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
        assert session.get(CmeSourceSelectionGuard, ("OG", TRADE)).status == "pending"
        with pytest.raises(PublicationConflict, match="terminal"):
            finish_attempt(session, attempt_id=first.id, status="failed")


def test_intent_retry_does_not_restore_revoked_result_or_clear_barrier(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        initial = HeadExpectation()
        event = publish_structure(
            session,
            result_id=structure.id,
            source_expectations=sources,
            request_key="publish-original",
            head_expectations={key: initial},
        )
        revoked = transition_publication(
            session,
            key=key,
            action="revoke",
            source_expectations=sources,
            request_key="manual-revoke",
            expectation=freeze_head_expectations(session, [key])[key],
            result_id=structure.id,
            reason="manual rejection",
        )
        retry = publish_structure(
            session,
            result_id=structure.id,
            source_expectations=sources,
            request_key="publish-original",
            head_expectations={key: initial},
        )
        assert retry.id == event.id
        assert session.get(CmePublicationHead, key.key).generation == 2
        current = freeze_head_expectations(session, [key])[key]
        assert current.barrier_event_id == revoked.id and current.barrier_action == "revoke"
        with pytest.raises(PublicationBlocked, match="revoked"):
            publish_structure(
                session,
                result_id=structure.id,
                source_expectations=sources,
                request_key="retry-revoked",
                head_expectations={key: current},
                target_barriers={key: revoked.id},
                clear_reason="retry",
            )
        replacement = clone_structure(session, structure)
        with pytest.raises(PublicationConflict, match="different content"):
            publish_structure(
                session,
                result_id=replacement.id,
                source_expectations=sources,
                request_key="publish-original",
                head_expectations={key: initial},
            )
        with pytest.raises(PublicationBlocked, match="specific active barrier"):
            publish_structure(
                session,
                result_id=replacement.id,
                source_expectations=sources,
                request_key="wrong-clear",
                head_expectations={key: current},
                target_barriers={key: "wrong"},
                clear_reason="corrected rule",
            )
        cleared = transition_publication(
            session,
            key=key,
            action="clear",
            source_expectations=sources,
            request_key="clear-target",
            expectation=current,
            result_id=replacement.id,
            target_barrier_id=revoked.id,
            reason="corrected rule",
            clear_reason="new explicit revision",
        )
        assert cleared.effective_result_id is None and cleared.active_barrier_id is None
        assert read_publication(session, key=key).status == "missing"
        published = publish_structure(
            session, result_id=replacement.id, source_expectations=sources, request_key="publish-new"
        )
        assert published.generation == 4 and published.effective_result_id == replacement.id


def test_bad_source_block_and_ordinary_failed_attempt_cannot_revive_previous(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="old-prelim")
        guard = advance_source_guard(
            session,
            product_code="OG",
            trade_date=TRADE,
            expected_generation=1,
            expected_fingerprint=sources[0].fingerprint,
            selected_report_date=REPORT + timedelta(days=1),
            selected_receipt_id=None,
            selected_fingerprint="b" * 64,
            status="blocked",
            reason="empty FINAL reparse",
        )
        assert read_publication(session, key=key).status == "blocked"
        new_sources = [SourceExpectation("OG", TRADE, guard.source_generation, guard.selected_fingerprint)]
        blocked = transition_publication(
            session,
            key=key,
            action="block",
            source_expectations=new_sources,
            request_key="source-block",
            expectation=freeze_head_expectations(session, [key])[key],
            reason="empty FINAL",
        )
        attempt = begin_attempt(session, key=key, producer="worker", request_key="failed-run")
        finish_attempt(session, attempt_id=attempt.id, status="failed", error_code="failed-final")
        assert session.get(CmePublicationHead, key.key).active_barrier_id == blocked.id
        with pytest.raises(SourceSelectionConflict):
            publish_structure(
                session, result_id=structure.id, source_expectations=sources, request_key="late-old-producer"
            )


def test_visibility_is_independent_idempotent_and_pit_does_not_skip_unknown_revocation(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        event = publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="visible-1")
        event_id = event.id
        with pytest.raises(PublicationBlocked, match="independently visible"):
            confirm_publication_visibility(engine, event_id=event_id)
        with pytest.raises(IntegrityError) as error:
            with session.begin_nested():
                session.add(
                    CmePublicationVisibility(
                        event_id=event.id,
                        observed_committed_at=datetime.now(UTC),
                        event_hash=event.event_hash,
                        generation=event.generation,
                        observer_version="invalid-same-tx",
                    )
                )
                session.flush()
        assert error.value.orig.pgcode == "23514"
    with Session(engine, expire_on_commit=False) as session:
        assert [row.id for row in list_unconfirmed_publication_events(session)] == [event_id]
        assert read_publication(session, key=key).publication_time_evidence == "missing"
        assert (
            read_publication(session, key=key, published_as_of=datetime.now(UTC)).reason == "publication_time_unproven"
        )
    receipt = confirm_publication_visibility(engine, event_id=event_id)
    same = confirm_publication_visibility(engine, event_id=event_id)
    assert same.observed_committed_at == receipt.observed_committed_at
    cutoff = datetime.now(UTC)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        assert list_unconfirmed_publication_events(session) == []
        assert read_publication(session, key=key, published_as_of=cutoff).status == "available"
        revoked = transition_publication(
            session,
            key=key,
            action="revoke",
            source_expectations=sources,
            request_key="unconfirmed-revoke",
            expectation=freeze_head_expectations(session, [key])[key],
            result_id=structure.id,
            reason="manual revoke",
        )
        revoked_id = revoked.id
    with Session(engine, expire_on_commit=False) as session:
        assert (
            read_publication(session, key=key, published_as_of=datetime.now(UTC)).reason == "publication_time_unproven"
        )
        assert read_publication(session, key=key, published_as_of=cutoff).status == "available"
    confirm_publication_visibility(engine, event_id=revoked_id)
    with Session(engine, expire_on_commit=False) as session:
        assert read_publication(session, key=key, published_as_of=datetime.now(UTC)).reason == "active_barrier"
        with pytest.raises(ValueError, match="aware"):
            read_publication(session, key=key, published_as_of=datetime.now())


def test_concurrent_first_publication_has_real_lock_wait_then_cas_loser(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        structure_id = structure.id
        key = head_key_for_result(structure, audience="gold_input")
    waiting = Event()
    committed = Event()

    def loser():
        with Session(engine, expire_on_commit=False) as session:
            with pytest.raises(OperationalError) as error:
                with session.begin():
                    session.execute(text("SET LOCAL lock_timeout='250ms'"))
                    publish_structure(
                        session,
                        result_id=structure_id,
                        source_expectations=sources,
                        request_key="concurrent-second",
                        head_expectations={key: HeadExpectation()},
                    )
            assert error.value.orig.pgcode == "55P03"
            waiting.set()
            assert committed.wait(5)
            with session.begin():
                with pytest.raises(PublicationConflict, match="CAS"):
                    publish_structure(
                        session,
                        result_id=structure_id,
                        source_expectations=sources,
                        request_key="concurrent-second",
                        head_expectations={key: HeadExpectation()},
                    )

    with ThreadPoolExecutor(max_workers=1) as executor:
        try:
            with Session(engine, expire_on_commit=False) as session, session.begin():
                publish_structure(
                    session,
                    result_id=structure_id,
                    source_expectations=sources,
                    request_key="concurrent-first",
                    head_expectations={key: HeadExpectation()},
                )
                future = executor.submit(loser)
                assert waiting.wait(5)
        finally:
            committed.set()
        future.result(timeout=5)
    with Session(engine, expire_on_commit=False) as session:
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 1
        assert session.get(CmePublicationHead, key.key).generation == 1


def test_export_failure_retry_is_targeted_and_does_not_revoke_publication(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="publish-export")
        first = enqueue_export(session, result_id=structure.id, format="md", template_version="v1")
        second = enqueue_export(session, result_id=structure.id, format="html", template_version="v1")
        assert enqueue_export(session, result_id=structure.id, format="md", template_version="v1").id == first.id
        claimed = claim_export(session, job_id=second.id)
        assert claimed.id == second.id
        finish_export(
            session, job_id=claimed.id, claim_token=claimed.claim_token, error_code="DISK_FULL", retry_seconds=0
        )
        assert read_publication(session, key=key).status == "available"
        retried = claim_export(session, job_id=second.id)
        assert retried.attempt_count == 2
        assert session.get(CmeExportJob, first.id).status == "pending"
        assert session.get(CmePublicationHead, key.key).generation == 1


def test_ledger_cannot_mutate_or_append_sources_after_commit(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        event = publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="immutable")
        event_id = event.id
    for statement in (
        "UPDATE cme_publication_event SET reason='changed' WHERE id=:id",
        "DELETE FROM cme_publication_event WHERE id=:id",
        "INSERT INTO cme_publication_source (event_id,product_code,trade_date,source_generation,source_fingerprint) VALUES (:id,'OG','2026-10-22',1,:fingerprint)",
    ):
        with engine.begin() as connection:
            with pytest.raises(IntegrityError) as error:
                connection.execute(text(statement), {"id": event_id, "fingerprint": sources[0].fingerprint})
            assert error.value.orig.pgcode == "23514"


def test_publication_empty_downgrade_and_populated_refusal(pg):
    engine, config = pg
    command.downgrade(config, "20261024_0015")
    command.upgrade(config, "head")
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="keep-ledger")
    with pytest.raises(RuntimeError, match="populated CME"):
        command.downgrade(config, "20261024_0015")
    with Session(engine, expire_on_commit=False) as session:
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 1


@pytest.mark.parametrize("reason", ["MANUAL: analyst review", "CME_SOURCE_QUALITY: TOTAL mismatch"])
def test_machine_correction_only_clears_its_specific_source_quality_barrier(pg, reason):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="initial")
        blocked = transition_publication(
            session,
            key=key,
            action="block",
            source_expectations=sources,
            request_key="block-for-review",
            expectation=freeze_head_expectations(session, [key])[key],
            reason=reason,
        )
        expectation = freeze_head_expectations(session, [key])[key]
        assert expectation.barrier_reason == reason
        replacement = clone_structure(session, structure)
        arguments = dict(
            result_id=replacement.id,
            source_expectations=sources,
            request_key="machine-corrected",
            head_expectations={key: expectation},
            target_barriers={key: blocked.id},
            clear_reason="corrected_source_quality",
        )
        if reason.startswith("MANUAL:"):
            with pytest.raises(PublicationBlocked, match="manual barrier"):
                publish_structure(session, **arguments)
            assert read_publication(session, key=key).reason == "active_barrier"
        else:
            assert publish_structure(session, **arguments).effective_result_id == replacement.id


def test_current_read_refreshes_source_guard_and_pit_is_conservative_after_source_change(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        event = publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="first")
    confirm_publication_visibility(engine, event_id=event.id)
    cutoff = datetime.now(UTC)
    with Session(engine, expire_on_commit=False) as reader:
        # Keep the old mutable guard in this Session's identity map.
        old_guard = reader.get(CmeSourceSelectionGuard, ("OG", TRADE))
        assert read_publication(reader, key=key).status == "available"
        with Session(engine) as writer, writer.begin():
            advance_source_guard(
                writer,
                product_code="OG",
                trade_date=TRADE,
                expected_generation=1,
                expected_fingerprint=sources[0].fingerprint,
                selected_report_date=REPORT,
                selected_receipt_id=None,
                selected_fingerprint="c" * 64,
                status="blocked",
                reason="new bad FINAL",
            )
        assert old_guard.source_generation == 1
        assert read_publication(reader, key=key).reason == "source_changed"
        assert read_publication(reader, key=key, published_as_of=cutoff).reason == "publication_time_unproven"


@pytest.mark.parametrize("wrong_pair", [True, False])
def test_page_rejects_wrong_structure_or_scope_on_twentieth_variant(pg, wrong_pair):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, variants, sources = materialize(session)
        alternate = clone_structure(session, structure)
        bad = result_header(variant=20, structure_id=alternate.id if wrong_pair else structure.id)
        if not wrong_pair:
            bad.namespace = "another-research-namespace"
        session.add(bad)
        session.flush()
        with pytest.raises(PublicationBlocked, match="pair"):
            publish_page(
                session,
                structure_result_id=structure.id,
                decision_result_ids=[row.id for row in variants[:-1]] + [bad.id],
                source_expectations=sources,
                request_key="wrong-twentieth-pair",
            )
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0


@pytest.mark.parametrize("action", ["block", "revoke"])
def test_source_quality_barrier_cannot_replace_manual_barrier(pg, action):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        key = head_key_for_result(structure, audience="gold_input")
        publish_structure(session, result_id=structure.id, source_expectations=sources, request_key="initial")
        manual = transition_publication(
            session,
            key=key,
            action=action,
            source_expectations=sources,
            request_key="manual-restriction",
            expectation=freeze_head_expectations(session, [key])[key],
            reason="MANUAL: pending analyst review",
            result_id=structure.id if action == "revoke" else None,
        )
        snapshot = freeze_head_expectations(session, [key])[key]
        with pytest.raises(PublicationBlocked, match="cannot replace a manual barrier"):
            transition_publication(
                session,
                key=key,
                action="block",
                source_expectations=sources,
                request_key="automatic-quality",
                expectation=snapshot,
                reason="CME_SOURCE_QUALITY: new TOTAL mismatch",
            )
        head = session.get(CmePublicationHead, key.key)
        assert head.generation == 2 and head.active_barrier_id == manual.id


def test_immutable_reference_inputs_do_not_claim_current_selected_source_qualification(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, _, sources = materialize(session, decisions=False)
        current = session.scalar(select(CmeResultInput).where(CmeResultInput.result_id == structure.id))
        values = {
            column.name: getattr(current, column.name)
            for column in CmeResultInput.__table__.c
            if column.name
            not in {
                "id",
                "role",
                "ordinal",
                "source_generation",
                "selection_fingerprint",
                "guard_fingerprint",
                "binding_id",
            }
        }
        session.add(
            CmeResultInput(
                **values,
                role="reference",
                ordinal=0,
                source_generation=None,
                selection_fingerprint=None,
                guard_fingerprint=None,
                binding_id=None,
            )
        )
        session.flush()
        event = publish_structure(
            session, result_id=structure.id, source_expectations=sources, request_key="with-reference"
        )
        assert event.effective_result_id == structure.id


@pytest.mark.parametrize("defect", [None, "current", "history", "twentieth_history", "failed_history"])
def test_multiday_page_requires_each_results_exact_binding_total_groups(pg, defect):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        original, _, sources = materialize(session, decisions=False)
        current = session.scalar(select(CmeResultInput).where(CmeResultInput.result_id == original.id))
        current_checks = list(
            session.scalars(select(CmeResultCheckRef.total_check_id).where(CmeResultCheckRef.result_id == original.id))
        )
        raw, batch, fact, header, totals, coverage = seed(
            session, "b", expected=11 if defect == "failed_history" else 10
        )
        history_day = TRADE - timedelta(days=1)
        history_report = REPORT - timedelta(days=1)
        raw.report_date = history_report.isoformat()
        fact.trade_date, fact.report_date = history_day, history_report
        header.update(trade_date=history_day, report_date=history_report)
        session.flush()
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        fingerprint = source_selection_fingerprint([fact], batch, evidence, qualification_status="qualified")
        advance_source_guard(
            session,
            product_code="OG",
            trade_date=history_day,
            expected_generation=0,
            expected_fingerprint=None,
            selected_report_date=history_report,
            selected_receipt_id=batch.id,
            selected_fingerprint=fingerprint,
            status="pending",
        )
        binding = bind_selected_evidence(
            session,
            evidence_id=evidence.id,
            selected_receipt_id=batch.id,
            expected_generation=1,
            expected_guard_fingerprint=fingerprint,
            fact_locations={fact.id: (64, "DETAIL-1")},
            input_known_at=NOW,
        )
        history_checks = [check.id for check in reconcile_binding(session, binding_id=binding.id)]
        sources.append(SourceExpectation("OG", history_day, 1, fingerprint))
        current_values = {
            column.name: getattr(current, column.name)
            for column in CmeResultInput.__table__.c
            if column.name not in {"id", "result_id"}
        }
        history_values = dict(
            role="history",
            ordinal=0,
            warehouse_fact_id=fact.id,
            batch_id=fact.batch_id,
            source_record_id=fact.source_record_id,
            version_sha256=fact.version_sha256,
            source_raw_id=fact.source_raw_id,
            raw_sha256=fact.raw_sha256,
            product_code=fact.product_code,
            trade_date=fact.trade_date,
            report_date=fact.report_date,
            phase=fact.version_type,
            input_known_at=NOW,
            source_generation=1,
            selection_fingerprint=selection_fingerprint([fact]),
            guard_fingerprint=fingerprint,
            binding_id=binding.id,
        )
        structure = result_header()
        variants = [result_header(variant=day, structure_id=structure.id) for day in range(1, 21)]
        session.add_all([structure, *variants])
        session.flush()
        for result in [structure, *variants]:
            session.add(CmeResultInput(result_id=result.id, **current_values))
            session.add(CmeResultInput(result_id=result.id, **history_values))
            missing_current = defect == "current" and result is structure
            missing_history = (defect == "history" and result is structure) or (
                defect == "twentieth_history" and result is variants[-1]
            )
            for check_id in current_checks[1:] if missing_current else current_checks:
                session.add(CmeResultCheckRef(result_id=result.id, total_check_id=check_id))
            for check_id in history_checks[1:] if missing_history else history_checks:
                session.add(CmeResultCheckRef(result_id=result.id, total_check_id=check_id))
        session.flush()
        kwargs = dict(
            structure_result_id=structure.id,
            decision_result_ids=[result.id for result in variants],
            source_expectations=sources,
            request_key="multiday-page",
        )
        if defect is None:
            assert len(publish_page(session, **kwargs)) == 21
        else:
            message = "not all pass" if defect == "failed_history" else "coverage is incomplete"
            with pytest.raises(PublicationBlocked, match=message):
                publish_page(session, **kwargs)
            assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CmeResultVersion)) == 22
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == (0 if defect else 21)
