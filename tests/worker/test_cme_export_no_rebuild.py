"""Compatibility export copies prepared bodies without restoring typed trees."""

import json
from datetime import date
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from apps.analysis.options import persistence
from apps.worker.pipelines import cme_persistence as worker
from database.models.cme_publication import CmeExportJob
from database.models.cme_results import CmeResultVersion


@pytest.fixture
def export_case(monkeypatch):
    record = SimpleNamespace(id="structure", trade_date=date(2026, 10, 22), product_code="OG")
    job = SimpleNamespace(claim_token="lease", status="succeeded")
    db = MagicMock()
    db.get.side_effect = lambda model, identity: record if model is CmeResultVersion else job
    info = dict(result_id=record.id, decision_result_ids=[f"decision-{n}" for n in range(1, 21)],
                export_job_id="job", gold_publication_status="published")
    bodies = {"snapshot": '{"trade_date":"2026-10-22","text":"黄金"}',
              "markdown": "# 黄金\n", "visual_json": '{"version":"v1"}', "html": "<html>黄金</html>"}
    body = Mock(side_effect=lambda session, identity, kind: bodies[kind])
    monkeypatch.setattr(worker, "_serving_body", body)
    spies = {}
    for name in ("lock_cme_source_writes", "finish_export", "upsert_report_item", "upsert_report_artifact"):
        spies[name] = Mock()
        monkeypatch.setattr(worker, name, spies[name])
    spies["authority"] = Mock(return_value=(True, True))
    spies["claim"] = Mock(return_value=job)
    monkeypatch.setattr(worker, "_current_audiences", spies["authority"])
    monkeypatch.setattr(worker, "claim_export", spies["claim"])

    def forbidden(*args, **kwargs):
        pytest.fail("export must not restore, compute, render or generate serving documents")

    for name in ("get_structure_object", "load_structure_object", "get_structure_result",
                 "structure_object_to_snapshot", "get_decision_result", "load_node", "restore_node"):
        monkeypatch.setattr(persistence, name, forbidden)
    for name in ("build_options_decision", "render_options_report_markdown", "build_options_visual_report_vm",
                 "render_options_visual_html", "generate_cme_serving_documents"):
        monkeypatch.setattr(worker, name, forbidden)
    return SimpleNamespace(db=db, info=info, job=job, bodies=bodies, body=body, spies=spies)


def assert_files(result, bodies):
    for key, kind in (("json_path", "snapshot"), ("md_path", "markdown"),
                      ("visual_json_path", "visual_json"), ("html_path", "html")):
        assert Path(result[key]).read_bytes() == bodies[kind].encode("utf-8")
    assert result["snapshot"] == json.loads(bodies["snapshot"])
    assert result["report_md"] == bodies["markdown"]
    assert "result" not in result


def test_first_export_copies_exact_bodies_and_indexes_header_metadata(export_case, tmp_path):
    case = export_case
    result = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="first")
    assert result["status"] == "succeeded"
    assert_files(result, case.bodies)
    assert Path(result["json_path"]) == tmp_path / "features/cme/2026-10-22/first/options_analysis.json"
    payload = case.spies["upsert_report_item"].call_args.args[1]
    assert payload["title"] == "CME OG 2026-10-22"
    assert payload["trade_date"] == "2026-10-22"
    assert payload["report_id"] == "cme-typed:structure"
    artifacts = [call.args[1] for call in case.spies["upsert_report_artifact"].call_args_list]
    assert {item["artifact_type"] for item in artifacts} == {"json", "markdown", "visual_json", "html"}
    for item in artifacts:
        assert item["sha256"] == sha256(Path(item["file_path"]).read_bytes()).hexdigest()
        assert item["report_id"] == payload["report_id"]
    assert case.spies["authority"].call_count == 2
    case.spies["lock_cme_source_writes"].assert_called_once_with(case.db)
    assert "error_code" not in case.spies["finish_export"].call_args.kwargs


def test_already_exported_uses_artifact_index_without_writing(export_case, monkeypatch, tmp_path):
    case = export_case
    first = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="first")
    artifacts = [SimpleNamespace(artifact_type=kind, file_path=first[key]) for key, kind in (
        ("json_path", "json"), ("md_path", "markdown"),
        ("visual_json_path", "visual_json"), ("html_path", "html"))]
    monkeypatch.setattr(worker, "get_report_artifacts", Mock(return_value=artifacts))
    case.spies["claim"].return_value = None
    case.spies["upsert_report_artifact"].reset_mock()
    case.body.reset_mock()
    result = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="replay")
    assert result["status"] == "already_exported"
    assert_files(result, case.bodies)
    assert [call.args[2] for call in case.body.call_args_list] == ["snapshot", "markdown"]
    case.spies["upsert_report_artifact"].assert_not_called()
    assert not list(tmp_path.rglob("replay"))


@pytest.mark.parametrize("existing_status", [None, "pending", "running", "failed"])
def test_deferred_does_not_restore_or_write(export_case, tmp_path, existing_status):
    case = export_case
    case.spies["claim"].return_value = None
    case.job.status = existing_status
    if existing_status is None:
        case.db.get.side_effect = lambda model, identity: None if model is CmeExportJob else SimpleNamespace(id="structure")
    result = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="deferred")
    assert result == {"status": "deferred", "snapshot": json.loads(case.bodies["snapshot"])}
    assert [call.args[2] for call in case.body.call_args_list] == ["snapshot"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("page,gold", [(False, False), (False, True), (True, False)])
def test_blocked_audiences_keep_gold_snapshot_boundary(export_case, tmp_path, page, gold):
    case = export_case
    case.spies["authority"].return_value = page, gold
    result = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="blocked")
    assert result == {"status": "blocked", "snapshot": json.loads(case.bodies["snapshot"]) if gold else None}
    assert case.body.call_count == int(gold)
    case.spies["claim"].assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("gold_status", ["published", "held"])
def test_no_job_keeps_existing_publication_rule(export_case, tmp_path, gold_status):
    case = export_case
    case.info.update(export_job_id=None, gold_publication_status=gold_status)
    result = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="no-job")
    assert result == {"status": "blocked", "snapshot": json.loads(case.bodies["snapshot"])
                      if gold_status == "published" else None}
    case.spies["claim"].assert_not_called()


def test_authority_change_after_claim_blocks_before_document_reads(export_case, tmp_path):
    case = export_case
    case.spies["authority"].side_effect = [(True, True), (True, False)]
    assert worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="race") == {"status": "blocked"}
    case.body.assert_not_called()
    assert case.spies["finish_export"].call_args.kwargs["error_code"] == "CME_EXPORT_AUTHORITY_CHANGED"
    assert not list(tmp_path.iterdir())


def test_failed_write_is_retryable_without_typed_restore(export_case, monkeypatch, tmp_path):
    case = export_case
    original = Path.write_bytes
    with monkeypatch.context() as failure:
        failure.setattr(Path, "write_bytes", Mock(side_effect=OSError("synthetic write failure")))
        result = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="retry")
    assert result["status"] == "failed" and result["error_code"] == "OSError"
    assert result["snapshot"] == json.loads(case.bodies["snapshot"])
    case.db.rollback.assert_called_once()
    assert case.spies["finish_export"].call_args.kwargs["error_code"] == "OSError"
    assert Path.write_bytes is original
    result = worker.export_cme_result(case.db, case.info, storage_root=tmp_path, run_id="retry")
    assert result["status"] == "succeeded"
    assert_files(result, case.bodies)
