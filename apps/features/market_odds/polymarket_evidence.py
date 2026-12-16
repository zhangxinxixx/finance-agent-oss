"""Pure feature schema and builder for primary-source Polymarket market odds.

No network calls, no DB reads, no wall-clock dependency when ``generated_at`` is
supplied. Preserves exact byte-backed JSON pointers, contract IDs, bid/ask
spreads, liquidity/volume, and 24h/7d probability shifts.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

_US_EASTERN = ZoneInfo("America/New_York")

POLYMARKET_SCHEMA_VERSION = "polymarket_odds.v1"
POLYMARKET_PARSER_VERSION = "polymarket_gamma_parser.v1"
POLYMARKET_SOURCE_KIND = "polymarket_primary_odds"
POLYMARKET_ARTIFACT_NAME = "market_odds_evidence.json"

SUPPLEMENTAL_INFLUENCE_POLICY: dict[str, bool] = {
    "can_change_macro_regime": False,
    "can_set_strategy_direction": False,
    "can_block_readiness": False,
    "can_raise_confidence_alone": False,
    "can_support_existing_view": True,
    "can_weaken_existing_view": True,
    "can_add_watch_variables": True,
    "can_add_risk_points": True,
}

_MONTH_MAP = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_MONTH_ZH = {
    1: "1月", 2: "2月", 3: "3月", 4: "4月", 5: "5月", 6: "6月",
    7: "7月", 8: "8月", 9: "9月", 10: "10月", 11: "11月", 12: "12月",
}
_PRICE_STRIKE_RE = re.compile(
    r"(?P<arrow>[↑↓]|above|below|over|under|reach|hit|high|low)?\s*\$?(?P<price>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_MONTH_DAY_RE = re.compile(
    r"\b(?P<month>january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s+(?P<day>\d{1,2})(?:,?\s*(?P<year>20\d{2}))?\b",
    re.IGNORECASE,
)
_MONTH_ONLY_RE = re.compile(
    r"\b(?P<month>january|february|march|april|may|june|july|august|september|october|november|december)\b"
    r"(?:\s+(?P<year>20\d{2}))?",
    re.IGNORECASE,
)
_MAX_PRICE_LADDER_ITEMS = 8
_MAX_EVENT_ITEMS = 8


class TraditionalMarketReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    asset: str
    value: float | str | None = None
    unit: str = ""
    change_text: str | None = None
    observed_at: str | None = None
    source: str
    status: Literal["available", "stale", "unavailable"] = "available"
    note: str | None = None


class PolymarketOddsItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    panel_id: str
    group_key: str
    event_title: str
    event_slug: str
    event_url: str
    asset: str
    event_type: Literal["price_level", "policy_outcome", "event_outcome"]
    predicate: str
    direction: Literal["up", "down", "neutral", "event"]
    target_value: float | str
    target_unit: str
    horizon_start: str
    horizon_end: str
    timezone: str = "UTC"
    probability: float = Field(ge=0.0, le=1.0)
    probability_raw: str
    probability_semantics: str
    outcome_label: str
    raw_outcome_label: str
    change_24h: float | None = None  # percentage points, e.g. -14.0 means -14.0pp
    change_1w: float | None = None   # percentage points
    best_bid: float | None = None
    best_ask: float | None = None
    spread_pp: float | None = None
    volume_24h_usd: float | None = None
    liquidity_usd: float | None = None
    contract_id: str
    mutually_exclusive: bool | None = None
    settlement_rule_excerpt: str | None = None
    settlement_rule_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    quote_origin: Literal["primary_quote"] = "primary_quote"
    quote_observed_at: str
    extraction_confidence: float = Field(ge=0.0, le=1.0)
    extraction_status: Literal["accepted", "needs_review", "rejected"]
    validation_flags: list[str] = Field(default_factory=list)
    anchor_kind: Literal["json"] = "json"
    anchor_status: Literal["anchored", "unproven"] = "anchored"
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_locator: str
    source_path: str | None = None
    source_url: str
    source_ref: str | None = None
    page_no: int | None = None
    figure_id: str | None = None
    bbox: list[int] | None = None
    ocr_text: str
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_json_anchor(self) -> "PolymarketOddsItem":
        if not re.fullmatch(r"/events/\d+/markets/\d+", self.source_locator):
            raise ValueError("source_locator must be a valid /events/{i}/markets/{j} JSON pointer")
        if self.anchor_status == "anchored" and not self.source_sha256:
            raise ValueError("anchored Polymarket item requires source_sha256")
        if self.extraction_status == "accepted" and self.anchor_status != "anchored":
            raise ValueError("accepted Polymarket item must be byte-backed and anchored")
        return self


class PolymarketOddsDiagnostic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    source_locator: str | None = None
    event_slug: str | None = None
    contract_id: str | None = None


class PolymarketOddsSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["polymarket_odds.v1"] = POLYMARKET_SCHEMA_VERSION
    feature_id: str
    snapshot_id: str
    article_id: str
    report_id: str
    trade_date: str
    published_at: str
    generated_at: str
    source_kind: Literal["polymarket_primary_odds"] = POLYMARKET_SOURCE_KIND
    platform_id: Literal["polymarket"] = "polymarket"
    data_category: Literal["external_opinion"] = "external_opinion"
    provider_role: Literal["supplemental_source"] = "supplemental_source"
    source_verification_status: Literal["single_source", "multi_source_supported", "conflicted"] = "single_source"
    extraction_status: Literal["accepted", "needs_review", "rejected"]
    collection_status: Literal["ok", "partial", "failed"] = "ok"
    parser_version: str = POLYMARKET_PARSER_VERSION
    panel_count: int = Field(ge=0)
    event_count: int = Field(ge=0)
    items: list[PolymarketOddsItem] = Field(default_factory=list)
    traditional_references: list[TraditionalMarketReference] = Field(default_factory=list)
    internal_reference_events: list[dict[str, Any]] = Field(default_factory=list)
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    diagnostics: list[PolymarketOddsDiagnostic] = Field(default_factory=list)
    influence_policy: dict[str, bool] = Field(default_factory=lambda: dict(SUPPLEMENTAL_INFLUENCE_POLICY))


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _parse_yes_probability(market: dict[str, Any]) -> float | None:
    raw = market.get("outcomePrices")
    if raw is None:
        return None
    prices: Any = raw
    if isinstance(raw, str):
        try:
            prices = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if not isinstance(prices, list) or not prices:
        return None
    yes = _finite_float(prices[0])
    if yes is None or not (0.0 <= yes <= 1.0):
        return None
    return yes


def _parse_iso_date(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            # Polymarket US market endDates like 2027-01-01T04:59:00Z represent
            # 23:59 US Eastern of the preceding calendar day (e.g. Dec 31 / FOMC day).
            return parsed.astimezone(_US_EASTERN).date().isoformat()
        return parsed.date().isoformat()
    except ValueError:
        return None


def _classify_asset_and_unit(group_key: str, event_title: str, slug: str) -> tuple[str, str]:
    lower = f"{event_title} {slug}".lower()
    if group_key == "precious_metals":
        if "silver" in lower or "xagusd" in lower or "(si)" in lower:
            return "XAGUSD", "USD_per_oz"
        return "XAUUSD", "USD_per_oz"
    if group_key == "oil":
        if "brent" in lower:
            return "BRENT", "USD_per_bbl"
        return "WTI", "USD_per_bbl"
    if group_key == "policy_fed":
        return "FED_POLICY_RATE", "bp"
    if group_key == "macro_economy":
        if "cpi" in lower or "pce" in lower or "inflation" in lower:
            return "MACRO_INFLATION", "percent"
        if "unemployment" in lower or "payroll" in lower or "jobs" in lower:
            return "MACRO_LABOR", "percent"
        return "MACRO_GROWTH", "event"
    if group_key == "geopolitics":
        if "hormuz" in lower:
            return "STRAIT_OF_HORMUZ", "event"
        if "iran" in lower:
            return "GEOPOLITICS_IRAN", "event"
        return "GEOPOLITICS", "event"
    return "OTHER", "event"


def _extract_month_zh(text: str) -> str:
    match = _MONTH_ONLY_RE.search(text or "")
    if not match:
        return ""
    month_num = _MONTH_MAP.get(match.group("month").lower())
    return _MONTH_ZH.get(month_num, "") if month_num else ""


def _parse_market_semantics(
    *,
    group_key: str,
    asset: str,
    default_unit: str,
    event_title: str,
    event_slug: str,
    market: dict[str, Any],
    trade_date: str,
) -> dict[str, Any]:
    raw_label = str(market.get("groupItemTitle") or market.get("question") or "").strip()
    question = str(market.get("question") or raw_label).strip()
    lower_title = event_title.lower()
    lower_label = raw_label.lower()
    lower_q = question.lower()
    month_zh = _extract_month_zh(event_title)

    horizon_end = _parse_iso_date(market.get("endDate")) or _parse_iso_date(market.get("endDateIso")) or ""
    date_match = _MONTH_DAY_RE.search(raw_label) or _MONTH_DAY_RE.search(question)
    if date_match:
        month_num = _MONTH_MAP.get(date_match.group("month").lower())
        day_num = int(date_match.group("day"))
        year_num = int(date_match.group("year") or trade_date[:4])
        if month_num and 1 <= day_num <= 31:
            candidate = f"{year_num:04d}-{month_num:02d}-{day_num:02d}"
            # If the month is earlier than current trade month (e.g. Jan in Dec), roll to next year
            if not date_match.group("year") and candidate < trade_date and month_num <= 3 and int(trade_date[5:7]) >= 10:
                candidate = f"{year_num + 1:04d}-{month_num:02d}-{day_num:02d}"
            horizon_end = candidate

    # 1. Price ladder markets (Gold, Silver, WTI, Brent)
    if asset in {"XAUUSD", "XAGUSD", "WTI", "BRENT"} and any(
        k in lower_title for k in ("hit", "reach", "price", "high", "low")
    ):
        asset_zh = {
            "XAUUSD": "现货黄金" if "xauusd" in event_slug.lower() else "COMEX 黄金(GC)",
            "XAGUSD": "现货白银",
            "WTI": "WTI 原油",
            "BRENT": "布伦特原油",
        }[asset]
        if "all time high" in lower_title:
            date_suffix = raw_label
            return {
                "event_type": "event_outcome",
                "predicate": "touch_all_time_high",
                "direction": "up",
                "target_value": "ATH",
                "target_unit": default_unit,
                "probability_semantics": "ever_touch_before_horizon",
                "outcome_label": f"{asset_zh} 创历史新高：{date_suffix}",
                "horizon_end": horizon_end,
            }
        match = _PRICE_STRIKE_RE.search(raw_label) or _PRICE_STRIKE_RE.search(question)
        if match:
            price = float(match.group("price").replace(",", ""))
            arrow = (match.group("arrow") or "").lower()
            is_down = arrow in {"↓", "below", "under", "low"} or "(low)" in lower_label or "dip" in lower_q or "fall" in lower_q or "below" in lower_q
            direction: Literal["up", "down"] = "down" if is_down else "up"
            predicate = "touch_below" if is_down else "touch_above"
            arrow_sym = "↓" if is_down else "↑"
            price_fmt = f"${price:,.0f}" if price >= 100 and price.is_integer() else f"${price:,.2f}".rstrip("0").rstrip(".")
            window_prefix = f"{month_zh}内" if month_zh else "期限内"
            return {
                "event_type": "price_level",
                "predicate": predicate,
                "direction": direction,
                "target_value": price,
                "target_unit": default_unit,
                "probability_semantics": "ever_touch_before_horizon",
                "outcome_label": f"{asset_zh} {window_prefix}触及 {arrow_sym} {price_fmt}",
                "horizon_end": horizon_end,
            }

    # 2. Fed FOMC policy decision
    if asset == "FED_POLICY_RATE":
        meeting_prefix = f"美联储 {month_zh}议息" if month_zh else "美联储利率决议"
        if "fed decision" in lower_title:
            if "50+" in lower_label and ("increase" in lower_label or "hike" in lower_label):
                return {
                    "event_type": "policy_outcome", "predicate": "hike_50bp_plus", "direction": "up",
                    "target_value": 50.0, "target_unit": "bp",
                    "probability_semantics": "event_occurs_before_horizon",
                    "outcome_label": f"{meeting_prefix}：加息 ≥50bp",
                    "horizon_end": horizon_end,
                }
            if "25" in lower_label and ("increase" in lower_label or "hike" in lower_label):
                return {
                    "event_type": "policy_outcome", "predicate": "hike_25bp", "direction": "up",
                    "target_value": 25.0, "target_unit": "bp",
                    "probability_semantics": "event_occurs_before_horizon",
                    "outcome_label": f"{meeting_prefix}：加息 25bp",
                    "horizon_end": horizon_end,
                }
            if "no change" in lower_label or "unchanged" in lower_label or "hold" in lower_label:
                return {
                    "event_type": "policy_outcome", "predicate": "hold", "direction": "neutral",
                    "target_value": 0.0, "target_unit": "bp",
                    "probability_semantics": "event_occurs_before_horizon",
                    "outcome_label": f"{meeting_prefix}：维持利率不变",
                    "horizon_end": horizon_end,
                }
            if "50+" in lower_label and ("decrease" in lower_label or "cut" in lower_label):
                return {
                    "event_type": "policy_outcome", "predicate": "cut_50bp_plus", "direction": "down",
                    "target_value": -50.0, "target_unit": "bp",
                    "probability_semantics": "event_occurs_before_horizon",
                    "outcome_label": f"{meeting_prefix}：降息 ≥50bp",
                    "horizon_end": horizon_end,
                }
            if "25" in lower_label and ("decrease" in lower_label or "cut" in lower_label):
                return {
                    "event_type": "policy_outcome", "predicate": "cut_25bp", "direction": "down",
                    "target_value": -25.0, "target_unit": "bp",
                    "probability_semantics": "event_occurs_before_horizon",
                    "outcome_label": f"{meeting_prefix}：降息 25bp",
                    "horizon_end": horizon_end,
                }
        return {
            "event_type": "policy_outcome", "predicate": "policy_path_bucket", "direction": "event",
            "target_value": raw_label or event_title, "target_unit": "event",
            "probability_semantics": "event_occurs_before_horizon",
            "outcome_label": f"美联储利率路径：{raw_label}" if raw_label else event_title,
            "horizon_end": horizon_end,
        }

    # 3. US Macro (CPI / PCE / Unemployment / Recession)
    if group_key == "macro_economy":
        if "core cpi" in lower_title:
            metric = "美国核心 CPI 环比" if "mom" in lower_title else "美国核心 CPI 同比"
            prefix = f"{month_zh}{metric}" if month_zh else metric
            return {
                "event_type": "event_outcome", "predicate": "release_bucket", "direction": "event",
                "target_value": raw_label or "bucket", "target_unit": "percent",
                "probability_semantics": "end_in_range",
                "outcome_label": f"{prefix}：{raw_label}",
                "horizon_end": horizon_end,
            }
        if "core pce" in lower_title:
            metric = "美国核心 PCE 环比" if "mom" in lower_title else "美国核心 PCE 同比"
            prefix = f"{month_zh}{metric}" if month_zh else metric
            return {
                "event_type": "event_outcome", "predicate": "release_bucket", "direction": "event",
                "target_value": raw_label or "bucket", "target_unit": "percent",
                "probability_semantics": "end_in_range",
                "outcome_label": f"{prefix}：{raw_label}",
                "horizon_end": horizon_end,
            }
        if "unemployment" in lower_title:
            prefix = f"美国{month_zh}失业率" if month_zh else "美国失业率"
            return {
                "event_type": "event_outcome", "predicate": "release_bucket", "direction": "event",
                "target_value": raw_label or "bucket", "target_unit": "percent",
                "probability_semantics": "end_in_range",
                "outcome_label": f"{prefix}：{raw_label}",
                "horizon_end": horizon_end,
            }
        if "recession" in lower_title:
            return {
                "event_type": "event_outcome", "predicate": "recession_occurs", "direction": "down",
                "target_value": "US_RECESSION", "target_unit": "event",
                "probability_semantics": "event_occurs_before_horizon",
                "outcome_label": f"美国经济衰退（{event_title}）" if raw_label == question else f"美国经济衰退：{raw_label}",
                "horizon_end": horizon_end,
            }

    # 4. Geopolitics (Hormuz / US-Iran / Israel-Iran)
    if group_key == "geopolitics":
        if "hormuz" in lower_title:
            subj = "霍尔木兹海峡恢复正常通行"
        elif "us-iran" in event_slug.lower() or "us-iran" in lower_title:
            subj = "美伊有效停火延续"
        elif "israel" in lower_title and "iran" in lower_title and "ceasefire" in lower_title:
            subj = "以伊停火延续"
        elif "airspace" in lower_title:
            subj = "伊朗全面关闭领空"
        else:
            subj = event_title
        label_part = raw_label if raw_label and raw_label != question else (horizon_end or event_title)
        return {
            "event_type": "event_outcome", "predicate": "geopolitical_event", "direction": "event",
            "target_value": label_part, "target_unit": "event",
            "probability_semantics": "event_occurs_before_horizon",
            "outcome_label": f"{subj}（{label_part}）" if label_part != subj else subj,
            "horizon_end": horizon_end,
        }

    return {
        "event_type": "event_outcome",
        "predicate": "occurs",
        "direction": "event",
        "target_value": raw_label or event_title,
        "target_unit": default_unit,
        "probability_semantics": "event_occurs_before_horizon",
        "outcome_label": f"{event_title}：{raw_label}" if raw_label and raw_label != event_title else event_title,
        "horizon_end": horizon_end,
    }


def _select_active_markets(
    *,
    event_markets: list[tuple[int, dict[str, Any], float, dict[str, Any]]],
    is_price_ladder: bool,
) -> list[tuple[int, dict[str, Any], float, dict[str, Any]]]:
    if not event_markets:
        return []
    if is_price_ladder:
        # Exclude extreme settled/dead tails (<0.5% or >99.5%) unless significant 24h move
        meaningful = [
            row for row in event_markets
            if (0.005 <= row[2] <= 0.995)
            or abs(_finite_float(row[1].get("oneDayPriceChange")) or 0.0) >= 0.02
        ]
        pool = meaningful if meaningful else event_markets
        ups = [r for r in pool if r[3]["direction"] == "up"]
        downs = [r for r in pool if r[3]["direction"] == "down"]
        # Pick highest-signal strikes on each side: prioritize near-the-money (higher prob) + active 24h movement
        def _rank_ladder(row: tuple[int, dict[str, Any], float, dict[str, Any]]) -> tuple[float, float, float]:
            m, prob = row[1], row[2]
            move = abs(_finite_float(m.get("oneDayPriceChange")) or 0.0)
            vol = _finite_float(m.get("volume24hr")) or 0.0
            # Favor active range 2%..95% and strong movers
            active_band = 1.0 if 0.02 <= prob <= 0.95 else 0.0
            return (active_band, move * 4.0 + prob, vol)

        chosen_up = sorted(ups, key=_rank_ladder, reverse=True)[:4]
        chosen_down = sorted(downs, key=_rank_ladder, reverse=True)[:4]
        chosen = chosen_up + chosen_down
        if not chosen:
            chosen = sorted(pool, key=_rank_ladder, reverse=True)[:_MAX_PRICE_LADDER_ITEMS]
        # Sort nicely: upside strikes high->low, then downside strikes high->low
        def _display_order(row: tuple[int, dict[str, Any], float, dict[str, Any]]) -> tuple[int, float]:
            d = row[3]["direction"]
            val = row[3]["target_value"]
            num = float(val) if isinstance(val, (int, float)) else 0.0
            return (0 if d == "up" else 1, -num)

        return sorted(chosen, key=_display_order)[:_MAX_PRICE_LADDER_ITEMS]

    # For FOMC / macro / geopolitical events: keep all major active options up to limit, sorted by probability desc
    def _rank_event(row: tuple[int, dict[str, Any], float, dict[str, Any]]) -> tuple[float, float]:
        m, prob = row[1], row[2]
        move = abs(_finite_float(m.get("oneDayPriceChange")) or 0.0)
        return (prob + move * 0.5, _finite_float(m.get("volume24hr")) or 0.0)

    filtered = [r for r in event_markets if r[2] >= 0.005 or abs(_finite_float(r[1].get("oneDayPriceChange")) or 0.0) >= 0.01]
    pool = filtered if filtered else event_markets
    return sorted(pool, key=_rank_event, reverse=True)[:_MAX_EVENT_ITEMS]


def build_polymarket_odds_snapshot(
    raw_payload: dict[str, Any],
    *,
    raw_bytes: bytes | None = None,
    raw_path: str | None = None,
    snapshot_id: str | None = None,
    generated_at: str | None = None,
    traditional_references: list[TraditionalMarketReference | dict[str, Any]] | None = None,
    internal_reference_events: list[dict[str, Any]] | None = None,
) -> PolymarketOddsSnapshot:
    """Build a normalized, byte-backed PolymarketOddsSnapshot from raw Gamma API payload."""

    resolved_snapshot_id = str(snapshot_id or raw_payload.get("snapshot_id") or "polymarket-unknown")
    collected_at = str(raw_payload.get("collected_at") or generated_at or datetime.now(timezone.utc).isoformat())
    generated = generated_at or datetime.now(timezone.utc).isoformat()
    trade_date = str(raw_payload.get("trade_date") or collected_at[:10])
    collection_status = str(raw_payload.get("status") or "ok")
    if collection_status not in {"ok", "partial", "failed"}:
        collection_status = "partial"

    input_sha256: str | None = None
    byte_backed = False
    if raw_bytes is not None:
        input_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        try:
            decoded = json.loads(raw_bytes)
            byte_backed = json.dumps(decoded, sort_keys=True, ensure_ascii=False) == json.dumps(
                raw_payload, sort_keys=True, ensure_ascii=False
            )
        except (ValueError, UnicodeError):
            byte_backed = False

    events = raw_payload.get("events") if isinstance(raw_payload.get("events"), list) else []
    items: list[PolymarketOddsItem] = []
    diagnostics: list[PolymarketOddsDiagnostic] = []

    top_source_refs: list[dict[str, Any]] = [
        {
            "source": "polymarket_gamma_api",
            "source_kind": POLYMARKET_SOURCE_KIND,
            "url": raw_payload.get("api_base_url") or "https://gamma-api.polymarket.com",
            "path": raw_path,
            "sha256": input_sha256,
            "collected_at": collected_at,
        }
    ]

    active_event_count = 0
    for event_index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        slug = str(event.get("slug") or "").strip()
        event_title = str(event.get("title") or slug).strip()
        event_url = str(event.get("_event_url") or f"https://polymarket.com/event/{slug}").strip()
        group_key = str(event.get("_topic_group") or "other_assets").strip()
        asset, default_unit = _classify_asset_and_unit(group_key, event_title, slug)
        event_end_date = _parse_iso_date(event.get("endDate")) or ""
        event_desc = str(event.get("description") or "").strip()
        neg_risk = event.get("negRisk") if isinstance(event.get("negRisk"), bool) else None
        markets = event.get("markets") if isinstance(event.get("markets"), list) else []

        parsed_rows: list[tuple[int, dict[str, Any], float, dict[str, Any]]] = []
        for market_index, market in enumerate(markets):
            if not isinstance(market, dict):
                continue
            if market.get("closed") is True or market.get("active") is False:
                continue
            prob = _parse_yes_probability(market)
            if prob is None:
                diagnostics.append(
                    PolymarketOddsDiagnostic(
                        code="missing_or_invalid_probability",
                        message="Skipped market without valid outcomePrices",
                        source_locator=f"/events/{event_index}/markets/{market_index}",
                        event_slug=slug,
                        contract_id=str(market.get("id") or ""),
                    )
                )
                continue
            semantics = _parse_market_semantics(
                group_key=group_key,
                asset=asset,
                default_unit=default_unit,
                event_title=event_title,
                event_slug=slug,
                market=market,
                trade_date=trade_date,
            )
            if not semantics["horizon_end"] and event_end_date:
                semantics["horizon_end"] = event_end_date
            parsed_rows.append((market_index, market, prob, semantics))

        is_price_ladder = asset in {"XAUUSD", "XAGUSD", "WTI", "BRENT"} and any(
            row[3]["event_type"] == "price_level" for row in parsed_rows
        )
        chosen = _select_active_markets(event_markets=parsed_rows, is_price_ladder=is_price_ladder)
        if chosen:
            active_event_count += 1

        for market_index, market, prob, semantics in chosen:
            contract_id = str(market.get("id") or f"{slug}:{market_index}")
            locator = f"/events/{event_index}/markets/{market_index}"
            change_1d_raw = _finite_float(market.get("oneDayPriceChange"))
            change_1w_raw = _finite_float(market.get("oneWeekPriceChange"))
            change_24h = round(change_1d_raw * 100.0, 2) if change_1d_raw is not None else None
            change_1w = round(change_1w_raw * 100.0, 2) if change_1w_raw is not None else None
            best_bid = _finite_float(market.get("bestBid"))
            best_ask = _finite_float(market.get("bestAsk"))
            spread_pp = (
                round((best_ask - best_bid) * 100.0, 2)
                if best_bid is not None and best_ask is not None and best_ask >= best_bid
                else None
            )
            volume_24h = _finite_float(market.get("volume24hr"))
            liquidity = _finite_float(market.get("liquidityNum") or market.get("liquidity"))
            rule_text = str(market.get("description") or event_desc or "").strip()
            rule_excerpt = rule_text[:280] if rule_text else None
            rule_hash = hashlib.sha256(rule_text.encode("utf-8")).hexdigest() if rule_text else None

            flags: list[str] = []
            if not byte_backed:
                flags.append("unproven_raw_bytes")
            if not semantics["horizon_end"]:
                flags.append("missing_horizon")
            if (liquidity is None or liquidity < 300.0) and (volume_24h is None or volume_24h < 100.0):
                flags.append("low_liquidity")
            if spread_pp is not None and spread_pp > 25.0:
                flags.append("wide_bid_ask_spread")

            hard_block = {"unproven_raw_bytes", "missing_horizon"}
            if not any(f in hard_block for f in flags) and not any(
                f in {"low_liquidity", "wide_bid_ask_spread"} for f in flags
            ):
                item_status: Literal["accepted", "needs_review", "rejected"] = "accepted"
                confidence = 0.96
            else:
                item_status = "needs_review"
                confidence = 0.72 if not any(f in hard_block for f in flags) else 0.4

            prob_pct_str = f"{prob * 100:.1f}%"
            raw_outcome = str(market.get("groupItemTitle") or market.get("question") or semantics["outcome_label"]).strip()
            ocr_summary = (
                f"{event_title} | {raw_outcome} | YES={prob_pct_str}"
                + (f" | 24h={change_24h:+.1f}pp" if change_24h is not None else "")
                + (f" | liq=${liquidity:,.0f}" if liquidity is not None else "")
            )
            item_id = f"pm:{contract_id}"
            item_refs = [
                {
                    "source": "polymarket",
                    "source_kind": POLYMARKET_SOURCE_KIND,
                    "platform_id": "polymarket",
                    "event_slug": slug,
                    "contract_id": contract_id,
                    "url": event_url,
                    "source_url": event_url,
                    "path": raw_path,
                    "sha256": input_sha256 if byte_backed else None,
                    "locator": locator,
                    "observed_at": collected_at,
                }
            ]
            items.append(
                PolymarketOddsItem(
                    item_id=item_id,
                    panel_id=slug,
                    group_key=group_key,
                    event_title=event_title,
                    event_slug=slug,
                    event_url=event_url,
                    asset=asset,
                    event_type=semantics["event_type"],
                    predicate=semantics["predicate"],
                    direction=semantics["direction"],
                    target_value=semantics["target_value"],
                    target_unit=semantics["target_unit"],
                    horizon_start=trade_date,
                    horizon_end=semantics["horizon_end"] or trade_date,
                    timezone="UTC",
                    probability=round(prob, 6),
                    probability_raw=prob_pct_str,
                    probability_semantics=semantics["probability_semantics"],
                    outcome_label=semantics["outcome_label"],
                    raw_outcome_label=raw_outcome,
                    change_24h=change_24h,
                    change_1w=change_1w,
                    best_bid=best_bid,
                    best_ask=best_ask,
                    spread_pp=spread_pp,
                    volume_24h_usd=round(volume_24h, 2) if volume_24h is not None else None,
                    liquidity_usd=round(liquidity, 2) if liquidity is not None else None,
                    contract_id=contract_id,
                    mutually_exclusive=neg_risk,
                    settlement_rule_excerpt=rule_excerpt,
                    settlement_rule_hash=rule_hash,
                    quote_origin="primary_quote",
                    quote_observed_at=collected_at,
                    extraction_confidence=confidence,
                    extraction_status=item_status,
                    validation_flags=flags,
                    anchor_kind="json",
                    anchor_status="anchored" if byte_backed else "unproven",
                    source_sha256=input_sha256 if byte_backed else None,
                    source_locator=locator,
                    source_path=raw_path,
                    source_url=event_url,
                    source_ref=f"polymarket:{slug}:{contract_id}",
                    ocr_text=ocr_summary,
                    source_refs=item_refs,
                    evidence_refs=item_refs,
                )
            )

    accepted_count = sum(1 for item in items if item.extraction_status == "accepted")
    if accepted_count > 0 and byte_backed:
        extraction_status: Literal["accepted", "needs_review", "rejected"] = "accepted"
    elif items:
        extraction_status = "needs_review"
    else:
        extraction_status = "rejected"

    refs_validated = [
        ref if isinstance(ref, TraditionalMarketReference) else TraditionalMarketReference.model_validate(ref)
        for ref in (traditional_references or [])
    ]

    return PolymarketOddsSnapshot(
        schema_version=POLYMARKET_SCHEMA_VERSION,
        feature_id=f"polymarket-market-odds:{resolved_snapshot_id}:{input_sha256 or 'unproven'}",
        snapshot_id=resolved_snapshot_id,
        article_id=resolved_snapshot_id,
        report_id=f"polymarket:{resolved_snapshot_id}",
        trade_date=trade_date,
        published_at=collected_at,
        generated_at=generated,
        source_kind=POLYMARKET_SOURCE_KIND,
        platform_id="polymarket",
        data_category="external_opinion",
        provider_role="supplemental_source",
        source_verification_status="single_source",
        extraction_status=extraction_status,
        collection_status=collection_status,
        parser_version=POLYMARKET_PARSER_VERSION,
        panel_count=len({item.panel_id for item in items if item.extraction_status != "rejected"}),
        event_count=active_event_count,
        items=items,
        traditional_references=refs_validated,
        internal_reference_events=[dict(e) for e in (internal_reference_events or []) if isinstance(e, dict)],
        source_refs=top_source_refs,
        diagnostics=diagnostics,
    )


def write_polymarket_odds_snapshot(snapshot: PolymarketOddsSnapshot, *, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / POLYMARKET_ARTIFACT_NAME
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(snapshot.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target
