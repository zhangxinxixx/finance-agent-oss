"""Safety/statistics/real-loopback instrumentation tests; no PG requirement."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time

import httpx
import pytest

from tests.benchmarks import cme_serving_matrix as matrix


def test_matrix_has_sixty_independent_cases_and_exact_endpoint_split():
    cases = matrix.scenarios()
    assert len(cases) == len({c["id"] for c in cases}) == 60
    assert sum(c["endpoint"] == "dates" for c in cases) == 12
    assert sum(c["endpoint"].startswith("snapshot") for c in cases) == 24
    assert sum(c["endpoint"].startswith("decision") for c in cases) == 24
    assert {c["concurrency"] for c in cases} == {1, 8}


def _record(value, *, censored=False, status=200):
    return dict(latency_ms=value, censored=censored, status=status, business_status="partial")


def test_nearest_rank_and_censoring_never_turn_timeout_bound_into_completion():
    assert matrix.rank(range(1, 101), 0.95) == 95
    rows = [_record(n) for n in range(1, 95)] + [_record(100, censored=True, status=None) for _ in range(6)]
    result = matrix.statistics(rows, 10)
    assert result["completion_p95_ms"] is None and result["completion_max_ms"] is None
    assert result["response_or_termination_p95_ms"] == 100
    assert result["completion_p95_lower_bound_ms"] == 100
    assert result["successful_only_p95_ms"] == 90
    assert result["censored"] == 6 and result["throughput_completed_per_second"] == 9.4
    assert result["timeout_rate"] == 0.06


def test_quantile_is_resolved_when_all_censors_are_beyond_that_rank():
    rows = [_record(n) for n in range(1, 96)] + [_record(200, censored=True, status=None) for _ in range(5)]
    result = matrix.statistics(rows, 1)
    assert result["completion_p95_ms"] == 95 and result["completion_max_ms"] is None


def test_transport_failure_is_not_a_completed_http_response():
    result = matrix.statistics([_record(1, status=None), _record(20)], 1)
    assert result["completed"] == 1 and result["transport_errors"] == 1
    assert result["completion_p95_ms"] is None and result["unexpected_error_rate"] == 0.5
    assert result["completion_max_ms"] is None


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg2://user:secret@localhost/prod",
        "postgresql+psycopg2://example@/production?host=/tmp/cme-persistence-probe-abc/socket&port=1234",
        "sqlite://",
        "postgresql+psycopg2://example@/cme_persistence_probe?host=/var/run/postgresql&port=5432",
        "postgresql+psycopg2://example@/cme_persistence_probe?host=/tmp/cme-persistence-probe-abc/socket&port=1234&options=-csearch_path=public",
    ],
)
def test_rejects_non_dedicated_database_targets(url):
    with pytest.raises(ValueError):
        matrix.safe_url(url)


def test_output_is_bounded_and_symlink_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        matrix.safe_output(tmp_path)
    with tempfile.TemporaryDirectory(prefix="cme-serving-matrix-test-") as directory:
        assert matrix.safe_output(directory) == Path(directory)
        link = tmp_path / "alias"
        link.symlink_to(directory, target_is_directory=True)
        with pytest.raises(ValueError):
            matrix.safe_output(link)


def test_preview_does_not_open_database_or_create_output(monkeypatch, capsys):
    with tempfile.TemporaryDirectory(prefix="cme-persistence-probe-test-") as directory:
        socket = Path(directory) / "socket"
        socket.mkdir()
        output = "/tmp/cme-serving-matrix-preview-no-write"
        monkeypatch.setattr(
            "sys.argv",
            [
                "matrix",
                "--url",
                f"postgresql+psycopg2://example@/cme_persistence_probe?host={socket}&port=1234",
                "--output",
                output,
            ],
        )
        import sqlalchemy

        monkeypatch.setattr(sqlalchemy, "create_engine", lambda *a, **kw: pytest.fail("preview cannot open DB"))
        matrix.main()
        result = json.loads(capsys.readouterr().out)
        assert result["case_count"] == 60 and not Path(output).exists()
        assert result["expected_results"] == 365 * 21


@pytest.mark.parametrize(
    "extra",
    [
        ["--requests", "99"],
        ["--batches", "1"],
        ["--warmup", "9"],
        ["--sizes", "30,30"],
        ["--contracts", "6"],
        ["--minimum-free-gib", ".5"],
    ],
)
def test_rejects_incomplete_measurement_or_unsafe_resource_arguments(monkeypatch, extra):
    monkeypatch.setattr("sys.argv", ["matrix", *extra])
    with pytest.raises(SystemExit):
        matrix.main()


def test_source_dates_use_known_project_sessions_not_calendar_day_count():
    from datetime import date

    days = matrix.source_dates(30, date(2026, 10, 25))
    assert len(days) == len(set(days)) == 30 and days[-1] == date(2026, 10, 23)
    assert (days[-1] - days[0]).days > 29 and all(d.weekday() < 5 for d in days)


def test_file_audit_is_request_local_and_does_not_count_other_sources(tmp_path):
    metrics = object.__new__(matrix.RequestMetrics)
    metrics.storage = str(tmp_path)
    state = dict(file_opens=0, directory_traversals=0)
    token = matrix.STATE.set(state)
    try:
        metrics.audit("open", (str(tmp_path / "storage.json"), "r", 0))
        metrics.audit("os.scandir", (str(tmp_path / "outputs"),))
        metrics.audit("open", ("/etc/hosts", "r", 0))
    finally:
        matrix.STATE.reset(token)
    metrics.audit("open", (str(tmp_path / "storage.json"), "r", 0))
    assert state == dict(file_opens=1, directory_traversals=1)


def test_real_loopback_wave_measures_individual_requests_and_disposes_between_waves():
    active = maximum = resets = 0
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal resets
            with lock:
                resets += 1
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def do_GET(self):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.03)
            body = json.dumps(
                {
                    "snapshot_id": "stored-structure",
                    "trade_date": "2026-10-23",
                    "data_source": {"expiries": ["DEC26", "JAN27"]},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            with lock:
                active -= 1

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def run():
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:" + str(server.server_port), trust_env=False, timeout=2
        ) as client:
            return await matrix.http_batch(
                client,
                dict(id="loopback", endpoint="snapshot_explicit", cache="pool_cold", concurrency=8),
                count=16,
                batch=0,
                timeout=2,
                explicit_date="2026-10-23",
            )

    try:
        rows, elapsed = asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert len(rows) == 16 and len({r["request_id"] for r in rows}) == 16
    assert all(
        r["status"] == 200 and r["latency_ms"] > 0 and r["version"]["snapshot_id"] == "stored-structure" for r in rows
    )
    assert maximum > 1 and maximum <= 8 and resets == 2
    assert elapsed > 0 and all("started_at" in r and "ended_at" in r for r in rows)


def test_internal_server_config_cannot_bypass_database_or_output_guards():
    from sqlalchemy.engine import make_url

    with (
        tempfile.TemporaryDirectory(prefix="cme-persistence-probe-test-") as pgdir,
        tempfile.TemporaryDirectory(prefix="cme-serving-matrix-test-") as out,
    ):
        sock = Path(pgdir) / "socket"
        sock.mkdir()
        schema = "cme_matrix_" + "a" * 32
        url = make_url(f"postgresql+psycopg2://example@/cme_persistence_probe?host={sock}&port=1234").update_query_dict(
            {"options": f"-csearch_path={schema} -capplication_name={schema}"}
        )
        config = dict(
            target_url=url.render_as_string(hide_password=False),
            dataset_root=out + "/dataset",
            server_records=out + "/sample.server.jsonl",
            port=19487,
            timeout=10,
            code_root=str(matrix.ROOT),
        )
        path = Path(out) / "sample.config.json"
        assert matrix.validate_server_config(path, config) == config
        for patch in (
            {"target_url": "postgresql://localhost/production"},
            {"dataset_root": "/home/example/workspace/finance-agent/storage"},
            {"server_records": "/tmp/escape.server.jsonl"},
            {"port": 8080},
            {"port": 5174},
            {"timeout": 9999},
        ):
            with pytest.raises(ValueError):
                matrix.validate_server_config(path, {**config, **patch})


def test_scope_comparison_never_claims_equal_range_date_discovery_speedup():
    def common(dates):
        return {"status": 200, "common": {"dates": dates}, "version": {"dates_count": len(dates)}}

    new = dict(id="dates", endpoint="dates", dataset_id="same", requests=[common(["2026-10-23"])], statistics={})
    old = {**new, "requests": [common(["2026-10-23", "2025-10-23"])]}
    compared = matrix.compare_pair(new, old)
    assert compared["same_generated_dataset"] and not compared["common_fields_equal"]
    assert compared["common_date_intersection"] == ["2026-10-23"]
    assert compared["equal_scope_speedup_claim"] is False and "not equal range" in compared["scope"]


def test_cold_reset_waits_for_body_complete_dependency_cleanup_and_checked_out_pool():
    async def run():
        state = dict(active=1, checked_out=1)

        async def dependency_finalizer():
            # Client already has the complete body; cleanup still owns Session.
            await asyncio.sleep(0.015)
            state["active"] = 0
            await asyncio.sleep(0.015)
            state["checked_out"] = 0

        cleanup = asyncio.create_task(dependency_finalizer())
        observed = await matrix.drain_requests(lambda: state["active"], lambda: state["checked_out"], 1)
        await cleanup
        return observed

    result = asyncio.run(run())
    assert result["initial"] == {"active_handlers": 1, "checked_out": 1}
    assert result["active_handlers"] == result["checked_out"] == 0
    assert result["waited_ms"] >= 25


def test_cold_reset_refuses_to_dispose_when_cleanup_does_not_finish():
    async def run():
        with pytest.raises(TimeoutError, match="did not quiesce"):
            await matrix.drain_requests(lambda: 1, lambda: 0, 0.01)
        with pytest.raises(TimeoutError, match="did not quiesce"):
            await matrix.drain_requests(lambda: 0, lambda: 1, 0.01)

    asyncio.run(run())


def test_frozen_measurement_refuses_changed_implementation_or_script(monkeypatch):
    config = dict(code_root=str(matrix.ROOT), expected_code={"head": "fixed"}, matrix_script_sha256="script-fixed")
    monkeypatch.setattr(matrix, "code_identity", lambda root: {"head": "fixed"})
    monkeypatch.setattr(matrix, "script_hash", lambda: "script-fixed")
    matrix.verify_frozen_code(config)
    monkeypatch.setattr(matrix, "script_hash", lambda: "script-changed")
    with pytest.raises(RuntimeError, match="script changed"):
        matrix.verify_frozen_code(config)
    monkeypatch.setattr(matrix, "script_hash", lambda: "script-fixed")
    monkeypatch.setattr(matrix, "code_identity", lambda root: {"head": "changed"})
    with pytest.raises(RuntimeError, match="implementation code changed"):
        matrix.verify_frozen_code(config)


def test_resume_accepts_only_exact_complete_owned_horizon(tmp_path):
    from datetime import date

    with tempfile.TemporaryDirectory(prefix="cme-serving-matrix-resume-") as folder:
        owner = Path(folder)
        (owner / "dataset/storage").mkdir(parents=True)
        stage = owner / "30d"
        stage.mkdir()
        manifest = dict(
            status="complete",
            days=30,
            contracts_per_day=12,
            source_dates=[d.isoformat() for d in matrix.source_dates(30, date(2026, 10, 25))],
            schema="cme_matrix_" + "b" * 32,
            dataset_root=str(owner / "dataset"),
            storage_root=str(owner / "dataset/storage"),
        )
        path = stage / "dataset.json"
        path.write_text(json.dumps(manifest))
        assert matrix.resume_manifest(path, 30, date(2026, 10, 25), 12) == manifest
        for key, value in [
            ("status", "preparing"),
            ("contracts_per_day", 16),
            ("schema", "public"),
            ("dataset_root", str(tmp_path)),
        ]:
            path.write_text(json.dumps({**manifest, key: value}))
            with pytest.raises(ValueError, match="mismatch"):
                matrix.resume_manifest(path, 30, date(2026, 10, 25), 12)


def test_resume_manifest_retains_dataset_in_an_earlier_owned_output():
    from datetime import date

    with (
        tempfile.TemporaryDirectory(prefix="cme-serving-matrix-source-") as source,
        tempfile.TemporaryDirectory(prefix="cme-serving-matrix-resume-") as destination,
    ):
        data = Path(source) / "dataset"
        (data / "storage").mkdir(parents=True)
        stage = Path(destination) / "90d"
        stage.mkdir()
        value = dict(
            status="complete",
            days=90,
            contracts_per_day=12,
            source_dates=[d.isoformat() for d in matrix.source_dates(90, date(2026, 10, 25))],
            schema="cme_matrix_" + "c" * 32,
            dataset_root=str(data),
            storage_root=str(data / "storage"),
        )
        path = stage / "dataset.json"
        path.write_text(json.dumps(value))
        assert matrix.resume_manifest(path, 90, date(2026, 10, 25), 12)["dataset_root"] == str(data)


def test_two_horizon_orchestration_keeps_baseline_root_separate_from_report(monkeypatch):
    import hashlib
    import sqlalchemy
    from sqlalchemy.engine import make_url

    class Result:
        def mappings(self):
            return self

        def one(self):
            return dict(max_locks_per_transaction="64", listen_addresses="")

    class Database:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, *args):
            return Result()

        def scalar(self, *args):
            return 0

    class Engine:
        def connect(self):
            return Database()

        def dispose(self):
            pass

    baseline_root = "/tmp/matrix-baseline-fixed"
    recorded = []
    monkeypatch.setattr(sqlalchemy, "create_engine", lambda *args: Engine())
    monkeypatch.setattr(
        matrix,
        "code_identity",
        lambda root: dict(
            head="ac04e1945a2645e967fca0b451778866c854ef4f" if str(root) == baseline_root else "candidate",
            dirty_diff_sha256=hashlib.sha256(b"").hexdigest(),
        ),
    )

    def prepare(url, directory, days, *args, **kwargs):
        directory.mkdir()
        return dict(
            dataset_hash=f"dataset-{days}",
            dataset_root=str(directory.parent / "dataset"),
            source_dates=["2026-10-23"],
            relations={"total_bytes": 0},
            empty_relations={"total_bytes": 0},
            artifact_bytes=0,
            facts=0,
            result_versions=0,
            serving_documents=0,
            publication_events=0,
        ), url

    monkeypatch.setattr(matrix, "prepare_dataset", prepare)

    async def measure(config, case, count, batches, warmup, timeout, output):
        if config["implementation"] == "baseline":
            assert config["code_root"] == baseline_root
        recorded.append((case["days"], config["implementation"]))
        report = {
            **case,
            "implementation": config["implementation"],
            "dataset_id": config["dataset_id"],
            "completed": True,
            "statistics": {},
            "requests": [{"status": 200, "version": {}, "common": {"frozen": 1}}],
        }
        matrix.write_json(output / (config["implementation"] + "-" + case["id"] + ".json"), report)
        return report

    monkeypatch.setattr(matrix, "measure_http", measure)
    with (
        tempfile.TemporaryDirectory(prefix="cme-serving-matrix-orchestration-") as out,
        tempfile.TemporaryDirectory(prefix="cme-persistence-probe-test-") as pg,
    ):
        Path(out).rmdir()  # Own empty test directory; CLI creates it exclusively.
        socket = Path(pg) / "socket"
        socket.mkdir()
        url = make_url(f"postgresql+psycopg2://example@/cme_persistence_probe?host={socket}&port=1234")
        monkeypatch.setattr(
            "sys.argv",
            [
                "matrix",
                "--url",
                str(url),
                "--output",
                out,
                "--sizes",
                "1,2",
                "--case-filter",
                "snapshot_default-hot-c1",
                "--baseline-root",
                baseline_root,
                "--execute",
            ],
        )
        matrix.main()
        assert json.loads((Path(out) / "matrix.json").read_text())["status"] == "completed"
        assert recorded == [(1, "candidate"), (1, "baseline"), (2, "candidate"), (2, "baseline")]
