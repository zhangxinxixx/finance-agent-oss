from __future__ import annotations

import ast
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect


def _metadata_table_names(target_metadata) -> set[str]:
    metadatas = target_metadata if isinstance(target_metadata, (list, tuple)) else [target_metadata]
    return {table.name for metadata in metadatas for table in metadata.tables.values()}


def test_alembic_config_preserves_percent_encoded_database_url() -> None:
    from database.migrations.runtime import build_alembic_config

    database_url = "postgresql://finance_agent@127.0.0.1/finance_agent?options=-csearch_path%3Dwarehouse_test"
    assert build_alembic_config(database_url).get_main_option("sqlalchemy.url") == database_url


def test_alembic_env_targets_all_runtime_metadata() -> None:
    from database.migrations.env import target_metadata
    from database.models.analysis import AnalysisBase

    table_names = _metadata_table_names(target_metadata)

    assert "analysis_snapshots" in table_names
    assert "task_runs" in table_names
    assert "execution_events" in table_names
    assert "report_items" in table_names
    assert "cme_option_rows" in table_names
    assert "xauusd_structure_jobs" in table_names
    assert "xauusd_structure_jobs" not in AnalysisBase.metadata.tables


def test_runtime_alembic_upgrade_creates_current_schema(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from database.migrations.runtime import run_database_migrations

    db_path = tmp_path / "finance-agent.sqlite"
    database_url = f"sqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", "postgresql://ignored:ignored@127.0.0.1:1/ignored")

    run_database_migrations(database_url)

    inspector = inspect(create_engine(database_url))
    table_names = set(inspector.get_table_names())

    assert "analysis_snapshots" in table_names
    assert "task_runs" in table_names
    assert "execution_events" in table_names
    assert "report_items" in table_names
    assert "cme_option_rows" in table_names


@pytest.mark.anyio
async def test_api_startup_runs_alembic_upgrade_instead_of_runtime_table_patch(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api import main as api_main

    calls: list[str] = []

    monkeypatch.setattr(api_main, "_database_reachable", lambda: True)
    monkeypatch.setattr(api_main, "run_database_migrations", lambda *_args, **_kwargs: calls.append("alembic"), raising=False)

    def fail_runtime_patch(_db):
        raise AssertionError("startup must use Alembic, not runtime ensure_* DDL")

    monkeypatch.setattr(api_main, "ensure_task_tables", fail_runtime_patch, raising=False)
    monkeypatch.setattr(api_main, "ensure_execution_tables", fail_runtime_patch, raising=False)
    monkeypatch.setattr(api_main, "ensure_analysis_tables", fail_runtime_patch, raising=False)
    monkeypatch.setattr(api_main, "ensure_report_tables", fail_runtime_patch, raising=False)

    async with api_main.lifespan(api_main.app):
        pass

    assert calls == ["alembic"]


def test_repository_has_one_alembic_head(monkeypatch: pytest.MonkeyPatch):
    import sys

    from database.migrations.runtime import (
        build_alembic_config,
        get_expected_alembic_heads,
        get_repository_alembic_head,
    )

    script = ScriptDirectory.from_config(build_alembic_config())
    heads = script.get_heads()
    assert len(heads) == 1

    path_before = list(sys.path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://invalid-host-never-connected:1/ignored")
    assert get_expected_alembic_heads() == tuple(heads)
    assert get_repository_alembic_head() == heads[0]
    assert get_repository_alembic_head("sqlite:///:memory:") == heads[0]
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert get_repository_alembic_head() == heads[0]
    assert sys.path == path_before


@pytest.mark.parametrize("heads", [(), ("branch_a", "branch_b")])
def test_repository_head_rejects_non_singleton_graphs(heads, monkeypatch):
    from database.migrations import runtime

    monkeypatch.setattr(runtime, "get_expected_alembic_heads", lambda database_url: heads)
    with pytest.raises(RuntimeError, match=f"found {len(heads)}"):
        runtime.get_repository_alembic_head()


def test_domain_migration_tests_do_not_pin_the_repository_head():
    from database.migrations.runtime import get_repository_alembic_head

    head = get_repository_alembic_head()
    offenders = []
    for path in sorted(Path(__file__).parent.glob("*.py")):
        if path == Path(__file__):
            continue
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.Constant) and node.value == head:
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []
