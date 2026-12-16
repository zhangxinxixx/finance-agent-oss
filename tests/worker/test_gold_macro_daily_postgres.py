"""Native PostgreSQL failures, isolated schemas and synthetic model responses."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from database.models.analysis import AnalysisSnapshot, ensure_analysis_tables
from database.models.report import ReportItem, ensure_report_tables
from database.models.task import TaskRun, TaskStep, ensure_task_tables
from database.queries.analysis import _sha256_hex
from tests.analysis.test_input_validation import row as macro_row
from tests.analysis.test_report_continuity import register
from tests.dagster_finance.test_gold_macro_noon import run, seed
from tests.worker.test_gold_macro_daily_delivery import model_stub

pytestmark = pytest.mark.integration


@pytest.fixture
def postgres(tmp_path, monkeypatch):
    value = os.getenv('ANALYSIS_MEMORY_POSTGRES_URL')
    if not value:
        pytest.skip('ANALYSIS_MEMORY_POSTGRES_URL is required for native cancellation checks')
    url = make_url(value)
    assert url.get_backend_name() == 'postgresql'
    schema = 'macro_daily_ci_' + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url.update_query_dict({'options': f'-csearch_path={schema}'}))
    from apps.llm.gateway import LLMGateway
    monkeypatch.setattr(LLMGateway, 'chat_sync', lambda *_a, **_k: pytest.fail('real model forbidden'))
    try:
        ensure_task_tables(engine)
        ensure_analysis_tables(engine)
        ensure_report_tables(engine)
        with Session(engine) as db:
            data = seed(db, tmp_path)
            (tmp_path/'raw/rates.json').write_text('{"value": 4.1}')
            rate = macro_row(source_refs=[{'source': 'fred', 'source_url': 'https://example.test/rates',
                'raw_path': 'raw/rates.json', 'retrieved_at': '2026-10-05T01:58:00+00:00'}])
            data['daily_research']['passport'] = [rate]
            snapshot = db.scalar(select(AnalysisSnapshot))
            snapshot.payload = deepcopy(data)
            snapshot.payload_sha256 = _sha256_hex(data)
            db.commit()
            yield db, tmp_path, engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def prior(db, root, *, legacy=False):
    item, _, body = register(db, root, name='qualified-prior', trade_date='2026-10-02',
                            family='gold_macro_daily_markdown', report_type='gold_macro_daily',
                            generated_at=datetime(2026, 10, 2, 2, tzinfo=timezone.utc))
    if legacy:
        item.report_metadata = {k: v for k, v in item.report_metadata.items() if k != 'analysis_cutoff'}
        register(db, root, name='older-valid', trade_date='2026-10-03',
                 generated_at=datetime(2026, 10, 3, 13, tzinfo=timezone.utc))
    db.commit()
    return body


@contextmanager
def cancel_lookup(db, engine, table, *, disconnect=False):
    """Cancel the actual lookup statement while it sleeps on its own backend."""
    evidence, threads = {}, []
    stop = Event()

    def before(conn, _cursor, statement, parameters, _context, _many):
        if evidence:
            if statement.lower().startswith('update task_runs'):
                evidence.setdefault('task_save_pid', conn.connection.driver_connection.get_backend_pid())
            return statement, parameters
        if f'from {table}' not in statement.lower():
            return statement, parameters
        if table == 'analysis_snapshots' and 'analysis_snapshots.snapshot_id =' not in statement.lower():
            return statement, parameters
        if conn is db.connection():
            # Manual runs look up their own snapshot on the task connection first.
            return statement, parameters
        evidence['prior_pid'] = conn.connection.driver_connection.get_backend_pid()
        evidence['task_pid'] = db.connection().connection.driver_connection.get_backend_pid()
        # The claim must already be durable before the optional lookup fails.
        with engine.connect() as observer:
            evidence['claimed'] = observer.scalar(text("SELECT status FROM task_runs"))

        def cancel():
            try:
                with engine.connect() as controller:
                    deadline = monotonic() + 5
                    while monotonic() < deadline and not stop.is_set():
                        active = controller.scalar(text(
                            "SELECT pid FROM pg_stat_activity WHERE pid=:pid "
                            "AND state='active' AND wait_event='PgSleep' "
                            "AND query LIKE '%macro_prior_cancel%'"), {'pid': evidence['prior_pid']})
                        if active:
                            evidence['cancelled'] = controller.scalar(
                                text('SELECT pg_terminate_backend(:pid)' if disconnect else 'SELECT pg_cancel_backend(:pid)'),
                                {'pid': active})
                            return
                        controller.rollback()  # refresh the activity snapshot
                        stop.wait(0.01)
                    evidence['cancel_error'] = 'lookup did not enter pg_sleep'
            except Exception as exc:
                evidence['cancel_error'] = repr(exc)

        thread = Thread(target=cancel, daemon=True)
        threads.append(thread)
        thread.start()
        return 'SELECT pg_sleep(10) /* macro_prior_cancel */', ()

    def error(context):
        evidence.setdefault('sqlstate', getattr(context.original_exception, 'pgcode', None))
        evidence.setdefault('disconnected', context.is_disconnect)

    event.listen(engine, 'before_cursor_execute', before, retval=True)
    event.listen(engine, 'handle_error', error)
    try:
        yield evidence
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=6)
        event.remove(engine, 'before_cursor_execute', before)
        event.remove(engine, 'handle_error', error)


def assert_saved(db, engine, *, status, calls, expected_calls, report_count):
    assert len(calls) == expected_calls
    assert db.scalar(text('SELECT 1')) == 1
    with Session(engine) as observer:
        task, = observer.scalars(select(TaskRun)).all()
        step, = observer.scalars(select(TaskStep)).all()
        assert task.status.value == step.status.value == status
        assert len(observer.scalars(select(ReportItem).where(
            ReportItem.report_type == 'gold_macro_daily', ReportItem.trade_date == '2026-10-05')).all()) == report_count
        assert json.loads(step.output_json)['status'] == ('generated' if status == 'success' else 'blocked')


def manual_candidate(db, root, gateway, **kwargs):
    from tests.worker.test_macro_daily_runtime import manual
    snapshot = db.scalar(select(AnalysisSnapshot)).payload
    return manual(db, root, snapshot, gateway, **kwargs)


def frozen(result):
    return json.loads((Path(result['directory']) / 'structured_report.json').read_text())['analysis_input']


def test_qualified_prior_body_and_identity_reach_research(postgres):
    db, root, engine = postgres
    body = prior(db, root)
    calls = []
    result = run(db, root, model_stub(calls))
    assert result['status'] == 'generated'
    context = frozen(result)['prior_report_contexts']['contexts']['daily']
    assert context['body'] == body
    assert context['report_id'] == 'report-qualified-prior'
    assert context['snapshot_id'] == 'snapshot-qualified-prior'
    assert json.dumps(body, ensure_ascii=False) in calls[0]['messages'][-1]['content']
    assert_saved(db, engine, status='success', calls=calls, expected_calls=2, report_count=1)


@pytest.mark.parametrize('lookup,disconnect', [('report_items', False), ('analysis_snapshots', False), ('report_items', True)])
def test_cancelled_prior_preserves_task_transaction_and_never_repeats_inference(postgres, lookup, disconnect, record_property):
    db, root, engine = postgres
    prior(db, root, legacy=lookup == 'analysis_snapshots')
    calls, rollbacks = [], []
    event.listen(db, 'after_rollback', lambda _db: rollbacks.append(True))
    with cancel_lookup(db, engine, lookup, disconnect=disconnect) as evidence:
        result = manual_candidate(db, root, model_stub(calls))
    record_property('native_failure', json.dumps(evidence))
    record_property('synthetic_model_calls', len(calls))
    record_property('real_model_calls', 0)
    record_property('task_status', db.scalar(select(TaskRun)).status.value)
    record_property('step_status', db.scalar(select(TaskStep)).status.value)
    assert result['status'] == 'generated', result
    assert evidence['cancelled'] is True
    assert evidence['disconnected'] if disconnect else evidence['sqlstate'] == '57014'
    assert evidence['prior_pid'] != evidence['task_pid']
    assert evidence['task_save_pid'] == evidence['task_pid']
    assert evidence['claimed'] == 'running'
    assert not rollbacks
    snapshot = frozen(result)
    context = snapshot['prior_report_contexts']['contexts']['daily']
    assert context['failure_category'] == 'database_unavailable'
    expected = 'report_registry_unavailable' if lookup == 'report_items' else 'bound_analysis_snapshot_database_unavailable'
    assert context['reason_code'] == expected
    assert 'body' not in context
    assert context['details']['error_type'] == 'OperationalError'
    assert context['details']['sqlstate'] == evidence['sqlstate']
    assert snapshot['input_validation']['domains']['macro']['status'] in {'available', 'partial'}
    rate, = snapshot['daily_research']['passport']
    assert rate['symbol'] == 'US10Y' and rate['value'] == 4.1
    record_property('prior_context', json.dumps(context, ensure_ascii=False))
    assert any(v['status'] in {'available', 'partial'} for v in snapshot['input_validation']['domains'].values())
    assert_saved(db, engine, status='success', calls=calls, expected_calls=2, report_count=1)
    original = {p.name: p.read_bytes() for p in Path(result['directory']).iterdir()}
    assert manual_candidate(db, root, model_stub(calls))['reused'] is True
    assert len(calls) == 2
    assert original == {p.name: p.read_bytes() for p in Path(result['directory']).iterdir()}
    assert_saved(db, engine, status='success', calls=calls, expected_calls=2, report_count=1)


@pytest.mark.parametrize('failure', ['sql_programming', 'python_programming'])
@pytest.mark.parametrize('lookup', ['report_items', 'analysis_snapshots'])
def test_prior_programming_errors_block_without_model(postgres, failure, lookup):
    db, root, engine = postgres
    if lookup == 'analysis_snapshots':
        prior(db, root, legacy=True)
    calls = []

    def corrupt_query(_conn, _cursor, statement, parameters, _context, _many):
        if (f'from {lookup}' in statement.lower()
                and (lookup != 'analysis_snapshots' or 'analysis_snapshots.snapshot_id =' in statement.lower())):
            if failure == 'python_programming':
                raise RuntimeError('synthetic programming defect')
            return f'SELECT column_that_does_not_exist FROM {lookup}', ()
        return statement, parameters

    event.listen(engine, 'before_cursor_execute', corrupt_query, retval=True)
    try:
        result = run(db, root, model_stub(calls))
    finally:
        event.remove(engine, 'before_cursor_execute', corrupt_query)
    expected = 'worker_ProgrammingError' if failure == 'sql_programming' else 'worker_RuntimeError'
    assert result['reason'] == expected
    assert_saved(db, engine, status='blocked', calls=calls, expected_calls=0, report_count=0)


def test_cancelled_prior_does_not_authorize_model(postgres):
    db, root, engine = postgres
    with cancel_lookup(db, engine, 'report_items') as evidence:
        result = run(db, root, None)
    assert result['reason'] == 'noon_evidence_incomplete'
    assert result['missing_inputs'] == ['prior_daily', 'prior_weekly']
    assert evidence['sqlstate'] == '57014'
    assert_saved(db, engine, status='blocked', calls=[], expected_calls=0, report_count=0)


def test_cancelled_prior_keeps_review_gate(postgres):
    db, root, engine = postgres
    calls = []
    with cancel_lookup(db, engine, 'report_items'):
        result = manual_candidate(db, root, model_stub(calls, review='fail'))
    assert result['reason'] == 'research_not_eligible'
    assert_saved(db, engine, status='blocked', calls=calls, expected_calls=2, report_count=0)


def test_task_write_cancellation_still_blocks(postgres):
    db, root, engine = postgres
    calls, failures = [], []

    def cancel_write(conn, _cursor, statement, _params, _context, _many):
        if not failures and statement.lower().startswith('update task_runs'):
            failures.append(True)
            # Native cancellation on the task backend; it must never be treated
            # as an optional prior gap or allow a model call to start.
            conn.exec_driver_sql("SET LOCAL statement_timeout = '5ms'")
            conn.exec_driver_sql('SELECT pg_sleep(1)')

    event.listen(engine, 'before_cursor_execute', cancel_write)
    try:
        result = run(db, root, model_stub(calls))
    finally:
        event.remove(engine, 'before_cursor_execute', cancel_write)
    assert failures and result['reason'] == 'worker_OperationalError'
    assert_saved(db, engine, status='blocked', calls=calls, expected_calls=0, report_count=0)


def test_cancelled_prior_checkpoint_recovers_without_inference(postgres, monkeypatch):
    from apps.worker.pipelines import gold_macro_daily as pipeline
    db, root, engine = postgres
    calls = []
    writer = pipeline.complete_gold_macro_daily
    def interrupted(*_a, **_k):
        raise OSError('synthetic storage failure')
    monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', interrupted)
    with cancel_lookup(db, engine, 'report_items'):
        first = manual_candidate(db, root, model_stub(calls))
    assert first['reason'] == 'worker_OSError'
    assert db.scalar(select(TaskStep)).artifact_refs
    assert_saved(db, engine, status='blocked', calls=calls, expected_calls=2, report_count=0)
    monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', writer)
    recovered = manual_candidate(db, root, lambda **_: pytest.fail('checkpoint must not infer'), recover=True)
    assert recovered['status'] == 'generated' and recovered['recovered'] is True, recovered
    assert frozen(recovered)['prior_report_contexts']['contexts']['daily']['failure_category'] == 'database_unavailable'
    assert_saved(db, engine, status='success', calls=calls, expected_calls=2, report_count=1)


@pytest.mark.parametrize('phase', ['review_attempt', 'save'])
def test_manual_cancelled_prior_recovers_generation_or_save_without_repeating(postgres, monkeypatch, phase):
    from apps.worker.pipelines import gold_macro_daily as pipeline
    from apps.worker.pipelines import gold_macro_daily_scheduled as runtime
    from tests.worker.test_macro_daily_runtime import checkpoint, fail_checkpoint, manual
    db, root, engine = postgres
    snapshot = deepcopy(db.scalar(select(AnalysisSnapshot)).payload)
    calls = []
    if phase == 'save':
        writer = pipeline.complete_gold_macro_daily

        def interrupted(*_args, **_kwargs):
            raise OSError('synthetic save failure')

        monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', interrupted)
    else:
        writer = fail_checkpoint(monkeypatch, 'review_attempt')
    with cancel_lookup(db, engine, 'report_items') as evidence:
        first = manual(db, root, snapshot, model_stub(calls))
    assert evidence['sqlstate'] == '57014'
    assert evidence['prior_pid'] != evidence['task_pid']
    assert first['reason'] == 'worker_OSError'
    path, generation = checkpoint(db, 'generation')
    before = path.read_bytes()
    assert_saved(db, engine, status='blocked', calls=calls,
                 expected_calls=2 if phase == 'save' else 1, report_count=0)
    if phase == 'save':
        monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', writer)
    else:
        monkeypatch.setattr(runtime, 'write_immutable_artifact_bundle', writer)
    recovered = manual(db, root, snapshot, model_stub(calls), recover=True)
    assert recovered['status'] == 'generated' and recovered['recovered']
    assert path.read_bytes() == before and generation['generation']['response']['audit_id']
    assert frozen(recovered)['prior_report_contexts']['contexts']['daily']['failure_category'] == 'database_unavailable'
    assert_saved(db, engine, status='success', calls=calls, expected_calls=2, report_count=1)


def test_postgres_concurrent_manual_claim_is_unique(postgres):
    from tests.worker.test_macro_daily_runtime import concurrent_manual_claims
    db, root, engine = postgres
    snapshot = deepcopy(db.scalar(select(AnalysisSnapshot)).payload)
    db.rollback()
    calls = []
    results = concurrent_manual_claims(engine, root, snapshot, model_stub(calls))
    assert sorted(result['status'] for result in results) == ['blocked', 'generated']
    assert len({result['task_id'] for result in results}) == 1
    assert_saved(db, engine, status='success', calls=calls, expected_calls=2, report_count=1)
