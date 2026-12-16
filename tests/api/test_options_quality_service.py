from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import event, select

from apps.api.schemas.cme_quality import CmeStoredTotalCheck
from apps.api.services.options_quality_service import (
    _research_sources,
    _selected_oi_scope,
    get_options_quality_context,
)
from apps.api.services.options_service import CmeOptionsReadError
from database.models.cme_evidence import CmeParseEvidence, CmeTotalCheck
from database.models.cme_results import CmeResultCheckRef, CmeResultInput
from database.queries.cme_evidence import (
    advance_source_guard,
    bind_selected_evidence,
    persist_parse_evidence,
    reconcile_binding,
    selection_fingerprint,
)
from tests.database.test_cme_evidence_foundation import NOW, REPORT, TRADE, seed
from tests.helpers.cme_quality import (
    quality_session,
    seed_observation_quality,
    seed_research_quality,
)


def test_research_context_uses_exact_result_refs_and_independent_stored_dates():
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller, expected=10, actual=11)
        # Preserve three independent states and the important NULL != zero
        # transport behavior without running reconciliation in the GET.
        unknown = caller.scalar(select(CmeTotalCheck).where(
            CmeTotalCheck.field_code == "pnt_volume"
        ))
        unknown.expected = None
        unknown.actual = None
        unknown.diff = None
        unknown.status = "unknown"
        unknown.reason = "stored missing TOTAL"
        caller.commit()

        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ):
            context = get_options_quality_context(
                TRADE.isoformat(), result.id, "research", db=caller
            )

        assert context.schema_version == "cme_quality_context.v1"
        assert context.snapshot_id == result.id
        assert context.sources[0].report_date == REPORT
        assert context.sources[0].report_date != TRADE
        checks = {item.field_code: item for item in context.total.checks}
        assert checks["globex_volume"].expected == 0
        assert checks["globex_volume"].actual == 0
        assert checks["open_interest"].status == "fail"
        assert checks["open_interest"].diff == 1
        assert checks["pnt_volume"].status == "unknown"
        assert checks["pnt_volume"].expected is None
        assert checks["pnt_volume"].actual is None
        assert context.expiry.inputs[0].expiry_source == "estimated_from_delivery_month"
        assert context.expiry.inputs[0].reference_trade_date == TRADE
        assert context.model.quality_status == "pass"
        assert context.model.model_qualification == "not_provided"
        conventions = context.model.recorded_conventions
        assert conventions["black76_rows"] == 1
        assert conventions["proxy_rows"] == 0
        assert conventions["proxy_rows_by_expiry"] == {"NOV26": 0}
        assert conventions["gamma_flip_label"] == "Selected Expiry Window Proxy Gamma Flip"
        assert conventions["model_f_by_expiry"]["NOV26"]["f_value"] == 4000.0
        assert context.current_eligibility == "not_evaluated"
        assert context.execution_permission is False
        payload = context.model_dump(mode="json")
        assert payload["selected_oi_scope"] is None
        assert "/private/fixture.pdf" not in str(payload)
        assert "raw_path" not in str(payload)


@pytest.mark.parametrize("changed", ["snapshot", "date", "phase"])
def test_research_identity_mismatch_is_409_without_channel_fallback(changed):
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller)
        requested_id = result.id
        requested_day = TRADE.isoformat()
        if changed == "snapshot":
            requested_id = "other-snapshot"
        elif changed == "date":
            requested_day = "2026-10-21"
        else:
            document = replace(document, content={
                **document.content,
                "data_source": {**document.content["data_source"], "status": "PRELIMINARY"},
            })
            result.source_phase = "PRELIMINARY"
            caller.commit()
        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ), pytest.raises(CmeOptionsReadError) as error:
            get_options_quality_context(requested_day, requested_id, "research", db=caller)
        assert error.value.status_code == 409
        assert error.value.reason == "result_identity_mismatch"


