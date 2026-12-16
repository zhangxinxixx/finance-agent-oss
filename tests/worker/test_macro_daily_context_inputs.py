"""Synthetic intake/registry cases through actual research message preparation."""
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from apps.worker.pipelines.gold_macro_daily import prepare_gold_macro_daily, generate_gold_macro_daily
from database.models.report import ReportItem, ensure_report_tables
from tests.analysis.test_input_validation import valid_snapshot
from tests.analysis.test_report_continuity import register, register_system_weekly
from tests.analysis.test_research_input import _expand_table
from tests.features.test_fedwatch import snapshot as fedwatch_fixture


def seed(root):
    data = valid_snapshot(root)
    data['gold_workflow'].update(reader_report_version='gold_reader.v4', reader_presentation='gold_reader.research.v1',
                                 production_shadow=True)
    return data


def prior_morning(db, root, *, name, **kwargs):
    # The current snapshot is Monday, 5 October. Only Friday morning
    # qualifies as its daily baseline, even if a Sunday report exists.
    return register(db, root, name=name, trade_date='2026-10-02',
                    generated_at=datetime(2026, 10, 2, 3, tzinfo=timezone.utc),
                    family='gold_macro_daily_markdown', report_type='gold_macro_daily', **kwargs)


def archive(root, kind, payload, name=None):
    path = root/(name or kind+'.json')
    path.write_text(json.dumps(payload))
    return {'kind': kind, 'path': str(path), 'sha256': sha256(path.read_bytes()).hexdigest()}


def release(root, *, late=False):
    rows = {}
    for role, value, at, kind in [
        ('actual', 1.3, '2026-10-04T12:30:00+00:00', 'official_release_value'),
        ('consensus', 0.6, '2026-10-04T12:00:00+00:00', 'pre_release_consensus')]:
        p = root/(role+'.json')
        p.write_text(json.dumps({'fixture': 'synthetic', 'value': value}))
        receipt = '2026-10-04T12:31:00+00:00' if late and role == 'consensus' else at
        rows[role] = {'status': 'available', 'indicator': 'PPI', 'reference_period': '2026-09',
            'measure': 'mom_sa', 'unit': 'percent', 'value': value, 'observation_date': '2026-10-04',
            'evidence_kind': kind, 'published_at': at, 'retrieved_at': receipt,
            'source_refs': [{'source': 'synthetic_'+role, 'source_type': 'official' if role == 'actual' else 'survey',
                'source_url': 'https://example.test/'+role, 'raw_path': p.name,
                'sha256': sha256(p.read_bytes()).hexdigest(), 'retrieved_at': receipt}]}
    return {'event_id': 'synthetic-ppi', **rows}


