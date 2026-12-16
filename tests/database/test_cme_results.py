"""Disposable PG tests for complete typed CME results; no application secrets."""

from __future__ import annotations
import dataclasses
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4
import pytest
from alembic import command
from sqlalchemy import create_engine, select, text, inspect, func
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from database.migrations.runtime import build_alembic_config
from database.models.cme_results import (
    CmeResultBase,
    CmeResultVersion,
    CmeResultInput, CmeContract, CME_RESULT_NODE_MODELS,
    CME_RESULT_TABLES,
)
from database.models.cme import CmeRawFile
from database.models.warehouse import LoadBatch, SourceDimension
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_results import CmeResultConflict, CmeResultShapeError, finite_decimal, normalize_node
from apps.analysis.options.persistence import (
    persist_structure_result,
    persist_decision_result,
    get_structure_object,
    get_structure_result,
    get_decision_result,
    _report_only_decision,
)
from apps.analysis.options.snapshot import build_options_snapshot, snapshot_to_dict
from apps.analysis.options.decision import build_options_decision
from apps.features.options.black76 import black76_price
from apps.features.options.calibration import calibrate_walls
from apps.features.options.selection import select_expiry_window
from apps.features.options.reconcile import reconcile_cme_versions

NOW = datetime(2026, 10, 24, 3, tzinfo=UTC)


@pytest.fixture
def pg():
    supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
    if not supplied:
        pytest.skip("explicit isolated PostgreSQL URL required")
    url = make_url(supplied)
    assert url.get_backend_name() == "postgresql"
    schema = "cme_result_" + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    target = url.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
    engine = create_engine(target)
    config = build_alembic_config(target.render_as_string(hide_password=False))
    try:
        command.upgrade(config, "head")
        yield engine, config
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def seed(session, days=3):
    source = SourceDimension(source_key="cme-result-fixture")
    session.add(source)
    session.flush()
    history = {}
    facts_by_date = {}
    for day_index in range(days):
        day = date(2026, 10, 20) + timedelta(days=day_index)
        raw = CmeRawFile(
            id=str(uuid4()),
            source="cme",
            section="PG64",
            raw_path="fixture.pdf",
            sha256=str(day_index + 1) * 64,
            report_date=day.isoformat(),
            bytes=1,
            retrieved_at=NOW,
        )
        session.add(raw)
        session.flush()
        batch = LoadBatch(
            dataset="cme-options",
            source_cursor=raw.id,
            transform_version="fixture.v1",
            status="loaded",
            quality_status="FINAL",
            audit_task_run_id="fixture",
            audit_task_step_id="ingest",
            as_of=NOW,
        )
        session.add(batch)
        session.flush()
        rows = []
        facts = []
        for expiry in ("DEC26", "JAN27"):
            for strike in range(3600, 4801, 50):
                for side in ("CALL", "PUT"):
                    row = dict(
                        trade_date=day.isoformat(),
                        report_date=day.isoformat(),
                        product_code="OG",
                        expiry=expiry,
                        strike=strike,
                        option_type=side,
                        settlement=black76_price(4200, strike, 0.25, 0.2, side),
                        delta=0.4,
                        open_interest=(5000 if strike == 4200 else 100 + strike % 150) + day_index * 3,
                        oi_change=10,
                        total_volume=100,
                        block_volume=0,
                        pnt_volume=5,
                        globex_volume=95,
                        outcry_volume=0,
                        exercises=0,
                        pt_change=0.1,
                        version_type="FINAL",
                    )
                    fact = CmeOptionFact(
                        source_id=source.id,
                        batch_id=batch.id,
                        source_raw_id=raw.id,
                        raw_sha256=raw.sha256,
                        retrieved_at=NOW,
                        as_of=NOW,
                        parse_status="FINAL",
                        quality_status="FINAL",
                        trade_date=day,
                        report_date=day,
                        product_code="OG",
                        underlying="GC",
                        expiry=expiry,
                        strike=strike,
                        option_type=side,
                        settlement=row["settlement"],
                        delta=row["delta"],
                        open_interest=row["open_interest"],
                        oi_change=10,
                        total_volume=100,
                        block_volume=0,
                        pnt_volume=5,
                        globex_volume=95,
                        outcry_volume=0,
                        exercises=0,
                        pt_change=0.1,
                        version_type="FINAL",
                        version_sha256=str(day_index + 1) * 64,
                        source_record_id=f"{expiry}:{strike}:{side}",
                        source_page=64,
                    )
                    session.add(fact)
                    facts.append(fact)
                    rows.append(row)
        session.flush()
        for row, fact in zip(rows, facts):
            row.update(
                warehouse_fact_id=fact.id,
                batch_id=batch.id,
                source_record_id=fact.source_record_id,
                version_sha256=fact.version_sha256,
                source_raw_id=raw.id,
                raw_sha256=raw.sha256,
            )
        history[day.isoformat()] = rows
        facts_by_date[day.isoformat()] = facts
    current = history[max(history)]
    previous = [dict(row, open_interest=row["open_interest"] - 1) for row in current]
    snapshot = build_options_snapshot(
        current,
        trade_date=max(history),
        user_f=4200,
        report_p0=4190,
        data_source_status="FINAL",
        expiry_selection=select_expiry_window(current, trade_date=max(history)).to_dict(),
        reconciliation=reconcile_cme_versions(previous, current, report_date=max(history), product="OG"),
    )
    snapshot = dataclasses.replace(snapshot, calibration=calibrate_walls(history, current_trade_date=max(history)))
    return snapshot, history, facts_by_date


