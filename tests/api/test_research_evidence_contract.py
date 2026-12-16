"""The common evidence projector is exact, local, immutable, and fail closed."""

from __future__ import annotations

import builtins
from copy import deepcopy
import socket

import pytest

from apps.api.schemas.research_evidence import ResearchEvidenceCollectionV1
from apps.api.services.research_evidence import project_research_evidence


IDENTITY = {
    "run_id": "run-1",
    "snapshot_id": "snapshot-1",
    "research_version": "research.v1",
    "rule_version": "rules.v1",
    "scope": "xauusd-daily",
    "as_of": "2026-10-30T08:00:00Z",
    "valid_until": "2026-10-31T08:00:00Z",
}
EVALUATION_AT = "2026-10-30T12:00:00Z"


@pytest.fixture(autouse=True)
def isolated_test_environment(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost,::1")


def _ref(name: str) -> dict:
    return {
        "reference_id": f"ref-{name}",
        "source_id": f"source-{name}",
        "source_version": "2026-10-30.v1",
        "locator": f"contract://{name}/2026-10-30",
    }


def _evidence(name: str, *, horizon: str = "1d") -> dict:
    return {
        "evidence_id": f"evidence-{name}",
        "source_id": f"source-{name}",
        "source_version": "2026-10-30.v1",
        "observed_at": "2026-10-30T07:00:00Z",
        "observation_period": None,
        "published_at": "2026-10-30T07:10:00Z",
        "available_at": "2026-10-30T07:15:00Z",
        "ingested_at": "2026-10-30T07:20:00Z",
        "unit": "percent",
        "comparison_window": "previous_close",
        "applicable_horizons": [horizon],
        "quality_status": "passed",
        "raw_quality_status": "domain-accepted",
        "eligibility": "eligible",
        "missing_reason": None,
        "source_refs": [_ref(name)],
    }


def _conclusion(name: str, evidence_id: str, *, label: str = "bullish") -> dict:
    return {
        "conclusion_id": f"conclusion-{name}",
        "judgment": f"Saved {name} judgment.",
        "quality_status": "passed",
        "raw_quality_status": "producer-reviewed",
        "eligibility": "eligible",
        "validity_status": "current",
        "dependencies": [{"evidence_id": evidence_id, "requirement": "required"}],
        "impact_label": label,
        "impact_horizon": "1d",
        "impact_mechanism": "Saved producer mechanism, not projector inference.",
        "price_response": "unknown",
        "counterevidence": ["Saved counterevidence remains unresolved."],
        "next_verification": "Check the next producer-defined release.",
    }


def _collection() -> dict:
    rates = _evidence("rates")
    flows = _evidence("flows")
    return {
        "schema_version": "research_evidence.v1",
        "binding": deepcopy(IDENTITY),
        "status": "current",
        "evidence": [rates, flows],
        "conclusions": [
            _conclusion("rates", rates["evidence_id"]),
            _conclusion("flows", flows["evidence_id"], label="bearish"),
        ],
    }


def _project(source, *, selected=IDENTITY, evaluation_at=EVALUATION_AT):
    return project_research_evidence(
        source,
        selected_identity=selected,
        evaluation_at=evaluation_at,
    )


def _by_id(result: dict, conclusion_id: str) -> dict:
    return next(row for row in result["conclusions"] if row["conclusion_id"] == conclusion_id)


def test_exact_binding_projects_saved_judgments_without_execution_permission():
    source = _collection()

    result = _project(source)

    assert result["status"] == "available" and result["binding_status"] == "matched"
    assert result["evaluation_at"] == EVALUATION_AT
    assert result["source_verification"] == "not_performed"
    assert result["execution_allowed"] is False
    assert [row["effective_impact_label"] for row in result["conclusions"]] == [
        "bullish",
        "bearish",
    ]
    assert all(row["display_eligible"] and row["execution_allowed"] is False for row in result["conclusions"])
    assert result["evidence"][0]["raw_quality_status"] == "domain-accepted"
    assert ResearchEvidenceCollectionV1.model_validate(source).schema_version == ("research_evidence.v1")


@pytest.mark.parametrize(
    "field",
    ["run_id", "snapshot_id", "research_version", "rule_version", "scope", "as_of"],
)
def test_wrong_binding_or_version_cannot_read_judgments(field):
    selected = deepcopy(IDENTITY)
    selected[field] = "2026-10-30T08:01:00Z" if field == "as_of" else "other-value"

    result = _project(_collection(), selected=selected)

    assert result["status"] == "mismatched"
    assert result["reason_codes"] == [f"binding_{field}_mismatch"]
    assert result["evidence"] == [] and result["conclusions"] == []


@pytest.mark.parametrize(
    ("target", "field"),
    [("binding", "snapshot_id"), ("evidence", "evidence_id"), ("source", "source_id")],
)
def test_identity_tokens_with_surrounding_whitespace_are_rejected_not_trimmed(target, field):
    source = _collection()
    if target == "binding":
        source["binding"][field] = f" {source['binding'][field]} "
    elif target == "evidence":
        source["evidence"][0][field] = f" {source['evidence'][0][field]} "
    else:
        source["evidence"][0]["source_refs"][0][field] = f" {source['evidence'][0]['source_refs'][0][field]} "

    result = _project(source)

    assert result["binding_status"] != "matched"
    assert any("identity_not_canonical" in reason for reason in result["reason_codes"])


@pytest.mark.parametrize(
    ("update", "reason"),
    [
        ({"quality_status": "unknown"}, "quality_unknown"),
        ({"quality_status": "partial"}, "quality_partial"),
        ({"quality_status": "failed"}, "quality_failed"),
        ({"eligibility": "ineligible"}, "eligibility_ineligible"),
        ({"available_at": None}, "available_at_missing"),
        ({"available_at": "2026-10-30T09:00:00Z"}, "available_after_as_of"),
        ({"observed_at": "2026-10-30T09:00:00Z"}, "observed_after_as_of"),
        ({"published_at": "2026-10-30T09:00:00Z"}, "published_after_as_of"),
        ({"ingested_at": "2026-10-30T13:00:00Z"}, "ingested_after_evaluation"),
    ],
)
def test_required_quality_and_forward_time_failures_block_only_dependents(update, reason):
    source = _collection()
    source["evidence"][0].update(update)

    result = _project(source)
    rates = _by_id(result, "conclusion-rates")
    flows = _by_id(result, "conclusion-flows")

    assert rates["display_eligible"] is False
    assert any(reason in code for code in rates["block_reason_codes"])
    assert rates["stored_impact_label"] == "bullish"
    assert rates["effective_impact_label"] == "unavailable"
    assert flows["display_eligible"] is True


@pytest.mark.parametrize("quality", ["unknown", "partial", "failed"])
def test_conclusion_common_quality_verdict_cannot_be_overridden_by_eligible(quality):
    source = _collection()
    source["conclusions"][0]["quality_status"] = quality

    row = _by_id(_project(source), "conclusion-rates")

    assert not row["display_eligible"]
    assert f"conclusion_quality_{quality}" in row["block_reason_codes"]


def test_optional_gap_warns_but_all_optional_dependencies_cannot_grant_direction():
    source = _collection()
    source["conclusions"][0]["dependencies"].append({"evidence_id": "evidence-not-produced", "requirement": "optional"})
    row = _by_id(_project(source), "conclusion-rates")
    assert row["display_eligible"] is True
    assert row["warning_reason_codes"] == ["evidence_evidence-not-produced_missing"]

    source["conclusions"][0]["dependencies"] = [{"evidence_id": "evidence-rates", "requirement": "optional"}]
    row = _by_id(_project(source), "conclusion-rates")
    assert row["display_eligible"] is False
    assert "required_evidence_dependency_missing" in row["block_reason_codes"]


def test_missing_reference_is_local_but_duplicate_and_conflicting_ids_are_structural():
    missing = _collection()
    missing["conclusions"][0]["dependencies"][0]["evidence_id"] = "missing-id"
    result = _project(missing)
    assert _by_id(result, "conclusion-rates")["block_reason_codes"] == ["evidence_missing-id_missing"]
    assert _by_id(result, "conclusion-flows")["display_eligible"] is True

    duplicate = _collection()
    duplicate["evidence"].append(deepcopy(duplicate["evidence"][0]))
    result = _project(duplicate)
    assert result["status"] == "unavailable"
    assert any("duplicate_evidence_id" in reason for reason in result["reason_codes"])

    conflict = _collection()
    conflict["evidence"][1]["source_refs"][0]["reference_id"] = "ref-rates"
    result = _project(conflict)
    assert result["status"] == "unavailable"
    assert any("conflicting_source_reference_id:ref-rates" in reason for reason in result["reason_codes"])


def test_missing_source_reference_and_version_fail_closed_at_correct_scope():
    local = _collection()
    local["evidence"][0]["source_refs"] = []
    row = _by_id(_project(local), "conclusion-rates")
    assert "evidence_evidence-rates_source_refs_missing" in row["block_reason_codes"]
    assert _by_id(_project(local), "conclusion-flows")["display_eligible"] is True

    no_version = _collection()
    del no_version["evidence"][0]["source_version"]
    result = _project(no_version)
    assert result["status"] == "unavailable"
    assert any("evidence.0.source_version:missing" in code for code in result["reason_codes"])


def test_unknown_values_remain_unknown_null_and_never_gain_zero_or_neutral():
    source = _collection()
    source["evidence"][0].update(
        observed_at=None,
        observation_period="2026-09",
        published_at=None,
        available_at=None,
        ingested_at=None,
        unit=None,
        comparison_window=None,
        quality_status="unknown",
    )
    source["conclusions"][0].update(
        impact_label="unknown",
        price_response="unknown",
        impact_mechanism=None,
        next_verification=None,
    )

    result = _project(source)
    evidence = result["evidence"][0]
    row = _by_id(result, "conclusion-rates")

    assert evidence["observation_period"] == "2026-09" and evidence["observed_at"] is None
    assert all(
        evidence[field] is None
        for field in ("published_at", "available_at", "ingested_at", "unit", "comparison_window")
    )
    assert row["stored_impact_label"] == "unknown"
    assert row["effective_impact_label"] == "unavailable"
    assert not any(isinstance(value, (int, float)) and not isinstance(value, bool) for value in evidence.values())


def test_four_fact_times_are_independent_and_month_period_is_not_an_instant():
    source = _collection()
    expected = {
        "observed_at": "2026-10-30T01:00:00Z",
        "published_at": "2026-10-30T02:00:00Z",
        "available_at": "2026-10-30T03:00:00Z",
        "ingested_at": "2026-10-30T04:00:00Z",
    }
    source["evidence"][0].update(expected)
    result = _project(source)
    assert {field: result["evidence"][0][field] for field in expected} == expected

    source["evidence"][0].update(observed_at=None, observation_period="2026-09")
    result = _project(source)
    assert result["evidence"][0]["observed_at"] is None
    assert result["evidence"][0]["observation_period"] == "2026-09"


@pytest.mark.parametrize("bad_time", ["2026-10-30T03:00:00", 0, False, "0", " 2026-10-30T03:00:00Z "])
def test_invalid_naive_epoch_boolean_numeric_or_padded_timestamp_is_rejected(bad_time):
    source = _collection()
    source["evidence"][0]["available_at"] = bad_time

    result = _project(source)

    assert result["status"] == "unavailable"
    assert any("evidence.0.available_at" in reason for reason in result["reason_codes"])


def test_bullish_not_realized_and_horizon_conflict_keep_separate_axes():
    source = _collection()
    source["conclusions"][0]["price_response"] = "not_realized"
    row = _by_id(_project(source), "conclusion-rates")
    assert row["price_response"] == "not_realized"
    assert row["stored_impact_label"] == row["effective_impact_label"] == "bullish"

    source["evidence"][0]["applicable_horizons"] = ["1m"]
    result = _project(source)
    row = _by_id(result, "conclusion-rates")
    assert row["effective_impact_label"] == "unavailable"
    assert "evidence_evidence-rates_horizon_mismatch" in row["block_reason_codes"]
    assert _by_id(result, "conclusion-flows")["display_eligible"] is True


@pytest.mark.parametrize(
    ("target", "state", "reason"),
    [
        ("collection", "historical", "collection_historical"),
        ("collection", "expired", "collection_expired"),
        ("collection", "invalidated", "collection_invalidated"),
        ("conclusion", "historical", "conclusion_historical"),
        ("conclusion", "expired", "conclusion_expired"),
    ],
)
def test_historical_expired_or_invalidated_records_are_auditable_not_revived(target, state, reason):
    source = _collection()
    if target == "collection":
        source["status"] = state
    else:
        source["conclusions"][0]["validity_status"] = state

    row = _by_id(_project(source), "conclusion-rates")

    assert row["stored_impact_label"] == "bullish"
    assert row["effective_impact_label"] == "unavailable"
    assert reason in row["block_reason_codes"]
    assert row["execution_allowed"] is False


@pytest.mark.parametrize(
    ("evaluation_at", "reason"),
    [
        (None, "evaluation_at_missing"),
        ("2026-10-30T12:00:00", "evaluation_at_invalid"),
        (0, "evaluation_at_invalid"),
        ("2026-10-30T07:59:59Z", "evaluation_before_as_of"),
        ("2026-10-31T08:00:00Z", "collection_expired_at_evaluation"),
        ("2026-11-01T00:00:00Z", "collection_expired_at_evaluation"),
    ],
)
def test_evaluation_time_is_explicit_and_expiry_never_revives(evaluation_at, reason):
    result = _project(_collection(), evaluation_at=evaluation_at)
    row = _by_id(result, "conclusion-rates")

    assert result["status"] == "available"
    assert not row["display_eligible"]
    assert any(reason in code for code in row["block_reason_codes"])
    assert row["stored_impact_label"] == "bullish"
    assert row["effective_impact_label"] == "unavailable"


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (None, "source_contract_unavailable"),
        ({}, "schema_version_missing"),
        (
            {"schema_version": "research_evidence.v2"},
            "unsupported_schema_version:research_evidence.v2",
        ),
    ],
)
def test_missing_or_unsupported_source_contract_is_explicitly_unavailable(source, reason):
    result = _project(source)

    assert result["status"] == "unavailable"
    assert result["reason_codes"] == [reason]
    assert result["evidence"] == [] and result["conclusions"] == []
    assert result["execution_allowed"] is False


def test_input_unchanged_and_projection_performs_no_file_or_network_io(monkeypatch):
    source = _collection()
    selected = deepcopy(IDENTITY)
    before_source, before_selected = deepcopy(source), deepcopy(selected)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("I/O is forbidden in the pure evidence projection")

    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    result = _project(source, selected=selected)

    assert result["status"] == "available"
    assert source == before_source and selected == before_selected


def test_invalid_selected_identity_and_binding_window_fail_closed():
    naive = deepcopy(IDENTITY)
    naive["as_of"] = "2026-10-30T08:00:00"
    result = _project(_collection(), selected=naive)
    assert result["status"] == "unavailable"
    assert any("selected_identity_invalid:as_of" in code for code in result["reason_codes"])

    invalid_window = deepcopy(IDENTITY)
    invalid_window["valid_until"] = invalid_window["as_of"]
    result = _project(_collection(), selected=invalid_window)
    assert any("binding_valid_until_not_after_as_of" in code for code in result["reason_codes"])
