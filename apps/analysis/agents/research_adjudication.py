"""Evidence-family adjudication for the existing daily research coordinator.

This is an observation view, never a second Gold state authority. Correlated
rate inputs share one family; option inventory models constrain scenarios and
do not cast a directional vote. All inputs are computed snapshot features.
"""

from __future__ import annotations

from datetime import date
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

from apps.features.news.market_binding import _parse_aware_time
from apps.features.news.source_attribution import original_article_url, verification_profile
from apps.features.research.workflow import same_window, select_real_rate, usable


_DIRECTIONAL = {"bullish", "bearish"}


def adjudicate_research(snapshot: dict[str, Any]) -> dict[str, Any]:
    research = snapshot.get("daily_research", {})
    rows = {row["symbol"]: row for row in research.get("passport", [])}
    if not rows:
        return {}
    timing = {"analysis_cutoff": snapshot.get("snapshot_time"), "trade_date": snapshot.get("trade_date")}

    def row(symbol):
        evidence = rows.get(symbol, {})
        return evidence if usable(evidence, **timing) else {}

    factors: list[dict[str, Any]] = []
    missing: list[str] = []
    snapshot_ids = research.get("input_snapshot_ids", {})
    macro_ids = {key: snapshot_ids[key] for key in ("macro", "macro_feature") if key in snapshot_ids}

    def add(factor_id, family, role, bias, rationale, inputs, *, input_ids=None, window="previous_observation", invalidation=""):
        refs = [ref for item in inputs for ref in item.get("source_refs", [])]
        start_fields = {
            "weekly": ("weekly_anchor_date",),
            "weekly_average": ("weekly_anchor_date",),
            "daily_and_weekly_separate": ("previous_date", "weekly_anchor_date"),
        }.get(window, ("previous_date",))
        factor = {
            "factor_id": factor_id, "family": family, "role": role, "bias": bias,
            "rationale": rationale, "comparison_window": window,
            "observation_dates": sorted({str(item["observation_date"]) for item in inputs if item.get("observation_date")}),
            "comparison_start_dates": sorted({str(item[key]) for item in inputs for key in start_fields if item.get(key)}),
            "source_refs": refs, "input_snapshot_ids": input_ids or {},
            "data_category": "system_inference", "invalidated_by": invalidation,
        }
        factors.append(factor)
        return factor

    real = row("REAL_10Y")
    real_label = "实际利率代理"
    if snapshot.get("gold_workflow", {}).get("schema_version") == "gold_workflow.v2":
        real, method = select_real_rate(rows, **timing)
        real_label = "官方 TIPS 实际利率" if method == "official_tips" else "实际利率估算"
    real_change = _paired_change(real)
    if real_change is not None:
        add("real_yield", "rates", "primary", _inverse(real_change),
            f"{real_label} {real['value']:.2f}%，较 {real['previous_date']} 变化 {real_change * 100:+.1f}bp；这是日频持有成本变化，不能单独归因于某条公告。", [real],
            input_ids=macro_ids,
            invalidation="同口径实际利率变化反向，或观察日落后于待解释的价格窗口")
    else:
        missing.append("同口径实际利率增量")

    short_curve = research.get("project_signals", {}).get("short_curve", {})
    if short_curve.get("status") in {"fresh", "available", "ready"}:
        add("short_curve_2y_3m", "rates", "confirmation", "neutral",
            short_curve.get("summary") or "2Y−3M 需要拆分两腿变化，曲线正负不能独立决定黄金方向。",
            [short_curve], input_ids=macro_ids, window=short_curve.get("comparison_window", "previous_observation"),
            invalidation="2Y/3M 比较日期不一致，或两腿变化反向")
    else:
        missing.append("可对齐的 2Y−3M 两腿解释")

    usd = row("DXY")
    if snapshot.get("gold_workflow"):
        usd = row("BROAD_DOLLAR") or usd
    usd_change = _paired_change(usd)
    dollar_aligned = real_change is not None and usd_change is not None and same_window(real, usd)
    if usd_change is not None:
        add("dollar", "usd", "primary" if dollar_aligned or real_change is None else "context", _inverse(usd_change),
            f"{usd.get('symbol', 'DXY')} {usd['value']:.3f}，较 {usd['previous_date']} 变化 {usd_change:+.3f}；" + ("与实际利率比较窗口对齐。" if dollar_aligned else "与实际利率窗口未对齐，不称为同步共振。"), [usd],
            input_ids=macro_ids,
            invalidation="同源美元变化反向或窗口不再可比")
        if not dollar_aligned:
            missing.append("美元与实际利率同步窗口")
    elif usd and _number(usd.get("provider_reported_change")) is not None and _number(usd.get("provider_previous_close")) is not None:
        add("dollar", "usd", "context", _inverse(usd["provider_reported_change"]),
            f"DXY {usd['value']:.3f}，来源报告较前一会话变化 {usd['provider_reported_change']:+.3f}；前收 {usd['provider_previous_close']:.3f}，前收日期未提供，不作与利率同步共振的证明。", [usd],
            input_ids=macro_ids, window="provider_previous_session", invalidation="后续同源变化反向或前收字段校验不一致")
        missing.append("美元前收日期与实际利率同步窗口")
    else:
        missing.append("美元同源前值与变化；有最新点位也不等于已知涨跌")

    reserves, tga = row("RESERVES"), row("TGA_WEEKLY_AVERAGE")
    if reserves and tga and _same_week(reserves, tga):
        rd, td = reserves["weekly_change"], tga["weekly_change"]
        bias = "bearish" if rd < 0 < td else "bullish" if td < 0 < rd else "mixed"
        add("reserve_tga", "liquidity", "confirmation", bias,
            f"截至 {reserves['observation_date']}，同周准备金变化 {rd:+.3f}B，TGA 周均变化 {td:+.3f}B。"
            "数量变化须与利率走廊联合验证；TGA 日值另列，两项也不能解释全部准备金变化。",
            [reserves, tga], input_ids=macro_ids, window="weekly_average",
            invalidation="下一同周数量变化反向，或融资价格与数量叙事背离")

    cot = research.get("cot_reports", {}).get("combined", {})
    mm_delta = cot.get("managed_money", {}).get("delta") or {}
    if cot.get("readiness") == "ready" and cot.get("source_refs") and _recent(cot.get("report_date"), snapshot.get("trade_date"), 10) and _number(mm_delta.get("net")) is not None:
        net = mm_delta["net"]
        paired = _ordered_dates(cot.get("previous_report_date"), cot.get("report_date"))
        window_note = f"{cot['previous_report_date']} 至 {cot['report_date']}" if paired else f"截至 {cot['report_date']}（前期报告日期待核验）"
        add("managed_money", "positioning", "confirmation" if paired else "context", _direct(net),
            f"{window_note}，Managed Money 净仓周变化 {net:+,.0f} 手；长仓 {mm_delta.get('long')}、短仓 {mm_delta.get('short')}，全市场 OI 变化 {cot.get('open_interest', {}).get('delta')}。周二持仓不代表随后公告后的即时交易。",
            [dict(cot, observation_date=cot.get("report_date"), previous_date=cot.get("previous_report_date"))],
            input_ids=macro_ids, window="weekly_positions", invalidation="下一期长短仓增量反向；全市场 OI 不能单独量化基金杠杆")

    etf = research.get("official_etf", {})
    shares_refs = etf.get("shares_source_refs") or [ref for ref in etf.get("source_refs", []) if ref.get("source") == "ssga_gld"]
    shares_date = etf.get("shares_reported_on")
    if etf.get("status") in {"available", "partial"} and shares_refs and "shares_source_lineage" not in etf.get("missing_data", []) and _recent(shares_date, snapshot.get("trade_date"), 4):
        previous_date, weekly_anchor = etf.get("shares_previous_reported_on"), etf.get("shares_weekly_anchor_date")
        daily = _number(etf.get("shares_delta")) if _ordered_dates(previous_date, shares_date) else None
        weekly = _number(etf.get("shares_weekly_delta")) if _ordered_dates(weekly_anchor, shares_date) else None
        bias = "unavailable"
        if daily is not None:
            bias = "mixed" if weekly is not None and daily * weekly < 0 else _direct(daily)
        daily_note = f"GLD 份额 {previous_date} 至 {shares_date} 单日变化 {daily:+,.0f} 份。" if daily is not None else "GLD 单日份额变化待核验。"
        weekly_note = f"GLD 份额 {weekly_anchor} 至 {shares_date} 周窗口累计变化 {weekly:+,.0f} 份。" if weekly is not None else "GLD 周窗口累计变化待核验。"
        shares_factor = add("gld_creation_redemption", "etf", "confirmation", bias, f"{daily_note} {weekly_note}",
            [{"observation_date": shares_date, "previous_date": previous_date, "weekly_anchor_date": weekly_anchor, "source_refs": shares_refs}],
            input_ids=macro_ids, window="daily_and_weekly_separate", invalidation="后续份额披露改变单日与周窗口的分化")
        shares_factor["share_change_windows"] = [
            {"window": "daily", "start_date": previous_date, "end_date": shares_date, "change_shares": daily, "summary": daily_note},
            {"window": "weekly", "start_date": weekly_anchor, "end_date": shares_date, "change_shares": weekly, "summary": weekly_note},
        ]

    technical = _section(snapshot, "technical")
    spot = row("XAUUSD_DAILY")
    spot_change = _paired_change(spot)
    price_aligned = bool(technical and real_change is not None and spot_change is not None and same_window(real, spot))
    price_bias = "unavailable"
    if technical and spot:
        trend = technical.get("trend", "neutral")
        change_note = f"较 {spot['previous_date']} 变化 {spot_change:+g} 美元/盎司。" if spot_change is not None else "现货同口径前值或变化待核验。"
        if spot_change is not None:
            spot_direction = _direct(spot_change)
            price_bias = spot_direction if spot_direction == trend else "mixed" if {spot_direction, trend} <= _DIRECTIONAL else "neutral"
        if price_bias == "mixed":
            change_note += " 当日涨跌与均线趋势方向分化。"
        add("spot_confirmation", "price", "confirmation" if price_aligned else "context", price_bias,
            f"现货 {spot['value']}，MA20 {technical.get('ma20')}、MA50 {technical.get('ma50')}。{change_note}"
            + (" 价格用于确认宏观解释，均线不是正式状态迁移线。" if price_aligned else " 现货与实际利率缺少对齐的比较窗口。"),
            [spot], invalidation="后续完整收盘穿越对应结构，或日线不再新鲜")
    if not price_aligned:
        missing.append("现货与宏观缺少同窗确认，需核对比较起点和观察日")

    options = _section(snapshot, "options")
    if options:
        source = options.get("data_source", {})
        audit = options.get("audit", {}).get("gex_audit", {})
        add("cme_structure", "options", "constraint", "neutral",
            f"CME {source.get('status', 'unavailable')}，模型 Net GEX {audit.get('net_gex')}、Gamma Zero {audit.get('gamma_zero_full')}；作为期限和波动结构约束，不把正 GEX、Call OI 或墙位当独立看涨票。",
            [{"source_refs": options.get("source_refs") or [ref for ref in snapshot.get("source_refs", []) if "cme" in str(ref.get("source", "")).lower()], "observation_date": source.get("report_date")}],
            input_ids={key: snapshot_ids[key] for key in ("options", "options_detail") if key in snapshot_ids},
            window="exchange_report", invalidation="FINAL 修订、基差或到期结构变化；没有同时间基差不映射现货价位")

    news = _section(snapshot, "news")
    brief = news.get("daily_market_brief", {})
    cutoff = _parse_aware_time(snapshot.get("snapshot_time"))
    brief_at = _parse_aware_time(brief.get("as_of"))
    visible_at = min(cutoff, brief_at or cutoff) if cutoff else None
    window_start = _parse_aware_time(brief.get("window_start"))
    window_end = _parse_aware_time(brief.get("window_end")) if brief.get("window_end") else visible_at
    brief_visible = brief_at is not None and brief_at == visible_at
    has_window = bool(
        window_start and window_end and visible_at and window_start <= min(window_end, visible_at)
        and (not brief.get("as_of") or brief_visible)
    )
    report_day = snapshot.get("trade_date")
    report_zone = ZoneInfo("Asia/Shanghai")
    calendar = news.get("official_calendar", {})
    schedules = calendar.get("events") or brief.get("next_7d_calendar", [])
    scheduled_ids = {item["event_id"] for item in schedules if item.get("event_id")}

    def news_evidence(item):
        refs = _visible_news_refs(item, visible_at, brief_visible)
        release = _parse_aware_time(item.get("event_time"))
        publications = [
            when for ref in refs if _direct_article(ref)
            if (when := _parse_aware_time(ref.get("published_at"))) is not None
        ]
        if item.get("event_time") and release is None:
            return None, False, refs
        if release and (visible_at is None or release > visible_at):
            return None, False, []
        dates = [release, *publications] if release else publications
        observed_at = min(dates, default=None)
        if has_window:
            current = bool(observed_at and window_start <= observed_at and max(dates) <= window_end)
        else:
            # The report's business date can identify dated publications without defining a news window.
            current = bool(
                observed_at and report_day and not brief.get("window_start") and window_end and max(dates) <= window_end
                and (not brief.get("as_of") or brief_visible)
                and all(when.astimezone(report_zone).date().isoformat() == report_day for when in dates)
            )
        return observed_at, current, refs

    events = [*brief.get("confirmed_events", []), *brief.get("candidate_events", [])]
    observed, current_confirmed, same_day, historical, unresolved = [], 0, 0, 0, 0
    for item in events:
        if item.get("event_status") == "scheduled" or item.get("event_id") in scheduled_ids:
            continue
        when, current, refs = news_evidence(item)
        if refs:
            observed.append({"observation_date": when.isoformat() if when else None, "source_refs": refs})
        if not (when and _official_news(item, refs)):
            unresolved += 1
        elif current and has_window:
            current_confirmed += 1
        elif has_window:
            historical += when < window_start
            unresolved += when >= window_start
        else:
            old = bool(report_day and when.astimezone(report_zone).date().isoformat() < report_day)
            same_day += current
            historical += old
            unresolved += not (current or old)

    if observed:
        window_note = (
            f"本期官方确认发布 {current_confirmed} 条。" if has_window else
            f"新闻统计窗口未明确，本期新发数量待核。按报告业务日（北京时间）可追溯官方发布 {same_day} 条。"
        )
        schedule_note = (
            f"官方日程另列 {len(schedules)} 项。" if schedules else
            "官方日程窗口内无排期。" if calendar.get("status") == "empty" else "官方日程缺证。"
        )
        discovery_note = {
            "missing": "候选报道覆盖缺证。",
            "unknown": "候选报道发布时间待核。",
            "stale": "发现源的候选报道已陈旧。",
        }.get(news.get("news_freshness", {}).get("status"), "")
        market_note = "" if brief.get("asset_reactions") else "同窗市场反应缺证。"
        factor = add("news_event_context", "news", "context", "neutral",
            f"{window_note} 简报保留历史背景 {historical} 条，另有 {unresolved} 条候选、待核验或超出统计窗口。"
            f"{schedule_note}{discovery_note}{market_note}",
            [*observed, {"previous_date": window_start.isoformat()}] if has_window else observed,
            window="news_coverage_window" if has_window else "brief_context",
            invalidation="原文核验否定候选、事件失去时效，或缺少同窗口价格反应")
        factor["source_refs"] = _dedupe_news_refs(factor["source_refs"])
    else:
        missing.append("可追溯新闻事件上下文；新闻缺失不能被解释为没有事件风险")

    focus = brief.get("report_inputs", {}).get("research_focus", [])
    policy_focus = None
    for item in focus:
        if item.get("evidence_scope") != "official_full_text" or "两条路径" not in item.get("interpretation", ""):
            continue
        when, current, refs = news_evidence(item)
        if not refs or item.get("event_status") == "scheduled" or item.get("event_id") in scheduled_ids:
            continue
        full_text_refs = [
            ref for ref in refs
            if ref.get("content_scope") != "headline_summary_only" and ref.get("full_text_available") is not False
        ]
        current = current and _official_news(item, full_text_refs)
        if current or policy_focus is None:
            policy_focus = item["interpretation"], when, _dedupe_news_refs(full_text_refs if current else refs), current
        if current:
            break
    policy_counter = None
    if policy_focus:
        interpretation, when, refs, current = policy_focus
        note = "" if current else "政策背景。本期发布时间窗口或核验条件未满足。"
        policy_factor = add("policy_conditions", "news", "context", "neutral", note + interpretation,
            [{"observation_date": when.isoformat() if when else None, "source_refs": refs}], window="official_statement",
            invalidation="后续政策沟通或通胀数据改变所列利率路径条件")
        if current:
            policy_counter = policy_factor

    # Rates and dollar propose a tilt. Only a same-window spot move can confirm it.
    primary = [item for item in factors if item["role"] == "primary"]
    hypotheses = [item for item in primary if item["bias"] in _DIRECTIONAL]
    directions = {item["bias"] for item in hypotheses}
    tilt = next(iter(directions)) if len(directions) == 1 else "mixed" if directions else "neutral" if primary else "unavailable"
    corroborated = (
        dollar_aligned and price_aligned
        and {item["family"] for item in hypotheses} == {"rates", "usd"}
        and tilt in _DIRECTIONAL and tilt == price_bias
    )
    dominant = hypotheses if corroborated else []
    candidate_factors = [] if corroborated else hypotheses
    eligible = [item for item in factors if item["role"] in {"primary", "confirmation"}]
    opposing_biases = (_DIRECTIONAL - {tilt}) | {"mixed"}
    counters = [
        item for item in eligible
        if tilt in _DIRECTIONAL and item["bias"] in opposing_biases
    ]
    if policy_counter:
        counters.append(policy_counter)
    preferred = {"bearish": "压力延续", "bullish": "修复展开"}[tilt] if corroborated else "区间消化"
    overall_bias = tilt if corroborated or tilt in {"mixed", "unavailable"} else "neutral"
    family_count = len({item["family"] for item in eligible if item["bias"] in _DIRECTIONAL})
    # A transparent coverage score, deliberately not a forecast probability.
    confidence = round(min(0.65, 0.15 + 0.08 * family_count) if primary and family_count else 0.0, 2)
    if missing:
        confidence = min(confidence, 0.49)
    label = {"bearish": "偏空", "bullish": "偏多", "mixed": "分歧", "neutral": "中性", "unavailable": "不可判断"}[tilt]
    summary = f"当前优先观察“{preferred}”。"
    if corroborated:
        summary += f"利率、美元与现货在同一比较窗口同向确认，研究倾向{label}，仍需后续数据维持。"
        summary += " 已确认主因：" + " ".join(item["rationale"] for item in dominant)
    else:
        summary += "尚缺利率、美元与现货的共同方向确认，保留双向路径。"
        if candidate_factors:
            summary += f" 候选证据（{label}）：" + " ".join(item["rationale"] for item in candidate_factors)
    if short_curve.get("summary") and short_curve.get("status") in {"fresh", "available", "ready"}:
        summary += " 短端辨析：" + short_curve["summary"]
    if counters:
        summary += " 反证与限制：" + " ".join(item["rationale"] for item in counters)
    return {"schema_version": "research_adjudication.v1", "bias": overall_bias, "factor_tilt": tilt, "status": "partial" if missing else "success", "confidence": confidence,
            "confidence_semantics": "evidence_family_coverage_not_forecast_probability", "confidence_basis": {"independent_family_count": family_count, "base": 0.15, "per_family": 0.08, "cap": 0.65, "incomplete_cap": 0.49},
            "factors": factors, "dominant_factor_ids": [item["factor_id"] for item in dominant],
            "confirmation_factor_ids": ["spot_confirmation"] if corroborated else [],
            "candidate_factor_ids": [item["factor_id"] for item in candidate_factors], "counter_factor_ids": [item["factor_id"] for item in counters],
            "missing_confirmations": missing, "preferred_scenario": preferred, "summary": summary,
            "formal_state_authority": False, "source_refs": [ref for factor in factors for ref in factor["source_refs"]], "input_snapshot_ids": snapshot_ids}


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) else None


