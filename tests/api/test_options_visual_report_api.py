"""Visual routes serve an immutable prepared DB document, never files."""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from apps.api.routes.options_routes import api_options_visual_report, api_options_visual_report_latest
from apps.api.services import options_service
from database.queries.cme_readmodel import CmePublishedDocument


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    with Session(engine) as session:
        yield session
    engine.dispose()


def stub_paired_document(monkeypatch, document):
    calls = []
    snapshot = replace(document, content={"gex": {"by_expiry": {"AUG26": {"summary": {"net_gex": 5}}}}})

    def read(session, **kwargs):
        calls.append(kwargs)
        return snapshot if kwargs["kind"] == "snapshot" else document

    monkeypatch.setattr(options_service, "read_cme_published_document", read)
    return calls


def test_visual_latest_is_prepared_html_with_database_identity(db, monkeypatch):
    html = "<html><body>prepared visual</body></html>"
    calls = stub_paired_document(monkeypatch, CmePublishedDocument(
        "available", trade_date=date(2026, 5, 19), result_id="db-result", structure_result_id="db-result",
        run_id="published-run", content=html,
    ))
    data = options_service.get_options_visual_report_html(db=db)
    assert data == {"trade_date": "2026-05-19", "run_id": "published-run", "content": html,
                    "format": "html", "path": "database://cme_serving_document/db-result/html"}
    assert calls[0]["kind"] == "html" and calls[0]["trade_date"] is None
    assert calls[1]["kind"] == "snapshot" and calls[1]["trade_date"] == date(2026, 5, 19)
    assert calls[1]["run_id"] == "published-run"


def test_visual_explicit_historical_date_and_run_are_preserved(db, monkeypatch):
    html = "<main>persisted old report</main>"
    calls = stub_paired_document(monkeypatch, CmePublishedDocument(
        "available", trade_date=date(2020, 5, 7), result_id="old-db-result", structure_result_id="old-db-result",
        run_id="exact-run", content=html,
    ))
    data = api_options_visual_report(date="2020-05-07", run_id="exact-run", db=db)
    assert data["content"] == html and data["run_id"] == "exact-run"
    assert calls[0]["trade_date"] == "2020-05-07" and calls[0]["run_id"] == "exact-run"


@pytest.mark.parametrize("reason,code", [("publication_missing", 404), ("document_not_ready", 503), ("run_not_current", 409), ("active_barrier", 409)])
def test_unavailable_visual_keeps_error_status_without_rendering(db, monkeypatch, reason, code):
    monkeypatch.setattr(options_service, "read_cme_published_document", lambda *args, **kwargs:
        CmePublishedDocument("missing" if reason == "publication_missing" else "blocked", reason=reason))
    def forbidden(*args, **kwargs):
        raise AssertionError("HTTP must not render a missing projection")
    monkeypatch.setattr("apps.analysis.options.visual_report.build_options_visual_report_vm", forbidden)
    with pytest.raises(HTTPException) as exc:
        api_options_visual_report_latest(db=db)
    assert exc.value.status_code == code
    assert exc.value.detail["reason"] == reason


def test_visual_files_cannot_supply_missing_database_document(db, monkeypatch, tmp_path):
    decoy = tmp_path / "storage/outputs/cme/2026-05-19/newer-file/options_visual_report.html"
    decoy.parent.mkdir(parents=True)
    decoy.write_text("<html>file decoy must never be served</html>")
    monkeypatch.setattr(options_service, "_PROJECT_ROOT", tmp_path)
    with monkeypatch.context() as guard:
        def forbidden(*args, **kwargs):
            raise AssertionError("visual routes cannot read files")
        guard.setattr(Path, "read_text", forbidden)
        guard.setattr(Path, "read_bytes", forbidden)
        with pytest.raises(HTTPException) as exc:
            api_options_visual_report(date="2026-05-19", run_id="newer-file", db=db)
        assert exc.value.status_code == 503
        assert exc.value.detail["reason"] == "schema_not_ready"
