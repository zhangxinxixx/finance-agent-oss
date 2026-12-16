"""Isolated persisted fixtures, never a production run or model invocation."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
from threading import Barrier
from uuid import UUID, uuid4

from alembic import command
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, event, inspect, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models import ResearchWorkbenchResult, ResearchWorkbenchResultBase
from database.models.analysis import AgentOutput, AnalysisSnapshot
from database.models.task import TaskRun, TaskStatus
from database.queries.research_workbench_results import (
    ResearchWorkbenchResultError,
    find_research_workbench_result,
    get_research_workbench_result,
    list_research_workbench_results,
    save_research_workbench_result,
)


DOMAIN_REVISION = "20261104_0032"
PARENT = "20261103_0030"
NOW = datetime(2026, 11, 4, 8, tzinfo=UTC)
DAY = date(2026, 11, 4)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def payload():
    markdown = "# 已存研究\n\n观察结果，不授予执行资格。\n"
    return {
        "schema_version": "research_workbench_result.v1", "default_view_id": "current", "status": "partial",
        "views": [{
            "view_id": "current", "label": "当前研究", "horizon_key": None, "horizon_label": None,
            "scenario_key": None, "scenario_label": None, "sections": {"summary": {"title": "已存观察"}},
            "focus_factor_ids": [], "factor_conclusion_ids": {}, "research_identity": None, "research_evidence": None,
        }],
        "fulltext": {"title": "研究正文", "markdown": markdown, "content_hash": sha256(markdown.encode()).hexdigest()},
        "reason_codes": ["fixture_evidence_unavailable"], "execution_allowed": False,
    }


@pytest.fixture
def store(tmp_path):
    url = f"sqlite:///{tmp_path / 'research-results.sqlite'}"
    engine = create_engine(url, connect_args={"timeout": 15})
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    config = build_alembic_config(url)
    command.upgrade(config, DOMAIN_REVISION)
    yield engine, config
    engine.dispose()


def seed(session, *, snapshot_id=None, run_id=None):
    snapshot_id = snapshot_id or f"saved-{uuid4()}"
    run_id = run_id or str(uuid4())
    core = {"snapshot_id": snapshot_id, "run_id": run_id, "asset": "XAUUSD", "trade_date": DAY.isoformat()}
    snapshot = AnalysisSnapshot(
        id=str(uuid4()), snapshot_id=snapshot_id, run_id=run_id, asset="XAUUSD", trade_date=DAY,
        snapshot_time=NOW, status="success", payload=core, payload_sha256=digest(core), artifact_path="not-read.json",
    )
    task = TaskRun(id=UUID(run_id), name="fixture",
                   status=TaskStatus.running, snapshot_id=snapshot_id, trade_date=DAY.isoformat())
    session.add_all([snapshot, task])
    session.flush()
    source_payload = {"summary": "实际已存输出", "snapshot_id": snapshot_id, "run_id": run_id}
    source = AgentOutput(
        id=str(uuid4()), snapshot_id=snapshot_id, analysis_snapshot_db_id=snapshot.id,
        run_id=run_id, asset="XAUUSD", trade_date=DAY, agent_name="selected_coordinator",
        module="coordinator", version="1.0", status="success", bias="unknown", confidence=0,
        payload=source_payload, payload_sha256=digest(source_payload),
    )
    session.add(source)
    session.flush()
    bindings = [{"agent_output_id": source.id, "agent_name": source.agent_name, "module": source.module,
                 "version": source.version, "payload_sha256": source.payload_sha256, "role": "selected_coordinator"}]
    return {"snapshot_id": snapshot_id, "run_id": run_id, "payload": payload(), "producer_version": "test.v1",
            "produced_at": NOW, "source_bindings": bindings}


def persist(store):
    engine, _ = store
    with Session(engine) as session:
        arguments = seed(session)
        row = save_research_workbench_result(session, **arguments)
        session.commit()
    return arguments, row.result_id


def assert_reason(reason, call):
    with pytest.raises(ResearchWorkbenchResultError) as error:
        call()
    assert error.value.reason == reason


def test_registered_single_head_real_upgrade_and_empty_roundtrip(store):
    from database.migrations.env import target_metadata

    engine, config = store
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == [get_repository_alembic_head()]
    assert script.get_revision(DOMAIN_REVISION).down_revision == PARENT
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == DOMAIN_REVISION
    columns = {item["name"] for item in inspect(engine).get_columns("research_workbench_results")}
    assert columns == set(ResearchWorkbenchResult.__table__.columns.keys())
    assert "research_workbench_results" in ResearchWorkbenchResultBase.metadata.tables
    assert any(metadata is ResearchWorkbenchResultBase.metadata for metadata in target_metadata)
    command.downgrade(config, PARENT)
    assert "research_workbench_results" not in inspect(engine).get_table_names()
    command.upgrade(config, DOMAIN_REVISION)
    assert "research_workbench_results" in inspect(engine).get_table_names()


def test_persistence_retry_and_exact_queries_without_commit(store):
    engine, _ = store
    with Session(engine) as writer:
        arguments = seed(writer)
        row = save_research_workbench_result(writer, **arguments)
        with Session(engine) as observer:
            assert get_research_workbench_result(observer, row.result_id) is None
        retry = save_research_workbench_result(writer, **deepcopy(arguments))
        assert retry.result_id == row.result_id and retry.content_hash == row.content_hash
        writer.commit()
    with Session(engine) as reader:
        saved = get_research_workbench_result(reader, row.result_id)
        assert saved.payload == arguments["payload"] and saved.produced_at == NOW
        assert saved.snapshot_content_hash == digest({"snapshot_id": arguments["snapshot_id"],
            "run_id": arguments["run_id"], "asset": "XAUUSD", "trade_date": DAY.isoformat()})
        assert saved.execution_allowed is False
        assert find_research_workbench_result(reader, arguments["snapshot_id"]).result_id == row.result_id
        assert find_research_workbench_result(reader, arguments["snapshot_id"], str(uuid4())) is None
        assert [item.result_id for item in list_research_workbench_results(reader)] == [row.result_id]
        assert list_research_workbench_results(reader, asset="EURUSD") == []
        assert list_research_workbench_results(reader, snapshot_id="other") == []


@pytest.mark.parametrize("field", ["payload", "producer_version", "produced_at", "source_bindings"])
def test_immutable_conflict_preserves_caller_transaction(store, field):
    arguments, result_id = persist(store)
    changed = deepcopy(arguments)
    if field == "payload":
        changed[field]["reason_codes"].append("new_reason")
    elif field == "producer_version":
        changed[field] = "other.v1"
    elif field == "produced_at":
        changed[field] += timedelta(seconds=1)
    else:
        changed[field][0]["role"] = "other_selected_source"
    with Session(store[0]) as session:
        task = session.get(TaskRun, UUID(arguments["run_id"]))
        task.error_summary = "caller's unflushed edit"
        transaction = session.get_transaction()
        assert_reason("result_conflict", lambda: save_research_workbench_result(session, **changed))
        assert session.get_transaction() is transaction and transaction.is_active and session.is_modified(task)
        assert get_research_workbench_result(session, result_id).payload == arguments["payload"]
        session.commit()


def test_rollback_does_not_leave_committed_result(store):
    with Session(store[0]) as session:
        arguments = seed(session)
        result_id = save_research_workbench_result(session, **arguments).result_id
        session.rollback()
    with Session(store[0]) as reader:
        assert get_research_workbench_result(reader, result_id) is None


@pytest.mark.parametrize("change,reason", [
    ("snapshot_missing", "snapshot_missing"), ("snapshot_run", "snapshot_run_mismatch"),
    ("task_missing", "task_run_missing"), ("task_snapshot", "task_run_binding_mismatch"),
    ("task_date", "task_run_binding_mismatch"), ("snapshot_hash", "snapshot_hash_mismatch"),
    ("snapshot_identity", "snapshot_payload_identity_mismatch"), ("source_missing", "source_output_missing"),
    ("snapshot_rehashed", "result_snapshot_binding_mismatch"),
    ("source_parent", "source_output_binding_mismatch"), ("source_run", "source_output_binding_mismatch"),
    ("source_asset", "source_output_binding_mismatch"), ("source_date", "source_output_binding_mismatch"),
    ("source_module", "source_output_binding_mismatch"), ("source_version", "source_output_binding_mismatch"),
    ("source_agent", "source_output_binding_mismatch"), ("source_hash", "source_output_hash_mismatch"),
    ("source_rehashed", "source_output_hash_mismatch"), ("source_purged", "source_output_purged"),
    ("source_identity", "source_payload_identity_mismatch"),
    ("source_purged_status", "source_output_purged"),
])
def test_parent_source_failures_on_save_and_reread(store, change, reason):
    arguments, result_id = persist(store)
    engine = store[0]
    with Session(engine) as session:
        # Prime ORM identities before SQL tampering; DAO must not trust cache.
        source = session.get(AgentOutput, arguments["source_bindings"][0]["agent_output_id"])
        snapshot = session.scalar(select(AnalysisSnapshot))
        task = session.scalar(select(TaskRun))
        if change == "snapshot_missing":
            # Do not break FK protection to fabricate a missing parent.
            changed = dict(arguments, snapshot_id="does-not-exist")
            assert_reason(reason, lambda: save_research_workbench_result(session, **changed))
            return
        if change == "task_missing":
            session.execute(TaskRun.__table__.delete().where(TaskRun.id == task.id))
        elif change.startswith("task_"):
            field = "snapshot_id" if change == "task_snapshot" else "trade_date"
            session.execute(update(TaskRun).values(**{field: "wrong"}).execution_options(synchronize_session=False))
        elif change.startswith("snapshot_"):
            values = {"run_id": str(uuid4())} if change == "snapshot_run" else {"payload_sha256": "f" * 64}
            if change == "snapshot_identity":
                body = dict(snapshot.payload, run_id=str(uuid4()))
                values = {"payload": body, "payload_sha256": digest(body)}
            elif change == "snapshot_rehashed":
                body = dict(snapshot.payload, summary="rewritten parent")
                values = {"payload": body, "payload_sha256": digest(body)}
            session.execute(update(AnalysisSnapshot).values(**values).execution_options(synchronize_session=False))
        elif change == "source_missing":
            session.execute(AgentOutput.__table__.delete().where(AgentOutput.id == source.id))
        else:
            values = {
                "source_parent": {"analysis_snapshot_db_id": None}, "source_run": {"run_id": str(uuid4())},
                "source_asset": {"asset": "OTHER"}, "source_date": {"trade_date": date(2026, 11, 3)},
                "source_module": {"module": "unselected"}, "source_version": {"version": "2.0"},
                "source_agent": {"agent_name": "coordinator"}, "source_hash": {"payload_sha256": "0" * 64},
                "source_rehashed": {"payload": {"changed": True}, "payload_sha256": digest({"changed": True})},
                "source_purged": {"payload": {"output_cleanup": {"schema_version": 1, "status": "purged"}}},
                "source_purged_status": {"status": "PURGED"},
                "source_identity": {"payload": dict(source.payload, snapshot_id="other"),
                                    "payload_sha256": digest(dict(source.payload, snapshot_id="other"))},
            }[change]
            if change == "source_identity":
                arguments["source_bindings"][0]["payload_sha256"] = values["payload_sha256"]
            session.execute(update(AgentOutput).values(**values).execution_options(synchronize_session=False))
        if change != "source_identity":
            assert_reason(reason, lambda: get_research_workbench_result(session, result_id))
        else:
            # The old saved result still points at the original hash.
            assert_reason("source_output_hash_mismatch", lambda: get_research_workbench_result(session, result_id))
        assert_reason(reason, lambda: save_research_workbench_result(session, **arguments))


@pytest.mark.parametrize("change,reason", [
    ("duplicate_view", "duplicate_view_id"), ("no_default", "default_view_missing"),
    ("no_views", "views_invalid"), ("many_views", "views_invalid"),
    ("fulltext_hash", "fulltext_hash_mismatch"), ("raw_context", "payload_invalid"),
    ("execution", "payload_contract_invalid"), ("bad_status", "payload_status_invalid"),
    ("section_schema", "view_contract_invalid"), ("factor", "factor_binding_invalid"),
    ("conclusion", "factor_evidence_missing"), ("no_sources", "source_bindings_missing"),
    ("duplicate_source", "duplicate_source_binding"), ("naive_time", "produced_at_invalid"),
    ("producer_whitespace", "producer_version_invalid"), ("nan", "invalid_json"),
])
def test_payload_and_input_contract_failures(store, change, reason):
    with Session(store[0]) as session:
        arguments = seed(session)
        body = arguments["payload"]
        if change == "duplicate_view":
            body["views"].append(deepcopy(body["views"][0]))
        elif change == "no_default":
            body["default_view_id"] = "missing"
        elif change == "no_views":
            body["views"] = []
        elif change == "many_views":
            body["views"] *= 17
        elif change == "fulltext_hash":
            body["fulltext"]["content_hash"] = "0" * 64
        elif change == "raw_context":
            body["raw_context"] = {"not": "allowed"}
        elif change == "execution":
            body["execution_allowed"] = True
        elif change == "bad_status":
            body["status"] = "success"
        elif change == "section_schema":
            body["views"][0]["sections"] = {"unknown_field": "text"}
        elif change == "factor":
            body["views"][0]["focus_factor_ids"] = ["not_registered"]
        elif change == "conclusion":
            body["views"][0]["factor_conclusion_ids"] = {"usd": "missing"}
        elif change == "no_sources":
            arguments["source_bindings"] = None
        elif change == "duplicate_source":
            arguments["source_bindings"] *= 2
        elif change == "naive_time":
            arguments["produced_at"] = NOW.replace(tzinfo=None)
        elif change == "producer_whitespace":
            arguments["producer_version"] = " test.v1"
        elif change == "nan":
            body["views"][0]["sections"]["daily_comparison"] = {"value": float("nan")}
        assert_reason(reason, lambda: save_research_workbench_result(session, **arguments))
        assert session.scalar(select(ResearchWorkbenchResult.result_id)) is None


def test_select_only_pending_dirty_deleted_and_exception_never_rolls_back(store, monkeypatch):
    arguments, result_id = persist(store)
    engine = store[0]
    statements = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cur, statement, *_: statements.append(statement))
    with Session(engine) as caller:
        task = caller.get(TaskRun, UUID(arguments["run_id"]))
        task.error_summary = "pending mutation"
        pending = TaskRun(name="unflushed", status=TaskStatus.pending)
        caller.add(pending)
        with caller.no_autoflush:
            deleted = caller.get(AgentOutput, arguments["source_bindings"][0]["agent_output_id"])
        caller.delete(deleted)
        statements.clear()
        transaction = caller.get_transaction()
        with monkeypatch.context() as patch:
            patch.setattr(caller, "flush", lambda *_a, **_kw: pytest.fail("reader called flush"))
            patch.setattr(caller, "rollback", lambda *_a, **_kw: pytest.fail("reader called rollback"))
            patch.setattr(caller, "commit", lambda *_a, **_kw: pytest.fail("reader called commit"))
            assert get_research_workbench_result(caller, result_id)
            assert find_research_workbench_result(caller, arguments["snapshot_id"], arguments["run_id"])
            assert len(list_research_workbench_results(caller)) == 1
            assert get_research_workbench_result(caller, str(uuid4())) is None
            assert_reason("limit_invalid", lambda: list_research_workbench_results(caller, limit=101))
            assert_reason("limit_invalid", lambda: list_research_workbench_results(caller, limit=True))
        assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
        assert pending in caller.new and deleted in caller.deleted and task in caller.dirty
        assert caller.get_transaction() is transaction and transaction.is_active
        caller.rollback()
    with Session(engine) as caller:
        caller.add(TaskRun(name="survives-read-failure"))
        transaction = caller.get_transaction()
        # Actual SQL failure; DAO must propagate, not rollback the caller.
        with monkeypatch.context() as patch:
            import database.queries.research_workbench_results as dao
            patch.setattr(dao, "_one", lambda session, *_: session.execute(text("SELECT * FROM nonexistent_fixture")))
            with pytest.raises(OperationalError):
                get_research_workbench_result(caller, result_id)
        assert caller.get_transaction() is transaction and transaction.is_active
        caller.commit()


@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
def test_migrated_database_immutability_and_populated_downgrade(store, operation):
    _, result_id = persist(store)
    engine, config = store
    statement = ("UPDATE research_workbench_results SET status=status" if operation == "UPDATE"
                 else "DELETE FROM research_workbench_results")
    with pytest.raises(IntegrityError, match="immutable"):
        with engine.begin() as connection:
            connection.execute(text(statement))
    with pytest.raises(RuntimeError, match="research_workbench_results_downgrade_refused_populated"):
        command.downgrade(config, PARENT)
    with Session(engine) as session:
        assert get_research_workbench_result(session, result_id)
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == DOMAIN_REVISION


@pytest.mark.parametrize("conflict", [False, True])
def test_independent_sessions_concurrent_insert_and_retry(store, conflict):
    engine = store[0]
    with Session(engine) as session:
        arguments = seed(session)
        session.commit()
    start = Barrier(2)

    def worker(index):
        candidate = deepcopy(arguments)
        if conflict and index:
            candidate["payload"]["reason_codes"].append("competing-content")
        with Session(engine) as session:
            start.wait(timeout=10)
            try:
                row = save_research_workbench_result(session, **candidate)
                session.commit()
                return row.result_id
            except ResearchWorkbenchResultError as error:
                assert error.reason == "result_conflict"
                # A conflict is a domain error, not a failed SQL transaction.
                assert session.scalar(text("SELECT 1")) == 1
                session.commit()
                return error.reason

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(worker, range(2)))
    if conflict:
        assert outcomes.count("result_conflict") == 1
    else:
        assert outcomes[0] == outcomes[1]
    with Session(engine) as session:
        assert len(list_research_workbench_results(session)) == 1


def with_evidence(arguments):
    view = arguments["payload"]["views"][0]
    view["research_identity"] = {
        "snapshot_id": arguments["snapshot_id"], "run_id": arguments["run_id"], "trade_date": DAY.isoformat(),
        "key_level_validity": {"status": "unavailable"},
    }
    view["research_evidence"] = {
        "schema_version": "research_evidence.v1",
        "binding": {"snapshot_id": arguments["snapshot_id"], "run_id": arguments["run_id"],
                    "research_version": "fixture.v1", "rule_version": "fixture.v1", "scope": "XAUUSD",
                    "as_of": NOW.isoformat(), "valid_until": (NOW + timedelta(hours=1)).isoformat()},
        "status": "unknown",
        "evidence": [{"evidence_id": "fixture-evidence", "source_id": "fixture", "source_version": "v1"}],
        "conclusions": [{"conclusion_id": "fixture-conclusion", "impact_horizon": "day",
                         "dependencies": [{"evidence_id": "fixture-evidence", "requirement": "required"}]}],
    }
    view["factor_conclusion_ids"] = {"usd": "fixture-conclusion"}
    return view


@pytest.mark.parametrize("change,reason", [
    (None, None), ("identity", "research_identity_mismatch"), ("evidence_binding", "research_evidence_binding_mismatch"),
    ("evidence_schema", "view_contract_invalid"), ("missing_conclusion", "factor_conclusion_missing"),
])
def test_saved_identity_and_legal_evidence_collection(store, change, reason):
    with Session(store[0]) as session:
        arguments = seed(session)
        view = with_evidence(arguments)
        if change == "identity":
            view["research_identity"]["run_id"] = str(uuid4())
        elif change == "evidence_binding":
            view["research_evidence"]["binding"]["snapshot_id"] = "different"
        elif change == "evidence_schema":
            view["research_evidence"]["conclusions"][0]["dependencies"] = []
        elif change == "missing_conclusion":
            view["factor_conclusion_ids"]["usd"] = "missing"
        if reason:
            assert_reason(reason, lambda: save_research_workbench_result(session, **arguments))
        else:
            row = save_research_workbench_result(session, **arguments)
            session.commit()
            assert get_research_workbench_result(session, row.result_id).payload == arguments["payload"]


def test_list_valid_candidates_with_partial_failures_order_and_bound(store):
    arguments, older = persist(store)
    engine = store[0]
    with Session(engine) as session:
        newer_arguments = seed(session)
        newer_arguments["produced_at"] += timedelta(minutes=1)
        newer = save_research_workbench_result(session, **newer_arguments).result_id
        session.commit()
    with Session(engine) as session:
        assert [row.result_id for row in list_research_workbench_results(session)] == [newer, older]
        assert [row.result_id for row in list_research_workbench_results(session, limit=1)] == [newer]
        assert [row.result_id for row in list_research_workbench_results(
            session, snapshot_id=arguments["snapshot_id"])] == [older]
        session.execute(update(AgentOutput).where(
            AgentOutput.id == newer_arguments["source_bindings"][0]["agent_output_id"]
        ).values(payload_sha256="0" * 64))
        session.commit()
    with Session(engine) as session:
        rows = list_research_workbench_results(session)
        assert [row.result_id for row in rows] == [older]
        assert rows.reason_codes == ["source_output_hash_mismatch"]
        assert rows.rejected_results == [{"result_id": newer, "reason": "source_output_hash_mismatch"}]
        # The bound counts invalid candidates as well; it never scans unbounded history.
        rows = list_research_workbench_results(session, limit=1)
        assert rows == [] and rows.reason_codes == ["source_output_hash_mismatch"]


def test_direct_corrupt_insert_and_constraint_failures_are_never_served(store):
    _, result_id = persist(store)
    engine = store[0]
    table = ResearchWorkbenchResult.__table__
    with engine.begin() as connection:
        values = dict(connection.execute(select(table)).mappings().one())
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(table.insert().values(**dict(values, result_id=str(uuid4()))))
    for changed in ({"execution_allowed": True}, {"schema_version": "other.v1"}, {"status": "success"}):
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(table.insert().values(**dict(values, result_id=str(uuid4()),
                                                                snapshot_id="other", **changed)))
    bad_id = str(uuid4())
    with engine.begin() as connection:
        connection.execute(table.insert().values(**dict(values, result_id=bad_id, snapshot_id="corrupt")))
    with Session(engine) as session:
        assert_reason("result_hash_mismatch", lambda: get_research_workbench_result(session, bad_id))
        rows = list_research_workbench_results(session)
        assert [row.result_id for row in rows] == [result_id]
        assert rows.rejected_results == [{"result_id": bad_id, "reason": "result_hash_mismatch"}]


def test_save_never_flushes_other_objects_and_orm_rejects_mutation(store, monkeypatch):
    engine = store[0]
    with Session(engine) as session:
        arguments = seed(session)
        unrelated = TaskRun(name="unflushed-unrelated")
        session.add(unrelated)
        with monkeypatch.context() as patch:
            patch.setattr(session, "flush", lambda *_a, **_kw: pytest.fail("save flushed unrelated objects"))
            row = save_research_workbench_result(session, **arguments)
        assert unrelated in session.new
        session.commit()
    with Session(engine) as session:
        row = session.get(ResearchWorkbenchResult, row.result_id)
        row.status = "ready"
        with pytest.raises(ValueError, match="research_workbench_result_immutable"):
            session.flush()
        session.rollback()
        row = session.get(ResearchWorkbenchResult, row.result_id)
        session.delete(row)
        with pytest.raises(ValueError, match="research_workbench_result_immutable"):
            session.flush()


@pytest.mark.parametrize("status", ["ready", "partial", "blocked"])
def test_explicit_multiple_views_nullable_fulltext_and_status(store, status):
    with Session(store[0]) as session:
        arguments = seed(session)
        body = arguments["payload"]
        body["status"] = status
        body["fulltext"] = None
        day = deepcopy(body["views"][0])
        day.update(view_id="saved-day", label="已存日内研究", horizon_key="day", horizon_label="日内")
        body["views"].append(day)
        body["default_view_id"] = "saved-day"
        row = save_research_workbench_result(session, **arguments)
        session.commit()
        saved = get_research_workbench_result(session, row.result_id)
        assert saved.payload == body and saved.status == status
        assert saved.payload["views"][0]["horizon_key"] is None


@pytest.mark.parametrize("field", ["agent_name", "module", "version"])
def test_registered_source_payload_identity_cannot_disagree_with_row(store, field):
    engine, _ = store
    with Session(engine) as session:
        args = seed(session)
        source = session.get(AgentOutput, args['source_bindings'][0]['agent_output_id'])
        source.payload = {**source.payload, field: 'different-identity'}
        source.payload_sha256 = digest(source.payload)
        args['source_bindings'][0]['payload_sha256'] = source.payload_sha256
        session.commit()
        assert_reason('source_payload_identity_mismatch', lambda: save_research_workbench_result(session, **args))
        assert session.scalar(select(ResearchWorkbenchResult)) is None
