"""Real persisted fixtures and HTTP; no runtime storage or producer calls."""
from copy import deepcopy
import asyncio
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.schemas.research_workbench import FACTOR_REGISTRY
from apps.api.services import research_workbench_service as service
from database.migrations.runtime import build_alembic_config
from database.models.analysis import AnalysisSnapshot
from database.models.engine import get_db
from database.models.task import TaskRun, TaskStatus, ensure_task_tables
from database.models.warehouse import MacroFact
from tests.api.test_macro_api import _seed_published_market, _seed_published_research


def _http_client(app):
    # Some restricted Linux runners suppress cross-thread selector wakeups.
    # A timer keeps TestClient's actual ASGI loop responsive without replacing
    # routing, validation, the dependency, threadpool, or response serialization.
    def loop_factory():
        loop = asyncio.new_event_loop()
        def tick():
            loop.call_later(0.01, tick)
        tick()
        return loop
    return TestClient(app, backend_options={"loop_factory": loop_factory})


@pytest.fixture
def store(tmp_path):
    url = f"sqlite:///{tmp_path / 'workbench.sqlite'}"
    command.upgrade(build_alembic_config(url), "head")
    engine = create_engine(url)
    ensure_task_tables(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(store):
    from apps.api.main import app
    def dependency():
        with Session(store) as session:
            yield session
    app.dependency_overrides[get_db] = dependency
    yield _http_client(app)
    app.dependency_overrides.pop(get_db, None)


def _factors(body):
    return {factor["id"]: factor for factor in body["factors"]}


def _frozen(store):
    identity = _seed_published_research(store)
    # The legacy helper stores a deliberately sparse inner payload. Add the
    # actual saved identity/time envelope through a fixture-only DB update.
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.snapshot_id == identity["research_snapshot_id"]))
        payload = deepcopy(row.payload)
        payload.update(snapshot_id=row.snapshot_id, run_id=row.run_id, asset=row.asset,
            trade_date=row.trade_date.isoformat(), snapshot_time="2026-10-31T12:00:00+00:00")
        _save_payload(row, payload)
        session.commit()
    return identity


def _save_payload(row, payload):
    row.payload = payload
    row.payload_sha256 = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _save_sections(store, sections):
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot))
        payload = deepcopy(row.payload)
        payload["research_workbench"] = {"sections": sections}
        _save_payload(row, payload)
        session.commit()


def test_actual_app_http_empty_registry(client):
    response = client.get("/api/research/workbench?mode=observation")
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "research_workbench.v1"
    assert body["status"] == "unavailable"
    assert [(f["id"], f["label"], f["group"]) for f in body["factors"]] == list(FACTOR_REGISTRY)
    assert len(body["factors"]) == 23
    assert body["identity"] is None
    assert body["execution_allowed"] is False
    assert all(f["impact_label"] == "unknown" and f["facts"] == [] for f in body["factors"])


@pytest.mark.parametrize("query", [
    "mode=bad", "mode=frozen_research", "mode=observation&run_id=x",
    "mode=observation&snapshot_id=x", "mode=frozen_research&snapshot_id=",
    "mode=frozen_research&snapshot_id=%20x", "mode=frozen_research&snapshot_id=x&run_id=%20",
])
def test_invalid_parameters_422(client, query):
    assert client.get(f"/api/research/workbench?{query}").status_code == 422


def test_observation_real_database_facts_preserve_source_and_unknown_impact(client, store):
    _seed_published_market(store)
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    body = response.json()
    factors = _factors(body)
    assert body["status"] == "partial" and body["identity"] is None
    assert body["focus_factor_ids"] == []
    dxy = factors["usd"]["facts"][0]
    assert dxy["value"] == 100
    assert dxy["source_id"] == "fred" and len(dxy["source_version"]) == 64
    assert dxy["observed_date"] == "2026-10-31"
    assert dxy["observed_at"] is None and dxy["quality_status"] == "pass"
    estimated = factors["real"]["facts"][0]
    assert estimated["key"] == "REAL_10Y" and "Estimated" in estimated["label"]
    assert factors["real"]["status"] == "partial"
    assert factors["central-bank"]["facts"] == [] and factors["premium"]["status"] == "unknown"
    assert all(f["impact_label"] == "unknown" and f["consumption_status"] == "unknown" for f in body["factors"])
    assert body["evidence_projection"] is None


