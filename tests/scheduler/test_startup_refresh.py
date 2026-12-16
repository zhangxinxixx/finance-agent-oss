"""No live DB, HTTP, model, systemd activation or trading/analysis hooks."""

import json
from datetime import UTC, datetime, timedelta
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import sessionmaker

from apps.collectors.fred.collector import collect_fred_series_from_payload
from apps.collectors.news.bls import collect_bls_calendar
from apps.collectors.twelvedata import TwelveDataClient, TwelveDataQuotaError
from apps.parsers.macro.models import CollectorResult
from apps.scheduler import cme_refresh, startup_refresh as runner, startup_sources as src
from apps.scheduler.collection_lock import collection_lock
from database.models.analysis import ensure_analysis_tables
from database.models.calendar_results import CalendarResultBase
from database.models.execution import ExecutionBase
from database.models.task import StepStatus, TaskRun, TaskStatus
from database.models.warehouse import CandleFact, LoadBatch, MacroFact
from scripts.run_startup_refresh import main
from tests.helpers.warehouse import create_collection_schema

NOW = datetime(2026, 12, 15, 9, 38, tzinfo=UTC)


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'isolated.db'}")
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA synchronous=OFF")
    create_collection_schema(engine)
    ensure_analysis_tables(engine)
    ExecutionBase.metadata.create_all(engine)
    CalendarResultBase.metadata.create_all(engine)
    factory = sessionmaker(engine)
    for module in (runner, src, src.market, cme_refresh):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setenv("NEWS_WEB_SEARCH_FALLBACK_ENABLED", "0")
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED", "0")
    monkeypatch.setenv("FINANCE_AGENT_DISABLE_JIN10", "1")
    yield factory
    engine.dispose()


def test_preview_reads_only_and_uses_real_windows(tmp_path, sessions):
    before = set(tmp_path.iterdir())
    preview = runner.startup_refresh(tmp_path, now=NOW)
    assert preview["status"] == "preview"
    assert preview["at"] == "2026-12-15T17:38:00+08:00"
    tasks = preview["jobs"]
    assert tasks["market"]["targets"] == {
        "5min": "2026-12-15T09:30:00+00:00", "15min": "2026-12-15T09:15:00+00:00",
        "1h": "2026-12-15T08:00:00+00:00", "4h": "2026-12-15T04:00:00+00:00",
    }
    assert tasks["cme"]["targets"] == {"PRELIMINARY": "2026-12-14"}
    assert tasks["yields"]["targets"] == {"fred": "2026-12-11", "treasury_rates": "2026-12-14"}
    assert tasks["news"]["targets"]["news_feature"].startswith("2026-12-15T16")
    assert tasks["monitor"]["status"] == "due"
    assert before == set(tmp_path.iterdir())
    with sessions() as db:
        assert db.scalar(select(TaskRun)) is None
        assert src.plan_market(db, NOW.replace(day=19), tmp_path)["status"] == "market_closed"
        assert src.plan_market(db, NOW.replace(hour=22), tmp_path)["status"] == "market_closed"
        assert src.plan_market(db, NOW.replace(hour=16, minute=5), tmp_path)["status"] == "current"
        assert src.plan_market(db, NOW.replace(hour=16, minute=6, second=15), tmp_path)["targets"] == {
            "5min": "2026-12-15T16:00:00+00:00"}
        assert src.plan_cme(db, NOW.replace(day=19), tmp_path)["status"] == "outside_publication_window"
        assert src.plan_cme(db, NOW.replace(hour=16), tmp_path)["targets"] == {"FINAL": "2026-12-14"}
        assert src.plan_cme(db, NOW.replace(month=7, hour=15), tmp_path)["targets"] == {"FINAL": "2026-07-14"}
        assert src.plan_news(db, NOW.replace(hour=12, minute=1))["status"] == "scheduled_window"


