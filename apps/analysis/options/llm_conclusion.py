"""LLM-generated analytical conclusions for CME gold options reports.

Consumes structured options_analysis JSON (read-only), produces a full Chinese
Markdown report. This is a SEPARATE post-processing step, NOT embedded in the
main pipeline.

Architecture:
  features (deterministic) → analysis → renderer → output (.md/.json)
                                                    ↓
  llm_conclusion.py ← configured report model ← snapshot JSON
                                                    ↓
  enhance_options_report.py → writes agent markdown into enhanced report
"""

from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

from apps.analysis.provenance_compact import compact_source_ref, in_active_strike_window


def _sanitize_options_snapshot_for_llm(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Strip bloated warehouse IDs and bound strikes to 2000+ active corridor (<=2 expiries)."""
    clean = deepcopy(dict(snapshot))
    if "source_refs" in clean:
        clean["source_refs"] = compact_source_ref(clean["source_refs"])
    if "input_snapshot_ids" in clean:
        clean["input_snapshot_ids"] = compact_source_ref(clean["input_snapshot_ids"])
    if "selected_source_refs" in clean:
        clean["selected_source_refs"] = compact_source_ref(clean["selected_source_refs"])

    raw_params = clean.get("parameters") if isinstance(clean.get("parameters"), dict) else {}
    params = dict(raw_params)
    if not params and isinstance(clean.get("model_parameters"), list):
        for entry in clean["model_parameters"]:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "").lower()
            raw_val = str(entry.get("value") or "").replace(",", "").strip()
            try:
                num_val = float(raw_val)
            except ValueError:
                continue
            if "forward" in label:
                params.setdefault("f_value", num_val)
            elif "report p0" in label or label == "p0":
                params.setdefault("p0", num_val)
    gex = clean.get("gex") if isinstance(clean.get("gex"), dict) else {}
    raw_expiries = clean.get("expiries") or list((gex.get("by_expiry") or {}).keys())
    active_expiries = list(raw_expiries)[:2]
    if "expiries" in clean:
        clean["expiries"] = active_expiries

    strike_center = (
        params.get("f_value")
        or params.get("forward_price")
        or params.get("p0")
        or clean.get("forward_price")
        or clean.get("p0")
        or ((gex.get("netgex_aggregate") or {}).get("gamma_zero") or {}).get("price")
    )

    if isinstance(clean.get("data_source"), dict):
        ds = dict(clean["data_source"])
        if "input_snapshot_ids" in ds:
            ds["input_snapshot_ids"] = compact_source_ref(ds["input_snapshot_ids"])
        if "source_refs" in ds:
            ds["source_refs"] = compact_source_ref(ds["source_refs"])
        if "expiries" in ds and isinstance(ds["expiries"], list):
            ds["expiries"] = ds["expiries"][:2]
        clean["data_source"] = ds

    if isinstance(clean.get("gex"), dict) and isinstance(clean["gex"].get("by_expiry"), dict) and active_expiries:
        clean["gex"]["by_expiry"] = {
            k: v for k, v in clean["gex"]["by_expiry"].items() if k in active_expiries
        }

    for wall_key in ("call_oi_walls", "put_oi_walls", "wall_scores", "gex_top_walls"):
        rows = clean.get(wall_key)
        if isinstance(rows, list):
            clean[wall_key] = [
                row for row in rows
                if isinstance(row, dict)
                and (not active_expiries or not row.get("expiry") or row.get("expiry") in active_expiries)
                and (row.get("strike") is None or in_active_strike_window(row.get("strike"), strike_center))
            ][:30]

    walls = clean.get("walls")
    if isinstance(walls, dict):
        for side_key in ("call_oi_walls", "put_oi_walls", "block_pnt_walls"):
            if isinstance(walls.get(side_key), list):
                walls[side_key] = [
                    row for row in walls[side_key]
                    if isinstance(row, dict)
                    and (not active_expiries or not row.get("expiry") or row.get("expiry") in active_expiries)
                    and (row.get("strike") is None or in_active_strike_window(row.get("strike"), strike_center))
                ][:30]

    calibration = clean.get("calibration")
    if isinstance(calibration, dict):
        if "source_refs" in calibration:
            calibration["source_refs"] = compact_source_ref(calibration["source_refs"])
        for map_key in ("oi_change_by_strike", "wall_map", "wall_score_delta_1d", "wall_score_delta_1w"):
            if isinstance(calibration.get(map_key), dict):
                calibration[map_key] = {
                    k: v for k, v in calibration[map_key].items()
                    if in_active_strike_window(k, strike_center)
                }

    if isinstance(clean.get("cme_main_analysis"), dict):
        clean["cme_main_analysis"] = compact_source_ref(clean["cme_main_analysis"])
    return clean


def build_conclusion_prompt(snapshot: dict[str, Any]) -> str:
    """Build a structured Chinese prompt from the options analysis snapshot.

    The agent must output Markdown only, not JSON.
    """
    if "cme_main_analysis" in snapshot:
        from apps.analysis.options.main_report import build_prompt
        return build_prompt(snapshot["cme_main_analysis"])
    if snapshot.get("schema_version") == "cme_options_analysis.v2" and snapshot.get("verified_structure"):
        evidence = {key: snapshot.get(key) for key in (
            "trade_date", "snapshot_id", "data_source", "parameters", "expiry_selection",
            "gex", "gex_semantics", "intent", "roll_signals", "data_quality",
            "audit", "presentation", "verified_structure",
        )}
        return (
            "请撰写完整的中文 CME 黄金期权结构研究报告，只输出 Markdown。"
            "先给一句话结论，再说明近次月、OI 和流量、隐含波动率、结构反证及数据局限。"
            "所有价位使用 GC 期货坐标，明确公告版本，区分结算反推的模型值与实际持仓。"
            "按原始精度保留证据，Gamma Flip 可展示两位小数。"
            "如提供 verified_structure，逐行列出其中每个角色、执行价或区间及适用期限，"
            "保留同价不同角色、硬对账项目数、结构和决策版本 ID。"
            "仅作条件观察，缺失写明，不生成下单指令或现货目标。数据如下。\n"
            + json.dumps(evidence, ensure_ascii=False, allow_nan=False)
        )
    if snapshot.get("version") == "cme_options_visual_report.v1":
        visual_payload = {
            key: snapshot.get(key)
            for key in (
                "version",
                "trade_date",
                "product",
                "expiries",
                "data_source_status",
                "core_conclusion",
                "model_parameters",
                "key_metrics",
                "gex_top_walls",
                "gex_changes",
                "iv_skew_rows",
                "greeks",
                "call_oi_walls",
                "put_oi_walls",
                "wall_scores",
                "roll_structure",
                "support_levels",
                "resistance_levels",
                "scenarios",
                "switches",
                "institutional_intent",
                "data_quality_notes",
            )
            if key in snapshot
        }
        expiries = visual_payload.get("expiries") or []
        near_m = expiries[0] if len(expiries) > 0 else "N/A"
        next_m = expiries[1] if len(expiries) > 1 else "N/A"
        return (
            "你是一位专业 CME / COMEX 黄金期权结构分析师。"
            "请基于以下已完成轻度加工与 2000+ 活跃区过滤的 CME 期权视觉报告快照，直接输出完整的中文 Markdown 研究报告。\n"
            "硬性要求：\n"
            "1. 只输出 Markdown 正文，不要 JSON，不要代码块或多余解释。\n"
            f"2. 仅围绕近/次月合约（{near_m} vs {next_m}）对比分析，严禁扩展到 2 个以上到期月或编造数值。\n"
            "3. 严格区分 Proxy / 结算反推与真实持仓，做市商真实头寸方向未知（dealer_position_unknown），Proxy 行不替代真实 Gamma Zero。\n"
            "4. 所有执行价与区间均为 GC 期货坐标；保留核心结论、参数与对账摘要、GEX/WallScore 重点墙位、IV Skew、Roll 迁移、机构意图、支撑/阻力地图、三路径情景与改判开关、数据质量说明。\n"
            "5. 若处于 CLI Evidence Bundle 模式，优先以 `packet_bundle` 切片为准并按事实引用。\n"
            "6. 只按本期实际评分列出资金假设，分数不能写成概率。偏斜用同档看跌隐波减看涨隐波，单位为百分点。\n\n"
            "=== 轻度加工视觉报告快照 ===\n"
            + json.dumps(visual_payload, ensure_ascii=False, allow_nan=False)
        )
    data_source = snapshot.get("data_source", {}) or {}
    parameters = snapshot.get("parameters", {}) or {}
    gex = snapshot.get("gex", {}) or {}
    gex_by_expiry = gex.get("by_expiry", {}) or {}
    netgex_aggregate = gex.get("netgex_aggregate", {}) or {}
    gamma_zero_payload = netgex_aggregate.get("gamma_zero", {}) or {}
    exposure = snapshot.get("exposure", {}) or {}
    exposure_by_expiry = exposure.get("by_expiry", {}) or {}
    normalization = snapshot.get("normalization", {}) or {}

    trade_date = snapshot.get("trade_date", "")
    product = snapshot.get("product") or snapshot.get("product_code") or data_source.get("product") or data_source.get("product_code") or "OG"
    expiries = snapshot.get("expiries") or list(gex_by_expiry.keys())
    p0 = snapshot.get("p0", parameters.get("p0"))
    source_status = snapshot.get("data_source_status") or data_source.get("status") or data_source.get("version_type") or "UNKNOWN"
    source_url = snapshot.get("data_source_url") or data_source.get("url") or data_source.get("source_url") or data_source.get("raw_path")
    used_real_gex = snapshot.get("used_real_gex", parameters.get("used_real_gex"))
    f_source = snapshot.get("f_source") or parameters.get("f_source", "")
    forward_price = snapshot.get("forward_price", parameters.get("f_value"))
    netgex = snapshot.get("netgex") or {
        "gamma_zero": gamma_zero_payload.get("price"),
        "gamma_zero_method": gamma_zero_payload.get("method"),
        "warnings": netgex_aggregate.get("warnings", []),
    }
    gex_summary_by_expiry = snapshot.get("gex_summary_by_expiry") or {
        expiry: payload.get("summary", {}) for expiry, payload in gex_by_expiry.items()
    }
    gex_top_by_expiry = snapshot.get("gex_top_by_expiry") or {
        expiry: payload.get("gex_top", []) for expiry, payload in gex_by_expiry.items()
    }
    exposure_summary_by_expiry = snapshot.get("exposure_summary_by_expiry") or {
        expiry: payload.get("summary", payload) for expiry, payload in exposure_by_expiry.items()
    }
    iv_skew_by_expiry = snapshot.get("iv_skew_by_expiry") or {
        expiry: payload.get("iv_skew", {}) for expiry, payload in gex_by_expiry.items()
    }
    scored_walls = snapshot.get("scored_walls", [])
    wall_scores = snapshot.get("wall_scores", [])
    roll_signals = snapshot.get("roll_signals", [])
    intent = snapshot.get("intent", {})
    data_quality = _normalize_data_quality(snapshot.get("data_quality", {}) or {})
    calibration = snapshot.get("calibration", {})
    audit = snapshot.get("audit", {}) or {}
    forward_warnings = snapshot.get("forward_warnings") or [
        warning
        for payload in parameters.get("forward_by_expiry", {}).values()
        for warning in payload.get("warnings", [])
    ]
    expiry_warnings = snapshot.get("expiry_warnings", [])
    norm_report = snapshot.get("norm_report") or normalization

    near_month = expiries[0] if len(expiries) > 0 else None
    next_month = expiries[1] if len(expiries) > 1 else None

    def _fmt_num(value: Any, decimals: int = 2) -> str:
        if isinstance(value, (int, float)):
            if abs(value) >= 1e9:
                return f"{value / 1e9:.{decimals}f}B"
            if abs(value) >= 1e6:
                return f"{value / 1e6:.{decimals}f}M"
            if abs(value) >= 1e3:
                return f"{value / 1e3:.{decimals}f}K"
            return f"{value:.{decimals}f}"
        return str(value if value is not None else "N/A")

    def _fmt_pct(value: Any, decimals: int = 2) -> str:
        if isinstance(value, (int, float)):
            return f"{value * 100:.{decimals}f}%"
        return "N/A"

    prompt = f"""你是一位专业 CME / COMEX 黄金期权结构分析师。
请基于以下结构化快照，直接输出一份完整、可发布的中文 Markdown 分析报告。

硬性要求：
1. 只输出 Markdown 正文，不要 JSON，不要代码块说明，不要解释分析过程。
2. 程序只负责计算，你只负责写报告。
3. 至少比较两个到期月：近月 {near_month or 'N/A'} vs 次月 {next_month or 'N/A'}。
4. 风格要接近专业实盘复盘：一句话结论先行，随后给出数据口径、双月对比、GEX、墙位、Gamma Zero、IV Skew、Roll、机构意图、支撑阻力、策略框架、改判开关、数据质量。
5. 如果数据是 PRELIM，要明确提示最终数据可能修正。
6. 不得编造任何没给出的持仓、成交、IV 或价格。
7. 术语优先使用中文，保留必要英文缩写：GEX、Gamma Zero、WallScore、PNT、OI、IV、Skew。

=== 结构化快照 ===
交易日期: {trade_date}
产品: {product}
数据状态: {source_status}
数据来源: {source_url or 'N/A'}
当前价 P0: {p0}
Forward price: {forward_price} ({f_source})
是否使用真实 GEX: {used_real_gex}
分析月份: {', '.join(expiries) if expiries else 'N/A'}
近月 / 次月: {near_month or 'N/A'} / {next_month or 'N/A'}

Norm report:
- total_input_rows: {norm_report.get('total_input_rows', 'N/A')}
- duplicates_merged: {norm_report.get('duplicates_merged', 'N/A')}
- rows_missing_settlement: {norm_report.get('rows_missing_settlement', 'N/A')}
- rows_missing_delta: {norm_report.get('rows_missing_delta', 'N/A')}
- rows_filtered_by_strike: {norm_report.get('rows_filtered_by_strike', 'N/A')}

Data quality:
- zero_oi_count: {data_quality.get('zero_oi_count', 'N/A')}
- low_oi_count: {data_quality.get('low_oi_count', 'N/A')}
- proxy_strike_count: {data_quality.get('proxy_strike_count', 'N/A')}
- prelim_data_count: {data_quality.get('prelim_data_count', 'N/A')}
- warnings: {data_quality.get('warnings', [])}

Forward warnings: {forward_warnings}
Expiry warnings: {expiry_warnings}

NetGEX aggregate:
- gamma_zero: {netgex.get('gamma_zero', 'N/A')}
- gamma_zero_method: {netgex.get('gamma_zero_method', 'N/A')}
- warnings: {netgex.get('warnings', [])}

Primary intent:
- primary_type: {intent.get('primary_intent', {}).get('intent_type', intent.get('type', 'N/A'))}
- score: {intent.get('primary_intent', {}).get('score', intent.get('score', 'N/A'))}
- evidence: {intent.get('primary_intent', {}).get('evidence', intent.get('evidence', []))}
- all_scores: {intent.get('all_scores', {})}

Roll signals: {roll_signals}
Calibration: {calibration}

Audit fields:
- data_audit: {audit.get('data_audit', {})}
- black76_audit: {audit.get('black76_audit', {})}
- gex_audit: {audit.get('gex_audit', {})}
- wallscore_audit: {audit.get('wallscore_audit', {})}
- intent_audit: {audit.get('intent_audit', {})}

=== 近月 / 次月关键摘要 ===
近月 summary: {gex_summary_by_expiry.get(near_month, {}) if near_month else {}}
次月 summary: {gex_summary_by_expiry.get(next_month, {}) if next_month else {}}

近月 top GEX: {gex_top_by_expiry.get(near_month, [])[:5] if near_month else []}
次月 top GEX: {gex_top_by_expiry.get(next_month, [])[:5] if next_month else []}

近月 exposure summary: {exposure_summary_by_expiry.get(near_month, {}) if near_month else {}}
次月 exposure summary: {exposure_summary_by_expiry.get(next_month, {}) if next_month else {}}

近月 IV skew: {iv_skew_by_expiry.get(near_month, {}) if near_month else {}}
次月 IV skew: {iv_skew_by_expiry.get(next_month, {}) if next_month else {}}

Top walls（按已排序结果前 15 条）：
{scored_walls[:15] if scored_walls else wall_scores[:15]}

=== 输出结构建议 ===
请按以下章节顺序输出，并写成真正的分析稿，而不是模板填空：

# CME 黄金期权结构分析报告 — {trade_date}

## 数据声明
## 一句话结论
## 数据口径
## 近月 / 次月对比
## 核心 GEX 结果
## 重点墙位
## Gamma Zero / 分水岭
## IV Smile / Skew
## Roll / 换月迁移
## 机构意图（I1–I4）
## 支撑 / 阻力地图
## 实盘策略框架
## 改判开关
## 数据质量与局限性

=== 写作风格要求 ===
- 语气要像专业黄金期权分析师的成稿。
- 结论先行，解释后置。
- 尽量使用这类表达：最强防守地板、最强真实 GEX 磁吸位、方向分水岭、主战区、库存墙、再平衡、不是趋势确认。
- 如果结构偏防守但仍有上方弹性，要明确写"不是趋势确认"。
- 仅引用本期快照中的价格与结构，不由单一价位推断趋势启动。
- 必须说明 Gamma Zero 仅基于 Black-76 可估值行，Proxy 行不参与零轴拟合。
- 必须说明 WallScore 的 GEX/OI/ΔOI/Volume/Block-PNT/Distance 分项公式。
- 如果近月和次月出现分歧，要强调迁移、分层、接力。
- 如果 PRELIM 数据存在，务必在开头或数据口径中说明风险。

=== 硬性工程字段要求（每版必写，不可省略） ===
1. 数据口径章必须包含全链审计表：product_rows / valid_rows / analysis_range / range_rows / excluded_outside_analysis_range / full_chain_filter_excluded / rows_missing_settlement / rows_missing_delta / black76_rows / proxy_rows / proxy_gex_share。必须写 gamma_zero_proxy_included=false。
2. 各到期月参数表必须包含：trade_date / expiry_date / T / F / F_source / F_pairs_used / D。
3. WallScore 表必须包含 dominant_side 和 wall_role 两列（来自快照中的 dominant_side 字段）。
4. Gamma Zero 章必须写明 cross_month_reference_price 和 report_p0_source，不能只拿 JUN F 近似。
5. 机构意图章列出 I1/I2/I3/I4 的已记录得分。首选解释以 primary_type 为准，注明所选月份。与此冲突的旧版 wording 不采纳。缺项留空，评分不代表概率。没有同口径跨期证据时，不写结构迁移。
   解释 25Δ 和 10Δ 时，按同月同档看跌隐波减看涨隐波，差值用百分点。10Δ 比 25Δ 离平值更远。只凭偏斜上升无法判断看跌隐波本身上涨，需分别核对两侧变化。
6. 无 live_p0 时必须写明"以下为日终结构剧本，实际使用前需用 live_p0 重新排序上下支撑阻力"。
7. 如有前后日对比（较上一日变化），必须写明 comparison_baseline：同程序版本、同 analysis_range、同 Black-76 口径、同 gex_scope=main_range、proxy_included_in_zero=false。

只输出最终 Markdown 正文，不要额外说明。"""
    return prompt



def _normalize_data_quality(data_quality: dict[str, Any]) -> dict[str, Any]:
    categories = data_quality.get("categories", {}) if isinstance(data_quality, dict) else {}
    if not categories:
        return data_quality
    normalized = dict(data_quality)
    normalized.setdefault("zero_oi_count", categories.get("zero_oi"))
    normalized.setdefault("low_oi_count", categories.get("low_oi"))
    normalized.setdefault("proxy_strike_count", categories.get("proxy_strikes"))
    normalized.setdefault("prelim_data_count", categories.get("prelim_data"))
    normalized.setdefault("rows_missing_settlement", categories.get("rows_missing_settlement"))
    normalized.setdefault("rows_missing_delta", categories.get("rows_missing_delta"))
    normalized.setdefault("rows_filtered_by_strike", categories.get("rows_filtered_by_strike"))
    normalized.setdefault("duplicates_merged", categories.get("duplicates_merged"))
    return normalized

def parse_llm_response(text: str) -> str:
    """Return raw Markdown response from the agent.

    The agent is expected to output Markdown directly. This helper only trims
    surrounding whitespace and strips code fences if the model added them.
    """
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        if lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1])
        else:
            text = "\n".join(lines[1:])
    return text.strip()


# ── LLM-powered conclusion ──────────────────────────────────────


def invoke_options_llm(snapshot: dict[str, Any], *, gateway=None, report_id: str | None = None) -> dict[str, Any]:
    """Call LLM with options analysis snapshot, return structured result.

    Returns dict with keys:
        - markdown: str (full LLM markdown report)
        - one_line_conclusion: str
        - model: str
        - provider: str
        - latency_ms: int
        - tokens: dict
    """
    from apps.llm.gateway import LLMGateway

    clean_snapshot = _sanitize_options_snapshot_for_llm(snapshot)
    prompt = build_conclusion_prompt(clean_snapshot)

    audit_context: dict[str, Any] = {
        "caller": "options.invoke_options_llm",
        "report_id": report_id,
        "run_id": clean_snapshot.get("run_id"),
        "snapshot_id": clean_snapshot.get("snapshot_id"),
        "trade_date": clean_snapshot.get("trade_date"),
        "input_payload": clean_snapshot,
    }
    if getattr(gateway, "supports_evidence_bundle", False):
        if "cme_main_analysis" in clean_snapshot and isinstance(clean_snapshot["cme_main_analysis"], dict):
            from apps.analysis.options.main_report import build_cme_packet_bundle
            audit_context["packet_bundle"] = build_cme_packet_bundle(clean_snapshot["cme_main_analysis"])
        elif clean_snapshot.get("version") == "cme_options_visual_report.v1":
            audit_context["packet_bundle"] = {
                "packet": clean_snapshot,
                "title": "CME 黄金期权轻度加工结构证据包",
                "bundle_kind": "cme_options_visual_snapshot",
                "sections": {
                    "00_overview_and_metrics.json": (
                        "核心结论、到期月范围(<=2)、模型参数、关键指标与数据质量备注",
                        {
                            k: clean_snapshot.get(k)
                            for k in (
                                "version", "trade_date", "product", "expiries", "data_source_status",
                                "core_conclusion", "model_parameters", "key_metrics",
                                "institutional_intent", "data_quality_notes", "source_refs",
                            )
                            if k in clean_snapshot
                        },
                    ),
                    "01_walls_greeks_and_levels.json": (
                        "2000+ 活跃墙位、GEX/IV/Greeks、滚仓与场景框架",
                        {
                            k: clean_snapshot.get(k)
                            for k in (
                                "gex_top_walls", "gex_changes", "iv_skew_rows", "greeks",
                                "call_oi_walls", "put_oi_walls", "wall_scores", "roll_structure",
                                "support_levels", "resistance_levels", "scenarios", "switches",
                            )
                            if k in clean_snapshot
                        },
                    ),
                },
            }
        else:
            audit_context["packet_bundle"] = {
                "packet": clean_snapshot,
                "title": "CME 黄金期权分析证据包",
                "bundle_kind": "cme_options_snapshot",
                "sections": {
                    "00_overview_and_audit.json": (
                        "交易日期、数据源、参数、对账与数据质量",
                        {
                            k: clean_snapshot.get(k)
                            for k in ("trade_date", "snapshot_id", "data_source", "parameters", "expiry_selection", "audit", "data_quality")
                            if k in clean_snapshot
                        },
                    ),
                    "01_structure_and_gex.json": (
                        "GEX、意图、滚仓、活跃墙位与核验结构",
                        {
                            k: clean_snapshot.get(k)
                            for k in ("gex", "gex_semantics", "walls", "intent", "roll_signals", "calibration", "presentation", "verified_structure")
                            if k in clean_snapshot
                        },
                    ),
                },
            }

    call = gateway.chat_sync if gateway is not None else LLMGateway.for_report().chat_sync
    # A paired report can take several minutes. Never resend a long generation automatically.
    request_options = {"request_timeout": 600, "max_retries": 0} if snapshot.get("cme_main_analysis") else {}
    response = call(
        messages=[
            {
                "role": "system",
                "content": "你是一位专业 CME / COMEX 黄金期权结构分析师。只输出 Markdown 正文。",
            },
            {"role": "user", "content": prompt},
        ],
        temperature=0.3,
        **request_options,
        audit_context=audit_context,
    )

    markdown = parse_llm_response(response.content)

    # Extract one-line conclusion
    import re
    conclusion_match = re.search(
        r"##\s*一句话结论\s*\n(.+?)(?=\n##|\Z)", markdown, re.DOTALL
    )
    one_line = conclusion_match.group(1).strip() if conclusion_match else ""

    return {
        "markdown": markdown,
        "one_line_conclusion": one_line,
        "model": response.model,
        "provider": response.provider,
        "latency_ms": response.latency_ms,
        "tokens": response.usage,
        "audit_id": getattr(response, "audit_id", None),
    }