def test_frozen_exact_identity_missing_optional_inputs_does_not_read_latest(client, store, monkeypatch):
    identity = _frozen(store)
    # Any accidental latest query in frozen mode fails the test immediately.
    monkeypatch.setattr(service, "read_macro_publication", lambda *_a, **_k: pytest.fail("frozen latest macro"))
    monkeypatch.setattr(service, "get_latest_flow_view", lambda *_a, **_k: pytest.fail("frozen latest flow"))
    monkeypatch.setattr(service, "read_technical_publication", lambda *_a, **_k: pytest.fail("frozen latest technical"))
    monkeypatch.setattr(service, "get_latest_calendar_read_model", lambda *_a, **_k: pytest.fail("frozen latest calendar"))
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"], "run_id": identity["run_id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["identity"]["snapshot_id"] == identity["research_snapshot_id"]
    assert body["identity"]["run_id"] == identity["run_id"]
    assert body["identity"]["research_identity"]["consumed_version"] is None
    assert _factors(body)["usd"]["consumption_status"] == "mirror"
    assert _factors(body)["gld"]["facts"] == []
    assert body["sections"]["causal_chain"] == []
    assert (body["sections"]["summary"], body["sections"]["focus_summaries"], body["sections"]["competing_explanations"]) == (None, [], [])
    assert "research_evidence_not_saved" in body["reason_codes"]


def test_same_day_different_run_assertion_is_409(client, store):
    first = _frozen(store)
    second_run = uuid4()
    with Session(store) as session:
        session.add(TaskRun(id=second_run, name="premarket", trade_date="2026-10-31", snapshot_id="other-same-day-snapshot"))
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": first["research_snapshot_id"], "run_id": str(second_run)})
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "snapshot_binding_mismatch"


@pytest.mark.parametrize("damage,expected", [
    ("hash", "snapshot_payload_hash_mismatch"), ("run", "snapshot_run_mismatch"),
    ("input", "snapshot_input_binding_mismatch"), ("module", "snapshot_module_mismatch"),
    ("time", "snapshot_time_mismatch"),
])
def test_corrupt_binding_is_409(client, store, damage, expected):
    identity = _frozen(store)
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot))
        if damage == "hash":
            row.payload_sha256 = "0" * 64
        elif damage == "run":
            session.get(TaskRun, UUID(identity["run_id"])).snapshot_id = "other"
        elif damage == "input":
            row.input_snapshot_ids = {"macro_result": "another-version"}
        elif damage == "module":
            row.macro = {"different": True}
        else:
            payload = deepcopy(row.payload)
            payload["snapshot_time"] = "2026-10-30T12:00:00Z"
            _save_payload(row, payload)
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["reason"] == expected


def test_snapshot_absent_is_200_unavailable(client):
    response = client.get("/api/research/workbench?mode=frozen_research&snapshot_id=missing")
    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    assert response.json()["reason_codes"] == ["snapshot_not_found"]


def test_schema_failure_is_503_without_sql_leak(tmp_path):
    from apps.api.main import app
    engine = create_engine(f"sqlite:///{tmp_path / 'no-schema.sqlite'}")
    def dependency():
        with Session(engine) as session:
            yield session
    app.dependency_overrides[get_db] = dependency
    try:
        response = _http_client(app).get("/api/research/workbench")
        assert response.status_code == 503
        assert response.json() == {"detail": {"reason": "database_unavailable"}}
    finally:
        app.dependency_overrides.pop(get_db)
        engine.dispose()


@pytest.mark.parametrize("connection_bound", [False, True])
def test_independent_reader_does_not_flush_see_or_rollback_caller(store, connection_bound):
    identity = _frozen(store)
    connection = store.connect() if connection_bound else None
    caller = Session(connection if connection is not None else store)
    try:
        caller.execute(text("BEGIN"))
        caller.execute(text("UPDATE analysis_snapshots SET payload_sha256='uncommitted'"))
        task = caller.get(TaskRun, UUID(identity["run_id"]))
        task.error = "pending must stay pending"
        def forbidden(*_a, **_k):
            pytest.fail("reader touched caller transaction")
        caller.flush = forbidden
        caller.commit = forbidden
        caller.rollback = forbidden
        result = service.get_research_workbench(caller, mode="frozen_research", snapshot_id=identity["research_snapshot_id"])
        assert next(f for f in result.factors if f.id == "usd").facts[0].value == 100
        assert task in caller.dirty
        assert caller.scalar(text("SELECT payload_sha256 FROM analysis_snapshots")) == "uncommitted"
        assert caller.in_transaction()
    finally:
        caller.close()
        if connection is not None:
            connection.close()


