import fcntl
import json

from scripts import run_cme_refresh as cli


def test_periodic_entrypoint_never_bypasses_guard(monkeypatch, tmp_path, capsys):
    def refresh(**kwargs):
        assert kwargs == {"storage_root": tmp_path, "catch_up": False}
        return {"status": "outside_publication_window", "research_triggered": False}
    monkeypatch.setattr(cli, "refresh_cme_bulletin", refresh)
    assert cli.main(["--storage-root", str(tmp_path)]) == 0
    assert '"research_triggered": false' in capsys.readouterr().out


def test_shared_lock_prevents_concurrent_manual_and_scheduled_collection(monkeypatch, tmp_path, capsys):
    lock_path = tmp_path / "monitoring/cme_collection/refresh.lock"
    lock_path.parent.mkdir(parents=True)
    def unexpected(**kwargs):
        raise AssertionError("concurrent collection must not run")
    monkeypatch.setattr(cli, "refresh_cme_bulletin", unexpected)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert cli.main(["--storage-root", str(tmp_path), "--catch-up"]) == 0
    assert "collection_busy" in capsys.readouterr().out


def test_failures_exit_nonzero_and_keep_detail_private(monkeypatch, tmp_path, capsys):
    def fail(**kwargs):
        raise ValueError("private-source-diagnostic")
    monkeypatch.setattr(cli, "refresh_cme_bulletin", fail)
    assert cli.main(["--storage-root", str(tmp_path)]) == 1
    assert "private-source-diagnostic" not in capsys.readouterr().out
    failure = next((tmp_path / "monitoring/cme_collection").glob("failure-*.json"))
    assert failure.stat().st_mode & 0o777 == 0o600


def test_collected_bulletin_with_an_older_final_outstanding(monkeypatch, tmp_path, capsys):
    receipt = {"status": "partial", "version_type": "FINAL", "trade_date": "2026-12-09",
               "pending_finals": {"2026-12-03": "archive_required"}}
    monkeypatch.setattr(cli, "refresh_cme_bulletin", lambda **_: receipt)
    assert cli.main(["--storage-root", str(tmp_path)]) == 3
    assert json.loads(capsys.readouterr().out)["pending_finals"] == receipt["pending_finals"]