def _direct(value):
    return "bullish" if value > 0 else "bearish" if value < 0 else "neutral"


def _inverse(value):
    return "bearish" if value > 0 else "bullish" if value < 0 else "neutral"


def _ordered_dates(previous, current):
    try:
        return date.fromisoformat(str(previous)) < date.fromisoformat(str(current))
    except ValueError:
        return False


def _paired_change(row):
    if _ordered_dates(row.get("previous_date"), row.get("observation_date")):
        return _number(row.get("change"))
    return None


def _same_week(a, b):
    return (
        _ordered_dates(a.get("weekly_anchor_date"), a.get("observation_date"))
        and a.get("observation_date") == b.get("observation_date")
        and a.get("weekly_anchor_date") == b.get("weekly_anchor_date")
        and all(_number(row.get("weekly_change")) is not None for row in (a, b))
    )


def _recent(value, context, days):
    try:
        return 0 <= (date.fromisoformat(str(context)[:10]) - date.fromisoformat(str(value)[:10])).days <= days
    except ValueError:
        return False


def _section(snapshot, key):
    part = snapshot.get(key, {})
    return part.get("data", {}) if part.get("status") == "available" else {}


def _direct_article(ref):
    return not (ref.get("is_republication") or ref.get("reference_only")) and original_article_url(
        ref.get("url") or ref.get("source_url")
    )


def _official_news(item, refs):
    return (
        item.get("verification_status") == "official_confirmed" and not item.get("need_verification")
        and verification_profile(refs)["status"] == "official_confirmed"
    )


def _visible_news_refs(item, visible_at, brief_visible):
    if visible_at is None:
        return []
    refs = []
    for ref in item.get("source_refs", []):
        retrieved = _parse_aware_time(ref.get("retrieved_at"))
        published = _parse_aware_time(ref.get("published_at"))
        visible = retrieved <= visible_at if retrieved else not ref.get("retrieved_at") and brief_visible
        released = not ref.get("published_at") or published is not None and published <= visible_at
        if visible and released:
            refs.append(ref)
    return refs


def _dedupe_news_refs(refs):
    articles = {}
    other_refs = []
    for ref in refs:
        url = original_article_url(ref.get("original_url") or ref.get("url") or ref.get("source_url"))
        if url:
            key = url.split("#", 1)[0]
            if key not in articles or (_direct_article(ref) and not _direct_article(articles[key])):
                articles[key] = ref
        elif ref not in other_refs:
            other_refs.append(ref)
    return [*articles.values(), *other_refs]
