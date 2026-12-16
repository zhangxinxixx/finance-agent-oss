"""Deterministic thematic analysis engine for Polymarket market-odds snapshots.

Strictly read-only over already-normalized, byte-backed odds items and
traditional market references. Never invents numbers, never elevates external
prediction-market odds into a standalone trading directive, and records full
quality audit metadata so downstream API/UI gates can verify provenance.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from apps.features.market_odds.polymarket_evidence import (
    PolymarketOddsItem,
    PolymarketOddsSnapshot,
    TraditionalMarketReference,
)

THEMATIC_ANALYSIS_SCHEMA_VERSION = "market_odds_thematic_analysis.v1"

_DOMAIN_META: tuple[tuple[str, str, set[str]], ...] = (
    ("precious_metals", "黄金 / 白银", {"XAUUSD", "XAGUSD"}),
    ("oil", "WTI / 原油", {"WTI", "BRENT"}),
    ("policy_fed", "美联储利率路径", {"FED_POLICY_RATE"}),
    ("macro_economy", "美国通胀、就业与衰退", {"MACRO_INFLATION", "MACRO_LABOR", "MACRO_GROWTH"}),
    ("geopolitics", "中东地缘与霍尔木兹海峡", {"STRAIT_OF_HORMUZ", "GEOPOLITICS_IRAN", "GEOPOLITICS"}),
)


def _fmt_pct(prob: float) -> str:
    return f"{prob * 100:.1f}%"


def _fmt_pp(delta: float | None) -> str:
    if delta is None:
        return "24h 变化缺"
    sign = "+" if delta > 0 else ""
    return f"{sign}{delta:.1f}pp"


def _fmt_ref_value(ref: TraditionalMarketReference) -> str:
    if ref.value is None:
        return "缺失"
    if isinstance(ref.value, float):
        if ref.unit in {"%", "percent"}:
            base = f"{ref.value:.2f}%"
        elif ref.unit in {"USD/oz", "USD/bbl", "USD"}:
            base = f"${ref.value:,.2f}"
        else:
            base = f"{ref.value:,.2f}{ref.unit}"
    else:
        base = f"{ref.value}{ref.unit}"
    extras = []
    if ref.change_text:
        extras.append(ref.change_text)
    if ref.observed_at:
        extras.append(f"观测 {ref.observed_at[:16].replace('T', ' ')}")
    if ref.status == "stale":
        extras.append("陈旧参考")
    return f"{ref.label} {base}" + (f"（{'；'.join(extras)}）" if extras else "")


def _domain_references(group_key: str, refs: list[TraditionalMarketReference]) -> list[TraditionalMarketReference]:
    mapping = {
        "precious_metals": {"XAUUSD", "XAGUSD", "CME_GOLD_OPTIONS"},
        "oil": {"WTI", "USOIL", "BRENT"},
        "policy_fed": {"FEDWATCH", "US02Y", "US10Y", "REAL10Y"},
        "macro_economy": {"REAL10Y", "T10YIE", "DXY", "US10Y"},
        "geopolitics": {"WTI", "USOIL", "XAUUSD", "DXY"},
    }
    wanted = mapping.get(group_key, set())
    return [r for r in refs if r.asset in wanted or r.key in wanted]


def _pick_top_movers(items: list[PolymarketOddsItem], limit: int = 3) -> list[PolymarketOddsItem]:
    with_move = [item for item in items if item.change_24h is not None and abs(item.change_24h) >= 0.5]
    if with_move:
        return sorted(with_move, key=lambda x: (abs(x.change_24h or 0.0), x.probability), reverse=True)[:limit]
    return sorted(items, key=lambda x: x.probability, reverse=True)[:limit]


def _summarize_precious_metals(
    items: list[PolymarketOddsItem],
    refs: list[TraditionalMarketReference],
) -> tuple[str, str, str, list[str]]:
    gold_items = [i for i in items if i.asset == "XAUUSD"]
    silver_items = [i for i in items if i.asset == "XAGUSD"]
    up_gold = sorted([i for i in gold_items if i.direction == "up"], key=lambda x: x.probability, reverse=True)
    down_gold = sorted([i for i in gold_items if i.direction == "down"], key=lambda x: x.probability, reverse=True)

    up_moves = [i.change_24h for i in up_gold if i.change_24h is not None]
    down_moves = [i.change_24h for i in down_gold if i.change_24h is not None]
    avg_up_move = sum(up_moves) / len(up_moves) if up_moves else None
    avg_down_move = sum(down_moves) / len(down_moves) if down_moves else None

    if avg_up_move is not None and avg_up_move <= -2.0 and (avg_down_move is None or avg_down_move >= -0.5):
        headline_part = "黄金反弹押注收窄、下探赔率相对抬头"
    elif avg_up_move is not None and avg_up_move >= 2.0:
        headline_part = "黄金上行触及赔率走高"
    elif avg_down_move is not None and avg_down_move >= 2.0:
        headline_part = "黄金回调下探赔率升温"
    else:
        headline_part = "黄金区间触及赔率维持震荡定价"

    details: list[str] = []
    if up_gold:
        top_up = up_gold[0]
        details.append(f"上行代表合约「{top_up.outcome_label}」{_fmt_pct(top_up.probability)}（24h {_fmt_pp(top_up.change_24h)}）")
    if down_gold:
        top_dn = down_gold[0]
        details.append(f"下行代表合约「{top_dn.outcome_label}」{_fmt_pct(top_dn.probability)}（24h {_fmt_pp(top_dn.change_24h)}）")
    if silver_items:
        top_ag = sorted(silver_items, key=lambda x: abs(x.change_24h or 0.0), reverse=True)[0]
        details.append(f"白银「{top_ag.outcome_label}」{_fmt_pct(top_ag.probability)}（24h {_fmt_pp(top_ag.change_24h)}）")

    lead_signal = f"{headline_part}：" + "；".join(details) + "。" if details else f"{headline_part}。"
    transmission = (
        "预测市场黄金合约为期限内「曾触及」概率（ever-touch），反映市场对波动边界与尾部风险的定价；"
        "上行触及赔率回落叠加下行赔率持稳或抬升时，通常意味着短线追高意愿转弱，需对照现货价格与 CME 期权墙位确认区间支撑。"
    )
    watches = [
        "现货 XAUUSD 与主要上/下行触及目标价的距离及日线承接",
        "CME 黄金期权最近到期月 Call/Put 活墙是否同步下移或换手",
    ]
    return headline_part, lead_signal, transmission, watches


def _summarize_oil(
    items: list[PolymarketOddsItem],
    refs: list[TraditionalMarketReference],
) -> tuple[str, str, str, list[str]]:
    up_oil = sorted([i for i in items if i.direction == "up"], key=lambda x: x.probability, reverse=True)
    high_tail_drops = [i for i in up_oil if i.change_24h is not None and i.change_24h <= -1.5]
    high_tail_rises = [i for i in up_oil if i.change_24h is not None and i.change_24h >= 1.5]

    if high_tail_drops and not high_tail_rises:
        headline_part = "原油极端高价预期退潮"
    elif high_tail_rises and not high_tail_drops:
        headline_part = "原油上行风险溢价升温"
    elif high_tail_drops and high_tail_rises:
        headline_part = "原油近端与极端高价赔率分化"
    else:
        headline_part = "原油尾部赔率整体平稳"

    movers = _pick_top_movers(items, limit=2)
    details = [
        f"「{m.outcome_label}」{_fmt_pct(m.probability)}（24h {_fmt_pp(m.change_24h)}）"
        for m in movers
    ]
    lead_signal = f"{headline_part}：" + "；".join(details) + "。" if details else f"{headline_part}。"
    transmission = (
        "原油赔率主要通过「再通胀预期 → 美联储利率路径 → 实际利率」和「地缘避险溢价」两条通道影响黄金："
        "极端油价尾部回落可缓和滞胀恐慌，但若近端油价维持韧性，仍可能强化利率高位预期并压制无息黄金。"
    )
    watches = [
        "WTI 现货价格与霍尔木兹海峡通航赔率是否同步回落",
        "10Y 通胀补偿（T10YIE）与 10Y 实际利率（DFII10）对油价变动的传导方向",
    ]
    return headline_part, lead_signal, transmission, watches


def _summarize_policy_fed(
    items: list[PolymarketOddsItem],
    refs: list[TraditionalMarketReference],
    comparisons: list[dict[str, Any]],
) -> tuple[str, str, str, list[str]]:
    dominant = sorted(items, key=lambda x: x.probability, reverse=True)[0]
    hike_items = [i for i in items if i.predicate in {"hike_25bp", "hike_50bp_plus"}]
    cut_items = [i for i in items if i.predicate in {"cut_25bp", "cut_50bp_plus"}]
    top_hike = sorted(hike_items, key=lambda x: x.probability, reverse=True)[0] if hike_items else None
    top_cut = sorted(cut_items, key=lambda x: x.probability, reverse=True)[0] if cut_items else None

    if top_hike and top_hike.probability >= 0.5:
        if top_hike.change_24h is not None and top_hike.change_24h >= 1.0:
            headline_part = f"{top_hike.outcome_label}赔率走高至{_fmt_pct(top_hike.probability)}"
        else:
            headline_part = f"{top_hike.outcome_label}维持主导（{_fmt_pct(top_hike.probability)}）"
    elif top_cut and top_cut.probability >= 0.5:
        headline_part = f"{top_cut.outcome_label}占优（{_fmt_pct(top_cut.probability)}）"
    else:
        headline_part = f"{dominant.outcome_label}赔率居首（{_fmt_pct(dominant.probability)}）"

    top_rows = sorted(items, key=lambda x: x.probability, reverse=True)[:3]
    details = [
        f"「{m.outcome_label}」{_fmt_pct(m.probability)}（24h {_fmt_pp(m.change_24h)}"
        + (f"，7d {_fmt_pp(m.change_1w)}" if m.change_1w is not None else "")
        + "）"
        for m in top_rows
    ]
    comp_note = ""
    if comparisons:
        c = comparisons[0]
        comp_note = (
            f"；与同会议 CME FedWatch 对照为{'一致' if c['comparison_status'] == 'supports' else '存在分歧'}"
            f"（外部 {_fmt_pct(c['external_probability'])} vs 内部 {_fmt_pct(c['internal_probability'])}，"
            f"差 {c['probability_gap'] * 100:+.1f}pp）"
        )
    lead_signal = f"{headline_part}：" + "；".join(details) + comp_note + "。"
    transmission = (
        "美联储政策路径直接重定短端名义利率（US02Y）、10Y 实际利率（DFII10）与美元指数（DXY）。"
        "加息或维持高位赔率上升通常提高持金机会成本，压制黄金估值；降息赔率回升则边际利好黄金。"
    )
    watches = [
        "Polymarket 与 CME FedWatch 同次 FOMC 会议的概率差是否扩大或收敛",
        "2Y/10Y 美债收益率与 10Y TIPS 实际利率是否同步确认鹰派/鸽派重定价",
    ]
    return headline_part, lead_signal, transmission, watches


def _summarize_macro_economy(
    items: list[PolymarketOddsItem],
    refs: list[TraditionalMarketReference],
) -> tuple[str, str, str, list[str]]:
    movers = _pick_top_movers(items, limit=3)
    headline_part = f"宏观赔率聚焦{movers[0].outcome_label}（{_fmt_pct(movers[0].probability)}）"
    details = [f"「{m.outcome_label}」{_fmt_pct(m.probability)}（24h {_fmt_pp(m.change_24h)}）" for m in movers]
    lead_signal = "美国通胀、就业与衰退预期分布：" + "；".join(details) + "。"
    transmission = (
        "核心通胀（CPI/PCE）偏热将约束降息空间并推高实际利率；失业率抬升或衰退赔率升温则会压低实际利率预期并触发避险买盘。"
    )
    watches = [
        "即将发布的官方 CPI / PCE / 非农失业率公布值与预测市场众数区间的偏差",
        "高收益信用利差（HY OAS）是否同步反映衰退风险定价",
    ]
    return headline_part, lead_signal, transmission, watches


def _summarize_geopolitics(
    items: list[PolymarketOddsItem],
    refs: list[TraditionalMarketReference],
) -> tuple[str, str, str, list[str]]:
    movers = _pick_top_movers(items, limit=3)
    headline_part = f"地缘赔率焦点：{movers[0].outcome_label}（{_fmt_pct(movers[0].probability)}）"
    details = [f"「{m.outcome_label}」{_fmt_pct(m.probability)}（24h {_fmt_pp(m.change_24h)}）" for m in movers]
    lead_signal = "中东停火与霍尔木兹航运赔率：" + "；".join(details) + "。"
    transmission = (
        "中东停火延续与霍尔木兹海峡通航赔率若上升，将压缩原油风险溢价并弱化黄金短线地缘避险买盘；"
        "若停火破裂或航运受阻赔率回升，则同时推升油价与避险需求（需区分再通胀压制还是避险主导）。"
    )
    watches = [
        "中东停火/航运赔率变化是否同步反映在原油与黄金的避险买盘中",
        "主流官方渠道与突发新闻快讯对停火及航运进展的核实情况",
    ]
    return headline_part, lead_signal, transmission, watches


def build_market_odds_thematic_analysis(
    snapshot: PolymarketOddsSnapshot,
    *,
    internal_comparisons: list[dict[str, Any]] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Generate a fully audited, deterministic thematic analysis for a Polymarket snapshot."""

    created = generated_at or datetime.now(timezone.utc).isoformat()
    comparisons = list(internal_comparisons or [])
    eligible_items = [item for item in snapshot.items if item.extraction_status == "accepted"]
    working_items = eligible_items if eligible_items else [
        item for item in snapshot.items if item.extraction_status != "rejected"
    ]

    domain_cards: list[dict[str, Any]] = []
    headline_fragments: dict[str, str] = {}
    overview_sentences: list[str] = []
    all_watches: list[str] = []

    for group_key, title, assets in _DOMAIN_META:
        group_items = [item for item in working_items if item.group_key == group_key or item.asset in assets]
        if not group_items:
            continue
        group_refs = _domain_references(group_key, snapshot.traditional_references)
        ref_summary = (
            "；".join(_fmt_ref_value(r) for r in group_refs)
            if group_refs
            else "暂无同日已落库的传统市场参照，需结合现货行情与政策页交叉核对。"
        )
        group_comparisons = [
            c for c in comparisons
            if any(item.item_id == c.get("external_item_id") for item in group_items)
        ]

        if group_key == "precious_metals":
            h_part, lead, transmission, watches = _summarize_precious_metals(group_items, group_refs)
        elif group_key == "oil":
            h_part, lead, transmission, watches = _summarize_oil(group_items, group_refs)
        elif group_key == "policy_fed":
            h_part, lead, transmission, watches = _summarize_policy_fed(group_items, group_refs, group_comparisons)
        elif group_key == "macro_economy":
            h_part, lead, transmission, watches = _summarize_macro_economy(group_items, group_refs)
        else:
            h_part, lead, transmission, watches = _summarize_geopolitics(group_items, group_refs)

        headline_fragments[group_key] = h_part
        if group_key in {"oil", "policy_fed", "precious_metals", "geopolitics"}:
            overview_sentences.append(lead)
        all_watches.extend(watches)

        movers = _pick_top_movers(group_items, limit=3)
        domain_cards.append(
            {
                "group_key": group_key,
                "title": title,
                "item_count": len(group_items),
                "accepted_count": sum(1 for i in group_items if i.extraction_status == "accepted"),
                "lead_signal": lead,
                "top_movers": [
                    {
                        "item_id": m.item_id,
                        "outcome_label": m.outcome_label,
                        "asset": m.asset,
                        "probability": m.probability,
                        "probability_raw": m.probability_raw,
                        "change_24h": m.change_24h,
                        "change_1w": m.change_1w,
                        "horizon_end": m.horizon_end,
                        "liquidity_usd": m.liquidity_usd,
                        "volume_24h_usd": m.volume_24h_usd,
                        "event_url": m.event_url,
                    }
                    for m in movers
                ],
                "traditional_market_reference": ref_summary,
                "gold_transmission": transmission,
                "watch_conditions": watches,
            }
        )

    # Compose crisp headline prioritizing Oil + Fed + Gold (matching executive market-odds table style)
    headline_parts = [
        headline_fragments[k]
        for k in ("oil", "policy_fed", "precious_metals", "geopolitics")
        if k in headline_fragments
    ][:2]
    headline = "，".join(headline_parts) if headline_parts else "市场赔率专题实时跟踪"
    overview = " ".join(overview_sentences[:3]) if overview_sentences else "当前快照暂无足够活跃合约生成跨资产赔率概览。"

    structure_summary = (
        f"本期覆盖 Polymarket {snapshot.event_count} 个活跃主题、{len(snapshot.items)} 条合约"
        f"（其中 {len(eligible_items)} 条满足流动性与价差核验）。{overview}"
    )

    # Dedicated Gold implication combining Precious Metals + Fed + Oil + Traditional Refs
    gold_bits: list[str] = []
    if "precious_metals" in headline_fragments:
        gold_bits.append(headline_fragments["precious_metals"])
    if "policy_fed" in headline_fragments:
        gold_bits.append(f"利率端呈现「{headline_fragments['policy_fed']}」")
    if "oil" in headline_fragments:
        gold_bits.append(f"能源端表现为「{headline_fragments['oil']}」")
    xau_ref = next((r for r in snapshot.traditional_references if r.asset == "XAUUSD" and r.value is not None), None)
    if xau_ref is not None:
        gold_bits.append(f"参照传统市场 {_fmt_ref_value(xau_ref)}")
    gold_implication = (
        "；".join(gold_bits)
        + "。预测市场赔率属于外部单源辅助证据（反映事件/触及概率分布，不等同于方向承诺），须与实际利率、美元指数及 CME 期权结构联合验证，不独立决定策略方向。"
        if gold_bits
        else "当前外部赔率缺少足够活跃的黄金关联合约，暂不生成黄金辅助解读。"
    )

    deduped_watches = list(dict.fromkeys(all_watches))[:6]
    if not deduped_watches:
        deduped_watches = [
            "当前现货黄金价格与主要触及目标位的距离",
            "CME FedWatch 与预测市场同次会议的利率概率差",
            "美元指数、10Y 实际利率与油价的同步验证",
        ]

    input_ok = bool(eligible_items) and snapshot.extraction_status == "accepted"
    output_ok = bool(domain_cards and structure_summary and gold_implication)
    audit_status = "accepted" if input_ok and output_ok else "needs_review"

    return {
        "schema_version": THEMATIC_ANALYSIS_SCHEMA_VERSION,
        "snapshot_id": snapshot.snapshot_id,
        "article_id": snapshot.article_id,
        "report_id": snapshot.report_id,
        "trade_date": snapshot.trade_date,
        "as_of": snapshot.published_at,
        "generated_at": created,
        "source_kind": snapshot.source_kind,
        "data_category": "external_opinion",
        "headline": headline,
        "overview": overview,
        "one_line_conclusion": structure_summary,
        "gold_analysis": gold_implication,
        "unresolved_items": deduped_watches,
        "domain_cards": domain_cards,
        "evidence_item_ids": [item.item_id for item in eligible_items],
        "quality_audit": {
            "status": audit_status,
            "input_quality_audit": {
                "status": "accepted" if input_ok else "needs_review",
                "accepted_item_count": len(eligible_items),
                "total_item_count": len(snapshot.items),
                "collection_status": snapshot.collection_status,
            },
            "output_quality_audit": {
                "status": "accepted" if output_ok else "needs_review",
                "domain_card_count": len(domain_cards),
                "has_traditional_references": bool(snapshot.traditional_references),
                "comparable_internal_count": len(comparisons),
            },
        },
    }
