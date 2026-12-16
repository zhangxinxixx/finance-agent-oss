"""Freeze matched gold/factor changes from the local warehouse for a new research edition."""

from datetime import UTC, datetime, timedelta
from math import isfinite

from sqlalchemy import inspect

from apps.features.market_data.canonical_candles import is_xauusd_compatible_row
from apps.features.research.chart_windows import build_chart_windows
from apps.features.research.factor_response import bound_factor_study, compare_factor, study_digest
from database.models.warehouse import CandleFact, MacroFact
from database.queries.warehouse_read import list_completed_warehouse_candles, list_warehouse_macro_observations


# Unit of a change, not the level. Source and symbol name one economic series each.
SERIES = (
    ("DXY", "美元指数 DXY", "美元", "%", "yahoo_finance_dx_y_nyb", "DX-Y.NYB"),
    ("USD_BROAD", "美联储广义美元指数", "美元", "%", "fred", "DTWEXBGS"),
    ("REAL10Y", "10年实际收益率", "利率", "bp", "treasury_rates", "DFII10"),
    ("US10Y", "10年名义收益率", "利率", "bp", "treasury_rates", "DGS10"),
    ("US02Y", "2年名义收益率", "利率", "bp", "treasury_rates", "DGS2"),
    ("VIX", "VIX 波动率指数", "风险偏好", "点", "fred", "VIXCLS"),
    ("HY_OAS", "美国高收益债信用利差", "信用", "bp", "fred", "BAMLH0A0HYM2"),
    ("SOFR_IORB", "SOFR 与准备金利率之差", "融资", "bp", "fred", "SOFR-IORB"),
    ("WTI", "WTI 现货", "能源", "%", "fred", "DCOILWTICO"),
    ("GLD", "SPDR GLD 黄金持仓", "资金", "吨", "spdr_gld", "GLD_gold_holdings_tonnes"),
)
_QUALITIES = {None, "accepted", "available", "valid", "success", "ok", "accepted_fallback"}
_LEVEL_UNITS = {"VIXCLS": {"index", "points"}, "DTWEXBGS": {"index", "points"},
                "DCOILWTICO": {"usd/bbl", "usd/barrel"}, "GLD_gold_holdings_tonnes": {"tonnes", "metric_tonnes"}}


def _daily_candles(db, asset, source, symbol, cutoff, start):
    rows = list_completed_warehouse_candles(
        db, asset=asset, timeframe="1d", bar_duration=timedelta(days=1), source=source,
        start_time=start, as_of=cutoff, limit=150, require_loaded_by_cutoff=True,
    )
    values, proof = {}, []
    for row in rows:
        ref = row.source_ref or {}
        if ref.get("provider_symbol") != symbol or ref.get("quality_status") not in _QUALITIES:
            continue
        if asset == "XAUUSD" and not is_xauusd_compatible_row(row):
            continue
        if asset == "DXY" and ref.get("instrument_type") != "index":
            continue
        retrieved = ref.get("retrieved_at")
        if not isinstance(retrieved, datetime):
            continue
        if not row.open_time + timedelta(days=1) <= retrieved <= cutoff:
            continue
        if not row.raw_path or not isfinite(row.close) or row.close <= 0:
            continue
        day = row.open_time.astimezone(UTC).date()
        values[day] = row.close
        proof.append([day.isoformat(), row.warehouse_fact_id, row.version_sha256])
    return values, proof


def _macro_series(db, source, symbol, cutoff, start):
    rows = list_warehouse_macro_observations(
        db, source_key=source, symbol=symbol, start_date=start.date(), end_date=cutoff.date(),
        as_of=cutoff, limit=150, require_loaded_by_cutoff=True,
    )
    values, proof = {}, []
    for row in rows:
        # Older official series can omit the optional quality label; their exact named
        # provider series, dated value, retrieval clock and raw receipt are still required.
        if (not row.raw_path or row.retrieved_at is None or row.value is None or not isfinite(row.value)
                or row.observation_date > row.retrieved_at.date()
                or (row.unit and row.unit.lower() not in _LEVEL_UNITS.get(symbol, {"%", "percent"}))
                or (row.observation_metadata or {}).get("quality_status") not in _QUALITIES):
            continue
        values[row.observation_date] = row.value
        proof.append([row.observation_date.isoformat(), row.warehouse_fact_id, row.version_sha256])
    return values, sorted(proof)


