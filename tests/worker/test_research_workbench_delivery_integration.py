"""Actual producer + immutable store, using isolated SQLite/PostgreSQL only."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import logging
import os
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

from alembic import command
import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from apps.worker.db_persistence import db_persist_agent_outputs, db_persist_analysis_snapshot, ResearchWorkbenchSourceConflict
from apps.worker.research_workbench_persistence import db_persist_research_workbench
from database.migrations.runtime import build_alembic_config
from database.models.analysis import AgentOutput
from database.models.task import TaskRun, TaskStatus
from database.queries.research_workbench_results import get_research_workbench_result, find_research_workbench_result
from tests.worker.test_research_workbench_producer import _delivery


@pytest.fixture(params=['sqlite', 'postgresql'])
def delivery_engine(request, tmp_path):
    if request.param == 'sqlite':
        url = f'sqlite:///{tmp_path / "delivery.sqlite"}'
        engine = create_engine(url, connect_args={'timeout': 15})
        event.listen(engine, 'connect', lambda conn, _: conn.execute('PRAGMA foreign_keys=ON'))
        command.upgrade(build_alembic_config(url), 'head')
        try:
            yield engine
        finally:
            engine.dispose()
        return
    value = os.getenv('ANALYSIS_MEMORY_POSTGRES_URL')
    if not value:
        pytest.skip('explicit isolated PostgreSQL URL required')
    url = make_url(value)
    assert url.get_backend_name() == 'postgresql'
    assert url.port != 55432, 'protected runtime is never a test target'
    schema = f'research_delivery_test_{uuid4().hex}'
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    target = url.update_query_dict({'options': f'-csearch_path={schema}'}, append=False)
    engine = create_engine(target)
    try:
        command.upgrade(build_alembic_config(target.render_as_string(hide_password=False)), 'head')
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


def prepare(engine, tmp_path):
    run_id = str(uuid4())
    snapshot, outputs = _delivery(run_id)
    snapshot['input_snapshot_ids'] = {}
    with Session(engine) as db:
        db.add(TaskRun(id=UUID(run_id), name='offline-integration', status=TaskStatus.running,
                       snapshot_id=snapshot['snapshot_id'], trade_date=snapshot['trade_date']))
        db.commit()
        db_persist_analysis_snapshot(db, snapshot, tmp_path / 'not-read-snapshot.json')
    return snapshot, outputs


def test_real_producer_to_committed_store_is_idempotent(delivery_engine, tmp_path):
    snapshot, outputs = prepare(delivery_engine, tmp_path)
    with Session(delivery_engine) as db:
        db_persist_agent_outputs(db, snapshot, outputs['agents'], snapshot['run_id'])
        result = db_persist_research_workbench(db, snapshot, outputs)
        assert result['result_id']
        db.commit()
        again = db_persist_research_workbench(db, snapshot, deepcopy(outputs))
        assert again == result
        db.commit()
    with Session(delivery_engine) as reader:
        row = get_research_workbench_result(reader, result['result_id'])
        assert row.payload['fulltext']['markdown'] == outputs['markdown']
        assert row.payload['views'][0]['sections']['summary']['title'] == outputs['research_assessment']['summary']
        assert row.payload['execution_allowed'] is False
        assert {binding['role'] for binding in row.source_bindings} == {'selected_coordinator', 'report_renderer'}
        assert find_research_workbench_result(reader, snapshot['snapshot_id'], snapshot['run_id']).result_id == row.result_id


def test_concurrent_first_registration_cannot_overwrite_attested_sources(delivery_engine, tmp_path):
    snapshot, first = prepare(delivery_engine, tmp_path)
    second = deepcopy(first)
    second['markdown'] += '\n另一个输出，必须使用新 run。\n'
    renderer = second['agents']['report_render_agent']
    inputs = deepcopy(renderer.input_payload)
    inputs['research_workbench_source']['markdown'] = second['markdown']
    second['agents']['report_render_agent'] = renderer.model_copy(update={'input_payload': inputs})
    barrier = Barrier(2)

    def write(outputs):
        with Session(delivery_engine) as db:
            barrier.wait(timeout=15)
            try:
                db_persist_agent_outputs(db, snapshot, outputs['agents'], snapshot['run_id'])
                result = db_persist_research_workbench(db, snapshot, outputs)
                db.commit()
                return 'saved', result['result_id'], outputs['markdown']
            except ResearchWorkbenchSourceConflict:
                db.rollback()
                return 'conflict', None, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(write, [first, second]))
    assert sorted(answer[0] for answer in answers) == ['conflict', 'saved']
    winner = next(answer for answer in answers if answer[0] == 'saved')
    with Session(delivery_engine) as db:
        row = get_research_workbench_result(db, winner[1])
        assert row.payload['fulltext']['markdown'] == winner[2]
        renderer = db.scalar(select(AgentOutput).where(AgentOutput.run_id == snapshot['run_id'], AgentOutput.module == 'report_render'))
        assert renderer.payload['input_payload']['research_workbench_source']['markdown'] == winner[2]


def test_dagster_uses_same_actual_sink_for_observation(delivery_engine, tmp_path, monkeypatch):
    from dagster_finance.ops.agents import _persist_canonical_composite_outputs
    import apps.worker.artifact_registration as artifacts
    import apps.worker.report_registry_sink as reports
    snapshot, outputs = prepare(delivery_engine, tmp_path)
    outputs['agent_loop_decision'] = {'publish_allowed': False}
    # File/report registration is unrelated here; the producer and DAO are real.
    monkeypatch.setattr(artifacts, 'register_composite_output_artifacts', lambda *a, **k: None)
    monkeypatch.setattr(reports, 'register_composite_report_registry_entries', lambda *a, **k: None)
    with Session(delivery_engine) as db:
        context = SimpleNamespace(run_id=snapshot['run_id'], resources=SimpleNamespace(db_session=db), log=logging.getLogger('delivery-test'))
        _persist_canonical_composite_outputs(context=context, snapshot=snapshot, composite_outputs=outputs)
        result_id = outputs['research_workbench_persistence']['result_id']
        assert result_id
    with Session(delivery_engine) as db:
        assert get_research_workbench_result(db, result_id).payload['fulltext']['markdown'] == outputs['markdown']


def test_actual_api_reads_committed_producer_result_on_both_engines(delivery_engine, tmp_path):
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from database.models.engine import get_db
    from tests.api.test_research_workbench_delivery import persist
    ids, outputs = persist(delivery_engine, tmp_path)
    def dependency():
        with Session(delivery_engine) as session:
            yield session
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = dependency
    try:
        client = TestClient(app)
        base = '/api/research/workbench'
        detail = client.get(base, params={'mode': 'frozen_research', **ids})
        catalog = client.get(base + '/versions')
        fulltext = client.get(base + '/fulltext', params=ids)
        assert (detail.status_code, catalog.status_code, fulltext.status_code) == (200, 200, 200)
        assert detail.json()['delivery']['result_id'] == ids['result_id']
        assert any(item['result_id'] == ids['result_id'] for item in catalog.json()['items'])
        assert fulltext.json()['markdown'] == outputs['markdown']
        assert fulltext.json()['execution_allowed'] is False
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
