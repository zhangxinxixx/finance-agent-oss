"""The session research is fixed. Its independent price-action view belongs to Strategy."""
from datetime import date, datetime, timedelta, UTC

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.routes.live_strategy_routes import router
from apps.api.services import session_strategy as service
from database.models.engine import get_db
from database.models.report import ReportArtifact, ReportBase, ReportItem

PATH = "/api/live-strategy/session-pa"


@pytest.fixture
def client(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ReportBase.metadata.create_all(engine)
    api = FastAPI()
    api.include_router(router)
    now = datetime.now(UTC)
    with Session(engine) as db:
        for key, status, age in [("today", "generated", 2), ("replay", "archived", 1), ("future", "generated", -1)]:
            item = ReportItem(report_id=key, asset="XAUUSD", title="金价", family="gold_session_research_markdown",
                              trade_date=date.today(), created_at=now - timedelta(hours=age), lifecycle_status=status,
                              report_metadata={"analysis_cutoff": now.isoformat()})
            item.artifacts = [ReportArtifact(artifact_id=key, artifact_type="analysis_md", file_path=str(tmp_path/key),
                                              is_primary=True, artifact_metadata={"session_pa": {"data": key}})]
            db.add(item)
        db.commit()
        api.dependency_overrides[get_db] = lambda: db
        monkeypatch.setattr(service._storage, "report_storage_root", lambda: tmp_path)
        monkeypatch.setattr(service, "verified_session_bundle", lambda *_: True)
        monkeypatch.setattr(service, "reader_pa", lambda root, item, primary, revision: (
            dict(report_id=item.report_id, revision=primary.artifact_metadata["session_pa"]["data"], historical=False,
                 as_of=now.isoformat(), market_close=(now + timedelta(hours=1)).isoformat(), execution_ready=False),
            "private archive"))
        with TestClient(api) as http:
            yield http


def test_latest_pinned_and_unavailable_edition_are_distinct(client):
    live = client.get(PATH).json()
    assert live["report_id"] == "today" and not live["historical"] and not live["execution_ready"]
    pinned = client.get(PATH, params={"report_id": "replay"})
    assert pinned.json()["revision"] == "replay" and pinned.json()["historical"] is True
    assert "private archive" not in pinned.text
    for absent in ("unknown", "future"):
        assert client.get(PATH, params={"report_id": absent}).status_code == 404


def test_invalid_revision_never_borrows_latest_or_returns_a_trade(client, monkeypatch):
    def invalid(*args):
        raise ValueError("hash mismatch")
    monkeypatch.setattr(service, "reader_pa", invalid)
    assert client.get(PATH, params={"report_id": "replay"}).status_code == 409
    monkeypatch.setattr(service, "verified_session_bundle", lambda *_: False)
    assert client.get(PATH).json() is None
    assert client.get(PATH, params={"report_id": "today"}).status_code == 404
