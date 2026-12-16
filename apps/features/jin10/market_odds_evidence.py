from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from apps.features.jin10.schemas.market_odds import Jin10MarketOddsEvidence, MarketOddsDiagnostic, MarketOddsEvidenceItem

ARTIFACT_NAME = "market_odds_evidence.json"
SOURCE_KIND = "jin10_external_market_odds"
SUPPLEMENTAL_INFLUENCE_POLICY = {
    "can_change_macro_regime": False,
    "can_set_strategy_direction": False,
    "can_block_readiness": False,
    "can_raise_confidence_alone": False,
    "can_support_existing_view": True,
    "can_weaken_existing_view": True,
    "can_add_watch_variables": True,
    "can_add_risk_points": True,
}

_PERCENT_LINE_RE = re.compile(
    r"^[ \t]*(?P<label>[^\n。；;]+?)\s*(?:概率(?:为|达到|升至|降至)?\s*)?(?P<pct>[+\-−]?\d+(?:\.\d+)?)\s*%[\s。；;]*$",
    re.MULTILINE,
)
_LEVEL_RE = re.compile(r"(?P<value>\d{2,6}(?:\.\d+)?)")
_DATE_RE = re.compile(r"(?:(?P<year>20\d{2})年)?(?P<month>\d{1,2})月(?P<day>\d{1,2})日")
_YEAR_RE = re.compile(r"(?P<year>20\d{2})年(?:内|底|年底)")

_ASSETS = (
    ("美元兑日元", "USDJPY", "JPY_per_USD"),
    ("美元日元", "USDJPY", "JPY_per_USD"),
    ("USDJPY", "USDJPY", "JPY_per_USD"),
    ("黄金", "XAUUSD", "USD_per_oz"),
    ("白银", "XAGUSD", "USD_per_oz"),
    ("WTI", "WTI", "USD_per_bbl"),
    ("原油", "WTI", "USD_per_bbl"),
    ("美联储", "FED_POLICY_RATE", "event"),
    ("霍尔木兹", "STRAIT_OF_HORMUZ", "event"),
    ("海峡", "STRAIT_OF_HORMUZ", "event"),
    ("美伊", "GEOPOLITICS_IRAN", "event"),
    ("伊朗", "GEOPOLITICS_IRAN", "event"),
    ("美国经济", "MACRO_GROWTH", "regime"),
    ("软着陆", "MACRO_GROWTH", "regime"),
    ("经济状态", "MACRO_GROWTH", "regime"),
    ("失业率", "MACRO_LABOR", "rate"),
    ("新增就业", "MACRO_LABOR", "jobs"),
    ("非农", "MACRO_LABOR", "jobs"),
    ("就业", "MACRO_LABOR", "jobs"),
    ("OpenAI", "EQUITY_TECH", "event"),
)


