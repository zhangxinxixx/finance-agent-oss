"""CME read failures retain availability/qualification meaning at HTTP boundaries."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.routes import options_routes
from apps.api.services import options_service
from tests.api import test_options_reader_isolation as reader_fixtures
from database.models.engine import get_db
from database.queries.cme_readmodel import CmePublishedDocument, CmeReadModelUnavailable

isolated_postgres = reader_fixtures.isolated_postgres

PATHS = ["snapshot", "decision", "report", "visual-report", "visual-report/latest", "dates"]


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    app = FastAPI()
    app.include_router(options_routes.router)
    def dependency():
        with Session(engine) as session:
            yield session
    app.dependency_overrides[get_db] = dependency
    with TestClient(app) as value:
        yield value
    engine.dispose()


def test_quality_snapshot_id_follows_the_publication_result(monkeypatch):
    content = {"snapshot_id": "published-structure", "trade_date": "2026-11-25"}

    def document(result_id):
        return CmePublishedDocument("available", result_id=result_id, content=dict(content))

    monkeypatch.setattr(options_service, "_document", lambda *_args, **_kwargs: document("published-structure"))
    matched = options_service.get_options_snapshot("2026-11-25")
    assert matched["quality_snapshot_id"] == "published-structure"
    assert matched["snapshot_id"] == "published-structure"

    monkeypatch.setattr(options_service, "_document", lambda *_args, **_kwargs: document("other-result"))
    mismatched = options_service.get_options_snapshot("2026-11-25")
    assert mismatched["snapshot_id"] == "published-structure"
    assert "quality_snapshot_id" not in mismatched


@pytest.mark.parametrize(
    ("second_net", "expected_total", "expected_direction"),
    [(None, None, None), (0, 5, "positive"), (-5, 0, "neutral")],
)
def test_historical_snapshot_http_preserves_net_gex_coverage(
    client, monkeypatch, second_net, expected_total, expected_direction,
):
    content = {
        "trade_date": "2026-10-13",
        "data_source": {"expiries": ["OCT26", "NOV26"]},
        "gex": {
            "netgex_aggregate": {},
            "by_expiry": {
                "OCT26": {"summary": {"net_gex": 5}},
                "NOV26": {"summary": {"net_gex": second_net}},
            },
        },
    }
    monkeypatch.setattr(options_service, "read_cme_published_document",
                        lambda *args, **kwargs: CmePublishedDocument("available", content=content))
    response = client.get("/api/options/snapshot", params={"date": content["trade_date"]})
    assert response.status_code == 200, response.text
    gex = response.json()["gex"]
    assert gex["netgex_aggregate"] == {"net_gex": expected_total, "net_gex_direction": expected_direction}
    assert gex["by_expiry"]["OCT26"]["summary"]["net_gex"] == 5
    assert gex["by_expiry"]["NOV26"]["summary"]["net_gex"] == second_net


def _fail(error):
    def fail(*args, **kwargs):
        raise error
    return fail


@pytest.mark.parametrize("path", PATHS)
def test_database_errors_are_safe_503_on_every_endpoint(client, monkeypatch, path):
    error = OperationalError("SELECT private_secret FROM /private/storage", {},
                             Exception("postgresql://user:secret@private-host/db"))
    monkeypatch.setattr(options_service, "read_cme_published_document", _fail(error))
    monkeypatch.setattr(options_service, "list_cme_published_dates", _fail(error))
    response = client.get('/api/options/' + path)
    assert response.status_code == 503
    assert response.json()["detail"]["reason"] == "database_unavailable"
    assert response.json()["detail"]["message"]
    for private in ("SELECT", "private", "secret", "postgresql", "storage"):
        assert private not in response.text


@pytest.mark.parametrize("path", PATHS)
def test_real_missing_schema_is_503_not_missing_or_empty_dates(client, path):
    response = client.get('/api/options/' + path)
    assert response.status_code == 503
    assert response.json()["detail"]["reason"] == "schema_not_ready"


@pytest.mark.parametrize("reason,code", [
    ("document_not_ready", 503), ("schema_not_ready", 503),
    ("active_barrier", 409), ("source_changed", 409), ("source_not_ready", 409),
    ("result_quality_blocked", 409), ("publication_chain_unproven", 409),
    ("publication_time_unproven", 409), ("page_bundle_incomplete", 409),
    ("document_hash_mismatch", 409), ("document_invalid", 409),
    ("document_identity_mismatch", 409), ("run_not_current", 409),
])
@pytest.mark.parametrize("path", PATHS[:-1])
def test_publication_and_document_blocks_keep_reason(client, monkeypatch, path, reason, code):
    monkeypatch.setattr(options_service, "read_cme_published_document", lambda *a, **kw:
        CmePublishedDocument("blocked", reason=reason))
    response = client.get('/api/options/' + path)
    assert response.status_code == code
    assert response.json()["detail"]["reason"] == reason
    assert response.json()["detail"]["message"]


@pytest.mark.parametrize("path", PATHS[:-1])
def test_only_true_missing_publication_is_404(client, monkeypatch, path):
    monkeypatch.setattr(options_service, "read_cme_published_document", lambda *a, **kw:
        CmePublishedDocument("missing", reason="publication_missing"))
    response = client.get('/api/options/' + path)
    assert response.status_code == 404
    assert response.json()["detail"]["reason"] == "publication_missing"


def test_dates_distinguish_valid_empty_from_schema_not_ready(client, monkeypatch):
    monkeypatch.setattr(options_service, "list_cme_published_dates", lambda *a: [])
    assert client.get('/api/options/dates').json() == {"dates": []}
    monkeypatch.setattr(options_service, "list_cme_published_dates", _fail(CmeReadModelUnavailable("schema_not_ready")))
    response = client.get('/api/options/dates')
    assert response.status_code == 503 and response.json()["detail"]["reason"] == "schema_not_ready"


def test_unrecognized_reason_cannot_expose_private_details(client, monkeypatch):
    monkeypatch.setattr(options_service, "read_cme_published_document", lambda *a, **kw:
        CmePublishedDocument("blocked", reason="SELECT postgresql://user:password@host /private/path"))
    response = client.get('/api/options/snapshot')
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "publication_blocked"
    assert "password" not in response.text and "SELECT" not in response.text and "/private" not in response.text


@pytest.mark.parametrize("content", ["not-json", "[]", "null"])
def test_invalid_json_document_does_not_become_missing(client, monkeypatch, content):
    monkeypatch.setattr(options_service, "read_cme_published_document", lambda *a, **kw:
        CmePublishedDocument("available", content=content))
    response = client.get('/api/options/snapshot')
    assert response.status_code == 409 and response.json()["detail"]["reason"] == "document_invalid"


def test_absent_connection_does_not_become_missing(monkeypatch):
    monkeypatch.setattr(options_service, "_try_db_session", lambda: None)
    with pytest.raises(options_service.CmeOptionsReadError) as exc:
        options_service.get_options_snapshot()
    assert exc.value.reason == 'database_unavailable' and exc.value.status_code == 503


@pytest.mark.parametrize("reason", ["database_unavailable", "active_barrier"])
@pytest.mark.parametrize("phase", ["dates", "snapshot"])
def test_module_signal_exposes_unavailable_reason_without_claiming_available_dates(monkeypatch, reason, phase):
    from apps.api.services.module_signals import _build_cme_signal
    monkeypatch.setattr(options_service, "list_options_report_dates",
                        _fail(options_service.CmeOptionsReadError(reason)) if phase == "dates" else lambda: ["2026-10-25"])
    monkeypatch.setattr(options_service, "get_options_snapshot", _fail(options_service.CmeOptionsReadError(reason)))
    value = _build_cme_signal()
    assert value["status"] == "unavailable" and value["reason"] == reason
    assert value["summary"] and value["source_refs"] == []


@pytest.mark.parametrize("reason", ["database_unavailable", "active_barrier"])
def test_dashboard_preserves_cme_read_failure_without_promoting_raw_facts(monkeypatch, reason):
    from apps.api.services import dashboard_service as service
    monkeypatch.setattr(service, 'get_dashboard_research_context', lambda: None)
    monkeypatch.setattr(service, '_get_dashboard_current_market', lambda: None)
    monkeypatch.setattr(service, 'get_options_snapshot', _fail(options_service.CmeOptionsReadError(reason)))
    monkeypatch.setattr(service, 'get_market_tickers', lambda: {'tickers': {}})
    monkeypatch.setattr(service, 'get_macro_latest', lambda: None)
    monkeypatch.setattr(service, 'list_reports_index', lambda: {'reports': []})
    monkeypatch.setattr(service, 'list_recent_tasks', lambda *a: [])
    monkeypatch.setattr(service, 'get_data_source_statuses', lambda: {'sources': []})
    monkeypatch.setattr(service, 'build_dashboard_agent_summary', lambda: {})
    monkeypatch.setattr(service, '_load_gold_macro_overview', lambda: None)
    monkeypatch.setattr(service, '_load_dashboard_strategy', lambda *a: None)
    value = service.get_dashboard_summary()
    assert value['module_status']['options'] == 'unavailable'
    assert value['options']['status'] == 'unavailable' and value['options']['reason'] == reason
    assert f'options: {reason}' in value['warnings']


@pytest.mark.parametrize("reason", ["database_unavailable", "document_identity_mismatch"])
def test_live_strategy_preserves_input_failure_without_eligible_cme_input(monkeypatch, reason):
    from apps.api.services import live_strategy_service as service
    monkeypatch.setattr(service, 'get_strategy_card_read_model_latest', lambda **kw: None)
    monkeypatch.setattr(service, 'resolve_verified_gold_baseline', lambda **kw: None)
    monkeypatch.setattr(service, 'get_market_candles', lambda **kw: {'candles': []})
    monkeypatch.setattr(service, 'get_options_decision', _fail(options_service.CmeOptionsReadError(reason)))
    value = service.get_live_strategy_latest()
    assert value['data_quality']['cme_options_read']['reason'] == reason
    assert value['data_quality']['cme_options_read']['status'] == 'unavailable'
    assert value['feasibility']['execution_ready'] is False
    from apps.api.schemas.strategy import LiveStrategyLatestResponse
    LiveStrategyLatestResponse.model_validate(value)


@pytest.mark.parametrize("reason", ["database_unavailable", "active_barrier"])
def test_workspace_reports_cme_read_failure_without_500_or_false_missing(monkeypatch, reason):
    from apps.api.services import gold_workspace_service as service
    monkeypatch.setattr(service, 'get_market_macro_latest', lambda: None)
    monkeypatch.setattr(service, 'get_spot_tickers', lambda: None)
    monkeypatch.setattr(service, '_read_research', lambda: None)
    monkeypatch.setattr(service, '_read_options', _fail(options_service.CmeOptionsReadError(reason)))
    value = service.get_gold_workspace()
    assert value['cme_structure']['status'] == 'unavailable'
    assert value['cme_structure']['reason'] == reason


@pytest.mark.parametrize("reason,status", [("database_unavailable", "unavailable"), ("active_barrier", "blocked")])
def test_recompute_preview_keeps_failure_reason_without_500(monkeypatch, reason, status):
    from apps.api.services import live_strategy_recompute_service as service
    def preview(**kwargs):
        return kwargs['options_decision_loader']()
    monkeypatch.setattr(service, 'preview_runtime_live_strategy_recompute', preview)
    monkeypatch.setattr(service, 'get_options_decision', _fail(options_service.CmeOptionsReadError(reason)))
    value = service.preview_live_strategy_recompute(event_id='fed:release:1')
    assert value['status'] == status and value['reasons'] == [reason]
    assert value['execution'] is None


@pytest.mark.parametrize("path", PATHS)
def test_postgres_missing_schema_http_is_503(isolated_postgres, path):
    app = FastAPI()
    app.include_router(options_routes.router)
    def dependency():
        with Session(isolated_postgres) as session:
            yield session
    app.dependency_overrides[get_db] = dependency
    with TestClient(app) as client:
        response = client.get('/api/options/' + path)
    assert response.status_code == 503 and response.json()['detail']['reason'] == 'schema_not_ready'


def test_postgres_route_sql_failure_preserves_callers_connection_and_hides_details(isolated_postgres, monkeypatch):
    app = FastAPI()
    app.include_router(options_routes.router)
    def missing(session, **kwargs):
        session.execute(text('SELECT * FROM private_nonexistent_cme_relation'))
    monkeypatch.setattr(options_service, 'read_cme_published_document', missing)
    with isolated_postgres.connect() as connection, connection.begin(), Session(bind=connection) as caller:
        caller.execute(text('INSERT INTO reader_probe VALUES (17)'))
        app.dependency_overrides[get_db] = lambda: caller
        with TestClient(app) as client:
            response = client.get('/api/options/snapshot')
        assert response.status_code == 503 and response.json()['detail']['reason'] == 'database_unavailable'
        assert 'private_nonexistent' not in response.text and 'SELECT' not in response.text
        assert connection.in_transaction() and caller.scalar(text('SELECT value FROM reader_probe')) == 17


def test_dashboard_current_market_keeps_typed_cme_failure(monkeypatch):
    from apps.api.services import dashboard_service as service
    monkeypatch.setattr(service, 'get_options_snapshot', _fail(options_service.CmeOptionsReadError('document_not_ready')))
    monkeypatch.setattr(service, 'get_market_macro_latest', lambda: None)
    monkeypatch.setattr(service, 'get_market_tickers', lambda: {'tickers': {}})
    value = service._get_dashboard_current_market()
    assert value['options']['status'] == 'unavailable' and value['options']['reason'] == 'document_not_ready'


@pytest.mark.parametrize("path", PATHS[:-1])
def test_available_document_without_body_is_invalid_not_missing(client, monkeypatch, path):
    monkeypatch.setattr(options_service, 'read_cme_published_document', lambda *a, **kw:
        CmePublishedDocument('available', content=None))
    response = client.get('/api/options/' + path)
    assert response.status_code == 409 and response.json()['detail']['reason'] == 'document_invalid'


@pytest.mark.parametrize('gamma,expected', [(4110.0, 'Gamma 零点 ≈ 4110'), (0, 'Gamma 零点 ≈ 0'), (None, None)])
def test_module_signal_does_not_label_forward_price_as_gamma_zero(monkeypatch, gamma, expected):
    from apps.api.services.module_signals import _build_cme_signal
    monkeypatch.setattr(options_service, 'list_options_report_dates', lambda: ['2026-10-22'])
    monkeypatch.setattr(options_service, 'get_options_snapshot', lambda: {
        'trade_date': '2026-10-22',
        'data_source': {'product': 'OG', 'expiries': ['DEC26', 'JAN27']},
        'parameters': {'f_value': 9999},
        'gex': {'netgex_aggregate': {'gamma_zero': {'price': gamma}}},
    })
    signal = _build_cme_signal()
    assert '9999' not in signal['summary']
    if expected is None:
        assert 'Gamma 零点' not in signal['summary']
    else:
        assert expected in signal['summary']


def test_cme_signal_reads_one_snapshot_without_duplicate_date_discovery(monkeypatch):
    from apps.api.services.module_signals import _build_cme_signal
    calls = []
    def snapshot():
        calls.append("snapshot")
        return {"trade_date": "2026-10-22", "data_source": {"product": "OG", "expiries": ["DEC26", "JAN27"]}}
    def forbidden():
        raise AssertionError("CME signal must use its qualified snapshot date")
    monkeypatch.setattr(options_service, "get_options_snapshot", snapshot)
    monkeypatch.setattr(options_service, "list_options_report_dates", forbidden)
    signal = _build_cme_signal()
    assert calls == ["snapshot"]
    assert signal["status"] == "available"
    assert signal["source_refs"][0]["trade_date"] == "2026-10-22"
