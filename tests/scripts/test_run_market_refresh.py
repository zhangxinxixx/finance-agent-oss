from scripts import run_market_refresh as cli


def test_default_uses_session_guard_and_small_batch(monkeypatch, capsys):
    def refresh(**kwargs):
        assert kwargs == {"storage_root": "storage", "catch_up": False, "outputsize": 10}
        return {"status": "market_closed", "results": []}

    monkeypatch.setattr(cli, "refresh_due_twelvedata_xauusd", refresh)
    assert cli.main([]) == 0
    assert '"status": "market_closed"' in capsys.readouterr().out


def test_manual_catch_up_is_bounded_and_reports_failure(monkeypatch, capsys):
    def refresh(**kwargs):
        assert kwargs == {"storage_root": "/tmp/candles", "catch_up": True, "outputsize": 200}
        return {"status": "partial", "results": [{"status": "error", "raw_path": "private"}]}

    monkeypatch.setattr(cli, "refresh_due_twelvedata_xauusd", refresh)
    assert cli.main(["--catch-up", "--storage-root", "/tmp/candles"]) == 1
    assert "private" not in capsys.readouterr().out


def test_chart_collector_only_fills_intervening_closes_of_an_active_report(monkeypatch):
    from datetime import datetime, timedelta
    from contextlib import nullcontext
    from unittest.mock import Mock
    from apps.worker.pipelines import gold_session_research as job
    from apps.scheduler.twelvedata_refresh import _due_intervals
    from database.models import engine

    t = datetime.fromisoformat("2026-12-11T15:06:45+08:00")
    refresh = Mock(return_value={"status": "ok"})
    monkeypatch.setattr(cli, "refresh_due_twelvedata_xauusd", refresh)
    monkeypatch.setattr(engine, "SessionLocal", lambda: nullcontext(None))
    report, bars = Mock(return_value=None), Mock(return_value=[])
    monkeypatch.setattr(job, "current_report", report)
    monkeypatch.setattr(job, "spot", bars)
    assert cli.refresh_session_chart("root", t + timedelta(days=1))["status"] == "not_due"
    assert cli.refresh_session_chart("root", t + timedelta(minutes=10))["status"] == "not_due"
    assert cli.refresh_session_chart("root", t)["status"] == "waiting_for_report"
    report.return_value = object()
    bars.return_value = [{"close_at": "2026-12-11T15:05:00+08:00"}]
    assert cli.refresh_session_chart("root", t)["status"] == "already_collected"
    refresh.assert_not_called()
    for offset in (5, 15, 20, 30, 35, 45, 50):
        now = t + timedelta(minutes=offset)
        assert _due_intervals(now) == ["5min"]
        assert cli.refresh_session_chart("root", now)["status"] == "ok"
        refresh.assert_called_with(now=now, storage_root="root", outputsize=10)
