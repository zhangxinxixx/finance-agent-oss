"""Real producer → migrated temporary SQLite → actual FastAPI GET acceptance."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from apps.api.services import research_workbench_service as service
from apps.worker.db_persistence import db_persist_agent_outputs, db_persist_analysis_snapshot
from apps.worker.research_workbench_persistence import db_persist_research_workbench
from database.models.analysis import AgentOutput
from database.models.engine import get_db
from database.models.research_workbench_results import ResearchWorkbenchResult
from database.models.task import TaskRun, TaskStatus
from database.queries.research_workbench_results import _content_hash
from tests.api.test_research_workbench_api import store as store, client as client, _http_client
from tests.worker.test_research_workbench_producer import _delivery


BASE = "/api/research/workbench"


def persist(store, tmp_path, *, task_status=TaskStatus.success, future=None, extra_view=None,
            with_evidence=False, markdown=None):
    run_id = str(uuid4())
    snapshot, outputs = _delivery(run_id)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=2)
    produced_at = now - timedelta(hours=1)
    if future == "as_of":
        cutoff, produced_at = now + timedelta(hours=1), now + timedelta(hours=2)
    elif future == "produced_at":
        produced_at = now + timedelta(hours=1)
    snapshot.update(snapshot_time=cutoff.isoformat(), trade_date=cutoff.date().isoformat(), input_snapshot_ids={})
    # A legal frozen envelope, including deliberate legacy prose which must not
    # fill an unavailable exact delivery or qualify a source without evidence.
    snapshot["research_workbench"] = {"sections": {"summary": {"title": "legacy must not replace selected delivery"}}}
    selected = outputs["selected_coordinator"]
    if markdown is not None:
        outputs["markdown"] = markdown
    saved = {}
    if extra_view:
        saved["views"] = [extra_view]
    if with_evidence:
        from apps.api.services.research_identity import build_research_identity
        from tests.api.test_research_evidence_contract import _collection
        identity = build_research_identity(report_id=None, run_id=run_id, snapshot_id=snapshot["snapshot_id"],
            trade_date=snapshot["trade_date"], snapshot=snapshot, now=now)
        identity.update(scope="xauusd-daily", rule_version="rules.v1", consumed_version="unproven-claim",
                        valid_until=(now + timedelta(days=1)).isoformat())
        evidence = _collection()
        evidence["binding"] = {k: identity[k] for k in (
            "run_id", "snapshot_id", "research_version", "rule_version", "scope", "as_of", "valid_until")}
        # This is an explicit source collection, not evidence inferred from prose.
        for item in evidence["evidence"]:
            item["available_at"] = cutoff.isoformat()
        saved.update(research_identity=identity, research_evidence=evidence,
                     factor_conclusion_ids={"real": "conclusion-rates"})
    selected = selected.model_copy(update={"input_payload": {"research_workbench": saved}})
    outputs["selected_coordinator"] = selected
    outputs["agents"][selected.agent_name] = selected
    outputs["produced_at"] = produced_at.isoformat()
    renderer = outputs["agents"]["report_render_agent"]
    renderer_inputs = deepcopy(renderer.input_payload)
    renderer_inputs["research_workbench_source"]["produced_at"] = produced_at.isoformat()
    renderer_inputs["research_workbench_source"]["markdown"] = outputs["markdown"]
    outputs["agents"]["report_render_agent"] = renderer.model_copy(update={"input_payload": renderer_inputs})
    # A non-published observation can still be read; no publish or execution grant.
    outputs["agent_loop_decision"] = {"publish_allowed": False}
    with Session(store) as session:
        session.add(TaskRun(id=UUID(run_id), name="offline-http", status=TaskStatus.running,
                            snapshot_id=snapshot["snapshot_id"], trade_date=snapshot["trade_date"]))
        session.commit()
        db_persist_analysis_snapshot(session, snapshot, tmp_path / "never-read.json")
        db_persist_agent_outputs(session, snapshot, outputs["agents"], run_id)
        outcome = db_persist_research_workbench(session, snapshot, outputs)
        session.commit()
        session.get(TaskRun, UUID(run_id)).status = task_status
        session.commit()
    return dict(result_id=outcome["result_id"], snapshot_id=snapshot["snapshot_id"], run_id=run_id,
                view_id="current"), outputs


def frozen(ids):
    return {"mode": "frozen_research", **ids}


def get_three(client, ids):
    return [client.get(BASE, params=frozen(ids)), client.get(BASE + "/versions"),
            client.get(BASE + "/fulltext", params=ids)]


def test_actual_producer_to_three_http_reads_and_explicit_views(client, store, tmp_path):
    view = {"view_id": "source-alt", "label": "来源明确视角", "horizon_key": "source-window",
            "horizon_label": "来源窗口", "sections": {"summary": {"title": "独立已存视角"}}}
    ids, outputs = persist(store, tmp_path, extra_view=view,
                           markdown="# 原始报告\r\n\r\n原始 UTF8 中文，尾随空格。  \r\n")
    summary, catalog, fulltext = get_three(client, ids)
    assert [r.status_code for r in (summary, catalog, fulltext)] == [200, 200, 200]
    body, versions, full = summary.json(), catalog.json(), fulltext.json()
    assert body["sections"]["summary"]["title"] == outputs["research_assessment"]["summary"]
    assert body["sections"]["causal_chain"] and body["sections"]["counterevidence"]
    assert body["status"] == "partial" and body["identity"]["research_identity"] is None
    assert len(versions["items"]) == 1 and versions["status"] == "available"
    item = versions["items"][0]
    assert item["result_id"] == ids["result_id"]
    assert item["views"] == body["delivery"]["views"]
    assert [v["view_id"] for v in item["views"]] == ["current", "source-alt"]
    assert all(item["views"][0][key] is None for key in ("horizon_key", "horizon_label", "scenario_key", "scenario_label"))
    assert body["identity"]["content_hash"] != body["delivery"]["content_hash"]
    assert full["identity"]["content_hash"] == item["content_hash"] == body["delivery"]["content_hash"]
    assert full["markdown"] == outputs["markdown"]
    assert full["content_hash"] == sha256(outputs["markdown"].encode("utf-8")).hexdigest()
    assert full["content_hash"] == body["delivery"]["fulltext"]["content_hash"]
    assert full["status"] == "available" and item["fulltext_available"] is True
    assert all(f["impact_label"] == "unknown" and f["consumption_status"] == "unknown" for f in body["factors"])
    for response in (body, versions, full):
        assert response["execution_allowed"] is False
    # Frontend changes view by exact result/view, without snapshot or latest.
    alternate = client.get(BASE, params={"mode": "frozen_research", "result_id": ids["result_id"], "view_id": "source-alt"})
    assert alternate.status_code == 200, alternate.text
    assert alternate.json()["sections"]["summary"]["title"] == "独立已存视角"
    assert alternate.json()["identity"]["view_id"] == "source-alt"
    # Snapshot/run compatibility now resolves the immutable delivery.
    legacy = client.get(BASE, params={"mode": "frozen_research", "snapshot_id": ids["snapshot_id"], "run_id": ids["run_id"]})
    assert legacy.json()["delivery"]["result_id"] == ids["result_id"]
    assert client.get(BASE).json()["delivery"] is None


@pytest.mark.parametrize("field", ["snapshot_id", "run_id", "view_id"])
def test_wrong_tuple_or_late_view_cannot_fall_back(client, store, tmp_path, field):
    ids, _ = persist(store, tmp_path)
    wrong = {**ids, field: str(uuid4())}
    for response in (client.get(BASE, params=frozen(wrong)), client.get(BASE + "/fulltext", params=wrong)):
        assert response.status_code == 409, response.text
    if field == "run_id":
        response = client.get(BASE, params={"mode": "frozen_research", "snapshot_id": ids["snapshot_id"], "run_id": wrong["run_id"]})
        assert response.status_code == 409  # No same-snapshot legacy escape.
        assert client.get(BASE, params={"mode": "frozen_research", "snapshot_id": ids["snapshot_id"],
            "run_id": wrong["run_id"], "view_id": "current"}).status_code == 409


def test_each_result_has_only_its_explicit_views(client, store, tmp_path):
    first, _ = persist(store, tmp_path, extra_view={"view_id": "only-first", "label": "第一版视角", "sections": {}})
    second, _ = persist(store, tmp_path)
    assert client.get(BASE, params=frozen({**first, "view_id": "only-first"})).status_code == 200
    assert client.get(BASE, params=frozen({**second, "view_id": "only-first"})).status_code == 409
    assert client.get(BASE + "/fulltext", params={**second, "view_id": "only-first"}).status_code == 409


@pytest.mark.parametrize("task_status", [TaskStatus.running, TaskStatus.failed, TaskStatus.partial_success])
def test_existing_result_does_not_prove_task_success(client, store, tmp_path, task_status):
    ids, _ = persist(store, tmp_path, task_status=task_status)
    summary, catalog, full = get_three(client, ids)
    assert all(r.status_code == 200 for r in (summary, catalog, full))
    assert summary.json()["status"] == "unavailable" and summary.json()["delivery"] is None
    assert summary.json()["sections"]["summary"] is None
    assert "research_not_completed" in summary.json()["reason_codes"]
    assert catalog.json()["items"] == [] and catalog.json()["status"] == "partial"
    assert full.json()["status"] == "unavailable" and full.json()["markdown"] is None
    legacy_request = client.get(BASE, params={"mode": "frozen_research", "snapshot_id": ids["snapshot_id"]})
    assert legacy_request.json()["status"] == "unavailable"


@pytest.mark.parametrize("future", ["as_of", "produced_at"])
def test_future_delivery_is_not_currently_readable(client, store, tmp_path, future):
    ids, _ = persist(store, tmp_path, future=future)
    summary, catalog, full = get_three(client, ids)
    assert all(r.status_code == 200 for r in (summary, catalog, full))
    assert summary.json()["status"] == "unavailable"
    assert "research_not_yet_available" in catalog.json()["reason_codes"]
    assert catalog.json()["items"] == []
    assert full.json()["status"] == "unavailable"


def test_qualified_source_evidence_is_projected_without_consumption_claim(client, store, tmp_path):
    ids, _ = persist(store, tmp_path, with_evidence=True)
    response = client.get(BASE, params=frozen(ids))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["evidence_projection"]["binding_status"] == "matched"
    assert body["identity"]["research_identity"]["consumed_version"] is None
    assert next(f for f in body["factors"] if f["id"] == "real")["impact_label"] == "bullish"
    assert all(f["consumption_status"] != "proven" for f in body["factors"])


def corrupt_result(store, result_id, *, fulltext=False, remove_fulltext=False, bad_identity=False):
    """Deliberate forensic corruption, isolated fixture only; never runtime data."""
    with store.begin() as connection:
        connection.exec_driver_sql("DROP TRIGGER research_workbench_results_immutable_update")
        values = dict(connection.execute(select(ResearchWorkbenchResult.__table__).where(
            ResearchWorkbenchResult.result_id == result_id)).mappings().one())
        if fulltext:
            values["payload"]["fulltext"]["markdown"] += "corruption"
        elif remove_fulltext:
            values["payload"]["fulltext"] = None
        elif bad_identity:
            values["payload"]["views"][0]["research_identity"]["binding"]["status"] = "unavailable"
        else:
            values["content_hash"] = "0" * 64
        if fulltext or remove_fulltext or bad_identity:
            values["content_hash"] = _content_hash(values)
        connection.execute(ResearchWorkbenchResult.__table__.update().where(
            ResearchWorkbenchResult.result_id == result_id).values(payload=values["payload"], content_hash=values["content_hash"]))


@pytest.mark.parametrize("damage", ["result", "fulltext", "source", "identity"])
def test_bad_record_does_not_hide_independent_valid_catalog_item(client, store, tmp_path, damage):
    bad, _ = persist(store, tmp_path, with_evidence=damage == "identity")
    good, _ = persist(store, tmp_path)
    if damage == "source":
        with Session(store) as session:
            source = session.scalar(select(AgentOutput).where(AgentOutput.run_id == bad["run_id"]))
            source.payload_sha256 = "0" * 64
            session.commit()
    else:
        corrupt_result(store, bad["result_id"], fulltext=damage == "fulltext", bad_identity=damage == "identity")
    summary, catalog, full = get_three(client, bad)
    assert summary.status_code == full.status_code == 409
    assert catalog.status_code == 200, catalog.text
    assert catalog.json()["status"] == "partial"
    assert [item["result_id"] for item in catalog.json()["items"]] == [good["result_id"]]
    assert catalog.json()["reason_codes"]
    if damage != "identity":
        assert "catalog_results_rejected" in catalog.json()["reason_codes"]
    assert client.get(BASE, params=frozen(good)).status_code == 200
    rejected_only = client.get(BASE + "/versions", params={"snapshot_id": bad["snapshot_id"]})
    assert rejected_only.json()["status"] == "partial" and rejected_only.json()["items"] == []


def test_saved_result_without_fulltext_returns_unavailable_with_verified_identity(client, store, tmp_path):
    ids, _ = persist(store, tmp_path)
    corrupt_result(store, ids["result_id"], remove_fulltext=True)
    summary, catalog, full = get_three(client, ids)
    assert all(r.status_code == 200 for r in (summary, catalog, full))
    assert summary.json()["delivery"]["fulltext"]["available"] is False
    assert catalog.json()["items"][0]["fulltext_available"] is False
    assert full.json()["status"] == "unavailable"
    assert full.json()["identity"]["content_hash"] == catalog.json()["items"][0]["content_hash"]
    assert full.json()["markdown"] is full.json()["content_hash"] is None


def test_empty_and_exact_missing_do_not_borrow_other_records(client, store, tmp_path):
    assert client.get(BASE + "/versions").json()["status"] == "unavailable"
    ids, _ = persist(store, tmp_path)
    missing = {**ids, "result_id": str(uuid4())}
    summary, _, full = get_three(client, missing)
    assert summary.status_code == full.status_code == 200
    assert summary.json()["status"] == "unavailable" and summary.json()["sections"]["summary"] is None
    assert full.json()["status"] == "unavailable" and full.json()["identity"]["content_hash"] is None
    assert client.get(BASE + "/versions", params={"snapshot_id": "absent"}).json()["items"] == []


@pytest.mark.parametrize("url,params", [
    (BASE + "/versions", {"limit": 0}), (BASE + "/versions", {"limit": 51}),
    (BASE + "/versions", {"limit": "1.5"}), (BASE + "/versions", {"snapshot_id": " bad"}),
    (BASE + "/fulltext", {"result_id": "x"}),
    (BASE + "/fulltext", {"result_id": "x", "view_id": " bad"}),
    (BASE, {"mode": "observation", "result_id": "x"}),
    (BASE, {"mode": "frozen_research", "result_id": " x"}),
    (BASE, {"mode": "frozen_research", "view_id": "x"}),
])
def test_invalid_parameters_are_422(client, url, params):
    assert client.get(url, params=params).status_code == 422


def test_catalog_bounds_and_snapshot_filter(client, store, tmp_path):
    first, _ = persist(store, tmp_path)
    second, _ = persist(store, tmp_path)
    one = client.get(BASE + "/versions", params={"limit": 1})
    assert one.status_code == 200 and len(one.json()["items"]) == 1
    assert one.json()["items"][0]["result_id"] == second["result_id"]
    filtered = client.get(BASE + "/versions", params={"limit": 50, "snapshot_id": first["snapshot_id"]})
    assert filtered.status_code == 200
    assert [item["result_id"] for item in filtered.json()["items"]] == [first["result_id"]]


@pytest.mark.parametrize("table", ["research_workbench_results", "task_runs", "agent_outputs"])
def test_missing_schema_is_503_for_all_gets(client, store, tmp_path, table):
    ids, _ = persist(store, tmp_path)
    with store.begin() as connection:
        connection.exec_driver_sql(f"DROP TABLE {table}")
    for response in get_three(client, ids):
        assert response.status_code == 503, response.text
        assert response.json() == {"detail": {"reason": "database_unavailable"}}


@pytest.mark.parametrize("connection_bound", [False, True])
@pytest.mark.parametrize("schema_error", [False, True])
def test_http_uses_independent_committed_reader_without_touching_caller(store, tmp_path, connection_bound, schema_error):
    from apps.api.main import app
    ids, _ = persist(store, tmp_path)
    if schema_error:
        with store.begin() as connection:
            connection.exec_driver_sql("DROP TABLE research_workbench_results")
    connection = store.connect() if connection_bound else None
    caller = Session(connection if connection is not None else store)
    try:
        caller.execute(text("BEGIN"))
        caller.execute(text("UPDATE analysis_snapshots SET payload_sha256='uncommitted'"))
        task = caller.get(TaskRun, UUID(ids["run_id"]))
        task.error = "pending unrelated write"
        def forbidden(*_a, **_kw):
            pytest.fail("GET touched caller transaction")
        caller.flush = forbidden
        caller.commit = forbidden
        caller.rollback = forbidden
        app.dependency_overrides[get_db] = lambda: caller
        for response in get_three(_http_client(app), ids):
            assert response.status_code == (503 if schema_error else 200), response.text
            if not schema_error:
                assert response.json()["status"] in ("available", "partial")
        assert task in caller.dirty and caller.in_transaction()
        assert caller.scalar(text("SELECT payload_sha256 FROM analysis_snapshots")) == "uncommitted"
    finally:
        app.dependency_overrides.pop(get_db, None)
        caller.close()
        if connection is not None:
            connection.close()


def test_all_three_gets_are_select_only_and_never_produce_or_read_files(client, store, tmp_path, monkeypatch):
    ids, _ = persist(store, tmp_path)
    def forbidden(*_a, **_kw):
        pytest.fail("GET attempted file/model/producer/business side effect")
    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr("apps.worker.db_persistence.db_persist_agent_outputs", forbidden)
    monkeypatch.setattr("apps.worker.research_workbench_persistence.db_persist_research_workbench", forbidden)
    monkeypatch.setattr("apps.analysis.agents.research_synthesis._call_gateway", forbidden)
    monkeypatch.setattr(service, "_observation", forbidden)
    statements = []
    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)
    event.listen(Engine, "before_cursor_execute", capture)
    try:
        assert all(r.status_code == 200 for r in get_three(client, ids))
    finally:
        event.remove(Engine, "before_cursor_execute", capture)
    assert statements and all(sql.lstrip().upper().startswith("SELECT") for sql in statements)


@pytest.mark.parametrize("with_evidence", [False, True])
def test_real_http_responses_pass_existing_frontend_adapters(client, store, tmp_path, with_evidence):
    """Consume real HTTP DTOs with unchanged TS modules, never synthetic product data."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node required for optional frontend consumer contract check")
    root = Path(__file__).resolve().parents[2]
    probe = subprocess.run([node, "-e", "require.resolve('typescript', {paths: ['./apps/frontend-web/scripts']})"],
                           cwd=root, capture_output=True, text=True, timeout=10)
    if probe.returncode:
        pytest.skip("Installed frontend TypeScript dependencies required for consumer check")
    ids, _ = persist(store, tmp_path, with_evidence=with_evidence)
    summary, catalog, full = get_three(client, ids)
    assert all(r.status_code == 200 for r in (summary, catalog, full))
    code = """
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import { loader } from './apps/frontend-web/scripts/strategy-test-harness.mjs';
const payload = JSON.parse(readFileSync(0, 'utf8'));
const load = loader({'@/adapters/apiClient': {fetchJson() {throw new Error('network forbidden');}}},
  { crypto: webcrypto, TextEncoder, Uint8Array });
const adapter = load('@/adapters/researchWorkbench');
const catalog = adapter.normalizeResearchWorkbenchVersions(payload.catalog);
const v = catalog.items[0];
const selection = {mode: 'frozen_research', resultId: v.result_id, snapshotId: v.snapshot_id,
  runId: v.run_id, viewId: v.default_view_id};
const summary = adapter.normalizeResearchWorkbench(payload.summary, selection);
assert.equal(summary.sections.summary.title, payload.summary.sections.summary.title);
assert.equal(summary.delivery.content_hash, v.content_hash);
assert.ok(summary.delivery.fulltext.available);
const exact = {resultId: v.result_id, viewId: v.default_view_id, snapshotId: v.snapshot_id,
  runId: v.run_id, resultContentHash: v.content_hash,
  fulltextContentHash: summary.delivery.fulltext.content_hash};
const full = await adapter.normalizeResearchWorkbenchFulltext(payload.full, exact);
assert.equal(full.markdown, payload.full.markdown);
console.log('Actual producer/HTTP DTOs accepted by existing frontend adapters');
"""
    result = subprocess.run([node, "--input-type=module", "-e", code], cwd=root,
        input=json.dumps({"summary": summary.json(), "catalog": catalog.json(), "full": full.json()}),
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
