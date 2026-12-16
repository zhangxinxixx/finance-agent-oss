"""Precompute CME display decisions in the background producer.

This derived projection is persisted with its result. Browser adapters only
validate/map these fields; they never rank a new wall, invent a missing range,
or infer price-versus-gamma or per-month structure on a page request.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal, ROUND_HALF_UP
from copy import deepcopy


def _number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def _nearest(levels, price):
    valid = [row for row in levels if _number(row.get('strike'))]
    if not valid:
        return None
    return min(valid, key=lambda row: abs(row['strike'] - price)) if _number(price) else valid[0]


def _wall(row):
    return dict(strike=row.get('strike'), wall_type=row.get('wall_type'), side=row.get('side'),
                oi=row.get('oi'), delta_oi=row.get('oi_change', row.get('delta_oi')),
                wall_score=row.get('wall_score'), pnt=row.get('pnt'))


def _directional(snapshot, walls, side, price):
    names = ('call wall', 'resistance wall') if side == 'CALL' else ('put wall', 'support wall')
    candidates = [row for row in walls if (row.get('side') == side or
        any(name in str(row.get('wall_type', '')).lower() for name in names))
        and _number(row.get('strike')) and _number(row.get('wall_score'))]
    base = dict(strike=None, wallScore=None, oi=None, deltaOi=None, pnt=None,
                distancePct=None, gexValue=None, expiry=None)
    if candidates:
        row = max(candidates, key=lambda r: (r['wall_score'], r.get('oi') if _number(r.get('oi')) else -math.inf))
        return dict(base, strike=row['strike'], wallScore=row['wall_score'], oi=row.get('oi'),
                    deltaOi=row.get('oi_change', row.get('delta_oi')), pnt=row.get('pnt'), source='wall_scores')
    levels = snapshot.get('support_resistance', {}).get('resistance' if side == 'CALL' else 'support', [])
    if _number(price):
        level = _nearest(levels, price)
    else:
        valid = [row for row in levels if _number(row.get('strike')) and _number(row.get('wall_score'))]
        level = max(valid, key=lambda row: row['wall_score']) if valid else None
    if level:
        return dict(base, strike=level['strike'], wallScore=level.get('wall_score'),
                    distancePct=level.get('distance_pct'), source='support_resistance')
    by_expiry = snapshot.get('gex', {}).get('by_expiry', {})
    for expiry in snapshot.get('data_source', {}).get('expiries', []) or by_expiry:
        key = 'call_gex' if side == 'CALL' else 'put_gex'
        candidates = [row for row in by_expiry.get(expiry, {}).get('gex_top', [])
                      if _number(row.get('strike')) and _number(row.get(key))]
        if candidates:
            row = max(candidates, key=lambda r: r[key])
            return dict(base, strike=row['strike'], gexValue=row[key], expiry=expiry, source='gex')
    return None


def _analysis_open_interest(snapshot, normalized_rows, qualified):
    """Count complete analysis-range rows, never the displayed top walls.

    Normalization historically maps an absent OI to zero. Its missing counter
    also counts genuine zero, so the worker supplies independent current TOTAL
    qualification instead of treating that counter as presence evidence.
    """
    unavailable = dict(call=None, put=None, partial=True, scope='analysis_range')
    range_ = snapshot.get('parameters', {}).get('analysis_range') or {}
    lower, upper = range_.get('strike_min'), range_.get('strike_max')
    if normalized_rows is None or not _number(lower) or not _number(upper) or lower > upper:
        return unavailable
    totals, seen, valid = dict(CALL=0, PUT=0), set(), dict(CALL=True, PUT=True)
    for row in normalized_rows:
        get = row.get if isinstance(row, dict) else lambda key, default=None: getattr(row, key, default)
        strike = get('strike')
        if not _number(strike):
            return unavailable  # cannot assign an unknown strike to this range
        if not lower <= strike <= upper:
            continue
        side = get('option_type')
        if side not in totals:
            return unavailable
        seen.add(side)
        oi, quality = get('open_interest'), get('data_quality', []) or []
        if (not isinstance(oi, int) or isinstance(oi, bool) or oi < 0
                or any(tag in quality for tag in ('missing_oi', 'missing_open_interest', 'invalid_oi'))):
            valid[side] = False
        else:
            totals[side] += oi
    values = {side: totals[side] if side in seen and valid[side]
              and (qualified is None or qualified.get(side) is True) else None for side in totals}
    return dict(call=values['CALL'], put=values['PUT'],
                partial=any(value is None for value in values.values()), scope='analysis_range')


def build_cme_ui_projection(snapshot, *, normalized_rows=None, open_interest_qualified=None):
    parameters = snapshot.get('parameters', {})
    aggregate = snapshot.get('gex', {}).get('netgex_aggregate', {})
    price = parameters.get('report_p0') if parameters.get('report_p0') is not None else parameters.get('p0')
    gamma = (aggregate.get('gamma_zero') or {}).get('price')
    directional_price = price if _number(price) else gamma
    walls = snapshot.get('wall_scores', [])
    pin_candidates = [row for row in walls if _number(row.get('strike')) and _number(row.get('pnt'))]
    explicit_pin = next((row for row in pin_candidates if str(row.get('wall_type', '')).lower() == 'pin wall'), None)
    pin = explicit_pin or (max(pin_candidates, key=lambda row: row['pnt']) if pin_candidates else None)
    levels = snapshot.get('support_resistance', {})
    range_ = parameters.get('analysis_range') or {}
    support = [row['strike'] for row in levels.get('support', []) if _number(row.get('strike'))]
    resistance = [row['strike'] for row in levels.get('resistance', []) if _number(row.get('strike'))]
    by_expiry = {}
    structures = dict(balanced='模型看涨/看跌伽马敞口接近（Call/Put GEX）',
                      net_call_dominated='模型看涨伽马敞口较高（Call GEX）',
                      net_put_dominated='模型看跌伽马敞口较高（Put GEX）')
    for expiry, data in snapshot.get('gex', {}).get('by_expiry', {}).items():
        summary = data.get('summary', {})
        def ranked(key):
            valid = [dict(strike=row['strike'], value=row[key]) for row in data.get('gex_top', [])
                     if _number(row.get('strike')) and _number(row.get(key))]
            return sorted(valid, key=lambda row: row['value'], reverse=True)
        calls, puts = ranked('call_gex'), ranked('put_gex')
        net = summary.get('net_gex')
        direction = ('模型净 GEX 不可用；未给出实盘方向' if not _number(net) else
                     f"模型净 GEX {'为正' if net > 0 else '为负' if net < 0 else '为 0'}；正负号仅代表模型敞口符号，不代表实盘方向")
        dominance = structures.get(summary.get('structure'), '模型结构待确认') if summary.get('structure') else (
            '模型看涨/看跌伽马敞口数值已返回，未提供结构标签（Call/Put GEX）'
            if summary.get('call_gex') is not None or summary.get('put_gex') is not None else
            '模型看涨/看跌伽马敞口不可用（Call/Put GEX）')
        by_expiry[expiry] = dict(expiry=expiry, callGex=summary.get('call_gex'), putGex=summary.get('put_gex'),
            netGex=net, totalGex=summary.get('total_gex'), gammaZero=summary.get('gamma_zero'),
            structure=summary.get('structure'), callTop=calls[0] if calls else None,
            putTop=puts[0] if puts else None, totalTop=ranked('total_gex')[:4],
            skewNote=(data.get('iv_skew') or {}).get('interpretation'), dominance=dominance, direction=direction,
            partial=any(not all(_number(row.get(k)) for k in ('strike','call_gex','put_gex','total_gex'))
                        for row in data.get('gex_top', [])))
    relation = 'unavailable' if not _number(price) or not _number(gamma) else (
        'below' if price < gamma else 'above' if price > gamma else 'at')
    projection = deepcopy(dict(version='cme-presentation.v2', directional_walls={
        side: _directional(snapshot, walls, side, directional_price) for side in ('CALL', 'PUT')},
        pin_wall=_wall(pin) if pin else None,
        nearest_support=_nearest(levels.get('support', []), price),
        nearest_resistance=_nearest(levels.get('resistance', []), price),
        analysis_range=dict(min=range_.get('strike_min') if range_.get('strike_min') is not None else min(support, default=None),
                            max=range_.get('strike_max') if range_.get('strike_max') is not None else max(resistance, default=None),
                            source=range_.get('source')),
        by_expiry=by_expiry, report_price_gamma_relation=relation,
        open_interest=_analysis_open_interest(snapshot, normalized_rows, open_interest_qualified)))
    projection["overview"] = build_cme_overview_projection(snapshot, presentation=projection)
    return projection


def _fmt(value, digits=0, signed=False):
    if not _number(value):
        return "—"
    rounded = Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return ("+" if signed and value > 0 else "") + f"{rounded:,.{digits}f}"


def _compact(value, unit="", signed=False):
    if not _number(value):
        return "—"
    divisor, suffix = (
        (100000000, "亿") if abs(value) >= 100000000 else ((10000, "万") if abs(value) >= 10000 else (1, ""))
    )
    number = f"{value / divisor:,.2f}".rstrip("0").rstrip(".") if divisor != 1 else _fmt(value)
    return ("+" if signed and value > 0 else "") + number + suffix + unit


def _expiry(value):
    months = dict(JAN=1, FEB=2, MAR=3, APR=4, MAY=5, JUN=6, JUL=7, AUG=8, SEP=9, OCT=10, NOV=11, DEC=12)
    if isinstance(value, str) and len(value) == 5 and value[:3] in months and value[3:].isdigit():
        return f"{2000 + int(value[3:])}年{months[value[:3]]}月合约（{value}）"
    return value or "到期月未提供"


def _row(label, value, detail, tone="important"):
    return dict(label=label, value=value, detail=detail, tone=tone)


def _decision_summary(decision):
    if not decision:
        return None
    intraday = decision.get("intraday_strategy") or {}
    if intraday.get("status") == "available" and intraday.get("summary"):
        return intraday["summary"]
    gamma, swing = decision.get("gamma_summary") or {}, decision.get("swing_strategy") or {}
    regime = dict(negative_gamma="负伽马环境", positive_gamma="正伽马环境", flip_zone="伽马翻转区").get(
        gamma.get("regime"), "伽马环境未确认"
    )
    parts = [f"{regime}，净伽马 {_compact(gamma.get('net_gex'))}"]
    if gamma.get("gamma_zero") is not None:
        parts.append(f"伽马零点 {_fmt(gamma['gamma_zero'], 1)} 点")
    if swing.get("status") == "available":
        parts.append(
            f"中期持仓变化：看涨 {_compact(swing.get('call_oi_change'), '张', True)}，看跌 {_compact(swing.get('put_oi_change'), '张', True)}"
        )
    if intraday.get("status") == "unavailable":
        parts.append(f"日内策略因{intraday.get('reason') or '实时条件不足'}暂不可用")
    return "；".join(parts) + "。"


def _structure_chart(snapshot, decision=None, selected_expiry=None):
    """Freeze chart facts on the producer; never split unknown-side OI in half."""
    decision = decision or {}
    levels = decision.get("nearby_large_oi_levels") or decision.get("large_oi_levels") or []
    levels = [row for row in levels if _number(row.get("strike"))
              and (not selected_expiry or row.get("expiry") == selected_expiry)]
    changes = decision.get("oi_change_rankings") or {}
    changes = [*changes.get("largest_increases", []), *changes.get("largest_decreases", [])]
    rows = []
    for row in levels[:8]:
        side_changes = {side: next((item.get("delta") for item in changes
            if item.get("expiry") == row.get("expiry") and item.get("strike") == row["strike"]
            and item.get("option_type") == side), None) for side in ("CALL", "PUT")}
        rows.append(dict(key=f"{row.get('expiry')}-{row['strike']}", strike=row["strike"],
            expiryCode=row.get("expiry"), expiryLabel=_expiry(row.get("expiry")),
            callOi=row.get("call_oi"), putOi=row.get("put_oi"), totalOi=row.get("total_oi"),
            callDelta=side_changes["CALL"], putDelta=side_changes["PUT"], totalDelta=row.get("total_oi_change"),
            dominantLabel={"CALL": "看涨持仓较高", "PUT": "看跌持仓较高"}.get(row.get("dominant_side"), "持仓方向未提供")))
    scope = "报告主战区持仓" if decision.get("nearby_large_oi_levels") else "大额持仓明细"
    if not rows and not selected_expiry:
        grouped, missing = {}, set()
        for wall in snapshot.get("wall_scores", []):
            strike, side = wall.get("strike"), wall.get("side")
            if not _number(strike) or side not in ("CALL", "PUT"):
                continue
            item = grouped.setdefault(strike, dict(key=f"agg-{strike}", strike=strike,
                expiryCode=None, expiryLabel="聚合期限", callOi=None, putOi=None, totalOi=None,
                callDelta=None, putDelta=None, totalDelta=None, dominantLabel="已标明方向的墙位观测"))
            for src, suffix in (("oi", "Oi"), ("delta_oi", "Delta")):
                value = wall.get("oi_change", wall.get("delta_oi")) if src == "delta_oi" else wall.get(src)
                key = ("call" if side == "CALL" else "put") + suffix
                if _number(value):
                    item[key] = (item[key] or 0) + value
                else:
                    missing.add((strike, key))
        for strike, key in missing:
            grouped[strike][key] = None
        for item in grouped.values():
            for suffix in ("Oi", "Delta"):
                a, b = item["call" + suffix], item["put" + suffix]
                item["total" + suffix] = a + b if _number(a) and _number(b) else None
        rows = sorted(grouped.values(), key=lambda row: (row["callOi"] or 0) + (row["putOi"] or 0), reverse=True)[:8]
        scope = "接口墙位条目（非完整持仓）"
    rows.sort(key=lambda row: row["strike"], reverse=True)
    return dict(rows=rows, hasDeltaComparison=any(_number(row.get(key)) for row in rows for key in ("callDelta", "putDelta")),
        coverageScopeLabel=scope, tradeDateLabel=(decision.get("meta") or {}).get("current_trade_date") or snapshot.get("trade_date"),
        expiryScopeLabel=_expiry(selected_expiry) if selected_expiry else "全部到期月")


def _overview_view(snapshot, presentation, decision, selected_expiry=None):
    """Resolve all overview prose/priority once in the background, per variant."""
    source, parameters = snapshot.get("data_source") or {}, snapshot.get("parameters") or {}
    analysis, calibration = snapshot.get("analysis") or {}, snapshot.get("calibration") or {}
    quality = snapshot.get("data_quality") or {}
    gex = (snapshot.get("gex") or {}).get("netgex_aggregate") or {}
    views = presentation["by_expiry"]
    configured = [expiry for expiry in source.get("expiries", []) if expiry in views]
    expiries = [selected_expiry] if selected_expiry else configured or list(views)
    near = views.get(expiries[0]) if expiries else None
    far = views.get(expiries[1]) if len(expiries) > 1 else None
    call, put = (presentation["directional_walls"].get(side) or {} for side in ("CALL", "PUT"))
    pin = presentation.get("pin_wall") or {}
    support, resistance = presentation.get("nearest_support") or {}, presentation.get("nearest_resistance") or {}
    range_ = presentation["analysis_range"]
    quality_warnings, calibration_warnings = (
        quality.get("warnings") or [],
        calibration.get("calibration_warnings") or [],
    )
    synthesis, agent = analysis.get("synthesis") or {}, analysis.get("cme_options_agent") or {}
    agent_summary = synthesis.get("summary") or agent.get("summary")
    decision_summary = _decision_summary(decision)
    primary = dict(
        label="Agent 综合判断" if agent_summary else "决策数据摘要" if decision_summary else "结构数据说明",
        text=agent_summary or decision_summary or "综合分析暂不可用，请以当前结构数据和风险提示为准。",
    )
    signals = snapshot.get("roll_signals") or []
    signal_notices = [
        "；".join(filter(None, item.get("evidence") or [])) or item.get("roll_type", "") for item in signals
    ]
    risk = [item.get("reason") for item in analysis.get("pending_reviews") or []]
    risk += synthesis.get("risk_points") or []
    risk += agent.get("risk_points") or []
    risk += ((decision or {}).get("data_quality") or {}).get("warnings") or []
    risk += quality_warnings + calibration_warnings + signal_notices
    risk = list(dict.fromkeys(item for item in risk if isinstance(item, str) and item))
    # Absence of a risk item is a producer assertion, never inferred by the UI.
    if not risk:
        risk = ["暂无额外风险提示。"]

    def wall_detail(wall, label):
        if not wall:
            return f"{label} 暂无可用点位"
        if wall.get("source") == "wall_scores":
            return f"评分 {_fmt(wall.get('wallScore'), 2)} / 持仓 {_fmt(wall.get('oi'))}"
        if wall.get("source") == "support_resistance":
            return (
                f"支撑阻力回退 / 距远期价 {_fmt(wall.get('distancePct'), 1)}% / 评分 {_fmt(wall.get('wallScore'), 2)}"
            )
        return f"GEX 回退 / {_expiry(wall.get('expiry'))} / {_fmt(wall.get('gexValue') / 100000000, 2) + '亿' if _number(wall.get('gexValue')) else '—'}"

    levels = [
        _row("上方看涨压制", f"{_fmt(call.get('strike'))} 点", wall_detail(call, "上方压制"), "down"),
        _row("下方看跌支撑", f"{_fmt(put.get('strike'))} 点", wall_detail(put, "下方支撑"), "up"),
        _row(
            "吸附位",
            f"{_fmt(pin.get('strike'))} 点",
            f"吸附值 {_fmt(pin.get('pnt'), 2)} / 持仓变化 {_fmt(pin.get('delta_oi'), signed=True)}",
            "violet",
        ),
    ]
    for label, point in (("突破门槛", resistance), ("防守底线", support)):
        levels.append(
            _row(
                label,
                f"{_fmt(point.get('strike'))} 点",
                f"距远期价 {_fmt(point.get('distance_pct'), 1)}% / 评分 {_fmt(point.get('wall_score'), 2)}",
            )
        )
    gamma = gex.get("gamma_zero") or {}
    levels.append(
        _row(
            "伽马零点",
            f"{_fmt(gamma.get('price'), 1)} 点",
            f"{gamma.get('method') or '推导值'} / 聚合净伽马 {_compact(gex.get('net_gex'))}",
        )
    )

    deltas = calibration.get("wall_score_delta_1d") or {}

    def delta(wall):
        strike = wall.get("strike")
        if not _number(strike):
            return None
        # JSON numeric object keys may omit the decimal suffix.
        return deltas.get(str(strike), deltas.get(f"{strike:g}", deltas.get(str(math.floor(strike + 0.5)))))

    call_delta, put_delta = delta(call), delta(put)
    has_delta = call_delta is not None or put_delta is not None
    meta = (decision or {}).get("meta") or {}
    comparison = (
        f"{meta['previous_trade_date']} → {meta['current_trade_date']}"
        if meta.get("previous_trade_date") and meta.get("current_trade_date")
        else "上一交易日 → 当前交易日"
    )
    near_next = calibration.get("near_month_vs_next_month") or {}
    # Explicit zero is present data, including a zero OI ratio.
    has_oi = not selected_expiry and any(
        near_next.get(key) is not None for key in ("near_total_oi", "next_total_oi", "oi_ratio")
    )
    if selected_expiry:
        month_value, month_detail = (
            _expiry(selected_expiry),
            f"{near['dominance']}；{near['direction']}" if near else "所选到期月没有可用 GEX 结构",
        )
    elif has_oi:
        month_value = f"持仓比 {_fmt(near_next.get('oi_ratio'), 2)} 倍"
        month_detail = f"近月持仓 {_compact(near_next.get('near_total_oi'), '张')} / 次月持仓 {_compact(near_next.get('next_total_oi'), '张')}"
    else:
        month_value = f"{_expiry(near['expiry']) if near else '近月'} / {_expiry(far['expiry']) if far else '次月'}"
        month_detail = f"未返回近月与次月总持仓；改用 GEX 结构：{near['dominance'] if near else '近月缺失'} / {far['dominance'] if far else '远月缺失'}"
    rolls = signals or calibration.get("expiry_roll_signal") or []
    roll = rolls[0] if rolls else None
    confidence = roll.get("confidence") if roll else None
    confidence_text = (
        "无置信度"
        if not _number(confidence)
        else (f"极低 {confidence * 100:.2f}%" if 0 < confidence < 0.01 else f"{confidence * 100:.0f}%")
    )
    status = dict(FINAL="终版", PRELIM="预览").get(
        source.get("status"), "公告状态待确认" if source.get("status") else "未提供"
    )
    values = [
        _row(
            "墙位稳定性",
            f"看涨 {_fmt(call_delta, 2, True)} / 看跌 {_fmt(put_delta, 2, True)}" if has_delta else "缺历史校准",
            f"区间墙位评分变化（{comparison}），用于判断压制或支撑是否迁移"
            if has_delta
            else f"当前快照缺少区间墙位评分变化（{comparison}），需要连续 CME 日报校准后才能判断稳定性",
        ),
        _row("当前到期月结构" if selected_expiry else "近远月结构", month_value, month_detail),
        _row(
            "换月信号",
            confidence_text if roll else "无明显换月",
            "；".join((roll.get("evidence") or [])[:2]) if roll else "未检测到高置信换月证据",
        ),
        _row(
            "数据价值",
            f"{status} / {_fmt(source.get('row_count'))} 行",
            f"{len(snapshot.get('source_trace') or [])} 条溯源记录，{str(len(calibration_warnings)) + ' 条校准提示' if calibration_warnings else '缺历史校准'}，{len(quality_warnings)} 条质量提示",
        ),
    ]
    categories, intent = quality.get("categories") or {}, snapshot.get("intent") or {}
    far_detail = (
        f"远月 {_expiry(far['expiry'])}：{far['dominance']}，看涨伽马敞口最高点（Call GEX）{_fmt((far.get('callTop') or {}).get('strike'))} / 看跌伽马敞口最高点（Put GEX）{_fmt((far.get('putTop') or {}).get('strike'))}"
        if far
        else "远月结构暂缺"
    )
    highlights = [
        _row(
            "报告持仓信号",
            intent.get("type") or "—",
            " / ".join(re.sub(r"(看涨持仓|看跌持仓|看涨变化|看跌变化)\s*(-?[0-9]+)", lambda match: f"{match[1]} {_fmt(int(match[2]))} 张", item) for item in intent.get("evidence") or []) or "未返回持仓意图证据",
            "down",
        ),
        _row(
            "降权点",
            f"Delta缺口 {_fmt(categories.get('rows_missing_delta'))} / 代理 {_fmt(categories.get('proxy_strikes'))}",
            f"过滤 {_fmt(categories.get('rows_filtered_by_strike'))} 行，零持仓 {_fmt(categories.get('zero_oi'))}；{'；'.join(quality_warnings) or '暂无额外质量提示'}",
            "warn",
        ),
        _row(
            "近远月读数",
            f"{_expiry(near['expiry']) if near else '近月'} {near['dominance'] if near else '—'}",
            far_detail,
            "info",
        ),
    ]
    model = parameters.get("model") or ""
    model_label = (
        "Black-76 定价模型"
        if model.lower() in ("black-76", "black_76")
        else "结算隐含波动率代理模型"
        if "proxy" in model.lower() or "settlement_iv" in model.lower()
        else model or "—"
    )
    real = parameters.get("used_real_gex")
    mode = (
        "模型伽马敞口（GEX）"
        if real is True
        else "代理伽马敞口（GEX）"
        if real is False
        else "伽马敞口（GEX）口径未标注"
    )
    anchor = parameters.get("report_p0") if parameters.get("report_p0") is not None else parameters.get("p0")
    anchor_source = parameters.get("report_p0_source") or parameters.get("p0_source")
    anchor_label = dict(
        not_provided="报告未直接提供，使用模型锚点", parity_inferred="平价反推",
        pg62_futures_settlement="PG62 黄金期货结算价", jin10_close="金十收盘价"
    ).get(anchor_source, anchor_source or "未标注")
    range_label = dict(
        report_p0_plus_minus_1000="报告锚点上下 1000", user_explicit="手动指定", normal="波动率区间"
    ).get(range_["source"], "区间来源待确认" if range_["source"] else "自动区间")
    product = "COMEX 黄金期权（OG）" if source.get("product") == "OG" else source.get("product") or "黄金期权产品未提供"
    basis = dict(
        summary=f"{status} {source.get('report_date') or snapshot.get('trade_date')} · {product} · {_fmt(source.get('row_count'))}行/{len(source.get('expiries') or [])}到期月",
        detail=f"锚点 {_fmt(anchor, 1)} · 区间 {_fmt(range_['min'])}–{_fmt(range_['max'])} 点 · {model_label}/{mode} · {'CME官方' if source.get('source_url') else '来源未标注'} · {anchor_label}",
    )
    direction = gex.get("net_gex_direction")
    if direction not in ("negative", "positive", "neutral"):
        direction = dict(negative_gamma="negative", positive_gamma="positive", flip_zone="neutral").get(
            ((decision or {}).get("gamma_summary") or {}).get("regime")
        )
    relation = dict(
        below="黄金期货（GC）报告锚点低于伽马零点，仅描述报告结构",
        above="黄金期货（GC）报告锚点高于伽马零点，现货突破仍待独立确认",
        at="黄金期货（GC）报告锚点贴近伽马零点，仅作结构观察",
    ).get(presentation["report_price_gamma_relation"], "缺少已计算的报告锚点与伽马零点比较")
    gamma_price = (
        gamma.get("price")
        if gamma.get("price") is not None
        else ((decision or {}).get("gamma_summary") or {}).get("gamma_zero")
    )
    readout = [
        _row(
            "黄金期货（GC）报告环境",
            dict(negative="负伽马风险", positive="正伽马缓冲", neutral="中性吸附").get(direction, "聚合方向未提供"),
            relation,
        ),
        _row(
            "近月影响区间",
            f"{_fmt(put.get('strike'))} - {_fmt(call.get('strike'))}",
            f"下方 {_fmt(put.get('strike'))} 为保护/支撑，上方 {_fmt(call.get('strike'))} 为压制/突破观察",
        ),
        _row(
            "吸附与突破",
            f"吸附位 {_fmt(pin.get('strike'))} / 伽马零点 {_fmt(gamma_price, 1)}",
            f"若价格围绕 {_fmt(pin.get('strike'))} 震荡，优先看区间；偏离 {_fmt(gamma_price, 1)} 后波动结构会改变",
            "violet",
        ),
        _row(
            "远月模型分布",
            f"{_expiry(far['expiry'])} {far['dominance']}" if far else "远月暂缺",
            far_detail if far else "当前 CME 快照未返回可用远月结构",
        ),
        _row(
            "风险确认",
            "终版确认" if source.get("status") == "FINAL" else "预览待确认",
            "；".join(signal_notices) or "未检测到高置信换月或尾部迁移信号",
        ),
    ]
    return dict(
        structure_chart=_structure_chart(snapshot, decision, selected_expiry),
        primary_summary=primary,
        risk_notices=risk,
        level_cards=levels,
        value_rows=values,
        report_highlights=highlights,
        report_basis=basis,
        analyst_readout=readout,
        analysis_range=dict(range_, source=range_label),
        near_expiry=near["expiry"] if near else None,
        distribution_expiry=(near if selected_expiry else far)["expiry"]
        if (near if selected_expiry else far)
        else None,
    )


def build_cme_overview_projection(snapshot, *, presentation, decision=None):
    """Derived template v2 overview; called only by background document producer.

    Every decision variant freezes its own prose. Month selection is a lookup
    into persisted variants, never a new browser interpretation.
    """
    return dict(
        aggregate=_overview_view(snapshot, presentation, decision),
        by_expiry={
            expiry: _overview_view(snapshot, presentation, decision, expiry) for expiry in presentation["by_expiry"]
        },
    )
