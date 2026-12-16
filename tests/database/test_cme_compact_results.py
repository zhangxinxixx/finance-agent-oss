"""Compact financial contracts on disposable SQLite; PG trigger checks remain opt-in."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.cme_results import (
    CME_RESULT_TABLES, CmeContract, CmeDecisionExpiry, CmeExpiry, CmeExposureInput,
    CmeResultVersion, CmeStructure,
)
from database.queries.cme_results import (
    CmeResultShapeError, _pack, _unpack, load_node, normalize_node, persist_result, result_expiry_scope,
    NEAREST_TWO_STRUCTURE_ALGORITHM, NEAREST_TWO_DECISION_ALGORITHM,
)
from database.models.cme_result_shapes import EXPOSURE_LAYOUT, STRUCTURE_LAYOUT
from tests.database.test_cme_continuous_numeric import minimal_header
from tests.database.test_cme_results import (
    seed, test_full_structure_and_all_twenty_decisions_roundtrip as full_roundtrip,
    test_hash_idempotence_live_exclusion_conflict_and_numeric as immutable_replay,
)

REVISION = "20261025_0021"
MIGRATION = Path(__file__).resolve().parents[2] / "database/migrations/versions/20261025_0021_cme_compact_results.py"
OLD = ("20261024_0016", "20261024_0017", "20261025_0018", "20261025_0019", "20261025_0020")


@pytest.fixture(scope="module")
def schema_template(tmp_path_factory):
    path = tmp_path_factory.mktemp("compact-template") / "schema.sqlite"
    command.upgrade(build_alembic_config(f"sqlite:///{path}"), "head")
    return path


@pytest.fixture
def compact_db(schema_template, tmp_path):
    path = tmp_path / "compact.sqlite"
    shutil.copyfile(schema_template, path)
    url = f"sqlite:///{path}"
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        yield engine, build_alembic_config(url)
    finally:
        engine.dispose()


def test_frozen_fresh_schema_matches_domain_models_and_empty_downgrade(compact_db):
    engine, config = compact_db
    scripts = ScriptDirectory.from_config(config)
    assert scripts.get_heads() == [get_repository_alembic_head()]
    assert scripts.get_revision(REVISION).down_revision == "20261024_0015"
    assert "database.models" not in MIGRATION.read_text()
    inspector = inspect(engine)
    names = {name for name in inspector.get_table_names() if name.startswith("cme_result_")}
    assert names == {table.name for table in CME_RESULT_TABLES}
    assert len(names) == 12
    for table in CME_RESULT_TABLES:
        actual = {column["name"]: column for column in inspector.get_columns(table.name)}
        assert set(actual) == set(table.c.keys())
        for column in table.c:
            if hasattr(column.type, "scale"):
                assert (actual[column.name]["type"].precision, actual[column.name]["type"].scale) == (
                    column.type.precision, column.type.scale)
    # Full preserved ledger/document creation, not a results-only shortcut.
    assert {"cme_serving_document", "cme_publication_event", "cme_publication_visibility", "cme_export_job"} <= set(inspector.get_table_names())
    assert {
        "cme_observation_version", "cme_observation_open_interest",
        "cme_observation_document",
    } <= set(inspector.get_table_names())
    command.upgrade(config, "head")
    command.downgrade(config, "20261024_0015")
    assert not any(name.startswith("cme_result_") for name in inspect(engine).get_table_names())
    command.upgrade(config, "head")
    assert names <= set(inspect(engine).get_table_names())


@pytest.mark.parametrize("revision", OLD)
def test_old_candidate_ids_are_refused_without_touching_data(compact_db, revision):
    engine, config = compact_db
    # Synthetic old candidate, never a runtime/acceptance database.
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num=:revision"), {"revision": revision})
        connection.execute(text("CREATE TABLE cme_result_old_evidence (body TEXT NOT NULL)"))
        connection.execute(text("INSERT INTO cme_result_old_evidence VALUES ('keep exact old evidence')"))
    before = set(inspect(engine).get_table_names())
    for action in (lambda: command.upgrade(config, "head"), lambda: command.downgrade(config, "20261024_0015")):
        with pytest.raises(CommandError, match="Can't locate revision"):
            action()
        assert set(inspect(engine).get_table_names()) == before
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == revision
            assert connection.scalar(text("SELECT body FROM cme_result_old_evidence")) == "keep exact old evidence"


def test_upgrade_rejects_existing_candidate_tables_before_ddl(compact_db):
    engine, config = compact_db
    command.downgrade(config, "20261024_0015")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE cme_result_old_evidence (body TEXT NOT NULL)"))
        connection.execute(text("INSERT INTO cme_result_old_evidence VALUES ('preserve')"))
    before = set(inspect(engine).get_table_names())
    with pytest.raises(RuntimeError, match="refusing existing CME candidate tables"):
        command.upgrade(config, "head")
    assert set(inspect(engine).get_table_names()) == before
    with engine.connect() as connection:
        assert set(connection.scalars(text("SELECT version_num FROM alembic_version"))) == {
            "20261024_0015", "20261021_0015"
        }
        assert connection.scalar(text("SELECT body FROM cme_result_old_evidence")) == "preserve"


def test_result_and_ledger_nonempty_downgrades_are_atomic(compact_db):
    engine, config = compact_db
    with Session(engine) as session:
        record = persist_result(session, header=minimal_header(), payload={"p0": 4190.125})
        identity, digest = record.id, record.content_hash
        session.commit()
    before = set(inspect(engine).get_table_names())
    with pytest.raises(RuntimeError, match="populated CME"):
        command.downgrade(config, "20261024_0015")
    assert set(inspect(engine).get_table_names()) == before
    with Session(engine) as session:
        assert session.get(CmeResultVersion, identity).content_hash == digest
        assert load_node(session, "structure", identity)["p0"] == 4190.125


def test_normalized_contracts_and_exposures_share_coordinates_and_unique_values(compact_db):
    from apps.analysis.options.persistence import persist_structure_result

    engine, _ = compact_db
    with Session(engine) as session:
        snapshot, history, _ = seed(session, days=1)
        record = persist_structure_result(session, snapshot, input_rows=history[snapshot.trade_date])
        contracts = session.scalars(select(CmeContract).where(CmeContract.result_id == record.id)).all()
        assert len(contracts) == len(snapshot.exposures) == len(snapshot.normalized_rows) == 100
        assert all(row.exposure_ordinal is not None and row.normalized_ordinal is not None for row in contracts)
        assert session.scalar(select(CmeStructure.document))["residual"]["normalized_rows"] == []
        assert session.scalar(select(CmeStructure.document))["residual"]["exposures"] == []
        put = next(row for row in contracts if row.f_option_type == "PUT")
        assert put.f_normalized_delta < 0 < put.f_normalized_delta_raw
        assert put.document["normalized_rows"]["residual"] == {"data_quality": snapshot.normalized_rows[put.normalized_ordinal].data_quality}
        assert "gamma" not in put.document["exposures"]["residual"]
        restored = load_node(session, "structure", record.id)
        assert restored["normalized_rows"] == normalize_node("structure", snapshot)["normalized_rows"]
        links = session.scalars(select(CmeExposureInput).where(CmeExposureInput.result_id == record.id)).all()
        assert len(links) == 100
        # An input edge from another owner cannot attach to this contract.
        other = persist_result(session, header=dict(minimal_header(), identity_hash="e" * 64), payload={})
        with pytest.raises(IntegrityError), session.begin_nested():
            session.execute(CmeExposureInput.__table__.insert(), dict(
                result_id=other.id, exposure_id=contracts[0].id, input_id=links[0].input_id))


def test_exact_decimal_presence_and_no_double_storage():
    from datetime import UTC, datetime
    from decimal import Decimal
    from types import SimpleNamespace

    payload = normalize_node("structure", {
        "p0": Decimal("4190.12345678"), "report_p0": None,
        "p0_timestamp": datetime(2026, 10, 24, tzinfo=UTC),
        "netgex": {"gamma_zero": Decimal("4188.12345678"), "price_grid": [Decimal("4180.00000001")],
                   "net_gex_values": [Decimal("-123456789012.123456789012")], "warnings": []},
        "expiry_selection": None,
    })
    attrs = {}
    document = _pack(payload, STRUCTURE_LAYOUT, attrs)
    assert document["residual"] == {"netgex": {"price_grid": ["4180.00000001"],
        "net_gex_values": ["-123456789012.123456789012"], "warnings": []}, "expiry_selection": None}
    assert normalize_node("structure", _unpack(SimpleNamespace(**attrs), document, STRUCTURE_LAYOUT)) == payload
    item = normalize_node("structure__exposures", [{"gamma": "0.123456789123456789", "gex_1pct": "123456789012.123456789012"}])[0]
    attrs = {}
    document = _pack(item, EXPOSURE_LAYOUT, attrs)
    assert document["residual"] == {}
    assert _unpack(SimpleNamespace(**attrs), document, EXPOSURE_LAYOUT) == item
    document["residual"]["gamma"] = "0.2"
    with pytest.raises(CmeResultShapeError, match="duplicate/unmodeled"):
        _unpack(SimpleNamespace(**attrs), document, EXPOSURE_LAYOUT)


@pytest.mark.parametrize("residual", [{}, {"p0": "9999.75"}])
def test_missing_presence_cannot_hide_or_override_financial_column(residual):
    from types import SimpleNamespace
    from decimal import Decimal

    row = SimpleNamespace(f_p0=Decimal("4200.25000000"))
    with pytest.raises(CmeResultShapeError):
        _unpack(row, {"version": 1, "present": [], "residual": residual}, STRUCTURE_LAYOUT)


def test_open_expiry_sources_and_nearest_scope_are_projected_from_domain_table(compact_db):
    engine, _ = compact_db
    payload = {"expiries": ["FEB27", "MAR27"], "expiry_dates": {"FEB27": "2027-01-26", "MAR27": None},
               "expiry_selection": {"selection_policy": {"expiry_date_source": {"FEB27": None, "APR28": "row_expiry_date"}}}}
    with Session(engine) as session:
        header = dict(minimal_header(), algorithm_version=NEAREST_TWO_STRUCTURE_ALGORITHM)
        record = persist_result(session, header=header, payload=payload)
        assert load_node(session, "structure", record.id) == normalize_node("structure", payload)
        assert result_expiry_scope(session, record) == ("FEB27", "MAR27")
        decision = persist_result(session, header=dict(header, identity_hash="b" * 64,
            result_kind="cme_options_decision", structure_result_id=record.id, lookback_days=20,
            algorithm_version=NEAREST_TWO_DECISION_ALGORITHM), payload={
                "price_context": {"model_f": {"FEB27": {"f_value": 4200.125}}}})
        assert result_expiry_scope(session, decision) == ("FEB27", "MAR27")
        assert session.scalar(select(CmeDecisionExpiry.f_price_context_model_f_f_value)) == 4200.125
        assert load_node(session, "decision", decision.id)["price_context"]["model_f"]["FEB27"]["f_value"] == 4200.125
        assert session.scalar(select(CmeExpiry.f_date_source).where(CmeExpiry.expiry_label == "APR28")) == "row_expiry_date"


def test_full_structure_and_twenty_variants_on_local_sqlite(compact_db):
    full_roundtrip(compact_db)


def test_immutable_identity_and_live_exclusion_on_local_sqlite(compact_db):
    immutable_replay(compact_db)


@pytest.mark.parametrize("field,body", [
    ("normalized_rows", [{"strike": 4200}]),
    ("expiries", ["FEB27"]),
    ("forward_by_expiry", {"FEB27": "4200.25"}),
    ("exposures", [{"gamma": ".001"}]),
])
def test_root_json_cannot_bypass_domain_collections(compact_db, field, body):
    engine, _ = compact_db
    with Session(engine) as session:
        record = persist_result(session, header=minimal_header(), payload={})
        root = session.scalar(select(CmeStructure).where(CmeStructure.result_id == record.id))
        # SQLite deliberately lacks the PG immutable triggers; simulate a bad
        # imported document and prove the codec refuses a second authority.
        from copy import deepcopy
        document = deepcopy(root.document)
        document["residual"][field] = body
        root.document = document
        session.flush()
        with pytest.raises(CmeResultShapeError, match="domain collection duplicated"):
            load_node(session, "structure", record.id)
