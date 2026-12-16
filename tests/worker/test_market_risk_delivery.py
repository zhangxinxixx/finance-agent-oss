"""Exercise the draft report via its real task registry, API and immutable files."""

from datetime import UTC, date, datetime
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.routes.reports_routes import router
from apps.api.services import _storage
from apps.worker.pipelines import market_risk_weekly as weekly
from apps.worker.pipelines.policy_liquidity import build
from apps.worker.policy_liquidity_evidence import folder, version_for, weekly_context
from apps.renderer.markdown.policy_liquidity import render
from apps.runtime.immutable_artifact import immutable_text_item, immutable_json_item, write_immutable_artifact_bundle
from database.models.engine import get_db
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus
from scripts.run_market_risk_weekly import registry
from tests.worker.test_policy_liquidity_pipeline import fake_warehouse, make_manifest


DAY = date(2026, 12, 11)
UID, RID = weekly.identity(DAY, 2)


def packet():
    series = {
        key: {"2026-12-03": start, "2026-12-10": end}
        for key, start, end in [
            ("DGS10", "5.08", "4.93"),
            ("DFII10", "2.9", "2.8"),
            ("BAMLH0A0HYM2", "3.48", "3.76"),
            ("BAMLC0A0CM", "0.93", "0.97"),
            ("SOFR", "3.93", "4.15"),
            ("IORB", "3.90", "4.15"),
        ]
    }
    series["WRESBAL"] = {"2026-12-02": "2905.422", "2026-12-09": "2992.295"}
    return dict(
        schema="market_risk_weekly.v1",
        report_id=RID,
        report_type=weekly.KIND,
        run_id=str(UID),
        edition=2,
        trade_date=str(DAY),
        research_cutoff="2026-12-14T16:41:22+08:00",
        series=series,
        sources={},
        gaps=[],
        capex={"status": "unavailable"},
        notes=[],
        policy=[],
        fedwatch=None,
        leads=[],
        calendar=[],
    )


@pytest.fixture()
def db(tmp_path):
    engine = registry(tmp_path, readonly=False)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _freeze(db, root, data):
    return weekly.run(db, root, DAY, edition=2, action="freeze", prepare_packet=lambda: data)


def _generate(db, root, **kwargs):
    return weekly.run(db, root, DAY, edition=2, action="generate", **kwargs)


def test_end_to_end_combines_policy_same_freeze_read_api_and_hash_checks(tmp_path, db, monkeypatch):
    now = datetime(2026, 12, 14, 8, tzinfo=UTC)
    inputs = dict(manifest=make_manifest(tmp_path, now), warehouse=fake_warehouse())
    record = build(tmp_path, inputs, now)
    version = version_for(record)
    path = folder(tmp_path, version)
    context = weekly_context(record, version)
    write_immutable_artifact_bundle(
        [
            immutable_json_item(path / "snapshot.json", record),
            immutable_text_item(path / "analysis.md", render(context)),
        ],
        storage_root=tmp_path,
    )
    data = packet()
    weekly._attach_policy(data, context)
    assert (
        weekly.run(None, tmp_path, DAY, edition=2, action="preview", prepare_packet=lambda: data)["status"] == "preview"
    )
    assert db.get(TaskRun, UID) is None
    frozen = _freeze(db, tmp_path, data)
    assert frozen["status"] == "frozen" and _freeze(db, tmp_path, None)["status"] == "already_frozen"
    assert db.get(TaskRun, UID).status == TaskStatus.pending
    with pytest.raises(ValueError, match="editorial"):
        _generate(db, tmp_path, editorial={"input_sha256": "incorrect"})
    assert db.get(TaskRun, UID).status == TaskStatus.failed and db.get(ReportItem, RID) is None
    result = _generate(db, tmp_path)
    assert result["status"] == "generated" and result["input_sha256"] == frozen["input_sha256"]
    assert result["diagnosis"] == {"credit": "wider", "funding": "easing"}
    assert _generate(db, tmp_path)["status"] == "already_registered"
    registered = db.get(ReportItem, RID)
    assert db.get(TaskRun, UID).status == TaskStatus.partial_success
    assert registered.lifecycle_status == "draft" and registered.data_status == "partial"
    assert registered.report_metadata["policy_liquidity_id"] == context["snapshot_id"]
    assert not registered.report_metadata["execution_ready"] and not registered.report_metadata["publish_allowed"]
    assert len(registered.artifacts) == 2
    md = Path(result["path"])
    assert "政策与流动性专题" in md.read_text() and "100.00 亿美元" in md.read_text()

    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    engine = db.get_bind()
    monkeypatch.setattr(_storage, "_try_db_session", lambda: Session(engine))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        index = client.get("/api/reports/index?report_type=market_risk_weekly&registered_only=true")
        assert index.status_code == 200 and index.json()["reports"][0]["report_id"] == RID
        response = client.get(f"/api/reports/{RID}/analysis")
        assert response.status_code == 200 and "政策与流动性专题" in response.text
        detail = client.get(f"/api/reports/{RID}?view=reader&compact=true").json()
        assert detail["asset"] == "MARKET" and detail["snapshot_id"] == index.json()["reports"][0]["snapshot_id"]
        assert detail["report_identity"]["analysis_cutoff"] == data["research_cutoff"]
        assert detail["review_status"] == "pending" and detail["publish_allowed"] is False
        assert not detail.get("current_context") and not detail.get("research_identity")
        assert not any(row["code"] == "report-artifacts-partial" for row in detail.get("warnings", []))
        md.write_text("modified")
        assert client.get(f"/api/reports/{RID}/analysis").status_code == 404
        assert not client.get("/api/reports/index?report_type=market_risk_weekly&registered_only=true").json()["reports"]
    with pytest.raises(ValueError, match="hash"):
        weekly.verify(db, tmp_path, DAY, 2)