def build_jin10_market_odds_evidence(
    *,
    article_id: str,
    published_at: str,
    parser_version: str,
    figures: list[dict[str, Any]],
    vision_layout: dict[str, Any] | None = None,
    structured_report_data: dict[str, Any] | None = None,
    structured_report_bytes: bytes | None = None,
    structured_report_source: dict[str, Any] | None = None,
    markdown_context: str = "",
    source_refs: list[dict[str, Any]] | None = None,
    generated_at: str | None = None,
) -> Jin10MarketOddsEvidence:
    """Build external odds evidence from figures or byte-backed Reportory JSON.

    This pure builder never reads files. Dict-only JSON is explicitly unproven;
    hashing a reserialized dict cannot establish the original input identity.
    """
    generated = generated_at or datetime.now(timezone.utc).isoformat()
    refs = [dict(ref) for ref in source_refs or []]
    source = dict(structured_report_source or {})
    input_sha256 = hashlib.sha256(structured_report_bytes).hexdigest() if structured_report_bytes is not None else None
    byte_backed = False
    if input_sha256 and source.get("sha256") == input_sha256 and any(
        source.get(key) for key in ("path", "source_url", "source_ref")
    ):
        try:
            # Python equality conflates True with 1; provenance must not.
            decoded = json.loads(structured_report_bytes)
            byte_backed = json.dumps(decoded, sort_keys=True, ensure_ascii=False) == json.dumps(
                structured_report_data, sort_keys=True, ensure_ascii=False,
            )
        except (ValueError, UnicodeError):
            pass
        # Retain the actual consumed-byte reference even when JSON is invalid.
        refs = [ref for ref in refs if not source.get("path") or ref.get("path") != source["path"]]
        refs.append(source)
    diagnostics: list[MarketOddsDiagnostic] = []
    identity_flags = [
        f"source_{key}_conflict"
        for key, expected in (("article_id", article_id), ("report_id", f"jin10:{article_id}"), ("published_at", published_at))
        if source.get(key) not in (None, "") and source[key] != expected
    ]
    if identity_flags:
        diagnostics.append(MarketOddsDiagnostic(
            code="source_identity_conflict", message=", ".join(identity_flags),
            raw_input=json.dumps(source, ensure_ascii=False), source_sha256=input_sha256,
        ))
    anchors = _structured_reportory_anchors(
        structured_report_data or {}, source=source, input_sha256=input_sha256,
        byte_backed=byte_backed and not identity_flags, diagnostics=diagnostics, identity_flags=identity_flags,
    )
    if not anchors:
        anchors = _anchored_inputs(figures=figures, vision_layout=vision_layout or {})
    items: list[MarketOddsEvidenceItem] = []
    for anchor in anchors:
        panels = [anchor["text"]] if anchor["anchor_kind"] == "json" else _split_panels(anchor["text"])
        for panel_index, panel_text in enumerate(panels, start=1):
            panel_id = f'{anchor["panel_anchor_id"]}:panel_{panel_index:02d}'
            items.extend(
                _extract_panel_items(
                    article_id=article_id,
                    published_at=published_at,
                    panel_id=panel_id,
                    panel_text=panel_text,
                    markdown_context=markdown_context,
                    anchor=anchor,
                    source_refs=refs,
                    diagnostics=diagnostics,
                )
            )
    items = _dedupe_items(items)
    statuses = {item.extraction_status for item in items}
    has_unanchored_probability_context = not anchors and "%" in markdown_context
    extraction_status = (
        "accepted"
        if items and statuses == {"accepted"} and not diagnostics
        else "needs_review"
        if items or has_unanchored_probability_context or diagnostics
        else "rejected"
    )
    return Jin10MarketOddsEvidence(
        schema_version="1.1",
        feature_id=f"jin10-market-odds:{article_id}:{published_at}" + (f":{input_sha256}" if input_sha256 else ""),
        article_id=article_id,
        report_id=f"jin10:{article_id}",
        published_at=published_at,
        generated_at=generated,
        extraction_status=extraction_status,
        parser_version=parser_version,
        panel_count=len({item.panel_id for item in items if item.extraction_status != "rejected"}),
        items=items,
        source_refs=refs,
        diagnostics=diagnostics,
    )


def _derive_subject(title: str, category: str = "") -> str:
    raw = (title or category or "").strip()
    if not raw:
        return ""
    parts = [p.strip() for p in re.split(r"[｜|/]", raw) if p.strip()]
    if len(parts) >= 2:
        p0, p1 = parts[0], parts[1]
        p1_sub = re.sub(r"^(?:何时|截至)", "", p1)
        p1_sub = re.sub(r"(?:日期|期限|窗口)$", "", p1_sub)
        if "失业率" in p0 and "月" in p1:
            m = re.search(r"(\d{1,2}月)", p1)
            month = m.group(1) if m else ""
            return f"美国{month}失业率"
        if "加息" in p1:
            return "美联储加息"
        return f"{p0}{p1_sub}"
    clean = raw
    clean = re.sub(r"(?:日期|期限|窗口)$", "", clean)
    clean = re.sub(r"^(?:美联储｜|美伊｜)", "", clean)
    return clean


def _needs_subject_prefix(label: str) -> bool:
    if re.match(r"^(?:截至)?(?:20\d{2}年)?\d{1,2}月(?:\d{1,2}日|会议)?(?:前|后)?(?:加息)?$", label):
        return True
    if re.match(r"^(?:不[低高]于|低于|高于)?\s*\d{1,2}(?:\.\d+)?%$", label):
        return True
    if label in {"维持利率不变", "加息25个基点", "加息50个基点"}:
        return True
    return False


