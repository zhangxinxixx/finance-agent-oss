"""Scoped business inputs preserve full source evidence and legacy identity."""

from dataclasses import replace

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from apps.analysis.options.decision import build_options_decision
from apps.analysis.options.persistence import (
    _input_refs,
    get_structure_result,
    persist_decision_result,
    persist_structure_result,
    prepare_cme_inputs,
)
from apps.analysis.options.snapshot import build_options_snapshot, snapshot_to_dict
from database.queries.cme import ingest_cme_parse_result
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.parsers.cme import pdf_parser
from apps.features.options.black76 import black76_price
from apps.features.options.selection import select_nearest_two_expiries
from database.models.cme_evidence import (
    CmeSelectedEvidenceBinding,
    CmeSelectedEvidenceFact,
    CmeSourceSelectionGuard,
    CmeTotalCheck,
)
from database.models.cme_publication import CmePublicationEvent
from database.models.cme_results import CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.queries.cme_evidence import SourceSelectionConflict
from database.queries.cme_publication import PublicationBlocked, SourceExpectation, publish_page, publish_structure
from database.queries.cme_results import (
    CmeResultShapeError,
    NEAREST_TWO_STRUCTURE_ALGORITHM,
    NEAREST_TWO_DECISION_ALGORITHM,
    result_expiry_scope,
    persist_result,
    canonical_hash,
)
from database.models.warehouse_sources import CmeOptionFact
from tests.data_layer.test_cme_evidence_ingestion import Document
from tests.database.test_cme_results import pg as result_pg

pg = result_pg


def source(db, monkeypatch, tmp_path, *, expiries=("DEC26", "JAN27", "FEB27"), bad_total=None, omit_total=None):
    words, y = [], 130
    for expiry in expiries:
        for side in ("CALL", "PUT"):
            words += [(10, y, "OG"), (30, y, side), (10, y + 20, expiry)]
            y += 40
            total = 0
            for strike in (4000, 4200, 4400):
                oi = 1000 if (side == "CALL" and strike == 4400) or (side == "PUT" and strike == 4000) else 100
                total += oi
                settlement = black76_price(4200, strike, 0.2, 0.2, side)
                words += [
                    (10, y, str(strike)),
                    (330, y, str(settlement)),
                    (400, y, ".5"),
                    (460, y, "0"),
                    (490, y, "3"),
                    (520, y, "2"),
                    (545, y, str(oi)),
                    (565, y, "-"),
                    (580, y, "2"),
                ]
                y += 20
            if omit_total != (expiry, side):
                words += [
                    (10, y, "TOTAL"),
                    (460, y, "0"),
                    (490, y, "9"),
                    (520, y, "6"),
                    (545, y, str(total + int(bad_total == expiry))),
                    (565, y, "-"),
                    (580, y, "6"),
                ]
            y += 30
    path = tmp_path / "nearest-source.pdf"
    path.write_bytes(repr((expiries, bad_total, omit_total)).encode())
    monkeypatch.setattr(pdf_parser.fitz, "open", lambda _: Document(words, "FINAL"))
    parsed = pdf_parser.parse_pg64_pdf(path)
    loaded = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=parsed)
    db.commit()
    load_source_warehouse(db, "cme-options", record_ids=[loaded.raw_file_id], dry_run=False)
    db.commit()
    facts = list(db.scalars(select(CmeOptionFact).order_by(CmeOptionFact.id)))
    rows = [
        {
            **{column.name: getattr(fact, column.name) for column in CmeOptionFact.__table__.c},
            "warehouse_fact_id": fact.id,
            "trade_date": fact.trade_date.isoformat(),
            "report_date": fact.report_date.isoformat(),
        }
        for fact in facts
    ]
    binding = db.scalar(select(CmeSelectedEvidenceBinding))
    day = rows[0]["trade_date"]
    selection = select_nearest_two_expiries(rows, trade_date=day)
    selected = [row for row in rows if row["expiry"] in selection.selected_expiries]
    result = build_options_snapshot(
        selected,
        expiries=selection.selected_expiries,
        trade_date=day,
        user_f=4200,
        report_p0=4200,
        data_source_status="FINAL",
        expiry_selection=selection.to_dict(),
    )
    return result, selected, {day: binding}, rows


def prepared(db, result, rows, bindings):
    return prepare_cme_inputs(
        db,
        current_rows=rows,
        history_rows={result.trade_date: rows},
        source_bindings=bindings,
        selected_expiries=result.expiries,
    )


def persist_scoped(db, result, rows, bindings, cache):
    return persist_structure_result(
        db,
        result,
        input_rows=rows,
        history_rows={result.trade_date: rows},
        source_bindings=bindings,
        prepared_inputs=cache,
        algorithm_version=NEAREST_TWO_STRUCTURE_ALGORITHM,
        quality_status="pass",
    )


