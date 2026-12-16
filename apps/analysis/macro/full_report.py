from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Any

from apps.analysis.agents import AgentOutput
from apps.analysis.macro.conclusion import MacroConclusion
from apps.analysis.macro.summary import _format_change, _format_value
from apps.features.macro.snapshot import MACRO_INDICATOR_SPECS, MacroSnapshot, compare_horizons

_SOURCE_NAMES = {"fred": "圣路易斯联储 FRED", "treasury_rates": "美国财政部利率数据",
                 "treasury_fiscaldata": "美国财政部财政数据", "ism_official": "美国供应管理协会", "cnbc": "CNBC"}


def render_macro_full_report_markdown(
    snapshot: MacroSnapshot,
    conclusion: MacroConclusion,
    macro_output: AgentOutput | Mapping[str, Any] | None = None,
    *,
    evidence: dict | None = None,
    etf: dict | None = None,
    cot: dict | None = None,
) -> str:
    if not snapshot.indicators:
        return _render_unavailable_report(snapshot)

    evidence = evidence or {}
    etf = etf or {}
    positions = (cot or {}).get("futures_only") or {}
    cme = evidence.get("cme") or {}
    closes = evidence.get("dollar_closes") or {}
    quote = snapshot.indicators.get("DXY")
    # A historical daily series must not displace a newer point observation in the scenario baseline.
    if closes:
        observed = closes["close"]["date"]
        age = (date.fromisoformat(snapshot.as_of) - date.fromisoformat(observed)).days
        if not 0 <= age <= 4 or (quote and quote.date > observed):
            closes = {}
    real = snapshot.indicators.get("REAL10Y") or snapshot.indicators.get("REAL_10Y")
    rate = "10Y 实际利率缺少合格观测"
    if real:
        method = "TIPS 实测" if real.symbol == "REAL10Y" else "同日名义利率减盈亏平衡通胀率估算"
        rate = f"10Y 实际利率 {real.value:.2f}%（{real.date}，{method}），周变化 {_format_change(real, real.weekly_change)}"

    markdown = _macro_llm_markdown(macro_output)
    core = _llm_one_line(markdown) or rate + "。"
    if not markdown and real and real.weekly_change is not None and real.monthly_change is not None:
        if real.weekly_change < 0 < real.monthly_change:
            core += "持金成本本周下降，但仍高于一个月前。"
        elif real.monthly_change < 0 < real.weekly_change:
            core += "持金成本本周回升，但仍低于一个月前。"
    if (not markdown and real and real.weekly_change is not None and closes.get("week")
            and closes["close"]["date"] == real.date and closes["week"]["date"] == real.weekly_anchor_date):
        dollar_change = closes["close"]["value"] - closes["week"]["value"]
        if real.weekly_change < 0 and dollar_change < 0:
            core += " 同期美元收盘也下行，实际利率与美元两条渠道的周度压力均有缓解。"
        elif real.weekly_change > 0 and dollar_change > 0:
            core += " 同期美元收盘也上行，两条渠道共同抬高黄金的持有成本。"
        else:
            core += f" 同期美元指数变化 {dollar_change:+.2f} 点。"
    if not markdown:
        conflict_note = _cross_domain_conflict_note(snapshot, real, closes, etf, positions)
        if conflict_note:
            core += f" 不过，{conflict_note}。"
    lines = [
        f"# XAUUSD 宏观 / 流动性更新（{snapshot.as_of}）", "",
        "## 核心结论", "", core,
        "", f"银行体系流动性{conclusion.quantity_layer}。{_quantity_sentence(snapshot)}",
        "", "## 流动性与利率统一数据表", "",
        "| 指标 | 观测日 | 数值 | 1周变化 | 1月变化 | 数据来源 | 距报告日 | 边际读数 |",
        "|---|---|---:|---:|---:|---|---:|---|",
    ]
    lines.extend(_indicator_rows(snapshot, closes))
    dollar_rows, dollar = _dollar_evidence(snapshot, closes)
    lines.extend(dollar_rows)
    flow, positioning, comparison = _flow_evidence(etf, positions)
    structure = "本期暂无可用的期权结构数据"
    if cme.get("total_checks"):
        flip = cme.get("gamma_flip")
        phase = {"PRELIMINARY": "初版", "PRELIM": "初版", "FINAL": "终版"}.get(cme["status"], cme["status"])
        structure = (f"CME {cme['observed_on']} {cme['product']}（{phase}），{' / '.join(cme['expiries'])}。"
                     + (f"所选月份的 Gamma 敞口在约 {flip:,.2f} 处变号" if flip is not None else "尚未找到 Gamma 敞口变号的位置"))
    lines.extend([
        "", "## 实际利率与美元传导", "", rate + "。", dollar,
        _holding_cost(real),
        _short_curve_pressure(snapshot) + "。不把转正、走阔或收窄机械等同于宽松。",
        "", "## 黄金六因子与交叉印证", "",
        "| 因子 | 观测 | 研究含义 |", "|---|---|---|",
        f"| 实际收益率 | {rate} | 观察黄金机会成本及其边际变化 |",
        f"| 通胀预期 | 10Y 盈亏平衡通胀率 {_indicator_value(snapshot, 'BREAKEVEN_10Y')} | 与名义利率共同解释实际利率，避免重复计权 |",
        f"| 利率曲线 / 2Y-3M利差 | {_indicator_value(snapshot, 'YIELD_SPREAD_2Y_3M')} | {_short_curve_driver(snapshot)} |",
        f"| ETF / COT 资金 | {flow}；{positioning} | GLD 为单只基金，COT 为周度披露，两者有不同的覆盖范围与时滞 |",
        f"| CME 期权结构 | {structure} | GC 期货坐标；公开 OI 的符号假设无法识别做市商净头寸 |",
        "| 央行与实物需求 | 本期缺少同期官方披露 | 留待黄金储备与实物需求数据更新后复核 |",
    ])
    lines.extend(_cme_levels(cme))
    if comparison:
        lines.append(comparison)
    real_base = f"10Y 实际利率 {real.value:.2f}%（{real.date}）" if real else "10Y 实际利率基线缺失"
    if closes.get("close"):
        dxy_base = f"DXY 收盘 {closes['close']['value']:.2f}（{closes['close']['date']}）"
    elif snapshot.indicators.get("DXY"):
        dxy_item = snapshot.indicators["DXY"]
        dxy_base = f"DXY {dxy_item.value:.2f}（{dxy_item.date}）"
    else:
        dxy_base = "DXY 基线缺失"
    spread_item = snapshot.indicators.get("YIELD_SPREAD_2Y_3M")
    spread_base = f"；2Y-3M {spread_item.value:+.2f}%" if spread_item else ""
    baseline_tag = f"当期比较基线：{real_base}，{dxy_base}{spread_base}。"
    if not real or not (closes or quote):
        baseline_tag += "缺项补齐后再作同窗比较。"
    lines.extend(["", "## 情景推演与改判边界", "",
        baseline_tag, "",
        "| 情景 | 接下来观察什么 | 什么会改变判断 |", "|---|---|---|",
        "| 持金成本下降 | 实际利率和美元同步回落，GLD 持金企稳 | 金价仍创出新低，优先核对基金赎回和信用压力 |",
        "| 宏观压力加重 | 实际利率与美元同步上行，资金流出 | 黄金回落后守住前低，重新评估避险与配置需求 |",
        "| 利率与美元背离 | 分别对齐黄金、美元和实际利率的起止时点 | 若金价只跟随一项变化，下一窗口先检验该项影响 |",
        "", "## 风险与数据局限", "",
        "周、月变化按观测日回溯 7、30 个日历日比较。利率变化以基点计，美元指数变化以点计。"
        "周度持仓只描述统计期内的变化。"])
    if cme.get("total_checks"):
        lines.append("期权集中位置及 Gamma 变号区域限于所列到期月。缺少同期基差时，现货价位单独观察。")
    if snapshot.indicators.get("REAL_10Y"):
        lines.append("同日派生序列核对：" + _real_rate_fact_sentence(snapshot))
    if evidence.get("cutoff"):
        cutoff = datetime.fromisoformat(evidence["cutoff"])
        if cutoff.utcoffset() is not None:
            lines.append(f"研究截至北京时间 {cutoff.astimezone(ZoneInfo('Asia/Shanghai')):%Y-%m-%d %H:%M:%S}。")
        else:
            lines.append(f"资料截止时间 {evidence['cutoff']}（原记录未标时区）。")
    if markdown:
        body = _strip_redundant_llm_sections(_strip_leading_heading(markdown))
        if body:
            lines.extend(["", "## 研究员解读（模型生成）", "", body])
    return "\n".join(lines) + "\n"