def _structured_reportory_anchors(
    report_data: dict[str, Any], *, source: dict[str, Any], input_sha256: str | None, byte_backed: bool,
    diagnostics: list[MarketOddsDiagnostic], identity_flags: list[str],
) -> list[dict[str, Any]]:
    """Keep the original array indices, including skipped cards and odds."""

    anchors: list[dict[str, Any]] = []
    cards = report_data.get("items")
    if not isinstance(cards, list):
        return anchors
    for card_index, item in enumerate(cards):
        if not isinstance(item, dict):
            continue
        category = str(item.get("category") or "").strip()
        title = str(item.get("title") or item.get("event_slug") or "").strip()
        slug = str(item.get("event_slug") or "").strip()
        subject = _derive_subject(title, category)
        header = f"{category}：{title}"
        if slug and slug != title:
            header = f"{header} ({slug})"
        odds_rows = item.get("odds")
        if not isinstance(odds_rows, list):
            continue
        card_locator = f"/items/{card_index}"
        identity = f"json:{input_sha256 or 'unproven'}"
        for odds_index, odds in enumerate(odds_rows):
            locator = f"{card_locator}/odds/{odds_index}"
            value = odds.get("probability") if isinstance(odds, dict) else None
            if type(value) not in (int, float) or not 0 <= value <= 100 or not math.isfinite(value):
                diagnostics.append(MarketOddsDiagnostic(
                    code="invalid_structured_probability",
                    message="probability must be a finite JSON number in percent units [0,100]; bool and strings are invalid",
                    raw_input=json.dumps(odds, ensure_ascii=False),
                    source_locator=locator, source_sha256=input_sha256,
                ))
                continue
            label = str(odds.get("label") or odds.get("outcome_label") or "").strip()
            if not label:
                diagnostics.append(MarketOddsDiagnostic(
                    code="missing_outcome_label", message="odds requires a nonempty label",
                    raw_input=json.dumps(odds, ensure_ascii=False),
                    source_locator=locator, source_sha256=input_sha256,
                ))
                continue
            if subject and _needs_subject_prefix(label):
                label = f"{subject}：{label}"
            anchors.append({
                "structured_probability": value / 100,
                "structured_probability_raw": f"{value}%",
                "structured_label": label,
                "validation_flags": identity_flags,
                "anchor_kind": "json",
                "anchor_status": "anchored" if byte_backed else "unproven",
                "anchor_id": f"{identity}:{locator}",
                "panel_anchor_id": f"{identity}:{card_locator}",
                "source_locator": locator,
                "source_sha256": input_sha256 if byte_backed else None,
                "source_path": source.get("path"),
                "source_url": source.get("source_url"),
                "source_ref": source.get("source_ref"),
                "page_no": None,
                "figure_id": None,
                "bbox": None,
                "text": f'{header.strip("：")}\n{label} {odds["probability"]}%',
            })
    return anchors