def stable_object(result):
    return normalize_node("structure", result)


def test_full_structure_and_all_twenty_decisions_roundtrip(pg):
    engine, _ = pg
    with Session(engine) as session:
        snapshot, history, facts = seed(session)
        current = history[snapshot.trade_date]
        record = persist_structure_result(
            session, snapshot, input_rows=current, history_rows=history, quality_status="pass"
        )
        result_id = record.id
        assert record.quality_status == "fail"  # A symmetric all-zero grid cannot establish a flip.
        count = len(snapshot.full_chain_scored_walls)
        assert count > 20
        decision_ids = []
        for lookback in range(1, 21):
            decision = build_options_decision(
                snapshot_to_dict(snapshot),
                current_rows=current,
                previous_rows=history["2026-10-21"],
                previous_snapshot=None,
                history_rows_by_date=history,
                lookback_days=lookback,
            )
            version = persist_decision_result(
                session, decision, structure_result_id=result_id, history_rows=history, lookback_days=lookback
            )
            decision_ids.append(version.id)
        assert len(set(decision_ids)) == 20
        session.commit()
    with Session(engine) as session:
        restored = get_structure_object(session, result_id)
        assert stable_object(restored) == stable_object(snapshot)
        assert len(restored.exposures) == len(snapshot.exposures) == 100
        assert len(restored.full_chain_scored_walls) == count
        aggregate = get_structure_result(session, result_id)["gex"]["netgex_aggregate"]
        assert aggregate["gamma_zero"]["price"] is None
        assert aggregate["net_gex"] == 0
        assert aggregate["net_gex_direction"] == "neutral"
        assert restored.netgex.gamma_zero is None
        for lookback, decision_id in enumerate(decision_ids, 1):
            dto = get_decision_result(session, decision_id)
            assert dto["meta"]["lookback_days"] == lookback
            assert dto["intraday_strategy"]["status"] == "unavailable"
            assert dto["price_context"]["live_p0"] is None
            expected = build_options_decision(
                snapshot_to_dict(snapshot),
                current_rows=current,
                previous_rows=history["2026-10-21"],
                previous_snapshot=None,
                history_rows_by_date=history,
                lookback_days=lookback,
            )
            assert normalize_node("decision", _report_only_decision(dto)) == normalize_node(
                "decision", _report_only_decision(expected)
            )
        assert session.scalar(select(func.count()).select_from(CmeResultInput)) > 100