def _holding_cost(real):
    if not real or real.weekly_change is None:
        return "下一次比较以相同观察日的名义收益率、实际收益率和通胀补偿为准。"
    if real.weekly_change == 0:
        return "实际收益率与一周前持平，名义利率的波动没有改变这段时间的实际持金成本。"
    if real.weekly_change < 0:
        return "实际收益率下降，持有黄金相对美债少放弃了一部分收益。若美元同时走强，非美元买家的购金成本仍可能上升。"
    return "实际收益率升高，持有无息黄金要放弃更多债券收益。若黄金仍抗跌，应核对避险或配置需求是否增强。"


def _indicator_rows(snapshot, closes):
    lines = []
    for spec in MACRO_INDICATOR_SPECS:
        if spec.symbol == "T10YIE":  # Same series as BREAKEVEN_10Y below.
            continue
        item = snapshot.indicators.get(spec.symbol)
        if item is None:
            if spec.symbol == "REAL_10Y" and snapshot.indicators.get("REAL10Y"):
                # The legacy estimate has its own component gate; the observed TIPS series is displayed.
                continue
            lines.append(f"| {spec.label} | — | 缺少合格观测 | — | — | — | — | — |")
            continue
        providers = dict.fromkeys(
            snapshot.source_refs.get(symbol, {}).get("source") for symbol in spec.source_symbols)
        sources = " / ".join(_SOURCE_NAMES.get(provider, provider) for provider in providers if provider) or "来源未记录"
        age_text = _format_observation_age(snapshot.as_of, item.date)
        label = "DXY（采集时点）" if item.symbol == "DXY" and closes else spec.label
        note = _safe_indicator_direction_note(item)
        weekly = _format_change(item, item.weekly_change) if item.weekly_change is not None else "—"
        monthly = _format_change(item, item.monthly_change) if item.monthly_change is not None else "—"
        # A monthly release does not have a one-week change, even if the previous release is available.
        if item.symbol in {"CPI", "PPI", "PPI_ALL_COMMODITIES", "PCE", "JOLTS"} or item.symbol.startswith("ISM_"):
            weekly = "月度发布"
        lines.append(f"| {label} | {item.date} | {_format_value(item)} | "
                     f"{weekly} | {monthly} | "
                     f"{sources} | {age_text} | {note} |")
    return lines