@pytest.fixture
def registry(tmp_path):
    engine = create_engine('sqlite:///'+str(tmp_path/'registry.sqlite'))
    ensure_report_tables(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def test_archived_release_and_registered_prior_reach_full_messages(tmp_path, registry):
    original = seed(tmp_path)
    before = deepcopy(original)
    row = release(tmp_path)
    ref = archive(tmp_path, 'macro_release_events', {'release_events': [row]})
    _, _, body = prior_morning(registry, tmp_path, name='synthetic-prior',
                               body='# Synthetic prior\nOld thesis: gold failed to retain a break.\n')
    registry.commit()
    writes = []
    def guard(_conn, _cursor, sql, *_):
        if sql.lstrip().upper().startswith(('INSERT','UPDATE','DELETE','CREATE','ALTER')):
            writes.append(sql)
    event.listen(registry.get_bind(), 'before_cursor_execute', guard)
    pending = ReportItem(report_id='pending-unsaved')
    registry.add(pending)
    result = prepare_gold_macro_daily(original, source_root=tmp_path, archive_refs=[ref], db_session=registry)
    assert not writes
    assert pending in registry.new
    registry.expunge(pending)
    assert result['status'] == 'prepared' and original == before
    events = _expand_table(result['model_input']['macro_causal']['engines']['releases']['events_table'])
    assert events[0]['actual']['value'] == 1.3
    assert events[0]['surprise']['value'] == pytest.approx(0.7)
    prior = result['model_input']['prior_report_contexts']['contexts']['daily']
    assert prior['body'] == body and prior['available_at'] < original['snapshot_time']
    actual_request = '\n'.join(m['content'] for m in result['messages'])
    assert 'Old thesis: gold failed to retain a break.' in actual_request
    assert 'synthetic-ppi' in actual_request
    again = prepare_gold_macro_daily(result['snapshot'], source_root=tmp_path)
    assert again['messages'] == result['messages']
    assert result['model_calls'] == 0 and result['execution_ready'] is False


def test_late_consensus_and_late_registry_revision_do_not_erase_other_evidence(tmp_path, registry):
    data = seed(tmp_path)
    data['macro'] = {'status': 'unavailable', 'data': None}
    ref = archive(tmp_path, 'macro_release_events', {'release_events': [release(tmp_path, late=True)]})
    item, _, _ = prior_morning(registry, tmp_path, name='late')
    item.updated_at = datetime(2026, 10, 5, 7, tzinfo=timezone.utc)
    registry.commit()
    result = prepare_gold_macro_daily(data, source_root=tmp_path, archive_refs=[ref], db_session=registry)
    assert result['status'] == 'prepared'
    releases = result['model_input']['macro_causal']['engines']['releases']
    events = _expand_table(releases['events_table'])
    assert events[0]['actual']['value'] == 1.3
    assert events[0]['surprise']['value'] is None
    assert events[0]['consensus']['reason'] == 'consensus_not_received_before_release'
    prior = result['snapshot']['prior_report_contexts']['contexts']['daily']
    assert prior['status'] == 'unavailable'
    assert prior['details']['rejected_reason_counts']['registry_revision_not_available_before_cutoff'] == 1


def test_fred_index_is_not_a_release_and_no_registry_remains_explicit(tmp_path):
    data = seed(tmp_path)
    ref = archive(tmp_path, 'macro_release_events', {'as_of': '2026-10-04',
                   'rows': [{'symbol': 'PPIFIS', 'value': 1.34}]})
    result = prepare_gold_macro_daily(data, source_root=tmp_path, archive_refs=[ref])
    assert result['status'] == 'prepared'
    assert result['model_input']['macro_causal']['engines']['releases']['events_table'] == []
    assert result['snapshot']['macro_daily_context_intake'][0]['reason'] == 'structured_release_events_absent'
    assert result['snapshot']['prior_report_contexts']['contexts']['daily']['reason_code'] == 'report_registry_session_not_supplied'


def test_changed_archive_blocks_before_any_model_call(tmp_path):
    data = seed(tmp_path)
    ref = archive(tmp_path, 'macro_release_events', {'release_events': [release(tmp_path)]})
    prepared = prepare_gold_macro_daily(data, source_root=tmp_path, archive_refs=[ref])
    from pathlib import Path
    Path(ref['path']).write_text('{}')
    with pytest.raises(ValueError, match='frozen_macro_context_archive_changed'):
        generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=tmp_path/'output',
                                  gateway=lambda **_: pytest.fail('model must not be called'))


@pytest.mark.parametrize('change', ['future', 'stale', 'fresh_no_comparison'])
def test_fedwatch_archive_reaches_messages_with_its_actual_time_eligibility(tmp_path, change):
    data = seed(tmp_path)
    raw = fedwatch_fixture()
    current = '2026-10-04T12:00:00+00:00' if change == 'stale' else '2026-10-05T05:59:00+00:00'
    shift = datetime.fromisoformat(current) - datetime.fromisoformat(raw['as_of'].replace('Z', '+00:00'))
    for row in raw['rows']:
        row['as_of'] = (datetime.fromisoformat(row['as_of'].replace('Z', '+00:00')) + shift).isoformat()
    raw.update(as_of=current, collected_at='2026-10-05T06:00:00+00:00')
    if change == 'future':
        raw['collected_at'] = '2026-10-05T07:00:00+00:00'
    if change == 'fresh_no_comparison':
        raw['rows'] = [r for r in raw['rows'] if r['comparison_window'] == 'current']
    p = tmp_path/'raw/synthetic.json'
    p.write_text('{"fixture":"synthetic FedWatch"}')
    raw['content_hash'] = sha256(p.read_bytes()).hexdigest()
    raw['source_refs'][0].update(source_url='https://example.test/fedwatch',
        retrieved_at=raw['collected_at'], sha256=raw['content_hash'])
    ref = archive(tmp_path, 'fedwatch', {'job': 'fedwatch', 'result': raw})
    result = prepare_gold_macro_daily(data, source_root=tmp_path, archive_refs=[ref])
    assert result['status'] == 'prepared'
    policy = result['model_input']['macro_causal']['engines']['policy']
    assert policy['current_repricing_eligible'] is False
    if change == 'future':
        assert not policy['meetings']
    else:
        assert policy['meetings']
        assert policy['distribution_scope'] == ('current_snapshot' if change == 'fresh_no_comparison' else 'historical_snapshot_only')


