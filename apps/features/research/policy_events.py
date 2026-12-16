"""Event identities survive unchanged polls. Market reactions are descriptive, never causal."""

from datetime import date, datetime, timedelta

from apps.features.research.policy_liquidity import difference
from apps.llm.audit import canonical_sha256
from apps.parsers.research.policy_liquidity import ET


def _reaction(anchor, series, history, today):
    # Use exact adjacent weekdays. If a holiday or an unavailable release intervenes, leave the pair blank.
    before, after = anchor - timedelta(days=1), anchor + timedelta(days=1)
    while before.weekday() > 4:
        before -= timedelta(days=1)
    while after.weekday() > 4:
        after += timedelta(days=1)
    points = {}
    if after <= today:
        for key in ("DGS10", "DFII10", "BAMLH0A0HYM2", "median_bp", "tail_bp"):
            values = series.get(key) if key in series else {dt: row.get(key) for dt, row in history.items()}
            x, y = values.get(str(before)), values.get(str(after))
            if x is not None and y is not None:
                points[key] = difference(y, x, 1 if key.endswith("_bp") else 100)
    status = "observed" if points else "pending" if after >= today else "no_pair"
    return dict(anchor=str(anchor), before=str(before), after=str(after), change_bp=points, status=status)


def _compare(current, previous):
    return {
        k: difference(v, previous.get(k))
        for k, v in current.items()
        if k.endswith(("_bn", "_bp")) and not isinstance(v, dict)
    }


_METRICS = {
    "sofr": ("sofr", "回购成本及尾部溢价影响杠杆融资，结合常备回购用量复核。"),
    "effr": ("overnight", "跟踪无担保利率相对准备金利率的位置。"),
    "srp": ("srf_allot", "央行隔夜融资承接资金需求，区分单场成交与连续使用。"),
    "acm": ("acmfile", "将模型拟合利率拆成风险中性收益率和期限溢价，核对实际利率。"),
    "tga": ("tga_daily", "财政现金积累可能回笼流动性，结合准备金和逆回购验证。"),
    "soma": ("soma", "核对持仓变动与购债结算时间，避免将计划当成扩表。"),
}


def policy_events(report, sources, inputs, previous=None):
    refs = inputs["manifest"]["receipts"]
    day = date.fromisoformat(inputs["manifest"]["day"])
    prior = (previous or {}).get("event_heads", {})
    heads, events = dict(prior), []

    def record(
        key, source, effective, current, impact, *, previous=None, delta=None, published=None, anchor=None, stale=False
    ):
        identity = f"{key}/{effective}"
        version = canonical_sha256(dict(event=identity, current=current, published=published))
        old = prior.get(key)
        same = bool(old and old["version"] == version)
        updated = bool(old and old["identity"] == identity and not same)
        seen = old["first_seen_at"] if same else refs[source]["retrieved_at"]
        item = dict(
            identity=identity,
            key=key,
            version=version,
            source=source,
            published_at=published,
            first_seen_at=seen,
            effective=effective,
            current=current,
            previous=previous,
            change=delta,
            expected_transmission=impact,
            stale=stale,
            change_kind="unchanged" if same else "revision" if updated else "new" if old else "initial",
            prior_version=old["version"] if old and not same else None,
            review_required=not stale and (updated or (not same and key in {"rmp", "qra", "tga_path"})),
            feedback=_reaction(anchor, inputs["warehouse"]["series"], report["funding_history"], day)
            if anchor
            else None,
        )
        heads[key] = dict(identity=identity, version=version, first_seen_at=seen)
        events.append(item)

    plan, treasury, rde = report["plan"], report["treasury"], report["rde"]
    if plan:
        op = plan["schedule"][0] if plan["schedule"] else None
        record(
            "rmp",
            "rmp",
            plan["current"]["start"],
            plan["current"],
            "增量购债可能补充准备金，再投资维持持仓。首笔结算后复核资金利差。",
            previous=plan["previous"],
            delta=plan["change"],
            stale=plan["stale"],
            anchor=date.fromisoformat(op["settlement"]) if op else None,
        )
        for row in plan["schedule"]:
            key = f"purchase/{row['operation']}/{row['segment']}"
            record(
                key,
                "tsyops" if row["operation_id"] else "sched",
                row["operation"],
                row,
                "操作上限和实际接受额分开记录，结算后再核验持仓。",
                anchor=date.fromisoformat(row["settlement"]),
            )
    if qra := treasury.get("qra"):
        a, b = qra["quarters"]
        record(
            "qra",
            "borrowing",
            a["quarter"],
            {"current_quarter": a, "next_quarter": b},
            "净融资与现金目标增加可能提高市场吸收压力，检查拍卖、期限溢价和结算。",
            previous=dict(quarter=a["quarter"], net_borrowing_bn=qra["old_bn"]),
            delta={k: qra[k] for k in ("revision_bn", "increase_bn", "growth_pct")},
            published=qra["published_at"],
            anchor=datetime.fromisoformat(qra["published_at"]).astimezone(ET).date(),
            stale=qra["stale"],
        )
        if path := treasury.get("path"):
            record(
                "tga_path",
                "refund",
                a["quarter"],
                path,
                "留意财政备付前的回笼及大额支出后的回流。",
                previous=dict(target_bn=a["tga_target_bn"]),
                delta=dict(peak_vs_target_bn=path["vs_anchor_bn"]),
                published=path["published_at"],
                anchor=datetime.fromisoformat(path["published_at"]).astimezone(ET).date(),
                stale=qra["stale"],
            )
    for w in treasury["windows"]:
        if w["announced"]:
            record(
                f"settlement/{w['date']}",
                "direct",
                w["date"],
                w,
                "对照发行、到期与 SOMA 续作，面额差仅标记待核验的供给窗口。",
                anchor=date.fromisoformat(w["date"]),
            )
    if rde:
        current = rde["estimates"][-1]
        last = rde["estimates"][-2] if len(rde["estimates"]) > 1 else {}
        record(
            "rde",
            "rde_csv",
            current["date"],
            current,
            "估计区间是否跨零有助于辨别准备金稀缺程度。",
            previous=last or None,
            delta=_compare(current, last),
            published=rde["published_at"],
            stale=rde["stale"],
        )
    for key, (source, text) in _METRICS.items():
        v = report["views"].get(key)
        if v:
            record(
                key, source, v["date"], v["current"], text, previous=v["previous"], delta=v["change"], stale=v["stale"]
            )
    for item in report["intraday_repo"]:
        for slot, row in item["windows"].items():
            record(
                f"srp/{slot}",
                "srf_allot",
                item["date"],
                row,
                "单场结果，等另一场公布后再合计。",
                published=row["updated_at"],
            )

    # Follow the last scheduled Treasury settlements after they leave the future calendar.
    tracked = {
        e["key"]: e
        for e in (previous or {}).get("events", [])
        if e["key"].startswith("settlement/") and str(day - timedelta(days=7)) <= e["effective"] < str(day)
    }
    for entry in tracked.values():
        feedback = _reaction(
            date.fromisoformat(entry["effective"]), inputs["warehouse"]["series"], report["funding_history"], day
        )
        events.append({**entry, "change_kind": "follow_up", "feedback": feedback})
    return events, {
        key: head
        for key, head in heads.items()
        if not key.startswith(("settlement/", "purchase/"))
        or head["identity"].split("/")[-1] >= str(day - timedelta(days=45))
    }
