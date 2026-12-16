"""Local MCP server. The transport carries one UTF-8 JSON-RPC message per line."""

from __future__ import annotations

import inspect
import json
import os
import re
import sys
from collections import deque
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, TypeAdapter, ValidationError, with_config
from typing_extensions import Required, TypedDict

from apps.monitoring.system_health import EXIT_CODES, read_snapshot, storage_directory

_STRICT = ConfigDict(strict=True, extra="forbid")


@with_config(_STRICT)
class HealthArgs(TypedDict, total=False):
    include_history: bool


@with_config(_STRICT)
class DigestArgs(TypedDict, total=False):
    limit: Annotated[int, Field(ge=1, le=5)]


@with_config(_STRICT)
class Alert(TypedDict, total=False):
    title: Required[Annotated[str, Field(min_length=1, max_length=1024)]]
    url: Required[Annotated[str, Field(min_length=1, max_length=2083)]]
    publisher: Required[Annotated[str, Field(min_length=1, max_length=255)]]
    published_at: Required[Annotated[str, Field(min_length=1, max_length=64)]]
    summary: Annotated[str, Field(max_length=4096)]
    title_zh: Annotated[str, Field(max_length=1024)]
    publisher_zh: Annotated[str, Field(max_length=255)]
    summary_zh: Annotated[str, Field(max_length=4096)]
    content_kind: Literal["event", "institutional_view"]


@with_config(_STRICT)
class SubmitArgs(TypedDict):
    alerts: Annotated[list[Alert], Field(min_length=1, max_length=100)]


def _select(row, fields):
    result = {}
    for key in fields:
        if key in {"affected_modules", "modules"} and key in row:
            result[key] = [m for m in row[key] if isinstance(m, str) and m in _MODULES]
        elif key in row and isinstance(row[key], (str, bool, int, float, type(None))):
            result[key] = row[key]
    return result


_HISTORY_FIELDS = ("checked_at", "status", "state_changed", "affected_modules")
_CHECK_FIELDS = ("name", "status", "reason", "source", "unit", "job", "run_id", "modules", "freshness",
                 "last_trigger", "checked_at", "percent", "http_status")


def _health(args):
    root = storage_directory()
    try:
        report = read_snapshot(root, "system_monitor")
        layers = {}
        for name in ("infrastructure", "scheduler", "data"):
            layer = report["layers"][name]
            layers[name] = {"status": layer["status"], "checks": [
                _select(row, _CHECK_FIELDS) for row in layer["checks"]
            ]}
        if report["status"] not in EXIT_CODES:
            raise ValueError("invalid status")
    except (FileNotFoundError, ValueError, OSError, KeyError, TypeError):
        return {"status": "unavailable", "reason": "system_monitor_snapshot_missing_or_invalid"}
    result = {**_select(report, _HISTORY_FIELDS), "layers": layers}
    from datetime import datetime
    from apps.monitoring.daily_operations import BEIJING, read_daily_operations
    try:
        daily = read_daily_operations(root, datetime.now(BEIJING).date())
        observed = _select(daily, ("schema_version", "day", "timezone", "checked_at", "observation"))
        observed["items"] = [_select(item, ("id", "group", "label", "cadence", "schedule", "status", "detail",
                                            "diagnostic", "reason_code", "evidence_id", "run_id", "run_state", "observed_at"))
                             for item in daily["items"]]
        oi = daily.get("cme_open_interest")
        if oi:
            held = _select(oi, ("product", "trade_date", "phase", "unit", "scope", "open_interest", "oi_change",
                                "expiries", "checked_fields", "source_sha256", "binding_id"))
            held["sides"] = {s: _select(oi["sides"][s], ("open_interest", "oi_change")) for s in ("CALL", "PUT")}
            held["concentrations"] = [{**_select(m, ("expiry", "open_interest")),
                                       "peaks": [_select(p, ("side", "strike", "open_interest", "oi_change")) for p in m["peaks"]]}
                                      for m in oi["concentrations"]]
            settlement = oi.get("settlement")
            if settlement:
                pricing = _select(settlement, ("schema_version", "trade_date", "phase", "bulletin", "available_at",
                                                "printed_controls", "net_gex", "gamma_flips"))
                pricing["sources"] = {s: _select(settlement["sources"][s], ("sha256", "acquired_at"))
                                      for s in ("PG62", "PG64")}
                pricing["months"] = [_select(m, ("expiry", "underlying", "last_trade_at", "settlement",
                                                  "open_interest", "modelled_oi", "rows", "modelled_rows",
                                                  "atm_iv", "skew_25d", "net_gex")) for m in settlement["months"]]
                held["settlement"] = pricing
            observed["cme_open_interest"] = held
        result["daily_operations"] = observed
    except (ValueError, OSError, KeyError, TypeError):
        result["daily_operations"] = {"status": "unavailable", "reason": "daily_operations_snapshot_missing_or_invalid"}
    result["operations_runbook"] = "04-daily-operations.md"
    try:
        warehouse = read_snapshot(root, "warehouse_freshness")
        result["warehouse_freshness"] = {
            "status": warehouse["status"], "checked_at": warehouse["checked_at"],
            "items": [_select(row, ("source", "status", "observed_at", "expected")) for row in warehouse["items"]],
        }
    except (ValueError, OSError, KeyError, TypeError):
        result["warehouse_freshness"] = {"status": "unavailable", "reason": "warehouse_snapshot_missing_or_invalid"}
    if args.get("include_history"):
        try:
            with (root / "monitoring/system_monitor/history.jsonl").open(encoding="utf-8") as stream:
                result["history"] = [_select(json.loads(line), _HISTORY_FIELDS) for line in deque(stream, maxlen=20)]
        except (ValueError, OSError, TypeError):
            result["history"] = {"status": "unavailable", "reason": "history_missing_or_invalid"}
    return result


