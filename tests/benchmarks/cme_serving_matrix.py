#!/usr/bin/env python3
"""Opt-in, real-loopback HTTP CME read matrix; synthetic sources, never production.

Default is a preview. ``--execute`` prepares real parser/ETL/worker datasets and
measures independent batches. Artifacts/schemas are retained on failure. A cold
wave disposes only this server's connection pool and known Python caches; it does
not evict PostgreSQL shared buffers or OS/disk caches. Baseline and candidate use
the same generated DB facts/artifacts, but default date discovery has different
ranges and is always reported separately.
"""

from __future__ import annotations

import argparse
import asyncio
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
MATRIX = ("dates", "snapshot_default", "snapshot_explicit", "decision_default", "decision_explicit")
STATE = ContextVar("cme_matrix_request", default=None)
MIN_FREE = 1024**3


def safe_url(value):
    from sqlalchemy.engine import make_url

    url = make_url(value)
    directory = Path(str(url.query.get("host", "")))
    if (
        url.drivername != "postgresql+psycopg2"
        or url.host
        or url.password
        or url.database != "cme_persistence_probe"
        or not re.fullmatch(r"/tmp/cme-persistence-probe-[A-Za-z0-9_-]+/socket", str(directory))
        or directory.resolve() != directory
        or not directory.is_dir()
        or set(url.query) != {"host", "port"}
        or not str(url.query["port"]).isdigit()
    ):
        raise ValueError("requires dedicated cme_persistence_probe Unix socket; no TCP/password/options")
    return url


def safe_output(value):
    original = Path(value)
    if original.is_symlink():
        raise ValueError("symlink outputs are forbidden")
    path = original.resolve()
    if not re.fullmatch(r"/tmp/cme-serving-matrix-[A-Za-z0-9_-]+", str(path)) or path.is_symlink():
        raise ValueError("output must be a dedicated /tmp/cme-serving-matrix-* directory")
    return path


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".new")
    with temporary.open("x") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, default=str)
    temporary.replace(path)


def rank(values, percentile):
    if not values:
        return None
    return sorted(values)[max(0, math.ceil(len(values) * percentile) - 1)]


def statistics(records, elapsed):
    waits = [r["latency_ms"] for r in records]
    complete = [r["latency_ms"] for r in records if not r["censored"] and r["status"] is not None]
    successful = [r["latency_ms"] for r in records if r["status"] == 200 and not r["censored"]]
    censored = [r for r in records if r["censored"]]
    unresolved = [r for r in records if r["censored"] or r["status"] is None]

    # Censored durations are lower bounds. Only claim a completion quantile if
    # its rank is already resolved before the earliest censor bound.
    def identifiable(q):
        if not records:
            return None
        kth = math.ceil(len(records) * q)
        ordered = sorted(complete)
        if len(ordered) < kth:
            return None
        candidate = ordered[kth - 1]
        return candidate if all(r["latency_ms"] >= candidate for r in unresolved) else None

    return dict(
        requests=len(records),
        completed=len(complete),
        successful=len(successful),
        censored=len(censored),
        unresolved=len(unresolved),
        transport_errors=sum(r["status"] is None and not r["censored"] for r in records),
        completion_p95_lower_bound_ms=rank(waits, 0.95),
        timeout_rate=len(censored) / len(records) if records else None,
        unexpected_error_rate=sum(r["status"] != 200 and not r["censored"] for r in records) / len(records)
        if records
        else None,
        throughput_completed_per_second=len(complete) / elapsed if elapsed else None,
        completion_p50_ms=identifiable(0.50),
        completion_p95_ms=identifiable(0.95),
        completion_max_ms=max(complete) if complete and not unresolved else None,
        completion_max_lower_bound_ms=max(waits) if waits else None,
        response_or_termination_p50_ms=rank(waits, 0.50),
        response_or_termination_p95_ms=rank(waits, 0.95),
        successful_only_p50_ms=rank(successful, 0.50),
        successful_only_p95_ms=rank(successful, 0.95),
        status_counts={
            str(k): sum(r["status"] == k for r in records) for k in sorted({r["status"] for r in records}, key=str)
        },
        business_status_counts={
            str(k): sum(r.get("business_status") == k for r in records)
            for k in sorted({r.get("business_status") for r in records}, key=str)
        },
    )


def scenarios(sizes=(30, 90, 365)):
    return [
        dict(
            id=f"{days}d-{endpoint}-{cache}-c{concurrency}",
            days=days,
            endpoint=endpoint,
            cache=cache,
            concurrency=concurrency,
        )
        for days in sizes
        for endpoint in MATRIX
        for cache in ("pool_cold", "hot")
        for concurrency in (1, 8)
    ]


def source_dates(count, end):
    from apps.features.research.sessions import build_session_quality

    result = []
    day = end
    while len(result) < count:
        quality = build_session_quality({"trade_date": day.isoformat()})
        if day.weekday() < 5 and quality["calendar_known"] and quality["session_class"] != "HOLIDAY":
            result.append(day)
        day -= timedelta(days=1)
    return sorted(result)