def test_native_closed_bar_load_and_second_start(tmp_path, sessions, monkeypatch):
    requests = []

    def respond(request):
        params = request.url.params
        interval = params["interval"]
        requests.append(interval)
        assert params["outputsize"] == "1"
        seconds = src.market.TWELVE_DATA_INTERVALS[interval][1]
        opened = datetime.fromisoformat(params["end_date"]) - timedelta(seconds=seconds - 1)
        values = [{"datetime": stamp.strftime("%Y-%m-%d %H:%M:%S"), "open": "2", "close": "3",
                   "high": "4", "low": "1"} for stamp in (opened, opened - timedelta(days=1))]
        return httpx.Response(200, json={"meta": {"symbol": "XAU/USD", "interval": interval},
                                         "values": values, "status": "ok"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        monkeypatch.setattr(src, "TwelveDataClient", lambda **kw: TwelveDataClient(
            api_key="fixture", http_client=http, clock=lambda: NOW, **kw))
        first = runner._run("market", tmp_path, NOW, True)
        assert first["status"] == "success", first
        with sessions.begin() as db:
            assert db.scalar(select(func.count()).select_from(CandleFact)) == 4
            run = db.get(TaskRun, UUID(first["run_id"]))
            assert run.status == TaskStatus.success and run.trade_date == "2026-12-15"
            assert all(step.status == StepStatus.success for step in run.steps)
            db.execute(update(LoadBatch).values(load_time=NOW))
            db.execute(update(CandleFact).values(created_at=NOW, updated_at=NOW))
        second = runner._run("market", tmp_path, NOW + timedelta(seconds=1), True)
        assert second["status"] == "current", second
    assert requests == ["5min", "15min", "1h", "4h"]


def test_quota_and_busy_paths_do_not_launch_extra_requests(tmp_path, sessions, monkeypatch):
    calls = []

    def exhausted(*args):
        calls.append(args[1])
        raise TwelveDataQuotaError("private-key-in-detail")

    monkeypatch.setattr(src, "collect_bar", exhausted)
    with collection_lock(tmp_path, "startup_refresh"):
        assert runner.startup_refresh(tmp_path, now=NOW, apply=True)["status"] == "in_flight"
    with src.market._twelvedata_dispatch_lock():
        assert runner._run("market", tmp_path, NOW, True)["status"] == "in_flight"
    with collection_lock(tmp_path, "cme_collection"), collection_lock(tmp_path, "daily_yields"):
        for job in ("cme", "yields"):
            assert runner._run(job, tmp_path, NOW, True)["status"] == "in_flight"
    result = runner._run("market", tmp_path, NOW, True)
    assert calls == ["5min"] and "private-key" not in str(result)
    assert result["steps"]["15min"]["status"] == "quota_exhausted"
    with sessions() as db:
        run = db.get(TaskRun, UUID(result["run_id"]))
        assert run.status == TaskStatus.failed
        assert "private-key" not in run.error
        assert all(step.status in {StepStatus.blocked, StepStatus.failed} for step in run.steps)


def test_cme_wrong_date_or_preliminary_during_final_never_ingests(tmp_path, monkeypatch):
    monkeypatch.setattr(cme_refresh, "download_cme_pdf", lambda **_: SimpleNamespace(
        report_date="2026-12-14", date_source="pdf", raw_path="fake.pdf"))
    monkeypatch.setattr(cme_refresh, "parse_pg64_pdf", lambda *a, **k: SimpleNamespace(
        trade_date="2026-12-14", status="PRELIMINARY", detail_rows=[1]))
    assert src.collect_cme(tmp_path, "FINAL", "2026-12-11", NOW)["status"] == "awaiting_bulletin"
    assert src.collect_cme(tmp_path, "FINAL", "2026-12-14", NOW)["status"] == "awaiting_final"
    assert not (tmp_path / "parsed").exists()


def test_two_independent_rates_sources_one_day_only(tmp_path, sessions, monkeypatch):
    def fake_fred(**kwargs):
        results = [collect_fred_series_from_payload(
            symbol=symbol, retrieved_date="2026-12-15", storage_root=tmp_path, source_url="https://fred.stlouisfed.org",
            payload={"observations": [{"date": "2026-12-11", "value": "4.2"},
                                      {"date": "2026-12-14", "value": "4.1"}]}) for symbol in src.YIELDS]
        return CollectorResult([p for r in results for p in r.points], [], [s for r in results for s in r.source_refs])

    monkeypatch.setattr(src, "collect_fred_series", fake_fred)
    monkeypatch.setattr(src, "collect_treasury_rate_curves", lambda **_: CollectorResult([], list(src.YIELDS), []))
    result = runner._run("yields", tmp_path, NOW, True)
    assert result["status"] == "partial_success", result
    assert result["steps"]["fred"]["date"] == "2026-12-14"
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(MacroFact)) == 2


def test_news_uses_only_collection_and_features(tmp_path, sessions, monkeypatch):
    from apps.worker.pipelines import news

    with sessions.begin() as db:
        run = TaskRun(name="news_refresh", task_type="news_refresh", status=TaskStatus.running)
        db.add(run)
        db.flush()
        assert src.plan_news(db, NOW)["status"] == "in_flight"
        run.status = TaskStatus.success
        run.started_at = NOW - timedelta(minutes=10)
        db.flush()
        assert src.plan_news(db, NOW)["status"] == "current"
        run.started_at = NOW - timedelta(hours=5)
    day = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y%m%d")
    text = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Consumer Price Index\n"
            f"DTSTART:{day}T133000Z\nUID:cpi\nEND:VEVENT\nEND:VCALENDAR\n")
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=text))) as http:
        def collectors(*, include_message_bridge):
            assert not include_message_bridge
            return [("bls_calendar", lambda **kw: collect_bls_calendar(client=http, **kw))]

        monkeypatch.setattr(news, "_collectors", collectors)
        result = runner._run("news", tmp_path, NOW, True)
    assert result["status"] in {"success", "partial_success"}, result
    with sessions() as db:
        run = db.get(TaskRun, UUID(result["run_id"]))
        assert run.task_type == "startup_news"
        summaries = {step.name: json.loads(step.output_json) for step in run.steps}
        assert set(summaries) == {"news_feature", "news_collect"}
        assert summaries["news_feature"]["gold_flash_editor_status"] == "disabled"
        assert summaries["news_feature"]["official_calendar_persistence"]["status"] == "ready"


