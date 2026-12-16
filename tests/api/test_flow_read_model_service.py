from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from apps.api.routes import market_monitor_routes
from apps.api.services import flow_read_model_service
from apps.api.services.flow_read_model_service import FlowReadError, get_flow_history_view, get_latest_flow_view
from database.models.flow_results import ensure_flow_result_tables
from database.models.warehouse import DateDimension, LoadBatch, MacroFact, MetricDimension, SourceDimension, WarehouseBase
from database.models.macro_results import MacroResult, MacroResultBase
from database.models.macro_serving import MacroPublication, MacroServingBase
from database.queries.flow_results import record_flow_attempt
from database.queries.flow_results import save_flow_result


@pytest.fixture
def store(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'flow-reader.sqlite'}")

    @event.listens_for(engine, "connect")
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    _create_schema(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def _create_schema(engine):
    # PostgreSQL requires referenced warehouse tables to exist before macro
    # input foreign keys are installed (SQLite permits the opposite order).
    WarehouseBase.metadata.create_all(engine)
    MacroResultBase.metadata.create_all(engine)
    MacroServingBase.metadata.create_all(engine)
    ensure_flow_result_tables(engine)


@pytest.fixture
def postgres_reader_store():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit ANALYSIS_MEMORY_POSTGRES_URL required for PG isolation")
    url = make_url(supplied)
    if url.get_backend_name() != "postgresql" or url.port != 55449:
        pytest.skip("flow reader isolation requires dedicated PostgreSQL port 55449")
    schema = f"flow_reader_{uuid4().hex}"
    admin = create_engine(url)
    engine = None
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
        engine = create_engine(target)
        _create_schema(engine)
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        with admin.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.dispose()


def _seed_ready(engine):
    output = {
        "status": "available", "source_key": "official_spdr_gld", "source_kind": "official_etf_holdings",
        "fund_name": "SPDR Gold Shares", "ticker": "GLD", "fund_scope": "single_fund", "region": "north_america",
        "date_alignment": "same_date", "as_of": "2026-10-31", "shares_outstanding": 0,
        "single_fund_holdings_change_kind": "trust_holdings_change", "provider_role": "official_primary",
        "verification_status": "official_primary", "source_tier": "official",
    }
    with Session(engine) as session:
        session.add(MacroResult(
            result_id="macro-1", asset="XAUUSD", trade_date=datetime(2026, 10, 31).date(),
            analysis_cutoff=datetime(2026, 10, 31, 12, tzinfo=UTC), schema_version="macro.v1",
            rule_version="rule.v1", input_set_hash="a" * 64, identity_hash="b" * 64,
            content_hash="c" * 64, status="ready", quality_status="pass", quality_reason=None,
            input_identity_status="proven", publishable=False, input_known_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
            computed_at=datetime(2026, 10, 31, 12, tzinfo=UTC), persisted_at=datetime(2026, 10, 31, 12, tzinfo=UTC),
        ))
        session.add(MacroPublication(
            channel="market", asset="XAUUSD", trade_date=datetime(2026, 10, 31).date(), run_id="run-1",
            requested_at=datetime(2026, 10, 31, 12, tzinfo=UTC), analysis_cutoff=datetime(2026, 10, 31, 12, tzinfo=UTC),
            status="ready", result_id="macro-1", feature_snapshot_id="feature-1",
        ))
        session.flush()
        source = SourceDimension(source_key="synthetic_fixture", source_type="fixture", name="fixture")
        session.add(source)
        session.flush()
        metric = MetricDimension(source_id=source.id, symbol="FIXTURE", unit="unit", frequency="daily")
        day = DateDimension(date_key=20261030, date=datetime(2026, 10, 30).date(), year=2026, month=10, day=30, weekday=4)
        batch = LoadBatch(dataset="macro", source_cursor="flow-api-test", status="loaded", audit_task_run_id="fixture", audit_task_step_id="fixture", transform_version="fixture.v1")
        session.add_all([metric, day, batch])
        session.flush()
        session.add(MacroFact(
            id=101, batch_id=batch.id, metric_id=metric.id, date_key=day.date_key,
            version_sha256="a" * 64, source_record_id="fact-101", raw_path="raw/fixture",
            value=1, unit="unit", retrieved_at=datetime(2026, 10, 31, 10, tzinfo=UTC), quality_status="pass",
        ))
        session.flush()
        saved = save_flow_result(
            session, flow_kind="official_etf", output=output,
            input_bindings=[{"input_key": "etf", "input_kind": "dwd_fact", "source_record_id": "fact-101", "macro_fact_id": 101, "version_sha256": "a" * 64, "source_ref": {"source": "synthetic_fixture"}}],
            parent_macro_result_id="macro-1", computed_at="2026-10-31T12:00:00Z",
        )
        session.flush()
        record_flow_attempt(
            session, flow_kind="official_etf", semantic_key="official_spdr_gld", parent_macro_result_id="macro-1",
            publication_channel="market", execution_run_id="run-1", result_id=saved["result_id"],
            status="ready", attempted_at="2026-10-31T12:01:00Z",
        )
        session.commit()
        return saved["result_id"]


def test_flow_read_model_is_db_only_and_requires_exact_parent_identity(store):
    result_id = _seed_ready(store)
    with Session(store) as session:
        view = get_latest_flow_view(
            session, flow_kind="official_etf", macro_result_id="macro-1", as_of="2026-11-01T00:00:00Z",
        )
        assert view["result_id"] == result_id
        assert view["official_etf"]["shares_outstanding"] == 0.0
        missing = get_latest_flow_view(
            session, flow_kind="official_etf", macro_result_id="macro-other", as_of="2026-11-01T00:00:00Z",
        )
        assert missing["status"] == "unavailable"
        assert missing["reason"] == "macro_result_not_active"
        session.add(MacroResult(
            result_id="macro-2", asset="XAUUSD", trade_date=datetime(2026, 10, 31).date(),
            analysis_cutoff=datetime(2026, 10, 31, 13, tzinfo=UTC), schema_version="macro.v1",
            rule_version="rule.v1", input_set_hash="d" * 64, identity_hash="e" * 64,
            content_hash="f" * 64, status="partial", quality_status="unknown", quality_reason="flow_failed",
            input_identity_status="proven", publishable=False, input_known_at=datetime(2026, 10, 31, 13, tzinfo=UTC),
            computed_at=datetime(2026, 10, 31, 13, tzinfo=UTC), persisted_at=datetime(2026, 10, 31, 13, tzinfo=UTC),
        ))
        session.add(MacroPublication(
            channel="market", asset="XAUUSD", trade_date=datetime(2026, 10, 31).date(), run_id="run-2",
            requested_at=datetime(2026, 10, 31, 13, tzinfo=UTC), analysis_cutoff=datetime(2026, 10, 31, 13, tzinfo=UTC),
            status="failed", result_id="macro-2", reason="flow_failed",
        ))
        session.commit()
        blocked = get_latest_flow_view(
            session, flow_kind="official_etf", macro_result_id="macro-1", as_of="2026-11-01T00:00:00Z",
        )
        assert blocked["reason"] == "macro_publication_not_ready"


def _pending_failure():
    return MacroPublication(
        channel="market", asset="XAUUSD", trade_date=datetime(2026, 10, 31).date(),
        run_id="uncommitted-run", requested_at=datetime(2026, 10, 31, 13, tzinfo=UTC),
        analysis_cutoff=datetime(2026, 10, 31, 13, tzinfo=UTC),
        status="failed", reason="synthetic pending failure",
    )


@pytest.mark.parametrize("reader", ["latest", "history"])
def test_get_does_not_flush_or_finish_caller_transaction(store, reader):
    result_id = _seed_ready(store)
    with Session(store) as caller:
        pending = _pending_failure()
        caller.add(pending)
        transaction = caller.get_transaction()
        flushes = []
        event.listen(caller, "before_flush", lambda *_: flushes.append(True))
        if reader == "latest":
            view = get_latest_flow_view(caller, flow_kind="official_etf", macro_result_id="macro-1")
            assert view["result_id"] == result_id
            summary = market_monitor_routes.api_market_funds_summary(db=caller)
            assert summary["etf"]["funds"][0]["shares_outstanding"] == 0
        else:
            view = get_flow_history_view(caller, flow_kind="official_etf", limit=30)
            assert [item["result_id"] for item in view["items"]] == [result_id]
        assert flushes == []
        assert pending in caller.new
        assert caller.get_transaction() is transaction
        assert transaction.is_active
        caller.commit()
        assert get_latest_flow_view(caller, flow_kind="official_etf")["reason"] == "macro_publication_not_ready"


@pytest.mark.parametrize("store_name", ["store", "postgres_reader_store"])
def test_connection_bound_flushed_publication_is_invisible_until_commit(request, store_name):
    engine = request.getfixturevalue(store_name)
    result_id = _seed_ready(engine)
    with Session(engine) as observer:
        output = get_latest_flow_view(observer, flow_kind="official_etf")["official_etf"]
    with engine.connect() as connection:
        outer = connection.begin()
        with Session(bind=connection, expire_on_commit=False) as caller:
            pending = _pending_failure()
            caller.add(pending)
            caller.flush()
            uncommitted = save_flow_result(
                caller, flow_kind="official_etf", output=output, rule_version="flow_rules.uncommitted",
                input_bindings=[{"input_key": "etf", "input_kind": "dwd_fact", "macro_fact_id": 101,
                                 "source_record_id": "fact-101", "version_sha256": "a" * 64,
                                 "source_ref": {"source": "synthetic_fixture"}}],
                parent_macro_result_id="macro-1", computed_at="2026-10-31T13:01:00Z",
            )
            caller.flush()
            transaction = caller.get_transaction()
            # Both GET paths must use another connection even though get_bind()
            # returns a Connection already participating in an outer transaction.
            assert get_latest_flow_view(caller, flow_kind="official_etf")["result_id"] == result_id
            history = get_flow_history_view(caller, flow_kind="official_etf")
            assert [item["result_id"] for item in history["items"]] == [result_id]
            assert caller.get_transaction() is transaction
            assert transaction.is_active and outer.is_active
            assert caller.scalar(select(MacroPublication).where(MacroPublication.id == pending.id)) is pending
            caller.commit()
            assert outer.is_active  # Session.commit does not own the outer transaction.
            outer.commit()
    with Session(engine) as observer:
        assert get_latest_flow_view(observer, flow_kind="official_etf")["reason"] == "macro_publication_not_ready"
        # Cutoff still selects the earlier ready publication.
        assert get_latest_flow_view(
            observer, flow_kind="official_etf", as_of="2026-10-31T12:30:00Z",
        )["result_id"] == result_id
        history = get_flow_history_view(observer, flow_kind="official_etf")
        assert [item["result_id"] for item in history["items"]] == [uncommitted["result_id"], result_id]


@pytest.mark.parametrize("store_name", ["store", "postgres_reader_store"])
def test_sql_read_failure_does_not_poison_connection_bound_caller(request, store_name):
    engine = request.getfixturevalue(store_name)
    _seed_ready(engine)
    # Fail an actual SELECT after resolving a committed publication.  PostgreSQL
    # aborts this reader transaction; SQLite alone cannot prove that protection.
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE flow_result_attempt"))
    with engine.connect() as connection:
        outer = connection.begin()
        with Session(bind=connection) as caller:
            caller.add(SourceDimension(source_key="before-get", source_type="fixture", name="before"))
            caller.flush()
            transaction = caller.get_transaction()
            with pytest.raises(FlowReadError) as error:
                get_latest_flow_view(caller, flow_kind="official_etf")
            assert error.value.status_code == 503
            assert error.value.reason == "database_unavailable"
            summary = market_monitor_routes.api_market_funds_summary(db=caller)
            gld = summary["etf"]["funds"][0]
            assert gld["status"] == "unavailable" and gld["shares_outstanding"] is None
            assert gld["reason"] == "database_unavailable"
            assert "official_etf: database_unavailable" in summary["warnings"]
            assert caller.get_transaction() is transaction
            assert transaction.is_active and outer.is_active
            # No caller rollback between the failed GET and these writes.
            caller.add(SourceDimension(source_key="after-get", source_type="fixture", name="after"))
            caller.flush()
            caller.commit()
            outer.commit()
    with Session(engine) as observer:
        assert set(observer.scalars(select(SourceDimension.source_key))) >= {"before-get", "after-get"}


def test_reader_without_caller_closes_its_owned_session(store, monkeypatch):
    result_id = _seed_ready(store)
    owned = Session(store, autoflush=False)
    monkeypatch.setattr(flow_read_model_service, "_try_db_session", lambda: owned)
    assert get_latest_flow_view(flow_kind="official_etf")["result_id"] == result_id
    assert not owned.in_transaction()
    with store.begin() as connection:
        connection.execute(text("DROP TABLE flow_result_attempt"))
    with pytest.raises(FlowReadError, match="database_unavailable"):
        get_latest_flow_view(flow_kind="official_etf")
    assert not owned.in_transaction()


def test_market_funds_summary_reads_ready_etf_and_keeps_absent_cot_unavailable(store):
    from apps.api.services.market_funds_structure_service import get_market_funds_summary

    _seed_ready(store)
    with Session(store) as db:
        summary = get_market_funds_summary(db)
    assert summary["status"] == "partial"
    gld = summary["etf"]["funds"][0]
    assert gld["observation_date"] == "2026-10-31" and gld["shares_outstanding"] == 0
    assert gld["holdings_tonnes"] is None and gld["verification_status"] == "official_primary"
    assert summary["cot"]["status"] == "unavailable"
    assert summary["etf"]["history"][0]["observation_date"] == gld["observation_date"]
