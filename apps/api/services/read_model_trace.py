"""ASGI boundary for the bounded read-model tracing context."""

from __future__ import annotations

import json
from typing import Any

from database.read_model_trace import (
    REQUEST_ID_HEADER,
    configure_read_model_trace_logging,
    current_read_model_request_id,
    current_read_model_route,
    is_read_model_route,
    normalize_request_id,
    read_model_route_template,
    reset_read_model_trace,
    set_read_model_trace,
    trace_call,
    trace_phase,
)
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class ReadModelTraceMiddleware:
    """Attach IDs and terminal timing only to GET read-model requests.

    This is a pure ASGI middleware so the terminal response-start/body events
    are visible.  An unhandled read-model exception gets a generic 500 with
    the same request id, while no response body is ever placed in telemetry.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "")
        if scope.get("method") != "GET" or not is_read_model_route(path):
            await self.app(scope, receive, send)
            return

        request_id = normalize_request_id(_header_value(scope, REQUEST_ID_HEADER))
        route = read_model_route_template(path) or "/api/read-model/{resource}"
        route_token = _set_context(route=route, request_id=request_id)
        response_started = False
        status_code: int | None = None

        async def send_traced(message: Message) -> None:
            nonlocal response_started, status_code
            if message.get("type") == "http.response.start":
                response_started = True
                status_code = int(message.get("status") or 500)
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != REQUEST_ID_HEADER.lower().encode("ascii")
                ]
                headers.append((REQUEST_ID_HEADER.lower().encode("ascii"), request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            with trace_phase("http.request") as span:
                try:
                    await self.app(scope, receive, send_traced)
                    if status_code is not None:
                        span.metric("status_code", status_code)
                        if status_code >= 400:
                            span.outcome("http_error")
                except Exception as exc:
                    span.record_exception(exc)
                    span.outcome("http_error")
                    if response_started:
                        raise
                    # ServerErrorMiddleware sits outside user middleware, so
                    # an unhandled exception would otherwise bypass our send
                    # wrapper and lose the request-id header.
                    body = json.dumps({"detail": "Internal Server Error"}).encode("utf-8")
                    await send_traced(
                        {
                            "type": "http.response.start",
                            "status": 500,
                            "headers": [
                                (b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode("ascii")),
                            ],
                        }
                    )
                    await send_traced({"type": "http.response.body", "body": body})
                    span.metric("status_code", 500)
        finally:
            _reset_context(route_token)


def _header_value(scope: Scope, name: str) -> str | None:
    wanted = name.lower().encode("ascii")
    for key, value in scope.get("headers", []):
        if key.lower() == wanted:
            return value.decode("latin-1")
    return None


def _set_context(*, route: str, request_id: str) -> tuple[Any, Any]:
    return set_read_model_trace(route=route, request_id=request_id)


def _reset_context(tokens: tuple[Any, Any]) -> None:
    reset_read_model_trace(tokens)


__all__ = [
    "REQUEST_ID_HEADER",
    "ReadModelTraceMiddleware",
    "configure_read_model_trace_logging",
    "current_read_model_request_id",
    "current_read_model_route",
    "trace_call",
    "trace_phase",
]