def variants(db, result, rows, bindings, cache, structure):
    identities = []
    for lookback in range(1, 21):
        dto = build_options_decision(
            snapshot_to_dict(result),
            current_rows=rows,
            history_rows_by_date={result.trade_date: rows},
            lookback_days=lookback,
        )
        identities.append(
            persist_decision_result(
                db,
                dto,
                structure_result_id=structure.id,
                history_rows={result.trade_date: rows},
                source_bindings=bindings,
                prepared_inputs=cache,
                algorithm_version=NEAREST_TWO_DECISION_ALGORITHM,
                lookback_days=lookback,
                quality_status="pass",
            ).id
        )
    return identities


def expectations(db):
    guard = db.scalar(select(CmeSourceSelectionGuard))
    return [
        SourceExpectation(guard.product_code, guard.trade_date, guard.source_generation, guard.selected_fingerprint)
    ]


def test_full_parent_binding_scoped_structure_twenty_decisions_and_legacy_replay(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        result, rows, bindings, all_rows = source(db, monkeypatch, tmp_path)
        legacy = persist_structure_result(
            db, result, input_rows=all_rows, source_bindings=bindings, quality_status="pass"
        )
        legacy_id, legacy_hashes = legacy.id, (legacy.identity_hash, legacy.content_hash, legacy.parameter_hash)
        cache = prepared(db, result, rows, bindings)
        reads = []

        def capture(connection, cursor, statement, parameters, context, many):
            if statement.lstrip().upper().startswith("SELECT") and "dwh_fact_cme_option" in statement:
                reads.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            structure = persist_scoped(db, result, rows, bindings, cache)
            decisions = variants(db, result, rows, bindings, cache, structure)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(reads) < 5  # shared prepared inputs, not one source reload per variant
        assert structure.quality_status == "pass"
        assert result_expiry_scope(db, structure) == ("DEC26", "JAN27")
        assert structure.id != legacy_id and structure.input_set_hash != legacy.input_set_hash
        assert len(decisions) == 20
        for identity in (structure.id, *decisions):
            refs = list(db.scalars(select(CmeResultInput).where(CmeResultInput.result_id == identity)))
            assert {cache.facts[ref.warehouse_fact_id].expiry for ref in refs} == {"DEC26", "JAN27"}
            checks = list(
                db.scalars(
                    select(CmeTotalCheck)
                    .join(CmeResultCheckRef, CmeResultCheckRef.total_check_id == CmeTotalCheck.id)
                    .where(CmeResultCheckRef.result_id == identity)
                )
            )
            assert len(checks) == 20 and {check.expiry for check in checks} == {"DEC26", "JAN27"}
        binding = next(iter(bindings.values()))
        assert binding.fact_count == 18
        assert db.scalar(select(func.count()).select_from(CmeSelectedEvidenceFact)) == 18
        assert db.scalar(select(func.count()).select_from(CmeTotalCheck)) == 30
        events = publish_page(
            db,
            structure_result_id=structure.id,
            decision_result_ids=decisions,
            source_expectations=expectations(db),
            request_key="nearest-page",
        )
        assert len(events) == 21
        # The low-level immutable writer is deliberately not a publication
        # authority. Publisher must independently reject forged scope coverage.
        refs, _, check_groups, _, _ = _input_refs(
            db, rows, {result.trade_date: rows}, bindings, selected_expiries=result.expiries, prepared_inputs=cache
        )
        check_ids = sorted(
            {check.id for group in check_groups.values() for check in group if check.expiry in result.expiries}
        )
        header = {
            column.name: getattr(structure, column.name)
            for column in CmeResultVersion.__table__.c
            if column.name not in {"id", "content_hash", "persisted_at", "created_transaction_id"}
        }
        forged_cases = (
            (refs[:-1], check_ids, "membership"),
            (
                refs,
                [
                    check.id
                    for group in check_groups.values()
                    for check in group
                    if check.expiry in result.expiries and not (check.expiry == "JAN27" and check.side == "PUT")
                ],
                "coverage",
            ),
        )
        for inputs, selected_checks, message in forged_cases:
            forged = persist_result(
                db,
                header=dict(header, identity_hash=canonical_hash(message)),
                payload=result,
                inputs=inputs,
                checks=selected_checks,
            )
            with pytest.raises(PublicationBlocked, match=message):
                publish_structure(
                    db, result_id=forged.id, source_expectations=expectations(db), request_key="forged-" + message
                )
        db.commit()
        replay = persist_structure_result(
            db, result, input_rows=all_rows, source_bindings=bindings, quality_status="pass"
        )
        assert replay.id == legacy_id
        assert (replay.identity_hash, replay.content_hash, replay.parameter_hash) == legacy_hashes
        assert get_structure_result(db, structure.id)["trade_date"] == result.trade_date


def test_projection_and_prepared_cache_reject_partial_or_cross_scope_inputs(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        result, rows, bindings, all_rows = source(db, monkeypatch, tmp_path)
        cache = prepared(db, result, rows, bindings)
        for changed in (rows[:-1], [row for row in rows if row["option_type"] == "CALL"]):
            with pytest.raises(CmeResultShapeError, match="exactly cover"):
                _input_refs(db, changed, {}, bindings, selected_expiries=result.expiries, prepared_inputs=cache)
        forged = [dict(rows[0], open_interest=999999), *rows[1:]]
        with pytest.raises(CmeResultShapeError, match="financial field"):
            _input_refs(db, forged, {}, bindings, selected_expiries=result.expiries, prepared_inputs=cache)
        with pytest.raises(CmeResultShapeError, match="scope"):
            _input_refs(db, all_rows, {}, bindings, selected_expiries=result.expiries, prepared_inputs=cache)
        with pytest.raises(CmeResultShapeError, match="nearest eligible"):
            prepare_cme_inputs(
                db,
                current_rows=[row for row in all_rows if row["expiry"] != "DEC26"],
                history_rows={},
                source_bindings=bindings,
                selected_expiries=("JAN27", "FEB27"),
            )
        with db.begin_nested(), pytest.raises(CmeResultShapeError, match="transaction"):
            _input_refs(db, rows, {}, bindings, selected_expiries=result.expiries, prepared_inputs=cache)
        with Session(engine) as other, pytest.raises(CmeResultShapeError, match="session"):
            _input_refs(other, rows, {}, bindings, selected_expiries=result.expiries, prepared_inputs=cache)
        with pytest.raises(CmeResultShapeError, match="expiry scope"):
            _input_refs(db, rows, {}, bindings, selected_expiries=("DEC26",), prepared_inputs=cache)
        db.commit()
        with pytest.raises(CmeResultShapeError, match="transaction"):
            _input_refs(db, rows, {}, bindings, selected_expiries=result.expiries, prepared_inputs=cache)


@pytest.mark.parametrize("bad_total,omit_total,quality", [("FEB27", None, "fail"), (None, ("JAN27", "PUT"), "unknown")])
def test_parent_or_selected_total_failure_retains_twenty_one_audit_results_and_blocks_publication(
    pg,
    monkeypatch,
    tmp_path,
    bad_total,
    omit_total,
    quality,
):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        result, rows, bindings, _ = source(db, monkeypatch, tmp_path, bad_total=bad_total, omit_total=omit_total)
        cache = prepared(db, result, rows, bindings)
        structure = persist_scoped(db, result, rows, bindings, cache)
        ids = variants(db, result, rows, bindings, cache, structure)
        assert structure.quality_status == quality
        assert {db.get(CmeResultVersion, identity).quality_status for identity in ids} == {quality}
        with pytest.raises((PublicationBlocked, SourceSelectionConflict)):
            publish_page(
                db,
                structure_result_id=structure.id,
                decision_result_ids=ids,
                source_expectations=expectations(db),
                request_key="unqualified-projection",
            )
        db.commit()
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 21
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0


def test_single_actual_eligible_month_is_explicit_and_publishable(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        result, rows, bindings, _ = source(db, monkeypatch, tmp_path, expiries=("DEC26",))
        cache = prepared(db, result, rows, bindings)
        structure = persist_scoped(db, result, rows, bindings, cache)
        assert result_expiry_scope(db, structure) == ("DEC26",)
        assert structure.quality_status == "pass"
        publish_structure(
            db, result_id=structure.id, source_expectations=expectations(db), request_key="one-real-month"
        )
        with pytest.raises(CmeResultShapeError, match="one or two"):
            persist_scoped(db, replace(result, expiries=[]), rows, bindings, cache)


def test_prepared_old_guard_cannot_hide_a_source_change_before_publication(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        result, rows, bindings, _ = source(db, monkeypatch, tmp_path)
        cache = prepared(db, result, rows, bindings)
        frozen_sources = expectations(db)
        with Session(engine) as writer, writer.begin():
            guard = writer.scalar(select(CmeSourceSelectionGuard).with_for_update())
            guard.source_generation += 1
            guard.selected_fingerprint = "f" * 64
            guard.status = "pending"
        structure = persist_scoped(db, result, rows, bindings, cache)
        assert structure.quality_status == "pass"
        with pytest.raises(SourceSelectionConflict, match="generation/fingerprint changed"):
            publish_structure(
                db, result_id=structure.id, source_expectations=frozen_sources, request_key="stale-prepared-guard"
            )
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
        db.rollback()