_DIGEST_REPORT_TYPES = (
    "gold_macro_daily",
    "gold_policy_daily",
    "final_report",
    "macro_report",
    "options_report",
    "macro_event_followup",
    "weekly_context_revision",
    "jin10_research_report",
)


def _digest(args):
    from apps.api.services.report_index_service import list_reports_index

    limit = args.get("limit", 3)
    params = inspect.signature(list_reports_index).parameters
    if "limit" in params and "report_type" in params:
        reports = list_reports_index(
            limit=limit,
            report_type=",".join(_DIGEST_REPORT_TYPES),
        )["reports"]
    else:
        allowed = set(_DIGEST_REPORT_TYPES)
        reports = [
            row
            for row in list_reports_index()["reports"]
            if row.get("type") in allowed
        ][:limit]
    if not reports:
        return {"status": "unavailable", "reason": "no_available_research_reports"}
    items = []
    for row in reports:
        item = _select(row, ("report_id", "type", "title", "trade_date", "generated_at", "publication_status"))
        permission = row.get("publish_allowed")
        item.update(publish_allowed=permission if isinstance(permission, bool) else None,
                    quality_status=row.get("quality_status") or row.get("review_status") or "unknown",
                    summary=row["summary"] if isinstance(row.get("summary"), str) else None)
        items.append(item)
    return {"status": "available", "reports": items}


def _submit(args):
    from scripts.import_grok_alerts import ingest_grok_alerts_payload

    return ingest_grok_alerts_payload(args)


_TOOLS = {
    "get_system_health": ("Read the latest monitoring snapshots and affected business modules.", HealthArgs, _health),
    "get_latest_research_digest": ("Read qualified report index metadata and available summaries.", DigestArgs, _digest),
    "submit_grok_alerts": ("Record supplemental, single-source leads and translation receipts.", SubmitArgs, _submit),
}
_ADAPTERS = {name: TypeAdapter(args) for name, (_, args, _) in _TOOLS.items()}
_VERSIONS = ("2024-11-05", "2025-03-26")
# Only allowlisted result fields leave the server. Free-text fields can still contain operational details.
_SECRET = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:bearer\s+|(?:api[_-]?key|token|secret|pass(?:word|wd)?|authorization)"
    r"""\s*["']?\s*[:=]\s*["']?(?:bearer\s+)?)[^\s,;"'\u3400-\u9fff\u3000-\u303f\uff00-\uffef]+"""
    r"|(?<![A-Za-z0-9_])(?:sk-|ghp_|github_pat_|xox[baprs]-)[A-Za-z0-9._-]+",
)
_LOCATION = re.compile(
    r"""(?:[A-Za-z][A-Za-z0-9+.-]*://|(?<![A-Za-z0-9_])(?:[A-Za-z]:[\\/]|/|~[/\\]|\.\.?[/\\]))"""
    r"""[^\s"'，。；：、（）【】《》\u3400-\u9fff\u3000-\u303f\uff00-\uffef]+""",
)
_PATH_PREFIXES = (
    "apps|configs?|dagster_finance|database|deploy|docs|logs|outputs?|parsed|raw|"
    "scripts|storage|tests|tmp|var|etc|home|opt|srv|usr|mnt|data|state|releases|"
    "features|analysis|monitoring|archive"
)
_PATH_EXTS = (
    "py|pyc|json|jsonl|ya?ml|toml|env|ini|cfg|conf|log|txt|md|csv|tsv|sql|"
    "sqlite3?|db|pdf|png|jpe?g|sh|bash|pem|key|crt|p12|pfx|sock|pid|xml|html|lock"
)
_RELATIVE_PATH = re.compile(
    rf"(?<![A-Za-z0-9_/\\])(?:"
    rf"[A-Za-z0-9._-]+(?:\\[A-Za-z0-9._-]+)+"
    rf"|(?:{_PATH_PREFIXES})(?:/[A-Za-z0-9._-]+)+"
    rf"|[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+\.(?:{_PATH_EXTS})"
    rf")(?![A-Za-z0-9_/\\])",
    re.IGNORECASE,
)
_MODULES = {"strategy/intraday", "rates-dollar/macro", "intel/event-flow", "cme-options"}


