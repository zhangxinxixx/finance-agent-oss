import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from apps.analysis.options import settlement_publication
from apps.features.options import verified_open_interest as inventory
from apps.worker.pipelines import cme
from database.queries import cme_readmodel
from scripts import run_cme_settlement as cli


@pytest.fixture
def collected(monkeypatch):
    raw = SimpleNamespace(sha256="final", report_date="2026-12-09")
    monkeypatch.setattr(cli, "SessionLocal", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "collected_bulletin", lambda *args: raw)
    monkeypatch.setattr(inventory, "verified_open_interest", lambda *args: {"source_sha256": raw.sha256})
    monkeypatch.setattr(settlement_publication, "read_settlement_metrics", lambda *args: {"phase": "FINAL"})
    return raw


def test_structure_retry_reuses_the_verified_bulletin(monkeypatch, collected, tmp_path, capsys):
    saved = SimpleNamespace(status="available", result_id="existing",
                            content={"data_source": {"input_snapshot_ids": {"raw_file_sha256": collected.sha256}}})
    monkeypatch.setattr(cme_readmodel, "read_cme_published_document", lambda *args, **kwargs: saved)
    monkeypatch.setattr(cme, "run_cme_step", lambda *args, **kwargs: pytest.fail("duplicate computation"))
    cli.main(["--structure-only", "--storage-root", str(tmp_path)])
    assert json.loads(capsys.readouterr().out) == {"status": "reused", "result_id": "existing"}


def test_changed_source_computes_from_the_current_receipt(monkeypatch, collected, tmp_path, capsys):
    monkeypatch.setattr(cme_readmodel, "read_cme_published_document",
                        lambda *args, **kwargs: SimpleNamespace(status="blocked", reason="source_changed"))

    def compute(step, state, **kwargs):
        assert step == "option_wall" and state.raw_file is collected
        return {"status": "success", "persistence": {"result_id": "final-structure"}}

    monkeypatch.setattr(cme, "run_cme_step", compute)
    cli.main(["--structure-only", "--storage-root", str(tmp_path)])
    assert json.loads(capsys.readouterr().out) == {"status": "published", "result_id": "final-structure"}


def test_previous_edition_settlement_cannot_publish_the_final(monkeypatch, collected, tmp_path):
    monkeypatch.setattr(settlement_publication, "read_settlement_metrics", lambda *args: None)
    monkeypatch.setattr(cme, "run_cme_step", lambda *args, **kwargs: pytest.fail("unmatched settlement"))
    with pytest.raises(ValueError, match="同一份公报"):
        cli.main(["--structure-only", "--storage-root", str(tmp_path)])
