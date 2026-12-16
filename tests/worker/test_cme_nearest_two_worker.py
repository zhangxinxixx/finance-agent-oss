"""Real PDF parser/ETL/worker acceptance of the nearest-two business window.

Only PDF text extraction is synthetic. Whole-edition facts and evidence remain
in PostgreSQL; calculation, all twenty variants, publication and export are real.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import func, select
from tests.helpers.cme_serving import assert_serving_snapshot_matches_typed
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import (
    get_decision_result,
    get_structure_object,
    get_structure_result,
    persist_decision_result,
    persist_structure_result,
)
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.features.options.black76 import black76_price
from apps.parsers.cme import pdf_parser
from apps.worker.pipelines.cme import CmePipelineState, run_cme_step
from database.models.cme_evidence import (
    CmeSelectedEvidenceBinding,
    CmeSelectedEvidenceFact,
    CmeSourceSelectionGuard,
    CmeTotalCheck,
)
from database.models.cme_results import CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme import ingest_cme_parse_result
from database.queries.cme_publication import (
    SourceExpectation,
    head_key_for_result,
    publish_page,
    read_publication,
)
from database.queries.cme_results import (
    NEAREST_TWO_DECISION_ALGORITHM,
    NEAREST_TWO_STRUCTURE_ALGORITHM,
    load_result_inputs,
    result_expiry_scope,
)
from database.queries.cme_serving import get_serving_document
from database.queries.warehouse_cme import get_cme_option_rows
from tests.benchmarks.cme_persistence_probe import verify_membership
from tests.data_layer.test_cme_evidence_ingestion import Document
from tests.database.test_cme_evidence_foundation import pg as evidence_pg

pg = evidence_pg
FOUR_MONTHS = ("DEC26", "JAN27", "MAR27", "JUN27")
NEAREST = FOUR_MONTHS[:2]


def _ingest(db, monkeypatch, root, *, expiries=FOUR_MONTHS, day=22,
            phase="FINAL", revision=0, bad_expiry=None):
    """Put every month through the actual parser, ODS and guarded common ETL."""
    words, y = [], 130
    for expiry in expiries:
        for side in ("CALL", "PUT"):
            words += [(10, y, "OG"), (30, y, side), (10, y + 20, expiry)]
            y += 40
            total = 0
            for strike in (4000, 4200, 4400):
                dominant = (side == "CALL" and strike == 4400) or (side == "PUT" and strike == 4000)
                oi = (1000 if dominant else 100) + revision
                if expiry == expiries[-1]:
                    oi *= 100  # The far month wins any OI ranking by construction.
                total += oi
                settlement = black76_price(4200, strike, .2, .2, side)
                words += [
                    (10, y, str(strike)), (330, y, str(settlement)), (400, y, ".5"),
                    (460, y, "0"), (490, y, "3"), (520, y, "2"),
                    (545, y, str(oi)), (565, y, "-"), (580, y, "2"),
                ]
                y += 20
            words += [
                (10, y, "TOTAL"), (460, y, "0"), (490, y, "9"), (520, y, "6"),
                (545, y, str(total + int(expiry == bad_expiry))), (565, y, "-"), (580, y, "6"),
            ]
            y += 30
    path = root / f"{day}-{phase}-{revision}-{bad_expiry or 'good'}.pdf"
    path.write_bytes(repr((day, phase, revision, expiries, bad_expiry)).encode())

    def document(_):
        doc = Document(words, phase)
        stamp = datetime(2026, 10, day).strftime("%a, %b %d, %Y")
        doc.pages[0].get_text = lambda kind: [] if kind == "words" else f"{stamp} {phase} BULLETIN #1"
        return doc

    monkeypatch.setattr(pdf_parser.fitz, "open", document)
    parsed = pdf_parser.parse_pg64_pdf(path)
    assert len(parsed.detail_rows) == len(expiries) * 6
    loaded = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=parsed)
    db.commit()
    load_source_warehouse(db, "cme-options", record_ids=[loaded.raw_file_id], dry_run=False)
    db.commit()
    assert db.scalar(select(func.count()).select_from(CmeOptionFact).where(
        CmeOptionFact.source_raw_id == loaded.raw_file_id)) == len(expiries) * 6
    return CmePipelineState(parse_result=parsed, ingest_result=loaded)


def _run(db, state, root, name):
    return run_cme_step("option_wall", state, db=db, storage_root=root, run_id=name)


def _assert_window(db, summary, state, *, expected=NEAREST, export_status="succeeded"):
    info = summary["persistence"]
    result = db.get(CmeResultVersion, info["result_id"])
    assert result.algorithm_version == NEAREST_TWO_STRUCTURE_ALGORITHM
    assert result_expiry_scope(db, result) == tuple(expected)
    assert result.quality_status == "pass"
    assert read_publication(db, key=head_key_for_result(result)).result_id == result.id
    snapshot = get_structure_result(db, result.id)
    assert_serving_snapshot_matches_typed(db, result.id, state.snapshot_dict)
    assert snapshot["data_source"]["expiries"] == list(expected)
    assert snapshot["data_source"]["row_count"] == len(expected) * 6
    assert snapshot["expiry_selection"]["selected_expiries"] == list(expected)
    assert snapshot["expiry_selection"]["selection_policy"]["version"] == "expiry_window.nearest_two.v1"
    assert set(snapshot["gex"]["by_expiry"]) == set(expected)
    assert set(snapshot["exposure"]) == set(expected)
    assert summary["export_status"] == export_status
    # Calibration oi_change_by_strike uses typed integer strike keys; JSON
    # necessarily spells object keys as strings. All values remain exact.
    assert json.loads(Path(summary["json_path"]).read_text()) == state.snapshot_dict
    assert Path(summary["md_path"]).is_file()
    assert Path(summary["html_path"]).is_file()
    assert Path(summary["visual_json_path"]).is_file()
    visual = json.loads(Path(summary["visual_json_path"]).read_text())
    assert visual["expiries"] == list(expected)
    for group in ("gex_top_walls", "wall_scores"):
        assert {row["expiry"] for row in visual[group]} <= set(expected)

    ids = [result.id, *info["decision_result_ids"]]
    assert len(set(ids)) == 21
    refs = list(db.scalars(select(CmeResultInput).where(CmeResultInput.result_id.in_(ids))))
    expiry_by_fact = dict(db.execute(select(CmeOptionFact.id, CmeOptionFact.expiry)).all())
    assert refs
    assert {expiry_by_fact[ref.warehouse_fact_id] for ref in refs} == set(expected)
    decisions = [db.get(CmeResultVersion, identity) for identity in info["decision_result_ids"]]
    assert {item.lookback_days for item in decisions} == set(range(1, 21))
    for item in decisions:
        assert item.structure_result_id == result.id
        assert item.algorithm_version == NEAREST_TWO_DECISION_ALGORITHM
        assert result_expiry_scope(db, item) == tuple(expected)
        decision = get_decision_result(db, item.id)
        assert {row["expiry"] for row in decision["oi_by_expiry"]} == set(expected)
        assert decision["price_context"]["live_p0"] is None
    return result, refs, decisions


def _assert_whole_binding(db, refs, expiries):
    for binding_id in {ref.binding_id for ref in refs if ref.binding_id}:
        binding = db.get(CmeSelectedEvidenceBinding, binding_id)
        assert binding.fact_count == len(expiries) * 6
        members = list(db.scalars(select(CmeOptionFact.expiry).join(
            CmeSelectedEvidenceFact, CmeSelectedEvidenceFact.warehouse_fact_id == CmeOptionFact.id
        ).where(CmeSelectedEvidenceFact.binding_id == binding_id)))
        assert len(members) == len(expiries) * 6
        assert set(members) == set(expiries)
        checks = list(db.scalars(select(CmeTotalCheck).where(CmeTotalCheck.binding_id == binding_id)))
        assert {check.expiry for check in checks} == set(expiries)
        assert len(checks) == len(expiries) * 2 * 5
        assert {check.status for check in checks} == {"pass"}


@pytest.mark.parametrize("legacy", [True, False], ids=["0039", "0041"])
def test_producer_stores_each_exact_decision_window_once_on_postgres(pg, monkeypatch, tmp_path, legacy):
    engine, config = pg
    if legacy:
        command.downgrade(config, "20261207_0039")
    with Session(engine) as db:
        for day in (20, 21, 22):
            current = _ingest(db, monkeypatch, tmp_path, day=day)
        summary = _run(db, current, tmp_path, "decision-window-storage")
        structure, _, decisions = _assert_window(db, summary, current)
        ids = [decision.id for decision in decisions]
        physical = db.scalar(select(func.count()).select_from(CmeResultInput)
                             .where(CmeResultInput.result_id.in_(ids)))
        assert physical == (936 if legacy else 84)
        metadata = {row.id: (row.identity_hash, row.content_hash, row.input_set_hash) for row in decisions}
        structure_id = structure.id
    if legacy:
        command.upgrade(config, "head")
    with Session(engine) as db:
        structure = db.get(CmeResultVersion, structure_id)
        decisions = db.scalars(select(CmeResultVersion).where(CmeResultVersion.id.in_(ids))).all()
        assert {row.id: (row.identity_hash, row.content_hash, row.input_set_hash) for row in decisions} == metadata
        result_inputs = load_result_inputs(db, [structure, *decisions])
        assert sum(len(result_inputs[row.id]) for row in decisions) == 936
        verify_membership(db, [structure_id, *ids], selected_expiries=NEAREST)
        canonical_owners = {row.input_owner_result_id for row in decisions if row.input_owner_result_id}
        assert len(canonical_owners) == (0 if legacy else 2)
        fields = [column.name for column in CmeResultInput.__table__.c if column.name not in {"id", "result_id"}]
        for decision in decisions:
            current_rows = result_inputs[structure.id]
            earliest = date(2026, 10, 21 if decision.lookback_days <= 2 else 20)
            ordinals = {"current": 0, "history": 0}
            expected = []
            for row in current_rows:
                if row.trade_date < earliest:
                    continue
                values = {field: getattr(row, field) for field in fields}
                values["ordinal"] = ordinals[row.role]
                ordinals[row.role] += 1
                expected.append(values)
            assert [{field: getattr(row, field) for field in fields} for row in result_inputs[decision.id]] == expected
            assert db.scalar(select(func.count()).select_from(CmeResultCheckRef)
                             .where(CmeResultCheckRef.result_id == decision.id)) == (40 if decision.lookback_days <= 2 else 60)
            assert read_publication(db, key=head_key_for_result(decision)).result_id == decision.id


def test_final_nearest_two_ignore_far_oi_and_prelim_rerun_cannot_downgrade(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        prelim = _ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY")
        final = _ingest(db, monkeypatch, tmp_path)
        first = _run(db, final, tmp_path, "nearest-final")
        result, refs, _ = _assert_window(db, first, final)
        _assert_whole_binding(db, refs, FOUR_MONTHS)
        selection = get_structure_result(db, result.id)["expiry_selection"]
        assert max(selection["total_open_interest"], key=selection["total_open_interest"].get) == "JUN27"
        assert selection["total_row_count"] == 24
        assert selection["selected_row_count"] == 12
        assert selection["row_coverage"] == .5
        assert result.source_phase == "FINAL"
        assert {ref.phase for ref in refs if ref.role == "current"} == {"FINAL"}
        assert {ref.phase for ref in refs if ref.role == "reference"} == {"PRELIMINARY"}

        # Retry the actual earlier PRELIM task after FINAL has become selected.
        # The ODS intentionally rejects a second raw owner of the same phase.
        repeated = _run(db, prelim, tmp_path, "nearest-prelim-rerun")
        selected, repeated_refs, _ = _assert_window(db, repeated, prelim, export_status="already_exported")
        assert selected.id == result.id
        assert selected.source_phase == "FINAL"
        final_ids = {ref.warehouse_fact_id for ref in refs if ref.role == "current"}
        assert {ref.warehouse_fact_id for ref in repeated_refs if ref.role == "current"} == final_ids
        assert db.scalar(select(func.count()).select_from(CmeOptionFact)) == 48


def test_bad_far_month_total_still_blocks_near_month_publication(pg, monkeypatch, tmp_path):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        state = _ingest(db, monkeypatch, tmp_path, bad_expiry="JUN27")
        summary = _run(db, state, tmp_path, "nearest-bad-far-total")
        info = summary["persistence"]
        result = db.get(CmeResultVersion, info["result_id"])
        assert result_expiry_scope(db, result) == NEAREST
        assert result.quality_status == "fail"
        assert len(info["decision_result_ids"]) == 20
        assert read_publication(db, key=head_key_for_result(result)).status == "blocked"
        assert summary["export_status"] == "blocked"
        assert not list(tmp_path.rglob("options_analysis.json"))
        checks = list(db.scalars(select(CmeTotalCheck).where(CmeTotalCheck.status == "fail")))
        assert checks and {check.expiry for check in checks} == {"JUN27"}
        assert {check.field_code for check in checks} == {"open_interest"}


@pytest.mark.parametrize("previous_has_new_month", [False, True])
def test_rollover_projects_history_to_current_window_without_prior_gamma_or_wall(
    pg, monkeypatch, tmp_path, previous_has_new_month,
):
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        old_months = ("NOV26", "DEC26", "JAN27", "JUN27") if previous_has_new_month else (
            "NOV26", "DEC26", "JUN27")
        old = _ingest(db, monkeypatch, tmp_path, expiries=old_months, day=21)
        old_summary = _run(db, old, tmp_path, "before-rollover")
        old_result, _, _ = _assert_window(db, old_summary, old, expected=old_months[:2])
        current = _ingest(db, monkeypatch, tmp_path, revision=3)
        summary = _run(db, current, tmp_path, "after-rollover")
        _, refs, decisions = _assert_window(db, summary, current)
        historical = [ref for ref in refs if ref.role == "history" and ref.trade_date == date(2026, 10, 21)]
        assert historical
        expiries = set(db.scalars(select(CmeOptionFact.expiry).where(
            CmeOptionFact.id.in_({ref.warehouse_fact_id for ref in historical}))))
        if previous_has_new_month:
            assert expiries == set(NEAREST)  # JAN27 was outside yesterday's selected window.
            old_current_ids = set(db.scalars(select(CmeResultInput.warehouse_fact_id).where(
                CmeResultInput.result_id == old_result.id, CmeResultInput.role == "current")))
            assert {ref.warehouse_fact_id for ref in historical} - old_current_ids
        else:
            assert expiries == {"DEC26"}
            assert all(ref.result_id != summary["persistence"]["result_id"] for ref in historical)
        for record in decisions:
            assert record.previous_structure_result_id is None
            decision = get_decision_result(db, record.id)
            if previous_has_new_month:
                assert decision["meta"]["previous_trade_date"] == "2026-10-21"
                assert decision["oi_summary"]["comparison_status"] == "available"
                assert decision["oi_summary"]["total"] == {
                    "current": 4836, "previous": 4800, "delta": 36, "pct_change": .75,
                }
            else:
                assert decision["meta"]["previous_trade_date"] is None
                assert decision["oi_summary"]["comparison_status"] == "unavailable"
            assert decision["gamma_changes"]["status"] == "unavailable"
            assert decision["wall_changes"]["status"] == "unavailable"
            document = get_serving_document(db, result_id=record.id, kind="decision")
            comparison = json.loads(document.body_text)["expiry_comparison"]
            assert comparison["previous_snapshot_id"] == old_result.id
            assert comparison["previous_trade_date"] == "2026-10-21"
            assert comparison["status"] == "partial"
            assert comparison["reason"] == "selected_expiry_window_changed"
            assert [item["expiry"] for item in comparison["items"]] == ["DEC26"]


def test_same_window_legacy_algorithm_publication_is_not_a_comparable_prior(pg, monkeypatch, tmp_path):
    """A real legacy typed/publication contract cannot masquerade as new scope.

    The archived body is a genuine producer output with the same two months;
    legacy persistence retains complete source membership and algorithm version.
    """
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        prior = _ingest(db, monkeypatch, tmp_path, day=21)
        prior_summary = _run(db, prior, tmp_path, "same-s-prior")
        prior_info = prior_summary["persistence"]
        old = db.get(CmeResultVersion, prior_info["result_id"])
        full_rows = get_cme_option_rows(db, report_date="2026-10-21")
        binding_id = db.scalar(select(CmeResultInput.binding_id).where(
            CmeResultInput.result_id == old.id, CmeResultInput.role == "current").limit(1))
        bindings = {"2026-10-21": db.get(CmeSelectedEvidenceBinding, binding_id)}
        legacy = persist_structure_result(
            db, get_structure_object(db, old.id), input_rows=full_rows,
            history_rows={"2026-10-21": full_rows}, source_bindings=bindings,
            algorithm_version="cme_options_analysis.v2", quality_status="pass",
        )
        variants = []
        for identity in prior_info["decision_result_ids"]:
            dto = get_decision_result(db, identity)
            variants.append(persist_decision_result(
                db, dto, structure_result_id=legacy.id, lookback_days=dto["meta"]["lookback_days"],
                history_rows={"2026-10-21": full_rows}, source_bindings=bindings,
                algorithm_version="cme_options_decision.v1", quality_status="pass",
            ).id)
        guard = db.get(CmeSourceSelectionGuard, ("OG", date(2026, 10, 21)))
        publish_page(
            db, structure_result_id=legacy.id, decision_result_ids=variants,
            source_expectations=[SourceExpectation("OG", guard.trade_date,
                guard.source_generation, guard.selected_fingerprint)],
            request_key="genuine-legacy-prior",
        )
        db.commit()
        assert get_structure_result(db, legacy.id)["data_source"]["expiries"] == list(NEAREST)
        assert read_publication(db, key=head_key_for_result(legacy)).result_id == legacy.id

        current = _ingest(db, monkeypatch, tmp_path, revision=4)
        summary = _run(db, current, tmp_path, "same-s-new-algorithm")
        _, _, decisions = _assert_window(db, summary, current)
        for result in decisions:
            assert result.previous_structure_result_id is None
            dto = get_decision_result(db, result.id)
            assert dto["oi_summary"]["comparison_status"] == "available"
            assert dto["gamma_changes"]["status"] == "unavailable"
            assert dto["wall_changes"]["status"] == "unavailable"
