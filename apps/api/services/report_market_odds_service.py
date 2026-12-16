from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from apps.analysis.services.market_odds_comparison import compare_market_odds
from apps.api.schemas.market_odds_evidence import (
    MarketOddsAnalysisContext,
    MarketOddsEvidenceGroup,
    MarketOddsEvidenceViewModel,
    MarketOddsHistoryResponse,
    MarketOddsSnapshotSummary,
)
from apps.features.jin10.schemas.market_odds import Jin10MarketOddsEvidence
from apps.features.market_odds.polymarket_evidence import (
    POLYMARKET_ARTIFACT_NAME,
    PolymarketOddsSnapshot,
)

_GROUPS = (
    ("precious_metals", "黄金 / 白银", {"XAUUSD", "XAGUSD"}),
    ("oil", "WTI / 原油", {"WTI", "BRENT"}),
    ("policy_fed", "美联储与利率路径", {"FED_POLICY_RATE"}),
    ("geopolitics", "地缘局势（中东 / 霍尔木兹）", {"GEOPOLITICS_IRAN", "STRAIT_OF_HORMUZ", "GEOPOLITICS"}),
    ("macro_economy", "宏观经济、通胀与就业", {"MACRO_INFLATION", "MACRO_LABOR", "MACRO_GROWTH"}),
    ("fx", "外汇（美元 / 日元）", {"USDJPY"}),
    ("equity", "美股 / 科技", {"EQUITY_TECH", "SPX", "NDX"}),
    ("other_assets", "其他资产", set()),
)
_FRESH_MAX_HOURS = 72
_STALE_MAX_HOURS = 168
_LEGACY_0730_ARTICLE_ID = "20260730T065924Z-1a6b0801"


def _iter_polymarket_feature_dirs(storage_root: Path):
    base = storage_root / "features" / "market_odds" / "polymarket"
    if not base.is_dir():
        return
    for date_dir in sorted((item for item in base.iterdir() if item.is_dir()), reverse=True):
        for snap_dir in sorted((item for item in date_dir.iterdir() if item.is_dir()), reverse=True):
            if (snap_dir / POLYMARKET_ARTIFACT_NAME).is_file():
                yield date_dir.name, snap_dir.name


def _iter_market_odds_feature_dirs(storage_root: Path):
    entries: list[tuple[str, str, str]] = []
    for trade_date, snap_id in _iter_polymarket_feature_dirs(storage_root):
        entries.append((trade_date, snap_id, "polymarket"))
    base = storage_root / "features" / "jin10"
    if base.is_dir():
        for date_dir in sorted((item for item in base.iterdir() if item.is_dir()), reverse=True):
            for article_dir in sorted((item for item in date_dir.iterdir() if item.is_dir()), reverse=True):
                if (article_dir / "market_odds_evidence.json").is_file():
                    entries.append((date_dir.name, article_dir.name, "jin10"))
    # Sort newest trade_date first; prefer primary polymarket over legacy jin10 on same date
    entries.sort(key=lambda row: (row[0], 1 if row[2] == "polymarket" else 0, row[1]), reverse=True)
    for trade_date, article_id, _kind in entries:
        yield trade_date, article_id