def snapshot_common(value):
    source = value.get("data_source") or {}
    gex = (value.get("gex") or {}).get("netgex_aggregate") or {}
    return dict(
        trade_date=value.get("trade_date"),
        product=source.get("product"),
        phase=source.get("status"),
        expiries=source.get("expiries"),
        net_gex_values=gex.get("net_gex_values"),
        price_grid=gex.get("price_grid"),
        gamma_zero=gex.get("gamma_zero"),
        walls=[
            {
                k: r.get(k)
                for k in (
                    "expiry",
                    "strike",
                    "side",
                    "dominant_side",
                    "oi",
                    "oi_change",
                    "gex",
                    "net_gex",
                    "wall_score",
                )
            }
            for r in value.get("wall_scores", [])
        ],
    )


def response_identity(endpoint, payload):
    if not isinstance(payload, dict):
        return {}, None
    if endpoint == "dates":
        dates = payload.get("dates", [])
        return {"dates_count": len(dates), "dates": dates}, {"dates": dates}
    meta = payload.get("meta") or {}
    identity = {k: payload.get(k) for k in ("trade_date", "snapshot_id", "run_id") if payload.get(k) is not None}
    identity.update(
        {
            k: meta.get(k)
            for k in ("result_id", "structure_result_id", "input_snapshot_ids", "current_trade_date", "lookback_days")
            if meta.get(k) is not None
        }
    )
    if endpoint.startswith("snapshot"):
        common = snapshot_common(payload)
    else:
        common = {
            "trade_date": meta.get("current_trade_date"),
            "lookback_days": meta.get("lookback_days"),
            "oi_summary": payload.get("oi_summary"),
            "gamma_summary": payload.get("gamma_summary"),
        }
    return identity, common


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def code_identity(root):
    return dict(
        source_files={
            str(path): sha256((root / path).read_bytes()).hexdigest()
            for path in (
                Path("apps/api/services/options_service.py"),
                Path("apps/api/routes/options_routes.py"),
                Path("apps/worker/pipelines/cme_persistence.py"),
                Path("apps/analysis/options/ui_projection.py"),
                Path("database/queries/cme_readmodel.py"),
                Path("database/queries/cme_document_identity.py"),
                Path("tests/benchmarks/cme_persistence_probe.py"),
            )
            if (root / path).is_file()
        },
        head=subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip(),
        dirty_diff_sha256=sha256(
            subprocess.check_output(["git", "-C", str(root), "diff", "HEAD", "--", "apps", "database"])
        ).hexdigest(),
    )


def script_hash():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def verify_frozen_code(config):
    if code_identity(Path(config["code_root"])) != config["expected_code"]:
        raise RuntimeError("implementation code changed during measurement")
    if script_hash() != config["matrix_script_sha256"]:
        raise RuntimeError("matrix script changed during measurement")


async def drain_requests(active_count, checked_out, timeout):
    """Wait through app/dependency finalizers before replacing the pool."""
    started = time.perf_counter()
    initial = dict(active_handlers=active_count(), checked_out=checked_out())
    while active_count() or checked_out():
        if time.perf_counter() - started >= timeout:
            raise TimeoutError("matrix request cleanup did not quiesce")
        await asyncio.sleep(0.002)
    return dict(initial=initial, active_handlers=0, checked_out=0, waited_ms=(time.perf_counter() - started) * 1000)


def resume_manifest(path, first_days, end, contracts):
    path = Path(path)
    safe_output(path.parent.parent)
    if path.is_symlink() or path.name != "dataset.json" or path.parent.name != f"{first_days}d":
        raise ValueError("resume requires the first horizon's complete owned dataset manifest")
    value = json.loads(path.read_text())
    if (
        value["status"] != "complete"
        or value["days"] != first_days
        or value["contracts_per_day"] != contracts
        or value["source_dates"] != [d.isoformat() for d in source_dates(first_days, end)]
        or not re.fullmatch(r"cme_matrix_[0-9a-f]{32}", value["schema"])
        or Path(value["dataset_root"]).name != "dataset"
        or Path(value["storage_root"]) != Path(value["dataset_root"]) / "storage"
        or Path(value["dataset_root"]).resolve() != Path(value["dataset_root"])
    ):
        raise ValueError("resume dataset identity/scope mismatch")
    safe_output(Path(value["dataset_root"]).parent)
    return value


def dataset_sizes(engine, schema):
    from sqlalchemy import text

    with engine.connect() as db:
        return dict(
            db.execute(
                text("""SELECT count(*) AS relations,
            coalesce(sum(pg_total_relation_size(c.oid)),0)::bigint AS total_bytes
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=:s AND c.relkind='r' """),
                {"s": schema},
            )
            .mappings()
            .one()
        )