def test_full_priors_over_budget_are_blocked_without_truncation(tmp_path, registry):
    data = seed(tmp_path)
    prior_morning(registry, tmp_path, name='daily', body='x'*99_000)
    register_system_weekly(registry, tmp_path, friday=date(2026, 10, 2), body='x'*99_000)
    registry.commit()
    result = prepare_gold_macro_daily(data, source_root=tmp_path, db_session=registry)
    assert result['status'] == 'blocked' and result['reason'] == 'research_input_budget_exceeded'
    assert result['truncation'] is False and result['model_calls'] == 0
    assert all(len(v['body']) == 99_000 for v in result['snapshot']['prior_report_contexts']['contexts'].values())


def test_report_storage_stays_explicit_and_is_rechecked_before_inference(tmp_path, registry):
    raw_root, report_root = tmp_path/'input', tmp_path/'prior-reports'
    data = seed(raw_root)
    _, path, body = prior_morning(registry, report_root, name='separate-root')
    registry.commit()
    prepared = prepare_gold_macro_daily(data, source_root=raw_root, db_session=registry,
                                         prior_report_root=report_root)
    assert prepared['model_input']['prior_report_contexts']['contexts']['daily']['body'] == body
    again = prepare_gold_macro_daily(prepared['snapshot'], source_root=raw_root, prior_report_root=report_root)
    assert again['messages'] == prepared['messages']
    path.write_text(body+'changed')
    with pytest.raises(ValueError, match='frozen_macro_daily_input_changed'):
        generate_gold_macro_daily(prepared, source_root=raw_root, prior_report_root=report_root,
                                  storage_root=tmp_path/'output', gateway=lambda **_: pytest.fail('no model'))


def test_existing_official_event_archive_enters_messages_without_numeric_invention(tmp_path):
    from apps.features.news.formal_events import build_official_event_snapshot
    from tests.features.news.test_formal_events import _candidate
    data = seed(tmp_path)
    at = datetime(2026, 10, 4, 12, tzinfo=timezone.utc)
    event = _candidate(event_id='synthetic-official-event', event_time=at.isoformat())
    event['source_refs'][0].update(retrieved_at=at.isoformat(), raw_path='raw/official-event.json')
    (tmp_path/'raw/official-event.json').write_text('{"fixture":"synthetic event"}')
    formal = build_official_event_snapshot(candidates=[event], reactions=[], as_of=at)
    ref = archive(tmp_path, 'official_events', formal.model_dump(mode='json'))
    prepared = prepare_gold_macro_daily(data, source_root=tmp_path, archive_refs=[ref])
    events = _expand_table(prepared['model_input']['macro_causal']['engines']['releases']['events_table'])
    assert events[0]['event_id'] == 'synthetic-official-event'
    assert events[0]['actual']['status'] == events[0]['consensus']['status'] == 'unavailable'
    assert events[0]['surprise']['value'] is None