def _load_polymarket_latest_attempt(storage_root: Path) -> dict[str, Any] | None:
    path = storage_root / "outputs" / "market_odds" / "polymarket" / "latest_attempt.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _load_polymarket_thematic_analysis(
    *,
    storage_root: Path,
    trade_date: str,
    snapshot_id: str,
) -> dict[str, Any] | None:
    path = storage_root / "outputs" / "market_odds" / "polymarket" / trade_date / snapshot_id / "analysis.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def load_report_market_odds_view(*, storage_root: Path, trade_date: str | None, article_id: str) -> MarketOddsEvidenceViewModel | None:
    if trade_date:
        pm_path = storage_root / "features" / "market_odds" / "polymarket" / trade_date / article_id / POLYMARKET_ARTIFACT_NAME
        if pm_path.is_file():
            try:
                pm_feature = PolymarketOddsSnapshot.model_validate_json(pm_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, ValidationError, json.JSONDecodeError):
                pm_feature = None
            if pm_feature is not None:
                thematic = _load_polymarket_thematic_analysis(
                    storage_root=storage_root,
                    trade_date=trade_date,
                    snapshot_id=article_id,
                )
                internal_odds = list(pm_feature.internal_reference_events) + _load_internal_market_odds(
                    storage_root=storage_root,
                    trade_date=trade_date,
                )
                return build_polymarket_market_odds_view(
                    pm_feature,
                    internal_market_odds=internal_odds,
                    thematic_analysis=thematic,
                    latest_attempt=_load_polymarket_latest_attempt(storage_root),
                )

    candidates = []
    if trade_date:
        candidates.extend([
            storage_root / "features" / "jin10" / trade_date / article_id / "market_odds_evidence.json",
            storage_root / "outputs" / "jin10" / trade_date / article_id / "market_odds_evidence.json",
        ])
    for path in candidates:
        if not path.is_file():
            continue
        try:
            feature = Jin10MarketOddsEvidence.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, ValidationError, json.JSONDecodeError):
            continue
        output_figures_dir = storage_root / "outputs" / "jin10" / trade_date / article_id / "figures"
        return build_market_odds_view(
            feature,
            asset_base_url=f"/api/jin10/report-bundle/{trade_date}/{article_id}/asset/figures/",
            output_figures_dir=output_figures_dir,
            internal_market_odds=_load_internal_market_odds(storage_root=storage_root, trade_date=trade_date),
            agent_analysis=_load_accepted_agent_analysis(
                storage_root=storage_root,
                trade_date=trade_date,
                article_id=article_id,
            ),
        )
    return None


def load_latest_report_market_odds_view(*, storage_root: Path) -> MarketOddsEvidenceViewModel | None:
    for trade_date, article_id in _iter_market_odds_feature_dirs(storage_root):
        view = load_report_market_odds_view(
            storage_root=storage_root,
            trade_date=trade_date,
            article_id=article_id,
        )
        if view is not None:
            return view
    return None


def list_report_market_odds_history(*, storage_root: Path, limit: int = 20) -> MarketOddsHistoryResponse:
    items: list[MarketOddsSnapshotSummary] = []
    for trade_date, article_id in _iter_market_odds_feature_dirs(storage_root):
        view = load_report_market_odds_view(
            storage_root=storage_root,
            trade_date=trade_date,
            article_id=article_id,
        )
        if view is None:
            continue
        assets = sorted(
            {
                str(item.get("asset") or "").strip()
                for item in view.evidence_items
                if str(item.get("asset") or "").strip()
            }
        )
        summary = view.quality_summary
        items.append(
            MarketOddsSnapshotSummary(
                trade_date=view.trade_date,
                article_id=view.article_id,
                report_id=view.report_id,
                as_of=view.as_of,
                source_kind=view.source_kind,
                headline=view.headline,
                source_verification_status=view.source_verification_status,
                extraction_status=view.extraction_status,
                panel_count=view.panel_count,
                item_count=int(summary.get("total_items") or len(view.evidence_items)),
                accepted_item_count=int(summary.get("accepted_items") or 0),
                needs_review_item_count=int(summary.get("needs_review_items") or 0),
                assets=assets,
                has_gold_silver=any(asset in {"XAUUSD", "XAGUSD"} for asset in assets),
                image_available_count=int(summary.get("image_available_count") or 0),
            )
        )
        if len(items) >= limit:
            break
    return MarketOddsHistoryResponse(items=items, count=len(items))


_FIG_ASSETS = {
    "reportory_item_001": ("FED_POLICY_RATE", "美联储加息"),
    "reportory_item_002": ("GEOPOLITICS_IRAN", "美伊有效停火"),
    "reportory_item_003": ("MACRO_LABOR", "美国7月失业率"),
    "reportory_item_004": ("STRAIT_OF_HORMUZ", "霍尔木兹海峡恢复正常通行"),
    "reportory_item_005": ("STRAIT_OF_HORMUZ", "美国收取霍尔木兹通行费"),
    "reportory_item_006": ("GEOPOLITICS_IRAN", "美伊最终核协议"),
    "reportory_item_007": ("MACRO_LABOR", "美国7月新增就业"),
    "reportory_item_008": ("USDJPY", "美元兑日元"),
    "reportory_item_009": ("GEOPOLITICS_IRAN", "伊朗退出MOU谈判"),
    "reportory_item_010": ("MACRO_GROWTH", "美国经济状态"),
}


