"""Continuous financial values and preservation on refused compact downgrade."""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import Numeric, select, text
from sqlalchemy.orm import Session

from apps.analysis.options.decision import build_options_decision
from apps.analysis.options.persistence import (
    get_decision_result,
    get_structure_object,
    get_structure_result,
    persist_decision_result,
    persist_structure_result,
)
from apps.analysis.options.snapshot import snapshot_to_dict
from database.migrations.runtime import get_repository_alembic_head
from database.models.cme_results import (
    CME_LEGACY_CONTINUOUS_FIELDS,
    CME_RESULT_NODE_MODELS,
    CME_RESULT_SCHEMAS,
    CME_RESULT_TABLES,
    CmeResultVersion, CmeStructure, CmeExpiry, CmeDecisionExpiry,
)
from database.queries.cme_results import CmeResultShapeError, _scalar, canonical_hash, normalize_node, persist_result
from tests.database.test_cme_publication import result_header
from tests.database.test_cme_results import pg as result_pg, seed

pg = result_pg


def fingerprint_rows(engine):
    with engine.connect() as connection:
        headers = connection.execute(
            text(
                "SELECT id,identity_hash,content_hash,input_set_hash,parameter_hash,persisted_at "
                "FROM cme_result_version ORDER BY id"
            )
        ).all()
        # Compare the same frozen 0016 families before/after additive 0019.
        counts = {
            table.name: connection.scalar(select(text("count(*)")).select_from(table))
            for table in CME_RESULT_TABLES if table.name != "cme_result_expiry_date_source_entry"
        }
    return headers, counts


def decisions(session, snapshot, history, structure_id):
    values = []
    for lookback in range(1, 21):
        dto = build_options_decision(
            snapshot_to_dict(snapshot),
            current_rows=history[snapshot.trade_date],
            history_rows_by_date=history,
            lookback_days=lookback,
        )
        record = persist_decision_result(
            session, dto, structure_result_id=structure_id, history_rows=history, lookback_days=lookback
        )
        values.append((dto, lookback, record.id))
    return values


def test_contract_types_and_integral_canonical_compatibility_are_explicit():
    for (node, field), kind in CME_LEGACY_CONTINUOUS_FIELDS.items():
        spec = CME_RESULT_SCHEMAS[node]
        if node == "structure":
            column = CmeStructure.__table__.c["f_" + field]
        elif node in {"structure__forward_by_expiry", "structure__gex_summary_by_expiry"}:
            column = CmeExpiry.__table__.c["f_" + node.removeprefix("structure__") + "_" + field]
        elif node == "decision__price_context__model_f":
            column = CmeDecisionExpiry.__table__.c["f_price_context_model_f_" + field]
        else:
            column = CmeStructure.__table__.c["f_" + node.removeprefix("structure__").replace("__", "_") + "_" + field]
        assert isinstance(column.type, Numeric)
        assert (column.type.precision, column.type.scale) == (24, 8 if kind == "price" else 12)
        payload = {"DEC26": {field: 4200.25}} if spec["kind"] == "map" else {field: 4200.25}
        normalized = normalize_node(node, payload)
        assert canonical_hash(normalized) != canonical_hash(
            {"DEC26": {field: 4200}} if spec["kind"] == "map" else {field: 4200}
        )
        integral = {"DEC26": {field: 4200}} if spec["kind"] == "map" else {field: 4200}
        assert canonical_hash(normalize_node(node, integral)) == canonical_hash(integral)
    assert _scalar(Decimal("0.123456785"), "price") == Decimal("0.12345678")
    assert _scalar(Decimal("0.123456795"), "price") == Decimal("0.12345680")
    assert _scalar(Decimal("0.1234567890125"), "ratio") == Decimal("0.123456789012")
    assert _scalar(Decimal("0.1234567890135"), "ratio") == Decimal("0.123456789014")
    for bad in (Decimal("1.0000000000001"), Decimal("0.9999999999999"), "NaN", "Infinity", True, 2**63, -(2**63) - 1):
        with pytest.raises(CmeResultShapeError):
            _scalar(bad, "int")
    assert _scalar(-(2**63), "int") == -(2**63)