def write_market_odds_evidence(feature: Jin10MarketOddsEvidence, *, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / ARTIFACT_NAME
    target.write_text(feature.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return target


def to_daily_market_observation(feature: Jin10MarketOddsEvidence | dict[str, Any]) -> dict[str, Any]:
    payload = feature.model_dump(mode="json") if isinstance(feature, Jin10MarketOddsEvidence) else dict(feature)
    return {
        "observation_type": "external_market_odds",
        "source_kind": SOURCE_KIND,
        "provider_role": "supplemental_source",
        "article_id": payload.get("article_id"),
        "as_of": payload.get("published_at"),
        "source_verification_status": payload.get("source_verification_status", "single_source"),
        "extraction_status": payload.get("extraction_status", "needs_review"),
        "influence_policy": dict(SUPPLEMENTAL_INFLUENCE_POLICY),
        "diagnostics": [dict(entry) for entry in payload.get("diagnostics") or [] if isinstance(entry, dict)],
        "items": [dict(item) for item in payload.get("items") or [] if isinstance(item, dict)],
        "source_refs": [dict(ref) for ref in payload.get("source_refs") or [] if isinstance(ref, dict)],
    }


def _anchored_inputs(*, figures: list[dict[str, Any]], vision_layout: dict[str, Any]) -> list[dict[str, Any]]:
    anchors: list[dict[str, Any]] = []
    pages = {int(page.get("page_no") or 0): page for page in vision_layout.get("pages") or [] if isinstance(page, dict)}
    for figure in figures:
        if not isinstance(figure, dict):
            continue
        page_no = int(figure.get("page_no") or 0)
        text = str(figure.get("recognized_text") or figure.get("text") or figure.get("markdown") or figure.get("title") or "").strip()
        if not text and page_no in pages:
            text = "\n".join(
                str(block.get("text") or "").strip()
                for block in pages[page_no].get("blocks") or []
                if isinstance(block, dict) and block.get("text")
            )
        figure_id = str(figure.get("figure_id") or "").strip()
        if page_no > 0 and figure_id and text:
            anchors.append({
                "anchor_kind": "figure", "anchor_status": "anchored",
                "anchor_id": figure_id, "panel_anchor_id": figure_id,
                "page_no": page_no, "figure_id": figure_id, "bbox": figure.get("bbox"), "text": text,
            })
    return anchors


def _split_panels(text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n")
    chunks = [chunk.strip() for chunk in re.split(r"\n\s*(?=(?:0?[1-9]|[一二三四五六])[.、\s]|(?:美元日元|霍尔木兹|美联储|WTI|黄金|白银)\s*[:：])", normalized) if chunk.strip()]
    probability_chunks = [chunk for chunk in chunks if "%" in chunk]
    return probability_chunks or ([normalized.strip()] if "%" in normalized else [])


def _extract_panel_items(**kwargs: Any) -> list[MarketOddsEvidenceItem]:
    panel_text = str(kwargs["panel_text"])
    published_at = str(kwargs["published_at"])
    asset, unit = _infer_asset(panel_text)
    if not asset:
        asset, unit = _infer_asset_from_context(panel_text, str(kwargs["markdown_context"]))
    horizon_start = published_at[:10]
    context_window = _context_window_for_panel(panel_text, str(kwargs["markdown_context"]))
    panel_horizon = _infer_horizon(panel_text, published_at) or _infer_horizon(context_window, published_at)
    anchor = kwargs["anchor"]
    rows: list[MarketOddsEvidenceItem] = []
    if anchor["anchor_kind"] == "json":
        # Structured numeric values never pass through the OCR percentage regex.
        candidates = [(anchor["structured_label"], anchor["structured_probability"],
                       anchor["structured_probability_raw"],
                       f'{anchor["structured_label"]} {anchor["structured_probability_raw"]}')]
    else:
        candidates = []
        for match in _PERCENT_LINE_RE.finditer(panel_text):
            pct = match.group("pct")
            probability = float(pct.replace("−", "-")) / 100
            if not math.isfinite(probability) or not 0 <= probability <= 1:
                kwargs["diagnostics"].append(MarketOddsDiagnostic(
                    code="invalid_figure_probability", message="figure percentage must be finite and in [0,100]",
                    raw_input=match.group(0), figure_id=anchor["figure_id"], page_no=anchor["page_no"],
                ))
                continue
            candidates.append((match.group("label").strip(" -|：:"), probability, f"{pct}%", match.group(0).strip()))
    for item_index, (label, probability, probability_raw, raw) in enumerate(candidates, start=1):
        horizon_end = _infer_horizon(label, published_at) or panel_horizon
        event_type, predicate, direction, target, target_unit, semantics = _semantics(label, asset, unit)
        complete = bool(asset and horizon_end and target is not None and predicate and semantics)
        status = "accepted" if complete and anchor["anchor_status"] == "anchored" else "needs_review"
        item_key = (
            f'{kwargs["article_id"]}:{anchor["anchor_id"]}:{kwargs["panel_id"]}:'
            f'{item_index}:{asset or "unknown"}:{predicate or "unknown"}:{target}:{horizon_end or "unknown"}'
        )
        rows.append(MarketOddsEvidenceItem(
            item_id=item_key,
            panel_id=kwargs["panel_id"],
            asset=asset or "unknown",
            event_type=event_type,
            predicate=predicate or "unknown",
            direction=direction,
            target_value=target if target is not None else "unknown",
            target_unit=target_unit,
            horizon_start=horizon_start,
            horizon_end=horizon_end or "",
            probability=probability,
            probability_raw=probability_raw,
            probability_semantics=semantics or "unknown",
            outcome_label=label,
            extraction_confidence=0.96 if status == "accepted" else 0.55,
            extraction_status=status,
            validation_flags=[*anchor.get("validation_flags", []), *(["json_source_bytes_unproven"] if anchor["anchor_status"] == "unproven" else [])],
            anchor_kind=anchor["anchor_kind"],
            anchor_status=anchor["anchor_status"],
            source_sha256=anchor.get("source_sha256"),
            source_locator=anchor.get("source_locator"),
            source_path=anchor.get("source_path"),
            source_url=anchor.get("source_url"),
            source_ref=anchor.get("source_ref"),
            page_no=anchor["page_no"],
            figure_id=anchor["figure_id"],
            bbox=anchor.get("bbox"),
            ocr_text=raw,
            source_refs=kwargs["source_refs"],
            evidence_refs=[{
                key: anchor[key]
                for key in (
                    "anchor_kind", "anchor_status", "source_sha256", "source_locator",
                    "source_path", "source_url", "source_ref", "page_no", "figure_id", "bbox",
                )
                if anchor.get(key) is not None
            }],
        ))
    return rows


def _infer_asset(text: str) -> tuple[str, str]:
    if any(k in text for k in ("软着陆", "美国经济", "经济过热", "经济状态", "经济疲弱")):
        return "MACRO_GROWTH", "regime"
    for marker, asset, unit in _ASSETS:
        if marker.lower() in text.lower():
            return asset, unit
    if "加息" in text or "降息" in text:
        return "FED_POLICY_RATE", "event"
    if "恢复正常" in text or "交通恢复" in text:
        return "STRAIT_OF_HORMUZ", "event"
    return "", "unknown"


def _infer_asset_from_context(panel_text: str, context: str) -> tuple[str, str]:
    """Use report Markdown only to label an already figure-anchored panel."""
    window = _context_window_for_panel(panel_text, context)
    if not window:
        return "", "unknown"
    best: tuple[int, str, str] | None = None
    for marker, asset, unit in _ASSETS:
        marker_at = window.lower().rfind(marker.lower())
        if marker_at < 0:
            continue
        distance = len(window) - marker_at
        if best is None or distance < best[0]:
            best = (distance, asset, unit)
    return (best[1], best[2]) if best else ("", "unknown")


def _context_window_for_panel(panel_text: str, context: str) -> str:
    first = _PERCENT_LINE_RE.search(panel_text)
    if first is None or not context:
        return ""
    pct_marker = f'{first.group("pct")}%'
    target_match = _LEVEL_RE.search(first.group("label"))
    target_marker = target_match.group("value") if target_match else ""
    candidates: list[str] = []
    for percent_match in re.finditer(re.escape(pct_marker), context):
        paragraph_start = context.rfind("\n\n", 0, percent_match.start())
        start = paragraph_start + 2 if paragraph_start >= 0 else 0
        paragraph_end = context.find("\n\n", percent_match.end())
        end = paragraph_end if paragraph_end >= 0 else len(context)
        window = context[start:end]
        if not target_marker or target_marker in window:
            probability_at = window.find(pct_marker)
            if probability_at >= 0:
                marker_positions = [
                    window.lower().rfind(marker.lower(), 0, probability_at)
                    for marker, _, _ in _ASSETS
                ]
                nearest_marker = max(marker_positions, default=-1)
                if nearest_marker >= 0:
                    window = window[nearest_marker:probability_at + len(pct_marker)]
            candidates.append(window)
    return min(candidates, key=len) if candidates else ""


def _infer_horizon(text: str, published_at: str) -> str | None:
    date_match = _DATE_RE.search(text)
    if date_match:
        year = int(date_match.group("year") or published_at[:4])
        return f'{year:04d}-{int(date_match.group("month")):02d}-{int(date_match.group("day")):02d}'
    month_match = re.search(
        r"(?:(?P<year>20\d{2})年)?(?P<month>\d{1,2})月(?:内|底|月底|会议(?:前|后)?|新增就业|失业率|份|(?=触及)|[^\d]|$)",
        text,
    )
    if month_match:
        month = int(month_match.group("month"))
        year = int(month_match.group("year") or published_at[:4])
        next_month = datetime(year + (month == 12), month % 12 + 1, 1)
        from datetime import timedelta
        return (next_month - timedelta(days=1)).date().isoformat()
    year_match = _YEAR_RE.search(text) or re.search(r"\bin-(?P<year>20\d{2})\b", text) or re.search(r"(?P<year>20\d{2})年", text)
    if year_match:
        return f'{int(year_match.group("year")):04d}-12-31'
    return None


def _semantics(label: str, asset: str, unit: str) -> tuple[str, str, str, float | str | None, str, str]:
    if asset == "FED_POLICY_RATE":
        return "policy_outcome", "rate_hike_occurs", "event", "rate_hike", "event", "event_occurs_before_horizon"
    if asset == "STRAIT_OF_HORMUZ":
        pred = (
            "normal_operations_resume"
            if ("恢复正常" in label or "正常化" in label)
            else "strait_fee_charges"
            if ("通行费" in label or "收费" in label)
            else "geopolitical_event_occurs"
        )
        return "event_outcome", pred, "event", label, "event", "event_occurs_before_horizon"
    if asset == "GEOPOLITICS_IRAN":
        pred = (
            "ceasefire_occurs"
            if "停火" in label
            else "nuclear_deal_reached"
            if "核协议" in label
            else "mou_withdrawn"
            if ("MOU" in label or "备忘录" in label)
            else "geopolitical_event_occurs"
        )
        return "event_outcome", pred, "event", label, "event", "event_occurs_before_horizon"
    if asset == "MACRO_LABOR":
        pred = (
            "unemployment_rate_target"
            if "失业率" in label
            else "nonfarm_payroll_target"
            if ("新增就业" in label or "非农" in label)
            else "labor_metric_target"
        )
        rate_match = re.search(r"(\d+(?:\.\d+)?)\s*%", label)
        target: float | str = float(rate_match.group(1)) if rate_match else label
        return "event_outcome", pred, "neutral", target, unit, "event_occurs_before_horizon"
    if asset == "MACRO_GROWTH":
        return "event_outcome", "economic_state", "neutral", label, "regime", "event_occurs_before_horizon"
    if asset == "EQUITY_TECH":
        return "event_outcome", "valuation_target", "event", label, "event", "event_occurs_before_horizon"
    level = _LEVEL_RE.search(label)
    target = float(level.group("value")) if level else None
    if any(token in label for token in ("向下", "下方", "跌破", "低于")):
        return "price_level", "touch_below", "down", target, unit, "ever_touch_before_horizon"
    if any(token in label for token in ("向上", "上方", "触及", "升破", "上破", "高于")):
        return "price_level", "touch_above", "up", target, unit, "ever_touch_before_horizon"
    return "price_level", "", "neutral", target, unit, ""


def _dedupe_items(items: list[MarketOddsEvidenceItem]) -> list[MarketOddsEvidenceItem]:
    seen: set[str] = set()
    result: list[MarketOddsEvidenceItem] = []
    for item in items:
        key = hashlib.sha256(json.dumps([item.item_id, item.probability], ensure_ascii=False).encode()).hexdigest()
        if key not in seen:
            seen.add(key)
            result.append(item)
    probabilities_by_event: dict[tuple[Any, ...], set[float]] = {}
    for item in result:
        probabilities_by_event.setdefault(_standard_event_key(item), set()).add(item.probability)
    conflict_flag = "duplicate_event_conflicting_probability"
    return [
        item.model_copy(
            update={
                "extraction_status": "needs_review",
                "validation_flags": [*item.validation_flags, conflict_flag],
            }
        )
        if len(probabilities_by_event[_standard_event_key(item)]) > 1
        else item
        for item in result
    ]


def _standard_event_key(item: MarketOddsEvidenceItem) -> tuple[Any, ...]:
    return (
        item.source_sha256,
        item.source_locator.rsplit("/odds/", 1)[0] if item.source_locator else None,
        item.figure_id,
        item.asset,
        item.event_type,
        item.predicate,
        item.target_value,
        item.target_unit,
        item.probability_semantics,
        item.horizon_start,
        item.horizon_end,
    )