def test_observation_without_binding_keeps_total_and_model_unprovided():
    with quality_session() as caller:
        version = seed_observation_quality(caller)
        context = get_options_quality_context(
            TRADE.isoformat(), version.snapshot_id, "observation", db=caller
        )
        assert context.total.availability == "not_provided"
        assert context.total.checks == []
        assert context.model.availability == "not_provided"
        assert context.model.quality_status is None
        assert context.selected_oi_scope is None
        assert context.expiry.inputs
        assert all(item.expiry_date is None for item in context.expiry.inputs)
        assert all(item.time_to_expiry_years is None for item in context.expiry.inputs)
        assert context.execution_permission is False


def test_snapshot_id_is_exact_and_never_trimmed():
    with quality_session() as caller:
        version = seed_observation_quality(caller)
        with pytest.raises(CmeOptionsReadError) as error:
            get_options_quality_context(
                TRADE.isoformat(), f" {version.snapshot_id} ", "observation", db=caller
            )
        assert error.value.status_code == 409
        assert error.value.reason == "result_identity_mismatch"


def test_same_binding_is_read_once_but_a_conflicting_leg_still_fails():
    with quality_session() as caller:
        result, _, _ = seed_research_quality(caller)
        first = caller.scalar(select(CmeResultInput).where(CmeResultInput.result_id == result.id))
        _, _, fact, *_ = seed(caller, suffix="b")
        fields = {c.name: getattr(first, c.name) for c in CmeResultInput.__table__.columns if c.name != "id"}
        fields.update(ordinal=1, warehouse_fact_id=fact.id, source_record_id=fact.source_record_id)
        second = CmeResultInput(**fields)
        caller.add(second)
        caller.flush()
        reads = []
        event.listen(caller, "do_orm_execute", lambda call: reads.append(call.is_select))
        sources, bindings = _research_sources(caller, result)
        assert len(sources) == len(bindings) == 1
        assert reads == [True]
        second.raw_sha256 = "0" * 64
        caller.flush()
        with pytest.raises(CmeOptionsReadError) as error:
            _research_sources(caller, result)
        assert error.value.status_code == 409
        assert error.value.reason == "result_identity_mismatch"


def test_research_excludes_valid_history_check_refs_from_current_scope():
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller)
        current = caller.scalar(select(CmeResultInput).where(
            CmeResultInput.result_id == result.id,
            CmeResultInput.role == "current",
        ))

        raw, batch, fact, header, totals, coverage = seed(caller, suffix="b")
        prior = TRADE - timedelta(days=1)
        prior_report = REPORT - timedelta(days=1)
        raw.report_date = prior_report.isoformat()
        fact.trade_date = prior
        fact.report_date = prior_report
        header.update(trade_date=prior, report_date=prior_report)
        caller.flush()
        evidence = persist_parse_evidence(
            caller, header=header, totals=totals, coverage=coverage
        )
        fingerprint = selection_fingerprint([fact])
        advance_source_guard(
            caller,
            product_code="OG",
            trade_date=prior,
            expected_generation=0,
            expected_fingerprint=None,
            selected_report_date=prior_report,
            selected_receipt_id=batch.id,
            selected_fingerprint=fingerprint,
            status="pending",
        )
        binding = bind_selected_evidence(
            caller,
            evidence_id=evidence.id,
            selected_receipt_id=batch.id,
            expected_generation=1,
            fact_locations={fact.id: (64, "DETAIL-1")},
            input_known_at=NOW,
        )
        history_checks = reconcile_binding(caller, binding_id=binding.id)
        values = {
            column.name: getattr(current, column.name)
            for column in CmeResultInput.__table__.columns
            if column.name != "id"
        }
        values.update(
            role="history",
            ordinal=0,
            warehouse_fact_id=fact.id,
            batch_id=batch.id,
            source_record_id=fact.source_record_id,
            version_sha256=fact.version_sha256,
            source_raw_id=raw.id,
            raw_sha256=raw.sha256,
            trade_date=prior,
            report_date=prior_report,
            binding_id=binding.id,
            source_generation=binding.source_generation,
            selection_fingerprint=binding.selection_fingerprint,
        )
        caller.add(CmeResultInput(**values))
        caller.add_all(
            CmeResultCheckRef(result_id=result.id, total_check_id=check.id)
            for check in history_checks
        )
        caller.commit()

        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ):
            context = get_options_quality_context(
                TRADE.isoformat(), result.id, "research", db=caller
            )

        assert context.total.checks
        assert {check.binding_id for check in context.total.checks} == {current.binding_id}
        assert context.selected_oi_scope is None  # The selected month's PUT is absent.