def test_static_pool_file_reader_keeps_distinct_connection(store):
    identity = _frozen(store)
    static = create_engine(store.url, poolclass=StaticPool)
    try:
        with static.connect() as connection, Session(connection) as caller:
            caller.execute(text("BEGIN"))
            caller.execute(text("UPDATE analysis_snapshots SET payload_sha256='uncommitted'"))
            result = service.get_research_workbench(caller, mode="frozen_research", snapshot_id=identity["research_snapshot_id"])
            assert next(f for f in result.factors if f.id == "usd").facts[0].value == 100
            assert caller.scalar(text("SELECT payload_sha256 FROM analysis_snapshots")) == "uncommitted"
    finally:
        static.dispose()


def test_memory_shared_connection_fails_closed_without_touching_caller():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        with Session(engine) as caller:
            caller.execute(text("CREATE TABLE sentinel(value INTEGER)"))
            caller.execute(text("INSERT INTO sentinel VALUES (7)"))
            with pytest.raises(service.WorkbenchReadError) as error:
                service.get_research_workbench(caller)
            assert error.value.status_code == 503
            assert caller.scalar(text("SELECT value FROM sentinel")) == 7
    finally:
        engine.dispose()


def test_point_in_time_gap_keeps_original_fact_and_marks_missing(client, store):
    identity = _frozen(store)
    with Session(store) as session:
        raw = session.scalar(select(MacroFact).where(MacroFact.source_record_id == "DXY:2026-10-31"))
        raw.retrieved_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert response.status_code == 200, response.text
    fact = _factors(response.json())["usd"]["facts"][0]
    assert fact["value"] == 100 and fact["missing_reason"] == "input_after_as_of"


@pytest.mark.parametrize("domain", ["macro", "flow"])
def test_cross_version_raw_source_mismatch_409(client, store, domain):
    identity = _frozen(store)
    if domain == "flow":
        _, ids, _, bindings = _seed_workbench_flows(store, identity=identity)
        _register_frozen_flows(store, ids)
    with Session(store) as session:
        raw = session.get(MacroFact, bindings["official_etf"][0]["macro_fact_id"]) if domain == "flow" else session.scalar(select(MacroFact).where(MacroFact.source_record_id == "DXY:2026-10-31"))
        raw.version_sha256 = "f" * 64
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "domain_input_identity_mismatch"


def test_flow_current_reader_database_error_is_sanitized_503(client, store):
    _seed_workbench_flows(store)
    with store.begin() as connection:
        connection.exec_driver_sql("DROP TABLE flow_result_attempt")
    response = client.get("/api/research/workbench")
    assert response.status_code == 503
    assert response.json() == {"detail": {"reason": "database_unavailable"}}


def test_get_has_select_only_and_no_business_files(client, store, monkeypatch):
    _seed_published_market(store)
    from apps.api.services import gold_workspace_service
    def forbidden(*_a, **_k):
        pytest.fail("GET attempted business file/Gold computation")
    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(Path, "read_bytes", forbidden)
    if hasattr(gold_workspace_service, "_compute_market_regime"):
        monkeypatch.setattr(gold_workspace_service, "_compute_market_regime", forbidden)
    statements = []
    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    event.listen(Engine, "before_cursor_execute", capture)
    try:
        assert client.get("/api/research/workbench").status_code == 200
    finally:
        event.remove(Engine, "before_cursor_execute", capture)
    assert statements and all(sql.lstrip().upper().startswith("SELECT") for sql in statements)


def test_saved_focus_and_structures_only(client, store):
    identity = _frozen(store)
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot))
        payload = deepcopy(row.payload)
        payload["research_workbench"] = {
            "focus_factor_ids": ["real", "usd", "real", "missing", " usd"],
            "sections": {"causal_chain": [{"id": "saved-chain", "text": "已存假设"}], "daily_comparison": {"series": []}, "counterevidence": ["已存反证"], "reassessment_paths": [{"id": "saved-path"}]},
            "factor_conclusion_ids": {"usd": "not-saved"},
        }
        _save_payload(row, payload)
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert response.status_code == 200
    body = response.json()
    assert body["focus_factor_ids"] == ["real", "usd"]
    assert body["sections"]["causal_chain"] == [{"id": "saved-chain", "text": "已存假设"}]
    assert body["evidence_projection"] is None
    assert _factors(body)["usd"]["impact_label"] == "unknown"


