"""Bounded request and phase tracing for selected read-model endpoints.

The tracing surface is deliberately small.  It carries only a request id,
route, phase timing, bounded counters, and an exception type/stack summary.
SQL text, parameters, response bodies, environment values, and exception
messages are never placed in log records.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import json
import logging
import re
import sys
import time
import traceback
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, ParamSpec, TypeVar
from uuid import uuid4

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_PHASE_RE = re.compile(r"^[a-z][a-z0-9_.:-]{0,95}$")
_TRACE_ROUTE = ContextVar("read_model_trace_route", default=None)
_TRACE_REQUEST_ID = ContextVar("read_model_trace_request_id", default=None)

# Only these route families use the phase telemetry.  This keeps the
# observability boundary from becoming application-wide logging.
_READ_MODEL_EXACT_ROUTES = {
    "/api/gold/workspace",
    "/api/strategy-cards",
    "/api/strategy-cards/assets",
    "/api/strategy-cards/latest",
    "/api/options/decision",
    "/api/options/snapshot",
    "/api/options/dates",
    "/api/options/report",
    "/api/options/visual-report/latest",
    "/api/options/visual-report",
    "/api/live-strategy/latest",
    "/api/live-strategy/history",
    "/api/live-strategy/recompute-preview",
}
_READ_MODEL_ROUTE_PREFIXES = (
    "/api/options/",
    "/api/live-strategy/",
    "/api/strategy-cards/",
)

_SAFE_COUNTERS = {
    "row_count",
    "date_count",
    "candidate_count",
    "selected_count",
    "result_count",
    "status_code",
}

P = ParamSpec("P")
R = TypeVar("R")


class ReadModelTraceJsonFormatter(logging.Formatter):
    """Render only the bounded, already-sanitized trace fields as JSON."""

    _FIELDS = {
        "read_model_request_id": "request_id",
        "read_model_route": "route",
        "read_model_phase": "phase",
        "read_model_event": "event",
        "read_model_at_epoch": "at_epoch",
        "read_model_outcome": "outcome",
        "read_model_duration_ms": "duration_ms",
        "read_model_row_count": "row_count",
        "read_model_date_count": "date_count",
        "read_model_candidate_count": "candidate_count",
        "read_model_selected_count": "selected_count",
        "read_model_result_count": "result_count",
        "read_model_status_code": "status_code",
        "read_model_exception": "exception",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            output_name: getattr(record, input_name)
            for input_name, output_name in self._FIELDS.items()
            if hasattr(record, input_name)
        }
        return json.dumps(
            {"record_type": "read_model_trace", **payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )


def configure_read_model_trace_logging(*, stream: Any | None = None) -> logging.Handler:
    """Attach one safe INFO stream handler to the trace logger.

    The application calls this from its lifespan instead of changing the
    process-wide root logger.  A launcher may install its own handler first;
    in that case the existing handler is preserved and no duplicate default
    stream is added.
    """

    for handler in logger.handlers:
        if getattr(handler, "_finance_agent_read_model_trace", False):
            return handler
    if logger.handlers:
        # A launcher-provided SafeTraceHandler is authoritative even when it
        # does not import this module's marker attribute.
        return logger.handlers[0]
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setLevel(logging.INFO)
    handler.setFormatter(ReadModelTraceJsonFormatter())
    handler._finance_agent_read_model_trace = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    return handler


def is_read_model_route(path: str) -> bool:
    """Return whether ``path`` belongs to the bounded read-model surface."""

    return path in _READ_MODEL_EXACT_ROUTES or path.startswith(_READ_MODEL_ROUTE_PREFIXES)


def read_model_route_template(path: str) -> str | None:
    """Map a read route to a stable template without logging private IDs."""

    if path in _READ_MODEL_EXACT_ROUTES:
        return path
    for prefix in _READ_MODEL_ROUTE_PREFIXES:
        if path.startswith(prefix):
            return prefix.rstrip("/") + "/{resource}"
    return None


def _new_request_id() -> str:
    return uuid4().hex


def normalize_request_id(value: str | None) -> str:
    """Keep a short safe caller id, replacing malformed ids with a UUID."""

    if isinstance(value, str) and _REQUEST_ID_RE.fullmatch(value):
        return value
    return _new_request_id()


def current_read_model_request_id() -> str | None:
    """Return the request id in async or sync/thread-pool read code."""

    return _TRACE_REQUEST_ID.get()


def current_read_model_route() -> str | None:
    return _TRACE_ROUTE.get()


def set_read_model_trace(*, request_id: str, route: str) -> tuple[Any, Any]:
    """Set the context for an ASGI request and return reset tokens."""

    return _TRACE_ROUTE.set(route), _TRACE_REQUEST_ID.set(request_id)


def reset_read_model_trace(tokens: tuple[Any, Any]) -> None:
    route_token, request_token = tokens
    _TRACE_REQUEST_ID.reset(request_token)
    _TRACE_ROUTE.reset(route_token)


@contextmanager
def bind_read_model_trace(*, request_id: str, route: str) -> Iterator[str]:
    """Bind a safe trace identity for a direct read-model service probe.

    API requests normally use :class:`ReadModelTraceMiddleware`.  The explicit
    scope is useful for isolated service tests and diagnostic probes without
    widening tracing to unrelated callers.
    """

    safe_request_id = normalize_request_id(request_id)
    route_token = _TRACE_ROUTE.set(read_model_route_template(route) or route)
    request_token = _TRACE_REQUEST_ID.set(safe_request_id)
    try:
        yield safe_request_id
    finally:
        _TRACE_REQUEST_ID.reset(request_token)
        _TRACE_ROUTE.reset(route_token)


def _safe_exception(exc: BaseException) -> dict[str, object]:
    """Return a stack summary without exception text or local path contents."""

    frames = [
        {
            "file": str(frame.filename).rsplit("/", 1)[-1].rsplit("\\", 1)[-1],
            "line": frame.lineno,
            "function": frame.name,
        }
        for frame in traceback.extract_tb(exc.__traceback__)[-12:]
    ]
    return {"type": type(exc).__name__, "frames": frames}


def _safe_phase(phase: str) -> str:
    if not isinstance(phase, str) or not _PHASE_RE.fullmatch(phase):
        raise ValueError("invalid read-model trace phase")
    return phase


@dataclass
class TraceSpan:
    phase: str
    _started: float = field(default_factory=time.perf_counter)
    _metrics: dict[str, int | float | bool] = field(default_factory=dict)
    _outcome: str | None = None
    _exception: dict[str, object] | None = None
    _active: bool = field(default=False, init=False)

    def __enter__(self) -> "TraceSpan":
        self._active = current_read_model_route() is not None
        if self._active:
            _emit(self.phase, "start")
        return self

    def metric(self, name: str, value: int | float | bool) -> None:
        """Add a bounded numeric/count metric to the end event."""

        if name in _SAFE_COUNTERS and isinstance(value, (int, float, bool)):
            self._metrics[name] = value

    def outcome(self, value: str) -> None:
        if isinstance(value, str) and _PHASE_RE.fullmatch(value):
            self._outcome = value

    def record_exception(self, exc: BaseException) -> None:
        """Record only the safe exception summary before a caller handles it."""

        self._exception = _safe_exception(exc)

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, _tb: Any) -> bool:
        if not self._active:
            return False
        outcome = self._outcome or ("error" if exc is not None else "ok")
        extra: dict[str, object] = {
            "read_model_outcome": outcome,
            "read_model_duration_ms": round((time.perf_counter() - self._started) * 1000, 2),
            **{f"read_model_{key}": value for key, value in self._metrics.items()},
        }
        if exc is not None:
            extra["read_model_exception"] = _safe_exception(exc)
        elif self._exception is not None:
            extra["read_model_exception"] = self._exception
        _emit(self.phase, "end", extra=extra)
        return False


@contextmanager
def trace_phase(phase: str) -> Iterator[TraceSpan]:
    """Trace one bounded phase when a read-model request is active."""

    span = TraceSpan(_safe_phase(phase))
    with span:
        yield span


def trace_call(phase: str, *, result_count: bool = False) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorate a read-model helper with safe phase timing."""

    safe_phase = _safe_phase(phase)

    def decorator(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
            with trace_phase(safe_phase) as span:
                value = function(*args, **kwargs)
                if result_count and isinstance(value, (list, tuple, set, dict)):
                    span.metric("result_count", len(value))
                return value

        return wrapped

    return decorator


def _emit(phase: str, event: str, *, extra: Mapping[str, object] | None = None) -> None:
    route = current_read_model_route()
    request_id = current_read_model_request_id()
    if route is None or request_id is None:
        return
    payload: dict[str, object] = {
        "read_model_request_id": request_id,
        "read_model_route": route,
        "read_model_phase": phase,
        "read_model_event": event,
    }
    if extra:
        payload.update(extra)
    outcome = ""
    if extra:
        outcome = str(extra.get("read_model_outcome") or "")
    duration = ""
    if extra and "read_model_duration_ms" in extra:
        duration = f" duration_ms={extra['read_model_duration_ms']}"
    suffix = f" outcome={outcome}" if outcome else ""
    if extra and "read_model_exception" in extra:
        exception = extra["read_model_exception"]
        if isinstance(exception, Mapping):
            suffix += f" exception_type={exception.get('type', 'unknown')}"
    counters = "".join(
        f" {key.removeprefix('read_model_')}={value}"
        for key, value in (extra or {}).items()
        if key.startswith("read_model_")
        and key.removeprefix("read_model_") in _SAFE_COUNTERS
    )
    at = round(time.time(), 3)
    payload["read_model_at_epoch"] = at
    logger.info(
        "read_model_trace request_id=%s route=%s phase=%s event=%s at_epoch=%s%s%s%s",
        request_id,
        route,
        phase,
        event,
        at,
        suffix,
        duration,
        counters,
        extra=payload,
    )
