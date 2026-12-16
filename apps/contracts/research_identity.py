"""Typed additive contract for the research_identity.v1 read model."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ContractModel


class ResearchSnapshotBinding(ContractModel):
    status: Literal["matched", "mismatched", "unavailable"] = "unavailable"
    reason_codes: list[str] = Field(default_factory=list)


class ResearchIdentityTimes(ContractModel):
    observed_at: str | None = None
    published_at: str | None = None
    available_at: str | None = None
    ingested_at: str | None = None


class ResearchIdentityMissingReasons(ContractModel):
    scope: str | None = None
    rule_version: str | None = None
    consumed_version: str | None = None
    provenance_manifest_id: str | None = None
    as_of: str | None = None
    valid_until: str | None = None
    observed_at: str | None = None
    published_at: str | None = None
    available_at: str | None = None
    ingested_at: str | None = None


class KeyLevelValidity(ContractModel):
    status: Literal["active", "expired", "unavailable", "historical"]
    data_as_of: str | None = None
    valid_until: str | None = None
    reason_codes: list[str] = Field(default_factory=list)


class ResearchIdentityV1(ContractModel):
    """Legacy fields plus optional, fail-closed frozen-input metadata."""

    schema_version: Literal["research_identity.v1"] = "research_identity.v1"
    report_id: str | None = None
    run_id: str | None = None
    snapshot_id: str | None = None
    trade_date: str | None = None
    research_version: str | None = None
    data_as_of: str | None = None
    generated_at: str | None = None
    key_level_validity: KeyLevelValidity

    # Defaults allow an old legal v1 payload to be parsed without asserting a
    # successful binding or availability that the old payload never carried.
    binding: ResearchSnapshotBinding = Field(default_factory=ResearchSnapshotBinding)
    scope: str | None = None
    rule_version: str | None = None
    consumed_version: str | None = None
    provenance_manifest_id: str | None = None
    as_of: str | None = None
    valid_until: str | None = None
    time_metadata: ResearchIdentityTimes = Field(default_factory=ResearchIdentityTimes)
    missing_reasons: ResearchIdentityMissingReasons = Field(
        default_factory=ResearchIdentityMissingReasons
    )
