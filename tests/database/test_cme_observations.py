from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from alembic import command
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from apps.data_layer.cme_evidence_ingestion import refresh_cme_source_scopes
from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.cme import CmeParseRun, CmeRawFile
from database.models.cme_observations import CmeObservationVersion
from database.queries.cme_evidence import persist_parse_evidence
from database.queries.cme_observations import (
    CmeObservationReadError,
    list_cme_observation_dates,
    read_cme_observation,
)
from tests.database.test_cme_evidence_foundation import TRADE, seed
from tests.database.test_cme_evidence_foundation import pg as pg_fixture
from tests.helpers.cme_observations import _seed_rows
from tests.helpers.warehouse import create_collection_schema

pg = pg_fixture


def _project(session):
    raw, _, _, header, totals, coverage = seed(session)
    evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
    session.add(CmeParseRun(
        raw_file_id=raw.id,
        status="FINAL",
        detail_rows_count=1,
        notes_json='{"parse_evidence_edition":"' + evidence.edition_fingerprint + '"}',
        created_at=datetime.now(UTC),
    ))
    session.flush()
    return refresh_cme_source_scopes(session, {("OG", TRADE)})[0]


def test_reader_uses_only_guard_and_projection_selects_and_does_not_flush_dirty_state():
    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    with Session(engine) as writer, writer.begin():
        _project(writer)
    statements = []
    def capture(conn, cursor, statement, params, context, many):
        statements.append(statement.lower())
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with Session(engine, autoflush=True) as reader:
            reader.add(CmeObservationVersion(id="incomplete-dirty-object"))
            snapshot = read_cme_observation(reader)
            dates = list_cme_observation_dates(reader)
            assert snapshot.trade_date == TRADE
            assert snapshot.report_date != snapshot.trade_date
            assert snapshot.observed_open_interest[0].open_interest == 10
            assert dates == [TRADE.isoformat()]
            reader.rollback()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        engine.dispose()
    sql = "\n".join(statements)
    assert "insert into" not in sql and "update " not in sql and "delete from" not in sql
    assert "dwh_fact_cme_option" not in sql and "cme_option_rows" not in sql


def test_legacy_coherent_raw_observation_remains_visible_without_total_evidence():
    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    with Session(engine) as session:
        _seed_rows(session)
        snapshot = read_cme_observation(session)
        stored = session.scalar(select(CmeObservationVersion).where(
            CmeObservationVersion.snapshot_id == snapshot.snapshot_id
        ))
        assert stored is not None
        assert snapshot.row_count == 5
        assert snapshot.guard_status == "blocked"
        assert snapshot.reason == "CME_PARSE_EVIDENCE_MISSING"
        assert stored.projection_status == "available"
        assert stored.evidence_id is None
        assert stored.binding_id is None
        assert snapshot.observed_open_interest[0].open_interest is not None
    engine.dispose()


def test_broken_current_parse_of_same_raw_blocks_the_prior_observation():
    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    with Session(engine) as session:
        _seed_rows(session)
        raw = session.scalar(select(CmeRawFile).where(CmeRawFile.report_date == "2026-07-15"))
        parse = session.scalar(select(CmeParseRun).where(CmeParseRun.raw_file_id == raw.id))
        parse.status = "BROKEN"
        session.flush()

        summary = refresh_cme_source_scopes(session, {("OG", date(2026, 7, 15))})[0]
        blocked = session.get(CmeObservationVersion, summary["observation_version_id"])
        assert blocked.projection_status == "unavailable"
        assert blocked.reason == "CME_PHASE_UNKNOWN"
        with pytest.raises(CmeObservationReadError, match="source_not_ready"):
            read_cme_observation(session, trade_date="2026-07-15")
    engine.dispose()


def test_missing_projection_and_schema_fail_closed():
    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    with Session(engine) as session, session.begin():
        raw, _, _, header, totals, coverage = seed(session)
        evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        session.add(CmeParseRun(raw_file_id=raw.id, status="FINAL",
            notes_json='{"parse_evidence_edition":"' + evidence.edition_fingerprint + '"}'))
        from database.queries.cme_evidence import synchronize_source_guard
        guard = synchronize_source_guard(session, product_code="OG", trade_date=TRADE, facts=[],
            receipt=None, evidence=None, qualification_status="blocked", reason="fixture_missing")
        assert guard.source_generation == 1
    with Session(engine) as session:
        with pytest.raises(CmeObservationReadError, match="projection_not_ready"):
            read_cme_observation(session)
    engine.dispose()
    blank = create_engine("sqlite://")
    with Session(blank) as session:
        with pytest.raises(CmeObservationReadError, match="schema_not_ready"):
            read_cme_observation(session)
    blank.dispose()


def test_sqlite_migration_preserves_0022_rows_and_refuses_populated_downgrade(tmp_path):
    path = tmp_path / "observation.sqlite"
    config = build_alembic_config(f"sqlite:///{path}")
    command.upgrade(config, "20261026_0022")
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO cme_raw_files "
            "(id,source,section,raw_path,sha256,report_date,bytes,retrieved_at) VALUES "
            "('preserved','cme','options','fixture.pdf',:sha,'2026-10-30',1,'2026-10-31 00:00:00')"
        ), {"sha": "f" * 64})
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        assert connection.scalar(text("SELECT sha256 FROM cme_raw_files WHERE id='preserved'")) == "f" * 64
    assert {
        "cme_observation_version", "cme_observation_open_interest",
        "cme_observation_document",
    } <= set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO cme_observation_version "
            "(id,schema_version,snapshot_id,product_code,trade_date,source_generation,source_fingerprint,"
            "projection_status,guard_status,reason,persisted_at,row_count,group_count,content_hash) VALUES "
            "('blocked','cme_options_observation.v1','blocked','OG','2026-10-30',1,:hash,"
            "'unavailable','blocked','fixture','2026-10-31 00:00:00',0,0,:hash)"
        ), {"hash": "a" * 64})
    with engine.begin() as connection:
        with pytest.raises(IntegrityError, match="immutable CME observation"):
            connection.execute(text(
                "UPDATE cme_observation_version SET row_count=1 WHERE id='blocked'"
            ))
    with pytest.raises(RuntimeError, match="populated CME observation"):
        command.downgrade(config, "20261026_0022")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT id FROM cme_observation_version")) == "blocked"
    engine.dispose()


def test_postgres_observation_versions_are_database_immutable(pg):
    engine, _ = pg
    with Session(engine) as session, session.begin():
        summary = _project(session)
        identity = summary["observation_version_id"]
    for statement in (
        "UPDATE cme_observation_version SET row_count=99 WHERE id=:identity",
        "DELETE FROM cme_observation_version WHERE id=:identity",
        "UPDATE cme_observation_open_interest SET open_interest=99 WHERE version_id=:identity",
    ):
        with engine.begin() as connection:
            with pytest.raises(IntegrityError) as error:
                connection.execute(text(statement), {"identity": identity})
            assert error.value.orig.pgcode == "23514"
