"""Runtime migrations must preserve the API's already-configured trace logger."""

from pathlib import Path
import subprocess
import sys


def test_runtime_migration_preserves_existing_read_model_trace(tmp_path):
    # fileConfig changes process-wide logging: exercise the real startup order
    # in a child process so pytest's capture handlers remain isolated.
    probe = """
import io
import json
import sys
from alembic import command
from database.migrations.runtime import build_alembic_config
from database.read_model_trace import (
    bind_read_model_trace, configure_read_model_trace_logging, trace_phase,
)

stream = io.StringIO()
configure_read_model_trace_logging(stream=stream)
with bind_read_model_trace(request_id="migration-trace", route="/api/options/dates"):
    with trace_phase("startup.before_migration"):
        pass
    command.upgrade(build_alembic_config("sqlite:///" + sys.argv[1]), "head")
    with trace_phase("startup.after_migration"):
        pass

events = [json.loads(line) for line in stream.getvalue().splitlines()]
assert [(item["phase"], item["event"]) for item in events] == [
    ("startup.before_migration", "start"),
    ("startup.before_migration", "end"),
    ("startup.after_migration", "start"),
    ("startup.after_migration", "end"),
]
assert {item["request_id"] for item in events} == {"migration-trace"}
"""
    result = subprocess.run(
        [sys.executable, "-c", probe, str(tmp_path / "trace-migration.sqlite")],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
