"""Exercise the maintenance entrypoint on a private PostgreSQL 0041 cluster."""

import json
from contextlib import closing
from pathlib import Path
from shlex import join
from subprocess import check_output, run
from tempfile import TemporaryDirectory
from uuid import UUID

import psycopg2
import pytest
from alembic import command
from psycopg2.extensions import make_dsn
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config
from database.models.cme_results import CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.queries.cme_results import canonical_hash, load_result_inputs
from scripts import compact_cme_decision_inputs as cli
from tests.database.test_cme_publication import result_header
from tests.database.test_cme_publication_batching import source


DATABASE = "cme_compaction_test"


@pytest.fixture(scope="module")
def cluster():
    try:
        binaries = Path(check_output(["pg_config", "--bindir"], text=True).strip())
    except FileNotFoundError:
        pytest.skip("PostgreSQL server binaries are required")
    if not (binaries / "initdb").is_file():
        pytest.skip("PostgreSQL server binaries are required")
    with TemporaryDirectory(prefix="cme-compact-pg-") as directory:
        data = Path(directory) / "data"
        log_file = Path(directory) / "server.log"
        port = 55492  # The socket lives in a private directory and TCP is disabled.
        user = "cme_compaction_test_admin"
        run([binaries / "initdb", "-D", data, "-U", user, "-A", "trust", "--no-locale", "--encoding=UTF8"],
            check=True, capture_output=True)
        control = [binaries / "pg_ctl", "-D", data, "-w"]
        run([*control, "-l", log_file, "-o", join(["-h", "", "-k", directory, "-p", str(port)]), "start"],
            check=True, capture_output=True)
        try:
            url = URL.create("postgresql", username=user, port=port, database="postgres", query={"host": directory})
            admin = make_dsn(host=directory, port=port, user=user, dbname="postgres")
            with closing(psycopg2.connect(admin)) as connection, connection.cursor() as cursor:
                connection.autocommit = True
                cursor.execute("CREATE DATABASE cme_compaction_template")
            config = build_alembic_config(url.set(database="cme_compaction_template").render_as_string())
            command.upgrade(config, "20261213_0041")
            yield admin, url.set(database=DATABASE)
        finally:
            run([*control, "-m", "fast", "stop"], check=True, capture_output=True)


@pytest.fixture
def pg(cluster):
    admin, url = cluster
    with closing(psycopg2.connect(admin)) as connection, connection.cursor() as cursor:
        connection.autocommit = True
        cursor.execute("CREATE DATABASE cme_compaction_test TEMPLATE cme_compaction_template")
        engine = create_engine(url)
        try:
            yield engine, make_dsn(admin, dbname=DATABASE)
        finally:
            engine.dispose()
            cursor.execute("DROP DATABASE cme_compaction_test")


def _identity(number):
    return str(UUID(int=number))


def _members(session):
    current, current_checks, _ = source(session, 0)
    history, history_checks, _ = source(session, 1)
    rows = [dict(row, role=role, ordinal=ordinal, binding_status="matched")
            for role, batch in (("current", current), ("history", history)) for ordinal, row in enumerate(batch)]
    return rows, [check.id for check in [*current_checks, *history_checks]]


def _structure(session, rows):
    result = result_header()
    session.add(result)
    session.flush()
    session.add_all(CmeResultInput(result_id=result.id, **row) for row in rows)
    return result.id


def _decision(session, structure, number, rows, *, variant, check_ids=(), invalid_identity=False, **overrides):
    result = result_header(variant=variant, structure_id=structure)
    result.id = _identity(number)
    result.schema_version = "cme_typed_results.v1"
    result.history_input_set_hash = "1" * 64
    result.parameter_hash = canonical_hash({"lookback_days": variant, "mode": "report_only",
                                           "price_input_version": "NONE"})
    for key, value in overrides.items():
        setattr(result, key, value)
    if not invalid_identity:
        result.identity_hash = canonical_hash(dict(
            kind=result.result_kind, structure_result_id=result.structure_result_id,
            history_input_set_hash=result.history_input_set_hash, parameter_hash=result.parameter_hash,
            algorithm_version=result.algorithm_version, schema_version=result.schema_version,
        ))
    session.add(result)
    session.flush()
    session.add_all(CmeResultInput(result_id=result.id, **row) for row in rows)
    session.add_all(CmeResultCheckRef(result_id=result.id, total_check_id=check) for check in check_ids)
    session.flush()
    return result.id


def _snapshot(engine):
    with closing(engine.raw_connection()) as connection, connection.cursor() as cursor:
        snapshot = cli._snapshot(cursor)
        connection.rollback()
        return snapshot


def _logical_inputs(engine):
    with Session(engine) as session:
        results = session.scalars(select(CmeResultVersion)).all()
        return {key: [tuple(getattr(row, column) for column in cli.INPUT_COLUMNS) for row in rows]
                for key, rows in load_result_inputs(session, results).items()}


