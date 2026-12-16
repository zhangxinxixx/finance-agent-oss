"""Point-in-time liquidity calculations. No netting of policy plans, actual stocks or market prices."""

from calendar import month_name, monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal

from apps.parsers.research.policy_liquidity import ET
from apps.parsers.research.treasury_calendar import settlement_windows


def difference(current, previous, scale=1):
    if current is None or previous is None:
        return None
    return str((Decimal(current) - Decimal(previous)) * scale)


def funding_distribution(sofr, effr, iorb):
    rows = {}
    for dt in sorted(sofr.keys() | effr.keys()):
        repo, fed, interest = sofr.get(dt, {}), effr.get(dt, {}), iorb.get(dt)
        rows[dt] = dict(
            **repo,
            iorb_pct=interest,
            effr_pct=fed.get("rate_pct"),
            median_bp=difference(repo.get("rate_pct"), interest, 100),
            tail_bp=difference(repo.get("p99_pct"), interest, 100),
            iqr_bp=difference(repo.get("p75_pct"), repo.get("p25_pct"), 100),
            effr_bp=difference(fed.get("rate_pct"), interest, 100),
        )
    return rows


def comparison(rows, fields, day, *, max_age=4):
    """Use an exact seven-calendar-day baseline, never an adjacent row or a synthetic zero."""
    if not rows:
        return None
    dt = max(rows)
    observed = date.fromisoformat(dt)
    if observed > day:
        raise ValueError("future liquidity observation")
    base = str(observed - timedelta(days=7))
    prev = rows.get(base, {})
    current = {k: rows[dt].get(k) for k in fields}
    delta = {k: difference(v, prev.get(k), 100 if k.endswith("_pct") else 1) for k, v in current.items()}
    return dict(
        date=dt,
        current=current,
        previous_date=base if prev else None,
        previous={k: prev.get(k) for k in fields},
        change=delta,
        stale=(day - observed).days > max_age,
    )


def _funding_views(sources, series, day, gaps):
    rates = funding_distribution(sources.get("sofr", {}), sources.get("overnight", {}), series.get("IORB", {}))
    srp = sources.get("srf_allot", {})
    complete = {dt: r for dt, r in srp.items() if r["accepted_bn"] is not None}
    history = {dt: dict(**r, srp_bn=srp.get(dt, {}).get("accepted_bn")) for dt, r in rates.items()}
    views = {}

    def add(key, rows, fields, age=4):
        row = comparison(rows, fields.split(), day, max_age=age)
        if row:
            views[key] = row
            if row["stale"]:
                gaps.append(dict(source=key, date=row["date"], reason="stale"))
            if any(v is None for v in row["current"].values()):
                gaps.append(dict(source=key, date=row["date"], reason="missing_same_day_input"))
            if not row["previous_date"] or any(v is None for v in row["previous"].values()):
                gaps.append(dict(source=key, date=row["date"], reason="missing_exact_week_baseline"))
        else:
            gaps.append(dict(source=key, reason="no_observation"))

    add(
        "sofr",
        {dt: rates[dt] for dt in sources.get("sofr", {})},
        "rate_pct p1_pct p25_pct p75_pct p99_pct volume_bn iorb_pct median_bp tail_bp iqr_bp",
    )
    add("effr", {dt: rates[dt] for dt in sources.get("overnight", {})}, "effr_pct iorb_pct effr_bp")
    add("srp", complete, "accepted_bn")
    add("soma", sources.get("soma", {}), "bills_bn total_bn", 8)
    add("acm", sources.get("acmfile", {}), "fitted_pct premium_pct risk_neutral_pct")
    for key, code in (
        ("tga", "tga_daily"),
        ("reserves", "WRESBAL"),
        ("tga_average", "WTREGEN"),
        ("on_rrp", "RRPONTSYD"),
        ("hy", "BAMLH0A0HYM2"),
        ("nominal", "DGS10"),
        ("real", "DFII10"),
    ):
        data = sources.get(code, {}) if key == "tga" else series.get(code, {})
        field = "level_pct" if key in {"hy", "nominal", "real"} else "level_bn"
        add(key, {dt: {field: v} for dt, v in data.items()}, field, 7 if key in {"reserves", "tga_average"} else 4)
    partial = []
    for dt, r in srp.items():
        if r["accepted_bn"] is None:
            if dt == str(day):
                partial.append(dict(date=dt, **r))
            else:
                gaps.append(dict(source="srf_allot", date=dt, reason="incomplete_day"))
    return views, history, partial


def _purchase_plan(sources, day, gaps):
    plans = sources.get("rmp")
    if not plans:
        return None
    current = plans[0]
    previous = plans[1] if len(plans) == 2 else {}
    stale = current["end"] < str(day)
    if stale:
        gaps.append(dict(source="rmp", reason="expired_plan"))
    schedule = sources.get("sched", [])
    rows = []
    for op in schedule:
        matched = [
            r
            for r in sources.get("tsyops", [])
            if r["operation"] == op["operation"]
            and r["settlement"] == op["settlement"]
            and r["kind"] == "Outright Bill Purchase"
        ]
        pending = op["operation"] >= str(day)
        accepted, identity = None, None
        unique = sum(x["operation"] == op["operation"] for x in schedule) == 1
        if unique and len(matched) == 1 and Decimal(matched[0]["accepted_bn"]) <= Decimal(op["max_bn"]):
            accepted, identity = matched[0]["accepted_bn"], matched[0]["id"]
        elif matched or not pending:
            gaps.append(dict(source="tsyops", date=op["operation"], reason="no_unique_matching_result"))
        rows.append(dict(**op, operation_id=identity, accepted_bn=accepted))
    return dict(
        current=current,
        previous=previous or None,
        stale=stale,
        change={k: difference(current[k], previous.get(k)) for k in ("rmp_bn", "reinvest_bn")},
        schedule=rows,
        max_total_bn=str(sum(Decimal(r["max_bn"]) for r in rows)) if rows else None,
    )