def test_saved_text_sections_round_trip_and_are_read_only(client, store):
    identity = _frozen(store)
    sections = {
        "summary": {"title": " 原稿标题 ", "mechanism": "机制\n原文", "change": None,
                    "counterevidence": "反证", "gap": "缺口", "next_verification": "复核"},
        "focus_summaries": [{"id": "focus-1", "label": "实际利率", "factor_id": "real",
                             "identity": "同版", "fact_summary": "事实", "window": "同窗",
                             "mechanism": "关系", "price_response": "价格", "next_verification": "验证"}],
        "competing_explanations": [{"label": "假设", "evidence": "证据", "counterevidence": None,
                                    "next_verification": "后续", "status": "待验证"}],
    }
    _save_sections(store, sections)
    statements = []
    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    event.listen(Engine, "before_cursor_execute", capture)
    try:
        response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    finally:
        event.remove(Engine, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    body = response.json()
    assert all(body["sections"][key] == value for key, value in sections.items())
    assert statements and all(sql.lstrip().upper().startswith("SELECT") for sql in statements)
    assert body["execution_allowed"] is False and body["evidence_projection"] is None
    assert all(f["impact_label"] == "unknown" and f["consumption_status"] != "proven" for f in body["factors"])
    observed = client.get("/api/research/workbench").json()["sections"]
    assert (observed["summary"], observed["focus_summaries"], observed["competing_explanations"]) == (None, [], [])


@pytest.mark.parametrize("sections", [
    {"summary": []}, {"summary": {"title": 42}},
    {"focus_summaries": {}}, {"focus_summaries": [{"id": "x", "label": "y", "factor_id": "unknown"}]},
    {"focus_summaries": [{"id": " x", "label": "y", "factor_id": "real"}]},
    {"focus_summaries": [{"id": "x", "label": "", "factor_id": "real"}]},
    {"focus_summaries": [{"id": "x", "label": "y", "factor_id": "real "}]},
    {"focus_summaries": [{"id": None, "label": "y", "factor_id": "real"}]},
    {"competing_explanations": [{"evidence": ["bad"]}]},
])
def test_invalid_saved_text_sections_discard_whole_sections(client, store, sections):
    identity = _frozen(store)
    sections["causal_chain"] = [{"text": "must not leak"}]
    _save_sections(store, sections)
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert response.status_code == 200
    body = response.json()
    assert "saved_sections_invalid" in body["reason_codes"]
    assert body["sections"]["causal_chain"] == []
    assert (body["sections"]["summary"], body["sections"]["focus_summaries"], body["sections"]["competing_explanations"]) == (None, [], [])
    assert body["execution_allowed"] is False
    assert all(f["impact_label"] == "unknown" and f["consumption_status"] != "proven" for f in body["factors"])


def test_saved_text_does_not_bypass_snapshot_identity(client, store):
    identity = _frozen(store)
    _save_sections(store, {"summary": {"title": "must not leak"}})
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot))
        row.payload_sha256 = "0" * 64
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert response.status_code == 409
    assert response.json() == {"detail": {"reason": "snapshot_payload_hash_mismatch"}}


def _save_evidence(store, *, source="collection", damage=None):
    from apps.api.services.research_identity import build_research_identity
    from apps.api.services.research_evidence import project_research_evidence
    from tests.api.test_research_evidence_contract import _collection
    frozen = _frozen(store)
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot))
        payload = deepcopy(row.payload)
        identity = build_research_identity(report_id=None, run_id=row.run_id, snapshot_id=row.snapshot_id,
            trade_date=row.trade_date.isoformat(), snapshot=payload)
        identity.update(scope="xauusd-daily", rule_version="rules.v1", valid_until=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), consumed_version="unsupported-saved-claim")
        binding = {key: identity[key] for key in ("run_id", "snapshot_id", "research_version", "rule_version", "scope", "as_of", "valid_until")}
        collection = _collection()
        collection["binding"] = binding
        if damage == "run":
            collection["binding"] = {**binding, "run_id": str(uuid4())}
        elif damage == "version":
            collection["binding"] = {**binding, "research_version": "other-version"}
        elif damage == "future_evidence":
            collection["evidence"][0]["available_at"] = "2026-11-01T12:00:00Z"
        elif damage == "quality":
            collection["evidence"][0]["quality_status"] = "unknown"
        elif damage == "expired":
            identity["valid_until"] = "2026-11-01T00:00:00Z"
            collection["binding"] = {**binding, "valid_until": identity["valid_until"]}
        payload["research_identity"] = identity
        payload["research_workbench"] = {"focus_factor_ids": ["real"], "factor_conclusion_ids": {"real": "conclusion-rates", "gld": "conclusion-flows"}}
        if source == "collection":
            payload["research_evidence"] = collection
        else:
            projection = project_research_evidence(collection, selected_identity=collection["binding"], evaluation_at="2026-10-31T13:00:00Z")
            if damage == "previously_blocked":
                projection["conclusions"][0].update(display_eligible=False, effective_impact_label="unavailable", block_reason_codes=["saved_block"])
            payload["research_evidence_projection"] = projection
        _save_payload(row, payload)
        session.commit()
    return frozen