def _redact(value, secrets):
    if isinstance(value, dict):
        return {key: _redact(item, secrets) for key, item in value.items()
                if not re.search("password|passwd|secret|token|api.?key|path|database_url|dsn|redis_url", key, re.I)}
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    if not isinstance(value, str) or value in _MODULES:
        return value
    for secret in secrets:
        value = value.replace(secret, "[redacted]")
    return _RELATIVE_PATH.sub("[redacted]", _LOCATION.sub("[redacted]", _SECRET.sub("[redacted]", value)))[:2048]


def _tool_result(payload, *, failed=False):
    secrets = {v for k, v in os.environ.items() if len(v) >= 4 and
               (k in {"DATABASE_URL", "FINANCE_AGENT_STORAGE_ROOT"} or
                re.search(r"(?:KEY|TOKEN|SECRET|PASS(?:WORD|WD)?|DSN|PROXY|REDIS_URL)$", k, re.I))}
    safe = _redact(payload, sorted(secrets, key=len, reverse=True))
    return {"content": [{"type": "text", "text": json.dumps(safe, ensure_ascii=False)}], "isError": failed}


def _error(identifier, code, message):
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


class Server:
    def __init__(self):
        self.initialized = False

    def handle(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return _error(None, -32600, "Invalid Request")
        method = message["method"]
        if "id" not in message:
            return None  # JSON-RPC notifications never receive responses.
        identifier = message["id"]
        if type(identifier) not in (str, int):
            return _error(None, -32600, "Invalid request id")
        params = message.get("params", {})
        if not isinstance(params, dict):
            return _error(identifier, -32602, "Invalid params")
        if method == "initialize":
            version = params.get("protocolVersion")
            if not isinstance(version, str):
                return _error(identifier, -32602, "Missing protocolVersion")
            self.initialized = True
            result = {"protocolVersion": version if version in _VERSIONS else _VERSIONS[-1],
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "finance-agent-grok", "version": "1.0"}}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return _error(identifier, -32002, "Server not initialized")
        elif method == "tools/list":
            result = {"tools": [{"name": name, "description": description, "inputSchema": _ADAPTERS[name].json_schema()}
                                for name, (description, _, _) in _TOOLS.items()]}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in _TOOLS:
                return _error(identifier, -32602, "Unknown tool")
            try:
                args = _ADAPTERS[name].validate_python(params.get("arguments", {}))
            except ValidationError:
                return _error(identifier, -32602, "Arguments do not match the tool schema")
            try:
                data = _TOOLS[name][2](args)
                result = _tool_result(data, failed=data.get("status") == "failed")
            except Exception as exc:
                print(f"{name} failed ({type(exc).__name__})", file=sys.stderr)
                result = _tool_result({"status": "unavailable", "reason": "tool_execution_failed"}, failed=True)
        else:
            return _error(identifier, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": identifier, "result": result}


def serve(reader, writer):
    server = Server()
    limit = 8 * 1024 * 1024
    while line := reader.readline(limit + 1):
        try:
            if len(line) > limit:
                while not line.endswith(b"\n") and (line := reader.readline(limit + 1)):
                    pass
                response = _error(None, -32600, "Message size limit exceeded")
            else:
                response = server.handle(json.loads(line))
        except (ValueError, UnicodeError, RecursionError):
            response = _error(None, -32700, "Parse error")
        if response is not None:
            writer.write(json.dumps(response, ensure_ascii=True, allow_nan=False) + "\n")
            writer.flush()
