"""Exercise the actual generated candidate/registry/home chain without an LLM."""
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from apps.api.services import dashboard_research_service as service
from apps.api.services.gold_workspace_service import build_gold_workspace
from apps.worker.pipelines.gold_macro_daily import generate_gold_macro_daily
from apps.worker.report_registry_sink import register_gold_macro_daily_bundle
from database.models.report import ReportItem
from tests.worker.test_gold_macro_daily_delivery import candidate, model_stub

pytest_plugins = ["tests.worker.test_gold_macro_daily_delivery"]


def registered_candidate(tmp_path, monkeypatch, db):
    result = generate_gold_macro_daily(candidate(tmp_path), source_root=tmp_path,
                                      storage_root=tmp_path / "storage", gateway=model_stub([]))
    directory = Path(result["bundle"]["paths"][0]).parent
    record = register_gold_macro_daily_bundle(db, directory=directory, storage_root=tmp_path / "storage")
    db.commit()
    monkeypatch.setattr(service, "_try_db_session", lambda: Session(db.bind))
    monkeypatch.setattr(service, "_PROJECT_ROOT", tmp_path)
    return directory, db.get(ReportItem, record["report_id"])


def test_macro_candidate_reaches_home_without_promoting_authority(tmp_path, monkeypatch, db):
    _, item = registered_candidate(tmp_path, monkeypatch, db)
    original = dict(item.report_metadata)
    assert service.get_dashboard_research_context() is None
    result = service.get_dashboard_research_context(include_historical=True, include_macro_candidates=True)
    assert result["status"] == "available"
    assert result["report_id"] == item.report_id
    assert "合成测试正文" in result["summary"]
    assert result["output_mode"] == "candidate" and result["review_status"] == "pending"
    assert result["publish_allowed"] is result["execution_ready"] is False
    home = build_gold_workspace(macro={}, quotes={}, research=result,
                                now=datetime.fromisoformat(result["as_of"]).astimezone(timezone.utc))
    assert home["research"]["status"] == "historical"
    assert home["research"]["output_mode"] == "candidate"
    assert home["research"]["summary"] and home["research"]["narrative"]
    assert home["research"]["trade_plan"]["execution_ready"] is False
    assert any(t["status"] != "unavailable" for t in home["research"]["topics"])
    db.refresh(item)
    assert item.report_metadata == original


def test_home_lists_reviewed_morning_only_after_matching_delivery(tmp_path, monkeypatch, db):
    from apps.api.services import _storage
    from apps.api.services.dashboard_service import _select_latest_reports
    from apps.api.services.report_index_service import list_registered_index_items
    from database.models.analysis import LLMCallAudit
    from database.models.task import TaskRun, TaskStatus

    prepared = candidate(tmp_path)
    cutoff = datetime.fromisoformat(prepared["snapshot"]["snapshot_time"])
    root = tmp_path / "storage"
    result = generate_gold_macro_daily(prepared, source_root=tmp_path, storage_root=root,
                                       gateway=model_stub([]), scheduled_for=cutoff)
    directory = Path(result["bundle"]["paths"][0]).parent
    report_id = register_gold_macro_daily_bundle(db, directory=directory, storage_root=root)["report_id"]
    item = db.get(ReportItem, report_id)
    audit = LLMCallAudit(id=result["coordinator"]["llm_audit_id"], call_id="noon-generation", status="success",
                         request_sha256="0" * 64,
                         model_resolved="gpt-6-astra", run_id=item.run_id, snapshot_id=item.snapshot_id,
                         report_id=report_id)
    task = TaskRun(name="weekday-noon", task_type="gold_macro_daily_noon", status=TaskStatus.blocked,
                   final_result_id=report_id, snapshot_id=item.snapshot_id)
    db.add_all([audit, task])
    db.commit()
    monkeypatch.setattr(_storage, "_PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(_storage, "_try_db_session", lambda: Session(db.bind))
    monkeypatch.setenv("STORAGE_ROOT", str(root))

    def latest():
        return _select_latest_reports(list_registered_index_items())

    assert latest() == []
    task.status = TaskStatus.success
    task.snapshot_id = "different-edition"
    db.commit()
    assert latest() == []
    task.snapshot_id = item.snapshot_id
    db.commit()
    [entry] = latest()
    assert (entry["report_id"], entry["generation_model"], entry["delivery_mode"]) == (
        report_id, "gpt-6-astra", "scheduled_morning")
    assert entry["output_mode"] == "candidate" and entry["publish_allowed"] is False
    audit.status = "failed"
    db.commit()
    assert latest() == []


@pytest.mark.parametrize("damage", ["body", "registry_hash", "snapshot_id", "blocked"])
def test_invalid_macro_candidate_fails_closed(tmp_path, monkeypatch, db, damage):
    directory, item = registered_candidate(tmp_path, monkeypatch, db)
    if damage == "body":
        with (directory / "final_report.md").open("a") as f:
            f.write("tampered")
    elif damage == "registry_hash":
        item.artifacts[0].sha256 = "bad"
    elif damage == "snapshot_id":
        item.snapshot_id = "wrong"
    else:
        item.lifecycle_status = "blocked"
    db.commit()
    result = service.get_dashboard_research_context(include_historical=True, include_macro_candidates=True)
    assert result["status"] == "unavailable"
    assert "summary" not in result and "historical_research" not in result


def test_macro_candidate_accepts_configured_external_storage_root(tmp_path, monkeypatch, db):
    workspace_root = tmp_path / "workspace"
    external_storage = tmp_path / "shared_storage"
    (workspace_root / "storage").mkdir(parents=True)
    external_storage.mkdir(parents=True)
    result = generate_gold_macro_daily(
        candidate(tmp_path),
        source_root=tmp_path,
        storage_root=external_storage,
        gateway=model_stub([]),
    )
    directory = Path(result["bundle"]["paths"][0]).parent
    register_gold_macro_daily_bundle(db, directory=directory, storage_root=external_storage)
    db.commit()
    monkeypatch.setattr(service, "_try_db_session", lambda: Session(db.bind))
    monkeypatch.setattr(service, "_PROJECT_ROOT", workspace_root)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(external_storage))
    projected = service.get_dashboard_research_context(include_historical=True, include_macro_candidates=True)
    assert projected["status"] == "available"
    assert "合成测试正文" in projected["summary"]


def test_reader_edit_binds_to_the_same_daily_article(tmp_path, monkeypatch, db):
    from hashlib import sha256
    from apps.api.services.report_reading.detail import _build_report_detail_from_item

    directory, item = registered_candidate(tmp_path, monkeypatch, db)
    article = (directory / "final_report.md").read_bytes()
    editorial = {"source_sha256": sha256(article).hexdigest(), "markdown": "## 一句话结论\n\n本版价格观察。"}
    item.report_metadata = {**item.report_metadata, "reader_markdown": editorial}
    assert service.project_registered_report(db, item, tmp_path)["summary"] == editorial["markdown"]
    assert _build_report_detail_from_item(item, item.artifacts).reader_markdown == editorial["markdown"]

    item.report_metadata = {**item.report_metadata, "reader_markdown": {**editorial, "source_sha256": "f" * 64}}
    assert service.project_registered_report(db, item, tmp_path)["summary"] != editorial["markdown"]
    assert _build_report_detail_from_item(item, item.artifacts).reader_markdown is None
    assert (directory / "final_report.md").read_bytes() == article
