import json
import sys
from datetime import UTC, datetime, timedelta

from apps.monitoring import system_health as monitor
from scripts import run_system_monitor

NOW = datetime(2026, 11, 26, 10, tzinfo=UTC)


def probes(root, *, live=True, stale_run=False, late=False, failed_unit="", dashboard=None, timers=None):
    def request(url, *, body=None, expect_json=True):
        if not expect_json:
            return 200
        if body:
            assert body["variables"]["since"] == (NOW - timedelta(days=1)).timestamp()
            return {"data": {
                "repositoriesOrError": {"nodes": [{"schedules": [
                    {"name": "premarket_daily", "scheduleState": {"status": "RUNNING" if live else "STOPPED"}},
                    {"name": "news_refresh_4h", "scheduleState": {"status": "STOPPED"}},
                ]}]},
                "started": {"results": [{"runId": "slow", "jobName": "news_refresh_job",
                                         "startTime": (NOW - timedelta(minutes=46 if stale_run else 44)).timestamp()}]},
                "failures": {"results": []},
            }}
        if url.endswith("dashboard/system-status"):
            return {"db_available": True, "recent_tasks": dashboard or []}
        assert url.endswith("/api/data-sources/health/latest")
        return {"items": [{"source_key": "twelvedata_xauusd", "data_status": "partial" if late else "live",
                           "freshness_status": "stale" if late else "fresh"}]}

    def systemctl(*args):
        if args[0] == "show":
            return "ActiveState=active\nLastTriggerUSec=Thu 2026-11-26 09:05:00 UTC"
        return "finance-agent-noon-old.service loaded failed\ncustom-old.service loaded failed\n" + failed_unit

    return monitor.collect_system_health(storage_root=root, now=NOW, request=request, tcp=lambda *_: None,
                                         systemctl=systemctl, disk=lambda _: 40, memory=lambda: 50,
                                         ignore_prefixes=("custom-old",), schedules=["premarket_daily"], timers=timers)


def warehouse(root, *, age=0, state="fresh"):
    folder = root / "monitoring/warehouse_freshness"
    folder.mkdir(parents=True, exist_ok=True)
    report = {"status": "ok" if state == "fresh" else "attention",
              "checked_at": (NOW - timedelta(minutes=age)).isoformat(),
              "items": [{"source": "fred:CPIAUCSL", "status": state}]}
    (folder / "latest.json").write_text(json.dumps(report))


def test_three_layers_and_exit_codes(tmp_path, monkeypatch):
    # Probes and persistence are independent of both chat integrations.
    monkeypatch.setitem(sys.modules, "apps.integrations.feishu", None)
    warehouse(tmp_path)
    report = probes(tmp_path)
    assert report["status"] == "ok" and report["affected_modules"] == []
    assert set(report["layers"]) == {"infrastructure", "scheduler", "data"}
    old = (NOW - timedelta(days=2)).isoformat()
    warning = probes(tmp_path, stale_run=True, late=True, failed_unit="broken.service loaded failed",
                     dashboard=[{"status": "failed", "name": "fetch", "id": "today", "created_at": NOW.isoformat()},
                                {"status": "blocked", "name": "old", "id": "old", "created_at": old}])
    assert warning["status"] == "warn"
    checks = warning["layers"]["scheduler"]["checks"]
    assert {row["run_id"] for row in checks if "run_id" in row} == {"today", "slow"}
    assert warning["affected_modules"] == ["strategy/intraday"]
    assert all("custom-old" not in str(row) and "noon-old" not in str(row)
               for row in warning["layers"]["infrastructure"]["checks"])
    critical = probes(tmp_path, live=False)
    for snapshot, expected in [(report, 0), (warning, 1), (critical, 2)]:
        monkeypatch.setattr(run_system_monitor, "collect_system_health", lambda **kwargs: snapshot)
        assert run_system_monitor.main(["--storage-root", str(tmp_path)]) == expected


def test_missing_or_stale_warehouse_and_impact(tmp_path):
    report = probes(tmp_path)
    assert report["status"] == "unknown" and monitor.EXIT_CODES[report["status"]] == 1
    warehouse(tmp_path, age=90, state="late")
    report = probes(tmp_path)
    assert report["affected_modules"] == ["rates-dollar/macro"]
    assert {row.get("reason") for row in report["layers"]["data"]["checks"]} >= {"late", "report_outside_window"}


def test_persist_fingerprint_transition_history_and_limit(tmp_path):
    warehouse(tmp_path)
    for expected, kwargs in [(True, {}), (False, {}), (True, {"late": True}), (True, {}), (False, {})]:
        report = monitor.persist_system_health(probes(tmp_path, **kwargs), storage_root=tmp_path)
        assert report["state_changed"] == expected
        assert report == monitor.read_snapshot(tmp_path, "system_monitor")
    path = tmp_path / "monitoring/system_monitor/history.jsonl"
    rows = path.read_text().splitlines()
    assert len(rows) == 5
    path.write_text((rows[-1] + "\n") * 2000)
    monitor.persist_system_health(report, storage_root=tmp_path)
    assert len(path.read_text().splitlines()) == 2000
    path.write_text("{corrupted-json\n")
    recovered = monitor.persist_system_health(probes(tmp_path), storage_root=tmp_path)
    assert recovered["state_changed"] is True
    assert monitor.read_snapshot(tmp_path, "system_monitor")["status"] == recovered["status"]


