"""Read-only host, scheduler and data probes for the local research stack."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import socket
import subprocess
from collections import deque
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.request import ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apps.runtime.storage_paths import configured_storage_root

EXIT_CODES = {"ok": 0, "warn": 1, "unknown": 1, "critical": 2}
DEFAULT_SCHEDULES = ("premarket_daily", "data_quality_monitor_daily")
# The market/CME timers pause for weekends. Their data freshness is checked separately.
DEFAULT_TIMERS = {"source-health-snapshot.timer": 26, "report-window-scanner.timer": 14,
                  "finance-agent-market-refresh.timer": 54, "finance-agent-cme-refresh.timer": 74}
IGNORE_UNITS = ("finance-agent-noon-",)
DAGSTER_QUERY = """
query SystemMonitor($since: Float!) {
  repositoriesOrError {
    ... on RepositoryConnection { nodes { schedules { name scheduleState { status } } } }
  }
  started: runsOrError(filter: {statuses: [STARTED]}) {
    ... on Runs { results { runId jobName startTime } }
  }
  failures: runsOrError(filter: {statuses: [FAILURE], updatedAfter: $since}, limit: 30) {
    ... on Runs { results { runId jobName } }
  }
}
"""


def storage_directory(root=None) -> Path:
    return Path(root or configured_storage_root() or Path(__file__).resolve().parents[2] / "storage")


def read_snapshot(root, name):
    path = storage_directory(root) / "monitoring" / name / "latest.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("invalid monitoring snapshot")
    return payload


def _time(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, UTC)
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timezone missing")
    return parsed.astimezone(UTC)


_SYSTEMD_TS_RE = re.compile(
    r"^(?:[A-Za-z]{3}\s+)?(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+([A-Za-z0-9_/+:-]+)$"
)
_OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


def _systemd_time(value: str | None) -> datetime | None:
    text = (value or "").strip()
    if not text or text.lower() == "n/a":
        return None
    match = _SYSTEMD_TS_RE.fullmatch(text)
    if not match:
        raise ValueError("invalid systemd timestamp")
    naive = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
    tz_token = match.group(2)
    if tz_token in {"UTC", "GMT", "Z", "+0000", "+00:00"}:
        return naive.replace(tzinfo=UTC)
    offset = _OFFSET_RE.fullmatch(tz_token)
    if offset:
        sign = 1 if offset.group(1) == "+" else -1
        delta = timedelta(hours=int(offset.group(2)), minutes=int(offset.group(3))) * sign
        return naive.replace(tzinfo=timezone(delta)).astimezone(UTC)
    local_tz = datetime.now().astimezone().tzinfo
    if local_tz is not None:
        local_dt = naive.replace(tzinfo=local_tz)
        if local_dt.tzname() == tz_token:
            return local_dt.astimezone(UTC)
    try:
        return naive.replace(tzinfo=ZoneInfo(tz_token)).astimezone(UTC)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unsupported systemd timezone: {tz_token}") from exc


def _request(url, *, body=None, expect_json=True):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    with build_opener(ProxyHandler({})).open(req, timeout=4) as response:
        return json.load(response) if expect_json else response.status


def _tcp(host, port):
    with socket.create_connection((host, port), timeout=3):
        pass


def _systemctl(*args):
    result = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                            check=True, timeout=5, env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    return result.stdout


def _memory_percent():
    fields = {key: int(value.split()[0]) for key, value in
              (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())}
    return 100 * (1 - fields["MemAvailable"] / fields["MemTotal"])


def _disk_percent(path):
    usage = shutil.disk_usage(path)
    return 100 * usage.used / usage.total


def _check(name, status="ok", reason=None, **fields):
    return {"name": name, "status": status, **({"reason": reason} if reason else {}), **fields}


def _probe(name, fn, *, failure="unknown"):
    # Probe failures are independent. Keep the category without recording credentials in exception text.
    try:
        return fn()
    except (OSError, ValueError, KeyError, TypeError, OverflowError, subprocess.SubprocessError) as exc:
        return [_check(name, failure, type(exc).__name__)]


def _level(checks):
    for level in ("critical", "unknown", "warn"):
        if any(row["status"] == level for row in checks):
            return level
    return "ok"


def _modules(source):
    key = source.lower()
    if key.startswith("twelvedata_xauusd"):
        return ["strategy/intraday"]
    if key.startswith("cme"):
        return ["cme-options"]
    if key.startswith(("fred", "treasury", "fed", "dxy")):
        return ["rates-dollar/macro"]
    if any(tag in key for tag in ("news", "grok", "jin10", "gdelt", "calendar", "rss", "reuters")):
        return ["intel/event-flow"]
    return []


def _infrastructure(root, now, api, frontend, dagster, postgres, request, tcp, systemctl,
                    ignore_prefixes, timers, disk, memory):
    checks = []

    def http(name, url):
        status = request(url, expect_json=False)
        return [_check(name, "ok" if 200 <= status < 300 else "critical", http_status=status)]

    for name, url in (("api", api + "/ready"), ("frontend", frontend + "/"), ("dagster", dagster + "/server_info")):
        checks += _probe(name, lambda: http(name, url), failure="critical")

    def database():
        tcp(*postgres)
        return [_check("postgresql")]

    checks += _probe("postgresql", database, failure="critical")

    def units():
        lines = systemctl("list-units", "--failed", "--plain", "--no-legend", "--no-pager").splitlines()
        failed = [line.split()[0] for line in lines if line.strip()]
        return [_check("systemd_units", "warn", "failed_unit", unit=unit)
                for unit in failed if not unit.startswith(ignore_prefixes)] or [_check("systemd_units")]

    checks += _probe("systemd_units", units)

    def timer(unit, hours):
        output = systemctl("show", unit, "-p", "ActiveState", "-p", "SubState",
                           "-p", "LastTriggerUSec", "-p", "NextElapseUSecRealtime")
        properties = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        if properties["ActiveState"] != "active":
            return [_check(unit, "warn", "inactive_timer")]
        if properties.get("SubState") == "elapsed":
            return [_check(unit, "warn", "timer_not_scheduled")]
        stamp = _systemd_time(properties.get("LastTriggerUSec"))
        if stamp is None:
            # A fresh systemd instance may have the next market open but no last tick.
            next_at = _systemd_time(properties.get("NextElapseUSecRealtime"))
            if properties.get("SubState") != "waiting" or next_at is None:
                return [_check(unit, "unknown", "timer_trigger_unrecorded")]
            if not timedelta(0) < next_at - now <= timedelta(hours=hours):
                return [_check(unit, "warn", "timer_outside_window", next_trigger=next_at.isoformat())]
            return [_check(unit, reason="waiting_first_trigger", next_trigger=next_at.isoformat())]
        if not timedelta(0) <= now - stamp <= timedelta(hours=hours):
            return [_check(unit, "warn", "timer_outside_window", last_trigger=stamp.isoformat())]
        return [_check(unit, last_trigger=stamp.isoformat())]

    for unit, hours in timers.items():
        checks += _probe(unit, lambda: timer(unit, hours))

    def utilization(name, measure):
        percent = round(measure(), 1)
        level = "critical" if percent >= 95 else "warn" if percent >= 85 else "ok"
        return [_check(name, level, "high_utilization" if level != "ok" else None, percent=percent)]

    for name, measure in (("disk", lambda: disk(root)), ("memory", memory)):
        checks += _probe(name, lambda: utilization(name, measure))
    return checks


def _scheduler(now, dagster, api, request, schedules, stale_minutes):
    since = now - timedelta(days=1)
    payload = {"query": DAGSTER_QUERY, "variables": {"since": since.timestamp()}}
    try:
        response = request(dagster + "/graphql", body=payload)
        data = response["data"] or {}
    except (OSError, TypeError, ValueError, KeyError) as exc:
        data = {}
        checks = [_check("dagster_graphql", "unknown", type(exc).__name__)]
    else:
        checks = [_check("dagster_graphql", "unknown", "graphql_errors")] if response.get("errors") else []

    def schedule_states():
        states = {s["name"]: s["scheduleState"]["status"] for repo in data["repositoriesOrError"]["nodes"]
                  for s in repo["schedules"]}
        results = [_check("schedule_inventory", schedules=states)]
        for key in schedules:
            state = states.get(key)
            level = "ok" if state == "RUNNING" else "critical" if state == "STOPPED" else "unknown"
            results.append(_check(key, level, state or "schedule_missing"))
        if "news_refresh_4h" in states and "news_refresh_4h" not in schedules:
            results.append(_check("news_refresh_4h", reason=states["news_refresh_4h"]))
        return results

    def run_states():
        result = []
        for run in data["started"]["results"]:
            age = _probe("started_run", lambda: [
                _check("started_run", "warn", "stale_started", run_id=run["runId"], job=run["jobName"])
            ] if now - _time(run["startTime"]) > timedelta(minutes=stale_minutes) else [])
            result.extend(age)
        return result or [_check("started_runs")]

    def recent_failures():
        return [_check("failed_run", "warn", "recent_failure", run_id=run["runId"], job=run["jobName"])
                for run in data["failures"]["results"]] or [_check("recent_runs")]

    for name, fn in (("schedules", schedule_states), ("started_runs", run_states), ("recent_runs", recent_failures)):
        checks += _probe(name, fn)

    def recent_tasks():
        dash = request(api + "/dashboard/system-status")
        if not dash["db_available"]:
            return [_check("recent_tasks", "unknown", "task_store_unavailable")]
        return [_check("recent_task", "warn", task["status"], run_id=task["id"], job=task["name"])
                for task in dash["recent_tasks"] if task["status"] in {"blocked", "failed"}
                and _time(task["created_at"]) >= since] or [_check("recent_tasks")]

    checks += _probe("recent_tasks", recent_tasks)
    return checks


def warehouse_checks(report, now, max_minutes):
    checked = _time(report["checked_at"])
    age = now - checked
    stale = age < timedelta(0) or age > timedelta(minutes=max_minutes)
    checks = [_check("warehouse_report", "warn" if stale else "ok", "report_outside_window" if stale else None,
                     checked_at=checked.isoformat())]
    if not report.get("items") or report.get("status") == "unavailable":
        checks.append(_check("warehouse_items", "unknown", "no_warehouse_evidence"))
    for row in report.get("items", []):
        status = row.get("status", "unknown")
        level = {"fresh": "ok", "not_due": "ok", "late": "warn", "failed": "critical"}.get(status, "unknown")
        source = row["source"]
        checks.append(_check("warehouse_source", level, status, source=source, modules=_modules(source)))
    return checks


def _data_checks(root, now, api, request, max_minutes):
    def sources():
        rows = request(api + "/api/data-sources/health/latest")["items"]
        checks = []
        for row in rows:
            source = row["source_key"]
            status = row.get("data_status", "unknown")
            freshness = row.get("freshness_status", "unknown")
            if row.get("readiness_state") == "blocked" or status == "unavailable":
                level = "warn"
            elif status == "live" and freshness in {"fresh", "not_applicable"}:
                level = "ok"
            else:
                level = "unknown" if "unknown" in (status, freshness) else "warn"
            checks.append(_check("source_health", level, row.get("readiness_state") or status,
                                 source=source, freshness=freshness, modules=_modules(source)))
        return checks or [_check("source_health", "unknown", "no_source_evidence")]

    return _probe("warehouse_report", lambda: warehouse_checks(read_snapshot(root, "warehouse_freshness"),
                                                               now, max_minutes)) + _probe("source_health", sources)


def collect_system_health(*, storage_root=None, now=None, api_url="http://127.0.0.1:8000",
                          frontend_url="http://127.0.0.1:8080", dagster_url="http://127.0.0.1:3333",
                          postgres=("127.0.0.1", 55432), schedules=DEFAULT_SCHEDULES,
                          timers=None, ignore_prefixes=(), stale_minutes=45, warehouse_max_minutes=60,
                          request=_request, tcp=_tcp, systemctl=_systemctl, disk=_disk_percent, memory=_memory_percent):
    root = storage_directory(storage_root)
    now = now or datetime.now(UTC)
    infra = _infrastructure(root, now, api_url, frontend_url, dagster_url, postgres, request, tcp, systemctl,
                            IGNORE_UNITS + tuple(ignore_prefixes), DEFAULT_TIMERS if timers is None else timers,
                            disk, memory)
    scheduler = _scheduler(now, dagster_url, api_url, request, schedules, stale_minutes)
    data = _data_checks(root, now, api_url, request, warehouse_max_minutes)
    checks = infra + scheduler + data
    issues = [{key: row[key] for key in ("name", "status", "reason", "source", "unit", "job", "run_id", "freshness")
               if key in row} for row in checks if row["status"] != "ok"]
    fingerprint = hashlib.sha256(json.dumps(sorted(json.dumps(i, sort_keys=True) for i in issues)).encode()).hexdigest()
    return {"checked_at": now.isoformat(), "status": _level(checks), "fingerprint": fingerprint,
            "affected_modules": sorted({module for row in data if row["status"] != "ok" for module in row.get("modules", [])}),
            "layers": {key: {"status": _level(rows), "checks": rows} for key, rows in
                       (("infrastructure", infra), ("scheduler", scheduler), ("data", data))}}


def _replace(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as stream:
        tmp = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def persist_system_health(report, *, storage_root=None):
    directory = storage_directory(storage_root) / "monitoring/system_monitor"
    directory.mkdir(parents=True, exist_ok=True)
    history = directory / "history.jsonl"
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = deque(maxlen=2000)
        if history.exists():
            with history.open(encoding="utf-8") as stream:
                rows.extend(line for line in stream if line.strip())
        prior = {}
        if rows:
            try:
                loaded = json.loads(rows[-1])
                if isinstance(loaded, dict):
                    prior = loaded
            except ValueError:
                prior = {}
        report = {**report, "state_changed": report["fingerprint"] != prior.get("fingerprint")}
        entry = {k: report[k] for k in ("checked_at", "status", "fingerprint", "state_changed", "affected_modules")}
        rows.append(json.dumps(entry, ensure_ascii=False) + "\n")
        _replace(history, "".join(rows))
        _replace(directory / "latest.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report