def _heal_and_validate_evidence_item(
    item: dict[str, Any],
    *,
    published_at: str,
    article_id: str | None = None,
) -> bool:
    label = str(item.get("outcome_label") or "").strip()
    if not label or label in {")", "）", "，", ",", "不低于", "不高于"}:
        return False
    if re.match(r"^\d+\.?$", label):  # Drop fragmented numbers like "4.", "1", "3", "4"
        return False
    if label.startswith("，") or label.endswith("（"):
        return False

    fig = str(item.get("figure_id") or "").strip()
    if article_id == _LEGACY_0730_ARTICLE_ID and fig in _FIG_ASSETS:
        target_asset, subj = _FIG_ASSETS[fig]
        if item.get("asset") in ("", "unknown", "FED_POLICY_RATE"):
            item["asset"] = target_asset
        if re.match(r"^(?:截至)?(?:20\d{2}年)?\d{1,2}月(?:\d{1,2}日|会议)?(?:前|后)?$", label) and not label.startswith(subj):
            item["outcome_label"] = f"{subj}：{label}"
            label = item["outcome_label"]

    # Normalize asset if unknown or misclassified
    asset = str(item.get("asset") or "").strip()
    if asset in ("", "unknown", "FED_POLICY_RATE"):
        if any(k in label for k in ("软着陆", "经济过热", "滞胀", "经济疲弱", "美国经济")):
            item["asset"] = "MACRO_GROWTH"
        elif any(k in label for k in ("失业率", "新增就业", "非农", "就业")):
            item["asset"] = "MACRO_LABOR"
        elif any(k in label for k in ("停火", "核协议", "MOU", "谅解备忘录", "美伊")):
            item["asset"] = "GEOPOLITICS_IRAN"
        elif any(k in label for k in ("霍尔木兹", "海峡通行", "通行费", "恢复正常通行")):
            item["asset"] = "STRAIT_OF_HORMUZ"
        elif any(k in label for k in ("USDJPY", "美元兑日元")) or (
            any(k in label for k in ("上破", "跌破")) and any(v in label for v in ("130", "140", "150", "160", "165", "170", "175", "180", "190"))
        ):
            item["asset"] = "USDJPY"
        elif asset in ("", "unknown"):
            if any(k in label for k in ("黄金", "金价", "XAU")):
                item["asset"] = "XAUUSD"
            elif any(k in label for k in ("白银", "银价", "XAG")):
                item["asset"] = "XAGUSD"
            elif any(k in label for k in ("WTI", "原油", "油价")):
                item["asset"] = "WTI"
            elif any(k in label for k in ("英伟达", "特斯拉", "苹果", "微软", "谷歌", "Meta", "纳指", "标普")):
                item["asset"] = "EQUITY_TECH"

    # Self-heal naked date labels
    if re.match(r"^(?:截至)?(?:20\d{2}年)?\d{1,2}月(?:\d{1,2}日|会议)?(?:前|后)?$", label):
        subj = None
        if item.get("asset") == "GEOPOLITICS_IRAN":
            subj = "地缘事件"
        elif item.get("asset") == "STRAIT_OF_HORMUZ":
            subj = "霍尔木兹海峡"
        elif item.get("asset") == "FED_POLICY_RATE":
            subj = "美联储利率"
        if subj and not label.startswith(subj):
            item["outcome_label"] = f"{subj}：{label}"
            label = item["outcome_label"]

    # Self-heal horizon_end from label date if present
    date_match = re.search(r"(?:(?P<year>20\d{2})年)?(?P<month>\d{1,2})月(?P<day>\d{1,2})日", label)
    if date_match:
        year = int(date_match.group("year") or published_at[:4])
        item["horizon_end"] = f"{year:04d}-{int(date_match.group('month')):02d}-{int(date_match.group('day')):02d}"
    elif re.search(r"\b9月会议", label):
        item["horizon_end"] = f"{published_at[:4]}-09-30"
    elif re.search(r"\b10月会议", label):
        item["horizon_end"] = f"{published_at[:4]}-10-31"

    return True