@pytest.mark.parametrize("source", ["collection", "projection"])
def test_saved_evidence_maps_only_explicit_conclusions_and_never_consumption(client, store, source):
    frozen = _save_evidence(store, source=source)
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": frozen["research_snapshot_id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert _factors(body)["real"]["impact_label"] == "bullish"
    assert _factors(body)["gld"]["impact_label"] == "bearish"
    assert _factors(body)["real"]["conclusion_id"] == "conclusion-rates"
    assert _factors(body)["gld"]["conclusion_id"] == "conclusion-flows"
    assert _factors(body)["usd"]["conclusion_id"] is None
    assert _factors(body)["usd"]["impact_label"] == "unknown"
    # An independently eligible saved conclusion needs no observation fact
    # or final-model consumption proof to be displayed.
    assert _factors(body)["gld"]["facts"] == []
    assert _factors(body)["gld"]["consumption_status"] == "unknown"
    assert _factors(body)["real"]["consumption_status"] == "mirror"
    assert body["identity"]["research_identity"]["consumed_version"] is None
    assert body["evidence_projection"]["source_verification"] == "not_performed"
    assert body["evidence_projection"]["execution_allowed"] is False


@pytest.mark.parametrize("damage", ["future_evidence", "quality", "expired", "previously_blocked"])
def test_evidence_effective_impact_tightens_only(client, store, damage):
    frozen = _save_evidence(store, source="projection" if damage == "previously_blocked" else "collection", damage=damage)
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": frozen["research_snapshot_id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert _factors(body)["real"]["impact_label"] == "unknown"
    assert _factors(body)["real"]["conclusion_id"] == "conclusion-rates"
    assert body["evidence_projection"]["conclusions"][0]["stored_impact_label"] == "bullish"
    assert body["evidence_projection"]["conclusions"][0]["display_eligible"] is False


@pytest.mark.parametrize("source", ["collection", "projection"])
@pytest.mark.parametrize("damage", ["run", "version"])
def test_saved_evidence_wrong_identity_409(client, store, source, damage):
    frozen = _save_evidence(store, source=source, damage=damage)
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": frozen["research_snapshot_id"]})
    assert response.status_code == 409, response.text


def test_unfinished_real_run_cannot_display_current_saved_direction(client, store):
    frozen = _save_evidence(store)
    with Session(store) as session:
        session.get(TaskRun, UUID(frozen["run_id"])).status = TaskStatus.failed
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": frozen["research_snapshot_id"]})
    assert response.status_code == 200
    assert _factors(response.json())["real"]["impact_label"] == "unknown"
    assert "research_not_completed" in response.json()["reason_codes"]


def test_no_exact_factor_conclusion_mapping_leaves_impact_unknown(client, store):
    frozen = _save_evidence(store)
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot))
        payload = deepcopy(row.payload)
        payload["research_workbench"]["factor_conclusion_ids"] = {
            " real": "conclusion-rates", "usd": " conclusion-rates", "gld": "absent-conclusion",
        }
        _save_payload(row, payload)
        session.commit()
    response = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": frozen["research_snapshot_id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["evidence_projection"]["status"] == "available"
    assert all(f["conclusion_id"] is None and f["impact_label"] == "unknown" for f in body["factors"])


def test_real_technical_persistence_is_observation_not_price_response_judgment(client, store):
    from tests.worker.test_technical_typed_persistence import _rows, _seed_dimensions, _CUTOFF
    from apps.worker.technical_persistence import persist_and_publish_technical_result
    with Session(store) as session:
        _seed_dimensions(session)
        result, _publication = persist_and_publish_technical_result(session, candles=_rows(session),
            analysis_cutoff=_CUTOFF, trade_date="2026-10-31", run_id="synthetic-technical")
        result_id = result.result_id
        session.commit()
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    factor = _factors(response.json())["price-response"]
    assert factor["facts"] and all(f["source_id"] == f"technical_result:{result_id}" for f in factor["facts"])
    assert factor["impact_label"] == "unknown" and factor["price_response"] is None


def test_real_calendar_persistence_preserves_schedule_without_pricing(client, store):
    from tests.database.test_calendar_results import _source, _calendar_payload, NOW
    from database.queries.calendar_results import persist_calendar_snapshot
    with Session(store) as session:
        raw, bindings = _source(session)
        persist_calendar_snapshot(session, payload=_calendar_payload(raw.duplicate_key), source_bindings=bindings,
            run_id="run-1", business_date=date(2026, 11, 3), request_id="request-ready", requested_at=NOW)
        session.commit()
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    factor = _factors(response.json())["policy"]
    assert factor["facts"][0]["value"] == "2026-11-05"
    assert factor["facts"][0]["observed_date"] is None
    assert len(factor["facts"][0]["source_version"]) == 64
    assert factor["impact_label"] == "unknown"


