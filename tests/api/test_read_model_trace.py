from __future__ import annotations

import io
import json
import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.concurrency import run_in_threadpool

from apps.api.services.read_model_trace import (
    ReadModelTraceMiddleware,
    configure_read_model_trace_logging,
)
from database.read_model_trace import (
    REQUEST_ID_HEADER,
    bind_read_model_trace,
    current_read_model_request_id,
    current_read_model_route,
    trace_phase,
)


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(ReadModelTraceMiddleware)

    @app.get("/api/options/decision")
    async def options_decision() -> dict[str, object]:
        # AnyIO copies contextvars into the sync worker, which is the same
        # boundary used by FastAPI for ordinary def route handlers.
        worker_request_id = await run_in_threadpool(current_read_model_request_id)
        worker_route = await run_in_threadpool(current_read_model_route)
        with trace_phase("test.handler") as span:
            span.metric("result_count", 1)
        return {"request_id": worker_request_id, "route": worker_route}

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/strategy-cards/{card_id}")
    async def strategy_card(card_id: str) -> dict[str, str]:
        raise HTTPException(status_code=404, detail="card not found")

    @app.get("/api/options/crash")
    async def options_crash() -> dict[str, str]:
        raise RuntimeError("sensitive SQL body must not be returned")

    return app


def test_read_model_request_id_header_and_threadpool_context(caplog):
    caplog.set_level(logging.INFO, logger="database.read_model_trace")
    with TestClient(_app()) as client:
        response = client.get("/api/options/decision", headers={REQUEST_ID_HEADER: "trace-http-test"})

    assert response.headers[REQUEST_ID_HEADER] == "trace-http-test"
    assert response.json() == {
        "request_id": "trace-http-test",
        "route": "/api/options/decision",
    }
    records = [record for record in caplog.records if record.name == "database.read_model_trace"]
    assert any(
        record.read_model_phase == "http.request"
        and record.read_model_event == "end"
        and record.read_model_outcome == "ok"
        and record.read_model_status_code == 200
        for record in records
    )
    assert any(record.read_model_phase == "test.handler" for record in records)


def test_trace_is_scoped_to_read_model_routes():
    with TestClient(_app()) as client:
        response = client.get("/api/health", headers={REQUEST_ID_HEADER: "trace-outside"})

    assert REQUEST_ID_HEADER not in response.headers
    assert response.json() == {"status": "ok"}


def test_http_errors_keep_request_id_and_use_fixed_route(caplog):
    caplog.set_level(logging.INFO, logger="database.read_model_trace")
    with TestClient(_app()) as client:
        not_found = client.get("/api/strategy-cards/private-card-id", headers={REQUEST_ID_HEADER: "trace-404"})
        internal = client.get("/api/options/crash", headers={REQUEST_ID_HEADER: "trace-500"})

    assert not_found.status_code == 404
    assert not_found.headers[REQUEST_ID_HEADER] == "trace-404"
    assert internal.status_code == 500
    assert internal.headers[REQUEST_ID_HEADER] == "trace-500"
    assert internal.json() == {"detail": "Internal Server Error"}
    records = [record for record in caplog.records if record.name == "database.read_model_trace"]
    assert any(
        record.read_model_request_id == "trace-404"
        and record.read_model_route == "/api/strategy-cards/{resource}"
        and record.read_model_phase == "http.request"
        and getattr(record, "read_model_outcome", None) == "http_error"
        and record.read_model_status_code == 404
        for record in records
    )
    assert any(
        record.read_model_request_id == "trace-500"
        and record.read_model_route == "/api/options/{resource}"
        and record.read_model_phase == "http.request"
        and getattr(record, "read_model_outcome", None) == "http_error"
        and record.read_model_status_code == 500
        for record in records
    )
    internal_end = next(
        record
        for record in records
        if record.read_model_request_id == "trace-500"
        and record.read_model_phase == "http.request"
        and record.read_model_event == "end"
    )
    assert internal_end.read_model_exception["type"] == "RuntimeError"
    assert internal_end.read_model_exception["frames"]
    assert {"file", "line", "function"} <= set(internal_end.read_model_exception["frames"][-1])
    assert "sensitive SQL body" not in caplog.text


def test_exception_trace_does_not_log_message_sql_or_local_path(caplog):
    caplog.set_level(logging.INFO, logger="database.read_model_trace")
    secret = "SELECT account_secret FROM private_table"

    with bind_read_model_trace(request_id="trace-error-test", route="/api/options/decision"):
        with pytest.raises(RuntimeError, match="private_table"):
            with trace_phase("test.failure"):
                raise RuntimeError(secret)

    records = [record for record in caplog.records if record.name == "database.read_model_trace"]
    end = next(record for record in records if record.read_model_phase == "test.failure" and record.read_model_event == "end")
    assert end.read_model_outcome == "error"
    assert end.read_model_exception["type"] == "RuntimeError"
    assert "private_table" not in caplog.text
    assert "account_secret" not in caplog.text
    assert "/home/" not in caplog.text


def test_configured_trace_handler_emits_safe_json(monkeypatch):
    # Application lifespan may already have configured the process logger.
    logger = logging.getLogger("database.read_model_trace")
    monkeypatch.setattr(logger, "handlers", [])
    stream = io.StringIO()
    handler = configure_read_model_trace_logging(stream=stream)
    try:
        with bind_read_model_trace(request_id="trace-json-test", route="/api/options/decision"):
            with trace_phase("test.json") as span:
                span.metric("result_count", 2)
            with pytest.raises(RuntimeError, match="private_table"):
                with trace_phase("test.json.failure"):
                    raise RuntimeError("SELECT private_table secret")
        payloads = [json.loads(line) for line in stream.getvalue().strip().splitlines()]
    finally:
        logger.removeHandler(handler)
        handler.close()

    payload = next(item for item in payloads if item.get("phase") == "test.json" and item.get("event") == "end")
    assert payload["record_type"] == "read_model_trace"
    assert payload["request_id"] == "trace-json-test"
    assert payload["route"] == "/api/options/decision"
    assert payload["result_count"] == 2
    failure = next(item for item in payloads if item.get("phase") == "test.json.failure" and item.get("event") == "end")
    assert failure["exception"]["type"] == "RuntimeError"
    assert failure["exception"]["frames"]
    assert "private_table" not in stream.getvalue()