def drive_archive(root, cadence="daily"):
    """Synthetic publish manifest, original Markdown bytes and Drive file metadata."""
    directory = root / 'drive_reports' / cadence / 'fixture-manifest'
    directory.mkdir(parents=True)
    day, hour, bjt = ('2026-10-02', '02', '1000') if cadence == 'daily' else ('2026-10-04', '12', '2000')
    stamp = f'{day}T{hour}'
    name, body = f'黄金宏观研究_{day}_{bjt}_BJT.md', b'# Synthetic Drive thesis\n'
    digest = sha256(body).hexdigest()
    origin = {'created_time': stamp+':10:00Z', 'modified_time': stamp+':11:00Z',
              'parent_ids': ['fixture-month']}
    manifest = {'schema_version': '1.0', 'producer': 'ChatGPT', 'report_type': 'gold_macro_daily',
                'report_date': day, 'as_of': stamp+':00:00Z',
                'generated_at': stamp+':01:00Z', 'published_at': stamp+':08:00Z',
                'publish_status': 'complete', 'source_report': {'name': name},
                'quality_bounds': {'report_eligible': True}, 'destination': {'month_folder_id': 'fixture-month'},
                'files': [{'role': 'main_report', 'name': name, 'mime_type': 'text/markdown',
                           'drive_id': 'fixture-report', 'bytes': len(body), 'sha256': digest,
                           'remote_readback_bytes': len(body), 'remote_readback_sha256': digest,
                           'exact_byte_match': True}]}
    if cadence == 'weekly':
        main = manifest.pop('files')[0]
        manifest.update(report_type='gold_macro_weekly',
                        quality_bounds={'formal_report_usable': True},
                        as_of={'research_cutoff': manifest['as_of'], 'market_close_date': '2026-10-02'},
                        deliverables=[{'role': 'complete_markdown_report', 'name': name,
                                       'mime_type': 'text/markdown', 'bytes': len(body), 'sha256': main['sha256'],
                                       'google_drive_file_id': 'fixture-report', 'google_drive_parent_id': 'fixture-month',
                                       'remote_raw_byte_readback': True}])
    raw = json.dumps(manifest).encode()
    receipt = {'manifest': {**origin, 'id': directory.name, 'size': str(len(raw)),
                            'title': name[:-3] + '__publish.json', 'mime_type': 'application/json'},
               'report': {**origin, 'id': 'fixture-report', 'size': str(len(body)),
                          'title': name, 'mime_type': 'text/markdown'}}
    (directory / 'drive_metadata.json').write_text(json.dumps(receipt))
    (directory / 'manifest.json').write_bytes(raw)
    (directory / 'report.md').write_bytes(body)
    return directory


@pytest.mark.parametrize('cadence', ['daily', 'weekly'])
def test_drive_prior_in_messages_and_frozen_manifest_rechecked(tmp_path, registry, cadence):
    directory = drive_archive(tmp_path, cadence)
    original = seed(tmp_path)
    prepared = prepare_gold_macro_daily(original, source_root=tmp_path, prior_report_root=tmp_path,
                                         db_session=registry)
    item = prepared['model_input']['prior_report_contexts']['contexts'][cadence]
    assert item['body'] == (directory / 'report.md').read_text()
    assert item['report_id'] == 'fixture-report' and item['manifest_id'] == directory.name
    assert item['body'].strip() in prepared['messages'][-1]['content']
    assert not item['formal_state_authority'] and not item['accepted_authority']
    assert f'prior_report_{cadence}' not in prepared['snapshot']['input_snapshot_ids']
    assert not {'run_id', 'snapshot_id', 'input_snapshot_ids'}.intersection(item)
    path = directory / 'drive_metadata.json'
    receipt = json.loads(path.read_text())
    receipt['manifest']['modified_time'] = '2026-10-05T00:00:00Z'
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match='frozen_macro_daily_input_changed'):
        generate_gold_macro_daily(prepared, source_root=tmp_path, prior_report_root=tmp_path,
                                  storage_root=tmp_path/'out', gateway=lambda **_: pytest.fail('no model'))


@pytest.mark.parametrize('change,reason', [
    ('at_cutoff', 'drive_revision_not_available_before_cutoff'),
    ('body', 'drive_report_readback_mismatch'),
    ('wrong_parent', 'drive_manifest_identity_mismatch'),
])
def test_drive_archive_rejection_without_registry(tmp_path, change, reason):
    directory = drive_archive(tmp_path)
    original = seed(tmp_path)
    if change == 'body':
        (directory / 'report.md').write_text('Changed')
    else:
        path = directory / 'drive_metadata.json'
        receipt = json.loads(path.read_text())
        if change == 'at_cutoff':
            receipt['manifest']['modified_time'] = original['snapshot_time']
        else:
            receipt['report']['parent_ids'] = ['another-folder']
        path.write_text(json.dumps(receipt))
    prepared = prepare_gold_macro_daily(original, source_root=tmp_path, prior_report_root=tmp_path)
    item = prepared['model_input']['prior_report_contexts']['contexts']['daily']
    assert 'body' not in item and item['details']['rejected_reason_counts'] == {reason: 1}


