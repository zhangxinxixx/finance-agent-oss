"""Evidence-driven diagnosis for research only. No trading, publishing or policy-state transitions."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from apps.features.research.market_risk import build_risk_metrics
from apps.features.research.market_risk_releases import build_risk_releases

CORE = ("DGS10", "DFII10", "BAMLH0A0HYM2", "SOFR_IORB", "WRESBAL")
_WEEKLY_READINGS = {
    "DGS2": ("短端利率走低", "短端利率走高"),
    "DGS10": ("名义折现率回落", "名义折现率上升"),
    "DFII10": ("持金机会成本下降", "持金机会成本上升"),
    "T10YIE": ("通胀补偿下降", "通胀补偿抬升"),
    "10Y2Y": ("曲线趋平", "曲线趋陡"),
    "BAMLH0A0HYM2": ("高收益信用补偿下降", "高收益信用压力升高"),
    "BAMLC0A0CM": ("投资级信用补偿下降", "投资级信用利差走阔"),
    "SOFR_IORB": ("隔夜融资溢价回落", "隔夜融资溢价上升"),
    "WRESBAL": ("准备金缓冲减少", "准备金缓冲增加"),
    "WTREGEN": ("财政账户释放资金", "财政账户吸收资金"),
    "H41_REPO": ("联储回购资产下降", "联储回购资产增加"),
    "H41_PRIMARY": ("一级信贷使用下降", "一级信贷使用增加"),
    "VIXCLS": ("隐含波动率回落", "隐含波动率上升"),
    "ICSA": ("新增申请减少", "新增申请增加"),
    "CCSA": ("续请人数下降", "续请人数回升"),
}


def _joint(a, b):
    return (
        a["status"] == b["status"] == "available"
        and a["date"] == b["date"]
        and a["week_date"] is not None
        and a["week_date"] == b["week_date"]
        and a["week_change"] is not None
        and b["week_change"] is not None
    )


def _diagnosis(metrics):
    hy, ig = metrics["BAMLH0A0HYM2"], metrics["BAMLC0A0CM"]
    funding, reserves = metrics["SOFR_IORB"], metrics["WRESBAL"]
    credit = liquidity = "unavailable"
    if _joint(hy, ig):
        changes = [Decimal(row["week_change"]) for row in (hy, ig)]
        credit = "wider" if min(changes) > 0 else "narrower" if max(changes) < 0 else "mixed"
    if (
        all(row["status"] == "available" and row["week_change"] is not None for row in (funding, reserves))
        and abs((date.fromisoformat(funding["date"]) - date.fromisoformat(reserves["date"])).days) <= 3
    ):
        spread, flow = Decimal(funding["week_change"]), Decimal(reserves["week_change"])
        liquidity = "mixed"
        if spread < 0 and flow > 0:
            liquidity = "easing"
        if spread > 0 and flow < 0:
            liquidity = "tightening"
    return dict(credit=credit, funding=liquidity)


def _spot_checks(series, day):
    # Each comparison uses observations on one date. Delayed data never supplies a different day's leg.
    pairs = {
        "2Y_3M": ("DGS2", "DGS3MO"),
        "30Y_10Y": ("DGS30", "DGS10"),
        "EFFR_IORB": ("EFFR", "IORB"),
    }
    result = {}
    for symbol, (left, right) in pairs.items():
        a, b = series.get(left, {}), series.get(right, {})
        latest = max((t for t in a.keys() & b.keys() if str(day - timedelta(days=4)) <= t <= str(day)), default=None)
        if latest:
            result[symbol] = dict(
                date=latest,
                value=str((Decimal(a[latest]) - Decimal(b[latest])) * 100),
                unit="bp",
                symbols=[left, right],
            )
    return result


def _special(packet, day, releases):
    series = packet["series"]
    rows = {}
    projection = next((r for r in packet.get("policy", []) if r.get("median_pct_by_round")), None)
    if projection:
        periods = projection["median_pct_by_round"].get("Federal funds rate", {})
        year = str(day.year + 1)
        current = periods.get("current", {}).get(year)
        if current is not None and 0 <= (day - date.fromisoformat(projection["period"])).days <= 110:
            previous = [(k, v[year]) for k, v in periods.items() if k != "current" and year in v]
            rows["SEP"] = dict(
                date=projection["period"],
                year=year,
                value=str(current),
                prior=str(previous[0][1]) if len(previous) == 1 else None,
            )
    odds = packet.get("fedwatch")
    if odds and all(releases[f"FED_{side}"]["status"] == "available" for side in ("LOWER", "UPPER")):
        bounds = [Decimal(releases[k]["value"]) for k in ("FED_LOWER", "FED_UPPER")]
        if bounds == list(map(Decimal, odds["target"])) and 0 <= Decimal(odds["probability"]) <= 1:
            rows["FEDWATCH"] = dict(
                date=odds["as_of"], meeting=odds["meeting"], value=str(Decimal(odds["probability"]) * 100)
            )
    current = series.get("NET_INTEREST", {})
    prior = series.get("PRIOR_NET_INTEREST", {})
    at = max(current, default=None)
    if at and str(day - timedelta(days=62)) <= at <= str(day) and at in prior:
        value, base = Decimal(current[at]), Decimal(prior[at])
        rows["INTEREST"] = dict(
            date=at, value=str(value), prior=str(base), yoy_pct=str((value / base - 1) * 100) if base > 0 else None
        )
    if all(str(day) in series.get(k, {}) for k in ("QQQ_PE", "SOXX_PE")):
        rows["PE"] = dict(
            date=str(day),
            value=series["QQQ_PE"][str(day)],
            soxx=series["SOXX_PE"][str(day)],
            retrieved_at=max(
                datetime.fromisoformat(packet["sources"][k][0]["retrieved_at"]) for k in ("QQQ_PE", "SOXX_PE")
            ).isoformat(),
        )
    return rows


def study(packet):
    day = date.fromisoformat(packet["trade_date"])
    data = packet["series"]
    result = build_risk_metrics(data, week_end=day)
    metrics = result["metrics"]
    releases = build_risk_releases(data, week_end=day)
    extra = _special(packet, day, releases)
    view = _diagnosis(metrics)
    readings = {}
    for key, (down, up) in _WEEKLY_READINGS.items():
        metric = metrics[key]
        if metric["status"] == "available" and metric["week_change"] is not None:
            change = Decimal(metric["week_change"])
            readings[key] = up if change > 0 else down if change < 0 else "周度持平"
    missing = [k for k, v in {**metrics, **releases}.items() if v["status"] == "unavailable"]
    missing.extend(key for key in ("SEP", "FEDWATCH", "INTEREST", "PE") if key not in extra)
    stale = [k for k, v in {**metrics, **releases}.items() if v["status"] == "stale"]
    core = [k for k in CORE if metrics[k]["status"] != "available" or metrics[k]["week_change"] is None]
    incomplete = (
        missing
        or stale
        or packet["gaps"]
        or "unavailable" in view.values()
        or packet["capex"]["status"] != "available"
        or not packet["notes"]
    )
    status = "UNAVAILABLE" if core else "PARTIAL" if incomplete else "SUCCESS"
    return dict(
        **result,
        releases=releases,
        special=extra,
        checks=_spot_checks(data, day),
        diagnosis=view,
        readings=readings,
        quality=dict(status=status, missing=missing, stale=stale, core_gaps=core, source_gaps=packet["gaps"]),
        publish_allowed=False,
        execution_ready=False,
    )