def test_hash_idempotence_live_exclusion_conflict_and_numeric(pg):
    engine, _ = pg
    with Session(engine) as session:
        snapshot, history, _ = seed(session, days=1)
        first = persist_structure_result(session, snapshot, input_rows=history[snapshot.trade_date])
        later = dataclasses.replace(
            snapshot,
            generated_at=(NOW + timedelta(hours=2)).isoformat(),
            live_p0=9999,
            live_p0_source="run-random",
            live_p0_timestamp=NOW.isoformat(),
            live_p0_warnings=["new observation"],
            input_snapshot_ids={"run_id": str(uuid4())},
            feature_revision="run-new",
        )
        again = persist_structure_result(session, later, input_rows=history[snapshot.trade_date])
        assert again.id == first.id
        # Equivalent facts with other storage/row IDs, path and availability
        # times keep their stable business input identity.
        originals = list(session.scalars(select(CmeOptionFact).order_by(CmeOptionFact.id)))
        clones = []
        for original in reversed(originals):
            values = {
                column.name: getattr(original, column.name)
                for column in CmeOptionFact.__table__.columns
                if column.name != "id"
            }
            values.update(
                version_sha256="f" * 64,
                source_record_id=str(uuid4()),
                raw_path="/new/import/location.pdf",
                retrieved_at=NOW + timedelta(hours=1),
                as_of=NOW + timedelta(hours=2),
            )
            clone = CmeOptionFact(**values)
            session.add(clone)
            clones.append(clone)
        session.flush()
        assert [row.id for row in clones] == sorted(row.id for row in clones)
        assert [(row.expiry, row.strike, row.option_type) for row in clones] == [
            (row.expiry, row.strike, row.option_type) for row in reversed(originals)
        ]
        third = persist_structure_result(session, later, input_rows=clones)
        assert third.id == first.id and third.input_set_hash == first.input_set_hash
        referenced = persist_structure_result(
            session, snapshot, input_rows=history[snapshot.trade_date], reference_rows=originals
        )
        assert referenced.id != first.id and referenced.input_set_hash != first.input_set_hash
        assert session.scalar(
            select(func.count())
            .select_from(CmeResultInput)
            .where(CmeResultInput.result_id == referenced.id, CmeResultInput.role == "reference")
        ) == len(originals)
        changed = dataclasses.replace(
            snapshot, netgex=dataclasses.replace(snapshot.netgex, gamma_zero=(snapshot.netgex.gamma_zero or 4200) + 1)
        )
        with pytest.raises(CmeResultConflict):
            persist_structure_result(session, changed, input_rows=history[snapshot.trade_date])
        assert finite_decimal("0.123456789123456789", "gamma") == Decimal("0.123456789123456789")
        for invalid in ("NaN", "Infinity", "-Infinity", "1e200"):
            with pytest.raises(CmeResultShapeError):
                finite_decimal(invalid)
        session.rollback()


def test_database_immutability_cross_owner_and_outer_rollback(pg):
    engine, _ = pg
    with Session(engine) as session:
        snapshot, history, _ = seed(session, days=1)
        record = persist_structure_result(session, snapshot, input_rows=history[snapshot.trade_date])
        result_id = record.id
        session.commit()
    with engine.begin() as connection:
        with pytest.raises(IntegrityError):
            with connection.begin_nested():
                connection.execute(
                    text("UPDATE cme_result_version SET status='available' WHERE id=:id"), {"id": result_id}
                )
    with Session(engine) as session:
        model = CmeContract
        owner = session.scalar(
            select(CME_RESULT_NODE_MODELS["structure__exposures"]).where(
                CME_RESULT_NODE_MODELS["structure__exposures"].result_id == result_id
            )
        )
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                session.execute(
                    model.__table__.insert().values(
                        id=str(uuid4()),
                        result_id=result_id,
                        parent_id=owner.parent_id,
                        exposure_ordinal=999,
                        document={"version": 1},
                    )
                )
        snapshot = get_structure_object(session, result_id)
        before = session.scalar(select(func.count()).select_from(CmeResultVersion))
        row = persist_structure_result(session, dataclasses.replace(snapshot, report_p0=4180, p0=4180), input_rows=[])
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                session.execute(
                    model.__table__.insert().values(
                        id=str(uuid4()),
                        result_id=row.id,
                        parent_id=owner.parent_id,
                        exposure_ordinal=1000,
                        document={"version": 1},
                    )
                )
        session.rollback()
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CmeResultVersion)) == before
        assert session.get(CmeResultVersion, row.id) is None


