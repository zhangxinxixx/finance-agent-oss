"""Real branch upgrades with isolated data; no create_all, stamp or runtime DB."""

from __future__ import annotations

import ast
from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.market_odds_results import MarketOddsResultBase
from database.models.research_workbench_results import ResearchWorkbenchResultBase
from database.queries.market_odds_results import MarketOddsInput, get_market_odds_by_result_id
from database.queries.research_workbench_results import get_research_workbench_result, save_research_workbench_result
from tests.database.test_market_odds_results import NOW, primary_bundle, save
from tests.database.test_research_workbench_results import seed

ODDS = "20261103_0031"
RESEARCH = "20261104_0032"
PARENT = "20261103_0030"
MERGE = "20261105_0033"
ODDS_TABLES = set(MarketOddsResultBase.metadata.tables)
RESEARCH_TABLES = set(ResearchWorkbenchResultBase.metadata.tables)
TABLES = ODDS_TABLES | RESEARCH_TABLES


@pytest.fixture(params=["sqlite", "postgresql"])
def migration_store(request, tmp_path):
    admin = None
    schema = None
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'odds-research-merge.sqlite'}"
        engine = create_engine(url)
        event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    else:
        supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
        if not supplied:
            pytest.skip("ANALYSIS_MEMORY_POSTGRES_URL absent; isolated PostgreSQL merge not run")
        base = make_url(supplied)
        if base.get_backend_name() != "postgresql" or base.host != "127.0.0.1" or base.port != 55449:
            pytest.fail("merge tests require explicitly authorized PostgreSQL 127.0.0.1:55449")
        schema = f"odds_research_merge_{uuid4().hex}"
        admin = create_engine(base)
        try:
            with admin.begin() as connection:
                connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        except OperationalError:
            admin.dispose()
            pytest.fail("authorized PostgreSQL test connection unavailable; connection details withheld", pytrace=False)
        target = base.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
        url = target.render_as_string(hide_password=False)
        engine = create_engine(target)
    try:
        yield engine, build_alembic_config(url)
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin.dispose()


def versions(engine):
    with engine.connect() as connection:
        return set(connection.scalars(text("SELECT version_num FROM alembic_version")))


def row_hashes(engine, names):
    """Hash every column of every existing row, including upstream source data."""
    result = {}
    with engine.connect() as connection:
        for name in sorted(names):
            rows = connection.execute(text(f'SELECT * FROM "{name}"')).mappings()
            encoded = sorted(json.dumps(dict(row), sort_keys=True, default=str, ensure_ascii=False) for row in rows)
            result[name] = sha256(json.dumps(encoded, ensure_ascii=False).encode()).hexdigest()
    return result


def schema_state(engine, names):
    """Keep definitions as well as table names, so missing guards cannot pass."""
    inspector = inspect(engine)
    state = {}
    with engine.connect() as connection:
        if engine.dialect.name == "sqlite":
            triggers = list(
                connection.execute(text("SELECT tbl_name, name, sql FROM sqlite_master WHERE type='trigger'"))
            )
        else:
            triggers = list(
                connection.execute(
                    text("""
                SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid)
                FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
                JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=current_schema() AND NOT t.tgisinternal
            """)
                )
            )
        for name in sorted(names):
            state[name] = {
                "columns": inspector.get_columns(name),
                "pk": inspector.get_pk_constraint(name),
                "fk": inspector.get_foreign_keys(name),
                "unique": inspector.get_unique_constraints(name),
                "checks": inspector.get_check_constraints(name),
                "indexes": inspector.get_indexes(name),
                "triggers": sorted(tuple(row) for row in triggers if row[0] == name),
            }
    # SQLAlchemy types compare by identity; canonicalize their representations.
    return json.loads(json.dumps(state, sort_keys=True, default=str))