def _seed_workbench_flows(store, *, identity=None, report_date=None, include_source_record_id=True):
    from tests.database.test_macro_results import _seed_fact, CUTOFF
    from tests.database.test_flow_results import _cot, _etf
    from apps.worker.flow_persistence import persist_flow_results
    from database.models.flow_results import FlowResultAttempt
    identity = identity or _seed_published_market(store)
    with Session(store) as session:
        def binding(symbol, source, value):
            fact = _seed_fact(session, source=source, metric=symbol, day=date(2026, 10, 30), value=value)
            item = {"input_key": symbol, "input_kind": "dwd_macro_fact", "macro_fact_id": fact.id,
                "version_sha256": fact.version_sha256,
                "observed_date": "2026-10-30", "selected_value": value,
                "retrieved_at": CUTOFF.isoformat(), "source_ref": {"source": source, "symbol": symbol}}
            if include_source_record_id:
                item["source_record_id"] = fact.source_record_id
            return item
        reports, bindings = {}, {}
        for scope in ("futures_only", "combined"):
            output = _cot()
            output["report_type"] = scope
            if report_date is not None:
                output["report_date"] = report_date
            if scope == "combined":
                output["managed_money"]["latest"]["net"] = -10
            reports[scope] = output
            bindings[f"cot:{scope}"] = [binding(f"cot_{scope}", "cftc", 110)]
        output = _etf()
        output["gold_holdings_tonnes"] = None
        snapshot = {"official_etf": output, "cot_reports": reports}
        bindings["official_etf"] = [binding("GLD_shares_outstanding", "ssga_gld", 0)]
        ids = persist_flow_results(session, snapshot=snapshot, input_bindings=bindings,
            run_id=identity["run_id"], parent_macro_result_id=identity["result_id"], computed_at=CUTOFF + timedelta(minutes=1))
        assert set(ids) == {"official_etf", "cot:futures_only", "cot:combined"}
        attempts = list(session.scalars(select(FlowResultAttempt)))
        assert len(attempts) == 3 and all(a.status == "ready" and a.result_id in ids.values() for a in attempts)
        session.commit()
    return identity, ids, snapshot, bindings


def _register_frozen_flows(store, ids):
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot))
        refs = {**row.input_snapshot_ids, "official_etf_result": ids["official_etf"],
            "cot_futures_only_result": ids["cot:futures_only"], "cot_combined_result": ids["cot:combined"]}
        row.input_snapshot_ids = refs
        payload = deepcopy(row.payload)
        payload["input_snapshot_ids"] = refs
        _save_payload(row, payload)
        session.commit()


def test_real_flow_persistence_keeps_cot_scopes_and_null_zero(client, store):
    _seed_workbench_flows(store)
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    factors = _factors(response.json())
    net = {fact["key"]: fact["value"] for fact in factors["cftc"]["facts"]}
    assert net["futures_only:managed_money:net"] == 90
    assert net["combined:managed_money:net"] == -10
    assert factors["gld"]["facts"][0]["value"] is None
    main, reference = factors["gld"]["facts"]
    assert main["kind"] == "observation" and main["quality_status"] == "unknown"
    assert reference["value"] == 0 and reference["kind"] == "input_reference"
    assert reference["quality_status"] == "pass"
    assert factors["cftc"]["impact_label"] == "unknown"


@pytest.mark.parametrize("outcome", ["failed", "unavailable"])
def test_real_flow_producer_new_attempt_blocks_old_ready(client, store, outcome):
    from apps.worker.flow_persistence import persist_flow_results
    from database.models.flow_results import FlowResultAttempt
    from tests.database.test_macro_results import CUTOFF
    identity, ids, snapshot, bindings = _seed_workbench_flows(store, identity=_frozen(store))
    _register_frozen_flows(store, ids)
    assert _factors(client.get("/api/research/workbench").json())["cftc"]["facts"]
    if outcome == "failed":
        snapshot["cot_reports"]["futures_only"]["managed_money"]["latest"]["net"] = "invalid-number"
    else:
        bindings.pop("cot:futures_only")
    with Session(store) as session:
        saved = persist_flow_results(session, snapshot=snapshot, input_bindings=bindings,
            run_id=identity["run_id"], parent_macro_result_id=identity["result_id"], computed_at=CUTOFF + timedelta(minutes=2))
        assert "cot:futures_only" not in saved
        latest = session.scalar(select(FlowResultAttempt).where(FlowResultAttempt.report_type == "futures_only").order_by(FlowResultAttempt.attempted_at.desc()))
        assert latest.status == outcome and latest.result_id is None
        session.commit()
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    body = response.json()
    facts = _factors(body)["cftc"]["facts"]
    assert facts and all(f["key"] not in {"futures_only:managed_money:net", "cot_futures_only"} for f in facts)
    assert "cot_futures_only_flow_result_unavailable" in body["reason_codes"]
    assert any(f["source_id"] == f"flow_result:{ids['cot:combined']}" for f in facts)
    frozen = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert frozen.status_code == 200, frozen.text
    assert _factors(frozen.json())["cftc"]["facts"][0]["source_id"] == f"flow_result:{ids['cot:futures_only']}"


