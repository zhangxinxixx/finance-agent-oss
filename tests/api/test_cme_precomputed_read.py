"""Real producer followed by HTTP reads with every calculation path disabled."""
import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from apps.api.main import app
from apps.api.services.options_service import get_options_snapshot
from apps.api.services.page_data_boundary import project_http_payload
from apps.worker.pipelines.cme import run_cme_step
from database.models.cme_results import CmeResultVersion
from database.models.cme_serving import CmeServingDocument
from database.models.engine import get_db
from tests.database.test_cme_results import pg as pg_fixture
from tests.worker.test_cme_persistence import ingest

pg = pg_fixture


def test_real_http_reads_prepared_bodies_without_files_source_rows_math_or_writes(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path)
        produced = run_cme_step('option_wall', state, db=db, storage_root=tmp_path, run_id='http-precomputed')
        assert produced['persistence']['publication_status'] == 'published'
        documents = list(db.scalars(select(CmeServingDocument)))
        stored = {(row.result_id, row.kind): row.body_text for row in documents}
        structure = produced['persistence']['result_id']
        assert len(stored) == 24
        # The existing HTTP boundary removes internal filesystem references
        # from stored source evidence while retaining its financial fields.
        stored_snapshot = json.loads(stored[structure, 'snapshot'])
        expected_snapshot = project_http_payload('/api/options/snapshot', stored_snapshot)
        db.commit()
        def get_test_db():
            yield db
        app.dependency_overrides[get_db] = get_test_db
        def forbidden(*args, **kwargs):
            raise AssertionError('HTTP must only read precomputed published documents')
        for path in (
            'apps.analysis.options.decision.build_options_decision',
            'apps.analysis.options.snapshot.build_options_snapshot',
            'apps.analysis.options.snapshot.snapshot_to_dict',
            'apps.analysis.options.persistence.get_structure_result',
            'apps.analysis.options.persistence.get_decision_result',
            'apps.renderer.html.options_visual.render_options_visual_html',
            'apps.worker.pipelines.cme_persistence.generate_cme_serving_documents',
            'database.queries.warehouse_cme.get_cme_option_rows',
        ):
            monkeypatch.setattr(path, forbidden)
        statements = []
        def capture(_conn, _cursor, sql, _parameters, _context, _many):
            statements.append(sql)
        event.listen(engine, 'before_cursor_execute', capture)
        try:
            with TestClient(app) as client, monkeypatch.context() as files:
                files.setattr(Path, 'read_text', forbidden)
                files.setattr(Path, 'read_bytes', forbidden)
                assert get_options_snapshot("2026-10-22", db=db) == {
                    **stored_snapshot, "quality_snapshot_id": structure,
                }
                for _ in range(2):
                    response = client.get('/api/options/snapshot?date=2026-10-22')
                    assert response.status_code == 200, response.text
                    assert response.json() == {
                        **expected_snapshot,
                        "quality_snapshot_id": structure,
                        'active_expiries': ['DEC26'],
                        'expiry_selection': {
                            'selected_expiries': ['DEC26'], 'all_expiry_count': 1,
                            'hidden_expiry_count': 0, 'policy': 'nearest_two_plus_10pct_oi_share_cap_3',
                        },
                    }
                    for lookback in (1, 5, 20):
                        response = client.get(f'/api/options/decision?date=2026-10-22&lookback_days={lookback}')
                        assert response.status_code == 200, response.text
                        assert response.json()['meta']['lookback_days'] == lookback
                        assert response.json()['meta']['input_snapshot_ids'] == [structure]
                    assert client.get('/api/options/report?date=2026-10-22').json()['content'] == stored[structure, 'markdown']
                    html = client.get('/api/options/visual-report?date=2026-10-22&run_id=http-precomputed')
                    assert html.status_code == 200
                    assert html.json()['content'] == stored[structure, 'html']
                    wrong_run = client.get('/api/options/visual-report?date=2026-10-22&run_id=other')
                    assert wrong_run.status_code == 409
                    assert wrong_run.json()['detail']['reason'] == 'run_not_current'
                    assert client.get('/api/options/snapshot?date=2000-01-01').status_code == 404
            assert statements and all(sql.lstrip().upper().startswith('SELECT') for sql in statements)
            assert not any('dwh_fact_cme_option' in sql.lower() for sql in statements)
        finally:
            event.remove(engine, 'before_cursor_execute', capture)
            app.dependency_overrides.pop(get_db, None)
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 21
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 24
