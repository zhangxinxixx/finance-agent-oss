"""Isolated macro document/publication contracts."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config
from database.models.macro_serving import MacroPublication
from database.queries.macro_results import persist_macro_result
from database.queries.macro_serving import (
    MacroPublicationConflict,
    MacroServingError,
    persist_macro_document,
    persist_macro_publication,
    read_macro_document,
    read_macro_publication,
)
from tests.database.test_macro_results import _fixture, _header


NOW = datetime(2026, 10, 31, 12, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 'macro-serving.sqlite'}"
    command.upgrade(build_alembic_config(url), "head")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    yield engine
    engine.dispose()


@pytest.fixture
def postgres_store():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL required")
    url = make_url(supplied)
    assert url.get_backend_name() == "postgresql"
    schema = f"macro_serving_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    engine = create_engine(target)
    try:
        command.upgrade(build_alembic_config(target.render_as_string(hide_password=False)), "head")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


def _seed_result(session: Session):
    indicators, inflation, growth, conclusion, inputs, _facts = _fixture(session)
    compatibility = {
        "employment": {"status": "unavailable", "value": None},
        "official_etf": {"status": "not_collected"},
        "cot_reports": {
            "futures_only": {"status": "partial", "net": 0},
            "combined": {"status": "unavailable", "net": None},
        },
    }
    result = persist_macro_result(
        session,
        header=_header(),
        indicators=indicators,
        inflation=inflation,
        growth=growth,
        conclusion=conclusion,
        inputs=inputs,
        aliases=[
            {"kind": "run", "value": "run-001"},
            {"kind": "feature", "value": "feature-001"},
            {"kind": "research", "value": "research-001"},
            {"kind": "research", "value": "report-001"},
        ],
        compatibility=compatibility,
    )
    legacy_snapshot = {
        "as_of": "2026-10-31",
        "indicators": indicators,
        "unavailable_symbols": [],
        "source_refs": {key: {"source": "fred"} for key in indicators},
        "inflation": inflation,
        "growth": growth,
        "collector_health": growth.get("collector_health", {}),
        **compatibility,
        "result_id": result.result_id,
    }
    session.info[f"legacy_snapshot:{result.result_id}"] = legacy_snapshot
    session.info[f"legacy_conclusion:{result.result_id}"] = {**conclusion, "result_id": result.result_id}
    return result


def _json_snapshot(session: Session, result_id: str) -> dict:
    return deepcopy(session.info[f"legacy_snapshot:{result_id}"])


def _persist_snapshot(session: Session, result_id: str, *, kind="snapshot"):
    return persist_macro_document(
        session,
        result_id=result_id,
        document_kind=kind,
        body=_json_snapshot(session, result_id),
        content_type="application/json",
        template_version="macro-serving.v1",
        generated_at=NOW,
    )


def _persist_conclusion(session: Session, result_id: str):
    return persist_macro_document(
        session,
        result_id=result_id,
        document_kind="conclusion",
        body=deepcopy(session.info[f"legacy_conclusion:{result_id}"]),
        content_type="application/json",
        template_version="macro-serving.v1",
        generated_at=NOW,
    )


def test_document_json_is_typed_and_immutable(store):
    with Session(store) as session:
        result = _seed_result(session)
        document = _persist_snapshot(session, result.result_id)
        assert document.body["result_id"] == result.result_id
        assert document.body["employment"] == {"status": "unavailable", "value": None}
        conclusion = _persist_conclusion(session, result.result_id)
        assert conclusion.body["result_id"] == result.result_id
        assert document.content_sha256 == sha256(document.body_text.encode()).hexdigest()
        replay = _persist_snapshot(session, result.result_id)
        assert replay.id == document.id
        assert replay.generated_at == NOW
        shared_health = _json_snapshot(session, result.result_id)
        shared_health["growth"]["collector_health"]["gdp_now"].pop("previous_value")
        scoped = persist_macro_document(session, result_id=result.result_id, document_kind="snapshot",
            body=shared_health, content_type="application/json", template_version="macro-serving.metric-priors",
            generated_at=NOW)
        assert scoped.body["growth"]["metrics"]["GDP_NOW"]["previous_value"] == document.body["growth"]["metrics"]["GDP_NOW"]["previous_value"]
        with pytest.raises(MacroServingError, match="numeric value differs"):
            wrong_metric = deepcopy(shared_health)
            wrong_metric["growth"]["metrics"]["GDP_NOW"]["previous_value"] = 999
            persist_macro_document(session, result_id=result.result_id, document_kind="snapshot",
                body=wrong_metric, content_type="application/json", template_version="macro-serving.bad-prior",
                generated_at=NOW)
        with pytest.raises(MacroServingError, match="numeric value differs"):
            wrong_health = _json_snapshot(session, result.result_id)
            wrong_health["growth"]["collector_health"]["gdp_now"]["previous_value"] = 999
            persist_macro_document(session, result_id=result.result_id, document_kind="snapshot",
                body=wrong_health, content_type="application/json", template_version="macro-serving.bad-health-prior",
                generated_at=NOW)
        with pytest.raises(MacroServingError, match="numeric value differs"):
            bad = _json_snapshot(session, result.result_id)
            bad["indicators"]["DXY"]["value"] = 999
            persist_macro_document(
                session,
                result_id=result.result_id,
                document_kind="snapshot",
                body=bad,
                content_type="application/json",
                template_version="macro-serving.v2",
                generated_at=NOW,
            )
        with pytest.raises(MacroServingError, match="typed field omitted"):
            bad = _json_snapshot(session, result.result_id)
            del bad["growth"]["metrics"]["GDP_NOW"]["value"]
            persist_macro_document(
                session,
                result_id=result.result_id,
                document_kind="snapshot",
                body=bad,
                content_type="application/json",
                template_version="macro-serving.v3",
                generated_at=NOW,
            )
        with pytest.raises(MacroServingError, match="identity"):
            body = _json_snapshot(session, result.result_id)
            body["result_id"] = "other-result"
            persist_macro_document(
                session,
                result_id=result.result_id,
                document_kind="snapshot",
                body=body,
                content_type="application/json",
                template_version="macro-serving.v2",
                generated_at=NOW,
            )
        session.commit()
    with pytest.raises(IntegrityError, match="macro serving documents are immutable"):
        with store.begin() as connection:
            connection.execute(text("DELETE FROM macro_serving_document"))


def test_document_reader_can_pin_a_template_version(store):
    with Session(store) as session:
        result = _seed_result(session)
        _persist_snapshot(session, result.result_id)
        first = persist_macro_document(
            session,
            result_id=result.result_id,
            document_kind="full_report",
            body="# first",
            content_type="text/markdown",
            template_version="legacy_macro_report.v1:run-old",
            generated_at=NOW,
        )
        second = persist_macro_document(
            session,
            result_id=result.result_id,
            document_kind="full_report",
            body="# second",
            content_type="text/markdown",
            template_version="legacy_macro_report.v1:run-new",
            generated_at=NOW + timedelta(seconds=1),
        )
        assert read_macro_document(
            session,
            result_id=result.result_id,
            document_kind="full_report",
            template_version=first.template_version,
        ).body == "# first"
        assert read_macro_document(
            session,
            result_id=result.result_id,
            document_kind="full_report",
            template_version="legacy_macro_report.v1:missing",
        ) is None
        assert read_macro_document(
            session,
            result_id=result.result_id,
            document_kind="full_report",
        ).id == second.id


def test_markdown_documents_and_publication_status_do_not_fallback(store):
    with Session(store) as session:
        result = _seed_result(session)
        _persist_snapshot(session, result.result_id)
        report = persist_macro_document(
            session,
            result_id=result.result_id,
            document_kind="full_report",
            body="# Macro report\n\nUnavailable branches remain visible.",
            content_type="text/markdown; charset=utf-8",
            template_version="macro-serving.v1",
            generated_at=NOW,
        )
        assert report.body.startswith("# Macro")
        ready = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="ready",
            result_id=result.result_id,
            feature_snapshot_id="feature-001",
        )
        failed = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-002",
            requested_at=NOW + timedelta(seconds=1),
            analysis_cutoff=NOW + timedelta(seconds=1),
            status="failed",
            reason="producer_failed",
        )
        latest = read_macro_publication(session, channel="market", asset="XAUUSD")
        assert latest is failed
        assert latest.status == "failed"
        assert latest.result_id is None
        # The older ready event remains auditable and is returned only by its
        # exact run identity.
        assert read_macro_publication(session, channel="market", asset="XAUUSD", run_id="run-001") is ready
        with pytest.raises(MacroPublicationConflict, match="result_missing"):
            persist_macro_publication(
                session,
                channel="market",
                asset="XAUUSD",
                trade_date=date(2026, 10, 31),
                run_id="run-003",
                requested_at=NOW + timedelta(seconds=2),
                analysis_cutoff=NOW + timedelta(seconds=2),
                status="ready",
            )


def test_publication_event_sequence_orders_same_request_and_late_completion(store):
    with Session(store) as session:
        result = _seed_result(session)
        _persist_snapshot(session, result.result_id)
        pending = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="pending",
        )
        ready = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="ready",
            result_id=result.result_id,
            feature_snapshot_id="feature-001",
        )
        failed = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="failed",
            reason="late_failure",
        )
        assert pending.event_seq < ready.event_seq < failed.event_seq
        assert read_macro_publication(session, channel="market", asset="XAUUSD") is failed

        newer_request = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-newer",
            requested_at=NOW + timedelta(seconds=1),
            analysis_cutoff=NOW + timedelta(seconds=1),
            status="failed",
            reason="newer_request_failed",
        )
        late_older = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-older",
            requested_at=NOW - timedelta(seconds=1),
            analysis_cutoff=NOW - timedelta(seconds=1),
            status="failed",
            reason="older_request_completed_late",
        )
        assert late_older.event_seq > newer_request.event_seq
        assert read_macro_publication(session, channel="market", asset="XAUUSD") is newer_request
        historical_backfill = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 30),
            run_id="run-historical-backfill",
            requested_at=NOW + timedelta(hours=1),
            analysis_cutoff=NOW + timedelta(hours=1),
            status="failed",
            reason="historical_backfill",
        )
        assert read_macro_publication(session, channel="market", asset="XAUUSD") is newer_request
        assert read_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 30),
        ) is historical_backfill


def test_latest_bad_ready_publication_is_rejected_without_fallback(store):
    with Session(store) as session:
        result = _seed_result(session)
        _persist_snapshot(session, result.result_id)
        persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="ready",
            result_id=result.result_id,
            feature_snapshot_id="feature-001",
        )
        bad = MacroPublication(
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW + timedelta(seconds=1),
            analysis_cutoff=NOW + timedelta(seconds=1),
            status="ready",
            result_id=result.result_id,
            feature_snapshot_id="feature-001",
        )
        session.add(bad)
        session.flush()
        with pytest.raises(MacroPublicationConflict, match="analysis_cutoff"):
            read_macro_publication(session, channel="market", asset="XAUUSD")
        session.rollback()


def test_research_parent_is_exact_and_append_only(store):
    with Session(store) as session:
        result = _seed_result(session)
        _persist_snapshot(session, result.result_id)
        persist_macro_document(
            session,
            result_id=result.result_id,
            document_kind="snapshot_report",
            body="# Snapshot report",
            content_type="text/markdown",
            template_version="macro-serving.v1",
            generated_at=NOW,
        )
        event = persist_macro_publication(
            session,
            channel="research",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="ready",
            result_id=result.result_id,
            research_snapshot_id="research-001",
            research_report_id="report-001",
        )
        assert read_macro_publication(
            session,
            channel="research",
            asset="XAUUSD",
            research_snapshot_id="research-001",
        ) is event
        assert read_macro_publication(
            session,
            channel="research",
            asset="XAUUSD",
            research_snapshot_id="not-this-parent",
        ) is None
        session.commit()
    with pytest.raises(IntegrityError, match="macro publication events are append-only"):
        with store.begin() as connection:
            connection.execute(text("DELETE FROM macro_publication"))


def test_postgres_document_and_publication_contract(postgres_store):
    with Session(postgres_store) as session:
        result = _seed_result(session)
        document = _persist_snapshot(session, result.result_id)
        _persist_conclusion(session, result.result_id)
        ready = persist_macro_publication(
            session,
            channel="market",
            asset="XAUUSD",
            trade_date=date(2026, 10, 31),
            run_id="run-001",
            requested_at=NOW,
            analysis_cutoff=NOW,
            status="ready",
            result_id=result.result_id,
            feature_snapshot_id="feature-001",
        )
        assert document.body["growth"]["metrics"]["GDP_NOW"]["source_ref"]["previous_value"] == 2.0
        assert read_macro_publication(session, channel="market", asset="XAUUSD") is ready
        session.commit()
    with pytest.raises(IntegrityError, match="macro serving documents are immutable"):
        with postgres_store.begin() as connection:
            connection.execute(text("DELETE FROM macro_serving_document"))


def test_postgres_publication_event_sequence_orders_late_completion(postgres_store):
    with Session(postgres_store) as session:
        result = _seed_result(session)
        _persist_snapshot(session, result.result_id)
        pending = persist_macro_publication(
            session,
            channel="market", asset="XAUUSD", trade_date=date(2026, 10, 31),
            run_id="run-001", requested_at=NOW, analysis_cutoff=NOW, status="pending",
        )
        ready = persist_macro_publication(
            session,
            channel="market", asset="XAUUSD", trade_date=date(2026, 10, 31),
            run_id="run-001", requested_at=NOW, analysis_cutoff=NOW, status="ready",
            result_id=result.result_id, feature_snapshot_id="feature-001",
        )
        failed = persist_macro_publication(
            session,
            channel="market", asset="XAUUSD", trade_date=date(2026, 10, 31),
            run_id="run-001", requested_at=NOW, analysis_cutoff=NOW, status="failed",
            reason="late_failure",
        )
        assert pending.event_seq < ready.event_seq < failed.event_seq
        assert read_macro_publication(session, channel="market", asset="XAUUSD") is failed
        newer = persist_macro_publication(
            session,
            channel="market", asset="XAUUSD", trade_date=date(2026, 10, 31),
            run_id="run-newer", requested_at=NOW + timedelta(seconds=1),
            analysis_cutoff=NOW + timedelta(seconds=1), status="failed", reason="newer",
        )
        older_late = persist_macro_publication(
            session,
            channel="market", asset="XAUUSD", trade_date=date(2026, 10, 31),
            run_id="run-older", requested_at=NOW - timedelta(seconds=1),
            analysis_cutoff=NOW - timedelta(seconds=1), status="failed", reason="older_late",
        )
        assert older_late.event_seq > newer.event_seq
        assert read_macro_publication(session, channel="market", asset="XAUUSD") is newer
        historical = persist_macro_publication(
            session, channel="market", asset="XAUUSD", trade_date=date(2026, 10, 30),
            run_id="run-historical-backfill", requested_at=NOW + timedelta(hours=1),
            analysis_cutoff=NOW + timedelta(hours=1), status="failed", reason="historical_backfill",
        )
        assert read_macro_publication(session, channel="market", asset="XAUUSD") is newer
        assert read_macro_publication(
            session, channel="market", asset="XAUUSD", trade_date=date(2026, 10, 30),
        ) is historical
