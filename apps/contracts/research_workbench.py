"""Shared persisted workbench sections and factor identities."""
from __future__ import annotations

from typing import Any

from pydantic import Field, StrictStr, field_validator

from .common import ContractModel


FACTOR_REGISTRY = (
    ("real", "10Y 实际利率", "rates"),
    ("usd", "美元同窗响应", "rates"),
    ("curve", "短长期收益率与利差", "rates"),
    ("compensation", "市场通胀补偿", "rates"),
    ("broad-dollar", "广义美元背景", "rates"),
    ("fiscal-term", "财政供给与期限溢价", "rates"),
    ("cpi", "CPI 公布预期差", "macro"),
    ("inflation-trend", "统计通胀趋势与动量", "macro"),
    ("pce", "核心 PCE 下一发布", "macro"),
    ("growth", "增长就业及修订", "macro"),
    ("policy", "政策三态定价", "macro"),
    ("oil", "能源传导", "macro"),
    ("credit", "高收益信用利差", "liquidity"),
    ("funding-price", "隔夜融资价格", "liquidity"),
    ("funding-quantity", "准备金与资金数量", "liquidity"),
    ("execution-liquidity", "成交流动性与成本", "liquidity"),
    ("gld", "GLD 黄金持仓", "funds"),
    ("central-bank", "央行购金", "funds"),
    ("premium", "亚洲实物溢价", "funds"),
    ("cme", "CME 库存集中", "structure"),
    ("cftc", "CFTC 管理基金净仓", "structure"),
    ("ratio", "金银比", "structure"),
    ("price-response", "同窗价格与结构验证", "price"),
)


class WorkbenchSummary(ContractModel):
    title: StrictStr | None = None
    mechanism: StrictStr | None = None
    change: StrictStr | None = None
    counterevidence: StrictStr | None = None
    gap: StrictStr | None = None
    next_verification: StrictStr | None = None


class WorkbenchFocusSummary(ContractModel):
    id: StrictStr
    label: StrictStr
    factor_id: StrictStr
    identity: StrictStr | None = None
    fact_summary: StrictStr | None = None
    window: StrictStr | None = None
    mechanism: StrictStr | None = None
    price_response: StrictStr | None = None
    next_verification: StrictStr | None = None

    @field_validator("id", "label", "factor_id", mode="before")
    @classmethod
    def canonical_identity(cls, value):
        if not isinstance(value, str) or not value or value != value.strip():
            raise ValueError("identity must be a nonempty exact string")
        return value

    @field_validator("factor_id")
    @classmethod
    def registered_factor(cls, value):
        if value not in {item[0] for item in FACTOR_REGISTRY}:
            raise ValueError("unknown factor")
        return value


class WorkbenchCompetingExplanation(ContractModel):
    label: StrictStr | None = None
    evidence: StrictStr | None = None
    counterevidence: StrictStr | None = None
    next_verification: StrictStr | None = None
    status: StrictStr | None = None


class WorkbenchSections(ContractModel):
    # These are opaque saved chart/structured records, never generated text.
    causal_chain: list[dict[str, Any]] = Field(default_factory=list)
    cross_asset_response: dict[str, Any] | list[Any] | None = None
    daily_comparison: dict[str, Any] | list[Any] | None = None
    counterevidence: list[str] = Field(default_factory=list)
    reassessment_paths: list[dict[str, Any]] = Field(default_factory=list)
    summary: WorkbenchSummary | None = None
    focus_summaries: list[WorkbenchFocusSummary] = Field(default_factory=list)
    competing_explanations: list[WorkbenchCompetingExplanation] = Field(default_factory=list)
    saved_assessment: dict[str, Any] | None = None
    source_references: list[dict[str, Any]] = Field(default_factory=list)
