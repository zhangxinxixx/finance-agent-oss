from __future__ import annotations

import re
from collections.abc import Mapping


RETRYABLE_ERROR_TYPES = frozenset({"network_timeout", "data_unavailable"})
_MAX_ERROR_TEXT = 240
_ERROR_TYPE_PREFIX = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,60}(?:Error|Exception|Timeout)):")
_ERROR_TYPE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_SENSITIVE_ERROR_TEXT = re.compile(
    r"""[\r\n]|\bbearer\s+\S+"""
    r"""|\b(?:x[_-])?(?:authorization|(?:api|access|auth|audit|refresh|session|client|private)[_ -]?(?:key|token|secret)"""
    r"""|token|secret|password|passwd|pwd|dsn|dbname|database_url)\b["']?(?:\s*[:=]|\s+\S)"""
    r"""|\b[a-z][a-z0-9+.-]*://"""
    r"""|(?:^|[\s=:(\["'\x60])(?:~?/|[a-z]:[/\\]|\\\\)\S"""
    r"""|\[(?:sql|parameters|statement)\]|\b(?:sql|parameters)\s*:"""
    r"""|\b(?:select|insert\s+into|delete\s+from|merge\s+into|update\s+\S+\s+set"""
    r"""|(?:create|alter|drop|truncate)\s+table)\s+\S"""
    r"""|\b(?:(?:raw|system|user|assistant)[_ -])?(?:prompt|completion)(?:[_ -](?:text|messages))?\b["']?\s*[:=]"""
    r"""|\b(?:response_text|request_messages|messages)\b["']?\s*[:=]"""
    r"""|</?(?:prompt|completion|system|assistant|user)\b|<\|(?:im_start|start_header_id)\|>""",
    re.IGNORECASE,
)


def project_error_text(value: str | None, *, exception_type: str | None = None) -> str | None:
    """Expose a bounded operator summary without copying raw diagnostic bodies."""
    if value is None:
        return None
    text = value.strip()
    if _SENSITIVE_ERROR_TEXT.search(text):
        prefix = _ERROR_TYPE_PREFIX.match(text)
        error_type = exception_type if exception_type and _ERROR_TYPE_NAME.fullmatch(exception_type) else None
        error_type = error_type or (prefix[1] if prefix else None)
        return f"{error_type}: details redacted" if error_type else "Error details redacted"
    if len(text) > _MAX_ERROR_TEXT:
        return text[:_MAX_ERROR_TEXT - 1] + "…"
    return text


def project_step_error_text(
    value: str | None, structured: Mapping | None, *, error_type: str | None = None,
) -> str | None:
    """Prefer the persisted structured summary, with a safe fallback for older steps."""
    exception_type = None
    if isinstance(structured, Mapping):
        candidate_type = structured.get("exception_type") or structured.get("error_type")
        if isinstance(candidate_type, str) and _ERROR_TYPE_NAME.fullmatch(candidate_type):
            exception_type = candidate_type
        message = structured.get("message")
        if isinstance(message, str) and message.strip():
            value = message
    prefixed = _ERROR_TYPE_PREFIX.match(value.strip()) if value else None
    return project_error_text(value, exception_type=exception_type or (prefixed[1] if prefixed else error_type))


def classify_error_type(exc: Exception) -> str:
    """Classify an exception into a structured error type for observability."""
    exc_name = type(exc).__name__
    exc_msg = str(exc).lower()

    # Network / connectivity errors
    if exc_name in (
        "ConnectionError",
        "TimeoutError",
        "ConnectTimeout",
        "ReadTimeout",
        "ConnectionResetError",
        "SocketError",
    ) or "timeout" in exc_msg or "connection" in exc_msg:
        return "network_timeout"

    # Data unavailable (source returned no data / 404)
    if exc_name in ("DataUnavailableError",) or "not found" in exc_msg or "unavailable" in exc_msg:
        return "data_unavailable"

    # Parse / validation errors (bad data, won't fix on retry)
    if exc_name in (
        "ValueError",
        "TypeError",
        "KeyError",
        "JSONDecodeError",
        "ValidationError",
    ) or "parse" in exc_msg:
        return "parse_failure"

    # Config / setup errors (won't fix on retry)
    if exc_name in (
        "ConfigError",
        "EnvironmentError",
        "KeyError",
    ) or "config" in exc_msg or "api key" in exc_msg:
        return "config_error"

    # Default: unknown, conservatively retryable by caller policy if desired.
    return "unknown"


def is_retryable_error_type(error_type: str | None) -> bool:
    return str(error_type or "") in RETRYABLE_ERROR_TYPES
