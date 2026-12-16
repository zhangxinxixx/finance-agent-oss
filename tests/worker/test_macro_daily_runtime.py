"""Tracked recovery with isolated registries, frozen inputs and synthetic calls."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Barrier, local

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from apps.worker.pipelines import gold_macro_daily_scheduled as runtime
from database.models.analysis import AnalysisSnapshot, ensure_analysis_tables
from database.models.report import ReportItem, ensure_report_tables
from database.models.task import TaskRun, TaskStatus, TaskStep, ensure_task_tables
from tests.dagster_finance.test_gold_macro_noon import NOON, run, seed
from tests.worker.test_gold_macro_daily_delivery import model_stub


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from apps.llm.gateway import LLMGateway
    monkeypatch.setattr(LLMGateway, 'chat_sync', lambda *_a, **_k: pytest.fail('real model forbidden'))
    engine = create_engine('sqlite:///' + str(tmp_path/'registry.sqlite'))
    ensure_task_tables(engine)
    ensure_analysis_tables(engine)
    ensure_report_tables(engine)
    with Session(engine) as db:
        yield db, tmp_path
    engine.dispose()


def manual(db, root, snapshot, gateway, **kwargs):
    return runtime.run_manual_gold_macro_daily(
        db, analysis_cutoff=snapshot['snapshot_time'], snapshot=snapshot, source_root=root,
        storage_root=root/'storage', prior_report_root=root, gateway=gateway, **kwargs)


def checkpoint(db, phase):
    refs = json.loads(db.scalar(select(TaskStep)).artifact_refs)
    ref = next(ref for ref in refs if ref.get('phase') == phase)
    path = Path(ref['file_path'])
    data = path.read_bytes()
    assert sha256(data).hexdigest() == ref['sha256']
    return path, json.loads(data)


def fail_checkpoint(monkeypatch, phase):
    writer = runtime.write_immutable_artifact_bundle

    def interrupted(items, **kwargs):
        if items[0].path.name == f'{phase}.json':
            raise OSError('synthetic checkpoint persistence failure')
        return writer(items, **kwargs)

    monkeypatch.setattr(runtime, 'write_immutable_artifact_bundle', interrupted)
    return writer


def test_manual_uses_actual_cutoff_and_never_forges_noon_registration(registry):
    db, root = registry
    snapshot = seed(db, root, received_after=True)
    row = db.scalar(select(AnalysisSnapshot))
    before = row.created_at, row.snapshot_time, row.payload_sha256, deepcopy(row.payload)
    assert run(db, root, lambda **_: pytest.fail('late noon'))['reason'] == 'no_timely_snapshot'
    calls = []
    result = manual(db, root, snapshot, model_stub(calls))
    assert result['status'] == 'generated' and len(calls) == 2
    assert result['analysis_cutoff'] == snapshot['snapshot_time']
    assert 'scheduled_for' not in result
    assert not result['publish_allowed'] and not result['execution_ready']
    tasks = db.scalars(select(TaskRun)).all()
    assert {task.task_type for task in tasks} == {'gold_macro_daily_noon', 'gold_macro_daily_manual'}
    assert len({task.id for task in tasks}) == 2
    assert before == (row.created_at, row.snapshot_time, row.payload_sha256, row.payload)
    equivalent_cutoff = datetime.fromisoformat(snapshot['snapshot_time']).astimezone(
        timezone(timedelta(hours=8)))
    reused = runtime.run_manual_gold_macro_daily(
        db, analysis_cutoff=equivalent_cutoff, snapshot=snapshot, source_root=root,
        storage_root=root/'storage', prior_report_root=root,
        gateway=lambda **_: pytest.fail('duplicate must not infer'))
    assert reused['task_id'] == result['task_id'] and reused['reused'] and reused['new_model_calls'] == 0
    report, = db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()
    assert report.report_metadata['publish_allowed'] is False


@pytest.mark.parametrize('cutoff,reason', [
    ('2026-10-05T03:59:00', 'analysis_cutoff_requires_timezone'),
    (NOON.isoformat(), 'manual_cutoff_must_match_frozen_snapshot'),
])
def test_manual_requires_explicit_matching_timezone_cutoff(registry, cutoff, reason):
    db, root = registry
    snapshot = seed(db, root)
    with pytest.raises(ValueError, match=reason):
        runtime.run_manual_gold_macro_daily(
            db, analysis_cutoff=cutoff, snapshot=snapshot, source_root=root,
            storage_root=root/'storage', prior_report_root=root,
            gateway=lambda **_: pytest.fail('invalid cutoff'))
    assert not db.scalars(select(TaskRun)).all()


@pytest.mark.parametrize('change,reason', [
    ('unregistered', 'manual_snapshot_not_registered'),
    ('changed_payload', 'snapshot_registry_identity_mismatch'),
    ('changed_registry', 'snapshot_registry_identity_mismatch'),
])
def test_manual_requires_frozen_registered_payload(registry, change, reason):
    db, root = registry
    snapshot = seed(db, root)
    if change == 'unregistered':
        snapshot['snapshot_id'] = 'unregistered'
    elif change == 'changed_payload':
        snapshot['run_id'] = 'different-frozen-run'
    else:
        db.scalar(select(AnalysisSnapshot)).payload_sha256 = '0' * 64
        db.commit()
    result = manual(db, root, snapshot, lambda **_: pytest.fail('unverified input'))
    assert result['reason'] == reason and result['new_model_calls'] == 0


def test_manual_identity_binds_roots_and_distinguishes_snapshots(registry):
    from database.queries.analysis import upsert_analysis_snapshot
    db, root = registry
    snapshot = seed(db, root)
    first = manual(db, root, snapshot, None)
    with pytest.raises(ValueError, match='manual_slot_binding_conflict'):
        manual(db, root/'changed-root', snapshot, None, recover=True)
    other = deepcopy(snapshot)
    other['snapshot_id'] = other['run_id'] = 'another-frozen-snapshot'
    upsert_analysis_snapshot(db, {**other, 'payload': other}, str(root/'other.json'))
    db.commit()
    second = manual(db, root, other, None)
    assert first['task_id'] != second['task_id']
    assert first['reason'] == second['reason'] == 'model_not_authorized'


def test_manual_reports_legacy_snapshot_contract_without_model_call(registry):
    from database.queries.analysis import upsert_analysis_snapshot
    db, root = registry
    snapshot = seed(db, root)
    snapshot['snapshot_id'] = snapshot['run_id'] = 'legacy-reader'
    snapshot['gold_workflow'].pop('reader_report_version')
    upsert_analysis_snapshot(db, {**snapshot, 'payload': snapshot}, str(root/'legacy.json'))
    db.commit()
    result = manual(db, root, snapshot, None)
    assert result['reason'] == 'macro_daily_requires_verified_v4_research_contract'
    assert result['new_model_calls'] == 0


@pytest.mark.parametrize('mode', ['manual', 'noon'])
def test_generation_is_durable_with_raw_response_and_audit_before_review(registry, mode):
    db, root = registry
    snapshot = seed(db, root)
    calls, seen = [], {}
    stub = model_stub(calls)

    def observed(**kwargs):
        with Session(db.get_bind()) as observer:
            if kwargs['audit_context']['caller'] == 'macro_causal_reviewer':
                path, saved = checkpoint(observer, 'generation')
                assert checkpoint(observer, 'review_attempt')[1]['prepared'] == saved['prepared']
                generation = saved['generation']
                assert generation['raw_response'] == seen['raw']
                assert generation['analysis'] == json.loads(seen['raw'])
                assert generation['response']['audit_id'] == 'synthetic-audit'
                assert generation['audit_context']['snapshot_id'] == snapshot['snapshot_id']
                assert generation['messages'] == calls[0]['messages']
                seen['path'], seen['bytes'] = path, path.read_bytes()
            else:
                assert checkpoint(observer, 'generation_attempt')[1]['prepared']['snapshot']['snapshot_id'] == snapshot['snapshot_id']
        response = stub(**kwargs)
        if kwargs['audit_context']['caller'] != 'macro_causal_reviewer':
            seen['raw'] = response['content']
        return response

    result = manual(db, root, snapshot, observed) if mode == 'manual' else run(db, root, observed)
    assert result['status'] == 'generated' and len(calls) == 2
    assert seen['path'].read_bytes() == seen['bytes']
    assert checkpoint(db, 'reviewed')[1]['coordinator']['llm_raw_output'] == seen['raw']


@pytest.mark.parametrize('mode', ['manual', 'noon'])
def test_generation_recovers_only_review_after_pre_review_checkpoint_failure(registry, monkeypatch, mode):
    db, root = registry
    snapshot = seed(db, root)
    calls = []
    invoke = (lambda **kw: manual(db, root, snapshot, model_stub(calls), **kw)) if mode == 'manual' else (
        lambda **kw: run(db, root, model_stub(calls), **kw))
    writer = fail_checkpoint(monkeypatch, 'review_attempt')
    first = invoke()
    assert first['reason'] == 'worker_OSError' and len(calls) == 1
    path, saved = checkpoint(db, 'generation')
    frozen_bytes = path.read_bytes()
    monkeypatch.setattr(runtime, 'write_immutable_artifact_bundle', writer)
    recovered = invoke(recover=True)
    assert recovered['status'] == 'generated' and recovered['recovered']
    assert [call['audit_context']['caller'] for call in calls] == [
        'research_synthesis.enrich_research_coordinator', 'macro_causal_reviewer']
    assert path.read_bytes() == frozen_bytes
    structured = json.loads((Path(recovered['directory'])/'structured_report.json').read_text())
    assert structured['coordinator']['llm_raw_output'] == saved['generation']['raw_response']
    assert structured['coordinator']['llm_audit_id'] == saved['generation']['response']['audit_id']
    assert structured['messages_sha256'] == saved['prepared']['messages_sha256']


@pytest.mark.parametrize('phase,count,reason', [
    ('generation', 1, 'model_attempt_uncertain_requires_audit'),
    ('reviewed', 2, 'review_attempt_uncertain_requires_audit'),
])
def test_failed_result_checkpoint_never_repeats_unknown_call(registry, monkeypatch, phase, count, reason):
    db, root = registry
    snapshot = seed(db, root)
    calls = []
    writer = fail_checkpoint(monkeypatch, phase)
    first = manual(db, root, snapshot, model_stub(calls))
    assert first['reason'] == 'worker_OSError' and len(calls) == count
    assert not list(root.rglob('final_report.md'))
    monkeypatch.setattr(runtime, 'write_immutable_artifact_bundle', writer)
    recovered = manual(db, root, snapshot, lambda **_: pytest.fail('unknown call'), recover=True)
    assert recovered['reason'] == reason
    assert len(calls) == count and not db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()


def test_failed_generation_attempt_checkpoint_stops_before_billing(registry, monkeypatch):
    db, root = registry
    snapshot = seed(db, root)
    fail_checkpoint(monkeypatch, 'generation_attempt')
    result = manual(db, root, snapshot, lambda **_: pytest.fail('no durable claim'))
    assert result['reason'] == 'worker_OSError'
    assert db.scalar(select(TaskStep)).output_ref is None


@pytest.mark.parametrize('phase,count,reason', [
    ('generation', 1, 'model_attempt_uncertain_requires_audit'),
    ('reviewed', 2, 'review_attempt_uncertain_requires_audit'),
])
def test_checkpoint_db_failure_retains_orphan_bytes_and_never_repeats_call(registry, monkeypatch, phase, count, reason):
    db, root = registry
    snapshot = seed(db, root)
    commit, failed = db.commit, []

    def interrupted():
        for obj in db.dirty:
            if isinstance(obj, TaskStep) and obj.stage == phase and not failed:
                failed.append(True)
                raise OSError('synthetic checkpoint reference commit failure')
        commit()

    monkeypatch.setattr(db, 'commit', interrupted)
    calls = []
    first = manual(db, root, snapshot, model_stub(calls))
    assert first['reason'] == 'worker_OSError' and failed and len(calls) == count
    orphan, = (root/'storage/outputs/gold_macro_daily_checkpoints').rglob(f'{phase}.json')
    before = orphan.read_bytes()
    assert phase not in [ref.get('phase') for ref in json.loads(db.scalar(select(TaskStep)).artifact_refs)]
    recovered = manual(db, root, snapshot, lambda **_: pytest.fail('uncommitted result'), recover=True)
    assert recovered['reason'] == reason and orphan.read_bytes() == before


@pytest.mark.parametrize('phase', ['save', 'registration'])
def test_manual_save_resume_uses_reviewed_checkpoint_without_gateway(registry, monkeypatch, phase):
    from apps.worker.pipelines import gold_macro_daily as pipeline
    db, root = registry
    snapshot = seed(db, root)
    module, name = (pipeline, 'complete_gold_macro_daily') if phase == 'save' else (
        runtime, 'register_gold_macro_daily_bundle')
    writer = getattr(module, name)

    def interrupted(*_args, **_kwargs):
        raise OSError('synthetic save or registration failure')

    monkeypatch.setattr(module, name, interrupted)
    calls = []
    assert manual(db, root, snapshot, model_stub(calls))['reason'] == 'worker_OSError'
    path, saved = checkpoint(db, 'reviewed')
    before = path.read_bytes()
    monkeypatch.setattr(module, name, writer)
    result = manual(db, root, snapshot, None, recover=True)
    assert result['status'] == 'generated' and result['recovered'] and len(calls) == 2
    assert path.read_bytes() == before
    structured = json.loads((Path(result['directory'])/'structured_report.json').read_text())
    assert structured['coordinator'] == saved['coordinator']
    assert len(db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()) == 1


@pytest.mark.parametrize('mode', ['manual', 'noon'])
def test_interrupted_reviewer_keeps_body_and_unknown_attempt_blocked(registry, mode):
    db, root = registry
    snapshot = seed(db, root)
    calls = []
    stub = model_stub(calls)

    def interrupt(**kwargs):
        if kwargs['audit_context']['caller'] == 'macro_causal_reviewer':
            calls.append(kwargs)
            raise KeyboardInterrupt('synthetic process interruption')
        return stub(**kwargs)

    def invoke(gateway, **kwargs):
        return manual(db, root, snapshot, gateway, **kwargs) if mode == 'manual' else run(db, root, gateway, **kwargs)

    with pytest.raises(KeyboardInterrupt):
        invoke(interrupt)
    path, saved = checkpoint(db, 'generation')
    assert saved['generation']['analysis']['reader_narrative']
    assert invoke(None, recover=True)['reason'] == 'slot_running_or_uncertain'
    # Simulate explicit external reconciliation of a dead worker's ownership.
    # Its unknown reviewer attempt remains durable and must never be repeated.
    db.scalar(select(TaskRun)).status = TaskStatus.failed
    db.commit()
    recovered = invoke(lambda **_: pytest.fail('review already attempted'), recover=True)
    assert recovered['reason'] == 'review_attempt_uncertain_requires_audit'
    assert path.exists() and len(calls) == 2
    assert not db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()


@pytest.mark.parametrize('failure', ['generation', 'review'])
def test_timeout_attempts_remain_blocked_on_recovery(registry, failure):
    db, root = registry
    snapshot = seed(db, root)
    calls = []
    stub = model_stub(calls, review='unavailable')

    def gateway(**kwargs):
        if failure == 'generation':
            calls.append(kwargs)
            raise TimeoutError('synthetic unknown generation')
        return stub(**kwargs)

    assert manual(db, root, snapshot, gateway)['status'] == 'blocked'
    assert manual(db, root, snapshot, lambda **_: pytest.fail('must not repeat'), recover=True)['status'] == 'blocked'
    assert len(calls) == (1 if failure == 'generation' else 2)


@pytest.mark.parametrize('tamper', ['checkpoint', 'archive', 'input_order'])
def test_recovery_rechecks_hashes_and_frozen_input_before_review(registry, monkeypatch, tamper):
    from database.queries.analysis import _sha256_hex
    db, root = registry
    snapshot = seed(db, root)
    if tamper == 'archive':
        digest = sha256((root/'raw/test.json').read_bytes()).hexdigest()
        frame = snapshot['daily_research']['execution_timeframes']['timeframes']['15m']
        for ref in [*snapshot['source_refs'], *frame['source_refs']]:
            ref['sha256'] = digest
        row = db.scalar(select(AnalysisSnapshot))
        row.payload = deepcopy(snapshot)
        row.payload_sha256 = _sha256_hex(snapshot)
        db.commit()
    writer = fail_checkpoint(monkeypatch, 'review_attempt')
    calls = []
    assert manual(db, root, snapshot, model_stub(calls))['reason'] == 'worker_OSError'
    monkeypatch.setattr(runtime, 'write_immutable_artifact_bundle', writer)
    path, _ = checkpoint(db, 'generation')
    if tamper == 'checkpoint':
        path.write_bytes(path.read_bytes() + b' ')
    elif tamper == 'archive':
        (root/'raw/test.json').write_text('{}')
    else:
        snapshot = dict(reversed(list(snapshot.items())))
        with pytest.raises(ValueError, match='manual_slot_binding_conflict'):
            manual(db, root, snapshot, lambda **_: pytest.fail('changed input order'), recover=True)
        return
    result = manual(db, root, snapshot, lambda **_: pytest.fail('unverified recovery'), recover=True)
    assert result['status'] == 'blocked'
    assert result['reason'] == ('checkpoint_hash_mismatch' if tamper == 'checkpoint'
                                else 'checkpoint_input_no_longer_verified')
    assert len(calls) == 1


def concurrent_manual_claims(engine, root, snapshot, gateway, *, recover=False):
    barrier, state = Barrier(2), local()

    def synchronize(_conn, _cursor, statement, _params, _context, _many):
        if (statement.lower().startswith('select task_runs.')
                and not getattr(state, 'initial_read', False)):
            state.initial_read = True
            barrier.wait(timeout=10)

    def invoke():
        with Session(engine) as session:
            return manual(session, root, snapshot, gateway, recover=recover)

    event.listen(engine, 'after_cursor_execute', synchronize)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(invoke) for _ in range(2)]
            return [future.result(timeout=30) for future in futures]
    finally:
        event.remove(engine, 'after_cursor_execute', synchronize)


@pytest.mark.parametrize('recover', [False, True])
def test_concurrent_manual_claim_allows_only_one_generation_and_review(registry, monkeypatch, recover):
    db, root = registry
    snapshot = seed(db, root)
    calls = []
    if recover:
        writer = fail_checkpoint(monkeypatch, 'review_attempt')
        assert manual(db, root, snapshot, model_stub(calls))['reason'] == 'worker_OSError'
        monkeypatch.setattr(runtime, 'write_immutable_artifact_bundle', writer)
    db.rollback()
    results = concurrent_manual_claims(db.get_bind(), root, snapshot, model_stub(calls), recover=recover)
    assert sorted(result['status'] for result in results) == ['blocked', 'generated']
    blocked = next(result for result in results if result['status'] == 'blocked')
    assert blocked['reason'] == ('slot_running_or_uncertain' if recover else 'slot_already_claimed')
    assert len({result['task_id'] for result in results}) == 1
    assert len(calls) == 2
    assert len(db.scalars(select(TaskRun)).all()) == len(db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()) == 1


def test_legacy_reviewed_checkpoint_still_recovers_save_without_inference(registry, monkeypatch):
    from apps.worker.pipelines import gold_macro_daily as pipeline
    db, root = registry
    seed(db, root)
    writer = pipeline.complete_gold_macro_daily

    def interrupted(*_args, **_kwargs):
        raise OSError('synthetic save failure')

    monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', interrupted)
    assert run(db, root, model_stub([]))['reason'] == 'worker_OSError'
    path, saved = checkpoint(db, 'reviewed')
    legacy = path.with_name('checkpoint.json')
    legacy.write_text(json.dumps({key: saved[key] for key in ('binding', 'prepared', 'coordinator')}),
                      encoding='utf-8')
    step = db.scalar(select(TaskStep))
    step.artifact_refs = json.dumps([{'artifact_type': 'research_checkpoint', 'file_path': str(legacy),
                                     'sha256': sha256(legacy.read_bytes()).hexdigest()}])
    step.output_ref = 'model_attempt_started'
    db.commit()
    monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', writer)
    result = run(db, root, lambda **_: pytest.fail('legacy save must not infer'), recover=True)
    assert result['status'] == 'generated' and result['recovered']

@pytest.mark.parametrize('receipt_store_available', [True, False])
def test_review_rejected_task_keeps_its_exact_draft_without_changing_outcome(registry, monkeypatch, receipt_store_available):
    from datetime import date
    from types import SimpleNamespace
    from uuid import UUID, uuid4
    from sqlalchemy.exc import SQLAlchemyError
    from apps.api.services.dashboard_research_service import get_macro_daily_model_draft
    from apps.llm.audit import canonical_sha256
    from database.models.analysis import LLMCallAudit
    from database.queries import macro_daily_drafts

    db, root = registry
    snapshot = seed(db, root)
    calls = []
    fake = model_stub(calls, review='fail')
    def with_audit(**kwargs):
        answer = fake(**kwargs)
        key = str(uuid4())
        context = kwargs['audit_context']
        db.add(LLMCallAudit(id=key, call_id=str(uuid4()), caller=context['caller'], status='success',
            model_resolved=answer['model'], request_messages=kwargs['messages'], request_sha256=canonical_sha256(kwargs['messages']),
            response_text=answer['content'], response_sha256=sha256(answer['content'].encode()).hexdigest(),
            run_id=snapshot['run_id'], snapshot_id=snapshot['snapshot_id'], trade_date=date.fromisoformat(snapshot['trade_date'])))
        db.flush()
        return SimpleNamespace(**{**answer, 'audit_id':key})
    if not receipt_store_available:
        def unavailable(*args):
            raise SQLAlchemyError('fixture: receipt unavailable')
        monkeypatch.setattr(macro_daily_drafts, 'record_macro_daily_model_draft', unavailable)
    result = manual(db, root, snapshot, with_audit)
    assert len(calls) == 2 and result['reason'] == 'research_not_eligible' and result['publish_allowed'] is False
    draft = get_macro_daily_model_draft(db, UUID(result['task_id']))
    if receipt_store_available:
        assert '合成测试正文' in draft['body_markdown']
        assert draft['review_status'] == 'needs_revision' and draft['publish_allowed'] is False
    else:
        assert draft is None
