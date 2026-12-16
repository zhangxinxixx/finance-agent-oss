"""Evidence-bound context for the existing coordinator, not a state authority."""

from typing import Any
from datetime import date

from apps.analysis.agents.research_adjudication import adjudicate_research


def build_research_assessment(snapshot: dict[str, Any]) -> dict[str, Any]:
    research = snapshot.get("daily_research", {})
    rows = {row["symbol"]: row for row in research.get("passport", [])}
    if not rows:
        return {}
    adjudication = adjudicate_research(snapshot)
    factors = {item["factor_id"]: item for item in adjudication["factors"]}
    dominant_ids = adjudication["dominant_factor_ids"]
    counter_ids = adjudication["counter_factor_ids"]
    facts: list[str] = []
    limitations: list[str] = []

    def change(key: str) -> float | None:
        row = rows.get(key, {})
        return row.get("change") if row.get("status") == "fresh" else None

    short, long = change("US02Y"), change("US10Y")
    curve_notes = []
    if research.get("rate_changes_same_window") and short is not None and long is not None:
        if short > long and short > 0:
            curve_notes.append("同一观察窗口内短端利率上行更明显，关注政策路径重定价是否增加黄金压力。")
        elif short < 0 and long < 0:
            curve_notes.append("短端与长端收益率同步回落，关注利率通道对黄金的边际压力是否缓解。")
        else:
            facts.append("短端与长端利率变化未形成单一方向，应分别跟踪政策路径与期限溢价。")
    else:
        limitations.append("2Y 与 10Y 的本期/前期日期未全部对齐，不能声称曲线在同一事件窗口内发生了何种冲击。")
    rate_notes = []
    for key, label in (("US02Y", "2Y"), ("US10Y", "10Y"), ("US30Y", "30Y"), ("REAL10Y", "10Y 实际利率")):
        row = rows.get(key, {})
        if row.get("status") == "fresh" and row.get("value") is not None:
            delta = (
                f"，较 {row.get('previous_date')} 变化 {row['change'] * 100:+.1f}bp"
                if row.get("change") is not None
                else ""
            )
            rate_notes.append(f"{label} 为 {row['value']:.2f}%（{row.get('observation_date')}）{delta}。")
    rate_notes.extend([*facts, *curve_notes])
    if "real_yield" in factors:
        rate_notes.append(factors["real_yield"]["rationale"])
    price_date = rows.get("XAUUSD_DAILY", {}).get("observation_date")
    rate_date = rows.get("US02Y", {}).get("observation_date")
    rates_lag_price = bool(price_date and rate_date and rate_date < price_date)
    if rates_lag_price:
        boundary = (
            f"利率可得观察日停在 {rate_date}，早于现货 {price_date}：上述变化不能用于判断这一天的事件后利率反应。"
        )
        limitations.append(boundary)
        rate_notes.append(boundary)
    limitations.append(
        "日频收益率只能描述日间变化；没有发布前后的同步行情时，不将其直接归因于某条公告，也不据此证明金价反弹原因。"
    )
    liquidity_notes = []
    if "reserve_tga" in factors:
        liquidity_notes.append(factors["reserve_tga"]["rationale"])
    hy = rows.get("HY_OAS", {})
    if hy.get("status") == "fresh" and hy.get("value") is not None:
        facts.append(
            f"最新可得 HY OAS 为 {hy['value']:.2f}%（{hy['observation_date']}）。"
        )
        liquidity_notes.append(facts[-1])
    for key, label in (("SOFR", "SOFR"), ("EFFR", "EFFR"), ("IORB", "IORB"), ("VIX", "VIX")):
        row = rows.get(key, {})
        if row.get("status") == "fresh":
            liquidity_notes.append(
                f"{label}：{row.get('value')} {row.get('unit')}，观察日 {row.get('observation_date')}。"
            )
    oil = [rows.get(key, {}) for key in ("WTI_SPOT", "BRENT_SPOT")]
    energy_notes = [
        f"{row.get('label')} 为 {row.get('value')} 美元/桶（{row.get('observation_date')}），较 {row.get('weekly_anchor_date')} 变化 {row.get('weekly_change')} 美元/桶。"
        for row in oil
        if row.get("status") == "fresh"
    ]
    for key in ("WTI_FUTURES_PROXY", "BRENT_FUTURES_PROXY"):
        row = rows.get(key, {})
        if row.get("status") == "fresh":
            energy_notes.append(
                f"{row.get('label')}：{row.get('value'):.2f} 美元/桶，交易日 {row.get('observation_date')}。它提供较新的连续合约行情，仍不能替代交易所指定月份的结算价。"
            )
    if any(row.get("status") == "fresh" and (row.get("weekly_change") or 0) > 0 for row in oil):
        energy_notes.append(
            "可得原油现货周变化上升，能源成本可能经通胀预期和短端利率压制黄金；增长放缓与避险需求也可能产生相反作用。"
        )
    limitations.append("EIA/FRED 原油是延迟发布的现货价格；不能把它写成最新 Brent/WTI 期货结算。")
    limitations.append(
        "ETF、CFTC、宏观利率与 CME 的观察频率不同；共存的信号可以描述资金结构，但不能推断同一时点的买卖因果。"
    )

    employment_domain = research.get("employment", {})
    employment = employment_domain.get("metrics", {})
    jobs = employment.get("CES0000000001", {})
    wages = employment.get("CES0500000003", {})
    if jobs.get("new_jobs_thousands") is not None:
        facts.append(
            f"{jobs.get('current_month')} 非农新增 {jobs['new_jobs_thousands']:g} 千人；未取得可核验市场预期，不计算超预期幅度。"
        )
        if wages.get("monthly_change_pct") is not None and wages.get("yoy_change_pct") is not None:
            facts.append(
                f"时薪环比 {wages['monthly_change_pct']:.2f}%、同比 {wages['yoy_change_pct']:.2f}%；就业数量与工资压力需分别判断。"
            )
    release = employment_domain.get("release_context", {})
    industry = [
        item
        for item in employment_domain.get("industry_employment", {}).values()
        if item.get("status") == "available"
        and item.get("current_source")
        and item.get("current_month") == jobs.get("current_month")
        and item.get("monthly_change") is not None
    ]
    employment_notes = []
    growth_notes = []
    for symbol in ("GDP_NOW", "ISM_MANUFACTURING", "ISM_SERVICES", "ISM_SERVICES_PRICES"):
        row = rows.get(symbol, {})
        if row.get("status") == "fresh" and row.get("value") is not None:
            statement = f"[FACT] {row.get('label', symbol)}：{row['value']:g} {row.get('unit', '')}，参考期 {row.get('reference_period')}，发布 {row.get('release_date')}。"
            facts.append(statement)
            growth_notes.append(statement)
    if all(
        rows.get(k, {}).get("status") == "fresh"
        for k in ("GDP_NOW", "ISM_MANUFACTURING", "ISM_SERVICES", "ISM_SERVICES_PRICES")
    ):
        if (
            rows["GDP_NOW"]["value"] > 0
            and rows["ISM_MANUFACTURING"]["value"] > 50
            and rows["ISM_SERVICES"]["value"] > 50
        ):
            growth_notes.append(
                "[MODEL] GDPNow 与两项 PMI 共同支持增长仍有韧性；GDPNow 是实时跟踪估计，PMI 是扩散指数，均不能当作最终 GDP 或直接证明 Fed 将加息。"
            )
        if rows["ISM_SERVICES_PRICES"]["value"] > 50:
            growth_notes.append(
                "[MODEL] 服务业价格指数高于 50 表示报告成本上涨的企业更普遍；它不是 CPI 同比，需由后续 PPI/CPI 与实际利率反应确认黄金的通胀传导。"
            )
    positive = sorted(
        (item for item in industry if item["monthly_change"] > 0), key=lambda item: item["monthly_change"], reverse=True
    )
    negative = [item for item in industry if item["monthly_change"] < 0]
    if positive and negative:
        growth = "、".join(f"{item['label']}（+{item['monthly_change']:g}千人）" for item in positive[:2])
        declines = "、".join(f"{item['label']}（{item['monthly_change']:g}千人）" for item in negative)
        employment_notes.append(
            f"已覆盖行业中，{growth}增量居前，而{declines}仍减少。总量需结合这种行业分化解读，不能把新增就业直接等同于各行业全面过热；这五个行业并非完整分解。"
        )
    if release.get("status") in {"available", "partial"} and release.get("source_refs"):
        for revision in release.get("revisions", []):
            facts.append(
                f"{revision.get('observation_month')} 新增就业：前版本 {revision.get('previous_value_thousands')} 千人，最新版本 {revision.get('revised_value_thousands')} 千人，修订 {revision.get('delta_thousands')} 千人。"
            )
    if not release.get("revisions") or not release.get("source_refs"):
        limitations.append("就业修订尚无可核验的发布原文或跨版本证据；同一版本月度水平无法提供修订量。")
    combined = research.get("cot_reports", {}).get("combined", {})
    mm = combined.get("managed_money", {})
    delta = mm.get("delta") or {}
    oi = combined.get("open_interest", {})
    positioning_notes = []
    if (
        combined.get("quality_status") not in {None, "blocked"}
        and combined.get("freshness_status") != "stale"
        and combined.get("alignment_status") != "misaligned"
        and delta.get("net") is not None
    ):
        facts.append(
            f"CFTC 合并口径截至 {combined.get('report_date')}，Managed Money 净仓周变化 {delta['net']:+g} 手，总 OI 变化 {oi.get('delta')} 手。"
        )
        if (delta.get("long") or 0) < 0 and (oi.get("delta") or 0) < 0:
            positioning_notes.append("Managed Money 长仓和总 OI 同降，支持杠杆多头收缩的解释；这不是新增空仓单独主导的充分证据。")
    etf = research.get("official_etf", {})
    share_windows = factors.get("gld_creation_redemption", {}).get("share_change_windows", [])
    daily_shares = share_windows[0]["change_shares"] if share_windows else None
    for window in share_windows:
        (facts if window["change_shares"] is not None else limitations).append(window["summary"])
    if etf.get("status") in {"available", "partial"} and etf.get("date_alignment") != "same_date":
        limitations.append("GLD 份额与持金量缺少同日披露配对，分别保留各自可核验的变化。")
    if (
        etf.get("status") == "available"
        and etf.get("date_alignment") == "same_date"
        and _recent(etf.get("as_of"), snapshot.get("trade_date"), days=4)
        and daily_shares is not None
        and daily_shares > 0
        and (etf.get("gold_holdings_tonnes_delta") or 0) > 0
    ):
        positioning_notes.append(
            "GLD 份额与持金量各自较前次披露增加；两组比较起点分别列示，不能据此确认特定现货价位已被买盘守住。"
        )

    technical = snapshot.get("technical", {}).get("data", {})
    levels = technical.get("key_levels", [])
    low = next((row.get("price") for row in levels if row.get("kind") == "daily_low"), None)
    high = next((row.get("price") for row in levels if row.get("kind") == "daily_high"), None)
    level_note = (
        f"独立现货源最近完整日低点 {low:g}、高点 {high:g}"
        if low is not None and high is not None
        else "有来源和日期的现货结构区间"
    )
    scenarios = [
        {
            "name": "区间消化",
            "trigger": "后续通胀数据未带来一致方向，实际利率和美元缺乏共振",
            "path": f"围绕{level_note}观察承接与反弹；不将期货墙位直接替代现货位。",
            "invalidated_by": "实际利率、美元与现货突破同步确认",
        },
        {
            "name": "压力延续",
            "trigger": "通胀实际值强于有来源的预期，2Y 与实际利率上行，美元走强",
            "path": "检查现货日低点失守及后续完整收盘确认，再核对对应期限 CME 下方结构。",
            "invalidated_by": "通胀降温、实际利率回落或现货快速收回失守区",
        },
        {
            "name": "修复展开",
            "trigger": "通胀降温、2Y 与实际利率回落，美元同步转弱",
            "path": "检查现货日高点收复及均线恢复，再确认 ETF、CFTC 与 CME 的后续增量。",
            "invalidated_by": "反弹无法持续、利率或美元重新走强",
        },
    ]
    if low is None or high is None or rows.get("XAUUSD_DAILY", {}).get("status") != "fresh":
        limitations.append("缺少新鲜且有来源的完整现货日高低点，价格路径暂不可用，仅保留宏观触发条件。")
        for scenario in scenarios:
            scenario["path"] = "价格路径不可用；等待有来源的完整现货日线。"
    summary = adjudication["summary"]
    if rates_lag_price:
        summary += f" 2Y 观察日 {rate_date} 早于现货 {price_date}，无法核对最新一日的短端利率反应。"
    limitations.extend(adjudication["missing_confirmations"])
    preferred = adjudication["preferred_scenario"]
    preferred_support_ids = [*dominant_ids, *adjudication["confirmation_factor_ids"]]
    scenarios.sort(key=lambda item: item["name"] != preferred)
    for index, item in enumerate(scenarios):
        item["priority"] = "优先观察" if index == 0 else "条件备选"
        item["selection_basis"] = "按独立利率/美元证据与现货确认排序；不按模块票数或任意概率分配。"
        supporting_ids = preferred_support_ids if index == 0 else []
        item["supporting_factor_ids"] = supporting_ids
        item["counter_factor_ids"] = counter_ids
        item["source_refs"] = [ref for factor_id in [*supporting_ids, *counter_ids] for ref in factors[factor_id]["source_refs"]]
    fresh_spot = rows.get("XAUUSD_DAILY", {}).get("status") == "fresh"
    price = technical.get("price")
    structure = technical.get("price_structure", {})
    if fresh_spot and price is not None and structure.get("status") == "available":
        supports = sorted({level["price"] for level in structure["levels"] if level["price"] < price}, reverse=True)
        resistances = sorted({level["price"] for level in structure["levels"] if level["price"] > price})
        for item in scenarios:
            path = supports if item["name"] == "压力延续" else resistances if item["name"] == "修复展开" else []
            if path:
                item["path"] = (
                    "已计算的现货前期区间边界依次为 "
                    + " → ".join(f"{value:g}" for value in path)
                    + "；逐级检查完整收盘是否突破，未确认前不视为目标价。"
                )
            elif item["name"] == "区间消化" and supports and resistances:
                item["path"] = (
                    f"当前现货 {price:g}，最近已计算的下方边界 {supports[0]:g}、上方边界 {resistances[0]:g}；区间内先看收盘承接或反弹受阻，突破后再核对利率、美元与资金流。"
                )
    options = snapshot.get("options", {}).get("data", {})
    option_structure = options.get("support_resistance", {})
    for item in scenarios:
        side = "support" if item["name"] == "压力延续" else "resistance" if item["name"] == "修复展开" else None
        option_levels = option_structure.get(side, []) if side else []
        if option_levels:
            item["path"] += (
                f" CME 另在对应期货坐标检查 {_option_level(option_levels[0])} 的结构变化；它与现货观察位分别验证。"
            )
    for item in scenarios:
        if item["name"] in {"压力延续", "修复展开"}:
            direction = "上行" if item["name"] == "压力延续" else "回落"
            anchors = [
                f"{label} 当前 {rows[key]['value']:g}%（{rows[key].get('observation_date')}）"
                for key, label in (("US02Y", "2Y"), ("US03M", "3M"), ("REAL_10Y", "实际利率"))
                if rows.get(key, {}).get("status") == "fresh" and rows[key].get("value") is not None
            ]
            if anchors:
                item["trigger"] += (
                    "；以 "
                    + "、".join(anchors)
                    + f" 为已观察比较基线，后续同口径增量{direction}才追加确认；2Y−3M 必须拆分两腿，不能仅看转正。"
                )
    project_signals = research.get("project_signals", {})
    project_notes = [
        signal["summary"] for signal in project_signals.values() if isinstance(signal, dict) and signal.get("summary")
    ]
    focus_refs = [
        ref
        for item in snapshot.get("news", {})
        .get("data", {})
        .get("daily_market_brief", {})
        .get("report_inputs", {})
        .get("research_focus", [])
        for ref in item.get("source_refs", [])
    ]
    result = {
        "schema_version": "daily_research_assessment.v1",
        "summary": summary,
        "research_stage": preferred,
        "facts": facts,
        "drivers": [factors[factor_id]["rationale"] for factor_id in dominant_ids],
        "counterevidence": [factors[factor_id]["rationale"] for factor_id in counter_ids],
        "domain_notes": {
            "employment": employment_notes,
            "rates": rate_notes,
            "liquidity": liquidity_notes,
            "energy": energy_notes,
            "project": project_notes,
        },
        "limitations": list(dict.fromkeys(limitations)),
        "scenarios": scenarios,
        "scenario_weight_semantics": "unweighted_conditions_not_statistical_probabilities",
        "adjudication": adjudication,
        "source_refs": [*research.get("source_refs", []), *focus_refs],
        "input_snapshot_ids": research.get("input_snapshot_ids", {}),
    }
    workflow = snapshot.get("gold_workflow", {})
    if growth_notes:
        result["domain_notes"]["growth"] = growth_notes
    if positioning_notes:
        result["domain_notes"]["positioning"] = positioning_notes
    if workflow.get("schema_version") == "gold_workflow.v2":
        result["gold_workflow"] = workflow
        result["scenario_weight_semantics"] = workflow["scenario_engine"]["semantics"]
        projected = workflow.get("scenario_display", {}).get("scenarios") or workflow["scenario_engine"]["scenarios"]
        result["scenarios"] = [
            {**item, "path": item["price_path"], "invalidated_by": item["invalidation"]} for item in projected
        ]
        result["source_refs"] = [*result["source_refs"], *workflow.get("source_refs", [])]
        result["input_snapshot_ids"] = workflow["input_snapshot_ids"]
    return result


def _option_level(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("strike") or value.get("price") or "已登记的最近墙位")
    return str(value)


def _recent(observation: str | None, context: str | None, *, days: int) -> bool:
    try:
        return 0 <= (date.fromisoformat(str(context)[:10]) - date.fromisoformat(str(observation)[:10])).days <= days
    except ValueError:
        return False