def test_supported_prelim_alias_is_normalized_without_defaulting_phase():
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller)
        current = caller.scalar(select(CmeResultInput).where(
            CmeResultInput.result_id == result.id,
            CmeResultInput.role == "current",
        ))
        check = caller.scalar(select(CmeTotalCheck))
        evidence = caller.get(CmeParseEvidence, check.evidence_id)
        result.source_phase = "PRELIM"
        current.phase = "PRELIM"
        evidence.phase = "PRELIMINARY"
        caller.commit()
        content = deepcopy(document.content)
        content["data_source"]["status"] = "PRELIM"
        document = replace(document, content=content)

        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ):
            context = get_options_quality_context(
                TRADE.isoformat(), result.id, "research", db=caller
            )

        assert context.source_phase == "PRELIMINARY"
        assert context.sources[0].source_phase == "PRELIMINARY"
        assert context.model.source_phase == "PRELIMINARY"


@pytest.mark.parametrize("bad", [float("inf"), True])
def test_invalid_saved_time_to_expiry_is_safe_document_conflict(bad):
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller)
        content = deepcopy(document.content)
        content["audit"]["black76_audit"]["NOV26"]["T"] = bad
        document = replace(document, content=content)

        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ), pytest.raises(CmeOptionsReadError) as error:
            get_options_quality_context(
                TRADE.isoformat(), result.id, "research", db=caller
            )

        assert error.value.status_code == 409
        assert error.value.reason == "document_invalid"


def test_non_finite_opaque_model_audit_is_safe_document_conflict():
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller)
        content = deepcopy(document.content)
        content["audit"]["price_anchor_audit"]["model_f_by_expiry"]["NOV26"][
            "f_value"
        ] = float("nan")
        document = replace(document, content=content)

        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ), pytest.raises(CmeOptionsReadError) as error:
            get_options_quality_context(
                TRADE.isoformat(), result.id, "research", db=caller
            )

        assert error.value.status_code == 409
        assert error.value.reason == "document_invalid"


def test_boolean_opaque_model_quantity_is_safe_document_conflict():
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller)
        content = deepcopy(document.content)
        content["audit"]["data_audit"]["black76_rows"] = True
        document = replace(document, content=content)

        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ), pytest.raises(CmeOptionsReadError) as error:
            get_options_quality_context(
                TRADE.isoformat(), result.id, "research", db=caller
            )

        assert error.value.status_code == 409
        assert error.value.reason == "document_invalid"


def test_boolean_expiry_coverage_is_safe_document_conflict():
    with quality_session() as caller:
        result, document, _observation = seed_research_quality(caller)
        content = deepcopy(document.content)
        content["expiry_selection"]["open_interest_coverage"] = True
        document = replace(document, content=content)

        with patch(
            "apps.api.services.options_quality_service.read_cme_published_document",
            return_value=document,
        ), pytest.raises(CmeOptionsReadError) as error:
            get_options_quality_context(
                TRADE.isoformat(), result.id, "research", db=caller
            )

        assert error.value.status_code == 409
        assert error.value.reason == "document_invalid"


