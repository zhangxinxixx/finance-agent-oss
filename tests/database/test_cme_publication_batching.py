"""Publication batching preserves exact per-result/role evidence on disposable PG."""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models.cme_evidence import FIELDS, CmeSelectedEvidenceFact
from database.models.cme_publication import CmePublicationEvent
from database.models.cme_results import CmeResultCheckRef, CmeResultInput
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_evidence import (
    SourceSelectionConflict, advance_source_guard, bind_selected_evidence, persist_parse_evidence,
    reconcile_binding, selection_fingerprint, source_selection_fingerprint,
)
from database.queries.cme_publication import PublicationBlocked, SourceExpectation, _validate_inputs, publish_page
from tests.database.test_cme_evidence_foundation import NOW, REPORT, TRADE, pg as evidence_pg, seed
from tests.database.test_cme_publication import result_header

pg = evidence_pg


def source(session, offset, *, count=2, failed=False):
    raw, batch, first, header, totals, coverage = seed(session, chr(ord("a") + offset))
    day, report = TRADE - timedelta(days=offset), REPORT - timedelta(days=offset)
    raw.report_date = report.isoformat()
    first.trade_date, first.report_date = day, report
    facts = [first]
    for index in range(1, count):
        values = {column.name: getattr(first, column.name) for column in CmeOptionFact.__table__.c
                  if column.name not in {"id", "created_at", "updated_at", "loaded_at"}}
        fact = CmeOptionFact(**dict(values, source_record_id=f"row-{index + 1}", strike=4000 + index * 50))
        session.add(fact)
        facts.append(fact)
    batch.processed = batch.inserted = count
    session.flush()
    header.update(trade_date=day, report_date=report, expected_rows=count, parsed_rows=count)
    for row in totals:
        row["observed_value"] = sum(getattr(fact, row["field_code"]) for fact in facts)
        if failed and row["field_code"] == "open_interest":
            row["observed_value"] += 1
    coverage = [dict(row, strike=fact.strike, row_locator=f"DETAIL-{index + 1}")
                for index, fact in enumerate(facts) for row in coverage]
    evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
    fingerprint = source_selection_fingerprint(facts, batch, evidence, qualification_status="qualified")
    advance_source_guard(session, product_code="OG", trade_date=day, expected_generation=0,
                         expected_fingerprint=None, selected_report_date=report, selected_receipt_id=batch.id,
                         selected_fingerprint=fingerprint, status="pending")
    binding = bind_selected_evidence(session, evidence_id=evidence.id, selected_receipt_id=batch.id,
        expected_generation=1, expected_guard_fingerprint=fingerprint,
        fact_locations={fact.id: (64, f"DETAIL-{index + 1}") for index, fact in enumerate(facts)}, input_known_at=NOW)
    checks = reconcile_binding(session, binding_id=binding.id)
    refs = [dict(warehouse_fact_id=fact.id, batch_id=fact.batch_id, source_record_id=fact.source_record_id,
        version_sha256=fact.version_sha256, source_raw_id=fact.source_raw_id, raw_sha256=fact.raw_sha256,
        product_code=fact.product_code, trade_date=day, report_date=report, phase=fact.version_type,
        input_known_at=NOW, source_generation=1, selection_fingerprint=selection_fingerprint(facts),
        guard_fingerprint=fingerprint, binding_id=binding.id) for fact in facts]
    return refs, checks, SourceExpectation("OG", day, 1, fingerprint)