def _quarter_end(quarter):
    year, number = map(int, quarter.split("Q"))
    month = number * 3
    return date(year, month, monthrange(year, month)[1])


def _treasury(sources, views, day, gaps):
    result = dict(
        windows=settlement_windows(sources.get("auctionplan", []), sources.get("direct", []), sources.get("mspd", [])),
        buybacks=sources.get("buyplan", []),
        dealer=sources.get("auctioned", []),
    )
    for w in result["windows"]:
        if w["announced"] and w["ex_soma_net_face_bn"] is None:
            gaps.append(dict(source="settlement", date=w["date"], reason="incomplete_or_unreconciled_announcement"))
    if "borrowing" not in sources:
        return result
    qra = sources["borrowing"]
    a, b = qra["quarters"]
    prior = sources.get("prior_borrowing")
    old = None
    if prior:
        if prior["quarters"][1]["quarter"] == a["quarter"] and datetime.fromisoformat(
            prior["published_at"]
        ) < datetime.fromisoformat(qra["published_at"]):
            old = prior["quarters"][1]["net_borrowing_bn"]
        else:
            gaps.append(dict(source="prior_borrowing", reason="non_comparable_quarter"))
    x, y = a["net_borrowing_bn"], b["net_borrowing_bn"]
    difference_bn = difference(y, x)
    stale = day > _quarter_end(b["quarter"])
    if stale:
        gaps.append(dict(source="borrowing", reason="expired_projection"))
    result["qra"] = dict(
        **qra,
        old_bn=old,
        revision_bn=difference(x, old),
        increase_bn=difference_bn,
        growth_pct=str(Decimal(difference_bn) * 100 / Decimal(x)) if Decimal(x) > 0 else None,
        stale=stale,
    )
    path = sources.get("refund")
    if path:
        if (
            Decimal(path["anchor_bn"]) != Decimal(a["tga_target_bn"])
            or path["anchor_month"] != month_name[_quarter_end(a["quarter"]).month]
            or abs((datetime.fromisoformat(path["published_at"]) - datetime.fromisoformat(qra["published_at"])).days)
            > 7
        ):
            gaps.append(dict(source="refund", reason="QRA_and_cash_path_inconsistent"))
        else:
            result["path"] = dict(**path, vs_anchor_bn=difference(path["peak_bn"], a["tga_target_bn"]))
    tga = views.get("tga")
    target = next((r for r in (a, b) if _quarter_end(r["quarter"]) >= day), None)
    if target and tga and not tga["stale"]:
        result["next_target"] = dict(
            date=str(_quarter_end(target["quarter"])),
            amount_bn=target["tga_target_bn"],
            gap_bn=difference(target["tga_target_bn"], tga["current"]["level_bn"]),
        )
    return result


def _signal(views):
    """A comparison only, with no automatic crisis classification."""
    keys = [("sofr", "median_bp"), ("sofr", "tail_bp"), ("srp", "accepted_bn"), ("reserves", "level_bn")]
    if any(key not in views or views[key]["stale"] or views[key]["change"][field] is None for key, field in keys):
        return "unavailable"
    # SOFR is published the next business day. By then the effective day's two
    # SRP results should be available. An earlier complete day cannot stand in.
    if views["srp"]["date"] < views["sofr"]["date"]:
        return "unavailable"
    median, tail, repo, reserves = [Decimal(views[k]["change"][f]) for k, f in keys]
    if median <= 0 and tail < 0 and repo <= 0 and reserves > 0:
        return "easing"
    if median > 0 and tail > 0 and repo > 0 and reserves < 0:
        return "tightening"
    return "mixed"


def monitor(sources, series, day, gaps):
    views, history, partial = _funding_views(sources, series, day, gaps)
    plan = _purchase_plan(sources, day, gaps)
    treasury = _treasury(sources, views, day, gaps)
    rde = sources.get("rde_csv")
    if rde:
        released = datetime.fromisoformat(rde["published_at"]).astimezone(ET).date()
        rde = dict(**rde, stale=(day - released).days > 45)
        if rde["stale"]:
            gaps.append(dict(source="rde_csv", reason="stale"))
    core = bool(views.get("sofr") or plan or treasury.get("qra"))
    return dict(
        views=views,
        funding_history=history,
        intraday_repo=partial,
        plan=plan,
        treasury=treasury,
        rde=rde,
        direction=_signal(views),
        status=("PARTIAL" if gaps else "SUCCESS") if core else "UNAVAILABLE",
        gaps=gaps,
        publish_allowed=False,
        execution_ready=False,
    )