def test_schema_has_named_numeric_columns_and_real_input_fks(pg):
    engine, _ = pg
    inspector = inspect(engine)
    exposure = CME_RESULT_NODE_MODELS["structure__exposures"].__table__
    assert "f_gamma" in exposure.c and "f_vega_exposure_1vol" in exposure.c
    assert exposure.c.f_gamma.type.scale == 18
    assert len(CME_RESULT_TABLES) == 12
    assert {"f_normalized_settlement", "f_normalized_delta_raw", "normalized_ordinal", "exposure_ordinal"} <= set(exposure.c.keys())
    assert "cme_result_structure_normalized_rows" not in inspector.get_table_names()
    names = {fk["referred_table"] for fk in inspector.get_foreign_keys("cme_result_input")}
    assert {"dwh_fact_cme_option", "dwh_load_batch", "cme_selected_evidence_binding"} <= names
    tables = set(inspector.get_table_names())
    assert all(table.name in tables for table in CmeResultBase.metadata.tables.values())


def test_total_evidence_edition_changes_business_identity(pg):
    from tests.database.test_cme_evidence_foundation import seed as evidence_seed, bind
    from database.queries.cme_evidence import persist_parse_evidence, bind_selected_evidence, reconcile_binding
    from database.models.cme_results import CmeResultValidation

    engine, _ = pg
    with Session(engine) as session:
        raw, batch, fact, header, totals, coverage = evidence_seed(session)
        first_evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
        first_binding = bind(session, batch, fact, first_evidence)
        reconcile_binding(session, binding_id=first_binding.id)
        row = {column.name: getattr(fact, column.name) for column in CmeOptionFact.__table__.columns}
        row.update(
            trade_date=fact.trade_date.isoformat(), report_date=fact.report_date.isoformat(), warehouse_fact_id=fact.id
        )
        snapshot = build_options_snapshot(
            [row], trade_date=fact.trade_date.isoformat(), user_f=4000, report_p0=4000, data_source_status="FINAL"
        )
        first = persist_structure_result(
            session,
            snapshot,
            input_rows=[row],
            source_bindings={fact.trade_date.isoformat(): first_binding},
            quality_status="pass",
        )
        second_totals = [
            dict(item, observed_value=999) if item["field_code"] == "open_interest" else dict(item) for item in totals
        ]
        second_evidence = persist_parse_evidence(
            session, header=dict(header, edition_fingerprint="b" * 64), totals=second_totals, coverage=coverage
        )
        second_binding = bind_selected_evidence(
            session,
            evidence_id=second_evidence.id,
            selected_receipt_id=batch.id,
            expected_generation=1,
            fact_locations={fact.id: (64, "DETAIL-1")},
            input_known_at=NOW,
        )
        reconcile_binding(session, binding_id=second_binding.id)
        second = persist_structure_result(
            session,
            snapshot,
            input_rows=[row],
            source_bindings={fact.trade_date.isoformat(): second_binding},
            quality_status="pass",
        )
        assert first.id != second.id and first.identity_hash != second.identity_hash
        assert second.quality_status == "fail"
        source_checks = list(
            session.scalars(
                select(CmeResultValidation).where(CmeResultValidation.check_code == "official_total_evidence")
            )
        )
        assert {check.outcome for check in source_checks} == {"pass", "fail"}


def test_input_reference_role_ordinals_continue_across_history_dates_without_reordering(pg):
    from apps.analysis.options.persistence import _input_refs

    engine, _ = pg
    with Session(engine) as session:
        snapshot, _, facts = seed(session)
        current = facts[snapshot.trade_date]
        reference = [row for day in sorted(facts)[:2] for row in facts[day][:2]]
        original = _input_refs(session, current, facts, None, reference)
        reordered = _input_refs(
            session,
            list(reversed(current)),
            {day: list(reversed(facts[day])) for day in reversed(facts)},
            None,
            list(reversed(reference)),
        )
        assert reordered == original
        history = [row for day in sorted(facts) for row in facts[day]]
        expected = [
            (role, ordinal, row.id)
            for role, rows in (("current", current), ("history", history), ("reference", reference))
            for ordinal, row in enumerate(rows)
        ]
        assert [(ref["role"], ref["ordinal"], ref["warehouse_fact_id"]) for ref in original[0]] == expected
