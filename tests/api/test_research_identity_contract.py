from copy import deepcopy
from datetime import datetime, timezone

import pytest

from apps.api.schemas.research_identity import ResearchIdentityV1
from apps.api.services.research_identity import build_research_identity


NOW = datetime(2026, 10, 9, 8, tzinfo=timezone.utc)


def _snapshot(**updates):
    value = {
        "snapshot_id": "snap-1",
        "run_id": "run-1",
        "trade_date": "2026-10-09",
        "snapshot_time": "2026-10-09T07:00:00Z",
        "research_versions": {
            "manifest_id": "manifest-a",
            "rule_version": "gold-research-rules.v1",
            "workflow_version": "gold-workflow.v2",
        },
        "gold_workflow": {
            "key_levels": [
                {
                    "status": "Active",
                    "valid_until": "2026-10-09T12:00:00Z",
                    "source_refs": [{"source": "fixture"}],
                    "eligible_for_target": True,
                }
            ]
        },
    }
    value.update(updates)
    return value


def _identity(snapshot=None, **updates):
    arguments = {
        "report_id": "report-1",
        "run_id": "run-1",
        "snapshot_id": "snap-1",
        "trade_date": "2026-10-09",
        "snapshot": _snapshot() if snapshot is None else snapshot,
        "generated_at": "2026-10-09T07:30:00Z",
        "now": NOW,
    }
    arguments.update(updates)
    return build_research_identity(**arguments)


def test_matching_frozen_snapshot_adds_typed_version_and_binding_metadata():
    result = _identity()

    assert ResearchIdentityV1.model_validate(result).model_dump(mode="json") == result
    assert result["schema_version"] == "research_identity.v1"
    assert result["binding"] == {"status": "matched", "reason_codes": []}
    assert result["rule_version"] == "gold-research-rules.v1"
    assert result["consumed_version"] is None
    assert result["provenance_manifest_id"] == "manifest-a"
    assert result["as_of"] == result["data_as_of"] == "2026-10-09T07:00:00+00:00"
    assert result["missing_reasons"]["rule_version"] is None
    assert (
        result["missing_reasons"]["consumed_version"]
        == "research_consumed_version_not_produced"
    )
    assert result["missing_reasons"]["provenance_manifest_id"] is None
    assert result["missing_reasons"]["as_of"] is None


def test_mismatched_snapshot_cannot_supply_any_new_metadata():
    snapshot = _snapshot(
        run_id="other-run",
        scope="intraday",
        valid_until="2099-01-01T00:00:00Z",
        observed_at="2026-10-09T01:00:00Z",
    )
    result = _identity(snapshot)

    assert result["binding"]["status"] == "mismatched"
    assert result["binding"]["reason_codes"] == ["frozen_run_id_mismatch"]
    assert result["data_as_of"] is None
    assert result["rule_version"] is None
    assert result["consumed_version"] is None
    assert result["provenance_manifest_id"] is None
    assert result["as_of"] is None
    assert result["scope"] is None
    assert result["valid_until"] is None
    assert set(result["time_metadata"].values()) == {None}
    assert result["missing_reasons"]["as_of"] == "frozen_snapshot_binding_unavailable"


def test_missing_snapshot_and_missing_producer_fields_remain_explicitly_unknown():
    unavailable = _identity(snapshot={})
    assert unavailable["binding"] == {
        "status": "unavailable",
        "reason_codes": ["frozen_snapshot_unavailable"],
    }
    assert unavailable["missing_reasons"]["rule_version"] == "frozen_snapshot_binding_unavailable"

    legacy = _identity(_snapshot(research_versions=None))
    assert legacy["binding"]["status"] == "matched"
    assert legacy["rule_version"] is None
    assert legacy["consumed_version"] is None
    assert legacy["provenance_manifest_id"] is None
    assert legacy["missing_reasons"]["rule_version"] == "research_rule_version_not_produced"
    assert (
        legacy["missing_reasons"]["provenance_manifest_id"]
        == "research_provenance_manifest_id_not_produced"
    )
    assert legacy["scope"] is None
    assert legacy["valid_until"] is None


@pytest.mark.parametrize("trade_date", [None, ""])
def test_missing_expected_and_frozen_trade_date_never_match(trade_date):
    result = _identity(_snapshot(trade_date=trade_date), trade_date=trade_date)

    assert result["binding"]["status"] == "mismatched"
    assert "expected_trade_date_missing" in result["binding"]["reason_codes"]
    assert "frozen_trade_date_missing" in result["binding"]["reason_codes"]
    assert result["as_of"] is None
    assert result["rule_version"] is None
    assert result["provenance_manifest_id"] is None


@pytest.mark.parametrize(
    ("argument", "snapshot_update", "reason"),
    [
        ({"snapshot_id": 7}, {"snapshot_id": 7}, "expected_snapshot_id_invalid"),
        ({"run_id": " run-1"}, {"run_id": " run-1"}, "expected_run_id_invalid"),
        ({"trade_date": 20261009}, {"trade_date": 20261009}, "expected_trade_date_invalid"),
    ],
)
def test_malformed_identity_components_never_match(argument, snapshot_update, reason):
    result = _identity(_snapshot(**snapshot_update), **argument)

    assert result["binding"]["status"] == "mismatched"
    assert reason in result["binding"]["reason_codes"]
    assert result["as_of"] is None