@pytest.fixture
def saved_oi_scope():
    selection = {
        "selected_expiries": ["JAN27", "FEB27"],
        "selected_open_interest": 344676.0,
        "total_open_interest": {"JAN27": 174681.0, "FEB27": 169995.0, "APR27": 90156.0},
    }
    checks = [
        CmeStoredTotalCheck(
            check_id=f"{expiry}-{side}", binding_id="binding", evidence_id="evidence",
            scope="monthly", expiry=expiry, side=side, total_role="monthly",
            field_code="open_interest", status="pass", expected=oi, actual=oi,
            diff=0, recorded_at=NOW,
        )
        for expiry, side, oi in (
            ("JAN27", "CALL", 113924), ("JAN27", "PUT", 67245),
            ("FEB27", "CALL", 117721), ("FEB27", "PUT", 62943),
        )
    ]
    return {"trade_date": "2026-12-10"}, selection, checks


def test_selected_oi_scope_reads_legacy_selection_and_preserves_unknown_gap(saved_oi_scope):
    content, selection, checks = saved_oi_scope
    checks += [checks[0].model_copy(update={"expiry": "APR27"})]
    scope = _selected_oi_scope(content, selection, selection["selected_expiries"], checks)
    assert scope.model_dump() == {
        "expiries": ["JAN27", "FEB27"], "bulletin_oi": 361833,
        "research_oi": 344676, "outside_band_oi": None,
    }
    selection.pop("selected_open_interest")
    scope = _selected_oi_scope(content, selection, selection["selected_expiries"], checks)
    assert scope.bulletin_oi == 361833
    assert scope.research_oi is None


@pytest.mark.parametrize("problem", ["missing", "duplicate", "conflict", "unknown", "other_binding"])
def test_selected_oi_scope_requires_unique_passes_from_one_source(saved_oi_scope, problem):
    content, selection, checks = saved_oi_scope
    put = checks.pop()
    if problem == "duplicate":
        checks.extend([put, put.model_copy(update={"check_id": "duplicate"})])
    elif problem == "conflict":
        checks.append(put.model_copy(update={"actual": put.expected + 1}))
    elif problem == "unknown":
        checks.append(put.model_copy(update={"status": "unknown", "expected": None}))
    elif problem == "other_binding":
        checks.append(put.model_copy(update={"binding_id": "other", "evidence_id": "other"}))
    assert _selected_oi_scope(content, selection, selection["selected_expiries"], checks) is None


@pytest.mark.parametrize("band_problem", [None, "other_month", "other_day", "conflicting_sum"])
def test_selected_oi_scope_requires_recorded_band_attribution(saved_oi_scope, band_problem):
    content, selection, checks = saved_oi_scope
    by_expiry = {expiry: {} for expiry in selection["selected_expiries"]}
    for check in checks:
        outside = {"JAN27": 6488, "FEB27": 10669}[check.expiry] if check.side == "CALL" else 0
        by_expiry[check.expiry][check.side] = {
            "bulletin": {"open_interest": check.expected},
            "modeled": {"open_interest": check.expected - outside},
            "outside_storage_strike_band": {"open_interest": outside},
        }
    content["oi_participation"] = participation = {
        "trade_date": content["trade_date"],
        "selected_month_band_gap": {
            "scope": "selected_expiries_only",
            "by_expiry": by_expiry,
            "outside_band_open_interest": 17157,
        },
    }
    gap = participation["selected_month_band_gap"]
    if band_problem == "other_month":
        gap["by_expiry"]["APR27"] = {}
    elif band_problem == "other_day":
        participation["trade_date"] = "2026-12-09"
    elif band_problem == "conflicting_sum":
        gap["outside_band_open_interest"] = 1
    scope = _selected_oi_scope(content, selection, selection["selected_expiries"], checks)
    assert scope.research_oi == 344676
    assert scope.outside_band_oi == (17157 if band_problem is None else None)