def materialize(session, *, days=1, count=2, defect=None):
    selected = [source(session, offset, count=count, failed=defect == "failed_history" and offset == 1)
                for offset in range(days)]
    structure = result_header()
    variants = [result_header(variant=lookback, structure_id=structure.id) for lookback in range(1, 21)]
    session.add_all([structure, *variants])
    session.flush()
    for result in [structure, *variants]:
        # Current bulletin deliberately also occurs as history: every role must
        # have complete membership, not a union across roles or other variants.
        groups = [("current", *selected[0])] + [("history", *item) for item in selected]
        ordinals = {"current": 0, "history": 0}
        for role, refs, checks, _source in groups:
            for index, ref in enumerate(refs):
                values = dict(ref)
                target = result is variants[-1] and role == "history" and _source.trade_date != TRADE
                if target and defect == "missing_member" and index == 1:
                    continue
                if target and index == 0:
                    if defect == "forged_lineage":
                        values["source_record_id"] = "forged-row"
                    elif defect == "missing_binding":
                        values["binding_id"] = None
                    elif defect == "wrong_guard":
                        values["guard_fingerprint"] = "f" * 64
                session.add(CmeResultInput(result_id=result.id, role=role, ordinal=ordinals[role], **values))
                ordinals[role] += 1
            # A single ref per result/check; the same current/history binding
            # has identical expected five-field groups, not ten-field groups.
        check_ids = {check.id for _refs, checks, _source in selected for check in checks}
        if defect == "missing_check" and result is variants[-1]:
            check_ids.remove(selected[-1][1][0].id)
        for identity in check_ids:
            session.add(CmeResultCheckRef(result_id=result.id, total_check_id=identity))
    session.flush()
    return structure, variants, [item[2] for item in selected]


def test_sql_count_is_constant_for_one_vs_twenty_one_results_and_more_days_facts(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, variants, sources = materialize(session, days=4, count=8)
        counts = []
        for results in ([structure], [structure, *variants]):
            statements = []
            def capture(_connection, _cursor, sql, _parameters, _context, _many):
                statements.append(sql)
            session.expunge_all()  # No ORM identity-map warming may hide row-at-a-time IO.
            event.listen(engine, "before_cursor_execute", capture)
            try:
                _validate_inputs(session, results, sources)
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
            counts.append(len(statements))
        assert counts[0] == counts[1]
        assert counts[1] < len(variants)  # No query per result, binding or member.
        events = publish_page(session, structure_result_id=structure.id,
            decision_result_ids=[variant.id for variant in variants], source_expectations=sources,
            request_key="batch-complete-page")
        assert len(events) == 21
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 21


@pytest.mark.parametrize("defect,message", [
    ("missing_member", "membership"), ("forged_lineage", "lineage"),
    ("missing_binding", "lack exact"), ("missing_check", "coverage is incomplete"),
    ("failed_history", "not all pass"), ("wrong_guard", "frozen source generation"),
])
def test_twentieth_variant_cannot_borrow_membership_checks_or_lineage(pg, defect, message):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, variants, sources = materialize(session, days=2, defect=defect)
        error = SourceSelectionConflict if defect == "wrong_guard" else PublicationBlocked
        with pytest.raises(error, match=message):
            publish_page(session, structure_result_id=structure.id,
                decision_result_ids=[variant.id for variant in variants], source_expectations=sources,
                request_key="reject-" + defect)
        assert session.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0


def test_duplicate_result_input_and_evidence_edge_cannot_be_deduplicated_into_valid_lineage(pg):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as session, session.begin():
        structure, variants, sources = materialize(session)
        row = session.scalar(select(CmeResultInput).where(CmeResultInput.result_id == variants[-1].id))
        values = {column.name: getattr(row, column.name) for column in CmeResultInput.__table__.c}
        with pytest.raises(IntegrityError), session.begin_nested():
            session.execute(CmeResultInput.__table__.insert(), dict(values, id=str(uuid4()), ordinal=99))
        edge = session.scalar(select(CmeSelectedEvidenceFact).where(
            CmeSelectedEvidenceFact.binding_id == row.binding_id))
        values = {column.name: getattr(edge, column.name) for column in CmeSelectedEvidenceFact.__table__.c}
        with pytest.raises(IntegrityError), session.begin_nested():
            session.execute(CmeSelectedEvidenceFact.__table__.insert(), values)
        _validate_inputs(session, [structure, *variants], sources)
        assert len(FIELDS) == 5