@pytest.mark.parametrize("status", ["pending", "failed"])
def test_current_publication_barrier_does_not_replace_frozen_exact_flows(client, store, status):
    from database.queries.macro_serving import persist_macro_publication
    from tests.database.test_macro_results import CUTOFF
    identity, ids, _, _ = _seed_workbench_flows(store, identity=_frozen(store))
    _register_frozen_flows(store, ids)
    with Session(store) as session:
        persist_macro_publication(session, channel="market", asset="XAUUSD", trade_date=CUTOFF.date(),
            run_id="new-attempt", requested_at=CUTOFF + timedelta(hours=1), analysis_cutoff=CUTOFF,
            status=status, reason="fixture_attempt")
        session.commit()
    observation = client.get("/api/research/workbench")
    assert observation.status_code == 200, observation.text
    factors = _factors(observation.json())
    assert factors["cftc"]["facts"] == [] and factors["gld"]["facts"] == [] and factors["usd"]["facts"] == []
    assert "cot_futures_only_macro_publication_not_ready" in observation.json()["reason_codes"]
    frozen = client.get("/api/research/workbench", params={"mode": "frozen_research", "snapshot_id": identity["research_snapshot_id"]})
    assert frozen.status_code == 200, frozen.text
    factors = _factors(frozen.json())
    assert factors["usd"]["facts"][0]["value"] == 100
    assert factors["cftc"]["facts"][0]["source_id"] == f"flow_result:{ids['cot:futures_only']}"
    assert factors["cftc"]["consumption_status"] == "mirror"


@pytest.mark.parametrize("quality", ["pass", "fail", "unknown", None])
def test_flow_input_binding_is_not_source_quality(client, store, quality):
    _, _, _, bindings = _seed_workbench_flows(store)
    with Session(store) as session:
        raw = session.get(MacroFact, bindings["cot:futures_only"][0]["macro_fact_id"])
        raw.quality_status = quality
        session.commit()
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    main, reference = _factors(response.json())["cftc"]["facts"][:2]
    # Both report main values precede their own reference, and the input's
    # binding remains proven even when its actual DWD quality is not passed.
    assert main["key"] == "futures_only:managed_money:net" and main["value"] == 90
    assert main["quality_status"] == "accepted"
    assert reference["kind"] == "input_reference" and reference["quality_status"] == (quality or "unknown")
    assert reference["quality_status"] != "proven"
    assert reference["missing_reason"] == (None if quality == "pass" else "input_quality_not_passed")
    assert main["missing_reason"] == reference["missing_reason"]


@pytest.mark.parametrize("domain,field", [("macro", "retrieved_at"), ("macro", "as_of"), ("flow", "retrieved_at"), ("flow", "as_of")])
def test_observation_future_availability_preserves_value_with_gap(client, store, domain, field):
    if domain == "flow":
        _, _, _, bindings = _seed_workbench_flows(store)
        fact_id = bindings["cot:futures_only"][0]["macro_fact_id"]
    else:
        _seed_published_market(store)
    with Session(store) as session:
        raw = session.get(MacroFact, fact_id) if domain == "flow" else session.scalar(select(MacroFact).where(MacroFact.source_record_id == "DXY:2026-10-31"))
        setattr(raw, field, datetime.now(timezone.utc) + timedelta(days=1))
        session.commit()
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    factor = _factors(response.json())["cftc" if domain == "flow" else "usd"]
    assert factor["facts"][0]["value"] == (90 if domain == "flow" else 100)
    assert factor["facts"][0]["missing_reason"] == "input_after_as_of"
    assert factor["impact_label"] == "unknown" and factor["consumption_status"] == "unknown"


def test_flow_future_observation_date_is_not_a_schedule(client, store):
    future = datetime.now(timezone.utc) + timedelta(days=1)
    _seed_workbench_flows(store, report_date=future.date().isoformat())
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    factor = _factors(response.json())["cftc"]
    assert factor["facts"][0]["observed_date"] == future.date().isoformat()
    assert factor["facts"][0]["missing_reason"] == "input_after_as_of"
    assert factor["impact_label"] == "unknown"


