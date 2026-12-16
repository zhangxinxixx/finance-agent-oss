"""Close gaps between weekday macro collections and the Sunday research cutoff."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from apps.collectors.bls.employment import collect_bls_employment
from apps.collectors.etf.official_gld import collect_official_gld
from apps.collectors.fred.collector import collect_fred_series
from apps.collectors.positioning.collector import collect_positioning_cot, collect_positioning_cot_combined
from apps.collectors.treasury.rates import TREASURY_RATE_SYMBOLS, collect_treasury_rate_curves
from apps.features.macro.inflation import SERIES as INFLATION_SERIES
from apps.worker.fedwatch import refresh_fedwatch
from apps.worker.pipelines.macro import persist_macro_points

_NY = ZoneInfo("America/New_York")
_RELEASES = {
    "consumer price index": (
        "CPIAUCSL",
        "CPIAUCNS",
        "CPILFESL",
        "CPILFENS",
        "CPIENGSL",
        "CPIUFDSL",
        "CUSR0000SAH1",
        "CUSR0000SASLE",
        "CUSR0000SACL1E",
        "CUSR0000SEHA",
        "CUSR0000SEHC",
    ),
    "producer price index": ("PPIFIS",),
    "personal income and outlays": ("PCEPI", "PCEPILFE"),
}
_EMPLOYMENT = ("CES0000000001", "CES0500000003", "LNS11300000", "LNS14000000")


def missing_sources(known, pricing, close, calendar):
    """These dates prompt one read, never assert that the provider owes a release on a holiday."""
    friday = close.astimezone(_NY).date()

    def older(key, days):
        latest = known.get(key)
        return not latest or date.fromisoformat(latest["history"][0]["date"]) < friday - timedelta(days=days)

    plan = {}
    if symbols := tuple(key for key in TREASURY_RATE_SYMBOLS if older(key, 0)):
        plan["treasury_rates"] = symbols
    lags = dict(T10YIE=0, T5YIE=0, T5YIFR=0, RRPONTSYD=0, SOFR=1, EFFR=1, BAMLH0A0HYM2=1, WALCL=2, WTREGEN=2, WRESBAL=2)
    fred = {key for key, lag in lags.items() if older(key, lag)}
    for event in calendar:
        published = datetime.fromisoformat(event["at"])
        if not close - timedelta(days=5) < published <= close:
            continue
        title = event["title"].lower()
        for topic, symbols in _RELEASES.items():
            if topic in title:
                fred.update(
                    k
                    for k in symbols
                    if k not in known or datetime.fromisoformat(known[k]["history"][0]["retrieved_at"]) < published
                )
        if "employment situation" in title or "nonfarm payrolls" in title:
            if any(
                k not in known or datetime.fromisoformat(known[k]["history"][0]["retrieved_at"]) < published
                for k in _EMPLOYMENT
            ):
                plan["bls"] = _EMPLOYMENT
    if fred:
        plan["fred"] = tuple(sorted(fred))
    if older("GLD_shares_outstanding", 0) or older("GLD_gold_holdings_tonnes", 1):
        plan["gld"] = ("GLD_shares_outstanding", "GLD_gold_holdings_tonnes")
    for prefix in ("COT_GOLD", "COT_GOLD_combined"):
        required = tuple(f"{prefix}_{k}" for k in ("mm_long", "mm_short", "mm_net", "open_interest"))
        if any(older(key, 3) for key in required):
            plan[prefix] = required
    if not pricing or datetime.fromisoformat(pricing["as_of"]) < close:
        plan["fedwatch"] = ()
    return plan


def _macro_source(session, root, source, keys, run_id, day):
    inputs = dict(storage_root=root, retrieved_date=str(datetime.now(UTC).date()))
    if source == "treasury_rates":
        result = collect_treasury_rate_curves(**inputs, symbols=keys, include_history=True)
    elif source == "fred":
        result = collect_fred_series(**inputs, symbols=keys)
    elif source == "bls":
        result = collect_bls_employment(**inputs, series_ids=keys)
    else:
        collect = {
            "gld": collect_official_gld,
            "COT_GOLD": collect_positioning_cot,
            "COT_GOLD_combined": collect_positioning_cot_combined,
        }[source]
        result = collect(**inputs)
    # The GLD file contains its entire history. Keep the original document, but
    # load just the dated observations used in this comparison. Inflation needs
    # the same vintage's prior-year level, and the labour series need prior months.
    selected = set(keys)
    if source == "COT_GOLD":
        selected.update(("COT_GOLD_other_long", "COT_GOLD_other_short"))
    points = []
    for point in result.points:
        if point.symbol not in selected:
            continue
        history = 450 if point.symbol in INFLATION_SERIES else 93 if source == "bls" else 7
        if day - timedelta(days=history) <= date.fromisoformat(point.date) <= day:
            points.append(point)
    if not points:
        return dict(status="unavailable", missing=list(keys))
    loaded, _ = persist_macro_points(
        session, storage_root=root, all_points=points, all_refs=result.source_refs, run_id=run_id
    )
    ingestion = session.info["macro_warehouse_ingestion"]
    if (
        loaded != len(points)
        or ingestion["status"] != "loaded"
        or not ingestion["raw_ready"]
        or ingestion.get("rejected")
        or ingestion["raw_blocked"]
    ):
        raise ValueError("weekly source load incomplete")
    missing = sorted(set(keys) - {p.symbol for p in points})
    return dict(
        status="partial" if missing else "loaded", loaded=loaded, missing=missing, batches=ingestion["load_batch_ids"]
    )


def refresh_missing(db, root, plan, run_id, gaps, day):
    """The job owns the transaction. Roll back a rejected source without losing independent ones."""
    receipts = {}
    for source, keys in plan.items():
        try:
            with db.begin_nested():
                if source == "fedwatch":
                    result = refresh_fedwatch(db, storage_root=root, run_id=run_id)
                    receipts[source] = dict(status=result["warehouse"]["status"])
                else:
                    receipts[source] = _macro_source(db, root, source, keys, run_id, day)
        except (ValueError, RuntimeError, OSError) as exc:
            receipts[source] = dict(status="failed", error=type(exc).__name__)
        if receipts[source]["status"] not in {"loaded", "not_due"}:
            gaps.append(
                dict(source=source, reason=receipts[source]["status"], symbols=receipts[source].get("missing", keys))
            )
    return receipts