def _seed_duplicates(engine):
    with Session(engine) as session, session.begin():
        members, checks = _members(session)
        structure = _structure(session, members)
        for number in (3, 2, 1):
            _decision(session, structure, number, members, variant=number, check_ids=checks[:number])


def test_preview_apply_preserves_all_logical_inputs_and_retries(pg, monkeypatch, capsys):
    engine, dsn = pg
    _seed_duplicates(engine)
    before = _snapshot(engine)
    logical = _logical_inputs(engine)
    original_plan = cli._plan

    def check_read_only(cursor, snapshot):
        cursor.execute("SHOW transaction_read_only")
        assert cursor.fetchone() == ("on",)
        return original_plan(cursor, snapshot)

    with monkeypatch.context() as patch:
        patch.setattr(cli, "_plan", check_read_only)
        patch.setenv("CME_COMPACTION_DSN", dsn)
        assert cli.main(["--expect-database", DATABASE]) == 0
        assert '"mode": "dry-run"' in capsys.readouterr().out
    preview = cli.compact(dsn, database=DATABASE)
    assert preview["aliases"] == [dict(result_id=_identity(number), owner_id=_identity(1),
                                      role_counts=dict(current=2, history=2)) for number in (2, 3)]
    assert preview["input_rows_before"] == 16
    assert preview["input_rows_after"] == 8
    assert _snapshot(engine) == before

    def apply(preview):
        return cli.compact(dsn, database=DATABASE, apply=True, expect_fingerprint=preview["fingerprint"])

    with engine.connect() as connection:
        checks_before = connection.execute(text("SELECT * FROM cme_result_check_ref ORDER BY 1, 2")).all()
    monkeypatch.setenv("CME_COMPACTION_DSN", dsn)
    assert cli.main(["--expect-database", DATABASE, "--apply", "--expect-fingerprint", preview["fingerprint"]]) == 0
    assert json.loads(capsys.readouterr().out)["input_rows_to_delete"] == 8
    after = _snapshot(engine)
    assert after.catalog == before.catalog
    assert after.inputs == {key: value for key, value in before.inputs.items() if key not in {_identity(2), _identity(3)}}
    assert _logical_inputs(engine) == logical
    assert after.versions == {
        key: dict(value, input_owner_result_id=_identity(1)) if key in {_identity(2), _identity(3)} else value
        for key, value in before.versions.items()
    }
    with engine.connect() as connection:
        assert connection.execute(text("SELECT * FROM cme_result_check_ref ORDER BY 1, 2")).all() == checks_before
    with pytest.raises(IntegrityError, match="immutable CME result"), engine.begin() as connection:
        connection.execute(text("UPDATE cme_result_version SET input_owner_result_id = NULL"))
    with pytest.raises(cli.CompactionError, match="fingerprint changed"):
        apply(preview)
    assert apply(cli.compact(dsn, database=DATABASE))["input_rows_to_delete"] == 0
    assert _snapshot(engine) == after


