"""Read-only projections for the market positioning and structural demand panels."""
from __future__ import annotations

from datetime import UTC, datetime
from math import isfinite

from sqlalchemy.exc import SQLAlchemyError

from apps.api.services.flow_read_model_service import FlowReadError, get_flow_history_view, get_latest_flow_view
from apps.api.services.market_service import get_market_monitor_overview


def _status(statuses):
    statuses = set(statuses)
    if statuses == {"available"}:
        return "available"
    if statuses == {"unavailable"}:
        return "unavailable"
    return "partial"


_ETF_FIELDS = {
    "previous_date": "gold_holdings_tonnes_previous_reported_on",
    "weekly_anchor_date": "gold_holdings_tonnes_weekly_anchor_date",
    "holdings_tonnes": "gold_holdings_tonnes",
    "daily_change_tonnes": "gold_holdings_tonnes_delta",
    "weekly_change_tonnes": "gold_holdings_tonnes_weekly_delta",
    "shares_outstanding": "shares_outstanding",
    "shares_delta": "shares_delta",
    "nav_per_share": "nav_per_share",
    "total_net_assets_usd": "total_net_assets_usd",
}


def _fund(view, ticker, name, missing_reason):
    data = view.get("official_etf") or {}
    available = (view.get("status") == "ready" and data.get("ticker") == ticker and
                 data.get("verification_status") == "official_primary")
    if not available:
        data = {}
    return {
        "ticker": ticker, "fund_name": data.get("fund_name") or name,
        "status": "available" if available else "unavailable",
        **{key: data.get(field) for key, field in _ETF_FIELDS.items()},
        "observation_date": data.get("gold_holdings_tonnes_reported_on") or data.get("as_of"),
        "verification_status": "official_primary" if available else "not_ingested" if ticker == "IAU" else "unavailable",
        "source_refs": view.get("source_refs", []) if available else [],
        "reason": None if available else view.get("reason") or missing_reason,
    }


def _cot_fields(data):
    managed = data.get("managed_money") or {}
    latest = managed.get("latest") or {}
    oi = data.get("open_interest") or {}
    return {
        "report_date": data.get("report_date"), "managed_money_net": latest.get("net"),
        "managed_money_long": latest.get("long"), "managed_money_short": latest.get("short"),
        "managed_money_net_change": (managed.get("delta") or {}).get("net"),
        "open_interest": oi.get("value"),
    }


def _history_by_date(points, date_key):
    # The repository orders revisions by computed_at then persisted_at, newest first.
    by_date = {}
    for point in points:
        if point[date_key]:
            by_date.setdefault(point[date_key], point)
    return [by_date[day] for day in sorted(by_date)]


def get_market_funds_summary(db=None):
    warnings = []

    def latest(kind, report_type=None):
        try:
            view = get_latest_flow_view(db, flow_kind=kind, report_type=report_type)
        except FlowReadError as exc:
            view = {"reason": exc.reason}
        if view.get("reason"):
            warnings.append(f"{report_type or kind}: {view['reason']}")
        return view

    def history(kind):
        try:
            items = get_flow_history_view(db, flow_kind=kind)["items"]
        except FlowReadError as exc:
            warnings.append(f"{kind}.history: {exc.reason}")
            return [], False
        return [v for v in items if v["publication_channel"] == "market" and v["asset"] == "XAUUSD"], True

    etf_latest = latest("official_etf")
    funds = [
        _fund(etf_latest, "GLD", "SPDR Gold Shares", "未取得官方持仓披露"),
        _fund({}, "IAU", "iShares Gold Trust", "未接入官方持仓源，保留缺口不估算"),
    ]
    etf_history, _ = history("official_etf")
    points = []
    for view in etf_history:
        data = view.get("official_etf") or {}
        fund = _fund(view, "GLD", "SPDR Gold Shares", None)
        if fund["status"] == "available":
            point = {k: fund[k] for k in ("observation_date", "ticker", "holdings_tonnes",
                                          "daily_change_tonnes", "weekly_change_tonnes")}
            source = next((ref["source"] for ref in fund["source_refs"] if ref.get("source") == "spdr_gld"), None)
            points.append({**point, "source": source or data.get("source_key")})
    etf = {
        "status": _status([f["status"] for f in funds] + (["available"] if points else [])),
        "funds": funds, "history": _history_by_date(points, "observation_date"),
    }

    cot_history, cot_history_ok = history("cot")
    reports = {}
    for kind in ("combined", "futures_only"):
        view = latest("cot", kind)
        data = (view.get("cot") or {}) if view.get("status") == "ready" else {}
        report_warnings = list(view.get("warnings") or [])
        if view.get("reason"):
            report_warnings.append(view["reason"])
        points = [_cot_fields(v["cot"]) for v in cot_history if (v.get("cot") or {}).get("report_type") == kind]
        freshness = data.get("freshness_status")
        reports[kind] = {
            **_cot_fields(data), "status": "available" if data else "unavailable",
            "report_type": kind, "previous_report_date": data.get("previous_report_date"),
            "as_of": data.get("as_of"), "freshness_status": freshness if freshness in {"stale", "fresh"} else "unknown",
            "open_interest_change": (data.get("open_interest") or {}).get("delta"),
            "source_refs": view.get("source_refs") or [], "warnings": report_warnings,
            "history": _history_by_date(points, "report_date"),
        }
    cot_statuses = [r["status"] for r in reports.values()]
    if not cot_history_ok:
        cot_statuses.append("unavailable")
    elif any(r["history"] for r in reports.values()):
        cot_statuses.append("available")
    cot = {"status": _status(cot_statuses), "default_report_type": "combined", "reports": reports}
    return {
        "schema_version": "market_funds_summary.v1", "generated_at": datetime.now(UTC).isoformat(),
        "status": _status([etf["status"], cot["status"]]), "etf": etf, "cot": cot,
        "warnings": warnings + list(etf_latest.get("warnings") or []),
    }