def _safe_indicator_direction_note(item) -> str:
    if item.weekly_change is None and item.monthly_change is None:
        return "比较基期不足"
    note = item.direction_note or ""
    if "方向混杂" in note or "仍需后续数据确认" in note or "趋势暂不明确" in note or "暂无可用方向解读" in note:
        return compare_horizons(item.weekly_change, item.monthly_change)
    if item.symbol in {"DXY", "BROAD_DOLLAR"} or "美元" not in note:
        return note
    changes = [v for v in (item.weekly_change, item.monthly_change) if v is not None]
    pos = any(v > 0 for v in changes)
    neg = any(v < 0 for v in changes)
    if item.symbol == "VIX":
        if neg and not pos:
            return "波动率回落，市场恐慌情绪边际缓和"
        if pos and not neg:
            return "波动率抬升，避险与去杠杆风险需关注"
        return compare_horizons(item.weekly_change, item.monthly_change)
    if item.symbol in {"CPI", "PPI", "PPI_ALL_COMMODITIES", "PCE"}:
        if pos and not neg:
            return "价格指数上行，通胀黏性制约政策宽松空间"
        if neg and not pos:
            return "价格指数回落，通胀压力边际缓解"
        return "价格指数变化有限，待结合核心分项观察"
    return "指数变动见读数，需结合所属宏观维度解读"


def _format_observation_age(as_of: str, obs_date: str) -> str:
    """Format day offset safely without negative age strings for future-dated inputs."""
    age = (date.fromisoformat(as_of) - date.fromisoformat(obs_date)).days
    if age < 0:
        return f"晚于报告日 {abs(age)} 天（待核截止）"
    return f"{age} 天"