def seed_odds(engine):
    """Use the existing valid writer fixture, filling every immutable child table."""
    with Session(engine) as session:
        old = save(session, primary_bundle(session, "old"))
        value = primary_bundle(session, "new", NOW + timedelta(hours=1))
        value = MarketOddsInput.model_validate(
            {
                **value.model_dump(),
                "points": tuple(p.model_copy(update={"validation_flags": ("source_conflict",)}) for p in value.points),
                "comparisons": [
                    dict(point_id="yes", previous_result_id=old.result_id, previous_point_id="yes", change_pp="0")
                ],
            }
        )
        saved = save(session, value, request="new", requested=NOW + timedelta(hours=1))
        session.commit()
        return saved.result_id


def seed_research(engine):
    with Session(engine) as session:
        saved = save_research_workbench_result(session, **seed(session))
        session.commit()
        return saved.result_id


def assert_metadata_and_guards(engine):
    from database.migrations.env import target_metadata

    inspector = inspect(engine)
    assert TABLES <= set(inspector.get_table_names())
    state = schema_state(engine, TABLES)
    for base in (MarketOddsResultBase, ResearchWorkbenchResultBase):
        assert any(metadata is base.metadata for metadata in target_metadata)
        for name, table in base.metadata.tables.items():
            assert {column["name"] for column in inspector.get_columns(name)} == set(table.columns.keys())
            guards = state[name]["triggers"]
            assert len(guards) == (2 if engine.dialect.name == "sqlite" else 1)
            for operation in ("UPDATE", "DELETE"):
                assert any(operation in guard[2].upper() for guard in guards)


def assert_readable(engine, odds_id, research_id):
    with Session(engine) as session:
        assert get_market_odds_by_result_id(session, result_id=odds_id)["result_id"] == odds_id
        research = get_research_workbench_result(session, research_id)
        assert research.result_id == research_id
        assert research.execution_allowed is False


def test_single_head_and_no_op_merge_preserves_original_parents():
    script = ScriptDirectory.from_config(build_alembic_config("sqlite:///:memory:"))
    assert script.get_heads() == [get_repository_alembic_head()]
    outcome_revision, = (rev for rev in script.walk_revisions() if rev.path.endswith("_xauusd_job_outcome.py"))
    assert outcome_revision.down_revision == "20261128_0037"
    assert script.get_revision("20261128_0037").down_revision == "20261127_0034"
    assert script.get_revision("20261127_0034").down_revision == MERGE
    merge = script.get_revision(MERGE)
    assert merge.down_revision == (ODDS, RESEARCH)
    assert script.get_revision(ODDS).down_revision == PARENT
    assert script.get_revision(RESEARCH).down_revision == PARENT
    module = ast.parse(Path(merge.path).read_text())
    functions = [node for node in module.body if isinstance(node, ast.FunctionDef)]
    assert {node.name for node in functions} == {"upgrade", "downgrade"}
    assert all(len(node.body) == 1 and isinstance(node.body[0], ast.Pass) for node in functions)
    assert not any(isinstance(node, (ast.Import, ast.ImportFrom, ast.Call)) for node in ast.walk(module))