def _quote(symbol, metric, label, missing_reason):
    value = metric.get("latest_value")
    available = (metric.get("status") != "unavailable" and metric.get("unit") == "USD/oz"
                 and type(value) in (int, float) and isfinite(value) and value > 0)
    return {
        "status": "available" if available else "unavailable", "symbol": symbol, "label": label,
        "value": value if available else None, "unit": "USD/oz",
        "observed_at": metric.get("latest_date") if available else None,
        "source": (metric.get("source") or metric.get("interpretation") or None) if available else None,
        "reason": None if available else missing_reason,
    }


def get_market_structure_summary():
    warnings = []
    try:
        metrics = {item["key"]: item for item in get_market_monitor_overview()["metrics"]}
    except SQLAlchemyError:
        metrics = {}
        warnings.append("market_monitor: database_unavailable")
    gold = _quote("XAUUSD", metrics.get("XAUUSD", {}), "现货黄金 XAUUSD", "未取得黄金现货报价")
    silver = _quote("XAGUSD", metrics.get("XAGUSD", {}), "现货白银 XAGUSD", "未接入独立白银现货行情，不以黄金推算")
    aligned = bool(gold["observed_at"] and gold["observed_at"] == silver["observed_at"])
    ratio = gold["value"] / silver["value"] if aligned else None
    note = "使用同一观测日的美元每盎司现货报价" if aligned else "缺少同一观测日的有效金银现货报价"
    ratio_status = "available" if aligned else "unavailable"
    factors = [
        {"key": "gold_silver_ratio", "label": "金银同窗比值", "status": ratio_status,
         "reading": f"{ratio:.2f}" if aligned else note, "observed_at": gold["observed_at"] if aligned else None,
         "source": " / ".join(filter(None, (gold["source"], silver["source"]))) if aligned else None,
         "boundary_note": note},
        {"key": "central_bank_net_purchases", "label": "央行月度净购金", "status": "unavailable",
         "reading": "未接入可复核月度序列", "observed_at": None, "source": None, "boundary_note": "保持缺口留空，不填充估算值"},
        {"key": "asia_physical_premium", "label": "亚洲实物溢价", "status": "unavailable",
         "reading": "未取得同口径报价", "observed_at": None, "source": None,
         "boundary_note": "待汇税与基准一致后再比较，不以价格涨跌代替需求证据"},
    ]
    return {
        "schema_version": "market_structure_summary.v1", "generated_at": datetime.now(UTC).isoformat(),
        "status": _status([gold["status"], silver["status"], *(f["status"] for f in factors)]),
        "quotes": {"xauusd": gold, "xagusd": silver},
        "gold_silver_ratio": {"status": ratio_status, "value": ratio, "same_window": aligned, "note": note},
        "factors": factors, "warnings": warnings,
    }
