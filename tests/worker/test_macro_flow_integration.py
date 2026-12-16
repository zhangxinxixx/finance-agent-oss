"""Real, isolated SQL coverage of the optional macro/flow publication hooks."""

from copy import deepcopy
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from apps.api.services.flow_read_model_service import get_flow_history_view, get_latest_flow_view
from apps.worker.pipelines.macro import MacroPipelineState
from apps.worker.pipelines.macro_persistence import persist_computed_macro, publish_macro_research
from database.models.analysis import AnalysisSnapshot
from database.models.flow_results import FlowResult, FlowResultAttempt, ensure_flow_result_tables
from database.models.macro_results import MacroResult
from database.models.macro_serving import MacroPublication
from database.models.task import TaskRun, TaskStatus
from database.queries.flow_results import record_flow_attempt
from database.queries.macro_serving import read_macro_document
from tests.database.test_flow_results import _cot, _etf
from tests.database.test_macro_results import _fixture, _seed_fact
from tests.helpers.warehouse import create_collection_schema


NOW = datetime(2026, 10, 31, 12, tzinfo=UTC)
BRANCHES = {"official_etf", "cot:futures_only", "cot:combined"}


@pytest.fixture
def db(tmp_path):
    # Independent API readers need separate connections, not a shared in-memory
    # connection that exposes pending worker writes or rolls them back on close.
    engine = create_engine(f"sqlite:///{tmp_path / 'macro-flow.sqlite'}")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    create_collection_schema(engine)
    ensure_flow_result_tables(engine)
    AnalysisSnapshot.__table__.create(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        engine.dispose()


def seed(db, *, research_enabled=True):
    run_id = str(uuid4())
    db.add(TaskRun(
        id=UUID(run_id), name="premarket", task_type="premarket",
        status=TaskStatus.success, started_at=NOW, trade_date="2026-10-31",
    ))
    db.flush()
    indicators, inflation, growth, conclusion, inputs, facts = _fixture(db)
    output = {"official_etf": _etf(), "cot_reports": {}}
    bindings = {}
    for key, source, symbol, value in (
        ("official_etf", "ssga_gld", "GLD_shares_outstanding", 0),
        ("cot:futures_only", "cftc", "COT_GOLD_mm_long", 110),
    ):
        fact = _seed_fact(db, source=source, metric=symbol, day=date(2026, 10, 30), value=value)
        bindings[key] = [{
            "input_key": key, "input_kind": "dwd_macro_fact",
            "macro_fact_id": fact.id, "version_sha256": fact.version_sha256,
            "source_record_id": fact.source_record_id, "observed_date": "2026-10-30",
            "selected_value": value, "source_ref": {"source": source, "symbol": symbol},
        }]
    for report_type in ("futures_only", "combined"):
        report = deepcopy(_cot())
        report["report_type"] = report_type
        output["cot_reports"][report_type] = report
    bindings["cot:combined"] = deepcopy(bindings["cot:futures_only"])
    bindings["cot:combined"][0]["input_key"] = "cot:combined"
    return MacroPipelineState(
        as_of="2026-10-31", run_time=NOW, warehouse_status="loaded",
        research_enabled=research_enabled,
        snapshot_dict={"as_of": "2026-10-31", "indicators": indicators,
                       "unavailable_symbols": [], "source_refs": {},
                       "inflation": inflation, "growth": growth, **output},
        conclusion_dict=conclusion,
        input_bindings=[item for item in inputs if item["output_kind"] != "conclusion"],
        warehouse_points=[{"warehouse_fact_id": fact.id, "version_sha256": fact.version_sha256,
                           "retrieved_at": NOW.isoformat()} for fact in facts.values()],
        flow_input_bindings=bindings,
    ), run_id


def freeze(db, state, run_id):
    snapshot = {
        "snapshot_id": f"research:{run_id}", "run_id": run_id,
        "asset": "XAUUSD", "trade_date": state.as_of,
        "input_snapshot_ids": {"macro_result": state.typed_result_id,
                               "macro_feature": state.typed_feature_snapshot_id},
        "macro": {"status": "available", "data": deepcopy(state.snapshot_dict)},
    }
    snapshot = json.loads(json.dumps(snapshot))
    db.add(AnalysisSnapshot(
        snapshot_id=snapshot["snapshot_id"], run_id=run_id, asset="XAUUSD",
        trade_date=date.fromisoformat(state.as_of), status="success",
        input_snapshot_ids=deepcopy(snapshot["input_snapshot_ids"]), macro=deepcopy(snapshot["macro"]),
        payload=deepcopy(snapshot),
        payload_sha256=sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
        artifact_path="fixture/frozen.json",
    ))
    db.flush()
    return snapshot


def assert_macro_survives(db, state, run_id, *, channel="market"):
    publication = db.scalar(select(MacroPublication).where(
        MacroPublication.channel == channel, MacroPublication.run_id == run_id,
    ))
    assert publication.status == "ready"
    assert publication.result_id == state.typed_result_id
    for kind in ("snapshot", "conclusion", "liquidity_view"):
        assert read_macro_document(db, result_id=state.typed_result_id, document_kind=kind) is not None
    # A fresh caller write, flush, and commit must work without caller rollback.
    caller_id = uuid4()
    db.add(TaskRun(id=caller_id, name="outer-caller", task_type="fixture", status=TaskStatus.success))
    db.flush()
    db.commit()
    with Session(db.get_bind()) as reader:
        assert reader.get(TaskRun, caller_id) is not None
        assert reader.get(MacroResult, state.typed_result_id) is not None
        assert reader.scalar(select(MacroPublication).where(MacroPublication.id == publication.id)) is not None


def test_market_and_research_hooks_persist_exact_branch_identity(db):
    state, run_id = seed(db)
    persist_computed_macro(db, state, run_id)
    assert set(state.flow_result_ids) == BRANCHES
    macro = db.get(MacroResult, state.typed_result_id)
    for branch, result_id in state.flow_result_ids.items():
        flow = db.get(FlowResult, result_id)
        assert flow.parent_macro_result_id == state.typed_result_id
        assert flow.execution_run_id == run_id
        assert flow.publication_channel == "market"
        assert flow.computed_at == macro.computed_at
        assert flow.input_identity_status == "proven"
        assert flow.report_type == (branch.split(":")[1] if ":" in branch else None)
    snapshot = freeze(db, state, run_id)
    publication = publish_macro_research(db, snapshot, "report:fixture")
    assert publication.research_snapshot_id == snapshot["snapshot_id"]
    research = db.scalars(select(FlowResult).where(FlowResult.publication_channel == "research")).all()
    assert len(research) == 3
    for flow in research:
        assert flow.parent_macro_result_id == state.typed_result_id
        assert flow.parent_research_snapshot_id == snapshot["snapshot_id"]
        assert flow.execution_run_id == run_id
    attempts = db.scalars(select(FlowResultAttempt)).all()
    assert len(attempts) == 6
    assert all(attempt.status == "ready" and attempt.execution_run_id == run_id for attempt in attempts)
    db.commit()
    view = get_latest_flow_view(
        db, flow_kind="official_etf", publication_channel="research",
        research_snapshot_id=snapshot["snapshot_id"], as_of=datetime.now(UTC),
    )
    assert view["parent_macro_result_id"] == state.typed_result_id
    assert view["parent_research_snapshot_id"] == snapshot["snapshot_id"]
    assert_macro_survives(db, state, run_id, channel="research")


@pytest.mark.parametrize("tamper", [None, "value", "unit", "date", "source", "raw_sha256"])
def test_validated_research_projection_keeps_exact_macro_values_and_sources(db, tamper):
    from apps.features.research.daily import build_daily_research_features
    from apps.analysis.snapshots.input_validation import prepare_analysis_inputs

    state, run_id = seed(db)
    state.snapshot_dict['source_refs']['DGS10'] = {
        'source': 'fred', 'source_url': 'https://example.test/rates',
        'raw_path': 'raw/rates.json', 'raw_sha256': 'a' * 64,
        'retrieved_at': NOW.isoformat(),
    }
    state.snapshot_dict['source_refs']['DXY'] = {
        'source': 'fred', 'source_url': 'https://example.test/dxy',
        'raw_path': 'raw/dxy.json', 'retrieved_at': NOW.isoformat(), 'history_points': '1',
    }
    persist_computed_macro(db, state, run_id)
    snapshot = freeze(db, state, run_id)
    snapshot.update(snapshot_time=NOW.isoformat(), gold_workflow={'schema_version': 'gold_workflow.v2'})
    snapshot['daily_research'] = build_daily_research_features(snapshot)
    snapshot = prepare_analysis_inputs(snapshot)
    snapshot['macro']['data']['fedwatch'] = {'status': 'unavailable'}
    indicator = snapshot['macro']['data']['indicators']['US10Y']
    assert indicator['value'] == state.snapshot_dict['indicators']['US10Y']['value']
    if tamper in {'value', 'unit', 'date'}:
        indicator[tamper] = {'value': 99, 'unit': 'USD', 'date': '2026-10-30'}[tamper]
    elif tamper is not None:
        indicator['source_refs'][0][tamper] = 'wrong-source' if tamper == 'source' else 'b' * 64
    row = db.scalar(select(AnalysisSnapshot))
    row.macro = deepcopy(snapshot['macro'])
    row.payload = deepcopy(snapshot)
    row.payload_sha256 = sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    db.flush()
    before = deepcopy(snapshot)
    if tamper is not None:
        with pytest.raises(ValueError, match='research macro frozen facts mismatch'):
            publish_macro_research(db, snapshot, 'report:validated')
        assert db.scalars(select(MacroPublication).where(MacroPublication.channel == 'research')).all() == []
    else:
        publication = publish_macro_research(db, snapshot, 'report:validated')
        assert publication.status == 'ready' and publication.result_id == state.typed_result_id
    assert snapshot == before


def test_nonresearch_macro_does_not_produce_flow(db):
    state, run_id = seed(db, research_enabled=False)
    persist_computed_macro(db, state, run_id)
    assert state.flow_result_ids == {}
    assert db.scalars(select(FlowResultAttempt)).all() == []
    assert_macro_survives(db, state, run_id)


@pytest.mark.parametrize("mismatch", ["version_sha256", "source"])
def test_market_hook_does_not_relax_exact_source_verification(db, mismatch):
    state, run_id = seed(db)
    binding = state.flow_input_bindings["official_etf"][0]
    if mismatch == "source":
        binding["source_ref"]["source"] = "another-provider"
    else:
        binding["version_sha256"] = "0" * 64
    persist_computed_macro(db, state, run_id)
    assert set(state.flow_result_ids) == BRANCHES - {"official_etf"}
    attempt = db.scalar(select(FlowResultAttempt).where(FlowResultAttempt.flow_kind == "official_etf"))
    assert attempt.status == "unavailable"
    assert attempt.reason == "flow_inputs_unproven"
    assert_macro_survives(db, state, run_id)


def test_publication_hooks_leave_commit_and_rollback_to_caller(db):
    state, run_id = seed(db)
    persist_computed_macro(db, state, run_id)
    snapshot = freeze(db, state, run_id)
    publish_macro_research(db, snapshot, "report:outer-rollback")
    assert len(db.scalars(select(FlowResult)).all()) == 6
    assert get_latest_flow_view(db, flow_kind="official_etf")["reason"] == "macro_publication_missing"
    assert get_flow_history_view(db, flow_kind="official_etf")["items"] == []
    assert len(db.scalars(select(FlowResult)).all()) == 6
    db.rollback()
    with Session(db.get_bind()) as reader:
        assert reader.scalars(select(MacroPublication)).all() == []
        assert reader.scalars(select(FlowResult)).all() == []
        assert reader.get(MacroResult, state.typed_result_id) is None


@pytest.mark.parametrize("channel", ["market", "research"])
def test_real_attempt_insert_failure_rolls_back_entire_optional_hook(db, channel, caplog):
    state, run_id = seed(db)
    if channel == "research":
        persist_computed_macro(db, state, run_id)
        snapshot = freeze(db, state, run_id)
    # ETF succeeds first; the next branch's real flush fails outside the
    # bridge's per-result savepoint, putting the ORM in failed-flush state.
    db.execute(text(f"""
        CREATE TRIGGER reject_flow_attempt BEFORE INSERT ON flow_result_attempt
        WHEN NEW.publication_channel = '{channel}' AND NEW.flow_kind = 'cot'
        BEGIN SELECT RAISE(ABORT, 'synthetic flow attempt SQL failure'); END
    """))
    if channel == "market":
        state.flow_result_ids = {"stale": "must-be-cleared"}
        persist_computed_macro(db, state, run_id)
        assert state.flow_result_ids == {}
    else:
        publish_macro_research(db, snapshot, "report:sql-write-failure")
    assert "synthetic flow attempt SQL failure" in caplog.text
    assert db.scalars(select(FlowResult).where(FlowResult.publication_channel == channel)).all() == []
    assert db.scalars(select(FlowResultAttempt).where(FlowResultAttempt.publication_channel == channel)).all() == []
    assert_macro_survives(db, state, run_id, channel=channel)


def test_research_initial_select_sql_failure_is_inside_savepoint(db, caplog):
    state, run_id = seed(db)
    persist_computed_macro(db, state, run_id)
    snapshot = freeze(db, state, run_id)
    db.execute(text("DROP TABLE flow_result_attempt"))
    nested_at_failure = []

    def observe_error(context):
        if "flow_result_attempt" in context.statement:
            nested_at_failure.append(db.in_nested_transaction())

    event.listen(db.get_bind(), "handle_error", observe_error)
    try:
        publish_macro_research(db, snapshot, "report:sql-read-failure")
    finally:
        event.remove(db.get_bind(), "handle_error", observe_error)
    assert nested_at_failure == [True]
    assert "no such table: flow_result_attempt" in caplog.text
    assert_macro_survives(db, state, run_id, channel="research")


@pytest.mark.parametrize("invalid", ["unpersisted", "changed_facts", "wrong_run", "corrupt_hash"])
def test_research_identity_rejection_precedes_optional_flow(db, invalid):
    state, run_id = seed(db)
    persist_computed_macro(db, state, run_id)
    snapshot = freeze(db, state, run_id)
    if invalid == "unpersisted":
        snapshot["snapshot_id"] = "not-registered"
    elif invalid == "changed_facts":
        snapshot["macro"]["data"]["as_of"] = "2026-10-30"
    elif invalid == "wrong_run":
        other_run = str(uuid4())
        db.add(TaskRun(id=UUID(other_run), name="other", task_type="premarket",
                       status=TaskStatus.success, started_at=NOW, trade_date=state.as_of))
        snapshot["run_id"] = other_run
        row = db.scalar(select(AnalysisSnapshot))
        row.run_id = other_run
    else:
        db.scalar(select(AnalysisSnapshot)).payload_sha256 = "0" * 64
    db.flush()
    with pytest.raises(ValueError, match="research macro"):
        publish_macro_research(db, snapshot, "report:invalid")
    assert db.scalars(select(FlowResultAttempt).where(FlowResultAttempt.publication_channel == "research")).all() == []
    assert db.scalars(select(MacroPublication).where(MacroPublication.channel == "research")).all() == []


def test_current_failed_attempt_blocks_old_flow_for_same_run(db):
    state, run_id = seed(db)
    persist_computed_macro(db, state, run_id)
    assert state.flow_result_ids["official_etf"]
    record_flow_attempt(
        db, flow_kind="official_etf", semantic_key="official_spdr_gld",
        parent_macro_result_id=state.typed_result_id, execution_run_id=run_id,
        publication_channel="market", status="failed", reason="synthetic_retry_failure",
    )
    db.commit()
    view = get_latest_flow_view(db, flow_kind="official_etf", as_of=datetime.now(UTC))
    assert view["status"] == "unavailable"
    assert view["reason"] == "flow_result_unavailable"


def test_assembled_api_serves_persisted_flow(db, monkeypatch):
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from database.models.engine import get_db

    state, run_id = seed(db)
    persist_computed_macro(db, state, run_id)
    db.commit()
    engine = db.get_bind()

    def read_session():
        with Session(engine) as reader:
            yield reader

    monkeypatch.setitem(app.dependency_overrides, get_db, read_session)
    client = TestClient(app)
    query = {"flow_kind": "official_etf", "macro_result_id": state.typed_result_id}
    assert client.get("/api/market/flows/latest", params=query).status_code == 404
    assert client.get("/api/market/flows/history", params={"flow_kind": "official_etf"}).status_code == 404

    from apps.api.services.flow_read_model_service import get_latest_flow_view

    latest = get_latest_flow_view(
        db,
        flow_kind="official_etf",
        as_of=datetime.now(UTC).isoformat(),
        publication_channel="market",
        macro_result_id=state.typed_result_id,
    )
    assert latest["result_id"] == state.flow_result_ids["official_etf"]

    history = get_flow_history_view(db, flow_kind="official_etf")
    assert history["items"][0]["result_id"] == state.flow_result_ids["official_etf"]
    funds = client.get("/api/market/funds/summary")
    assert funds.status_code == 200
    assert funds.json()["etf"]["history"][0]["holdings_tonnes"] == history["items"][0]["official_etf"]["gold_holdings_tonnes"]
