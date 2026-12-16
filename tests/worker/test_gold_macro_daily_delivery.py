"""Synthetic model responses; native preparation/review/Bundle/registry/API chain."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.worker.pipelines.gold_macro_daily import (
    prepare_gold_macro_daily, generate_gold_macro_daily, complete_gold_macro_daily,
)
from apps.worker.report_registry_sink import register_gold_macro_daily_bundle
from apps.analysis.agents.schemas import AgentOutput
from database.models.report import ReportArtifact, ReportItem, ensure_report_tables
from tests.analysis.test_input_validation import valid_snapshot
from tests.analysis.test_gold_detailed_report import response


def candidate(tmp_path):
    data = valid_snapshot(tmp_path)
    data['gold_workflow'].update(reader_report_version='gold_reader.v4', reader_presentation='gold_reader.research.v1')
    return prepare_gold_macro_daily(data, source_root=tmp_path)


def test_missing_all_spot_inputs_returns_blocked_before_coordination(tmp_path):
    snapshot = valid_snapshot(tmp_path)
    snapshot['gold_workflow'].update(reader_report_version='gold_reader.v4', reader_presentation='gold_reader.research.v1')
    research = snapshot['daily_research']
    research['spot_anchor'] = {}
    research['execution_timeframes'] = {}
    research['passport'] = [row for row in research['passport'] if row['symbol'] != 'XAUUSD_DAILY']

    result = prepare_gold_macro_daily(snapshot, source_root=tmp_path)

    assert result['status'] == 'blocked'
    assert result['model_calls'] == 0
    assert 'no_trusted_current_spot_observation' in result['snapshot']['input_validation']['reason_codes']


def model_stub(calls, *, review='pass'):
    def invoke(**kwargs):
        calls.append(kwargs)
        if kwargs['audit_context']['caller'] == 'macro_causal_reviewer':
            if review == 'unavailable':
                raise TimeoutError('synthetic unavailable reviewer')
            result = {'checks': [{'id': i, 'passed': review == 'pass', 'reason': 'Synthetic check'} for i in range(len(json.loads(kwargs['messages'][1]['content'])['questions']))]}
        else:
            result = response()
            result['reader_narrative'] = '## 一句话结论\n\n合成测试正文：已有信息仅支持条件观察，不构成真实市场判断。\n\n## 等待条件\n\n待合格完整收盘确认后重验原假设。'
        return {'content': json.dumps(result, ensure_ascii=False), 'model': 'synthetic-test-only',
                'provider': 'fixture', 'audit_id': 'synthetic-audit'}
    return invoke


@pytest.fixture
def db():
    from database.models.analysis import ensure_analysis_tables
    from database.models.task import ensure_task_tables
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    ensure_report_tables(engine)
    ensure_analysis_tables(engine)
    ensure_task_tables(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_macro_without_cme_events_or_priors_traverses_real_chain_and_api(tmp_path, monkeypatch, db):
    prepared = candidate(tmp_path)
    original = deepcopy(prepared)
    calls = []
    result = generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=tmp_path/'storage', gateway=model_stub(calls))
    assert result['status'] == 'generated'
    assert len(calls) == 2
    assert {c['audit_context']['caller'] for c in calls} == {'research_synthesis.enrich_research_coordinator', 'macro_causal_reviewer'}
    assert prepared == original
    directory = Path(result['bundle']['paths'][0]).parent
    text = (directory/'final_report.md').read_text()
    assert text.startswith('# 2026-10-05 黄金宏观日报（手动研究候选）') and '合成测试正文' in text
    assert not list((tmp_path/'storage').rglob('strategy_card.json'))
    record = register_gold_macro_daily_bundle(db, directory=directory, storage_root=tmp_path/'storage')
    db.commit()
    item = db.get(ReportItem, record['report_id'])
    before = item.updated_at
    assert register_gold_macro_daily_bundle(db, directory=directory, storage_root=tmp_path/'storage')['created'] is False
    assert item.updated_at == before
    retry = complete_gold_macro_daily(prepared, AgentOutput.model_validate(result['coordinator']), storage_root=tmp_path/'storage')
    assert retry['bundle']['skipped']
    with pytest.raises(FileExistsError):
        generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=tmp_path/'storage', gateway=lambda **_: pytest.fail('no paid repeat'))

    from apps.api.routes.reports_routes import router
    from apps.api.services.page_data_boundary import PageDataBoundaryMiddleware, sanitize_page_payload
    from database.models.engine import get_db
    from apps.api.services.report_reading import detail
    monkeypatch.setattr(detail._storage, '_PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(detail._storage, '_try_db_session', lambda: Session(db.bind))
    monkeypatch.setenv('STORAGE_ROOT', str(tmp_path/'storage'))
    app = FastAPI()
    app.add_middleware(PageDataBoundaryMiddleware)
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        from apps.api.services.report_index_service import list_reports_index
        from apps.api.services.report_reading import authority
        from apps.output import final_report
        from unittest.mock import Mock

        monkeypatch.setattr(authority, "_bundle_proofs", {})
        verified = Mock(wraps=final_report.verify_gold_macro_daily_bytes)
        monkeypatch.setattr(final_report, "verify_gold_macro_daily_bytes", verified)
        index = list_reports_index()['reports']
        assert list_reports_index()['reports'] == index
        assert verified.call_count == 1
        metadata = dict(item.report_metadata)
        item.report_metadata = {**metadata, "input_sha256": "wrong"}
        db.commit()
        assert all(row["report_id"] != item.report_id for row in list_reports_index()["reports"])
        item.report_metadata = metadata
        lifecycle = item.lifecycle_status
        item.lifecycle_status = "purged"
        db.commit()
        assert all(row["report_id"] != item.report_id for row in list_reports_index()["reports"])
        item.lifecycle_status = lifecycle
        db.commit()
        assert any(row["report_id"] == item.report_id for row in list_reports_index()["reports"])
        assert verified.call_count == 1
        selected = next(row for row in index if row['report_id'] == record['report_id'])
        assert selected['type'] == 'gold_macro_daily'
        assert selected['publish_allowed'] is False and selected['output_mode'] == 'candidate'
        assert selected['analysis_cutoff'] == prepared['snapshot']['snapshot_time']
        actual = client.get(f"/api/reports/{record['report_id']}")
        assert actual.status_code == 200, actual.text
        body = actual.json()
        assert body['report_identity']['quality_eligible'] is True
        assert body['report_identity']['publish_allowed'] is False
        assert body['report_identity']['execution_ready'] is False
        assert body['report_identity']['research_quality'] == 'not_evaluated'
        assert body['report_identity']['model_review_status'] == 'pass'
        assert body['report_identity']['review_status'] == body['review_status'] == 'pending'
        assert body['research_identity']['data_as_of'] == prepared['snapshot']['snapshot_time']
        assert body['research_identity']['snapshot_id'] == prepared['snapshot']['snapshot_id']
        assert selected['research_identity']['data_as_of'] == body['research_identity']['data_as_of']
        md = client.get(f"/api/reports/{record['report_id']}/analysis")
        assert md.status_code == 200 and md.json()['content'] == text
        evidence = client.get(f"/api/reports/{record['report_id']}/evidence")
        assert evidence.status_code == 200
        assert evidence.json()['content'] == sanitize_page_payload(json.loads((directory/'structured_report.json').read_text()))
        assert not any(w['code'] == 'report-artifacts-partial' for w in body['warnings'])
        (directory/'final_report.md').write_text(text + '\n篡改')
        assert client.get(f"/api/reports/{record['report_id']}/analysis").status_code == 404
        assert not any(row['report_id'] == record['report_id'] for row in list_reports_index()['reports'])

        # Matching outer registry hashes must trigger validation of the changed bundle.
        (directory / "final_report.md").write_text(text)
        structured = directory / "structured_report.json"
        changed = json.loads(structured.read_bytes())
        changed["execution_ready"] = True
        structured.write_text(json.dumps(changed))
        digest = sha256(structured.read_bytes()).hexdigest()
        artifact = next(row for row in db.query(ReportArtifact).filter_by(report_id=item.report_id)
                        if Path(row.file_path).name == structured.name)
        artifact.sha256 = digest
        item.report_metadata = {**metadata, "artifact_sha256": {**metadata["artifact_sha256"], structured.name: digest}}
        db.commit()
        before_attempt = verified.call_count
        assert all(row["report_id"] != item.report_id for row in list_reports_index()["reports"])
        assert verified.call_count == before_attempt + 1


@pytest.mark.parametrize('review', ['fail', 'unavailable'])
def test_rejected_review_retains_draft_without_bundle(tmp_path, review):
    prepared = candidate(tmp_path)
    result = generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=tmp_path/'storage', gateway=model_stub([], review=review))
    assert result['status'] == 'blocked'
    assert result['coordinator']['input_payload']['research_synthesis']['analysis']
    assert not list((tmp_path/'storage').rglob('final_report.md'))


def test_changed_archive_or_messages_stop_before_model(tmp_path):
    prepared = candidate(tmp_path)
    bad = deepcopy(prepared)
    bad['messages'][-1]['content'] += 'changed'
    with pytest.raises(ValueError, match='frozen_macro_daily_input_changed'):
        generate_gold_macro_daily(bad, source_root=tmp_path, storage_root=tmp_path/'storage', gateway=lambda **_: pytest.fail('must not call'))
    (tmp_path/'raw/test.json').write_text('{}')
    # Bind a known digest before changing raw bytes; native archive validation
    # must reject it rather than dropping the last good source then proceeding.
    saved = deepcopy(prepared['snapshot'])
    frame = saved['daily_research']['execution_timeframes']['timeframes']['15m']
    frame['source_refs'][0]['sha256'] = sha256(b'original').hexdigest()
    saved.pop('input_validation', None)
    checked = prepare_gold_macro_daily(saved, source_root=tmp_path)
    assert checked['status'] == 'blocked' and checked['model_calls'] == 0


def test_daily_study_reaches_model_without_automatic_chart_and_archived_chart_stays_bound(tmp_path, db, monkeypatch):
    from datetime import date, timedelta
    from apps.api.routes.reports_routes import router
    from apps.api.services import _storage
    from apps.features.research.factor_response import compare_factor, study_digest
    from database.models.engine import get_db

    original = candidate(tmp_path)["snapshot"]
    days = [date(2026, 8, 1) + timedelta(days=i) for i in range(61)]
    gold = {d: 3500 + i + i % 5 for i, d in enumerate(days) if d.weekday() < 5}
    rates = {d: 3.5 + (i % 7) / 100 for i, d in enumerate(days) if d in gold}
    row = compare_factor(gold, rates, key="rate", label="收益率", family="利率", change_unit="bp", source="fixture")
    study = {"schema_version": "gold_factor_study.v1", "as_of": original["snapshot_time"].replace("Z", "+00:00"),
             "daily": [row], "intraday": [], "lineage": {}}
    original["input_snapshot_ids"]["gold_factor_study"] = study_digest(study)
    original["gold_factor_study"] = study
    prepared = prepare_gold_macro_daily(original, source_root=tmp_path)
    assert prepared["model_input"]["gold_factor_study"]["daily"][0]["window20"] == row["window20"]
    root = tmp_path / "storage"
    result = generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=root, gateway=model_stub([]))
    directory = Path(result["bundle"]["paths"][0]).parent
    main = directory / "final_report.md"
    assert "因子与黄金的关系" not in main.read_text() and not list(directory.glob("*.svg"))
    assert json.loads((directory / "structured_report.json").read_bytes())["analysis_input"]["gold_factor_study"] == study
    # Exercise the asset reader on an archived edition that carried its own figure.
    from apps.renderer.markdown.factor_response import factor_chart_name, factor_report_appendix
    appendix, svg = factor_report_appendix(study)
    figure = directory / factor_chart_name(svg)
    figure.write_text(svg)
    main.write_text(main.read_text().rstrip() + "\n\n" + appendix + "\n")
    archive = directory / "structured_report.json"
    data = json.loads(archive.read_bytes())
    data["content_sha256"]["final_report.md"] = sha256(main.read_bytes()).hexdigest()
    data["rendering_version"] = "gold_macro_daily.rendering.v1.3"
    archive.write_text(json.dumps(data, ensure_ascii=False))
    registered = register_gold_macro_daily_bundle(db, directory=directory, storage_root=root)
    db.commit()
    monkeypatch.setattr(_storage, "_PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(_storage, "_try_db_session", lambda: Session(db.bind))
    monkeypatch.setenv("STORAGE_ROOT", str(root))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    url = f"/api/reports/{registered['report_id']}/asset/analysis_md/{figure.name}"
    with TestClient(app) as client:
        picture = client.get(url)
        assert picture.status_code == 200 and picture.content == figure.read_bytes()
        assert picture.headers["content-type"].startswith("image/svg+xml")
        figure.write_text("<svg/>")
        assert client.get(url).status_code == 404


@pytest.mark.parametrize('historical', [False, True])
def test_next_edition_only_replays_published_unchanged_watch(tmp_path, db, historical):
    from datetime import UTC, datetime, timedelta
    from apps.features.research.factor_response import study_digest
    from apps.features.research.turn_watch import BAR, freeze_turn_watch
    from apps.worker.gold_turn_review import _previous_watch
    from tests.features.research.test_gold_turn_watch import bars_at

    original = candidate(tmp_path)["snapshot"]
    cutoff = datetime.fromisoformat(original["snapshot_time"]).astimezone(UTC)
    grid = cutoff.replace(minute=cutoff.minute//15*15, second=0, microsecond=0)
    watch = freeze_turn_watch(bars_at(grid-6*BAR), cutoff)
    study = {"schema_version": "gold_factor_study.v1", "as_of": cutoff.isoformat(),
             "daily": [], "intraday": [], "lineage": {}, "turn_watch": watch, "turn_review": None}
    original["gold_factor_study"] = study
    original["input_snapshot_ids"]["gold_factor_study"] = study_digest(study)
    prepared = prepare_gold_macro_daily(original, source_root=tmp_path)
    assert prepared["model_input"]["gold_factor_study"]["turn_watch"] == watch
    root = tmp_path/"storage"
    result = generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=root,
                                       gateway=model_stub([]), scheduled_for=cutoff)
    directory = Path(result["bundle"]["paths"][0]).parent
    main = directory/"final_report.md"
    assert "本版观察价位" not in main.read_text()
    if not historical:
        current = register_gold_macro_daily_bundle(db, directory=directory, storage_root=root)
        assert "gold_turn_watch" not in db.get(ReportItem, current["report_id"]).report_metadata
        return
    # Legacy editions explicitly printed their watch before it was eligible for replay.
    from apps.renderer.markdown.gold_turn import turn_section
    main.write_text(main.read_text() + "\n" + turn_section(study))
    archive = directory / "structured_report.json"
    data = json.loads(archive.read_bytes())
    data["content_sha256"]["final_report.md"] = sha256(main.read_bytes()).hexdigest()
    data["rendering_version"] = "gold_macro_daily.rendering.v1.3"
    archive.write_text(json.dumps(data, ensure_ascii=False))
    assert not list(directory.glob("*.svg"))
    record = register_gold_macro_daily_bundle(db, directory=directory, storage_root=root)
    item = db.get(ReportItem, record["report_id"])
    assert item.report_metadata["gold_turn_watch"] == watch
    released = cutoff + timedelta(hours=1, minutes=4)
    for obj in [item, *item.artifacts]:
        obj.created_at = obj.updated_at = released
    db.commit()
    def prior(at):
        return _previous_watch(db, at, "later-edition", root)
    assert prior(cutoff + timedelta(hours=1)) is None
    verified = prior(released + BAR)
    assert verified["available_at"] == released.isoformat()
    assert verified["report_id"] == record["report_id"] and verified["watch"] == watch
    main.write_text("changed body")
    assert prior(released + BAR) is None


def test_gateway_is_never_implicit(tmp_path):
    prepared = candidate(tmp_path)
    with pytest.raises(ValueError, match='explicit_authorized_gateway_required'):
        generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=tmp_path/'storage', gateway=None)


@pytest.mark.parametrize('hook,count', [
    ('on_generation_result', 1), ('before_review', 1), ('on_research_result', 2),
])
def test_checkpoint_callback_failure_escapes_without_fallback_or_more_calls(tmp_path, hook, count):
    prepared, calls = candidate(tmp_path), []

    def failed(*_args):
        raise OSError('synthetic persistence failure')

    with pytest.raises(OSError, match='synthetic persistence failure'):
        generate_gold_macro_daily(
            prepared, source_root=tmp_path, storage_root=tmp_path/'storage',
            gateway=model_stub(calls), **{hook: failed})
    assert len(calls) == count
    assert not list((tmp_path/'storage').rglob('final_report.md'))


def test_old_model_cannot_be_rebound_and_registry_rejects_tamper(tmp_path, db):
    prepared = candidate(tmp_path)
    result = generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=tmp_path/'storage', gateway=model_stub([]))
    changed = deepcopy(prepared)
    changed['snapshot']['snapshot_id'] += '-new'
    rejected = complete_gold_macro_daily(changed, AgentOutput.model_validate(result['coordinator']), storage_root=tmp_path/'new-storage')
    assert rejected['status'] == 'blocked'
    directory = Path(result['bundle']['paths'][0]).parent
    (directory/'audit_report.md').write_text('tampered')
    with pytest.raises(ValueError, match='content_hash'):
        register_gold_macro_daily_bundle(db, directory=directory, storage_root=tmp_path/'storage')
    assert db.get(ReportItem, result['report_id']) is None


def test_unavailable_query_lineage_registers_without_rewriting_frozen_bundle(tmp_path, db):
    snapshot = candidate(tmp_path)['snapshot']
    missing = {'source': 'cot_snapshot_query', 'reference': 'query://COT_GOLD/noncomm_net',
               'raw_path': None, 'retrieved_at': snapshot['snapshot_time'],
               'qualification_reason': 'no_eligible_cot_candidate'}
    snapshot['source_refs'].append(missing)
    prepared = prepare_gold_macro_daily(snapshot, source_root=tmp_path)
    result = generate_gold_macro_daily(prepared, source_root=tmp_path,
                                      storage_root=tmp_path/'storage', gateway=model_stub([]))
    directory = Path(result['bundle']['paths'][0]).parent
    frozen = {p.name: p.read_bytes() for p in directory.iterdir()}
    record = register_gold_macro_daily_bundle(db, directory=directory, storage_root=tmp_path/'storage')
    db.commit()
    item = db.get(ReportItem, record['report_id'])
    projected = next(ref for ref in item.source_refs if ref.get('source') == missing['source'])
    assert projected == {**missing, 'source_ref': 'cot_snapshot_query'}
    assert all(artifact.source_refs == item.source_refs for artifact in item.artifacts)
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == frozen
    assert missing in json.loads(frozen['structured_report.json'])['source_refs']


def test_window_transport_fingerprint_is_stable_across_process_hash_seeds():
    import os
    import subprocess
    import sys

    script = '''
import json
from apps.analysis.agents.research_input import _project_market_windows, _project_chart_window_tables
data = {'series_health': [{'ticker': 'OANDA:XAUUSD', 'symbol': 'XAUUSD', 'status': 'available'}],
        'windows': [{'group': 'gold_dxy', 'window_start': '2026-10-16T04:00:00Z',
                     'window_end': '2026-10-16T04:15:00Z', 'status': 'available',
                     'changes': [{'ticker': 'OANDA:XAUUSD', 'symbol': 'XAUUSD',
                                  'start_close': 4100.0, 'end_close': 4101.0,
                                  'change_pct': 0.02439, 'unit': 'USD/oz'}]}]}
projected = _project_market_windows(data)
_project_chart_window_tables(projected)
table = projected['changes_table']
assert dict(zip(table['columns'], table['rows'][0]))['end_close'] == 4101.0
print(json.dumps(projected, sort_keys=True))
'''
    results = [subprocess.check_output([sys.executable, '-c', script],
               env={**os.environ, 'PYTHONHASHSEED': seed}) for seed in ('1', '9876')]
    assert results[0] == results[1]


def test_five_minute_context_uses_only_a_validated_closed_bar(tmp_path):
    from datetime import datetime, timedelta

    snapshot = valid_snapshot(tmp_path)
    snapshot['gold_workflow'].update(reader_report_version='gold_reader.v4',
                                     reader_presentation='gold_reader.research.v1')
    frames = snapshot['daily_research']['execution_timeframes']['timeframes']
    frame = deepcopy(frames['15m'])
    frame.update(timeframe='5m', interval='5min', raw_path='raw/five.json')
    frame['source_refs'][0]['raw_path'] = frame['raw_path']
    last = datetime.fromisoformat(frame['closed_before'])
    for i, bar in enumerate(reversed(frame['bars'])):
        close = last - timedelta(minutes=5*i)
        bar.update(open_time=(close-timedelta(minutes=5)).isoformat(), close_time=close.isoformat())
    (tmp_path / frame['raw_path']).write_text(json.dumps({'bars': frame['bars']}))
    frames['5m'] = frame
    prepared = prepare_gold_macro_daily(snapshot, source_root=tmp_path)
    aux = prepared['model_input']['auxiliary_5m_observation']
    assert aux['role'] == 'context_only'
    assert aux['bar']['close'] == frame['bars'][-1]['close']
    frame['status'] = 'stale'
    rejected = prepare_gold_macro_daily(snapshot, source_root=tmp_path)
    assert 'auxiliary_5m_observation' not in rejected['model_input']