def test_graphql_error_tcp_failure_and_stale_timer_are_independent(tmp_path):
    warehouse(tmp_path)

    def request(url, *, body=None, expect_json=True):
        if body:
            return {"errors": [{"message": "fixture"}], "data": {
                "repositoriesOrError": None, "started": {"results": []},
                "failures": {"results": [{"runId": "yesterday", "jobName": "failed-job"}]},
            }}
        if not expect_json:
            return 204
        if url.endswith("system-status"):
            return {"db_available": False, "recent_tasks": []}
        return {"items": []}

    def refused(*_):
        raise ConnectionRefusedError

    report = monitor.collect_system_health(
        storage_root=tmp_path, now=NOW, request=request, tcp=refused, memory=lambda: 90, disk=lambda _: 99,
        systemctl=lambda *args: "ActiveState=active\nLastTriggerUSec=Mon 2026-11-23 10:00:00 UTC"
        if args[0] == "show" else "", timers={"test.timer": 24},
    )
    assert report["status"] == "critical"
    infra = {row["name"]: row for row in report["layers"]["infrastructure"]["checks"]}
    assert infra["test.timer"]["reason"] == "timer_outside_window"
    assert infra["postgresql"]["status"] == infra["disk"]["status"] == "critical"
    assert infra["memory"]["status"] == "warn"
    scheduler = report["layers"]["scheduler"]["checks"]
    assert any(row.get("run_id") == "yesterday" for row in scheduler)
    assert any(row.get("reason") == "task_store_unavailable" for row in scheduler)


def test_timer_waiting_for_first_tick_never_invents_a_past_run(tmp_path):
    units = {
        "market": ("waiting", "", "Fri 2026-11-27 07:01:30 UTC"),
        "no_date": ("waiting", "", ""),
        "overdue": ("waiting", "", "Thu 2026-11-26 09:59:59 UTC"),
        "distant": ("waiting", "", "Sun 2026-11-29 12:00:00 UTC"),
        "elapsed": ("elapsed", "Thu 2026-11-26 09:55:00 UTC", ""),
        "stale": ("waiting", "Mon 2026-11-23 10:00:00 UTC", "Fri 2026-11-27 07:01:30 UTC"),
    }

    def systemctl(*args):
        if args[0] != "show":
            return ""
        assert "NextElapseUSecRealtime" in args and "SubState" in args
        state, last, upcoming = units[args[1]]
        return f"ActiveState=active\nSubState={state}\nLastTriggerUSec={last}\nNextElapseUSecRealtime={upcoming}"

    checks = monitor._infrastructure(tmp_path, NOW, "", "", "", ("localhost", 5432),
        lambda *_, **kw: 200, lambda *_: None, systemctl, (), dict.fromkeys(units, 54), lambda _: 30, lambda: 30)
    by_name = {row["name"]: row for row in checks}
    assert by_name["market"] == {"name": "market", "status": "ok", "reason": "waiting_first_trigger",
                                 "next_trigger": "2026-11-27T07:01:30+00:00"}
    assert by_name["no_date"]["status"] == "unknown"
    assert by_name["elapsed"]["reason"] == "timer_not_scheduled"
    for unit in ("overdue", "distant", "stale"):
        assert by_name[unit]["reason"] == "timer_outside_window"


def test_timer_parses_non_utc_offset_local_tz_and_na(tmp_path):
    local_stamp = NOW.astimezone()
    local_text = local_stamp.strftime("%a %Y-%m-%d %H:%M:%S %Z")
    units = {
        "offset": ("waiting", "Thu 2026-11-26 17:05:00 +0800", ""),
        "local_tz": ("waiting", local_text, ""),
        "na_first": ("waiting", "n/a", "Fri 2026-11-27 07:01:30 +00:00"),
        "bad_tz": ("waiting", "Thu 2026-11-26 09:05:00 MARS", ""),
    }

    def systemctl(*args):
        if args[0] != "show":
            return ""
        state, last, upcoming = units[args[1]]
        return f"ActiveState=active\nSubState={state}\nLastTriggerUSec={last}\nNextElapseUSecRealtime={upcoming}"

    checks = monitor._infrastructure(
        tmp_path, NOW, "", "", "", ("localhost", 5432),
        lambda *_, **kw: 200, lambda *_: None, systemctl, (), dict.fromkeys(units, 54), lambda _: 30, lambda: 30,
    )
    by_name = {row["name"]: row for row in checks}
    assert by_name["offset"] == {"name": "offset", "status": "ok", "last_trigger": "2026-11-26T09:05:00+00:00"}
    assert by_name["local_tz"]["status"] == "ok"
    assert by_name["local_tz"]["last_trigger"] == NOW.isoformat()
    assert by_name["na_first"] == {
        "name": "na_first",
        "status": "ok",
        "reason": "waiting_first_trigger",
        "next_trigger": "2026-11-27T07:01:30+00:00",
    }
    assert by_name["bad_tz"]["status"] == "unknown"
    assert by_name["bad_tz"]["reason"] == "ValueError"