@pytest.mark.parametrize('at,expected', [
    ('2026-10-02T01:55:00Z', 'fixture-report'),
    ('2026-10-02T02:00:00Z', None),
    ('2026-10-02T02:30:00Z', 'report-registered'),
])
def test_registry_and_drive_use_latest_eligible_cutoff(tmp_path, registry, at, expected):
    drive_archive(tmp_path)
    original = seed(tmp_path)
    prior_morning(registry, tmp_path, name='registered', metadata={'analysis_cutoff': at})
    registry.commit()
    prepared = prepare_gold_macro_daily(original, source_root=tmp_path, prior_report_root=tmp_path,
                                         db_session=registry)
    prior = prepared['model_input']['prior_report_contexts']['contexts']['daily']
    assert prior.get('report_id') == expected
    if expected is None:
        assert prior['reason_code'] == 'ambiguous_latest_valid_report'


def test_original_drive_names_are_shown_and_legacy_frozen_inputs_replay(tmp_path):
    directory = drive_archive(tmp_path)
    meta = json.loads((directory / 'drive_metadata.json').read_text())
    original = seed(tmp_path)
    legacy = prepare_gold_macro_daily(original, source_root=tmp_path, prior_report_root=tmp_path)
    for key, old_name in [('manifest', 'manifest.json'), ('report', 'report.md')]:
        (directory / meta[key]['title']).hardlink_to(directory / old_name)
    current = prepare_gold_macro_daily(original, source_root=tmp_path, prior_report_root=tmp_path)
    item = current['model_input']['prior_report_contexts']['contexts']['daily']
    assert item['artifact_ref'].endswith('/' + meta['report']['title'])
    assert item['body'] == legacy['model_input']['prior_report_contexts']['contexts']['daily']['body']
    replay = prepare_gold_macro_daily(legacy['snapshot'], source_root=tmp_path, prior_report_root=tmp_path)
    assert replay['messages_sha256'] == legacy['messages_sha256']


def test_monday_does_not_replace_a_missing_friday_morning_with_a_weekend_report(tmp_path, registry):
    register(registry, tmp_path, name='sunday', trade_date='2026-10-04',
             generated_at=datetime(2026, 10, 4, 2, tzinfo=timezone.utc),
             family='gold_macro_daily_markdown', report_type='gold_macro_daily', body='Wrong Sunday comparison')
    registry.commit()
    result = prepare_gold_macro_daily(seed(tmp_path), source_root=tmp_path, db_session=registry)
    assert result['status'] == 'prepared'
    assert result['model_input']['prior_report_contexts']['contexts']['daily']['status'] == 'unavailable'
    assert 'Wrong Sunday comparison' not in json.dumps(result['messages'])


def test_monday_uses_local_weekly_body_and_never_promotes_a_drive_report(tmp_path, registry):
    drive_archive(tmp_path)
    drive_archive(tmp_path, 'weekly')
    weekly, _, _, body = register_system_weekly(registry, tmp_path, friday=date(2026, 10, 2))
    prepared = prepare_gold_macro_daily(seed(tmp_path), source_root=tmp_path, prior_report_root=tmp_path,
                                        db_session=registry, system_reports_only=True)
    contexts = prepared['model_input']['prior_report_contexts']['contexts']
    assert contexts['weekly']['report_id'] == weekly.report_id and contexts['weekly']['body'] == body
    assert prepared['snapshot']['input_snapshot_ids']['prior_report_weekly'] == weekly.snapshot_id
    assert not contexts['weekly']['formal_state_authority']
    assert not contexts['weekly']['accepted_authority']
    assert contexts['daily']['status'] == 'unavailable'
    assert 'Synthetic Drive thesis' not in json.dumps(prepared['messages'])
    repeated = prepare_gold_macro_daily(prepared['snapshot'], source_root=tmp_path, prior_report_root=tmp_path)
    assert repeated['messages'] == prepared['messages']
