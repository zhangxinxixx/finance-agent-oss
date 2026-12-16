"""Public ADS contracts for the frozen XAUUSD plan and its quote overlay."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class ResearchResponse(BaseModel):
    asset: Literal["XAUUSD"]
    is_trade_instruction: Literal[False] = False


class LiveQuoteProjection(BaseModel):
    latest_spot_price: float | None = None
    latest_spot_closed_at: datetime | None = None
    source: str | None = None
    opportunity_id: str | None = None
    live_rr_at_latest_spot: float | None = None
    price_status: str


class IntradayPlanLatestResponse(ResearchResponse):
    schema_version: Literal["intraday_plan.latest_ads.v1"] = "intraday_plan.latest_ads.v1"
    status: Literal["available", "partial", "empty"]
    reason_code: str | None = None
    cost_assumption: dict[str, float]
    strategy_day: date | None = None
    current_batch: dict[str, Any] | None = None
    decision_card: dict[str, Any]
    option_price_map: dict[str, Any] | None = None
    live_quote_projection: LiveQuoteProjection
    data_quality: dict[str, Any]


class IntradayPlanByDayResponse(ResearchResponse):
    schema_version: Literal["intraday_plan.by_day_ads.v1"] = "intraday_plan.by_day_ads.v1"
    strategy_day: date
    batches: list[dict[str, Any]]
    opportunities: list[dict[str, Any]]
    positions: list[dict[str, Any]]
    visibility_summary: list[dict[str, Any]]


class IntradayAblationReportResponse(ResearchResponse):
    schema_version: Literal["intraday_plan.ablation_ads.v1"] = "intraday_plan.ablation_ads.v1"
    days: int
    status: Literal["available", "unavailable"]
    sample_basis: dict[str, Any] | None = None
    experiments: list[dict[str, Any]]
    reason: str | None = None


class ManualJournalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    opportunity_id: str = Field(min_length=1, max_length=64)
    record_kind: Literal["manual_execution_journal"] = "manual_execution_journal"
    is_trade_instruction: Literal[False] = False
    fill_price: float = Field(gt=0)
    filled_at: AwareDatetime
    exit_price: float | None = Field(default=None, gt=0)
    note: str | None = Field(default=None, max_length=1000)


class ManualJournalResponse(ManualJournalRequest):
    position_id: str
