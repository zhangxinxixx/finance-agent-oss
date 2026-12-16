"""Explicit disposable PostgreSQL tests; never discover application credentials."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Event
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.cme import CmeRawFile
from database.models.cme_evidence import (
    CME_EVIDENCE_TABLES,
    FIELDS,
    CmeParseEvidence,
    CmeTotalObservation,
    CmeDetailFieldCoverage,
    CmeTotalResolution,
    CmeTotalResolutionMember,
    CmeTotalCheck,
    CmeSourceSelectionGuard,
    CmeSelectedEvidenceBinding,
)
from database.models.warehouse import LoadBatch, SourceDimension, WarehouseBase
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_evidence import (
    EvidenceConflict,
    SourceSelectionConflict,
    persist_parse_evidence,
    lock_source_guard,
    advance_source_guard,
    selection_fingerprint,
    bind_selected_evidence,
    reconcile_binding,
)

NOW = datetime(2026, 10, 24, 3, tzinfo=UTC)
TRADE = date(2026, 10, 22)
REPORT = date(2026, 10, 23)


@pytest.fixture
def pg():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL required; no application .env")
    url = make_url(supplied)
    assert url.get_backend_name() == "postgresql"
    schema = "cme_evidence_" + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    engine = create_engine(target)
    config = build_alembic_config(target.render_as_string(hide_password=False))
    try:
        command.upgrade(config, "head")
        yield engine, config
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def seed(session, suffix="a", *, expected=10, actual=10):
    raw = CmeRawFile(
        id=str(uuid4()),
        source="cme",
        section="PG64",
        raw_path="fixture.pdf",
        sha256=suffix * 64,
        report_date=REPORT.isoformat(),
        bytes=1,
        retrieved_at=NOW - timedelta(hours=1),
    )
    session.add(raw)
    source = SourceDimension(source_key="cme-" + suffix)
    session.add(source)
    session.flush()
    batch = LoadBatch(
        dataset="cme-options",
        source_cursor=raw.id,
        transform_version="fixture.v1",
        status="loaded",
        quality_status="FINAL",
        audit_task_run_id="isolated-fixture",
        audit_task_step_id="ingest",
        processed=1,
        inserted=1,
        rejected=0,
        as_of=NOW,
    )
    session.add(batch)
    session.flush()
    fact = CmeOptionFact(
        source_id=source.id,
        batch_id=batch.id,
        source_raw_id=raw.id,
        raw_sha256=raw.sha256,
        retrieved_at=NOW,
        parse_status="FINAL",
        quality_status="FINAL",
        trade_date=TRADE,
        report_date=REPORT,
        version_type="FINAL",
        product_code="OG",
        underlying="GC",
        expiry="NOV26",
        strike=4000,
        option_type="CALL",
        settlement=Decimal("12.123456789123"),
        delta=Decimal(".500000000001"),
        open_interest=actual,
        oi_change=-2,
        globex_volume=0,
        outcry_volume=1,
        pnt_volume=2,
        version_sha256=suffix * 64,
        source_record_id="row-1",
        source_page=64,
    )
    session.add(fact)
    session.flush()
    header = dict(
        source_raw_id=raw.id,
        raw_sha256=raw.sha256,
        edition_fingerprint=suffix * 64,
        parser_version="fixture-parser.v1",
        schema_version="evidence.v1",
        config_version="config.v1",
        product_code="OG",
        trade_date=TRADE,
        report_date=REPORT,
        phase="FINAL",
        scope="monthly",
        page_start=64,
        page_end=65,
        expected_rows=1,
        parsed_rows=1,
        skipped_rows=0,
        skip_reason=None,
        parse_available_at=NOW,
    )
    totals = [
        dict(
            scope="monthly",
            expiry="NOV26",
            side="CALL",
            total_role="monthly",
            source_page=64,
            row_locator="TOTAL-1",
            occurrence_ordinal=0,
            field_code=field,
            observed_value=expected if field == "open_interest" else getattr(fact, field),
            presence="present",
            reason=None,
        )
        for field in FIELDS
    ]
    coverage = [
        dict(
            scope="monthly",
            expiry="NOV26",
            strike=Decimal("4000"),
            side="CALL",
            source_page=64,
            row_locator="DETAIL-1",
            field_code=field,
            observed_value=getattr(fact, field),
            presence="present",
            included=True,
            skip_reason=None,
        )
        for field in FIELDS
    ]
    return raw, batch, fact, header, totals, coverage


def bind(session, batch, fact, evidence):
    fingerprint = selection_fingerprint([fact])
    advance_source_guard(
        session,
        product_code="OG",
        trade_date=TRADE,
        expected_generation=0,
        expected_fingerprint=None,
        selected_report_date=REPORT,
        selected_receipt_id=batch.id,
        selected_fingerprint=fingerprint,
        status="pending",
    )
    return bind_selected_evidence(
        session,
        evidence_id=evidence.id,
        selected_receipt_id=batch.id,
        expected_generation=1,
        fact_locations={fact.id: (64, "DETAIL-1")},
        input_known_at=NOW,
    )


@pytest.mark.parametrize(
    "case,expected_status",
    [
        ("single", "pass"),
        ("identical", "pass"),
        ("conflict", "unknown"),
        ("missing_duplicate", "unknown"),
        ("missing_coverage", "unknown"),
        ("skipped_coverage", "unknown"),
        ("mismatch", "fail"),
    ],
)
def test_exact_five_field_checks_keep_all_total_occurrences(pg, case, expected_status):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        raw, batch, fact, header, totals, coverage = seed(session, actual=11 if case == "mismatch" else 10)
        if case in {"identical", "conflict", "missing_duplicate"}:
            duplicate = dict(
                next(row for row in totals if row["field_code"] == "open_interest"),
                row_locator="TOTAL-2",
                source_page=65,
                occurrence_ordinal=1,
            )
            if case == "conflict":
                duplicate["observed_value"] = 99
            if case == "missing_duplicate":
                duplicate.update(observed_value=None, presence="missing")
            totals.append(duplicate)
        if case == "missing_coverage":
            next(c for c in coverage if c["field_code"] == "open_interest").update(
                presence="missing", observed_value=None
            )
        if case == "skipped_coverage":
            next(c for c in coverage if c["field_code"] == "open_interest").update(
                included=False, skip_reason="unparseable contract"
            )
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        binding = bind(session, batch, fact, evidence)
        checks = reconcile_binding(session, binding_id=binding.id)
        oi = next(c for c in checks if c.field_code == "open_interest")
        assert oi.status == expected_status
        assert len(checks) == 5
        assert next(c for c in checks if c.field_code == "globex_volume").expected == 0
        assert next(c for c in checks if c.field_code == "oi_change").actual == -2
        if case == "identical":
            resolution = session.get(CmeTotalResolution, oi.resolution_id)
            assert resolution.status == "identical_duplicate"
            assert resolution.resolved_value == 10 and resolution.candidate_count == 2
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(CmeTotalResolutionMember)
                    .where(CmeTotalResolutionMember.resolution_id == resolution.id)
                )
                == 2
            )
        assert session.scalar(select(func.count()).select_from(CmeTotalObservation)) == len(totals)
        assert fact.settlement == Decimal("12.123456789123")
    with Session(engine) as session:
        check = session.scalar(select(CmeTotalCheck).where(CmeTotalCheck.field_code == "open_interest"))
        assert check.status == expected_status  # fail/unknown persist, not rollback
        assert session.scalar(select(CmeOptionFact.settlement)) == Decimal("12.123456789123")
        assert session.scalar(select(CmeDetailFieldCoverage.strike)) == Decimal("4000.00000000")
        assert session.scalar(select(CmeParseEvidence.parse_available_at)) == NOW


def test_parse_bundle_idempotence_conflict_and_database_freeze(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, _, _, header, totals, coverage = seed(session)
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        identity = evidence.id
    with Session(engine) as session, session.begin():
        again = persist_parse_evidence(
            session,
            header=dict(header, parse_available_at=NOW + timedelta(hours=2)),
            totals=list(reversed(totals)),
            coverage=coverage,
        )
        assert again.id == identity and again.parse_available_at == NOW
    with Session(engine) as session, session.begin():
        with pytest.raises(EvidenceConflict):
            persist_parse_evidence(
                session, header=header, totals=[dict(t, observed_value=123) for t in totals], coverage=coverage
            )
    for statement in (
        "UPDATE cme_parse_evidence SET parsed_rows=0 WHERE id=:id",
        "DELETE FROM cme_parse_evidence WHERE id=:id",
        "INSERT INTO cme_total_observation SELECT evidence_id,scope,expiry,side,total_role,source_page,'late-row',100,field_code,observed_value,presence,reason,'late-id',created_at FROM cme_total_observation LIMIT 1",
    ):
        with engine.begin() as connection:
            with pytest.raises(IntegrityError) as error:
                connection.execute(text(statement), {"id": identity})
            assert error.value.orig.pgcode == "23514"


def test_naive_timestamp_and_missing_zero_rejected(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, _, _, header, totals, coverage = seed(session)
        with pytest.raises(ValueError, match="aware"):
            persist_parse_evidence(
                session,
                header=dict(header, parse_available_at=NOW.replace(tzinfo=None)),
                totals=totals,
                coverage=coverage,
            )
        coverage[0].update(presence="missing", observed_value=0)
        with pytest.raises(IntegrityError):
            persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CmeParseEvidence)) == 0


def test_guard_cas_rollback_and_no_implicit_commit(pg):
    engine, _ = pg
    with Session(engine) as session:
        with pytest.raises(ValueError, match="begin"):
            lock_source_guard(session, product_code="OG", trade_date=TRADE)
        with session.begin():
            guard = lock_source_guard(session, product_code="OG", trade_date=TRADE)
            assert guard.source_generation == 0
            with pytest.raises(ValueError, match="publication"):
                advance_source_guard(
                    session,
                    product_code="OG",
                    trade_date=TRADE,
                    expected_generation=0,
                    expected_fingerprint=None,
                    selected_report_date=REPORT,
                    selected_receipt_id=None,
                    selected_fingerprint="a" * 64,
                    status="ready",
                )
            advance_source_guard(
                session,
                product_code="OG",
                trade_date=TRADE,
                expected_generation=0,
                expected_fingerprint=None,
                selected_report_date=REPORT,
                selected_receipt_id=None,
                selected_fingerprint="a" * 64,
                status="pending",
            )
        with pytest.raises(RuntimeError):
            with session.begin():
                advance_source_guard(
                    session,
                    product_code="OG",
                    trade_date=TRADE,
                    expected_generation=1,
                    expected_fingerprint="a" * 64,
                    selected_report_date=REPORT + timedelta(days=1),
                    selected_receipt_id=None,
                    selected_fingerprint="b" * 64,
                    status="blocked",
                )
                raise RuntimeError("caller rollback")
    with Session(engine) as session, session.begin():
        guard = lock_source_guard(session, product_code="OG", trade_date=TRADE)
        assert guard.source_generation == 1 and guard.selected_fingerprint == "a" * 64
        with pytest.raises(SourceSelectionConflict):
            advance_source_guard(
                session,
                product_code="OG",
                trade_date=TRADE,
                expected_generation=0,
                expected_fingerprint=None,
                selected_report_date=REPORT,
                selected_receipt_id=None,
                selected_fingerprint="c" * 64,
                status="pending",
            )
        advance_source_guard(
            session,
            product_code="OG",
            trade_date=TRADE,
            expected_generation=1,
            expected_fingerprint="a" * 64,
            selected_report_date=REPORT,
            selected_receipt_id=None,
            selected_fingerprint="a" * 64,
            status="pending",
        )
        assert guard.source_generation == 1  # unchanged retry does not bump


@pytest.mark.parametrize("preexisting", [False, True])
def test_guard_initialization_serializes_sessions_and_new_report_date(pg, preexisting):
    engine, _ = pg
    lock_timeout_observed = Event()
    holder_finished = Event()
    if preexisting:
        with Session(engine) as session, session.begin():
            lock_source_guard(session, product_code="OG", trade_date=TRADE)

    def contender():
        with Session(engine) as session:
            with pytest.raises(OperationalError) as error:
                with session.begin():
                    session.execute(text("SET LOCAL lock_timeout='250ms'"))
                    lock_source_guard(session, product_code="OG", trade_date=TRADE)
            assert error.value.orig.pgcode == "55P03"  # PostgreSQL proves a real lock wait
            lock_timeout_observed.set()
            assert holder_finished.wait(5)
            with session.begin():
                guard = lock_source_guard(session, product_code="OG", trade_date=TRADE)
                assert guard.source_generation == 1
                with pytest.raises(SourceSelectionConflict):
                    advance_source_guard(
                        session,
                        product_code="OG",
                        trade_date=TRADE,
                        expected_generation=0,
                        expected_fingerprint=None,
                        selected_report_date=REPORT + timedelta(days=1),
                        selected_receipt_id=None,
                        selected_fingerprint="b" * 64,
                        status="pending",
                    )
                advance_source_guard(
                    session,
                    product_code="OG",
                    trade_date=TRADE,
                    expected_generation=1,
                    expected_fingerprint="a" * 64,
                    selected_report_date=REPORT + timedelta(days=1),
                    selected_receipt_id=None,
                    selected_fingerprint="b" * 64,
                    status="blocked",
                )

    with ThreadPoolExecutor(max_workers=1) as executor:
        try:
            with Session(engine) as session, session.begin():
                lock_source_guard(session, product_code="OG", trade_date=TRADE)
                advance_source_guard(
                    session,
                    product_code="OG",
                    trade_date=TRADE,
                    expected_generation=0,
                    expected_fingerprint=None,
                    selected_report_date=REPORT,
                    selected_receipt_id=None,
                    selected_fingerprint="a" * 64,
                    status="pending",
                )
                future = executor.submit(contender)
                assert lock_timeout_observed.wait(5)
        finally:
            holder_finished.set()
        future.result(timeout=5)
    with Session(engine) as session:
        guard = session.get(CmeSourceSelectionGuard, ("OG", TRADE))
        assert guard.source_generation == 2 and guard.selected_report_date == REPORT + timedelta(days=1)
        assert session.scalar(select(func.count()).select_from(CmeSourceSelectionGuard)) == 1


def test_guard_lock_precedes_autoflush_of_caller_facts(pg):
    engine, _ = pg
    statements = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        with Session(engine) as session, session.begin():
            session.add(SourceDimension(source_key="pending-writer"))
            lock_source_guard(session, product_code="OG", trade_date=TRADE)
            assert not any("INSERT INTO dwh_dim_source" in s for s in statements)
            session.flush()
        lock_index = next(i for i, s in enumerate(statements) if "FOR UPDATE" in s)
        fact_index = next(i for i, s in enumerate(statements) if "INSERT INTO dwh_dim_source" in s)
        assert lock_index < fact_index
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def test_safe_migration_downgrade_and_old_record_preservation(pg):
    engine, config = pg
    command.downgrade(config, "20261012_0014")
    assert not ({t.name for t in CME_EVIDENCE_TABLES} & set(inspect(engine).get_table_names()))
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO dwh_dim_source (source_key) VALUES ('old-record')"))
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT source_key FROM dwh_dim_source WHERE source_key='old-record'"))
            == "old-record"
        )
    with Session(engine) as session, session.begin():
        _, _, _, header, totals, coverage = seed(session)
        persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
    with pytest.raises(RuntimeError, match="populated CME"):
        command.downgrade(config, "20261012_0014")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM cme_parse_evidence")) == 1
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()


def test_cross_evidence_check_fk_and_identity_mismatch_rejected(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, batch, fact, header, totals, coverage = seed(session)
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        binding = bind(session, batch, fact, evidence)
        checks = reconcile_binding(session, binding_id=binding.id)
        check = checks[0]
        _, _, _, header2, totals2, coverage2 = seed(session, "b")
        second = persist_parse_evidence(session, header=header2, totals=totals2, coverage=coverage2)
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                session.execute(
                    text(
                        "INSERT INTO cme_total_check (id,created_at,binding_id,evidence_id,aggregate_id,resolution_id,scope,expiry,side,total_role,field_code,expected,actual,diff,tolerance,status) VALUES ('bad',now(),:binding,:evidence,:aggregate,:resolution,'monthly','NOV26','CALL','monthly','oi_change',NULL,NULL,NULL,0,'unknown')"
                    ),
                    dict(
                        binding=binding.id,
                        evidence=second.id,
                        aggregate=check.aggregate_id,
                        resolution=check.resolution_id,
                    ),
                )
        with pytest.raises(EvidenceConflict, match="raw identity"):
            persist_parse_evidence(session, header=dict(header, raw_sha256="c" * 64), totals=totals, coverage=coverage)


def test_nested_bundle_and_numeric_semantic_idempotence(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, _, _, header, totals, coverage = seed(session)
        coverage = [dict(row, strike=4000) for row in coverage]
        with session.begin_nested():
            evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        identity = evidence.id
    with Session(engine) as session, session.begin():
        again = persist_parse_evidence(
            session,
            header=header,
            totals=totals,
            coverage=[dict(row, strike=Decimal("4000.00000000")) for row in coverage],
        )
        assert again.id == identity
        with pytest.raises(ValueError, match="scale"):
            persist_parse_evidence(
                session,
                header=header,
                totals=totals,
                coverage=[dict(row, strike=Decimal("4000.000000001")) for row in coverage],
            )
        with pytest.raises(ValueError, match="finite"):
            persist_parse_evidence(
                session, header=header, totals=totals, coverage=[dict(row, strike=Decimal("NaN")) for row in coverage]
            )


@pytest.mark.parametrize("invalid", ["receipt_error", "receipt_quality", "fact_parse", "fact_quality"])
def test_binding_keeps_existing_selector_phase_qualification(pg, invalid):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, batch, fact, header, totals, coverage = seed(session)
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        if invalid == "receipt_error":
            batch.error_code = "DWD_INVALID"
        if invalid == "receipt_quality":
            batch.quality_status = "PRELIMINARY"
        if invalid == "fact_parse":
            fact.parse_status = "PRELIMINARY"
        if invalid == "fact_quality":
            fact.quality_status = "PRELIMINARY"
        session.flush()
        with pytest.raises(EvidenceConflict, match="qualification"):
            bind(session, batch, fact, evidence)
        assert session.scalar(select(func.count()).select_from(CmeSelectedEvidenceBinding)) == 0


def test_sql_check_rejects_null_pass_diff_and_cross_field_resolution(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, batch, fact, header, totals, coverage = seed(session)
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        binding = bind(session, batch, fact, evidence)
        checks = reconcile_binding(session, binding_id=binding.id)
        check = next(c for c in checks if c.field_code == "open_interest")
        other = next(c for c in checks if c.field_code == "globex_volume")
        for field, resolution, expected, actual, diff in (
            ("open_interest", check.resolution_id, 100, 101, None),
            ("open_interest", other.resolution_id, 10, 10, 0),
        ):
            # A distinct aggregate rule avoids the existing check's unique key.
            aggregate_id = str(uuid4())
            session.execute(
                text(
                    "INSERT INTO cme_detail_aggregate (id,created_at,binding_id,scope,expiry,side,rule_version,row_count) VALUES (:id,now(),:binding,'monthly','NOV26','CALL',:rule,1)"
                ),
                dict(id=aggregate_id, binding=binding.id, rule=aggregate_id),
            )
            with pytest.raises(IntegrityError) as error:
                with session.begin_nested():
                    session.execute(
                        text(
                            "INSERT INTO cme_total_check (id,created_at,binding_id,evidence_id,aggregate_id,resolution_id,scope,expiry,side,total_role,field_code,expected,actual,diff,tolerance,status) VALUES (:id,now(),:binding,:evidence,:aggregate,:resolution,'monthly','NOV26','CALL','monthly',:field,:expected,:actual,:diff,0,'pass')"
                        ),
                        dict(
                            id=str(uuid4()),
                            binding=binding.id,
                            evidence=evidence.id,
                            aggregate=aggregate_id,
                            resolution=resolution,
                            field=field,
                            expected=expected,
                            actual=actual,
                            diff=diff,
                        ),
                    )
            if diff is None:
                assert error.value.orig.pgcode == "23514"
                assert error.value.orig.diag.constraint_name == "ck_cme_check_arithmetic"
            else:
                assert error.value.orig.pgcode == "23503"


def test_receipt_proxy_change_preserves_source_generation(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, batch, fact, header, totals, coverage = seed(session)
        fingerprint = selection_fingerprint([fact])
        original_fact_id, original_batch_id = fact.id, fact.batch_id
        fact.id = original_fact_id + 1000
        fact.batch_id = original_batch_id + 1000
        assert selection_fingerprint([fact]) == fingerprint
        fact.id = original_fact_id
        fact.batch_id = original_batch_id
        advance_source_guard(
            session,
            product_code="OG",
            trade_date=TRADE,
            expected_generation=0,
            expected_fingerprint=None,
            selected_report_date=REPORT,
            selected_receipt_id=batch.id,
            selected_fingerprint=fingerprint,
            status="pending",
        )
        another = LoadBatch(
            dataset="cme-options",
            source_cursor=batch.source_cursor,
            transform_version="fixture.v1",
            status="loaded",
            quality_status="FINAL",
            audit_task_run_id="test",
            audit_task_step_id="test",
            processed=1,
        )
        session.add(another)
        session.flush()
        guard = advance_source_guard(
            session,
            product_code="OG",
            trade_date=TRADE,
            expected_generation=1,
            expected_fingerprint=fingerprint,
            selected_report_date=REPORT,
            selected_receipt_id=another.id,
            selected_fingerprint=fingerprint,
            status="pending",
            reason="new receipt audit",
        )
        assert guard.source_generation == 1 and guard.selected_receipt_id == another.id
        guard = advance_source_guard(
            session,
            product_code="OG",
            trade_date=TRADE,
            expected_generation=1,
            expected_fingerprint=fingerprint,
            selected_report_date=REPORT,
            selected_receipt_id=another.id,
            selected_fingerprint=fingerprint,
            status="blocked",
            reason="bad new receipt",
        )
        assert guard.source_generation == 2


def test_same_occurrence_conflict_and_nonmonthly_rule_rejected(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, batch, fact, header, totals, coverage = seed(session)
        with pytest.raises(EvidenceConflict, match="duplicate source occurrence"):
            persist_parse_evidence(
                session, header=header, totals=totals + [dict(totals[0], observed_value=99)], coverage=coverage
            )
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        binding = bind(session, batch, fact, evidence)
        with pytest.raises(ValueError, match="monthly"):
            reconcile_binding(session, binding_id=binding.id, total_role="other")
        assert len(reconcile_binding(session, binding_id=binding.id)) == 5


def test_metadata_is_separate_and_migration_matches_models(pg):
    from database.models.cme_evidence import CmeEvidenceBase

    engine, _ = pg
    assert all(table.metadata is CmeEvidenceBase.metadata for table in CME_EVIDENCE_TABLES)
    assert not ({t.name for t in CME_EVIDENCE_TABLES} & set(WarehouseBase.metadata.tables))
    inspector = inspect(engine)
    for table in CME_EVIDENCE_TABLES:
        columns = {c["name"]: c for c in inspector.get_columns(table.name)}
        assert set(columns) == set(table.c.keys())
        for column in table.c:
            assert columns[column.name]["nullable"] == column.nullable
    assert inspector.get_pk_constraint("cme_source_selection_guard")["constrained_columns"] == [
        "product_code",
        "trade_date",
    ]


@pytest.mark.parametrize("location", [(65, "DETAIL-1"), (64, "")])
def test_invalid_binding_location_cannot_leave_matched_header_after_caught_error(pg, location):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        _, batch, fact, header, totals, coverage = seed(session)
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        advance_source_guard(
            session,
            product_code="OG",
            trade_date=TRADE,
            expected_generation=0,
            expected_fingerprint=None,
            selected_report_date=REPORT,
            selected_receipt_id=batch.id,
            selected_fingerprint=selection_fingerprint([fact]),
            status="pending",
        )
        with pytest.raises(EvidenceConflict, match="source page|row locator"):
            bind_selected_evidence(
                session,
                evidence_id=evidence.id,
                selected_receipt_id=batch.id,
                expected_generation=1,
                fact_locations={fact.id: location},
                input_known_at=NOW,
            )
        assert session.scalar(select(func.count()).select_from(CmeSelectedEvidenceBinding)) == 0
    # The caller caught the Python validation error and committed its transaction.
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CmeSelectedEvidenceBinding)) == 0