def prepare_dataset(url, directory, days, end, contracts, minimum_free, previous=None):
    from alembic import command
    from sqlalchemy import create_engine, select, func, text
    from sqlalchemy.orm import Session
    from database.migrations.runtime import build_alembic_config
    from database.models.cme_results import CmeResultVersion
    from database.models.cme_serving import CmeServingDocument
    from database.models.cme_publication import CmePublicationEvent
    from database.models.warehouse_sources import CmeOptionFact
    from apps.worker.pipelines.cme import run_cme_step
    from tests.benchmarks.cme_persistence_probe import ingest

    dates = source_dates(days, end)
    directory.mkdir(exist_ok=False)
    previous = json.loads(json.dumps(previous)) if previous is not None else None
    schema = previous["schema"] if previous else "cme_matrix_" + uuid4().hex
    if previous and (
        previous["contracts_per_day"] != contracts
        or not set(previous["source_dates"]).issubset({d.isoformat() for d in dates})
    ):
        raise ValueError("incremental dataset must retain all prior source dates and contract shape")
    data_root = Path(previous["dataset_root"]) if previous else directory.parent / "dataset"
    data_root.mkdir(exist_ok=True)
    target = url.update_query_dict({"options": f"-csearch_path={schema} -capplication_name={schema}"})
    manifest = dict(
        schema=schema,
        days=days,
        contracts_per_day=contracts,
        expiries=["DEC26", "JAN27"],
        source_dates=[d.isoformat() for d in dates],
        completed=previous["completed"] if previous else [],
        status="preparing",
        code=code_identity(ROOT),
        source_kind="synthetic PDF extraction; real parser/ODS/ETL/worker, 20 variants/publication/export per date",
        calendar="project build_session_quality known non-holiday weekdays; not external official exchange calendar verification",
        storage_root=str(data_root / "storage"),
        dataset_root=str(data_root),
        growth_policy="append actual older source dates; keep all existing immutable bodies/results; never remeasure earlier stages after append",
        prior_stage_hash=previous["dataset_hash"] if previous else None,
    )
    write_json(directory / "dataset.json", manifest)
    admin = create_engine(url)
    engine = create_engine(target)
    try:
        if previous is None:
            with admin.begin() as db:
                db.execute(text(f'CREATE SCHEMA "{schema}"'))
            command.upgrade(build_alembic_config(target.render_as_string(hide_password=False)), "head")
        manifest["empty_relations"] = previous["empty_relations"] if previous else dataset_sizes(engine, schema)
        if previous:
            with engine.connect() as check:
                for table, key in (
                    ("dwh_fact_cme_option", "facts"),
                    ("cme_result_version", "result_versions"),
                    ("cme_serving_document", "serving_documents"),
                    ("cme_publication_event", "publication_events"),
                ):
                    if check.scalar(text("SELECT count(*) FROM " + table)) != previous[key]:
                        raise RuntimeError("resume dataset changed after its frozen manifest")
        storage = data_root / "storage"
        storage.mkdir(exist_ok=previous is not None)
        existing_dates = {row["trade_date"] for row in manifest["completed"]}
        started = time.perf_counter()
        for day in dates:
            if day.isoformat() in existing_dates:
                continue
            if code_identity(ROOT)["source_files"] != manifest["code"]["source_files"]:
                raise RuntimeError("producer source changed during dataset generation; retained partial dataset")
            if shutil.disk_usage(directory).free < minimum_free:
                raise RuntimeError("minimum free-space reserve reached; retained partial schema/artifacts")
            with Session(engine, expire_on_commit=False) as db:
                state, _ = ingest(db, storage, contracts, day, manifest["expiries"])
                result = run_cme_step(
                    "option_wall", state, db=db, storage_root=storage, run_id="matrix-" + day.isoformat()
                )
                published = result.get("persistence", {})
                if (
                    published.get("publication_status") != "published"
                    or len(published.get("decision_result_ids", [])) != 20
                ):
                    raise RuntimeError("synthetic producer did not publish a complete twenty-variant bundle")
                manifest["completed"].append(
                    {
                        "trade_date": day.isoformat(),
                        "structure_result_id": published["result_id"],
                        "decision_result_ids": published["decision_result_ids"],
                    }
                )
                db.commit()
            manifest["generation_seconds"] = time.perf_counter() - started
            write_json(directory / "dataset.json", manifest)
        manifest["generation_seconds"] = time.perf_counter() - started
        manifest["new_dates_generated"] = len(manifest["completed"]) - len(existing_dates)
        with engine.connect() as db:
            manifest["facts"] = db.scalar(select(func.count()).select_from(CmeOptionFact))
            manifest["result_versions"] = db.scalar(select(func.count()).select_from(CmeResultVersion))
            manifest["serving_documents"] = db.scalar(select(func.count()).select_from(CmeServingDocument))
            manifest["publication_events"] = db.scalar(select(func.count()).select_from(CmePublicationEvent))
            manifest["schema_revision"] = db.scalar(text("SELECT version_num FROM alembic_version"))
            manifest["algorithms"] = list(db.scalars(select(CmeResultVersion.algorithm_version).distinct()))
            manifest["templates"] = list(db.scalars(select(CmeServingDocument.template_version).distinct()))
            manifest["document_utf8_bytes"] = int(
                db.scalar(text("SELECT coalesce(sum(octet_length(body_text)),0) FROM cme_serving_document"))
            )
            manifest["indexes"] = [
                dict(r)
                for r in db.execute(
                    text(
                        "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname=:s ORDER BY tablename,indexname"
                    ),
                    {"s": schema},
                ).mappings()
            ]
        if (manifest["facts"], manifest["result_versions"], manifest["serving_documents"]) != (
            days * contracts,
            days * 21,
            days * 24,
        ):
            raise RuntimeError("actual generated cardinalities differ from dataset contract")
        manifest["relations"] = dataset_sizes(engine, schema)
        manifest["artifact_bytes"] = sum(p.stat().st_size for p in storage.rglob("*") if p.is_file())
        manifest["dataset_hash"] = sha256(
            json.dumps(
                {
                    "dates": manifest["source_dates"],
                    "contracts": contracts,
                    "expiries": manifest["expiries"],
                    "results": manifest["completed"],
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()
        manifest["status"] = "complete"
    except Exception as exc:
        manifest.update(status="incomplete", error_type=type(exc).__name__)
        raise
    finally:
        write_json(directory / "dataset.json", manifest)
        engine.dispose()
        admin.dispose()
    return manifest, target


class RequestMetrics:
    def __init__(self, engine, storage):
        self.engine, self.storage = engine, str(storage)
        from sqlalchemy import event

        def before(conn, cursor, statement, params, ctx, many):
            state = STATE.get()
            if state is not None:
                ctx.matrix_started = time.perf_counter()
                ctx.matrix_state = state
                state["sql_count"] += 1
                state["pool_checked_out_peak"] = max(state.get("pool_checked_out_peak", 0), engine.pool.checkedout())
                verb = statement.lstrip().split(None, 1)[0].upper()
                state["sql_operations"][verb] = state["sql_operations"].get(verb, 0) + 1

        def after(conn, cursor, statement, params, ctx, many):
            if hasattr(ctx, "matrix_started"):
                ctx.matrix_state["sql_ms"] += (time.perf_counter() - ctx.matrix_started) * 1000

        event.listen(engine, "before_cursor_execute", before)
        event.listen(engine, "after_cursor_execute", after)
        self.instrument_pool()
        sys.addaudithook(self.audit)

    def instrument_pool(self):
        engine = self.engine
        original = engine.pool._do_get

        def acquire():
            start = time.perf_counter()
            try:
                return original()
            finally:
                state = STATE.get()
                if state is not None:
                    state["pool_acquire_ms"] += (time.perf_counter() - start) * 1000

        engine.pool._do_get = acquire

    def audit(self, name, args):
        state = STATE.get()
        if state is None or name not in {"open", "os.listdir", "os.scandir"}:
            return
        path = args[0] if args else None
        if not isinstance(path, (str, bytes, os.PathLike)):
            return
        if not os.fsdecode(path).startswith(self.storage + os.sep):
            return
        key = "file_opens" if name == "open" else "directory_traversals"
        state[key] += 1


def validate_server_config(config_path, config):
    from sqlalchemy.engine import make_url

    path = Path(config_path)
    output = safe_output(path.parent)
    if path.is_symlink() or not path.name.endswith(".config.json"):
        raise ValueError("server configuration must be an owned matrix config")
    target = make_url(config["target_url"])
    options = str(target.query.get("options", ""))
    match = re.fullmatch(r"-csearch_path=(cme_matrix_[0-9a-f]{32}) -capplication_name=\1", options)
    if match is None:
        raise ValueError("server requires one dedicated matrix search_path/application_name")
    safe_url(target.difference_update_query(["options"]))
    storage = Path(config["dataset_root"])
    if storage.resolve() != storage or storage.name != "dataset":
        raise ValueError("dataset must remain inside an owned matrix output")
    safe_output(storage.parent)  # May reuse a previous run's immutable dataset.
    records = Path(config["server_records"])
    if records.parent.resolve() != output or records.is_symlink() or not records.name.endswith(".server.jsonl"):
        raise ValueError("telemetry must remain inside this matrix output")
    if not 1 <= config["port"] <= 65535 or config["port"] in {8080, 5174} or not 0 < config["timeout"] <= 120:
        raise ValueError("dedicated HTTP port and bounded timeout required")
    code = Path(config["code_root"]).resolve()
    if code != ROOT and code_identity(code)["head"] != "ac04e1945a2645e967fca0b451778866c854ef4f":
        raise ValueError("server code must be this candidate or the exact detached baseline")
    return config


def serve(config_path):
    config = validate_server_config(config_path, json.loads(Path(config_path).read_text()))
    verify_frozen_code(config)
    code = Path(config["code_root"]).resolve()
    sys.path.insert(0, str(code))
    os.chdir(code)
    os.environ["FINANCE_AGENT_DISABLE_BACKGROUND_JOBS"] = "1"
    os.environ["DATABASE_URL"] = config["target_url"]
    os.environ["no_proxy"] = "127.0.0.1,localhost,::1"
    import uvicorn
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker
    from apps.api.main import app
    from apps.api.services import _storage, options_service
    from database.models import engine as model_engine
    from database.models.engine import get_db
    from database.read_model_trace import logger as trace_logger

    engine = create_engine(config["target_url"], pool_size=16, max_overflow=0, pool_timeout=config["timeout"])
    factory = sessionmaker(bind=engine, autoflush=False)
    model_engine.SessionLocal = factory
    _storage._try_db_session = lambda: factory()
    options_service._try_db_session = lambda: factory()
    for module in (_storage, options_service):
        module._PROJECT_ROOT = Path(config["dataset_root"])

    def dependency():
        with Session(engine, autoflush=False) as session:
            yield session

    app.dependency_overrides[get_db] = dependency
    metrics = RequestMetrics(engine, Path(config["dataset_root"]) / "storage")
    original_loads = json.loads

    def counted_loads(*args, **kwargs):
        state = STATE.get()
        if state is not None:
            state["json_decodes"] += 1
        return original_loads(*args, **kwargs)

    json.loads = counted_loads
    log_lock = threading.Lock()
    sink = open(config["server_records"], "a", buffering=1)

    class Phases(logging.Handler):
        def emit(self, record):
            state = STATE.get()
            if state is not None and getattr(record, "read_model_event", None) == "end":
                state["phases"].append(
                    {
                        "phase": getattr(record, "read_model_phase", None),
                        "duration_ms": getattr(record, "read_model_duration_ms", None),
                    }
                )

    trace_logger.handlers = [Phases()]

    class Instrumented:
        active_handlers = 0

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                return await app(scope, receive, send)
            path = scope["path"]
            if path.startswith("/__matrix/"):
                if path == "/__matrix/ready":
                    value = {"ready": True}
                elif path == "/__matrix/reset" and scope["method"] == "POST":
                    try:
                        quiescence = await drain_requests(
                            lambda: self.active_handlers, engine.pool.checkedout, config["timeout"]
                        )
                    except TimeoutError:
                        body = b'{"error":"request_cleanup_timeout"}'
                        await send(
                            {
                                "type": "http.response.start",
                                "status": 503,
                                "headers": [(b"content-type", b"application/json")],
                            }
                        )
                        return await send({"type": "http.response.body", "body": body})
                    engine.dispose()
                    metrics.instrument_pool()
                    cleared = []
                    for module in (options_service, _storage):
                        for name, item in vars(module).items():
                            clear = getattr(item, "cache_clear", None)
                            if callable(clear):
                                clear()
                                cleared.append(module.__name__ + "." + name)
                    value = {
                        "pool_disposed": True,
                        "quiescence": quiescence,
                        "python_cache_clear": cleared,
                        "postgres_os_cache": "uncontrolled",
                    }
                else:
                    value = {"error": "unknown_control"}
                body = json.dumps(value).encode()
                await send(
                    {"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]}
                )
                return await send({"type": "http.response.body", "body": body})
            headers = dict(scope.get("headers", []))
            identifier = headers.get(b"x-matrix-request-id", b"unknown").decode()
            state = dict(
                request_id=identifier,
                sql_count=0,
                sql_ms=0.0,
                pool_acquire_ms=0.0,
                file_opens=0,
                json_decodes=0,
                directory_traversals=0,
                sql_operations={},
                phases=[],
                path=path,
                status=None,
            )
            token = STATE.set(state)
            self.active_handlers += 1
            start = time.perf_counter()

            async def measured(message):
                if message["type"] == "http.response.start":
                    state["status"] = message["status"]
                    state["server_until_headers_ms"] = (time.perf_counter() - start) * 1000
                await send(message)

            try:
                await app(scope, receive, measured)
            except Exception as exc:
                state["exception_type"] = type(exc).__name__
                raise
            finally:
                state["server_total_ms"] = (time.perf_counter() - start) * 1000
                STATE.reset(token)
                with log_lock:
                    sink.write(json.dumps(state) + "\n")
                self.active_handlers -= 1

    uvicorn.run(Instrumented(), host="127.0.0.1", port=config["port"], access_log=False, log_level="warning")


async def http_batch(client, case, *, count, batch, timeout, explicit_date, warmup=False):
    endpoint = case["endpoint"]
    path = "/api/options/" + ("dates" if endpoint == "dates" else endpoint.split("_")[0])
    if endpoint.endswith("_explicit"):
        path += "?date=" + explicit_date
    rows = []
    start = time.perf_counter()
    for offset in range(0, count, case["concurrency"]):
        control_start = time.perf_counter()
        reset_info = None
        if case["cache"] == "pool_cold":
            reset = await client.post("/__matrix/reset")
            reset.raise_for_status()
            reset_info = reset.json()
        control_ms = (time.perf_counter() - control_start) * 1000 if reset_info is not None else 0.0
        gate = asyncio.Event()

        async def request(index):
            identifier = f"{case['id']}-b{batch}-{'warm' if warmup else 'request'}-{index}-{uuid4().hex[:8]}"
            await gate.wait()
            began = datetime.now(UTC).isoformat()
            timer = time.perf_counter()
            record = dict(
                request_id=identifier,
                batch=batch,
                index=index,
                started_at=began,
                timeout_seconds=timeout,
                status=None,
                censored=False,
                version={},
                business_status=None,
            )
            try:
                response = await client.get(path, headers={"x-matrix-request-id": identifier})
                record.update(
                    status=response.status_code,
                    response_bytes=len(response.content),
                    latency_ms=(time.perf_counter() - timer) * 1000,
                    ended_at=datetime.now(UTC).isoformat(),
                )
                decode_started = time.perf_counter()
                payload = response.json()
                identity, common = response_identity(endpoint, payload)
                record.update(
                    version=identity,
                    business_status=payload.get("status") if isinstance(payload, dict) else None,
                    reason=(payload.get("detail") or {}).get("reason")
                    if isinstance(payload, dict) and isinstance(payload.get("detail"), dict)
                    else None,
                    common=common,
                    common_hash=sha256(json.dumps(common, sort_keys=True).encode()).hexdigest(),
                    client_decode_identity_ms=(time.perf_counter() - decode_started) * 1000,
                )
            except Exception as exc:
                import httpx

                record.update(error_type=type(exc).__name__, censored=isinstance(exc, httpx.TimeoutException))
            record.setdefault("latency_ms", (time.perf_counter() - timer) * 1000)
            record.setdefault("ended_at", datetime.now(UTC).isoformat())
            return record

        tasks = [asyncio.create_task(request(i)) for i in range(offset, min(offset + case["concurrency"], count))]
        gate.set()
        wave = await asyncio.gather(*tasks)
        wave[0]["cache_control_ms"] = control_ms
        wave[0]["cache_control"] = reset_info
        rows.extend(wave)
    return rows, time.perf_counter() - start


async def measure_http(config, case, count, batches, warmup, timeout, output):
    import httpx

    verify_frozen_code(config)
    report = dict(
        case,
        implementation=config["implementation"],
        dataset_id=config["dataset_id"],
        expected_code=config["expected_code"],
        matrix_script_sha256=config["matrix_script_sha256"],
        requests=[],
        warmups=[],
        batches=[],
    )
    log = output / (config["implementation"] + "-" + case["id"] + ".server.jsonl")
    config = dict(config, port=free_port(), server_records=str(log), timeout=timeout)
    cfg = output / (config["implementation"] + "-" + case["id"] + ".config.json")
    write_json(cfg, config)
    server_log = open(cfg.with_suffix(".log"), "x")
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--serve-config", str(cfg)],
        cwd=config["code_root"],
        env={**os.environ, "no_proxy": "127.0.0.1,localhost,::1"},
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    base = "http://127.0.0.1:" + str(config["port"])
    completed = False
    try:
        async with httpx.AsyncClient(
            base_url=base,
            timeout=timeout,
            trust_env=False,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
        ) as client:
            for _ in range(300):
                if process.poll() is not None:
                    raise RuntimeError("isolated HTTP server exited before readiness")
                try:
                    if (await client.get("/__matrix/ready")).status_code == 200:
                        break
                except httpx.RequestError:
                    pass
                await asyncio.sleep(0.1)
            else:
                raise TimeoutError("isolated HTTP readiness deadline exceeded")
            total = 0.0
            for batch in range(batches):
                n = count // batches + int(batch < count % batches)
                if case["cache"] == "hot":
                    warmed, _ = await http_batch(
                        client,
                        case,
                        count=warmup,
                        batch=batch,
                        timeout=timeout,
                        explicit_date=config["explicit_date"],
                        warmup=True,
                    )
                    report["warmups"].extend(warmed)
                records, elapsed = await http_batch(
                    client, case, count=n, batch=batch, timeout=timeout, explicit_date=config["explicit_date"]
                )
                report["requests"].extend(records)
                controls = sum(r.get("cache_control_ms", 0) for r in records) / 1000
                active_elapsed = max(elapsed - controls, 0.0)
                total += active_elapsed
                report["batches"].append(
                    dict(
                        index=batch,
                        requests=n,
                        wall_elapsed_seconds=elapsed,
                        cache_control_seconds=controls,
                        measured_wave_seconds=active_elapsed,
                        statistics=statistics(records, active_elapsed),
                    )
                )
                write_json(output / (config["implementation"] + "-" + case["id"] + ".json"), report)
            report["statistics"] = statistics(report["requests"], total)
            report["elapsed_seconds"] = total
            # Give timed-out server handlers a bounded opportunity to finish;
            # retain missing telemetry as unresolved work, never assume cancel.
            await asyncio.sleep(min(2.0, timeout))
            completed = len(report["requests"]) == count
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        server_log.close()
        telemetry = {}
        if log.exists():
            for line in log.read_text().splitlines():
                row = json.loads(line)
                telemetry[row["request_id"]] = row
        for row in report["requests"]:
            row["server"] = telemetry.get(row["request_id"])
        report.update(
            completed=completed,
            server_terminated=True,
            unresolved_server_requests=sum(r["server"] is None for r in report["requests"]),
            cache_definition="pool disposed before each wave; known Python cache_clear only; PG/OS/disk uncontrolled"
            if case["cache"] == "pool_cold"
            else f"{warmup} uncounted prewarm requests per independent batch",
            concurrency_definition="each wave released together; final partial wave may have fewer requests",
        )
        try:
            verify_frozen_code(config)
            report["code_unchanged_at_end"] = True
        except RuntimeError:
            report["code_unchanged_at_end"] = False
            report["completed"] = False
        write_json(output / (config["implementation"] + "-" + case["id"] + ".json"), report)
    if not report["code_unchanged_at_end"]:
        raise RuntimeError("measurement code changed; retained case is invalid")
    return report


def compare_pair(candidate, baseline):
    def representative(report):
        good = [r for r in report["requests"] if r["status"] == 200 and r.get("common") is not None]
        return good[0] if good else None

    new, old = representative(candidate), representative(baseline)
    discovery = candidate["endpoint"] == "dates"
    result = dict(
        case=candidate["id"],
        same_generated_dataset=candidate["dataset_id"] == baseline["dataset_id"],
        candidate_statistics=candidate["statistics"],
        baseline_statistics=baseline["statistics"],
        scope="candidate default30UTC vs baseline all-history discovery; not equal range"
        if discovery
        else "same fixed generated inputs; compare only declared common business fields",
        common_fields_equal=new["common"] == old["common"] if new and old else None,
        candidate_version=new["version"] if new else None,
        baseline_version=old["version"] if old else None,
        candidate_common=new["common"] if new else None,
        baseline_common=old["common"] if old else None,
    )
    if discovery and new and old:
        result["common_date_intersection"] = sorted(
            set(new["common"]["dates"]) & set(old["common"]["dates"]), reverse=True
        )
    result["equal_scope_speedup_claim"] = False
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url")
    parser.add_argument("--output", default="/tmp/cme-serving-matrix-" + uuid4().hex[:12])
    parser.add_argument("--sizes", default="30,90,365")
    parser.add_argument("--contracts", type=int, default=12)
    parser.add_argument("--end-date", default=date.today().isoformat())
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--batches", type=int, default=2)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--minimum-free-gib", type=float, default=1.0)
    parser.add_argument("--baseline-root")
    parser.add_argument("--resume-dataset", help="reuse complete first-horizon manifest; preserve prior measurements")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument(
        "--case-filter",
        choices=[f"{e}-{cache}-c{c}" for e in MATRIX for cache in ("pool_cold", "hot") for c in (1, 8)],
        help="exploratory smoke only; unselected required cases remain uncovered",
    )
    parser.add_argument("--serve-config", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve_config:
        return serve(args.serve_config)
    sizes = [int(s) for s in args.sizes.split(",")]
    if not sizes or any(n < 1 or n > 365 for n in sizes) or sorted(set(sizes)) != sizes:
        parser.error("unique sizes 1..365 required")
    if args.requests < 100 or args.batches < 2 or args.batches > args.requests or args.warmup < 10:
        parser.error(">=100 requests, >=2 independent batches, >=10 warmups required")
    if args.contracts < 8 or args.contracts > 1200 or args.contracts % 4:
        parser.error("contracts must be >=8 and divisible by four (two sides/two expiries)")
    if not 0 < args.timeout <= 120 or args.minimum_free_gib < 1:
        parser.error("positive timeout and >=1GiB free reserve required")
    end = date.fromisoformat(args.end_date)
    if end > date.today():
        parser.error("future source dates prohibited")
    if args.url is None:
        parser.error("explicit isolated --url required (also for preview)")
    url = safe_url(args.url)
    output = safe_output(args.output)
    chosen = [c for c in scenarios(sizes) if args.case_filter is None or c["id"].endswith("-" + args.case_filter)]
    preview = dict(
        mode="preview",
        cases=chosen,
        case_count=len(chosen),
        required_matrix_cases_per_implementation=60,
        full_required_dimensions=(sizes == [30, 90, 365] and args.case_filter is None),
        requests_per_case=args.requests,
        batches=args.batches,
        warmup_per_hot_batch=args.warmup,
        contracts_per_day=args.contracts,
        generated_dates=max(sizes),
        expected_results=21 * max(sizes),
        expected_documents=24 * max(sizes),
        dataset_policy="one dedicated schema grows by real backfill; each horizon recorded and measured before append",
        resume_dataset=args.resume_dataset,
        matrix_script_sha256=script_hash(),
        output=str(output),
        free_bytes=shutil.disk_usage(output.parent).free,
        disk_estimate="unmeasured: pilot relation+artifact growth must be extrapolated before 365; hard reserve checked per generated day",
        cold_definition="isolated connection pool/Python cache only; no PG/OS/disk eviction",
        comparison="baseline dates all history vs candidate default30UTC are separately scoped; no equal-range speedup claim",
    )
    if not args.execute:
        print(json.dumps(preview, indent=2))
        return
    output.mkdir(exist_ok=False)
    manifest = dict(
        preview,
        mode="execute",
        status="running",
        code=code_identity(ROOT),
        datasets=[],
        reports=[],
        environment=dict(
            python=sys.version,
            cpu_count=os.cpu_count(),
            platform=sys.platform,
            cpu_model=next(
                (
                    line.partition(":")[2].strip()
                    for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")
                ),
                None,
            ),
            memory_total=next(
                (
                    line.partition(":")[2].strip()
                    for line in Path("/proc/meminfo").read_text().splitlines()
                    if line.startswith("MemTotal:")
                ),
                None,
            ),
            free_bytes=shutil.disk_usage(output).free,
            pool_size=16,
            max_overflow=0,
            uvicorn_workers=1,
        ),
        limitations=[
            "synthetic lightweight sources; not production capacity or accepted SLA",
            "client wall latency includes localhost queue/network/body receive",
            "pool acquisition includes connection creation and pool wait; nested phases overlap",
        ],
    )
    if args.baseline_root:
        baseline_root = Path(args.baseline_root).resolve()
        manifest["baseline_code"] = code_identity(baseline_root)
        if (
            manifest["baseline_code"]["head"] != "ac04e1945a2645e967fca0b451778866c854ef4f"
            or manifest["baseline_code"]["dirty_diff_sha256"] != sha256(b"").hexdigest()
        ):
            raise ValueError("baseline must be exact clean ac04e194 detach checkout")
    write_json(output / "matrix.json", manifest)
    from sqlalchemy import create_engine, text

    admin = None
    try:
        admin = create_engine(url)
        with admin.connect() as db:
            manifest["postgres"] = dict(
                db.execute(
                    text(
                        "SELECT version() AS version,current_setting('max_locks_per_transaction') AS max_locks_per_transaction,current_setting('listen_addresses') AS listen_addresses,current_setting('shared_buffers') AS shared_buffers,current_setting('max_connections') AS max_connections"
                    )
                )
                .mappings()
                .one()
            )
        if manifest["postgres"]["max_locks_per_transaction"] != "64" or manifest["postgres"]["listen_addresses"] != "":
            raise RuntimeError("requires default PG locks64 and no TCP")
    except Exception as exc:
        manifest.update(status="incomplete", error_type=type(exc).__name__)
        write_json(output / "matrix.json", manifest)
        raise
    finally:
        if admin is not None:
            admin.dispose()
    try:
        previous = resume_manifest(args.resume_dataset, sizes[0], end, args.contracts) if args.resume_dataset else None
        for days in sizes:
            dataset, target = prepare_dataset(
                url,
                output / f"{days}d",
                days,
                end,
                args.contracts,
                int(args.minimum_free_gib * MIN_FREE),
                previous=previous,
            )
            previous = dataset
            manifest["datasets"].append(dataset)
            per_day = (
                dataset["relations"]["total_bytes"]
                - dataset["empty_relations"]["total_bytes"]
                + dataset["artifact_bytes"]
            ) / days
            manifest["disk_projection_365"] = dict(
                observed_days=days,
                observed_bytes_per_day=per_day,
                extrapolated_365_bytes=math.ceil(per_day * 365),
                wal_and_growth_safety_factor=2,
                required_with_safety_bytes=math.ceil(per_day * 365 * 2) + int(args.minimum_free_gib * MIN_FREE),
                free_now_bytes=shutil.disk_usage(output).free,
                not_production_capacity=True,
            )
            write_json(output / "matrix.json", manifest)
            if not args.prepare_only:
                implementations = [("candidate", ROOT, manifest["code"])]
                if args.baseline_root:
                    implementations.append(("baseline", baseline_root, manifest["baseline_code"]))
                for implementation, code, expected_code in implementations:
                    config = dict(
                        implementation=implementation,
                        code_root=str(code),
                        target_url=target.render_as_string(hide_password=False),
                        dataset_id=dataset["dataset_hash"],
                        dataset_root=dataset["dataset_root"],
                        explicit_date=dataset["source_dates"][-1],
                        expected_code=expected_code,
                        matrix_script_sha256=manifest["matrix_script_sha256"],
                    )
                    for case in [c for c in chosen if c["days"] == days]:
                        report = asyncio.run(
                            measure_http(config, case, args.requests, args.batches, args.warmup, args.timeout, output)
                        )
                        manifest["reports"].append(
                            {k: report[k] for k in ("id", "implementation", "completed", "statistics", "dataset_id")}
                        )
                        write_json(output / "matrix.json", manifest)
            if not args.prepare_only:
                check_engine = create_engine(target)
                try:
                    with check_engine.connect() as check:
                        observed = {
                            name: int(check.scalar(text("SELECT count(*) FROM " + table)))
                            for name, table in (
                                ("facts", "dwh_fact_cme_option"),
                                ("result_versions", "cme_result_version"),
                                ("serving_documents", "cme_serving_document"),
                                ("publication_events", "cme_publication_event"),
                            )
                        }
                    manifest.setdefault("after_reads", []).append(
                        dict(
                            days=days, counts=observed, unchanged=all(observed[key] == dataset[key] for key in observed)
                        )
                    )
                    if not manifest["after_reads"][-1]["unchanged"]:
                        raise RuntimeError("read workload changed source/result/publication cardinality")
                finally:
                    check_engine.dispose()
            if args.baseline_root and not args.prepare_only:
                comparisons = []
                for case in [c for c in chosen if c["days"] == days]:
                    candidate = json.loads((output / ("candidate-" + case["id"] + ".json")).read_text())
                    baseline_report = json.loads((output / ("baseline-" + case["id"] + ".json")).read_text())
                    comparisons.append(compare_pair(candidate, baseline_report))
                write_json(output / (str(days) + "d-comparison.json"), comparisons)
            # Do not discover disk exhaustion halfway through a larger case.
            next_sizes = [n for n in sizes if n > days]
            if (
                next_sizes
                and per_day * (min(next_sizes) - days) * 2 + int(args.minimum_free_gib * MIN_FREE)
                > shutil.disk_usage(output).free
            ):
                raise RuntimeError(
                    "pilot extrapolation exceeds remaining disk with WAL/growth reserve; larger cases not run"
                )
        manifest["status"] = (
            "prepared_only"
            if args.prepare_only
            else ("completed" if all(r["completed"] for r in manifest["reports"]) else "incomplete_cases")
        )
    except Exception as exc:
        manifest.update(status="incomplete", error_type=type(exc).__name__)
        raise
    finally:
        write_json(output / "matrix.json", manifest)
    print(json.dumps({"status": manifest["status"], "output": str(output), "reports": len(manifest["reports"])}))


if __name__ == "__main__":
    main()