def test_parallel_failure_isolation_and_monitor_receipt(tmp_path, sessions, monkeypatch):
    barrier = Barrier(2, timeout=5)
    monkeypatch.setattr(runner, "TASKS", {"cme": "CME 公告", "monitor": "系统监控"})

    def fail(*args):
        barrier.wait()
        raise TimeoutError("secret upstream details")

    def monitor(command, **kw):
        assert command == ["systemctl", "--user", "start", src.MONITOR_UNIT]
        barrier.wait()
        directory = tmp_path / "monitoring" / "system_monitor"
        directory.mkdir()
        (directory / "latest.json").write_text(json.dumps({"status": "warn", "checked_at": NOW.isoformat()}))

    monkeypatch.setattr(src, "collect_cme", fail)
    monkeypatch.setattr(src, "subprocess", SimpleNamespace(run=monitor))
    result = runner.startup_refresh(tmp_path, now=NOW, apply=True)
    assert result["status"] == "partial", result
    assert result["jobs"]["monitor"]["steps"]["system_monitor"]["health"] == "warn"
    assert src.plan_monitor(tmp_path, NOW + timedelta(minutes=59))["status"] == "current"
    assert src.plan_monitor(tmp_path, NOW + timedelta(hours=1))["status"] == "due"
    assert "secret" not in str(result)
    with sessions() as db:
        runs = {r.task_type: r.status for r in db.scalars(select(TaskRun))}
        assert runs == {"startup_cme": TaskStatus.failed, "startup_monitor": TaskStatus.success}