def test_technical_future_input_availability_is_explicit_gap(client, store):
    from tests.worker.test_technical_typed_persistence import _rows, _seed_dimensions
    from apps.worker.technical_persistence import persist_and_publish_technical_result
    future = datetime.now(timezone.utc) + timedelta(days=1)
    with Session(store) as session:
        _seed_dimensions(session)
        persist_and_publish_technical_result(session, candles=_rows(session, available_at=future),
            analysis_cutoff=future + timedelta(days=1), trade_date="2026-10-31", run_id="future-technical")
        session.commit()
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    factor = _factors(response.json())["price-response"]
    assert factor["facts"] and all(f["missing_reason"] == "input_after_as_of" for f in factor["facts"])
    assert factor["impact_label"] == "unknown"


@pytest.mark.parametrize("future_retrieval", [False, True])
def test_calendar_future_schedule_is_distinct_from_future_available_source(client, store, future_retrieval):
    from tests.database.test_calendar_results import _calendar_payload, NOW
    from tests.data_layer.test_news_warehouse_context import add_fact, item
    from database.queries.warehouse_news import list_warehouse_news_items
    from database.queries.calendar_results import persist_calendar_snapshot
    future = datetime.now(timezone.utc) + timedelta(days=1)
    with Session(store) as session:
        raw = item(fetched_at=(future if future_retrieval else NOW).isoformat())
        add_fact(session, raw, run_id="calendar-pit")
        bindings = {}
        list_warehouse_news_items(session, "calendar-pit", output_bindings=bindings)
        persist_calendar_snapshot(session, payload=_calendar_payload(raw.duplicate_key, start=future.date().isoformat()),
            source_bindings=bindings, run_id="calendar-pit", business_date=NOW.date(), request_id="calendar-pit", requested_at=NOW)
        session.commit()
    response = client.get("/api/research/workbench")
    assert response.status_code == 200, response.text
    factor = _factors(response.json())["policy"]
    fact = factor["facts"][0]
    assert fact["value"] == future.date().isoformat() and fact["observed_date"] is None
    assert fact["missing_reason"] == ("input_after_as_of" if future_retrieval else "schedule_only_no_release_surprise_or_policy_pricing")
    assert factor["impact_label"] == "unknown"


def test_missing_sqlite_database_does_not_create_file(tmp_path):
    path = tmp_path / "absent.sqlite"
    engine = create_engine(f"sqlite:///{path}")
    try:
        with Session(engine) as session, pytest.raises(service.WorkbenchReadError) as error:
            service.get_research_workbench(session)
        assert error.value.status_code == 503
        assert not path.exists()
    finally:
        engine.dispose()


def test_saved_text_without_domain_facts_remains_readable_partial(client, store):
    identity = _frozen(store)
    with Session(store) as session:
        row = session.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.snapshot_id == identity['research_snapshot_id']))
        row.input_snapshot_ids = {}
        payload = deepcopy(row.payload)
        payload['input_snapshot_ids'] = {}
        _save_payload(row, payload)
        session.commit()
    _save_sections(store, {'summary': {'title': 'Only saved research text'}, 'focus_summaries': [{'id': 'saved', 'label': 'Saved focus', 'factor_id': 'real'}]})
    response = client.get('/api/research/workbench', params={'mode': 'frozen_research', 'snapshot_id': identity['research_snapshot_id']})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['status'] == 'partial' and body['sections']['summary']['title'] == 'Only saved research text'
    assert not any(factor['facts'] for factor in body['factors'])
    assert all(factor['impact_label'] == 'unknown' and factor['consumption_status'] == 'unknown' for factor in body['factors'])
    assert body['evidence_projection'] is None and body['execution_allowed'] is False


def test_flow_input_with_null_source_record_id_verifies_by_sha256(client, store):
    _seed_workbench_flows(store, include_source_record_id=False)
    response = client.get('/api/research/workbench', params={'mode': 'observation'})
    assert response.status_code == 200, response.text
    factors = _factors(response.json())
    assert factors['gld']['facts']
    assert factors['cftc']['facts']


def test_flow_input_with_mismatched_non_null_source_record_id_returns_409(client, store):
    _, _, _, bindings = _seed_workbench_flows(store, include_source_record_id=True)
    with Session(store) as session:
        raw = session.get(MacroFact, bindings['official_etf'][0]['macro_fact_id'])
        assert raw is not None
        raw.source_record_id = 'forged-source-record-id'
        session.commit()
    conflict = client.get('/api/research/workbench', params={'mode': 'observation'})
    assert conflict.status_code == 409
    assert conflict.json()['detail']['reason'] == 'domain_input_identity_mismatch'