def test_reject_invalid_target_and_missing_authorization_before_connect(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("invalid target or authorization opened a database connection")

    monkeypatch.setattr(cli.psycopg2, "connect", fail)
    with pytest.raises(cli.CompactionError, match="expected PostgreSQL database"):
        cli.compact("host=localhost port=5432 dbname=different", database=DATABASE)
    with pytest.raises(psycopg2.ProgrammingError):
        cli.compact("sqlite:///data.sqlite", database=DATABASE)
    with pytest.raises(cli.CompactionError, match="--apply requires"):
        cli.compact(f"host=localhost port=5432 dbname={DATABASE}", database=DATABASE, apply=True)


def test_changed_preview_is_rejected_under_lock(pg):
    engine, dsn = pg
    _seed_duplicates(engine)
    preview = cli.compact(dsn, database=DATABASE)
    with Session(engine) as session, session.begin():
        session.add(result_header())
    before = _snapshot(engine)
    with pytest.raises(cli.CompactionError, match="fingerprint changed"):
        cli.compact(dsn, database=DATABASE, apply=True, expect_fingerprint=preview["fingerprint"])
    assert _snapshot(engine) == before


def test_apply_keeps_read_only_snapshots_available(pg):
    engine, dsn = pg
    _seed_duplicates(engine)
    preview = cli.compact(dsn, database=DATABASE)
    counts = text("""
        SELECT (SELECT count(*) FROM cme_result_input),
               (SELECT count(input_owner_result_id) FROM cme_result_version)
    """)
    with engine.begin() as reader:
        reader.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        original = reader.execute(counts).one()
        cli.compact(dsn, database=DATABASE, apply=True, expect_fingerprint=preview["fingerprint"])
        assert reader.execute(counts).one() == original
    with engine.connect() as reader:
        assert reader.execute(counts).one() == (preview["input_rows_after"], len(preview["aliases"]))


def test_apply_times_out_on_a_concurrent_writer(pg):
    engine, dsn = pg
    _seed_duplicates(engine)
    before = _snapshot(engine)
    preview = cli.compact(dsn, database=DATABASE)
    with engine.begin() as writer:
        writer.execute(text("LOCK TABLE cme_result_input IN ROW EXCLUSIVE MODE"))
        with pytest.raises(psycopg2.errors.LockNotAvailable):
            cli.compact(dsn, database=DATABASE, apply=True, expect_fingerprint=preview["fingerprint"])
    assert _snapshot(engine) == before


def test_post_write_mismatch_rolls_back_rows_and_triggers(pg, monkeypatch):
    engine, dsn = pg
    _seed_duplicates(engine)
    before = _snapshot(engine)
    preview = cli.compact(dsn, database=DATABASE)
    original = cli._snapshot

    def fail_reconciliation(cursor):
        observed = original(cursor)
        if observed.versions[_identity(2)]["input_owner_result_id"]:
            assert observed.catalog == before.catalog
            assert _identity(2) not in observed.inputs
            observed.inputs.pop(_identity(1))
        return observed

    with monkeypatch.context() as patch:
        patch.setattr(cli, "_snapshot", fail_reconciliation)
        with pytest.raises(cli.CompactionError, match="post-write reconciliation failed"):
            cli.compact(dsn, database=DATABASE, apply=True, expect_fingerprint=preview["fingerprint"])
    assert _snapshot(engine) == before


def test_same_hash_group_requires_complete_equality_and_valid_identity(pg):
    engine, dsn = pg
    with Session(engine) as session, session.begin():
        rows, _ = _members(session)
        for index, changed in enumerate((
            [dict(rows[0], source_page=64), *rows[1:]],  # NULL differs from a value.
            [dict(row, ordinal=1 - row["ordinal"]) for row in rows],
            [*rows[:2], dict(rows[2], role="current", ordinal=2), rows[3]],
            [dict(rows[0], binding_id=None), *rows[1:]],
            rows,  # The third member's persisted identity hash is invalid.
        )):
            structure = _structure(session, rows)
            base = 10 * index
            _decision(session, structure, base + 1, rows, variant=1)
            _decision(session, structure, base + 2, rows, variant=2)
            _decision(session, structure, base + 3, changed, variant=3, invalid_identity=index == 4)
    assert cli.compact(dsn, database=DATABASE)["aliases"] == []


def test_existing_owner_stays_direct_and_other_transactions_and_versions_remain_physical(pg):
    engine, dsn = pg
    with Session(engine) as session, session.begin():
        rows, _ = _members(session)
        structure = _structure(session, rows)
        candidate = _decision(session, structure, 1, rows, variant=1)
        owner = _decision(session, structure, 2, rows, variant=2)
        alias = _decision(session, structure, 3, [], variant=3, input_owner_result_id=owner)
        _decision(session, structure, 4, rows, variant=4, algorithm_version="test.v2")
    with Session(engine) as session, session.begin():
        _decision(session, structure, 5, rows, variant=5)
    preview = cli.compact(dsn, database=DATABASE)
    assert preview["existing_aliases"] == 1
    assert preview["aliases"] == [dict(result_id=candidate, owner_id=owner, role_counts=dict(current=2, history=2))]
    cli.compact(dsn, database=DATABASE, apply=True, expect_fingerprint=preview["fingerprint"])
    after = _snapshot(engine)
    assert after.versions[alias]["input_owner_result_id"] == owner
    assert after.versions[owner]["input_owner_result_id"] is None
    assert {_identity(4), _identity(5), owner} <= after.inputs.keys()


def test_exposure_reference_keeps_whole_group_physical(pg):
    engine, dsn = pg
    with Session(engine) as session, session.begin():
        rows, _ = _members(session)
        structure = _structure(session, rows)
        for number in (1, 2, 3):
            exposed = _decision(session, structure, number, rows, variant=number)
        session.execute(text("""
            INSERT INTO cme_result_structure (id, result_id, document) VALUES ('root', :result, '{}')
        """), dict(result=exposed))
        session.execute(text("""
            INSERT INTO cme_result_contract (id, result_id, document, parent_id, exposure_ordinal)
            VALUES ('exposure', :result, '{}', 'root', 0)
        """), dict(result=exposed))
        session.execute(text("""
            INSERT INTO cme_result_exposure_input (result_id, exposure_id, input_id)
            SELECT result_id, 'exposure', id FROM cme_result_input
            WHERE result_id = :result AND role = 'current' AND ordinal = 0
        """), dict(result=exposed))
    before = _snapshot(engine)
    preview = cli.compact(dsn, database=DATABASE)
    assert preview["aliases"] == []
    cli.compact(dsn, database=DATABASE, apply=True, expect_fingerprint=preview["fingerprint"])
    assert len(before.exposures) == 1
    assert _snapshot(engine) == before