def test_cli_rejects_unmatched_target_before_running(monkeypatch, tmp_path):
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost:5432/wrong")
    for root in (str(tmp_path), "storage", str(tmp_path.parent)):
        with pytest.raises(SystemExit) as exc:
            main(["--storage-root", root, "--apply"])
        assert exc.value.code == 2


def test_daily_request_budget_and_provider_pending(tmp_path, sessions, monkeypatch):
    calls = []

    def pending(root, interval, target, run_id):
        calls.append(interval)
        return {"status": "provider_pending"}

    monkeypatch.setattr(src, "get_data_source_status",
                        lambda *_: SimpleNamespace(source_metadata={"daily_request_budget": 2}))
    archive = tmp_path / "raw/market/twelvedata/2026-12-15"
    archive.mkdir(parents=True)
    (archive / "prior.json").touch()
    monkeypatch.setattr(src, "collect_bar", pending)
    result = runner._run("market", tmp_path, NOW, True)
    assert result["status"] == "blocked"
    assert calls == ["5min"]
    assert result["steps"]["15min"]["status"] == "quota_exhausted"
    (archive / "last.json").touch()
    assert runner._run("market", tmp_path, NOW, True)["status"] == "quota_exhausted"
    assert calls == ["5min"]


def test_release_cooldown_and_minute_exhaustion(tmp_path, sessions, monkeypatch):
    prior = {"attempted_at": (NOW - timedelta(minutes=59)).isoformat()}
    metadata = {"intervals": {"4h": prior}}
    monkeypatch.setattr(src, "get_data_source_status", lambda *_: SimpleNamespace(source_metadata=metadata))
    with sessions() as db:
        plan = src.plan_market(db, NOW, tmp_path)
        assert plan["deferred"] == {"4h": "four_hour_cooldown"}
        prior.update(attempted_at=NOW.isoformat(), credits_left=0)
        assert src.plan_market(db, NOW, tmp_path)["status"] == "quota_exhausted"


def test_cli_preview_is_default_and_disables_models(tmp_path, monkeypatch):
    import os

    calls = []

    def preview(root, *, apply):
        assert os.environ["FINANCE_AGENT_NEWS_EDITOR_ENABLED"] == "0"
        assert os.environ["NEWS_WEB_SEARCH_FALLBACK_ENABLED"] == "0"
        calls.append((root, apply))
        return {"status": "preview"}

    monkeypatch.setattr(runner, "startup_refresh", preview)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1:55432/fixture?host=other")
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED", "1")
    monkeypatch.setenv("NEWS_WEB_SEARCH_FALLBACK_ENABLED", "true")
    for key in ("no_proxy", "FINANCE_AGENT_DISABLE_JIN10", "GROK_ALERTS_FILE"):
        monkeypatch.setenv(key, "fixture")
    with pytest.raises(SystemExit):
        main(["--storage-root", str(tmp_path), "--apply"])
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1:55432/fixture")
    assert main(["--storage-root", str(tmp_path)]) == 0
    assert calls == [(tmp_path, False)]


@pytest.mark.parametrize(("result", "expected"), [
    ("FAILURE", "due"), ("CANCELED", "due"), ("SUCCESS", "due"), ("STARTED", "in_flight"), (None, "unconfirmed")
])
def test_old_news_runs_require_exact_terminal_receipts(sessions, monkeypatch, result, expected):
    with sessions.begin() as db:
        old = TaskRun(name="premarket", task_type="premarket", status=TaskStatus.running,
                      started_at=NOW - timedelta(days=1))
        db.add(old)
        db.flush()

        def query(url, **kwargs):
            assert kwargs["json"]["variables"]["ids"] == [str(old.id)]
            assert "mutation" not in kwargs["json"]["query"]
            rows = [{"runId": str(old.id), "status": result}] if result else []
            return httpx.Response(200, request=httpx.Request("POST", url),
                                  json={"data": {"runsOrError": {"results": rows}}})

        monkeypatch.setattr(src.httpx, "post", query)
        assert src.plan_news(db, NOW)["status"] == expected
        assert old.status == TaskStatus.running and not db.dirty