def _resolve_output_figure(output_figures_dir: Path, item: dict[str, Any]) -> Path | None:
    if not output_figures_dir.is_dir():
        return None
    figure_id = str(item.get("figure_id") or "").strip()
    if figure_id:
        candidate = output_figures_dir / f"{figure_id}.png"
        if candidate.is_file():
            return candidate
    page_no = item.get("page_no")
    if isinstance(page_no, int) and not isinstance(page_no, bool) and page_no > 0:
        fallback = output_figures_dir / f"fig_p{page_no}_001.png"
        if fallback.is_file():
            return fallback
    return None


def build_polymarket_market_odds_view(
    feature: PolymarketOddsSnapshot,
    *,
    internal_market_odds: list[dict[str, Any]] | None = None,
    thematic_analysis: dict[str, Any] | None = None,
    latest_attempt: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> MarketOddsEvidenceViewModel:
    raw_items: list[dict[str, Any]] = [item.model_dump(mode="json") for item in feature.items]
    evaluated_at = _as_utc(now or datetime.now(timezone.utc))
    for item in raw_items:
        item["observed_at"] = item.get("quote_observed_at") or feature.published_at
        item.update(_analysis_eligibility(item, observed_at=item["observed_at"], evaluated_at=evaluated_at))

    assigned: set[str] = set()
    groups: list[MarketOddsEvidenceGroup] = []
    for key, label, assets in _GROUPS:
        if assets:
            items = [
                item for item in raw_items
                if item.get("group_key") == key or item.get("asset") in assets
            ]
        else:
            items = [item for item in raw_items if str(item.get("item_id")) not in assigned]
        items = [item for item in items if str(item.get("item_id")) not in assigned]
        if not items:
            continue
        assigned.update(str(item.get("item_id")) for item in items)
        groups.append(MarketOddsEvidenceGroup(group_key=key, label=label, items=items))

    eligible_items = [item for item in raw_items if item.get("analysis_eligible") is True]
    comparisons = _comparable_internal_odds(eligible_items, internal_market_odds or [])
    freshness_counts: dict[str, int] = {}
    for item in raw_items:
        freshness_key = str(item.get("freshness_status") or "unknown")
        freshness_counts[freshness_key] = freshness_counts.get(freshness_key, 0) + 1

    quality_summary = {
        "total_items": len(raw_items),
        "accepted_items": sum(1 for item in raw_items if item.get("extraction_status") == "accepted"),
        "needs_review_items": sum(1 for item in raw_items if item.get("extraction_status") == "needs_review"),
        "rejected_items": sum(1 for item in raw_items if item.get("extraction_status") == "rejected"),
        "analysis_eligible_items": len(eligible_items),
        "freshness_counts": freshness_counts,
        "image_available_count": 0,
        "evaluated_at": evaluated_at.isoformat(),
    }

    analysis_ctx = _build_analysis_context(raw_items=eligible_items, agent_analysis=thematic_analysis)
    headline = str(thematic_analysis.get("headline") or "").strip() or None if isinstance(thematic_analysis, dict) else None
    overview = str(thematic_analysis.get("overview") or "").strip() or None if isinstance(thematic_analysis, dict) else None
    domain_cards = (
        list(thematic_analysis.get("domain_cards") or [])
        if isinstance(thematic_analysis, dict) and isinstance(thematic_analysis.get("domain_cards"), list)
        else []
    )
    traditional_refs = [ref.model_dump(mode="json") for ref in feature.traditional_references]
    verification_status = (
        "multi_source_supported"
        if comparisons and all(c.get("comparison_status") == "supports" for c in comparisons)
        else "conflicted"
        if any(c.get("comparison_status") == "conflicts" for c in comparisons)
        else feature.source_verification_status
    )

    return MarketOddsEvidenceViewModel(
        article_id=feature.article_id,
        report_id=feature.report_id,
        trade_date=feature.trade_date,
        as_of=feature.published_at,
        source_kind=feature.source_kind,
        platform_id=feature.platform_id,
        source_verification_status=verification_status,
        extraction_status=feature.extraction_status,
        panel_count=feature.panel_count,
        headline=headline,
        overview=overview,
        groups=groups,
        domain_cards=domain_cards,
        traditional_references=traditional_refs,
        interpretation={
            "structure_label": "primary_prediction_market_distribution",
            "directional_interpretation": "supplemental_with_traditional_reference",
            "notice": "Polymarket 一手预测市场赔率仅作外部辅助证据，反映事件/触及概率分布，不独立决定策略方向或 readiness。",
        },
        analysis_context=analysis_ctx,
        internal_comparisons=comparisons,
        evidence_items=raw_items,
        quality_summary=quality_summary,
        latest_attempt=latest_attempt,
        parser_version=feature.parser_version,
        feature_schema_version=feature.schema_version,
    )


def build_market_odds_view(
    feature: Jin10MarketOddsEvidence,
    *,
    asset_base_url: str | None = None,
    output_figures_dir: Path | None = None,
    internal_market_odds: list[dict[str, Any]] | None = None,
    agent_analysis: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> MarketOddsEvidenceViewModel:
    raw_items: list[dict[str, Any]] = []
    for item in feature.items:
        d = item.model_dump(mode="json")
        if _heal_and_validate_evidence_item(d, published_at=feature.published_at, article_id=feature.article_id):
            raw_items.append(d)
    evaluated_at = _as_utc(now or datetime.now(timezone.utc))
    for item in raw_items:
        item["observed_at"] = feature.published_at
        item.update(_analysis_eligibility(item, observed_at=feature.published_at, evaluated_at=evaluated_at))
    if asset_base_url:
        for item in raw_items:
            figure_id = str(item.get("figure_id") or "").strip()
            if not figure_id:
                continue
            if output_figures_dir is not None:
                found = _resolve_output_figure(output_figures_dir, item)
                if found is not None:
                    item["image_url"] = f"{asset_base_url}{found.name}"
                    item["image_kind"] = "figure_crop"
                    item["image_available"] = True
                else:
                    item["image_url"] = f"{asset_base_url}{figure_id}.png"
                    item["image_kind"] = "figure_crop"
                    item["image_available"] = False
                    item["image_unavailable_reason"] = "figure_not_copied_to_output_bundle"
            else:
                item["image_url"] = f"{asset_base_url}{figure_id}.png"
                item["image_kind"] = "figure_crop"
    assigned: set[str] = set()
    groups: list[MarketOddsEvidenceGroup] = []
    for key, label, assets in _GROUPS:
        if assets:
            items = [item for item in raw_items if item.get("asset") in assets]
        else:
            items = [item for item in raw_items if str(item.get("item_id")) not in assigned]
        if not items:
            continue
        assigned.update(str(item.get("item_id")) for item in items)
        groups.append(MarketOddsEvidenceGroup(group_key=key, label=label, items=items))
    eligible_items = [item for item in raw_items if item.get("analysis_eligible") is True]
    comparisons = _comparable_internal_odds(eligible_items, internal_market_odds or [])
    freshness_counts: dict[str, int] = {}
    for item in raw_items:
        freshness_key = str(item.get("freshness_status") or "unknown")
        freshness_counts[freshness_key] = freshness_counts.get(freshness_key, 0) + 1
    quality_summary = {
        "total_items": len(raw_items),
        "accepted_items": sum(1 for item in raw_items if item.get("extraction_status") == "accepted"),
        "needs_review_items": sum(1 for item in raw_items if item.get("extraction_status") == "needs_review"),
        "rejected_items": sum(1 for item in raw_items if item.get("extraction_status") == "rejected"),
        "analysis_eligible_items": len(eligible_items),
        "freshness_counts": freshness_counts,
        "image_available_count": sum(1 for item in raw_items if item.get("image_available") is True),
        "evaluated_at": evaluated_at.isoformat(),
    }
    return MarketOddsEvidenceViewModel(
        article_id=feature.article_id,
        report_id=feature.report_id,
        trade_date=feature.published_at[:10],
        as_of=feature.published_at,
        source_verification_status=feature.source_verification_status,
        extraction_status=feature.extraction_status,
        panel_count=feature.panel_count,
        groups=groups,
        interpretation={
            "structure_label": "raw_probability_distribution",
            "directional_interpretation": "unavailable_without_spot_reference",
            "notice": "外部单源赔率仅作辅助证据，不独立决定策略方向或 readiness。",
        },
        analysis_context=_build_analysis_context(raw_items=eligible_items, agent_analysis=agent_analysis),
        internal_comparisons=comparisons,
        evidence_items=raw_items,
        quality_summary=quality_summary,
        parser_version=feature.parser_version,
        feature_schema_version=feature.schema_version,
    )


def _analysis_eligibility(
    item: dict[str, Any],
    *,
    observed_at: str,
    evaluated_at: datetime,
) -> dict[str, Any]:
    reasons: list[str] = []
    observed = _parse_timestamp(observed_at)
    horizon_end = _horizon_end(item)
    if horizon_end is None:
        freshness_status = "historical"
        reasons.append("horizon_missing_or_invalid")
    elif evaluated_at > horizon_end:
        freshness_status = "expired"
        reasons.append("horizon_expired")
    elif observed is None:
        freshness_status = "historical"
        reasons.append("observation_time_missing_or_invalid")
    else:
        age_hours = max((evaluated_at - observed).total_seconds() / 3600, 0.0)
        freshness_status = (
            "fresh"
            if age_hours <= _FRESH_MAX_HOURS
            else "stale"
            if age_hours <= _STALE_MAX_HOURS
            else "historical"
        )
        if freshness_status != "fresh":
            reasons.append(f"freshness_{freshness_status}")
    if item.get("extraction_status") != "accepted":
        reasons.append("extraction_not_accepted")
    if not _event_semantics_complete(item):
        reasons.append("event_semantics_incomplete")
    if not _evidence_anchor_complete(item):
        reasons.append("evidence_anchor_incomplete")
    return {
        "freshness_status": freshness_status,
        "analysis_eligible": not reasons,
        "analysis_block_reasons": list(dict.fromkeys(reasons)),
    }


def _event_semantics_complete(item: dict[str, Any]) -> bool:
    required = (
        item.get("asset"),
        item.get("event_type"),
        item.get("predicate"),
        item.get("target_value"),
        item.get("target_unit"),
        item.get("probability_semantics"),
        item.get("horizon_start"),
        item.get("horizon_end"),
    )
    return all(value not in {None, "", "unknown"} for value in required)


def _evidence_anchor_complete(item: dict[str, Any]) -> bool:
    if item.get("anchor_kind") == "json":
        return bool(
            item.get("anchor_status") == "anchored"
            and item.get("source_sha256")
            and item.get("source_locator")
            and item.get("ocr_text")
        )
    return bool(item.get("page_no") and item.get("figure_id") and item.get("ocr_text"))


def _horizon_end(item: dict[str, Any]) -> datetime | None:
    text = str(item.get("horizon_end") or "").strip()
    if not text:
        return None
    try:
        local_zone = ZoneInfo(str(item.get("timezone") or "Asia/Shanghai"))
        parsed = datetime.fromisoformat(text)
    except (ValueError, KeyError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=local_zone)
    return _as_utc(parsed)


def _parse_timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return _as_utc(parsed)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _load_accepted_agent_analysis(
    *,
    storage_root: Path,
    trade_date: str,
    article_id: str,
) -> dict[str, Any] | None:
    path = storage_root / "outputs" / "jin10" / trade_date / article_id / "agent_analysis_report.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload if _is_accepted_agent_analysis(payload) else None


def _build_analysis_context(
    *,
    raw_items: list[dict[str, Any]],
    agent_analysis: dict[str, Any] | None,
) -> MarketOddsAnalysisContext:
    if _is_accepted_agent_analysis(agent_analysis):
        structure_summary = _first_text(
            agent_analysis.get("one_line_conclusion"),
            agent_analysis.get("final_summary"),
        )
        cross_asset = agent_analysis.get("cross_asset_analysis")
        cross_asset_gold = cross_asset.get("黄金与白银联动") if isinstance(cross_asset, dict) else None
        gold_implication = _first_text(agent_analysis.get("gold_analysis"), cross_asset_gold)
        confirmation_variables = _string_list(agent_analysis.get("unresolved_items"))
        if structure_summary and gold_implication:
            return MarketOddsAnalysisContext(
                source="accepted_agent_analysis",
                quality_status="accepted",
                structure_summary=structure_summary,
                gold_implication=gold_implication,
                confirmation_variables=confirmation_variables,
            )

    has_gold = any(item.get("asset") == "XAUUSD" for item in raw_items)
    return MarketOddsAnalysisContext(
        source="deterministic_fallback",
        quality_status="unavailable",
        structure_summary="当前仅展示外部报告的原始概率分布；没有通过质量审计的单篇赔率分析可供展示。",
        gold_implication=(
            "黄金赔率已作为战术价格分布证据保留，但在缺少现价距离和同语义内部赔率时不生成方向解释。"
            if has_gold
            else "当前外部赔率没有返回可用于黄金辅助分析的价格事件。"
        ),
        confirmation_variables=[
            "当前现货价格与赔率目标的距离",
            "同期限、同目标、同概率语义的内部市场赔率",
            "美元、实际利率与黄金价格的同步验证",
        ],
    )


def _first_text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _is_accepted_agent_analysis(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    quality = value.get("quality_audit")
    if not isinstance(quality, dict) or quality.get("status") != "accepted":
        return False
    return all(
        isinstance(quality.get(field), dict) and quality[field].get("status") == "accepted"
        for field in ("input_quality_audit", "output_quality_audit")
    )


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [text for item in value if (text := str(item or "").strip())]


def _load_internal_market_odds(*, storage_root: Path, trade_date: str) -> list[dict[str, Any]]:
    date_dir = storage_root / "features" / "snapshots" / "XAUUSD" / trade_date
    if not date_dir.is_dir():
        return []
    for run_dir in sorted((item for item in date_dir.iterdir() if item.is_dir()), reverse=True):
        path = run_dir / "premarket_snapshot.json"
        if not path.is_file():
            continue
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        market_odds = snapshot.get("market_odds") if isinstance(snapshot, dict) else None
        events = market_odds.get("events") if isinstance(market_odds, dict) else None
        if isinstance(events, list):
            observed_at = (
                snapshot.get("as_of")
                or snapshot.get("generated_at")
                or market_odds.get("as_of")
                or market_odds.get("generated_at")
            )
            return [
                _normalize_internal_event(item, observed_at=observed_at)
                for item in events
                if isinstance(item, dict)
            ]
    return []


def _normalize_internal_event(event: dict[str, Any], *, observed_at: Any = None) -> dict[str, Any]:
    return {
        "event_id": event.get("event_id"),
        "underlying": event.get("underlying") or event.get("symbol"),
        "event_type": "price_level" if event.get("event_type") == "price_target" else event.get("event_type"),
        "predicate": event.get("predicate"),
        "target_value": event.get("target_value"),
        "target_unit": event.get("target_unit"),
        "probability_semantics": event.get("probability_semantics"),
        "horizon_start": event.get("horizon_start"),
        "horizon_end": event.get("horizon_end"),
        "probability": event.get("final_probability"),
        "observed_at": event.get("observed_at") or event.get("as_of") or observed_at,
        "source_refs": event.get("source_refs") or [],
    }


def _comparable_internal_odds(
    external_items: list[dict[str, Any]],
    internal_events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    for external in external_items:
        if external.get("extraction_status") != "accepted":
            continue
        for internal in internal_events:
            comparison = compare_market_odds(external=external, internal=internal)
            if comparison["comparison_status"] == "not_comparable":
                continue
            comparisons.append({
                **comparison,
                "external_item_id": external.get("item_id"),
                "internal_event_id": internal.get("event_id"),
            })
    return comparisons
