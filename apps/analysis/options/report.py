"""Render options analysis as a Chinese Markdown report.

Sections follow the MVP template from cme_gold_options_analysis_rules_prompt.md:
  一句话结论 | 数据口径 | 核心 GEX 结果 | 重点墙位 |
  OI-Signed GEX Proxy / Proxy Gamma Flip | Delta/Vega/Theta | 订单墙 / WallScore |
  Roll / 换月迁移 | I1-I4 机构意图 | 支撑/阻力 |
  IV Smile / Skew | 实盘策略卡片 | 数据质量与局限性.
"""

from __future__ import annotations

from apps.analysis.options.snapshot import INTENT_LABELS, OptionsAnalysisResult
from apps.features.options.pnt import PNT_ACTIVITY_METHOD, complete_volume, observed_volume

_WALL_TYPE_LABELS: dict[str, str] = {
    "active": "活墙",
    "static": "静墙",
    "turnover": "换手墙",
    "new": "新增墙",
    "pin": "Pin 墙",
    "resistance": "阻力墙",
    "support": "支撑墙",
}

_ROLL_TYPE_LABELS: dict[str, str] = {
    "call_roll_up": "Call Roll Up（看涨移仓上行）",
    "put_roll_down": "Put Roll Down（看跌移仓下行）",
    "protection_upshift": "保护性 Put 上移（收紧保护）",
    "upside_tail_migration": "上行尾部迁移",
}

_STRUCTURE_LABELS: dict[str, str] = {
    "net_call_dominated": "Call-GEX 主导，上方弹性更强",
    "net_put_dominated": "Put-GEX 主导，下方保护明显",
    "balanced": "Call/Put 均衡",
    "unavailable": "GEX 暂缺",
}


def _fmt_num(value: float | None, decimals: int = 2) -> str:
    if value is None:
        return "—"
    if abs(value) >= 1e9:
        return f"{value / 1e9:.{decimals}f}B"
    if abs(value) >= 1e6:
        return f"{value / 1e6:.{decimals}f}M"
    if abs(value) >= 1e3:
        return f"{value / 1e3:.{decimals}f}K"
    return f"{value:.{decimals}f}"


def _fmt_pct(value: float | None, decimals: int = 2) -> str:
    if value is None:
        return "N/A"
    return f"{value * 100:.{decimals}f}%"


def _wall_type_zh(wall_type: str) -> str:
    return _WALL_TYPE_LABELS.get(wall_type, wall_type)


def _fmt_maybe_num(value: object, decimals: int = 1) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.{decimals}f}"
    if value is None:
        return "N/A"
    return str(value)


def _dominant_side(net_gex: float, total_gex: float | None = None) -> str:
    """Classify economic GEX bias for display.

    Wall side can be BOTH for active/pin walls; this helper exposes whether
    CallGEX or PutGEX is economically dominant at the strike.
    """
    if total_gex and abs(net_gex) <= abs(total_gex) * 0.05:
        return "Balanced"
    if net_gex > 0:
        return "Call"
    if net_gex < 0:
        return "Put"
    return "Balanced"


def _wall_role_from_bias(net_gex: float, strike: int, gamma_zero: float | None) -> str:
    if gamma_zero is not None and abs(strike - gamma_zero) <= 25:
        return "Proxy Gamma Flip / 方向分水岭"
    if net_gex < 0:
        return "Put 防守 / 支撑"
    if net_gex > 0:
        return "Call 压制 / 修复目标"
    return "双边换手 / 磁吸"


def _audit_counts(result: OptionsAnalysisResult) -> dict[str, int | float]:
    proxy_rows = sum(1 for exposure in result.exposures if exposure.method == "proxy")
    black76_rows = sum(1 for exposure in result.exposures if exposure.method == "black76")
    shape_proxy_oi_total = sum(
        float(exposure.shape_proxy_oi or 0.0)
        for exposure in result.exposures
        if exposure.method == "proxy"
    )
    return {
        "raw_rows": result.norm_report.total_input_rows,
        "range_rows": sum(
            1 for row in result.normalized_rows
            if result.analysis_strike_min <= row.strike <= result.analysis_strike_max
        ),
        "valid_rows": len(result.normalized_rows),
        "black76_rows": black76_rows,
        "proxy_rows": proxy_rows,
        # Kept as a compatibility key; shape-only rows are never USD GEX.
        "proxy_gex_share": 0.0,
        "shape_proxy_oi_total": shape_proxy_oi_total,
    }


def _directional_targets(
    candidates: list[float | int | None],
    *,
    anchor: float,
    direction: str,
) -> list[float]:
    unique: dict[float, float] = {}
    for candidate in candidates:
        if candidate is None:
            continue
        value = float(candidate)
        if direction == "up" and value <= anchor:
            continue
        if direction == "down" and value >= anchor:
            continue
        unique.setdefault(round(value, 6), value)
    return sorted(unique.values(), reverse=direction == "down")[:3]


def _target_label(index: int) -> str:
    return {1: "第一目标", 2: "第二目标", 3: "第三目标"}.get(index, f"目标 {index}")


def _format_pnt_activity(pnt_volumes, block_volumes, *, legacy=False) -> str:
    if legacy:
        pnt_volumes = [value or None for value in pnt_volumes]
        block_volumes = [value or None for value in block_volumes]
    pnt = None if legacy else complete_volume(pnt_volumes)
    observed_pnt = observed_volume(pnt_volumes)
    block = observed_volume(block_volumes)
    if pnt is not None:
        pieces = [f"PNT {pnt:,}"]
    elif observed_pnt is not None:
        pieces = [f"已观测 PNT {observed_pnt:,}（总量未核验）"]
    else:
        pieces = ["PNT 暂缺"]
    if block is not None:
        pieces.append(f"已观测 Block 子集 {block:,}")
    return "，".join(pieces)


def _aggregate_position_levels(result: OptionsAnalysisResult) -> list[dict]:
    """Aggregate absolute CME inventory by strike across selected expiries."""
    levels: dict[int, dict] = {}
    for metric in result.strike_metrics:
        level = levels.setdefault(
            metric.strike,
            {
                "strike": metric.strike,
                "call_oi": 0,
                "put_oi": 0,
                "oi_change": 0,
                "volume": 0,
                "pnt_volumes": [],
                "block_volumes": [],
                "total_gex": 0.0,
                "net_gex": 0.0,
            },
        )
        level["call_oi"] += metric.call_oi
        level["put_oi"] += metric.put_oi
        level["oi_change"] += metric.call_oi_change + metric.put_oi_change
        level["volume"] += metric.call_volume + metric.put_volume
        level["pnt_volumes"].extend(metric.pnt_volumes())
        level["block_volumes"].extend(metric.block_volumes())
        level["total_gex"] += abs(metric.call_gex) + abs(metric.put_gex)
        level["net_gex"] += metric.net_gex

    for level in levels.values():
        level["total_oi"] = int(level["call_oi"]) + int(level["put_oi"])
        level["distance_pct"] = (
            (int(level["strike"]) - result.report_p0) / result.report_p0 * 100
            if result.report_p0
            else None
        )
    return sorted(levels.values(), key=lambda item: (int(item["total_oi"]), int(item["volume"])), reverse=True)


def _scenario_levels(
    result: OptionsAnalysisResult,
    *,
    anchor: float | None,
) -> tuple[list[float], list[float]]:
    if anchor is None:
        return [], []
    strikes = sorted({float(metric.strike) for metric in result.strike_metrics})
    supports = sorted((strike for strike in strikes if strike < anchor), reverse=True)[:3]
    resistances = sorted(strike for strike in strikes if strike > anchor)[:4]
    return supports, resistances


_REPORT_TERMS = {
    "parity_inferred": "看涨与看跌期权平价推算",
    "near_expiry_parity_fallback": "近月期权平价推算",
    "nearest_two_eligible": "最近两个合格到期月",
    "caller_supplied": "指定到期窗口", "all_available_expiries": "全部可用到期月",
    "report_p0_plus_minus_1000": "日终参考价上下各 1000 美元，边界按行权价格距取整",
    "default_3800_5000": "默认分析区间", "explicit": "指定分析区间",
    "linear_interpolation": "由净敞口曲线相邻网格点求零轴",
    "prelim_only": "仅有初步公告", "final_only": "仅有最终公告",
    "not_provided": "未提供", "unavailable": "不可用", "manual": "手工指定", "user": "指定远期价格",
    "pg62_futures_settlement": "PG62 黄金期货结算价",
    "pg64_expiration_calendar": "PG64 到期日历",
}


def _report_term(value):
    return _REPORT_TERMS.get(value, value) if value else "未声明"