def test_fractional_structure_and_twenty_decisions_roundtrip_without_integer_truncation(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session:
        snapshot, history, _ = seed(session, days=1)
        selection = dict(snapshot.expiry_selection, open_interest_coverage=0.25)
        selection["coverage"] = dict(selection["coverage"], open_interest=0.25)
        snapshot = dataclasses.replace(
            snapshot,
            p0=4190.125,
            report_p0=4190.125,
            forward_price=4200.25,
            forward_by_expiry={key: dict(value, f_value=4200.25) for key, value in snapshot.forward_by_expiry.items()},
            gex_summary_by_expiry={
                key: dict(value, f_value=4200.25) for key, value in snapshot.gex_summary_by_expiry.items()
            },
            expiry_selection=selection,
            oi_gamma_concentration_zone=dict(snapshot.oi_gamma_concentration_zone, lower=3997.5, upper=4007.5),
        )
        record = persist_structure_result(session, snapshot, input_rows=history[snapshot.trade_date])
        variants = decisions(session, snapshot, history, record.id)
        session.commit()
        expected = normalize_node("structure", snapshot)
        assert normalize_node("structure", get_structure_object(session, record.id)) == expected
        stored = session.scalar(select(CME_RESULT_NODE_MODELS["structure"]))
        assert stored.f_forward_price == Decimal("4200.25000000")
        assert stored.f_p0 == stored.f_report_p0 == Decimal("4190.12500000")
        zone = session.scalar(select(CmeStructure))
        assert (zone.f_oi_gamma_concentration_zone_lower, zone.f_oi_gamma_concentration_zone_upper) == (Decimal("3997.5"), Decimal("4007.5"))
        for _, lookback, identity in variants:
            dto = get_decision_result(session, identity)
            assert dto["meta"]["lookback_days"] == lookback
            assert dto["price_context"]["report_p0"] == 4190.125
            assert {value["f_value"] for value in dto["price_context"]["model_f"].values()} == {4200.25}
        assert len(variants) == 20
        assert get_structure_result(session, record.id)["parameters"]["f_value"] == 4200.25


def minimal_header():
    record = result_header()
    return {
        column.name: getattr(record, column.name)
        for column in CmeResultVersion.__table__.c
        if column.name not in {"id", "persisted_at", "created_transaction_id"}
        and getattr(record, column.name) is not None
    }


def test_fractional_downgrade_refuses_loss_and_preserves_result_hashes(pg):
    engine, config = pg
    with Session(engine) as session:
        persist_result(session, header=minimal_header(), payload={"p0": 4200.25})
        session.commit()
    before = fingerprint_rows(engine)
    with pytest.raises(RuntimeError, match="populated CME"):
        command.downgrade(config, "20261024_0015")
    assert fingerprint_rows(engine) == before
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == get_repository_alembic_head()
        assert connection.scalar(text("SELECT f_p0 FROM cme_result_structure")) == Decimal("4200.25")


def test_integer_strike_spacing_produces_fractional_concentration_price_bounds():
    from types import SimpleNamespace
    from apps.features.options.semantics import build_oi_gamma_concentration_zone

    metrics = [
        SimpleNamespace(strike=strike, expiry="DEC26", call_oi=10, put_oi=5, call_gex=1, put_gex=2)
        for strike in (4000, 4005)
    ]
    zone = build_oi_gamma_concentration_zone(metrics, selected_expiries=["DEC26"])
    assert (zone["lower"], zone["upper"]) == (3997.5, 4007.5)
    normalized = normalize_node("structure__oi_gamma_concentration_zone", zone)
    assert (normalized["lower"], normalized["upper"]) == (Decimal("3997.5"), Decimal("4007.5"))