@pytest.mark.parametrize("start", [None, ODDS, RESEARCH], ids=["empty", "populated-0031", "populated-0032"])
def test_real_upgrade_from_each_branch_preserves_data_and_guards(migration_store, start):
    engine, config = migration_store
    assert inspect(engine).get_table_names() == []
    odds_id = research_id = None
    if start is not None:
        command.upgrade(config, start)
        assert versions(engine) == {start}
        present, absent = (ODDS_TABLES, RESEARCH_TABLES) if start == ODDS else (RESEARCH_TABLES, ODDS_TABLES)
        names = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert present <= names and not (absent & names)
        if start == ODDS:
            odds_id = seed_odds(engine)
        else:
            research_id = seed_research(engine)
        original_rows = row_hashes(engine, names)
        original_schema = schema_state(engine, names)

    # Compare the no-op merge at 0033. Later revisions add columns and triggers
    # to tables that already existed on both branches.
    command.upgrade(config, MERGE)
    assert versions(engine) == {MERGE}
    assert_metadata_and_guards(engine)
    if start is not None:
        assert row_hashes(engine, names) == original_rows
        assert schema_state(engine, names) == original_schema

    command.upgrade(config, "head")
    assert versions(engine) == {get_repository_alembic_head()}
    assert_metadata_and_guards(engine)
    if start is not None:
        assert row_hashes(engine, names) == original_rows

    # A refusal with only ONE populated branch must also restore any empty
    # sibling tables already dropped earlier in the same downgrade transaction.
    merged_names = set(inspect(engine).get_table_names()) - {"alembic_version"}
    merged_rows = row_hashes(engine, merged_names)
    merged_schema = schema_state(engine, merged_names)
    if start is None:
        command.downgrade(config, PARENT)
        assert versions(engine) == {PARENT}
        assert not (TABLES & set(inspect(engine).get_table_names()))
        command.upgrade(config, "head")
    else:
        reason = (
            "market_odds_downgrade_refused_populated"
            if start == ODDS
            else "research_workbench_results_downgrade_refused_populated"
        )
        with pytest.raises(RuntimeError, match=reason):
            command.downgrade(config, PARENT)
    assert versions(engine) == {get_repository_alembic_head()}
    assert set(inspect(engine).get_table_names()) == merged_names | {"alembic_version"}
    assert row_hashes(engine, merged_names) == merged_rows
    assert schema_state(engine, merged_names) == merged_schema

    odds_id = odds_id or seed_odds(engine)
    research_id = research_id or seed_research(engine)
    assert_readable(engine, odds_id, research_id)

    names = set(inspect(engine).get_table_names()) - {"alembic_version"}
    before_rows = row_hashes(engine, names)
    before_schema = schema_state(engine, names)
    command.upgrade(config, "head")
    assert versions(engine) == {get_repository_alembic_head()}
    assert row_hashes(engine, names) == before_rows
    assert schema_state(engine, names) == before_schema

    # Exercise guards against actual rows in every typed table, not empty UPDATEs.
    for base in (MarketOddsResultBase, ResearchWorkbenchResultBase):
        for name, table in base.metadata.tables.items():
            pk = next(iter(table.primary_key.columns)).name
            with engine.connect() as connection:
                assert connection.scalar(text(f'SELECT count(*) FROM "{name}"')) > 0
            for statement in (f'UPDATE "{name}" SET "{pk}"="{pk}"', f'DELETE FROM "{name}"'):
                with pytest.raises(IntegrityError, match="immutable"):
                    with engine.begin() as connection:
                        connection.execute(text(statement))

    # Compare the two original branches to their merge revision. Later
    # revisions have their own tables and are removed on the way to a parent.
    command.downgrade(config, MERGE)
    assert versions(engine) == {MERGE}
    branch_names = set(inspect(engine).get_table_names()) - {"alembic_version"}
    branch_schema = schema_state(engine, branch_names)
    branch_rows = {name: before_rows[name] for name in branch_names}
    assert row_hashes(engine, branch_names) == branch_rows
    for target in (ODDS, RESEARCH):
        command.downgrade(config, target)
        assert versions(engine) == {ODDS, RESEARCH}
        assert set(inspect(engine).get_table_names()) == branch_names | {"alembic_version"}
        assert row_hashes(engine, branch_names) == branch_rows
        assert schema_state(engine, branch_names) == branch_schema
        assert_readable(engine, odds_id, research_id)
        command.upgrade(config, "head")
        assert versions(engine) == {get_repository_alembic_head()}
        assert row_hashes(engine, names) == before_rows
        assert schema_state(engine, names) == before_schema

    # Going below both branches would remove data and must roll back in full.
    with pytest.raises(RuntimeError, match="downgrade_refused_populated"):
        command.downgrade(config, PARENT)
    assert versions(engine) == {get_repository_alembic_head()}
    assert set(inspect(engine).get_table_names()) == names | {"alembic_version"}
    assert row_hashes(engine, names) == before_rows
    assert schema_state(engine, names) == before_schema
    assert_readable(engine, odds_id, research_id)
