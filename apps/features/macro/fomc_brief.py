"""Point-in-time FOMC research for gold. Levels are percentages; differences are basis points."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from math import fsum, isclose, isfinite


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _range_text(low, high):
    return f"{low:.2f}%–{high:.2f}%"


def _change_text(bp):
    if bp == 0:
        return "维持利率"
    return f"{'加息' if bp > 0 else '降息'} {abs(bp):g} 个基点"


def _unavailable(reason):
    return {"status": "unavailable", "reason": reason, "source_as_of": None, "snapshot_id": None,
            "bins": [], "expected_midpoint_pct": None, "modal_bins": [], "source_refs": []}


def _pricing(view, meeting_date, cutoff):
    meeting = view.get("next_meeting") or {}
    if meeting.get("meeting_date") != meeting_date:
        return _unavailable("missing_or_different_meeting")
    observed = _time(meeting.get("source_as_of"))
    health = view.get("source_health") or {}
    received = _time(health.get("collected_at") or (view.get("quality_summary") or {}).get("ingested_at"))
    if (not observed or not received or not view.get("snapshot_id")
            or observed > received or received > cutoff):
        return _unavailable("missing_or_future_source_identity")
    if health.get("status") not in {"fresh", "stale"}:
        return _unavailable("unverified_source")
    policy = view.get("official_policy") or {}
    low, high = policy.get("lower"), policy.get("upper")
    if (policy.get("status") != "available" or not _number(low) or not _number(high) or low >= high
            or (_time(policy.get("effective_at")) and _time(policy["effective_at"]) > cutoff)):
        low = high = None
    midpoint = (low + high) / 2 if low is not None else None
    bins = []
    for row in meeting.get("bins") or []:
        lo, hi, prob = row.get("target_low"), row.get("target_high"), row.get("probability")
        if not all(_number(v) for v in (lo, hi, prob)) or lo >= hi or not 0 <= prob <= 1:
            return _unavailable("invalid_probability_bins")
        bins.append({"target_low": lo, "target_high": hi, "probability": prob,
                     "change_bp": round(((lo + hi) / 2 - midpoint) * 100, 4) if midpoint is not None else None})
    bins.sort(key=lambda item: item["target_low"])
    if (not isclose(fsum(b["probability"] for b in bins), 1.0, abs_tol=1e-7)
            or any(b["target_high"] > nxt["target_low"] for b, nxt in zip(bins, bins[1:]))):
        return _unavailable("invalid_probability_bins")
    expected = fsum((b["target_low"] + b["target_high"]) / 2 * b["probability"] for b in bins)
    largest = max(b["probability"] for b in bins)
    limit = health.get("allowed_staleness_seconds")
    window_start = _time((view.get("quality_summary") or {}).get("source_window_start"))
    oldest = min(observed, window_start) if window_start else observed
    expires = oldest + timedelta(seconds=limit) if _number(limit) and limit >= 0 else None
    fresh = bool(health["status"] == "fresh" and health.get("actionable") is True
                 and expires and cutoff <= expires)
    return {
        "status": "fresh" if fresh else "stale", "reason": None if fresh else "historical_pricing_only",
        "meeting_date": meeting_date, "source_as_of": observed.isoformat(), "collected_at": received.isoformat(),
        "snapshot_id": view["snapshot_id"], "allowed_staleness_seconds": limit,
        "valid_until": expires.isoformat() if expires else None,
        "target_lower": low, "target_upper": high, "expected_midpoint_pct": round(expected, 6),
        "bins": bins, "modal_bins": [b for b in bins if b["probability"] == largest],
        "source_refs": list(dict.fromkeys(r["source_url"] for r in view.get("source_refs", []) if r.get("source_url"))),
    }


def _scenarios(pricing):
    modes = pricing["modal_bins"]
    base = "市场定价较集中的区间"
    if len(modes) == 1:
        mode = modes[0]
        action = _change_text(mode["change_bp"]) if mode["change_bp"] is not None else "落在"
        base = f'{action}（{_range_text(mode["target_low"], mode["target_high"])}）'
    return [
        {"label": "利率符合预期，指引偏紧", "condition": f"结果符合{base}，但委员预计的后续利率更高或声明强调通胀风险。",
         "gold_channel": "短端利率预期若继续上修，并带动实际收益率和美元同步上升，持有黄金的机会成本与美元计价压力会同时增加。",
         "check": "先对照声明与上次经济预测，再看 2 年期美债、美元和黄金。若收益率回落，鹰派传导尚未得到验证。"},
        {"label": "利率符合预期，指引偏松", "condition": f"结果符合{base}，但点阵图下移或记者会强调增长风险。",
         "gold_channel": "即使当次利率上调，预期中的后续紧缩若消退，实际收益率回落仍可能支持黄金。",
         "check": "核对点阵图中位数变化和官方讲话，再检验美元、实际收益率是否回落。金价独涨不能证实这一渠道。"},
        {"label": "结果高于会前定价", "condition": "公布区间高于会前主要定价，或在市场原本预计维持时意外收紧。",
         "gold_channel": "短端利率上行可能先压制黄金。若紧缩引发避险需求，美元和黄金也可能同时走强。",
         "check": "分别观察声明后与记者会后的走势。若黄金逆美元、实际收益率的压力上行，应保留避险等独立解释。"},
        {"label": "结果低于会前定价", "condition": "公布区间低于会前主要定价，或在市场原本预计加息时维持不变。",
         "gold_channel": "若短端重定价向下且美元走弱，黄金的机会成本可能下降。若通胀风险反推长期实际收益率，支持可能减弱。",
         "check": "区分名义收益率和实际收益率，核对美元与金价是否同一时窗响应。会后首笔价格不足以归因。"},
    ]


def _frozen(premeeting, meeting_date, decision):
    saved = premeeting or {}
    stamp = _time(saved.get("as_of"))
    if (saved.get("phase") != "premeeting" or saved.get("meeting_date") != meeting_date
            or _time(saved.get("decision_at")) != decision or not stamp or stamp >= decision):
        return None
    return saved


def _release(item, due, cutoff):
    if cutoff < due:
        return {"status": "scheduled", "url": item.get("url")}
    retrieved = _time(item.get("fetched_at") or item.get("checked_at") or item.get("retrieved_at"))
    if retrieved and not due <= retrieved <= cutoff:
        return {"status": "pending", "url": item.get("url")}
    return deepcopy(item) if item else {"status": "pending", "url": None}


def _projection_change(releases, meeting_date):
    prior = releases["prior_projections"]
    current = releases["projections"]
    years = [str(y) for y in (int(meeting_date[:4]), int(meeting_date[:4]) + 1)]
    prior_medians = prior.get("medians") or {}
    new_medians = current.get("medians") or {}
    prior_date = prior.get("meeting_date")
    valid_prior = prior.get("status") == "available" and isinstance(prior_date, str) and prior_date < meeting_date
    values = []
    for year in years:
        old = prior_medians.get(year) if valid_prior else None
        new = new_medians.get(year) if current.get("status") == "available" else None
        old = old if _number(old) else None
        new = new if _number(new) else None
        values.append({"year": year, "prior_pct": old, "current_pct": new,
                       "change_bp": round((new - old) * 100, 2) if old is not None and new is not None else None})
    return {"prior_meeting_date": prior_date if valid_prior else None, "years": values,
            "unit": "percent", "difference_unit": "bp"}


def _observed_by(value, cutoff):
    stamp = _time(value)
    if stamp:
        return stamp <= cutoff
    if isinstance(value, str) and len(value) == 10:
        try:
            return date.fromisoformat(value) <= cutoff.astimezone(UTC).date()
        except ValueError:
            pass
    return False


def _reading(row):
    unit = {"percent": "%", "pct": "%", "index": "点", "thousands": "千人",
            "thousands of persons": "千人", "usd/oz": "美元/盎司"}.get(str(row["unit"]).lower(), row["unit"])
    return f'{row["label"]} {row["value"]:g}{unit}（{row["observed_at"]}）'


def _assessment(market, cutoff, phase, pricing, result, releases, projections):
    by_key = {row["key"]: row for row in market.get("observations", [])
              if _number(row.get("value")) and _observed_by(row.get("observed_at"), cutoff)}
    short, real = by_key.get("US02Y"), by_key.get("REAL10Y")
    dollar = by_key.get("DXY") or by_key.get("BROAD_DOLLAR")
    paragraphs = []
    if phase != "premeeting":
        paragraphs.append(result["summary"])
        if phase == "press_conference":
            press = releases["press_conference"]
            paragraphs.append(press.get("summary") if press.get("status") == "available" and press.get("summary")
                              else "记者会已到计划时间，官方可核对的发言文字尚未取得。")
    elif pricing["modal_bins"]:
        positive = sorted((b for b in pricing["bins"] if b["probability"] > 0),
                          key=lambda b: -b["probability"])
        terms = []
        for b in positive[:2]:
            action = _change_text(b["change_bp"]) if b["change_bp"] is not None else _range_text(b["target_low"], b["target_high"])
            terms.append(f'{action} {b["probability"]:.1%}')
        timing = "此前的历史定价" if pricing["status"] == "stale" else "这份会前定价"
        paragraphs.append(f"{timing}中，" + "、".join(terms) + "。判断政策冲击时，要把公布区间与当时已计入价格的区间相比。")
    previous = projections["prior_meeting_date"]
    rolling = [row for row in projections["years"] if row["change_bp"] is not None]
    prior = [row for row in projections["years"] if row["prior_pct"] is not None]
    if rolling:
        moves = "，".join(f'{r["year"]} 年末由 {r["prior_pct"]:g}% 至 {r["current_pct"]:g}%（{r["change_bp"]:+g} 个基点）'
                         for r in rolling)
        paragraphs.append(f"相对 {previous} 的同年份点阵图中位数，{moves}。预测路径上移会强化紧缩预期，下移则相反。仍需用短端市场定价核验。")
    elif phase == "premeeting" and prior:
        anchors = "、".join(f'{r["year"]} 年末 {r["prior_pct"]:g}%' for r in prior)
        paragraphs.append(f"上次经济预测（{previous}）中，政策利率中位数为{anchors}。即使本次决定符合预期，上修后续年份也可能推高实际收益率并压制黄金。下修则可能缓解压力。")
    elif releases["projections"].get("status") == "available" and releases["projections"].get("summary"):
        paragraphs.append(releases["projections"]["summary"] + " 缺少上版同年份的可比中位数。")
    if short or real:
        readings = [_reading(row) for row in (short, real) if row]
        aligned = bool(short and real and short["observed_at"] == real["observed_at"]
                       and short.get("previous_date") and short["previous_date"] == real.get("previous_date")
                       and short["previous_date"] < short["observed_at"]
                       and all(_number(r.get("daily_change")) for r in (short, real)))
        if aligned:
            s, r = short["daily_change"], real["daily_change"]
            price = f"日变动分别为 {s * 100:+.1f}、{r * 100:+.1f} 个基点。"
            if s > 0 and r > 0:
                meaning = "短端和实际收益率同升。若决议后延续，政策预期和持金机会成本会共同施压。"
            elif s < 0 and r < 0:
                meaning = "短端和实际收益率同降。若决议后延续，黄金的机会成本压力有望缓解。"
            elif s * r < 0:
                meaning = "短端和实际收益率方向相反，政策预期与黄金机会成本尚未形成同向验证。"
            else:
                meaning = "至少一项收益率持平，尚无两者同步重定价的证据。"
        else:
            price = ""
            meaning = "短端用于观察政策预期，实际收益率用于衡量持金机会成本。以各自的同口径时间序列验证变化。"
        paragraphs.append("、".join(readings) + "。" + price + meaning)
    if dollar:
        change = dollar.get("daily_change")
        if _number(change) and change != 0:
            reading = ("上行会增加非美元投资者的购金成本" if change > 0 else "回落可缓解非美元投资者的购金成本")
            text = f"日变动 {change:+g} 点。美元{reading}，需看声明公布后该方向能否延续。"
        else:
            text = "这是会前美元背景。单个指数水平无法确认本次决议是否触发美元重定价。" if phase == "premeeting" else "将正式声明后的美元变化与同窗口黄金表现核对。"
        paragraphs.append(_reading(dollar) + "。" + text)
    core = by_key.get("CORE_PCE_MOM") or by_key.get("CORE_CPI_MOM")
    jobs = by_key.get("PAYROLLS")
    growth = by_key.get("GDP_NOW")
    if core or jobs or growth:
        facts = "、".join(_reading(row) for row in (core, jobs, growth) if row)
        if core and jobs and core["value"] > 0 and jobs["value"] < 0:
            reading = "核心价格环比上涨而新增非农为负，两项目标指向不同。看委员更强调控通胀还是缓解就业下行风险。"
        elif core and jobs and core["value"] > 0 and jobs["value"] > 0:
            reading = "对应统计期内核心价格环比上涨，就业净增。快速宽松需要更多通胀降温或就业转弱的证据。"
        else:
            reading = "要判断政策松紧，需看核心通胀和劳动力市场变化能否延续。"
        if growth:
            reading += "GDPNow 是增长跟踪估计，仍需核对正式 GDP 发布。"
        paragraphs.append(facts + "。" + reading)
    if phase != "premeeting":
        for window in market.get("windows", []):
            if window.get("status") == "available" and _number(window.get("change_pct")):
                paragraphs.append(f'{window["label"]}，XAUUSD 同期变动 {window["change_pct"]:+.2f}%。'
                                  "该窗口也可能受其他消息影响，需观察美元和实际利率是否同向验证。")
    return paragraphs or ["本期缺少会前利率定价和同期行情。下文列出不同政策结果下要观察的市场反应。"]


def build_fomc_brief(*, meeting_date: str, decision_at: str, press_at: str, as_of: str,
                     fedwatch: dict, official: dict, market: dict, premeeting: dict | None = None) -> dict:
    decision, press, cutoff = map(_time, (decision_at, press_at, as_of))
    if not decision or not press or not cutoff or press < decision:
        raise ValueError("FOMC research requires zoned decision, press conference and cutoff times in order")
    phase = "premeeting" if cutoff < decision else ("statement" if cutoff < press else "press_conference")
    saved = _frozen(premeeting, meeting_date, decision) if phase != "premeeting" else None
    if phase == "premeeting":
        pricing = _pricing(fedwatch, meeting_date, cutoff)
    elif saved:
        pricing = deepcopy(saved["pricing"])
        expires = _time(pricing.get("valid_until"))
        if pricing["status"] == "fresh" and (not expires or decision > expires):
            pricing.update(status="stale", reason="expired_before_decision")
    else:
        pricing = _unavailable("no_frozen_premeeting_snapshot")

    releases = {key: _release(official.get(key) or {}, due, cutoff)
                for key, due in (("statement", decision), ("projections", decision), ("press_conference", press))}
    prior = ((saved or {}).get("official") or {}).get("prior_projections") or {}
    if prior.get("status") != "available":
        prior = official.get("prior_projections") or {}
    prior_fetched = _time(prior.get("fetched_at") or prior.get("checked_at"))
    releases["prior_projections"] = deepcopy(prior) if prior and (not prior_fetched or prior_fetched <= cutoff) else {"status": "unavailable"}
    projections = _projection_change(releases, meeting_date)
    statement = releases["statement"]
    low, high = statement.get("target_lower"), statement.get("target_upper")
    verified = (statement.get("status") == "available" and _number(low) and _number(high) and low < high)
    surprise = None
    matched_probability = None
    result_summary = "等待美联储本次正式声明及目标区间。"
    if verified:
        result_summary = f"本次公布的目标区间为 {_range_text(low, high)}。"
        if pricing["status"] == "fresh":
            surprise = round(100 * ((low + high) / 2 - pricing["expected_midpoint_pct"]), 3)
            matched = next((b for b in pricing["bins"] if b["target_low"] == low and b["target_high"] == high), None)
            if matched is not None:
                matched_probability = matched["probability"]
                result_summary += f"会前分布为这一区间定价 {matched_probability:.1%}。"
            result_summary += f"实际中点减去会前概率加权中点为 {surprise:+g} 个基点。"
        else:
            result_summary += "缺少决议时仍有效的会前定价，无法量化预期差。"
    if phase == "premeeting":
        modes = pricing["modal_bins"]
        if len(modes) == 1:
            b = modes[0]
            label = "历史快照" if pricing["status"] == "stale" else "会前快照"
            action = _change_text(b["change_bp"]) + "至" if b["change_bp"] not in {None, 0} else ""
            headline = (f'{label}中，{action}{_range_text(b["target_low"], b["target_high"])} 占 {b["probability"]:.1%}。'
                        "若结果落在该区间，黄金的下一项变量是点阵图和记者会如何改变后续利率预期。")
        else:
            headline = "会前尚无单一可用的主定价区间。将本次利率决定、后续利率路径和发布后的市场反应分开核验。"
    else:
        headline = result_summary
    result = {"status": "available" if verified else ("scheduled" if phase == "premeeting" else "unconfirmed"),
              "target_lower": low if verified else None, "target_upper": high if verified else None,
              "surprise_bp": surprise, "matched_bin_probability": matched_probability, "summary": result_summary}
    return {
        "meeting_date": meeting_date, "decision_at": decision_at, "press_at": press_at, "as_of": as_of,
        "phase": phase, "headline": headline, "pricing": pricing,
        "premeeting_as_of": as_of if phase == "premeeting" else (saved["as_of"] if saved else None),
        "scenarios": deepcopy(saved["scenarios"]) if saved else _scenarios(pricing),
        "watch_points": [
            "声明看实际目标区间和投票分歧。高概率结果本身能提供的新增信息有限，过期概率只供历史对照。",
            "点阵图看今明两年政策利率中位数，并与上一版同一日历年的预测比较。委员预测不是委员会承诺。",
            "记者会看通胀、就业与后续紧缩的条件表述。把声明至记者会前、记者会开始后分作两个窗口，核对美国 2 年期收益率、美元和 XAUUSD。",
            "10 年期实际收益率提供黄金机会成本背景。只有日频观测时保留观测日，不能把日变化写成 30 分钟市场反应。",
        ],
        "assessment": _assessment(market, cutoff, phase, pricing, result, releases, projections),
        "projection_comparison": projections,
        "result": result, "official": releases, "market": deepcopy(market),
    }