def test_retry_of_failed_registration_must_reuse_original_immutable_bundle(db, tmp_path, monkeypatch):
    _freeze(db, tmp_path, packet())

    def broken(*args, **kwargs):
        raise RuntimeError("registry unavailable")

    with monkeypatch.context() as m:
        m.setattr(weekly, "upsert_report_item", broken)
        with pytest.raises(RuntimeError, match="registry"):
            _generate(db, tmp_path)
    assert not db.scalars(select(ReportItem)).all()
    _, directory = weekly._paths(tmp_path, DAY, UID)
    original = (directory / "structured_report.json").read_bytes()
    _generate(db, tmp_path)
    assert (directory / "structured_report.json").read_bytes() == original
    assert weekly.verify(db, tmp_path, DAY, 2)["status"] == "verified"


def test_missing_core_is_explicit_and_cannot_create_report(db, tmp_path):
    data = packet()
    del data["series"]["IORB"]
    assert _freeze(db, tmp_path, data)["quality"]["status"] == "UNAVAILABLE"
    with pytest.raises(ValueError, match="SOFR_IORB"):
        _generate(db, tmp_path)
    assert db.get(TaskRun, UID).status == TaskStatus.failed
    assert db.get(ReportItem, RID) is None
    path, _ = weekly._paths(tmp_path, DAY, UID)
    path.write_text(json.dumps(packet()))
    with pytest.raises(ValueError, match="digest"):
        _generate(db, tmp_path)


def test_new_rate_release_updates_only_week_end_observations():
    data = packet()
    daily = {
        "2026-12-10": {"rate_pct": "123", "effr_pct": "4.14"},
        "2026-12-11": {"rate_pct": "4.13", "effr_pct": "4.14"},
        "2026-12-14": {"rate_pct": "123", "effr_pct": "123"},
    }
    weekly._attach_policy(
        data, dict(refs={"sofr": {}, "overnight": {}}, report=dict(status="SUCCESS", funding_history=daily))
    )
    assert data["series"]["SOFR"]["2026-12-10"] == "4.15"
    assert data["series"]["SOFR"]["2026-12-11"] == "4.13"
    assert max(data["series"]["EFFR"]) == "2026-12-11"
    with pytest.raises(ValueError):
        weekly.identity(date(2026, 12, 14), 1)
    with pytest.raises(ValueError):
        weekly.identity(DAY, 0)