def _cross_domain_conflict_note(snapshot, real, closes, etf, positions) -> str:
    """Summarize concrete cross-domain divergences for the deterministic executive conclusion."""
    conflicts: list[str] = []
    real_chg = real.weekly_change if real else None
    dollar_chg = None
    quote = snapshot.indicators.get("DXY")
    if real and closes.get("week") and closes.get("close"):
        if closes["close"]["date"] == real.date and closes["week"]["date"] == real.weekly_anchor_date:
            dollar_chg = closes["close"]["value"] - closes["week"]["value"]
    elif real and quote and quote.weekly_change is not None and quote.date <= snapshot.as_of:
        if quote.date == real.date and quote.weekly_anchor_date == real.weekly_anchor_date:
            dollar_chg = quote.weekly_change
        elif real_chg and real_chg * quote.weekly_change < 0:
            divergence = "实际利率周度上行但美元偏弱" if real_chg > 0 else "实际利率周度回落但美元偏强"
            conflicts.append(f"{divergence}。两项周变化分别截至 {real.date} 和 {quote.date}，仅描述各自的观察期")
    if real_chg is not None and dollar_chg is not None and real_chg != 0 and dollar_chg != 0:
        if real_chg < 0 < dollar_chg:
            conflicts.append("实际利率周度回落但美元偏强，两项变化对黄金的影响方向相反")
        elif real_chg > 0 > dollar_chg:
            conflicts.append("实际利率周度上行但美元偏弱，压制与支撑并存")
    etf_delta = etf.get("gold_holdings_tonnes_weekly_delta") if etf.get("status") in {"available", "partial"} else None
    if real_chg and etf_delta and etf.get("gold_holdings_tonnes_reported_on") == real.date:
        if real_chg < 0 and etf_delta < 0:
            conflicts.append(f"实际利率回落的同时 GLD 持金周变动 {etf_delta:+.2f} 吨，资金承接尚未同步确认")
        elif real_chg > 0 and etf_delta > 0:
            conflicts.append(f"实际利率上行的同时 GLD 持金周增 {etf_delta:+.2f} 吨，存在买盘承接反证")
    cot_delta = ((positions.get("managed_money") or {}).get("delta") or {}).get("net") if positions.get("readiness") == "ready" else None
    if real_chg and cot_delta and positions.get("report_date") == real.date:
        if real_chg < 0 and cot_delta < 0:
            conflicts.append(f"实际利率回落，管理基金净持仓却减少了 {abs(cot_delta):,.0f} 手")
        elif real_chg > 0 and cot_delta > 0:
            conflicts.append(f"管理基金净持仓一周增加 {cot_delta:,.0f} 张，与实际利率上行的压力相反")
    return "；".join(conflicts)


def _dollar_evidence(snapshot, closes):
    lines = []
    dollar = ""
    if closes:
        last = closes["close"]
        changes = []
        comparisons = []
        for key, label in (("week", "1周"), ("month", "1月")):
            anchor = closes.get(key)
            change = f"{last['value'] - anchor['value']:+.2f}" if anchor else "缺少收盘"
            changes.append(change)
            if anchor:
                comparisons.append(f"{label} {change} 点（基期 {anchor['date']}，{anchor['value']:.2f}）")
        age_text = _format_observation_age(snapshot.as_of, last["date"])
        lines.append(f"| DXY（日线收盘） | {last['date']} | {last['value']:.2f} | "
                     f"{changes[0]} | {changes[1]} | Yahoo Finance · DX-Y.NYB | {age_text} | 完整日线 |")
        dollar = f"DXY 最近完整收盘 {last['value']:.2f}（{last['date']}）" + ("，" + "；".join(comparisons) if comparisons else "") + "。"
    else:
        dollar = _dollar_sentence(snapshot)

    return lines, dollar