def render_options_report_markdown(result: OptionsAnalysisResult) -> str:
    """Render the full Chinese Markdown report."""
    lines: list[str] = []
    legacy_pnt = result.pnt_activity_method != PNT_ACTIVITY_METHOD
    report_p0 = result.report_p0
    live_p0 = result.live_p0
    p0 = report_p0
    gz = result.netgex.gamma_zero
    near_month = result.expiries[0] if result.expiries else None
    next_month = result.expiries[1] if len(result.expiries) > 1 else None

    # =====================================================================
    # Title
    # =====================================================================
    lines.append(f"# CME 黄金期权结构分析报告 — {result.trade_date}")
    lines.append("")
    lines.append(f"> 数据产品: {result.product} | 生成时间: {result.generated_at}")
    lines.append(f"> 分析到期窗口: {', '.join(result.expiries)}（不是全市场到期月）")
    if result.gex_semantics.get("scope") == "storage_strike_band":
        lines.append("> Gamma Flip 范围: 存储行权带内，r=0；未过滤公报明细的带外持仓不在这条网格里。")
        lines.append(f"> {result.oi_participation.get('interpretation') or ''}")
    lines.append(f"> 主交易区间: {result.analysis_strike_min}–{result.analysis_strike_max}（{_report_term(result.analysis_range_source)}）；区间外只作为尾部/异常提示")
    if near_month and next_month:
        lines.append(f"> 近月 / 次月对比: {near_month} vs {next_month}")
    lines.append("")

    # =====================================================================
    # 0. ⚠️ 数据声明
    # =====================================================================
    source_status = result.data_source_status
    status_display = {
        "PRELIM": "PRELIM（初步）",
        "PRELIMINARY": "PRELIM（初步）",
        "FINAL": "FINAL（最终）",
        "UNKNOWN": "未知",
        "PRELIM_assumed": "PRELIM（假定，来源未确认）",
    }.get(source_status, source_status)

    lines.append("## ⚠️ 数据声明")
    lines.append("")
    lines.append(f"- **数据状态: {status_display}**，最终数据可能修正。")
    if result.data_source_url:
        lines.append(f"- 来源: {result.data_source_url}")
    lines.append("- 价格口径：Gamma 与 GEX 使用各到期月的远期价格。日终结构参考价和盘中参考价分别列示，GC 期货与 XAUUSD 现货分开观察。")
    model_f_text = ", ".join(
        f"{expiry}={_fmt_maybe_num((result.forward_by_expiry.get(expiry) or {}).get('f_value'))}"
        for expiry in result.expiries
    )
    lines.append(f"- 各到期月远期价格：{model_f_text}（Black-76 / OI-Signed GEX Proxy / Gamma Flip 用价）。")
    if result.report_p0 is not None:
        ts = f"，时间: {result.report_p0_timestamp}" if result.report_p0_timestamp else ""
        lines.append(f"- 日终参考价: {result.report_p0:.2f}（来源：{_report_term(result.report_p0_source)}{ts}），用于日终结构、主交易区和 WallScore 距离权重。")
    else:
        lines.append("- 日终参考价: 未提供；结构支撑/阻力仍可输出，但不按日终锚排序。")
    if result.live_p0 is not None:
        ts = f"，时间: {result.live_p0_timestamp}" if result.live_p0_timestamp else ""
        lines.append(f"- 盘中参考价: {result.live_p0:.2f}（来源：{_report_term(result.live_p0_source)}{ts}），仅用于实盘策略卡片和当前价格上下排序。")
        lines.append("- 时间差提示: 期权结构基于 CME 公告交易日，盘中参考价采用分析时可用报价，二者可能存在时间错配。")
    else:
        lines.append("- 盘中参考价: 未提供；本报告不输出现价驱动的实盘策略卡片，只输出结构支撑/阻力。")
    lines.append("- IV 通过 CME settlement 反推 settlement-implied Black-76 IV，未使用 vendor/市场报价 IV；无法反推的行降级为 Gamma Proxy。")
    lines.append("- **OI-Signed GEX Proxy** 按公开 OI 与模型 Gamma 的 Call(+)/Put(-) 期权类型符号计算；legacy CallGEX/PutGEX 字段仍是正的腿绝对量，净值只减一次 Put。")
    lines.append("- 做市商持仓方向未知：公开 OI 不揭示 dealer 实际持仓、gamma 符号或做市商意图；GEX、墙、Gamma Flip 都是模型估计。")
    lines.append("- **Selected Expiry Window Proxy Gamma Flip** 要求所选到期月在主分析区间内的持仓量已知，且所有非零持仓腿都有 settlement-implied Black-76 Gamma。")
    concentration = result.oi_gamma_concentration_zone or {}
    concentration_levels = concentration.get("strike_levels") if isinstance(concentration, dict) else None
    if isinstance(concentration_levels, list) and concentration_levels:
        lines.append(f"- **OI/Gamma Concentration Zone**: {', '.join(str(level) for level in concentration_levels[:5])}；这是 selected window 的公开 OI/Gamma 集中区，不代表 dealer inventory。")
    else:
        lines.append("- **OI/Gamma Concentration Zone**: 当前无足够集中度数据，未生成精确区间。")
    selection = result.expiry_selection or {}
    if selection:
        coverage = selection.get("open_interest_coverage")
        coverage_text = f"{float(coverage):.1%}" if isinstance(coverage, (int, float)) else "未计算"
        policy = selection.get("selection_policy")
        policy_name = policy.get("name") if isinstance(policy, dict) else None
        lines.append(f"- 到期选择策略: {_report_term(policy_name)}；OI 覆盖率 {coverage_text}；区间外到期月不参与本次主 GEX。")
    lines.append("- 本报告不构成交易建议，不涉及自动下单。")
    lines.append("- 所有分析仅为结构识别和情景推演，需人工判断后决策。")
    lines.append("")

    # =====================================================================
    # 1. 一句话结论
    # =====================================================================
    lines.append("## 一句话结论")
    lines.append("")

    intent = result.intent
    primary = intent.primary_intent
    label_zh, desc_zh = INTENT_LABELS[primary.intent_type.value] if intent.has_metrics else ("缺少可用指标", "")

    near_summary = result.gex_summary_by_expiry.get(near_month, {}) if near_month else {}
    next_summary = result.gex_summary_by_expiry.get(next_month, {}) if next_month else {}
    near_gz = near_summary.get("gamma_zero")
    next_gz = next_summary.get("gamma_zero")
    next_f = next_summary.get("f_value")

    repair_floor = (gz + 40) if isinstance(gz, (int, float)) else ((report_p0 + 40) if report_p0 else None)
    repair_candidates = [
        sw.wall.strike
        for sw in result.scored_walls
        if sw.wall.net_gex > 0
        and (repair_floor is None or sw.wall.strike >= repair_floor)
        and (report_p0 is None or sw.wall.strike >= report_p0)
    ]
    repair_candidates = sorted(set(repair_candidates))
    # Prefer round 50/100 strike repair bands above Gamma Zero, not tiny walls
    # sitting on the zero-axis itself.
    round_repair_candidates = [strike for strike in repair_candidates if strike % 50 == 0]
    display_repair_candidates = round_repair_candidates or repair_candidates
    repair_text = "–".join(str(x) for x in display_repair_candidates[:2]) if display_repair_candidates else None

    sentence_parts = [
        (f"{result.trade_date} 黄金期权，{intent.expiry} 的首选解释为 {label_zh}" if intent.has_metrics
         else f"{result.trade_date} 黄金期权缺少可用指标，暂不判断资金行为"),
    ]
    if near_month and isinstance(near_gz, (int, float)):
        sentence_parts.append(f"{near_month} 的模型 Gamma 零点约为 {near_gz:.0f}")
    if next_month and isinstance(next_gz, (int, float)) and isinstance(next_f, (int, float)) and next_f < next_gz:
        sentence_parts.append(f"{next_month} 期货基准 {next_f:.1f} 低于该月模型 Gamma 零点 {next_gz:.1f}")
    if gz is not None:
        if repair_text:
            sentence_parts.append(f"Selected Expiry Window Proxy Gamma Flip 约 {gz:.0f}，上方需观察 {repair_text} 的价格与持仓变化")
        else:
            sentence_parts.append(f"Selected Expiry Window Proxy Gamma Flip 约 {gz:.0f}")
    lines.append("。".join(sentence_parts) + "。")
    if desc_zh:
        lines.append(f"> {desc_zh}")
    lines.append("")

    # =====================================================================
    # 2. 数据口径
    # =====================================================================
    lines.append("## 数据口径")
    lines.append("")
    nr = result.norm_report
    audit_counts = _audit_counts(result)
    lines.append("| 字段 | 数值 | 含义 |")
    lines.append("| :--- | ---: | :--- |")
    lines.append(f"| 产品明细行数 | {audit_counts['raw_rows']} | PDF 解析后、产品过滤后的原始明细行 |")
    lines.append(f"| 有效明细行数 | {audit_counts['valid_rows']} | 全链标准化有效行，保留用于尾部/异常扫描 |")
    lines.append(f"| 主分析区间 | {result.analysis_strike_min}–{result.analysis_strike_max} | 主交易区间，用于 GEX Top / WallScore / 支撑阻力 / 策略 |")
    lines.append(f"| 区间内行数 | {audit_counts['range_rows']} | 落在主交易区间内的行 |")
    lines.append(f"| 区间外保留行数 | {audit_counts['valid_rows'] - audit_counts['range_rows']} | 不进入主排名，仅进入区间外异常/尾部提示 |")
    lines.append(f"| 全链过滤行数 | {nr.rows_filtered_by_strike} | 全链硬过滤剔除行，默认 2000–12000 外 |")
    lines.append(f"| 缺少结算价的行数 | {nr.rows_missing_settlement} | 公告缺少可用结算价 |")
    lines.append(f"| 缺少公告 Delta 的行数 | {nr.rows_missing_delta} | 公告未提供有效 Delta，模型 Delta 另计 |")
    lines.append(f"| Black-76 可估值行数 | {audit_counts['black76_rows']} | 可反推 IV 并使用 Black-76 Gamma 的行 |")
    lines.append(f"| 代理方法行数 | {audit_counts['proxy_rows']} | 使用 Gamma Proxy 的行 |")
    missing_delta_keys = {(row.expiry, row.strike, row.option_type) for row in result.normalized_rows if row.delta_raw is None}
    proxy_missing_delta = any(row.method == "proxy" and (row.expiry, row.strike, row.option_type) in missing_delta_keys
                              for row in result.exposures)
    proxy_total = "缺少公告 Delta" if proxy_missing_delta else f"{audit_counts['shape_proxy_oi_total']:.2f}"
    lines.append(f"| Delta 形状加权 OI 合计 | {proxy_total} | 无量纲 delta-shape × OI；不参与 USD GEX |")
    lines.append("")
    lines.append("- 模型: Black-76（优先结算价反推 IV；无法反推 IV 的行降级为 Gamma Proxy）。")
    lines.append("- Selected Expiry Window Proxy Gamma Flip: 所选到期月的非零持仓腿均有模型估值时，才计算主交易区间的跨月曲线及零轴。")
    lines.append("- WallScore 默认只在主交易区间内排序；区间外 strike 只进入尾部/异常提示，不直接进入支撑阻力和策略卡片。")
    lines.append("- 贴现因子: r=0，D≈1；短期限黄金期权中对 Gamma/GEX 影响较小，但仍在审计字段中显式记录。")
    lines.append("")
    lines.append("| 到期月 | 交易日 | 到期日（见估算说明） | 剩余期限（年） | 远期价格 | 远期价格来源 | 折现因子 |")
    lines.append("| :---: | :---: | :---: | ---: | ---: | :--- | ---: |")
    for expiry in result.expiries:
        T = result.time_to_expiry.get(expiry, 0)
        exp_date = result.expiry_dates.get(expiry, "")
        fw = result.forward_by_expiry.get(expiry, {})
        f_val = fw.get("f_value", "N/A")
        f_src = _report_term(fw.get("f_source"))
        discount = 1.0
        f_display = f"{f_val:.1f}" if isinstance(f_val, (int, float)) else "N/A"
        lines.append(f"| {expiry} | {result.trade_date} | {exp_date} | {T:.4f} | {f_display} | {f_src} | {discount:.4f} |")
    lines.append("")

    # =====================================================================
    # 3. 核心 GEX 结果（per-expiry summary table，对标目标报告）
    # =====================================================================
    lines.append("## 核心 GEX 结果（OI-Signed GEX Proxy）")
    lines.append("")
    lines.append("| 到期月 | F | Proxy Gamma Flip | OI-Signed GEX Proxy | Call GEX Proxy | Put GEX Proxy | 结构 |")
    lines.append("| :---: | ---: | ---: | ---: | ---: | ---: | :--- |")
    for expiry in result.expiries:
        summary = result.gex_summary_by_expiry.get(expiry, {})
        lines.append(
            f"| {expiry} "
            f"| {summary.get('f_value', 'N/A'):.1f}" if isinstance(summary.get("f_value"), (int, float))
            else f"| {expiry} | {summary.get('f_value', 'N/A')}"
        )
        lines[-1] += (
            f" | {summary.get('gamma_zero') or '—'} "
            f"| {_fmt_num(summary.get('net_gex'))} "
            f"| {_fmt_num(summary.get('call_gex'))} "
            f"| {_fmt_num(summary.get('put_gex'))} "
            f"| {_STRUCTURE_LABELS.get(summary.get('structure', ''), '')} |"
        )
    lines.append("")
    if gz is not None:
        lines.append(f"Selected Expiry Window Proxy Gamma Flip: **{gz:.1f}**（{_report_term(result.netgex.gamma_zero_method)}）")
        lines.append("")
        compared_expiries = " 与 ".join(result.expiries[:2])
        lines.append(
            f"> Selected Expiry Window Proxy Gamma Flip 是 {compared_expiries} 在同一假设价格网格下的 "
            "OI-Signed GEX Proxy 汇总曲线零点，即 `Σ OI-Signed_GEX_Proxy_expiry(F_grid)=0`，不是两个单月 "
            "Proxy Gamma Flip 的简单平均。"
        )
    lines.append("")

    if near_month and next_month:
        lines.append("## 近月 / 次月对比")
        lines.append("")
        lines.append("| 项目 | 近月 | 次月 |")
        lines.append("| :--- | ---: | ---: |")
        near_summary = result.gex_summary_by_expiry.get(near_month, {})
        next_summary = result.gex_summary_by_expiry.get(next_month, {})
        near_iv = result.iv_skew_by_expiry.get(near_month, {})
        next_iv = result.iv_skew_by_expiry.get(next_month, {})
        lines.append(f"| 到期月 | {near_month} | {next_month} |")
        lines.append(f"| F | {_fmt_maybe_num(near_summary.get('f_value'))} | {_fmt_maybe_num(next_summary.get('f_value'))} |")
        lines.append(f"| Proxy Gamma Flip | {_fmt_maybe_num(near_summary.get('gamma_zero'))} | {_fmt_maybe_num(next_summary.get('gamma_zero'))} |")
        lines.append(f"| OI-Signed GEX Proxy | {_fmt_num(near_summary.get('net_gex'))} | {_fmt_num(next_summary.get('net_gex'))} |")
        lines.append(f"| Call GEX Proxy | {_fmt_num(near_summary.get('call_gex'))} | {_fmt_num(next_summary.get('call_gex'))} |")
        lines.append(f"| Put GEX Proxy | {_fmt_num(near_summary.get('put_gex'))} | {_fmt_num(next_summary.get('put_gex'))} |")
        lines.append(
            f"| 结构 | {_STRUCTURE_LABELS.get(near_summary.get('structure', ''), '')} | {_STRUCTURE_LABELS.get(next_summary.get('structure', ''), '')} |"
        )
        lines.append(f"| ATM IV | {_fmt_pct(near_iv.get('atm_iv'), 2)} | {_fmt_pct(next_iv.get('atm_iv'), 2)} |")
        lines.append(f"| 25D Skew | {_fmt_pct(near_iv.get('skew_25d'), 2)} | {_fmt_pct(next_iv.get('skew_25d'), 2)} |")
        lines.append(f"| 10D Tail Skew | {_fmt_pct(near_iv.get('tail_skew_10d'), 2)} | {_fmt_pct(next_iv.get('tail_skew_10d'), 2)} |")
        lines.append("")
        for label, summary in [(near_month, near_summary), (next_month, next_summary)]:
            f_val = summary.get("f_value")
            gzero = summary.get("gamma_zero")
            if isinstance(f_val, (int, float)) and isinstance(gzero, (int, float)):
                if f_val < gzero:
                    lines.append(f"- {label}: 当前 F≈{f_val:.1f} 低于 Proxy Gamma Flip≈{gzero:.1f}，当前价格区间更偏 Put-GEX Proxy / 保护结构；价格修复到代理零轴上方后才逐步转向 Call-GEX Proxy 主导。")
                else:
                    lines.append(f"- {label}: 当前 F≈{f_val:.1f} 高于 Proxy Gamma Flip≈{gzero:.1f}，当前价格区间更偏 Call-GEX Proxy 主导。")
        lines.append("")

    # =====================================================================
    # 3b. Strict public-OI proxy semantics
    # =====================================================================
    lines.append("## OI-Signed GEX Proxy / Selected Expiry Window Proxy Gamma Flip")
    lines.append("")
    if result.used_real_gex:
        lines.append("> ✅ 使用 settlement-implied Black-76 Gamma 计算 OI-Signed GEX Proxy（不是 vendor IV，也不是已知 dealer GEX）")
    else:
        lines.append("> ⚠️ 使用 Gamma Proxy（|Δ| × (1 - |Δ|)），因为无法可靠计算 IV")
    lines.append("> 模型按看涨和看跌期权分别赋予符号。公开持仓量只列合约数量，做市商持仓方向未知。")
    lines.append("> 说明：每个 expiry 的 OI-Signed GEX Proxy / Greeks 使用该 expiry 自身的 F/T 计算；Proxy Gamma Flip 为跨 expiry 的汇总代理曲线零点。")
    lines.append("")

    for expiry, gex_top in result.gex_top_by_expiry.items():
        lines.append(f"### {expiry} — GEX Top Strikes")
        lines.append("")
        lines.append("| Strike | Call GEX Proxy | Put GEX Proxy | OI-Signed GEX Proxy | Total GEX Proxy |")
        lines.append("| ---: | ---: | ---: | ---: | ---: |")
        for row in gex_top[:10]:
            lines.append(
                f"| {row['strike']} "
                f"| {_fmt_num(row['call_gex'])} "
                f"| {_fmt_num(row['put_gex'])} "
                f"| {_fmt_num(row['net_gex'])} "
                f"| {_fmt_num(row['total_gex'])} |"
            )
        lines.append("")

    if gz is not None:
        lines.append(f"**Selected Expiry Window Proxy Gamma Flip ≈ {gz:.1f}**（方法: {_report_term(result.netgex.gamma_zero_method)}）")
        if repair_text:
            lines.append(f"> Proxy Gamma Flip（{gz:.0f}）附近只代表进入 Call-GEX 更占优的结构区，仍需 {repair_text} 接受确认，不能单独视为趋势启动。")
        else:
            lines.append(f"> Proxy Gamma Flip（{gz:.0f}）附近只代表进入 Call-GEX 更占优的结构区，仍需上方主墙接受确认，不能单独视为趋势启动。")
        if p0 is not None:
            if gz > p0:
                lines.append(f"> 日终参考价 {p0:.0f} 位于 Proxy Gamma Flip 下方 → 日终结构处于 Put-GEX Proxy/保护影响区；盘中另看 盘中参考价。")
            else:
                lines.append(f"> 日终参考价 {p0:.0f} 位于 Proxy Gamma Flip 上方 → 日终结构处于 Call-GEX Proxy 主导区；盘中另看 盘中参考价。")
    elif result.netgex.gamma_zero_method == "unavailable":
        lines.append("**Selected Expiry Window Proxy Gamma Flip: 暂缺**（所选到期月 GEX 数据不完整）")
    else:
        lines.append("**Selected Expiry Window Proxy Gamma Flip: 无法确定**（OI-Signed GEX Proxy 未发生正负切换）")
    lines.append("")

    # =====================================================================
    # 3c. 重点墙位（per-expiry，对标目标报告）
    # =====================================================================
    for expiry in result.expiries:
        # Collect GEX and OI/ΔOI from strike_metrics for this expiry
        sm_for_expiry = [sm for sm in result.strike_metrics if sm.expiry == expiry]
        strike_info: dict[int, dict] = {}
        for sm in sm_for_expiry:
            strike_info[sm.strike] = {
                "call_oi": sm.call_oi,
                "put_oi": sm.put_oi,
                "call_oi_change": sm.call_oi_change,
                "put_oi_change": sm.put_oi_change,
                "call_volume": sm.call_volume,
                "put_volume": sm.put_volume,
                "pnt_volumes": sm.pnt_volumes(),
                "block_volumes": sm.block_volumes(),
            }

        gex_top = result.gex_top_by_expiry.get(expiry, [])
        if not gex_top:
            continue

        lines.append(f"### {expiry} 重点墙位")
        lines.append("")
        lines.append("| Strike | Total GEX Proxy | Call GEX Proxy | Put GEX Proxy | OI-Signed GEX Proxy | OI | ΔOI | 结论 |")
        lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |")
        for row in gex_top[:8]:
            strike = row["strike"]
            info = strike_info.get(strike, {})
            call_oi = info.get("call_oi", 0)
            put_oi = info.get("put_oi", 0)
            total_oi = call_oi + put_oi
            doi = (info.get("call_oi_change", 0) or 0) + (info.get("put_oi_change", 0) or 0)
            pnt_volumes = info.get("pnt_volumes", [])
            block_volumes = info.get("block_volumes", [])

            # Generate conclusion sentence
            conclusions: list[str] = []
            if row["net_gex"] > 0:
                conclusions.append("Call 主导")
            else:
                conclusions.append("Put 主导")
            if doi > 0:
                conclusions.append("新增")
            elif doi < 0:
                conclusions.append("减仓")
            if (observed_volume(pnt_volumes) or 0) > 0 or (observed_volume(block_volumes) or 0) > 0:
                conclusions.append(_format_pnt_activity(pnt_volumes, block_volumes, legacy=legacy_pnt))
            if total_oi >= 5000:
                conclusions.append("大仓")

            lines.append(
                f"| {strike} "
                f"| {_fmt_num(row['total_gex'])} "
                f"| {_fmt_num(row['call_gex'])} "
                f"| {_fmt_num(row['put_gex'])} "
                f"| {_fmt_num(row['net_gex'])} "
                f"| {total_oi} "
                f"| {doi:+,} "
                f"| {', '.join(conclusions) if conclusions else '观测'} |"
            )
        lines.append("")

        # Support / resistance per expiry
        if p0 is not None:
            supports = []
            resistances = []
            for row in gex_top:
                s = row["strike"]
                if s < p0:
                    supports.append(row)
                elif s > p0:
                    resistances.append(row)

            lines.append(f"**{expiry} 支撑：**")
            lines.append("")
            if supports:
                for s in sorted(supports, key=lambda x: x["total_gex"], reverse=True)[:3]:
                    lines.append(f"- **{s['strike']}**：Total GEX Proxy {_fmt_num(s['total_gex'])}，下方核心支撑")
            else:
                lines.append("- 无明显支撑候选")
            lines.append("")

            lines.append(f"**{expiry} 阻力：**")
            lines.append("")
            if resistances:
                for r in sorted(resistances, key=lambda x: x["total_gex"], reverse=True)[:3]:
                    lines.append(f"- **{r['strike']}**：Total GEX Proxy {_fmt_num(r['total_gex'])}，上方核心阻力")
            else:
                lines.append("- 无明显阻力候选")
        lines.append("")

    # =====================================================================
    # 3d. 绝对持仓 / 近期流量（独立于 WallScore）
    # =====================================================================
    all_position_levels = _aggregate_position_levels(result)
    nearby_position_levels = [
        level for level in all_position_levels
        if level["distance_pct"] is not None and abs(float(level["distance_pct"])) <= 6.0
    ]
    position_levels = nearby_position_levels or all_position_levels
    lines.append("## CME 大额持仓与近期流量")
    lines.append("")
    if nearby_position_levels:
        lines.append("> 本表按 CME 日终参考价 约 ±6% 主战区筛选后，再按合并绝对 OI 排序；不等同于 WallScore。远端库存仅作参考，墙位与方向判断仍需同时参考 OI-Signed GEX Proxy、ΔOI 与 PNT/Block。")
    else:
        lines.append("> 未提供 CME 日终参考价 或主战区无有效点位，本表回退为全链绝对 OI 排序；不等同于 WallScore。墙位与方向判断仍需同时参考 OI-Signed GEX Proxy、ΔOI 与 PNT/Block。")
    lines.append("")
    lines.append("| Strike | Call OI | Put OI | Total OI | ΔOI | Volume | PNT/Block | Total GEX Proxy | OI-Signed GEX Proxy | 结构解读 |")
    lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |")
    for level in position_levels[:10]:
        net_gex = float(level["net_gex"])
        interpretation = _wall_role_from_bias(net_gex, int(level["strike"]), gz)
        pnt_activity = _format_pnt_activity(level["pnt_volumes"], level["block_volumes"], legacy=legacy_pnt)
        lines.append(
            f"| {level['strike']} | {int(level['call_oi']):,} | {int(level['put_oi']):,} "
            f"| {int(level['total_oi']):,} | {int(level['oi_change']):+,} | {int(level['volume']):,} "
            f"| {pnt_activity} | {_fmt_num(float(level['total_gex']))} "
            f"| {_fmt_num(net_gex)} | {interpretation} |"
        )
    lines.append("")
    remote_levels = [level for level in all_position_levels if level not in position_levels]
    if nearby_position_levels and remote_levels:
        lines.append("- 全链远端大仓参考：" + "、".join(f"{level['strike']}（OI {int(level['total_oi']):,}）" for level in remote_levels[:5]) + "。")
        lines.append("")
    lines.append("> CME 公告的 PNT 成交量包含 Block。Block 数值用于展示已观测子集。")
    lines.append("")
    if legacy_pnt:
        lines.append("> 历史版本使用原有墙位和评分。成交只展示留存的正值观测。")
        lines.append("")
    if any(count is None for level in all_position_levels for count in level["block_volumes"]):
        lines.append("- 部分或全部档位的 Block 数据未核验。")
        lines.append("")
    active_pnt = [
        level for level in all_position_levels
        if (observed_volume(level["pnt_volumes"]) or 0) > 0 or (observed_volume(level["block_volumes"]) or 0) > 0
    ]
    if active_pnt:
        lines.append("### PNT 和 Block 成交观察")
        lines.append("")
        if not legacy_pnt:
            active_pnt.sort(key=lambda item: complete_volume(item["pnt_volumes"]) or 0, reverse=True)
        for level in active_pnt[:8]:
            flow_label = "新增候选" if int(level["oi_change"]) > 0 else "换手/迁仓候选"
            pnt_activity = _format_pnt_activity(level["pnt_volumes"], level["block_volumes"], legacy=legacy_pnt)
            lines.append(
                f"- **{level['strike']}**：{pnt_activity}，"
                f"ΔOI {int(level['oi_change']):+,}，归类为{flow_label}；不将大宗成交单独解读为方向性新增。"
            )
        lines.append("")

    # =====================================================================
    # 4. Delta / Vega / Theta Exposure
    # =====================================================================
    lines.append("## Delta / Vega / Theta Exposure")
    lines.append("")
    lines.append("> Net DEX 为 delta-dollar 方向敞口；Vega/Theta 仅汇总各到期 Top strike 列表，用于定位局部波动率敏感度和时间衰减压力，不能当作全链总量。by-leg 仅用于定位具体 Call/Put 合约腿。")
    lines.append("")
    lines.append("| 指标 | " + " | ".join(result.expiries) + " | 合并 |")
    lines.append("| :--- | " + " | ".join(["---:" for _ in result.expiries]) + " | ---: |")
    net_dex_by_expiry = {expiry: result.exposure_summary_by_expiry.get(expiry, {}).get("net_dex", 0.0) for expiry in result.expiries}
    total_vex_by_expiry: dict[str, float] = {}
    total_theta_by_expiry: dict[str, float] = {}
    top_vex_strike_by_expiry: dict[str, object] = {}
    top_theta_strike_by_expiry: dict[str, object] = {}
    for expiry in result.expiries:
        exp_sum = result.exposure_summary_by_expiry.get(expiry, {})
        total_vex_by_expiry[expiry] = sum(abs(item.get("vex", 0.0)) for item in exp_sum.get("vex_top_by_strike", []))
        total_theta_by_expiry[expiry] = sum(item.get("theta_exposure", 0.0) for item in exp_sum.get("theta_top_by_strike", []))
        top_vex_strike_by_expiry[expiry] = (exp_sum.get("vex_top_by_strike") or [{}])[0].get("strike", "—")
        top_theta_strike_by_expiry[expiry] = (exp_sum.get("theta_top_by_strike") or [{}])[0].get("strike", "—")
    lines.append("| Net Delta Exposure | " + " | ".join(_fmt_num(net_dex_by_expiry[e]) for e in result.expiries) + f" | {_fmt_num(sum(net_dex_by_expiry.values()))} |")
    lines.append("| Top-strike Vega 摘要* | " + " | ".join(_fmt_num(total_vex_by_expiry[e]) for e in result.expiries) + f" | {_fmt_num(sum(total_vex_by_expiry.values()))} |")
    lines.append("| Top-strike Theta/day 摘要* | " + " | ".join(_fmt_num(total_theta_by_expiry[e]) for e in result.expiries) + f" | {_fmt_num(sum(total_theta_by_expiry.values()))} |")
    lines.append("| Vega Top Strike | " + " | ".join(str(top_vex_strike_by_expiry[e]) for e in result.expiries) + " | — |")
    lines.append("| Theta Top Strike | " + " | ".join(str(top_theta_strike_by_expiry[e]) for e in result.expiries) + " | — |")
    lines.append("")
    lines.append(r"\* Vega/Theta 为主交易区每到期 Top strike 列表的局部聚合摘要；完整链总量不可由截断列表恢复。")
    lines.append("")
    for expiry, exp_sum in result.exposure_summary_by_expiry.items():
        lines.append(f"### {expiry}")
        lines.append("")
        net_dex = exp_sum["net_dex"]
        lines.append(f"- **Net Delta Exposure (DEX):** {_fmt_num(net_dex)}")
        if net_dex > 0:
            lines.append("  > 正 DEX — Call 侧 delta 敞口更大，价格上涨时 delta 收益更高")
        elif net_dex < 0:
            lines.append("  > 负 DEX — Put 侧 delta 敞口更大，价格下跌时 delta 收益更高")
        else:
            lines.append("  > DEX 中性")

        if exp_sum.get("vex_top_by_strike"):
            lines.append("- **Vega Top by strike (1vol，主策略默认口径):**")
            for item in exp_sum["vex_top_by_strike"][:5]:
                lines.append(f"  - {item['strike']}: {_fmt_num(item['vex'])}")
        if exp_sum.get("theta_top_by_strike"):
            lines.append("- **Theta Top by strike (daily，主策略默认口径):**")
            for item in exp_sum["theta_top_by_strike"][:5]:
                lines.append(f"  - {item['strike']}: {_fmt_num(item['theta_exposure'])}")
        if exp_sum.get("vex_top_by_leg"):
            lines.append("- **Vega Top by leg（合约腿口径，仅供风险定位）:**")
            for item in exp_sum["vex_top_by_leg"][:3]:
                lines.append(f"  - {item['strike']} {item['option_type']}: {_fmt_num(item['vex'])}")
        if exp_sum.get("theta_top_by_leg"):
            lines.append("- **Theta Top by leg（合约腿口径，仅供风险定位）:**")
            for item in exp_sum["theta_top_by_leg"][:3]:
                lines.append(f"  - {item['strike']} {item['option_type']}: {_fmt_num(item['theta_exposure'])}")
        lines.append("")

    # =====================================================================
    # 5. 主交易区订单墙 / WallScore
    # =====================================================================
    lines.append("## 主交易区订单墙 / WallScore")
    lines.append("")

    lines.append(f"> 主交易区 WallScore 仅统计 {result.analysis_strike_min}–{result.analysis_strike_max}。区间外远端 strike 不进入本表。")
    participation_term = "旧版成交分项" if legacy_pnt else "PNT（含 Block）"
    lines.append(f"> WallScore = 0.30×GEX + 0.20×OI + 0.15×|ΔOI| + 0.15×Volume + 0.10×{participation_term} + 0.10×Distance，分项在同到期月内做 min-max 标准化。")
    lines.append("")
    if not result.scored_walls:
        lines.append("> 当前数据未识别到显著订单墙。")
    else:
        lines.append("| 排名 | Strike | 主导侧 | OI-Signed GEX Proxy bias | 墙类型 | OI | OI变化 | 成交量 | WallScore | GEX-Proxy/OI/ΔOI/Vol/PNT/Dist |")
        lines.append("| ---: | ---: | :---: | ---: | :---: | ---: | ---: | ---: | ---: | :--- |")
        for sw in result.scored_walls[:15]:
            w = sw.wall
            dominant = _dominant_side(w.net_gex, w.gex)
            lines.append(
                f"| {sw.rank} "
                f"| {w.strike} "
                f"| {dominant} "
                f"| {_fmt_num(w.net_gex)} "
                f"| {_wall_type_zh(w.wall_type.value if hasattr(w.wall_type, 'value') else str(w.wall_type))} "
                f"| {w.oi:,} "
                f"| {w.oi_change:+,} "
                f"| {w.volume:,} "
                f"| {sw.wall_score:.1f} "
                f"| {sw.gex_score:.2f}/{sw.oi_score:.2f}/{sw.doi_score:.2f}/{sw.volume_score:.2f}/{_fmt_maybe_num(sw.block_pnt_score, 2)}/{sw.distance_score:.2f} |"
            )
    lines.append("")

    # =====================================================================
    # 5b. 区间外异常 / 尾部风险提示
    # =====================================================================
    out_of_range_scored = [
        sw for sw in result.full_chain_scored_walls
        if not (result.analysis_strike_min <= sw.wall.strike <= result.analysis_strike_max)
    ]
    if out_of_range_scored:
        lines.append("## 区间外异常 / 尾部风险提示")
        lines.append("")
        lines.append("> 以下 strike 来自全链扫描，不进入主交易区 WallScore、支撑阻力或策略卡片；仅用于观察远端库存、彩票仓、尾部保护或异常成交。")
        lines.append("")
        lines.append("| 排名 | Strike | 到期月 | 类型 | OI | OI变化 | 成交量 | WallScore |")
        lines.append("| ---: | ---: | :---: | :---: | ---: | ---: | ---: | ---: |")
        for sw in out_of_range_scored[:10]:
            w = sw.wall
            wt = _wall_type_zh(w.wall_type.value if hasattr(w.wall_type, 'value') else str(w.wall_type))
            lines.append(
                f"| {sw.rank} | {w.strike} | {w.expiry} | {wt} | {w.oi:,} | {w.oi_change:+,} | {w.volume:,} | {sw.wall_score:.2f} |"
            )
        lines.append("")

    # =====================================================================
    # 6. Roll / 换月迁移
    # =====================================================================
    lines.append("## Roll / 换月迁移信号")
    lines.append("")
    if not result.roll_signals:
        lines.append("> 未检测到显著换月迁移信号。")
    else:
        for signal in result.roll_signals:
            roll_val = signal.roll_type.value if hasattr(signal.roll_type, "value") else str(signal.roll_type)
            label = _ROLL_TYPE_LABELS.get(roll_val, roll_val)
            lines.append(f"- **{label}**（{signal.near_expiry} → {signal.far_expiry}，移仓评分 {signal.confidence:.2f}）")
            for ev in signal.evidence:
                lines.append(f"  - {ev}")
    lines.append("")

    # =====================================================================
    # 7. I1-I4 机构意图
    # =====================================================================
    lines.append("## I1-I4 机构意图分类")
    lines.append("")
    lines.append(f"### {intent.expiry} 首选解释 · {label_zh}（模型评分 {primary.score:.2f}）" if intent.has_metrics
                 else "本期没有可用的资金行为评分。")
    lines.append("")
    lines.append("评分衡量结构与假设的匹配程度，未经概率校准。公开持仓无法确认交易方和买卖方向。")
    lines.append("")
    lines.append("| 口径 | 范围 | 作用 | 不应混用为 |")
    lines.append("| :--- | :--- | :--- | :--- |")
    lines.append("| 库存与持仓结构 | 所选到期月的全部行权价 | 观察持仓结构、远端保护与库存墙 | 当前主战区支撑阻力 |")
    lines.append(f"| 主交易区结构 | {result.analysis_strike_min}–{result.analysis_strike_max} | 判断当前交易主战区、WallScore、支撑阻力、策略卡片 | 全链机构总意图 |")
    lines.append("")
    lines.append("> 所选到期月中 Call OI 较大，不等于主交易区一定偏多；主交易区若 Put-GEX/防守墙增强，仍可呈现“总库存偏 Call、主战区偏防守”的组合。")
    scores = intent.all_scores if intent.has_metrics else {}
    score_values = sorted(scores.values(), reverse=True)
    if len(score_values) >= 2:
        lines.append(f"> 最高分与次高分相差 {score_values[0] - score_values[1]:.2f}。单期评分不能确认资金已从一种结构转向另一种。")
    for ev in primary.evidence if intent.has_metrics else ():
        observation = ev
        for key, label in (("call_change", "看涨持仓变化"), ("put_change", "看跌持仓变化"),
                           ("call_oi", "看涨持仓量"), ("put_oi", "看跌持仓量")):
            observation = observation.replace(key, label)
        lines.append(f"- {observation}")
    lines.append("")

    # Per-expiry intent commentary
    for expiry in result.expiries:
        summary = result.gex_summary_by_expiry.get(expiry, {})
        structure = summary.get("structure", "")
        gex_top = result.gex_top_by_expiry.get(expiry, [])
        # brief per-expiry intent
        if structure == "net_call_dominated":
            intent_note = f"{expiry} 偏 Call-GEX 主导，上方弹性较强"
        elif structure == "net_put_dominated":
            intent_note = f"{expiry} 偏 Put-GEX 主导，下方保护明显"
        elif structure == "balanced":
            intent_note = f"{expiry} 结构均衡"
        else:
            intent_note = f"{expiry} GEX 暂缺"
        lines.append(f"- {intent_note}")
    lines.append("")

    # All scores
    if scores:
        lines.extend(["#### 各意图得分", "", "| 意图 | 得分 |", "| :--- | ---: |"])
    for score_key, score_val in sorted(scores.items(), key=lambda x: x[1], reverse=True):
        lbl, _ = INTENT_LABELS.get(score_key, (score_key, ""))
        lines.append(f"| {lbl} | {score_val:.4f} |")
    lines.append("")

    if intent.secondary_intent is not None:
        sec = intent.secondary_intent
        sec_val = sec.intent_type.value if hasattr(sec.intent_type, "value") else str(sec.intent_type)
        sec_label, sec_desc = INTENT_LABELS.get(sec_val, (sec_val, ""))
        lines.append(f"### 次意图: {sec_label}（得分 {sec.score:.2f}）")
        if sec_desc:
            lines.append(f"> {sec_desc}")
        lines.append("")

    # =====================================================================
    # 8. 支撑 / 阻力
    # =====================================================================
    lines.append("## 支撑 / 阻力候选")
    lines.append("")
    # Always output structural support/resistance from main-range walls.
    structural_supports: list[tuple] = []
    structural_resistances: list[tuple] = []
    for sw in result.scored_walls:
        w = sw.wall
        if w.net_gex < 0 or w.side == "PUT" or "support" in str(w.wall_type):
            structural_supports.append((w, sw))
        if w.net_gex > 0 or w.side == "CALL" or "resistance" in str(w.wall_type):
            structural_resistances.append((w, sw))
    structural_supports.sort(key=lambda x: (abs(x[0].gex), x[1].wall_score), reverse=True)
    structural_resistances.sort(key=lambda x: (abs(x[0].gex), x[1].wall_score), reverse=True)
    lines.append("### 结构支撑（不依赖 P0）")
    lines.append("")
    lines.append("| Strike | 主导侧 | 类型 | OI-Signed GEX Proxy | WallScore | 结构含义 |")
    lines.append("| ---: | :---: | :---: | ---: | ---: | :--- |")
    for w, sw in structural_supports[:5]:
        wt = _wall_type_zh(w.wall_type.value if hasattr(w.wall_type, 'value') else str(w.wall_type))
        dominant = _dominant_side(w.net_gex, w.gex)
        lines.append(f"| {w.strike} | {dominant} | {wt} | {_fmt_num(w.net_gex)} | {sw.wall_score:.2f} | {_wall_role_from_bias(w.net_gex, w.strike, gz)} |")
    lines.append("")
    lines.append("### 结构阻力（不依赖 P0）")
    lines.append("")
    lines.append("| Strike | 主导侧 | 类型 | OI-Signed GEX Proxy | WallScore | 结构含义 |")
    lines.append("| ---: | :---: | :---: | ---: | ---: | :--- |")
    for w, sw in structural_resistances[:5]:
        wt = _wall_type_zh(w.wall_type.value if hasattr(w.wall_type, 'value') else str(w.wall_type))
        dominant = _dominant_side(w.net_gex, w.gex)
        lines.append(f"| {w.strike} | {dominant} | {wt} | {_fmt_num(w.net_gex)} | {sw.wall_score:.2f} | {_wall_role_from_bias(w.net_gex, w.strike, gz)} |")
    lines.append("")
    if report_p0 is None:
        lines.append("> 未提供 日终参考价：以上为纯结构支撑/阻力；若有同日结算价/平价 F，会额外输出按日报锚排序的支撑/阻力。")
    else:
        lines.append(f"> 以下按日终参考价 {report_p0:.1f}（日终结构锚）排序，不代表当前实盘价格。")
        p0_or_f = report_p0

        # Use scored_walls to find support/resistance, including BOTH/pin/active near p0
        supports: list[tuple] = []
        resistances: list[tuple] = []
        for sw in result.scored_walls:
            w = sw.wall
            dist_pct = (w.strike - p0_or_f) / p0_or_f * 100
            if w.strike < p0_or_f:
                supports.append((w, sw, dist_pct))
            elif w.strike > p0_or_f:
                resistances.append((w, sw, dist_pct))

        supports.sort(key=lambda x: x[2], reverse=True)  # closest below
        resistances.sort(key=lambda x: x[2])  # closest above

        if supports:
            lines.append("### 支撑位（日终参考价 下方）")
            lines.append("")
            lines.append("| Strike | 类型 | WallScore | 距日终参考价 |")
            lines.append("| ---: | :---: | ---: | ---: |")
            for w, sw, dist in supports[:5]:
                wt = _wall_type_zh(w.wall_type.value if hasattr(w.wall_type, 'value') else str(w.wall_type))
                lines.append(f"| {w.strike} | {wt} | {sw.wall_score:.1f} | {dist:+.1f}% |")
            lines.append("")

        if resistances:
            lines.append("### 阻力位（日终参考价 上方）")
            lines.append("")
            lines.append("| Strike | 类型 | WallScore | 距日终参考价 |")
            lines.append("| ---: | :---: | ---: | ---: |")
            for w, sw, dist in resistances[:5]:
                wt = _wall_type_zh(w.wall_type.value if hasattr(w.wall_type, 'value') else str(w.wall_type))
                lines.append(f"| {w.strike} | {wt} | {sw.wall_score:.1f} | {dist:+.1f}% |")
            lines.append("")

        if not supports and not resistances:
            lines.append("> 当前无明确支撑/阻力候选。")
            lines.append("")

    # =====================================================================
    # 9. IV Smile / Skew
    # =====================================================================
    lines.append("## IV Smile / Skew")
    lines.append("")
    lines.append("> Skew = Put IV − Call IV。正值表示 Put 端更贵（下行保护溢价），负值表示 Call 端更贵（上行溢价）。")
    lines.append("> IV 由结算价反推。偏斜度按最接近目标的模型 Delta 取样；仅纳入结算价非负且 IV 在 1% 至 300% 之间的记录。")
    lines.append("")
    lines.append("| 到期月 | ATM IV | 25D Skew | 10D Tail Skew | 解读 |")
    lines.append("| :---: | ---: | ---: | ---: | :--- |")
    for expiry in result.expiries:
        iv_skew = result.iv_skew_by_expiry.get(expiry, {})
        atm = iv_skew.get("atm_iv")
        skew_25d = iv_skew.get("skew_25d")
        tail = iv_skew.get("tail_skew_10d")
        interp = iv_skew.get("interpretation", "")
        lines.append(
            f"| {expiry} "
            f"| {_fmt_pct(atm, 2)} "
            f"| {_fmt_pct(skew_25d, 2)} "
            f"| {_fmt_pct(tail, 2)} "
            f"| {interp} |"
        )
    lines.append("")

    # =====================================================================
    # 9b. 三路径推演
    # =====================================================================
    lines.append("## 三路径推演")
    lines.append("")
    lines.append("> 以日终结构锚生成，不分配主观概率；盘中是否激活，仍需使用当前策略的 4H/1H 方向过滤与 15m 主确认（5m 仅作辅助观察）。")
    lines.append("")
    scenario_anchor = live_p0 or report_p0 or result.forward_price or gz
    scenario_supports, scenario_resistances = _scenario_levels(result, anchor=scenario_anchor)
    lower_trigger = scenario_supports[0] if scenario_supports else None
    lower_targets = scenario_supports[1:]
    gamma_trigger = gz if gz is not None and (scenario_anchor is None or gz > scenario_anchor) else None
    upper_trigger = gamma_trigger or (scenario_resistances[0] if scenario_resistances else None)
    upper_targets = _directional_targets(
        scenario_resistances,
        anchor=upper_trigger if upper_trigger is not None else (scenario_anchor or 0.0),
        direction="up",
    )

    lines.append("### 主路径：修复震荡")
    lines.append("")
    if lower_trigger is not None and upper_trigger is not None:
        lines.append(f"- **触发/保持：** {lower_trigger:g} 未有效失守，价格围绕结构锚 {scenario_anchor:g} 反复。")
        lines.append(f"- **目标：** 先测试 {upper_trigger:g}，其后观察是否形成持续接受。")
        lines.append(f"- **失效：** 有效跌破 {lower_trigger:g} 且回抽不能收回。")
    else:
        lines.append("- 当前缺少完整上下边界，不激活区间修复路径。")
    lines.append("")

    lines.append("### 转强路径：确认 Proxy Gamma Flip")
    lines.append("")
    if upper_trigger is not None:
        lines.append(f"- **触发：** 重新站上 {upper_trigger:g}，回踩不破并由 15m 确认。")
        target_text = " → ".join(f"{target:g}" for target in upper_targets) or "上方 Call-GEX Proxy 集中区"
        lines.append(f"- **目标：** {target_text}。")
        invalidation = lower_trigger if lower_trigger is not None else scenario_anchor
        lines.append(f"- **失效：** 跌回 {invalidation:g} 下方且无法快速收回。")
    else:
        lines.append("- Proxy Gamma Flip 与上方确认区不可用，不激活转强路径。")
    lines.append("")

    lines.append("### 转弱路径：核心地板失守")
    lines.append("")
    if lower_trigger is not None:
        lines.append(f"- **触发：** 有效跌破 {lower_trigger:g}，回抽失败并伴随 Put 保护重新增强。")
        target_text = " → ".join(f"{target:g}" for target in lower_targets) or "下一 Put-GEX 防守带"
        lines.append(f"- **目标：** {target_text}。")
        lines.append(f"- **失效：** 重新收回 {lower_trigger:g} 并站稳。")
    else:
        lines.append("- 下方核心地板不可用，不生成转弱目标。")
    lines.append("")

    # =====================================================================
    # 10. 实盘策略卡片
    # =====================================================================
    lines.append("## 实盘策略卡片")
    lines.append("")
    lines.append("> ⚠️ 以下仅为基于期权结构的情景推演，不构成交易建议，不涉及自动下单。")
    lines.append("")

    if live_p0 is not None:
        p0 = live_p0
        lines.append(f"> 盘中参考价={live_p0:.1f}（来源：{_report_term(result.live_p0_source)}）。以下策略卡片只用于盘中情景重排，不改变前文日终期权结构。")
        lines.append("")
        # Find nearest support and resistance
        support_by_strike: dict[int, dict] = {}
        resistance_by_strike: dict[int, dict] = {}
        for sw in result.scored_walls:
            w = sw.wall
            candidate = {"strike": w.strike, "score": sw.wall_score, "gex": w.gex}
            if w.strike < p0:
                if w.strike not in support_by_strike or sw.wall_score > support_by_strike[w.strike]["score"]:
                    support_by_strike[w.strike] = candidate
            elif w.strike > p0:
                if w.strike not in resistance_by_strike or sw.wall_score > resistance_by_strike[w.strike]["score"]:
                    resistance_by_strike[w.strike] = candidate
        support_candidates = list(support_by_strike.values())
        resistance_candidates = list(resistance_by_strike.values())
        support_candidates.sort(key=lambda x: (p0 - x["strike"]))  # nearest below
        resistance_candidates.sort(key=lambda x: (x["strike"] - p0))  # nearest above

        s1 = support_candidates[0]["strike"] if support_candidates else None
        s2 = support_candidates[1]["strike"] if len(support_candidates) > 1 else None
        r1 = resistance_candidates[0]["strike"] if resistance_candidates else None
        r2 = resistance_candidates[1]["strike"] if len(resistance_candidates) > 1 else None
        r3 = resistance_candidates[2]["strike"] if len(resistance_candidates) > 2 else None

        if s1 is not None and r1 is not None:
            no_trade_zone = f"{s1}–{r1}"
            no_trade_label = (
                f"**{no_trade_zone} 严格中段不适合追单，边界触发位不属于不交易区。**"
            )
        else:
            p0_low = int(p0 * 0.995)
            p0_high = int(p0 * 1.005)
            no_trade_zone = f"{p0_low}–{p0_high}"
            no_trade_label = f"**{no_trade_zone} 现价附近观察带不适合追单。**"

        # --- 主剧本 ---
        lines.append("### 主剧本")
        lines.append("")
        if s1:
            lines.append(f"回踩 {s1} 不破 → 看 {r1 or '上方阻力'} → {r2 or '进一步上行'}")
            lines.append("")
            lines.append("**条件：**")
            lines.append(f"- 价格回踩 {s1} 附近不破，或刺破后快速收回；")
            lines.append("- 15M 出现 failed breakout / second entry 确认；")
            if gz and p0 < gz:
                lines.append(
                    f"- 价格先重新站上 Proxy Gamma Flip（{gz:.0f}）；未收复前主剧本不激活。"
                )
            lines.append("")
            lines.append("**目标：**")
            upside_targets = _directional_targets(
                [r1, r2, r3],
                anchor=p0,
                direction="up",
            )
            for index, target in enumerate(upside_targets, start=1):
                lines.append(f"- {_target_label(index)}：{target:g}")
            if r1 and len(upside_targets) > 1:
                lines.append(f"- 升级条件：{r1:g} 被重新站上并回踩不破后，才启用后续目标。")
            lines.append("")
            lines.append("**失效：**")
            if s1:
                lines.append(f"- 跌破 {s1} 后无法收回；")
            if s2:
                lines.append(f"- {s2} 支撑失守；")
            if gz and p0 >= gz:
                lines.append(f"- 价格跌回 Proxy Gamma Flip（{gz:.0f}）下方。")
            lines.append("- 注：站上分水岭只代表进入 Call-GEX 更占优的结构区，仍需上方墙位接受确认，不能单独视为趋势启动。")
        else:
            lines.append("当前无明显支撑候选，无法构建主剧本。")
        lines.append("")

        # --- 备剧本 ---
        lines.append("### 备剧本")
        lines.append("")
        if r1 and p0 < r1:
            lines.append(f"{r1} 失败突破 → 回落看 {s1 or '下方支撑'}")
            lines.append("")
            lines.append("**条件：**")
            lines.append(f"- 价格冲 {r1} 后无法站稳；")
            lines.append("- 15M 出现 wedge reversal 或 failed breakout；")
            lines.append("- 期权结构上高 Gamma 压制未被消化。")
            lines.append("")
            lines.append("**目标：**")
            downside_targets = _directional_targets(
                [int(p0 * 0.98), s1, s2],
                anchor=p0,
                direction="down",
            )
            for index, target in enumerate(downside_targets, start=1):
                lines.append(f"- {_target_label(index)}：{target:g}")
        elif not r1:
            lines.append("当前无明显阻力候选，无法构建备剧本。")
        else:
            lines.append(f"价格已在 {r1} 之上，备剧本不适用。")
        lines.append("")

        # --- 不交易区 ---
        lines.append("### 不交易区")
        lines.append("")
        lines.append(no_trade_label)
        lines.append("")
        if s1 and r1:
            lines.append(
                f"原因：{s1}–{r1} 支撑与阻力之间缺少边缘优势，容易出现来回扫损、假突破和墙位磁吸。"
            )
        lines.append("更好的执行位置：")
        if s1:
            lines.append(f"- 下方靠近 {s1} 等失败确认；")
        if r1:
            lines.append(f"- 上方 {r1} 突破后回踩确认；")
        if r1:
            lines.append(f"- 或 {r1} 失败突破后的反向确认。")
    else:
        lines.append("> 未提供 盘中参考价：不生成现价驱动的实盘策略卡片。")

    lines.append("")

    # =====================================================================
    # 11. 主/副剧本（existing backward-compat heading）
    # =====================================================================
    lines.append("## 主/副剧本（结构情景）")
    lines.append("")
    lines.append("> ⚠️ 以下仅为基于期权结构的情景推演，不构成交易建议，不涉及自动下单。")
    lines.append("")

    lines.append("### 主剧本")
    lines.append("")
    lines.append(f"- 机构意图: {label_zh}")
    if report_p0 is not None and gz is not None:
        if gz > report_p0:
            lines.append(f"- 日终参考价 在 Proxy Gamma Flip ({gz:.0f}) 下方，日终结构偏 Put-GEX Proxy/保护区；盘中需另看 盘中参考价")
        else:
            lines.append(f"- 日终参考价 在 Proxy Gamma Flip ({gz:.0f}) 上方，日终结构偏 Call-GEX Proxy 主导；盘中需另看 盘中参考价")

    if result.scored_walls:
        top_wall = result.scored_walls[0]
        w = top_wall.wall
        wt = _wall_type_zh(w.wall_type.value if hasattr(w.wall_type, 'value') else str(w.wall_type))
        side_zh = {"CALL": "看涨", "PUT": "看跌", "BOTH": "双侧"}.get(w.side, "方向未记录")
        lines.append(f"- 最强墙: {w.strike} {side_zh} {wt}（WallScore {top_wall.wall_score:.1f}）")
    lines.append("")

    lines.append("### 副剧本")
    lines.append("")
    if intent.secondary_intent is not None:
        sec = intent.secondary_intent
        sec_val = sec.intent_type.value if hasattr(sec.intent_type, "value") else str(sec.intent_type)
        sec_label, sec_desc = INTENT_LABELS.get(sec_val, (sec_val, ""))
        lines.append(f"- 次意图: {sec_label}（{sec_desc}）")
    else:
        lines.append("- 无明显次意图信号")
    lines.append("")

    # =====================================================================
    # 12. 数据质量与局限性
    # =====================================================================
    lines.append("## 数据质量与局限性")
    lines.append("")
    dq = result.data_quality

    lines.append("### 数据质量分类统计")
    lines.append("")
    lines.append("| 类别 | 计数 |")
    lines.append("| :--- | ---: |")
    if dq.rows_missing_settlement > 0:
        lines.append(f"| 缺失 settlement | {dq.rows_missing_settlement} |")
    if dq.rows_missing_delta > 0:
        lines.append(f"| 缺失 delta | {dq.rows_missing_delta} |")
    if dq.zero_oi_count > 0:
        lines.append(f"| OI 为 0 | {dq.zero_oi_count} |")
    if dq.low_oi_count > 0:
        lines.append(f"| 低 OI (< 10) | {dq.low_oi_count} |")
    if dq.proxy_strike_count > 0:
        lines.append(f"| Gamma Proxy strike 数 | {dq.proxy_strike_count} |")
        lines.append(f"| Delta 形状加权 OI | {proxy_total} |")
    if dq.prelim_data_count > 0:
        lines.append(f"| PRELIM 标记行数 | {dq.prelim_data_count} |")
    if dq.rows_filtered_by_strike > 0:
        lines.append(f"| 价外过滤行数 | {dq.rows_filtered_by_strike} |")
    if dq.duplicates_merged > 0:
        lines.append(f"| 去重合并行数 | {dq.duplicates_merged} |")
    if not any([dq.rows_missing_settlement, dq.rows_missing_delta, dq.zero_oi_count,
                dq.low_oi_count, dq.proxy_strike_count, dq.prelim_data_count,
                dq.rows_filtered_by_strike, dq.duplicates_merged]):
        lines.append("| 无分类异常 | 0 |")
    lines.append("")

    if any("expiry_date_estimated" in w for w in dq.warnings):
        lines.append("### 到期日估算提示")
        lines.append("")
        lines.append("- 到期日按交割月份推算，置信度中等。")
        expiry_text = " / ".join(result.expiries) or "相关月份"
        lines.append(
            "- 近月 T 对 Gamma 较敏感；若 CME 官方到期日与估算差 1 个交易日，"
            f"{expiry_text} OI-Signed GEX Proxy 与 Proxy Gamma Flip 可能小幅变化。"
        )
        lines.append("")
    if dq.warnings:
        lines.append("### 详细警告")
        lines.append("")
        for w in dq.warnings:
            message = w.replace("rows_missing_delta:", "缺少公告 Delta：").replace("rows_missing_settlement:", "缺少结算价：")
            if message != "expiry_date_estimated_from_delivery_month":
                lines.append(f"- {message}")
    else:
        lines.append("- 无异常警告。")
    if result.reconciliation:
        reconciliation = result.reconciliation
        lines.append("")
        lines.append("### PRELIM → FINAL 对账")
        lines.append("")
        lines.append(
            f"- 状态: `{_report_term(reconciliation.get('status'))}`；当前选择: `{reconciliation.get('current_selection', 'UNAVAILABLE')}`；"
            f"公告日期：{reconciliation.get('report_date', result.trade_date)}。"
        )
        delta = reconciliation.get("delta") if isinstance(reconciliation.get("delta"), dict) else {}
        if delta.get("comparison_available"):
            lines.append(f"- FINAL 对照：新增 {delta['added_in_final']} 行，移除 {delta['removed_from_final']} 行，"
                         f"字段变化 {delta['changed']} 行，未变化 {delta['unchanged']} 行。")
        else:
            lines.append("- 尚无可比较的初步与最终公告，行级修订数量未知。")
    lines.append("")
    lines.append("---")
    lines.append(f"*报告生成时间: {result.generated_at} | 模型: Black-76 | 产品: {result.product}*")
    lines.append("")

    return "\n".join(lines)
