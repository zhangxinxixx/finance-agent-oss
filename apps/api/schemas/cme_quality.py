"""Read-only, snapshot-bound CME quality context contract."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import Field

from .common import SchemaModel


FiniteFloat = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class CmeQualityScope(SchemaModel):
    namespace: Literal["cme"] = "cme"
    asset: Literal["XAUUSD"] = "XAUUSD"
    domain: Literal["options"] = "options"
    product_code: Literal["OG"] = "OG"


class CmeQualitySource(SchemaModel):
    """One independently dated source edition used by the saved record."""

    role: Literal["current", "observation"]
    binding_id: str | None = None
    evidence_id: str | None = None
    source_raw_id: str | None = None
    raw_sha256: str | None = None
    selection_fingerprint: str | None = None
    source_generation: int | None = None
    trade_date: date
    report_date: date
    source_phase: Literal["PRELIMINARY", "FINAL"]
    retrieved_at: datetime | None = None
    available_at: datetime | None = None
    input_known_at: datetime | None = None
    persisted_at: datetime | None = None


class CmeStoredTotalCheck(SchemaModel):
    check_id: str
    binding_id: str
    evidence_id: str
    scope: str
    expiry: str
    side: Literal["CALL", "PUT"]
    total_role: str
    field_code: str
    expected: int | None = None
    actual: int | None = None
    diff: int | None = None
    status: Literal["pass", "fail", "unknown"]
    reason: str | None = None
    recorded_at: datetime


class CmeTotalContext(SchemaModel):
    availability: Literal["provided", "not_provided"]
    reason: Literal["stored_binding_checks", "binding_not_provided"]
    checks: list[CmeStoredTotalCheck] = Field(default_factory=list)


class CmeSelectedOiScope(SchemaModel):
    """Recorded open interest in contracts for the research expiry window."""

    expiries: list[str]
    bulletin_oi: int
    research_oi: int | None = None
    outside_band_oi: int | None = None


class CmeExpiryModelInput(SchemaModel):
    expiry_code: str
    expiry_date: date | None = None
    expiry_source: str | None = None
    expiry_confidence: str | None = None
    reference_trade_date: date | None = None
    time_to_expiry_years: FiniteFloat | None = None
    input_status: Literal["recorded", "not_provided"]


class CmeExpiryContext(SchemaModel):
    availability: Literal["provided", "not_provided"]
    expiry_selection: dict[str, Any] | None = None
    inputs: list[CmeExpiryModelInput] = Field(default_factory=list)


class CmeModelRecord(SchemaModel):
    availability: Literal["provided", "not_provided"]
    result_id: str | None = None
    status: str | None = None
    quality_status: Literal["pass", "fail", "unknown"] | None = None
    schema_version: str | None = None
    algorithm_version: str | None = None
    source_phase: Literal["PRELIMINARY", "FINAL"] | None = None
    computed_at: datetime | None = None
    input_known_at: datetime | None = None
    persisted_at: datetime | None = None
    recorded_conventions: dict[str, Any] | None = None
    black76_audit: dict[str, Any] | None = None
    model_qualification: Literal["not_provided"] = "not_provided"


class CmeQualityTimes(SchemaModel):
    source_available_at: list[datetime] = Field(default_factory=list)
    result_computed_at: datetime | None = None
    result_persisted_at: datetime | None = None
    document_generated_at: datetime | None = None
    document_persisted_at: datetime | None = None


class CmeQualityContextV1(SchemaModel):
    """Saved context only; it is neither a current eligibility nor permission check."""

    schema_version: Literal["cme_quality_context.v1"] = "cme_quality_context.v1"
    record_kind: Literal["research", "observation"]
    scope: CmeQualityScope = Field(default_factory=CmeQualityScope)
    trade_date: date
    snapshot_id: str
    source_phase: Literal["PRELIMINARY", "FINAL"]
    sources: list[CmeQualitySource] = Field(min_length=1)
    total: CmeTotalContext
    expiry: CmeExpiryContext
    selected_oi_scope: CmeSelectedOiScope | None = None
    model: CmeModelRecord
    times: CmeQualityTimes
    current_eligibility: Literal["not_evaluated"] = "not_evaluated"
    execution_permission: Literal[False] = False