def test_existing_public_feed_workers_keep_their_own_cadence_and_receipts(tmp_path, sessions, monkeypatch):
    from dagster_finance.jobs import fedwatch_job, market_odds_job
    from database.queries import warehouse_fedwatch
    from apps.worker import market_odds

    seen = []
    monkeypatch.setattr(warehouse_fedwatch, "get_latest_fedwatch_attempt", lambda *a, **kw: None)
    def fed(db, *, storage_root):
        seen.append(("fedwatch", storage_root))
        return {"source_health": {"status": "fresh"}, "task_run_id": "fed-1", "snapshot_id": "snap1"}
    def odds(db, *, storage_root):
        seen.append(("odds", storage_root))
        return {"status": "partial", "task_run_id": "odds-1", "snapshot_id": "snap2"}
    monkeypatch.setattr(fedwatch_job, "run_fedwatch_refresh", fed)
    monkeypatch.setattr(market_odds_job, "run_market_odds_refresh", odds)
    assert runner._run("fedwatch", tmp_path, NOW, False)["status"] == "due"
    assert runner._run("market_odds", tmp_path, NOW, False)["status"] == "due"
    assert not seen
    assert runner._run("fedwatch", tmp_path, NOW, True)["run_id"] == "fed-1"
    assert runner._run("market_odds", tmp_path, NOW, True)["status"] == "partial_success"
    assert runner._run("market_odds", tmp_path, NOW.replace(hour=10, minute=14), True)["status"] == "scheduled_window"
    monkeypatch.setattr(warehouse_fedwatch, "get_latest_fedwatch_attempt", lambda *a, **kw: {
        "collected_at": (NOW - timedelta(minutes=1)).isoformat(), "parse_status": "ok"})
    assert runner._run("fedwatch", tmp_path, NOW, True)["status"] == "current"
    attempt = market_odds._latest_attempt_path(tmp_path)
    attempt.parent.mkdir(exist_ok=True, parents=True)
    attempt.write_text(json.dumps({"collected_at": NOW.isoformat(), "status": "ok"}))
    assert runner._run("market_odds", tmp_path, NOW, True)["status"] == "current"
    assert seen == [("fedwatch", tmp_path), ("odds", tmp_path)]


def test_startup_cme_requires_same_receipt_and_reuses_existing_structure(tmp_path, sessions, monkeypatch):
    from apps.worker.pipelines import cme_archive
    from apps.analysis.options import settlement_publication
    from scripts import run_cme_settlement

    raw = SimpleNamespace(report_date="2026-12-14", sha256="abc")
    monkeypatch.setattr(cme_archive, "collected_bulletin", lambda *args: raw)
    calls = []
    def settlement(root, record):
        assert root == tmp_path and record is raw
        calls.append("settlement")
        return {"phase": "PRELIMINARY"}, False
    def structure(root, record):
        assert root == tmp_path and record is raw
        calls.append("structure")
        return {"status": "reused", "result_id": "r"}
    monkeypatch.setattr(settlement_publication, "publish_settlement_metrics", settlement)
    monkeypatch.setattr(run_cme_settlement, "publish_structure", structure)
    monkeypatch.setattr(src, "refresh_cme_bulletin", lambda **kw: {"status": "collected", "sha256": "other"})
    with pytest.raises(ValueError, match="EDITION_MISMATCH"):
        src.collect_cme(tmp_path, "PRELIMINARY", "2026-12-14", NOW)
    assert calls == []
    assert src.collect_cme(tmp_path, "cme_structure", "2026-12-14", NOW)["structure"]["result_id"] == "r"
    assert calls == ["settlement", "structure"]