def test_invalid_or_naive_times_and_versions_are_not_promoted():
    snapshot = _snapshot(
        snapshot_time="2026-10-09T07:00:00",
        research_versions={"rule_version": " padded-rule ", "manifest_id": "   "},
    )
    result = _identity(snapshot, generated_at="2026-10-09T07:30:00")

    assert result["data_as_of"] is None
    assert result["as_of"] is None
    assert result["generated_at"] is None
    assert result["key_level_validity"]["status"] == "unavailable"
    assert result["missing_reasons"]["as_of"] == "snapshot_time_invalid_or_naive"
    assert result["missing_reasons"]["rule_version"] == "research_rule_version_invalid"
    assert (
        result["missing_reasons"]["provenance_manifest_id"]
        == "research_provenance_manifest_id_invalid"
    )


def test_two_frozen_versions_do_not_confuse_data_version_with_provenance():
    first = _identity()
    second_snapshot = _snapshot(
        snapshot_id="snap-2",
        run_id="run-2",
        research_versions={"manifest_id": "manifest-a", "rule_version": "gold-research-rules.v2"},
    )
    second = _identity(
        second_snapshot,
        report_id="report-2",
        run_id="run-2",
        snapshot_id="snap-2",
    )

    assert (first["snapshot_id"], first["rule_version"], first["consumed_version"]) == (
        "snap-1",
        "gold-research-rules.v1",
        None,
    )
    assert (second["snapshot_id"], second["rule_version"], second["consumed_version"]) == (
        "snap-2",
        "gold-research-rules.v2",
        None,
    )
    assert first["provenance_manifest_id"] == second["provenance_manifest_id"] == "manifest-a"
    crossed = _identity(second_snapshot)
    assert crossed["binding"]["status"] == "mismatched"
    assert crossed["rule_version"] is None
    assert crossed["consumed_version"] is None
    assert crossed["provenance_manifest_id"] is None


def test_research_level_time_kinds_are_not_inferred_from_other_source_times():
    snapshot = _snapshot(
        source_as_of="2026-10-09T00:10:00Z",
        observed_at="2026-10-09T00:20:00Z",
        published_at="2026-10-09T00:30:00Z",
        available_at="2026-10-09T00:40:00Z",
        ingested_at="2026-10-09T00:50:00Z",
        valid_until="2026-10-10T00:00:00Z",
        scope="XAUUSD-next-session",
    )
    result = _identity(snapshot)

    assert result["as_of"] == "2026-10-09T07:00:00+00:00"
    assert result["time_metadata"] == {
        "observed_at": None,
        "published_at": None,
        "available_at": None,
        "ingested_at": None,
    }
    assert result["scope"] is None
    assert result["valid_until"] is None
    assert result["generated_at"] == "2026-10-09T07:30:00+00:00"


def test_historical_projection_preserves_binding_but_does_not_grant_current_validity():
    result = _identity(historical=True)

    assert result["binding"]["status"] == "matched"
    assert result["rule_version"] == "gold-research-rules.v1"
    assert result["key_level_validity"]["status"] == "historical"
    assert result["valid_until"] is None


def test_old_legal_v1_payload_is_accepted_with_fail_closed_extension_defaults():
    projected = _identity()
    legacy_keys = (
        "schema_version",
        "report_id",
        "run_id",
        "snapshot_id",
        "trade_date",
        "research_version",
        "data_as_of",
        "generated_at",
        "key_level_validity",
    )
    legacy = {key: projected[key] for key in legacy_keys}

    parsed = ResearchIdentityV1.model_validate(legacy)

    assert parsed.binding.status == "unavailable"
    assert parsed.rule_version is None
    assert parsed.consumed_version is None
    assert parsed.provenance_manifest_id is None
    assert parsed.model_dump(mode="json")["key_level_validity"] == legacy["key_level_validity"]


def test_additive_projection_preserves_legacy_fields_and_does_not_mutate_input():
    snapshot = _snapshot()
    before = deepcopy(snapshot)
    result = _identity(snapshot)

    assert snapshot == before
    assert {
        key: result[key]
        for key in (
            "schema_version",
            "report_id",
            "run_id",
            "snapshot_id",
            "trade_date",
            "research_version",
            "data_as_of",
            "generated_at",
            "key_level_validity",
        )
    } == {
        "schema_version": "research_identity.v1",
        "report_id": "report-1",
        "run_id": "run-1",
        "snapshot_id": "snap-1",
        "trade_date": "2026-10-09",
        "research_version": "snap-1",
        "data_as_of": "2026-10-09T07:00:00+00:00",
        "generated_at": "2026-10-09T07:30:00+00:00",
        "key_level_validity": {
            "status": "active",
            "data_as_of": "2026-10-09T07:00:00+00:00",
            "valid_until": "2026-10-09T12:00:00+00:00",
            "reason_codes": [],
        },
    }
