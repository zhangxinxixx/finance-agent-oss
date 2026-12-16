"""Synthetic dates, archives and model responses; actual Dagster and native chain."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from dagster import build_schedule_context, DefaultScheduleStatus
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from apps.worker.pipelines.gold_macro_daily_scheduled import run_scheduled_gold_macro_daily
from database.models.analysis import ensure_analysis_tables
from database.models.report import ensure_report_tables, ReportItem
from database.models.task import ensure_task_tables, TaskRun, TaskStep
from database.queries.analysis import upsert_analysis_snapshot
from dagster_finance.jobs.gold_macro_daily_job import gold_macro_daily_job
from dagster_finance.schedules.gold_macro_daily_schedule import gold_macro_daily_weekday_noon
from tests.analysis.test_input_validation import valid_snapshot
from tests.worker.test_gold_macro_daily_delivery import model_stub

NOON = datetime(2026, 10, 5, 2, 0, tzinfo=timezone.utc)


def seed(db, root, *, age=1, received_after=False, noon_inputs=True):
    data = valid_snapshot(root)
    delta = timedelta(hours=-4, minutes=-1-age)
    def shift(value):
        if isinstance(value, dict):
            return {k: shift(v) for k, v in value.items()}
        if isinstance(value, list):
            return [shift(v) for v in value]
        if isinstance(value, str) and value.startswith('2026-10-05T'):
            return (datetime.fromisoformat(value) + delta).isoformat()
        return value
    data = shift(data)
    data['run_id'] = data['snapshot_id'] = 'synthetic-noon-20261005'
    data['gold_workflow'].update(reader_report_version='gold_reader.v4', reader_presentation='gold_reader.research.v1')
    frame = data['daily_research']['execution_timeframes']['timeframes']['15m']
    (root/'raw/test.json').write_text(json.dumps({'bars': frame['bars']}))
    if noon_inputs:
        from tests.analysis.test_report_continuity import register
        for cadence in ('daily', 'weekly'):
            generated = NOON - timedelta(days=3)
            register(db, root, name=f'prior-{cadence}', trade_date=generated.date().isoformat(),
                     generated_at=generated, cadence=cadence)
        quote = {'price': 4005.0, 'price_time': data['snapshot_time'], 'status': 'available',
                 'instrument_type': 'spot'}
        raw_path = 'raw/quote.json'
        (root/raw_path).write_text(json.dumps(quote))
        quote['source_refs'] = [{'source': 'test_otc_quote', 'symbol': 'XAUUSD', 'instrument_type': 'spot',
                                 'source_url': 'https://example.test/quote', 'raw_path': raw_path,
                                 'retrieved_at': data['snapshot_time']}]
        data['daily_research']['spot_anchor'] = quote
    row = upsert_analysis_snapshot(db, {**data, 'payload': data}, str(root/'snapshot.json'))
    row.created_at = NOON + timedelta(minutes=1) if received_after else NOON-timedelta(seconds=10)
    db.commit()
    return data


@pytest.fixture
def setup(tmp_path, monkeypatch):
    from apps.llm.gateway import LLMGateway
    monkeypatch.setattr(LLMGateway, 'chat_sync', lambda *_a, **_k: pytest.fail('real model forbidden'))
    engine = create_engine('sqlite:///'+str(tmp_path/'registry.sqlite'))
    ensure_task_tables(engine)
    ensure_analysis_tables(engine)
    ensure_report_tables(engine)
    with Session(engine) as db:
        yield db, tmp_path
    engine.dispose()


def run(db, root, gateway, **kw):
    return run_scheduled_gold_macro_daily(db, scheduled_for=NOON.isoformat(), source_root=root,
        storage_root=root/'storage', prior_report_root=root, gateway=gateway, **kw)


def test_real_tick_job_prepares_reviews_saves_and_registers_once(setup, monkeypatch):
    db, root = setup
    seed(db, root)
    for key, value in {'STORAGE_ROOT': root/'storage', 'SOURCE_ROOT': root, 'PRIOR_REPORT_ROOT': root}.items():
        monkeypatch.setenv('FINANCE_AGENT_MACRO_DAILY_'+key, str(value))
    monkeypatch.delenv('FINANCE_AGENT_MACRO_DAILY_MODEL_AUTHORIZED', raising=False)
    tick = gold_macro_daily_weekday_noon.evaluate_tick(build_schedule_context(scheduled_execution_time=NOON))
    request, = tick.run_requests
    assert gold_macro_daily_weekday_noon.cron_schedule == "0 10 * * 1-5"
    assert not gold_macro_daily_weekday_noon.evaluate_tick(build_schedule_context(
        scheduled_execution_time=NOON.replace(hour=4, minute=0))).run_requests
    assert not gold_macro_daily_weekday_noon.evaluate_tick(build_schedule_context(
        scheduled_execution_time=NOON.replace(minute=35))).run_requests
    assert request.run_key == 'gold_macro_daily:morning-1000:2026-10-05'
    assert gold_macro_daily_weekday_noon.default_status == DefaultScheduleStatus.STOPPED
    calls = []
    config = request.run_config
    config.pop('resources')  # explicitly inject a synthetic gateway, no env client
    resources = {'db_session': db, 'macro_daily_gateway': model_stub(calls)}
    first = gold_macro_daily_job.execute_in_process(run_config=config, resources=resources)
    result = first.output_for_node('gold_macro_daily_noon_op')
    assert first.success and result['status'] == 'generated' and len(calls) == 2
    directory = Path(result['directory'])
    assert '黄金宏观早报（上午定时研究候选）' in (directory/'final_report.md').read_text().splitlines()[0]
    assert '先定基线，再找转折' in calls[0]['messages'][1]['content']
    assert len(calls[0]['messages']) == 3
    assert '黄金宏观日报研究与表达方法' in calls[0]['messages'][1]['content']
    assert json.loads((directory/'structured_report.json').read_text())['delivery_mode'] == 'scheduled_morning'
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    second = gold_macro_daily_job.execute_in_process(run_config=config, resources=resources)
    assert second.output_for_node('gold_macro_daily_noon_op')['reused'] is True
    assert len(calls) == 2 and {p.name:p.read_bytes() for p in directory.iterdir()} == before
    assert len(db.scalars(select(TaskRun)).all()) == len(db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()) == 1
    assert result['analysis_cutoff'] == '2026-10-05T01:59:00+00:00'


@pytest.mark.parametrize('age,late', [(61, False), (-1, False), (1, True)])
def test_stale_future_or_late_registered_input_never_calls_model(setup, age, late):
    db, root = setup
    seed(db, root, age=age, received_after=late)
    result = run(db, root, lambda **_: pytest.fail('must not call'))
    assert result['reason'] == 'no_timely_snapshot'
    assert not db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()
    assert not list(root.rglob('final_report.md'))


def test_model_unavailable_preserves_failure_and_recovery_does_not_spend(setup):
    db, root = setup
    seed(db, root)
    calls = []
    def unavailable(**kw):
        calls.append(kw)
        raise TimeoutError('synthetic unavailable provider')
    result = run(db, root, unavailable)
    assert result['reason'] == 'research_not_eligible' and len(calls) == 1
    assert run(db, root, unavailable, recover=True)['status'] == 'blocked'
    assert len(calls) == 1


def test_save_failure_recovers_from_checkpoint_without_model(setup, monkeypatch):
    db, root = setup
    seed(db, root)
    from apps.worker.pipelines import gold_macro_daily as pipeline
    writer = pipeline.complete_gold_macro_daily
    calls = []
    def interrupted(*a, **kw):
        raise OSError('synthetic interrupted storage')
    monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', interrupted)
    first = run(db, root, model_stub(calls))
    assert first['reason'] == 'worker_OSError' and len(calls) == 2
    assert db.scalar(select(TaskStep)).artifact_refs
    monkeypatch.setattr(pipeline, 'complete_gold_macro_daily', writer)
    recovered = run(db, root, lambda **_: pytest.fail('no new inference'), recover=True)
    assert recovered['status'] == 'generated' and recovered['recovered'] is True
    assert len(calls) == 2


def test_no_authorization_and_uncertain_call_fail_closed(setup):
    db, root = setup
    seed(db, root)
    assert run(db, root, None)['reason'] == 'model_not_authorized'
    step = db.scalar(select(TaskStep))
    step.output_ref = 'model_attempt_started'
    db.commit()
    assert run(db, root, lambda **_: pytest.fail('uncertain attempt'), recover=True)['reason'] == 'model_attempt_uncertain_requires_audit'


def test_weekend_and_missing_directories_skip(monkeypatch):
    for key in ('STORAGE_ROOT', 'SOURCE_ROOT', 'PRIOR_REPORT_ROOT'):
        monkeypatch.delenv('FINANCE_AGENT_MACRO_DAILY_'+key, raising=False)
    assert not gold_macro_daily_weekday_noon.evaluate_tick(build_schedule_context(scheduled_execution_time=NOON)).run_requests
    weekend = datetime(2026, 10, 17, 4, tzinfo=timezone.utc)
    assert not gold_macro_daily_weekday_noon.evaluate_tick(build_schedule_context(scheduled_execution_time=weekend)).run_requests


def test_fresh_snapshot_does_not_requalify_stale_source(setup):
    from database.models.analysis import AnalysisSnapshot
    from database.queries.analysis import _sha256_hex
    db, root = setup
    data = seed(db, root)
    data['daily_research']['execution_timeframes']['timeframes']['15m']['status'] = 'stale'
    data['daily_research'].pop('spot_anchor')
    row = db.scalar(select(AnalysisSnapshot))
    row.payload = data
    row.payload_sha256 = _sha256_hex(data)
    db.commit()
    assert run(db, root, lambda **_: pytest.fail('stale source'))['reason'] == 'input_not_ready'


def test_definitions_register_stopped_schedule_and_disabled_gateway():
    from dagster import build_init_resource_context
    from dagster_finance.definitions import defs
    from dagster_finance.jobs.gold_macro_daily_job import macro_daily_gateway
    assert defs.get_job_def('gold_macro_daily_job').name == 'gold_macro_daily_job'
    assert defs.get_schedule_def('gold_macro_daily_weekday_noon').default_status == DefaultScheduleStatus.STOPPED
    assert macro_daily_gateway(build_init_resource_context(config={'enabled': False})) is None


def test_connection_bound_task_blocks_when_history_isolation_cannot_be_guaranteed(setup):
    db, root = setup
    with db.get_bind().connect() as conn, Session(bind=conn) as bound:
        seed(bound, root)
        result = run(bound, root, lambda **_: pytest.fail('no model without isolation'))
    assert result['reason'] == 'prior_registry_isolation_unavailable'
    assert result['new_model_calls'] == 0
    assert db.scalar(select(TaskRun)).status.value == 'blocked'
    assert not db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()


@pytest.mark.parametrize('failure', ['creation', 'rollback'])
def test_prior_session_lifecycle_failure_blocks_and_preserves_claim(setup, monkeypatch, failure):
    from apps.worker.pipelines import gold_macro_daily_scheduled as scheduled
    db, root = setup
    seed(db, root)

    class FailingSession(Session):
        def __init__(self, *args, **kwargs):
            if failure == 'creation':
                raise OSError('synthetic prior session creation failure')
            super().__init__(*args, **kwargs)

        def rollback(self):
            raise OSError('synthetic prior rollback failure')

    monkeypatch.setattr(scheduled, 'Session', FailingSession)
    result = run(db, root, lambda **_: pytest.fail('no model after lifecycle failure'))
    assert result['reason'] == 'worker_OSError'
    task, = db.scalars(select(TaskRun)).all()
    step, = db.scalars(select(TaskStep)).all()
    assert task.status.value == step.status.value == 'blocked'
    assert not db.scalars(select(ReportItem).where(ReportItem.report_type == 'gold_macro_daily')).all()


def test_noon_missing_quote_and_history_stops_before_inference(setup):
    db, root = setup
    seed(db, root, noon_inputs=False)
    result = run(db, root, lambda **_: pytest.fail('incomplete noon inputs'))
    assert result['reason'] == 'noon_evidence_incomplete'
    assert result['missing_inputs'] == ['current_xauusd_quote']
    assert result['new_model_calls'] == 0
    assert not list(root.rglob('final_report.md'))


def test_quote_valid_at_snapshot_may_be_stale_at_noon(setup):
    db, root = setup
    seed(db, root, age=30)
    result = run(db, root, lambda **_: pytest.fail('stale noon quote'))
    assert result['reason'] == 'noon_evidence_incomplete'
    assert result['missing_inputs'] == ['current_xauusd_quote']
    assert result['new_model_calls'] == 0


def test_noon_market_observation_preserves_price_and_ingestion_clocks(setup, monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace
    from apps.features.market_data.formal_snapshots import build_market_price_snapshot
    from apps.worker.pipelines import gold_macro_noon_input as noon_input
    from database.models.analysis import AnalysisSnapshot
    from database.models.raw_source import RawSourceBase, RawSourceFile, RawSourceLoad
    from tests.features.market_data.test_formal_snapshots import _spot_bar

    db, root = setup
    seed(db, root, age=90)
    parent = db.scalars(select(AnalysisSnapshot)).one()
    parent_stamp = parent.payload['snapshot_time']
    observed = NOON - timedelta(minutes=15)
    received = observed + timedelta(minutes=1)
    row = _spot_bar(observed - timedelta(minutes=5))
    row.update(source='twelvedata_xauusd_5m', raw_path='raw/noon-spot.json')
    row['source_ref'].update(retrieved_at=received.isoformat(), provider='twelve_data', provider_symbol='XAU/USD',
                             instrument_type='composite_otc_spot_proxy', source_role='fallback',
                             quality_status='accepted_fallback')
    row['retrieved_at'] = received.isoformat()
    raw = root / row['raw_path']
    raw.write_text('{"close": 2401.0}')
    prices = build_market_price_snapshot(candidates=[row], as_of=NOON)
    monkeypatch.setattr(noon_input, 'load_formal_market_snapshots', lambda db, as_of: SimpleNamespace(market_prices=prices))
    RawSourceBase.metadata.create_all(db.get_bind())
    source = RawSourceFile(storage_root=str(root), raw_path=row['raw_path'], source_key=row['source'],
                           sha256=sha256(raw.read_bytes()).hexdigest(), byte_size=raw.stat().st_size,
                           collected_at=received, created_at=received, state='loaded')
    db.add(source)
    db.flush()
    receipt = RawSourceLoad(raw_file_id=source.id, dataset='candles', status='completed',
                            expected_records=1, loaded_records=1, rejected_records=0,
                            completed_at=received, created_at=NOON + timedelta(microseconds=1))
    db.add(receipt)
    db.commit()
    def build():
        return noon_input.build_noon_observation(db, parent, cutoff=NOON, run_id='noon-test', source_root=root)

    assert build() is None  # Even a backdated completion cannot admit a receipt registered after 12:00.
    receipt.created_at = received
    db.commit()
    snapshot = build()
    assert snapshot['noon_market_basis']['observed_at'] == observed.isoformat()
    assert snapshot['noon_market_basis']['price'] == 2401
    assert snapshot['noon_market_basis']['parent_snapshot_time'] == parent_stamp
    assert parent.payload['snapshot_time'] == parent_stamp
    raw.write_text('changed')
    assert build() is None


def test_reuse_does_not_certify_an_older_noon_contract(setup):
    db, root = setup
    seed(db, root)
    first = run(db, root, model_stub([]))
    assert first['delivery_mode'] == 'scheduled_morning'
    step = db.scalar(select(TaskStep))
    historical = json.loads(step.output_json)
    historical.pop('delivery_mode')
    step.output_json = json.dumps(historical)
    db.commit()
    result = run(db, root, lambda **_: pytest.fail('historical slot must not spend again'))
    assert result['reason'] == 'historical_noon_contract_unverified'
    assert result['report_id'] == first['report_id'] and result['new_model_calls'] == 0
    assert json.loads(step.output_json) == historical