def _flow_evidence(etf, positions):
    holding = etf.get("gold_holdings_tonnes")
    flow = "GLD 缺少持金量观测"
    if holding is not None and etf.get("status") in {"available", "partial"}:
        flow = (f"SPDR Gold Shares {etf.get('gold_holdings_tonnes_reported_on')} 持金 {holding:,.2f} 吨，"
                f"周变化 {_fmt_signed(etf.get('gold_holdings_tonnes_weekly_delta'), suffix=' 吨')}")
    managed = positions.get("managed_money") or {}
    net = (managed.get("latest") or {}).get("net")
    positioning = "CFTC 仅期货持仓缺少可用报告"
    if positions.get("readiness") == "blocked":
        net = None
    if net is not None:
        positioning = (f"CFTC {positions['report_date']} 管理基金净持仓 {net:,.0f} 张（仅期货），"
                       f"较上期 {_fmt_signed((managed.get('delta') or {}).get('net'), digits=0, suffix=' 张')}。披露状态：{'历史参考' if positions.get('freshness_status') == 'stale' else '最近可用周报'}")
    comparison = None
    if etf.get("gold_holdings_tonnes_weekly_delta") is not None and net is not None:
        cot_delta = (managed.get("delta") or {}).get("net")
        if (cot_delta is not None and holding is not None and etf.get("status") in {"available", "partial"}
                and positions.get("readiness") == "ready"):
            gld_delta = etf["gold_holdings_tonnes_weekly_delta"]
            gld_day = etf.get("gold_holdings_tonnes_reported_on")
            if gld_day and positions["report_date"] != gld_day:
                comparison = (f"\nGLD 持金量截至 {gld_day}，CFTC 仓位截至 {positions['report_date']}。"
                              "两次统计覆盖的日期不同，先看下次披露能否显示同向变化。")
            elif gld_delta < 0 and cot_delta < 0:
                comparison = "\nGLD 周持金量和管理基金净多敞口均下降。两组观测共同指向各自统计窗口内的持仓需求减弱。"
            elif gld_delta > 0 and cot_delta > 0:
                comparison = "\nGLD 周持金量和管理基金净多敞口均增加，两组持仓证据同向。"
            else:
                comparison = "\nGLD 持金量与管理基金净持仓的变化不同步，两类资金对金价的影响要分开看。"
    return flow, positioning, comparison


def _cme_levels(cme):
    if not cme.get("total_checks"):
        return []
    lines = []
    roles = {"primary_support": "主要支撑墙", "secondary_support": "次级支撑墙",
             "primary_resistance": "主要阻力墙", "secondary_resistance": "次级阻力墙",
             "tail_protection": "尾部保护", "gamma_flip": "Gamma Flip 区间",
             "magnet_pin": "持仓集中区", "volatility_hub": "波动枢纽"}
    if cme["levels"]:
        lines.extend(["", "| GC 结构角色 | 到期窗口 | 期货价格（美元/盎司） |", "|---|---|---:|"])
        for level in cme["levels"]:
            if level["role"] not in roles:
                continue
            band = level.get("band") or {}
            price = level.get("strike")
            text = f"{price:g}" if price is not None else "缺少有效水平"
            if band.get("lower") is not None and band.get("upper") is not None:
                text = f"{band['lower']:,.2f}–{band['upper']:,.2f}"
            expiry = "合并窗口" if level["expiry_scope"] == "aggregate" else level["expiry_scope"]
            lines.append(f"| {roles[level['role']]} | {expiry} | {text} |")
    else:
        lines.append("\n本期没有可核验的配套墙位决策表。")
    lines.append(f"\n结构来源：CME Daily Bulletin，结构 ID `{cme['result_id']}`。新公告、到期换月或结算修订后须重估。")
    return lines


def _macro_llm_markdown(macro_output: AgentOutput | Mapping[str, Any] | None) -> str:
    if macro_output is None:
        return ""
    if isinstance(macro_output, Mapping):
        status = macro_output.get("status")
        text = str(macro_output.get("llm_raw_output") or macro_output.get("summary") or "")
    else:
        status = macro_output.status
        text = str(macro_output.llm_raw_output or macro_output.summary or "")
    if str(getattr(status, "value", status)).lower() in {"failed", "unavailable"}:
        return ""
    if re.search(r"待\s*LLM\s*判断|供\s*LLM\s*综合判断|由\s*LLM\s*(?:自行|判断)|LLM\s*必须", text, re.I):
        return ""
    return text.strip()


def _strip_leading_heading(markdown: str) -> str:
    lines = markdown.splitlines()
    if lines and lines[0].lstrip().startswith("#"):
        return "\n".join(lines[1:]).lstrip()
    return markdown