def attach_gold_factor_study(snapshot, db, *, storage_root=None):
    """Read once during preparation; retries and report pages consume the saved edition."""
    cutoff = datetime.fromisoformat(snapshot["snapshot_time"].replace("Z", "+00:00"))
    if cutoff.utcoffset() is None:
        raise ValueError("factor research cutoff requires a time zone")
    cutoff = cutoff.astimezone(UTC)
    if bound_factor_study(snapshot) is not None:
        return snapshot
    # During first bootstrap these optional warehouse tables may not yet exist.
    inspector = inspect(db.connection())
    if not inspector.has_table(CandleFact.__tablename__):
        if "gold_factor_study" not in snapshot:
            return snapshot
        return {k: v for k, v in snapshot.items() if k != "gold_factor_study"} | {
            "input_snapshot_ids": {k: v for k, v in snapshot["input_snapshot_ids"].items() if k != "gold_factor_study"}}
    start = cutoff - timedelta(days=120)
    gold_source = "twelvedata_xauusd_daily"
    gold, gold_proof = _daily_candles(db, "XAUUSD", gold_source, "XAU/USD", cutoff, start)
    daily, lineage = [], {"XAUUSD": gold_proof}
    has_macro = inspector.has_table(MacroFact.__tablename__)
    for key, label, family, unit, source, symbol in SERIES:
        if key == "DXY":
            values, proof = _daily_candles(db, key, source, symbol, cutoff, start)
        elif not has_macro:
            values, proof = {}, []
        elif key == "SOFR_IORB":
            sofr, sofr_proof = _macro_series(db, source, "SOFR", cutoff, start)
            iorb, iorb_proof = _macro_series(db, source, "IORB", cutoff, start)
            values = {day: sofr[day] - iorb[day] for day in sofr.keys() & iorb.keys()}
            proof = {"SOFR": sofr_proof, "IORB": iorb_proof}
        else:
            values, proof = _macro_series(db, source, symbol, cutoff, start)
        lineage[key] = proof
        daily.append(compare_factor(gold, values, key=key, label=label, family=family,
                                    change_unit=unit, source=f"{source}/{symbol}"))
    charts = (snapshot.get("tradingview_cross_asset") or {}).get("chart_series") or []
    intraday = build_chart_windows(charts, as_of=snapshot["snapshot_time"], include_factor_response=True)["factor_response"] if charts else []
    from apps.worker.gold_turn_review import gold_turn_evidence
    watch, review, lineage["XAUUSD_15m"] = gold_turn_evidence(
        db, cutoff, run_id=snapshot.get("run_id"), storage_root=storage_root)
    study = {"schema_version": "gold_factor_study.v1", "as_of": cutoff.isoformat(), "gold_source": gold_source,
             "latest_gold_day": max(gold).isoformat() if gold else None, "daily": daily, "intraday": intraday,
             "turn_watch": watch, "turn_review": review,
             "lineage": lineage, "source_digest": study_digest({"daily": lineage, "intraday": charts})}
    return {**snapshot, "gold_factor_study": study,
            "input_snapshot_ids": {**snapshot.get("input_snapshot_ids", {}), "gold_factor_study": study_digest(study)}}


def attach_morning_close(snapshot, db):
    """Freeze the previous NY session as context only, never as the current spot anchor."""
    from datetime import time
    from zoneinfo import ZoneInfo

    study = bound_factor_study(snapshot)
    if not study or snapshot.get("report_kind") != "gold_macro_daily" or "overnight_close" in study:
        return snapshot
    cutoff = datetime.fromisoformat(study["as_of"])
    local = cutoff.astimezone(ZoneInfo("Asia/Shanghai"))
    asia_open = datetime.combine(local.date() - timedelta(days=1), time(18), ZoneInfo("America/New_York"))
    if (local.weekday() >= 5 or local.hour >= 12 or cutoff < asia_open
            or str(local.date()) != snapshot.get("trade_date") or not inspect(db.connection()).has_table(CandleFact.__tablename__)):
        return snapshot

    from apps.features.research.gold_period import build_morning_close_evidence
    from apps.worker.gold_session_evidence import spot

    # Seven calendar days cover both comparison sessions, including a weekend.
    bars = spot(db, cutoff, "5m", cutoff - timedelta(days=7))
    review = build_morning_close_evidence(bars, cutoff)
    study = {**study, "overnight_close": review}
    contexts = snapshot["prior_report_contexts"]["contexts"]
    if local.weekday() == 0:
        from apps.worker.gold_period_evidence import weekend_news
        from database.models.warehouse_sources import NewsItemFact

        weekly = contexts["weekly"]
        since = datetime.fromisoformat(review["close_at_bjt"])
        if weekly.get("status") == "verified" and weekly.get("model_input_status") == "included_full_body":
            since = max(since, datetime.fromisoformat(weekly["actual_cutoff"]))
        if inspect(db.connection()).has_table(NewsItemFact.__tablename__):
            study["weekend_updates"] = {
                "since": since.astimezone(local.tzinfo).isoformat(),
                "headlines": weekend_news(db, since, cutoff),
            }
    # A previous level watch can belong to another publication. Only the verified
    # prior morning may be evaluated as an earlier call in this edition.
    prior = contexts["daily"]
    watch = study.get("turn_review")
    if watch and (prior.get("status") != "verified" or prior.get("model_input_status") != "included_full_body"
                  or watch["report_id"] != prior.get("report_id")):
        study["turn_review"] = None
    return {**snapshot, "gold_factor_study": study,
            "input_snapshot_ids": {**snapshot["input_snapshot_ids"], "gold_factor_study": study_digest(study)}}