def _strip_redundant_llm_sections(markdown: str) -> str:
    lines = markdown.splitlines()
    kept: list[str] = []
    skipped_level = 0
    for line in lines:
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if heading and re.search(
            r"一句话结论|流动性与利率统一数据表|固定指标表|新增指标说明|数据源|数据来源|Data Sources|Source Refs",
            heading.group(2),
            re.IGNORECASE,
        ):
            skipped_level = len(heading.group(1))
            continue
        if skipped_level and heading and len(heading.group(1)) <= skipped_level:
            skipped_level = 0
        if not skipped_level:
            kept.append(line)
    return "\n".join(kept).strip()


def _llm_one_line(markdown: str) -> str:
    for line in _strip_leading_heading(markdown).splitlines():
        candidate = line.strip()
        if not candidate or candidate.startswith("#") or candidate.startswith(("- ", "* ", "|")):
            continue
        return re.sub(r"^\*\*一句话结论[:：]?\*\*\s*", "", candidate).strip()
    return ""


def _render_unavailable_report(snapshot: MacroSnapshot) -> str:
    missing_count = len(set(snapshot.unavailable_symbols))
    return "\n".join(
        [
            f"# XAUUSD 宏观 / 流动性更新（{snapshot.as_of}）",
            "",
            "## 本次报告不可用",
            "",
            "本次宏观采集没有获得任何有效指标，因此不生成方向、阶段或交易含义判断。",
            "",
            f"- 缺失指标数：{missing_count}",
            "- 建议：在数据接入或调度中心检查采集失败原因并重试。",
            "",
        ]
    )


def _fmt_signed(value: float | None, *, digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "暂无"
    return f"{value:+.{digits}f}{suffix}"


def _quantity_sentence(snapshot):
    tga, reserves, rrp = snapshot.indicators.get("TGA"), snapshot.indicators.get("RESERVES"), snapshot.indicators.get("ON_RRP_USAGE")
    if tga and reserves and rrp:
        return (
            f"RRP 当前 {rrp.value:.3f}B，"
            f"TGA 周变化 {_fmt_signed(tga.weekly_change, digits=3, suffix='B')}（{_tga_change_label(tga.weekly_change)}），"
            f"准备金周变化 {_fmt_signed(reserves.weekly_change, digits=3, suffix='B')}（{_reserves_change_label(reserves.weekly_change)}）。"
        )
    return "、".join(name for name, item in (("TGA", tga), ("银行准备金", reserves), ("隔夜逆回购", rrp))
                    if not item) + "缺少当期观测，资金数量变化只能部分解释。"


def _tga_change_label(change):
    if change is None:
        return "方向待确认"
    if change < 0:
        return "财政抽水缓和"
    if change > 0:
        return "财政抽水增加"
    return "基本持平"


def _reserves_change_label(change):
    if change is None:
        return "方向待确认"
    if change > 0:
        return "银行体系缓冲变厚"
    if change < 0:
        return "银行体系缓冲变薄"
    return "基本持平"


def _real_rate_fact_sentence(snapshot):
    us10y = snapshot.indicators.get("US10Y")
    breakeven = snapshot.indicators.get("BREAKEVEN_10Y")
    real = snapshot.indicators.get("REAL_10Y")
    if real is None:
        return "缺少同日派生利率记录。"

    components = {item.source_symbol: item for item in real.components}
    component_us10y = components.get("DGS10")
    component_breakeven = components.get("T10YIE")
    if (
        real.derivation_version == "real10y_components.v1"
        and set(components) == {"DGS10", "T10YIE"}
        and component_us10y is not None
        and component_breakeven is not None
        and component_us10y.date == component_breakeven.date == real.date
        and abs(component_us10y.value - component_breakeven.value - real.value) <= 1e-6
    ):
        sentence = (
            f"同日口径（{real.date}）：US10Y {component_us10y.value:.2f}% - "
            f"T10YIE {component_breakeven.value:.2f}% = 10Y 实际利率 {real.value:.2f}%（同日估算）。"
        )
        if breakeven and (
            breakeven.date != component_breakeven.date
            or abs(breakeven.value - component_breakeven.value) > 1e-6
        ):
            sentence += (
                f" T10YIE 最新观测为 {breakeven.value:.2f}%（{breakeven.date}），"
                "不参与上述同日计算。"
            )
        return sentence

    if (
        us10y
        and breakeven
        and us10y.date == breakeven.date == real.date
        and abs(us10y.value - breakeven.value - real.value) <= 1e-6
    ):
        return (
            f"同日口径（{real.date}）：US10Y {us10y.value:.2f}% - "
            f"T10YIE {breakeven.value:.2f}% = 10Y 实际利率 {real.value:.2f}%（同日估算）。"
        )

    latest_inputs = ""
    if us10y and breakeven:
        latest_inputs = (
            f" US10Y 最新观测为 {us10y.value:.2f}%（{us10y.date}），"
            f"T10YIE 最新观测为 {breakeven.value:.2f}%（{breakeven.date}）；"
            "两者日期或派生口径未通过校验，不可直接相减。"
        )
    return f"已归档的派生利率为 {real.value:.2f}%（{real.date}）。{latest_inputs}"


def _dollar_sentence(snapshot):
    dxy = snapshot.indicators.get("DXY")
    if dxy:
        return f"DXY 在 {dxy.date} 录得 {dxy.value:.3f} 点，{compare_horizons(dxy.weekly_change, dxy.monthly_change)}。"
    return "缺少可比的美元指数，利率对黄金的影响还要结合下一次美元报价检验。"


def _indicator_value(snapshot, symbol):
    indicator = snapshot.indicators.get(symbol)
    if indicator is None:
        return "明确缺失"
    return _format_value(indicator)


def _short_curve_pressure(snapshot):
    spread = snapshot.indicators.get("YIELD_SPREAD_2Y_3M")
    if spread is None:
        return "无法判断"
    curve_state = "正斜率" if spread.value > 0 else "倒挂" if spread.value < 0 else "持平"
    if spread.weekly_change is None:
        curve_change = "缺少周度基期"
    elif spread.weekly_change == 0:
        curve_change = "周度基本不变"
    elif spread.value >= 0:
        curve_change = "周度走阔" if spread.weekly_change > 0 else "周度收窄"
    else:
        curve_change = "倒挂收窄" if spread.weekly_change > 0 else "倒挂加深"
    return f"当前 {_format_value(spread)}（{curve_state}、{curve_change}）；{_short_curve_driver(snapshot)}"


def _short_curve_driver(snapshot):
    us02y = snapshot.indicators.get("US02Y")
    us03m = snapshot.indicators.get("US03M")
    if us02y is None or us03m is None:
        return "2Y 或 3M 缺失，无法拆分变化来源"
    two_change = us02y.weekly_change
    three_change = us03m.weekly_change
    if two_change is None or three_change is None:
        return "2Y 或 3M 周变化缺失，无法拆分变化来源"
    if two_change > 0 and three_change < 0:
        return "2Y 上行而 3M 下行，鹰派预期与近期政策价格转松并存，曲线变化不能单向解读"
    if two_change < 0 and three_change > 0:
        return "2Y 下行而 3M 上行，未来紧缩溢价缓和但当前短端更紧，信号分裂"
    if two_change >= 0 and three_change >= 0:
        if two_change > three_change:
            return "2Y 与 3M 同升且 2Y 升幅更大，未来利率溢价偏鹰"
        if three_change > two_change:
            return "2Y 与 3M 同升且 3M 升幅更大，当前短端价格收紧更明显"
        if two_change > 0:
            return "2Y 与 3M 同幅上行，曲线未变但短端价格整体收紧"
        return "2Y 与 3M 均持平，曲线本身未提供新增方向确认"
    if two_change <= 0 and three_change <= 0:
        if abs(three_change) > abs(two_change):
            return "2Y 与 3M 同降且 3M 降幅更大，近期政策价格转松信号较强"
        if abs(two_change) > abs(three_change):
            if three_change == 0:
                return "2Y 下行而 3M 未降，仅代表未来紧缩溢价缓和，当前短端尚未宽松"
            return "2Y 与 3M 同降但 2Y 降幅更大，未来紧缩溢价缓和更明显"
        return "2Y 与 3M 同幅下行，短端价格整体转松但曲线未变"
    return "2Y 与 3M 变化接近，曲线本身未提供新增方向确认"
