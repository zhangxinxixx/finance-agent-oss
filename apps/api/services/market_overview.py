"""Market overview projection and existing ticker classifications."""
from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any, Callable

# API key, label, group, default unit, source symbols in preference order.
_MONITOR_INDICATORS = (
    ("DXY", "DXY", "dollar", "index", ("DXY",)),
    ("US10Y", "US10Y", "rates", "%", ("US10Y", "DGS10")),
    ("US02Y", "US02Y", "rates", "%", ("US02Y", "DGS2")),
    ("YIELD_SPREAD_2Y_3M", "2Y-3M Spread", "rates", "%", ("YIELD_SPREAD_2Y_3M",)),
    ("REAL_10Y", "10Y Real Rate", "rates", "%", ("REAL_10Y", "REAL10Y")),
    ("T10YIE", "T10YIE", "rates", "%", ("T10YIE", "BREAKEVEN_10Y")),
    ("TGA", "TGA", "liquidity", "B", ("TGA",)),
    ("RRP", "RRP", "liquidity", "B", ("ON_RRP_USAGE", "RRP", "RRPONTSYD")),
    ("SOFR", "SOFR", "funding", "%", ("SOFR",)),
    ("EFFR", "EFFR", "funding", "%", ("EFFR",)),
    ("IORB", "IORB", "funding", "%", ("IORB",)),
    ("REPO", "隔夜正回购用量", "funding", "B", ("REPO", "RPONTSYD")),
    ("FED_BS", "美联储资产负债表", "liquidity", "B", ("WALCL",)),
    ("USDX_N", "名义广义美元指数", "dollar", "index", ("BROAD_DOLLAR",)),
    ("VIX", "VIX 波动率指数", "funding", "index", ("VIX",)),
    ("RESERVES", "银行准备金", "liquidity", "B", ("RESERVES", "WRESBAL", "WRESCRT")),
    ("HY_OAS", "高收益信用利差", "funding", "%", ("HY_OAS", "BAMLH0A0HYM2")),
    ("IG_OAS", "投资级信用利差", "funding", "%", ("IG_OAS", "BAMLC0A0CM")),
    ("US30Y", "US30Y", "rates", "%", ("US30Y", "DGS30")),
    ("US03M", "US03M", "rates", "%", ("US03M", "DGS3MO")),
    # Oil is the energy/inflation input to the rates view.
    ("BRENT", "Brent 原油现货", "rates", "USD/bbl", ("BRENT_SPOT", "DCOILBRENTEU")),
    ("WTI", "WTI 原油现货", "rates", "USD/bbl", ("WTI_SPOT", "DCOILWTICO")),
)

_REGIME_LABELS = {
    "rate_pressure": "利率压制态",
    "transition_release": "过渡释放态",
    "trend_tailwind": "趋势顺风态",
    "liquidity_crunch": "流动性踩踏态",
    "monetary_credit_repricing": "货币信用重定价态",
    "direction_choice": "方向抉择态",
    "consolidation": "高位整固态",
    "breakout_accumulation": "突破前蓄势态",
    "dovish_gold_friendly": "鸽派利多黄金",
    "hawkish_gold_pressure": "鹰派压制黄金",
    "neutral": "中性",
    "neutral_soft": "中性偏松",
    "neutral_firm": "中性偏紧",
}


def regime_labels(code: str | None) -> dict[str, str]:
    label = _REGIME_LABELS.get(code, "市场阶段待确认")
    return {"regime_short_label": label.removesuffix("态"), "label_zh": label}


def _indicator_source(indicators: dict, symbols: tuple[str, ...]) -> str:
    present = [symbol for symbol in symbols if indicators.get(symbol)]
    for symbol in present:
        if indicators[symbol].get("value") is not None:
            return symbol
    return present[0] if present else symbols[0]


def build_market_monitor_overview(
    tickers_payload: dict[str, Any], macro_payload: Any, *,
    latest_candle: Callable[..., dict[str, Any] | None],
    agent_summary_loader: Callable[[], Any],
) -> dict[str, Any]:
    """Project supplied observations; fallback reads are explicit dependencies."""
    indicators = macro_payload.get("indicators", {}) if isinstance(macro_payload, dict) else {}
    generated_at = tickers_payload.get("generated_at") or datetime.now(timezone.utc).isoformat()

    def metric_item(
        key: str,
        label: str,
        group: str,
        value: Any,
        unit: str,
        one_week_change: Any = None,
        one_month_change: Any = None,
        status: str = "unavailable",
        interpretation: str = "",
    ) -> dict[str, Any]:
        return {
            "key": key,
            "label": label,
            "group": group,
            "latest_date": None,
            "latest_value": value,
            "unit": unit,
            "one_week_change": one_week_change,
            "one_month_change": one_month_change,
            "status": status,
            "interpretation": interpretation,
        }

    xau = (tickers_payload.get("tickers") or {}).get("xauusd", {})
    if xau.get("price") is None:
        latest_xau_candle = latest_candle(asset="XAUUSD", timeframe="1d")
        if latest_xau_candle is not None:
            xau = {
                **xau,
                "price": latest_xau_candle["close"],
                "source": latest_xau_candle["source"],
                "time": latest_xau_candle["open_time"].isoformat(),
            }

    spot = metric_item("XAUUSD", "XAUUSD", "metals", xau.get("price"), "USD/oz",
                       status="ok" if xau.get("price") is not None else "unavailable",
                       interpretation=xau.get("source", ""))
    observed_at = xau.get("date") or xau.get("time")
    spot["latest_date"] = str(observed_at)[:10] if observed_at else None
    metrics = [spot]

    # Quote change has no authoritative weekly anchors. Preserve it separately,
    # never relabel a supplier's session change as a 1W return.
    quote_change = xau.get("change_pct")
    metrics[0]["quote_change"] = {
        "value": quote_change if isinstance(quote_change, (int, float)) and not isinstance(quote_change, bool) and isfinite(quote_change) else None,
        "unit": "%", "window": None, "status": "window_unverified",
    }
    metrics[0]["weekly_change_status"] = "comparison_window_unavailable"

    for key, label, group, default_unit, symbols in _MONITOR_INDICATORS:
        source_symbol = _indicator_source(indicators, symbols)
        observation = indicators.get(source_symbol) or {}
        source_ref = f"GET /api/market/macro/latest#{source_symbol}"
        if key == "DXY" and not observation:
            observation = (tickers_payload.get("tickers") or {}).get("dxy") or {}
            source_ref = "GET /api/market/tickers#dxy"
        value = observation.get("value")
        available = isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)
        item = metric_item(
            key, label, group, value if available else None, observation.get("unit", default_unit),
            observation.get("weekly_change"), observation.get("monthly_change"),
            "ok" if available else "unavailable", observation.get("direction_note", ""),
        )
        observed_at = observation.get("date") or observation.get("time")
        item.update(latest_date=str(observed_at)[:10] if observed_at else None,
                    snapshot_id=macro_payload.get("snapshot_id"), source_symbol=source_symbol,
                    source_refs=[source_ref] if observation else [])
        metrics.append(item)

    cot = (macro_payload.get("cot_reports") or {}).get("futures_only") or {}
    managed_money = cot.get("managed_money") or {}
    cot_net = (managed_money.get("latest") or {}).get("net")
    etf = macro_payload.get("official_etf") or {}
    holdings = etf.get("gold_holdings_tonnes")
    for metric, observed_at, refs in [
        (
            metric_item("COT_GOLD_NET", "CFTC 黄金管理基金净多", "positioning", cot_net, "contracts",
                        (managed_money.get("delta") or {}).get("net"),
                        status="ok" if cot_net is not None and cot.get("freshness_status") == "fresh" else "warn" if cot_net is not None else "unavailable",
                        interpretation="CFTC futures-only 管理基金净持仓；周频报告"),
            cot.get("report_date"), cot.get("source_refs") or [],
        ),
        (
            metric_item("GLD_HOLDINGS", "SPDR GLD 黄金持有量", "positioning", holdings, "tonnes",
                        etf.get("gold_holdings_tonnes_weekly_delta"),
                        status="info" if holdings is not None else "unavailable",
                        interpretation="最近可用官方披露；单基金持有量，以观测日为准"),
            etf.get("gold_holdings_tonnes_reported_on"), etf.get("source_refs") or [],
        ),
    ]:
        metric["latest_date"] = observed_at
        metric["snapshot_id"] = macro_payload.get("snapshot_id")
        metric["source_refs"] = list(dict.fromkeys(
            str(ref.get("reference") or ref.get("source_url"))
            for ref in refs if ref.get("reference") or ref.get("source_url")
        ))
        metrics.append(metric)

    regime = tickers_payload.get("market_regime") or {}
    if not isinstance(regime, dict):
        regime = {}
    primary_driver = tickers_payload.get("primary_driver") or {}
    regime_key = regime.get("regime")
    realtime = {**regime, **regime_labels(regime_key if regime.get("available") is not False else None)}
    agent = agent_summary_loader()
    if agent is not None:
        agent = {**agent, **regime_labels(agent.get("regime"))}

    def _regime_bucket(
        label: str,
        status: str = "unavailable",
        confidence: float = 0.0,
        description: str = "",
        interpretation: str = "",
        drivers: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "label": label,
            "status": status,
            "confidence": confidence,
            "description": description,
            "interpretation": interpretation,
            "drivers": drivers or [],
        }

    market_regimes = {
        "rate_pressure": _regime_bucket("Rate Pressure"),
        "transition_release": _regime_bucket("Transition Release"),
        "trend_tailwind": _regime_bucket("Trend Tailwind"),
        "liquidity_crunch": _regime_bucket("Liquidity Crunch"),
        "monetary_credit_repricing": _regime_bucket("Monetary Credit Repricing"),
    }

    if regime_key:
        mapped_key = regime_key if regime_key in market_regimes else {
            "hawkish_gold_pressure": "rate_pressure", "dovish_gold_friendly": "trend_tailwind",
        }.get(regime_key, "transition_release")
        confidence = float(regime.get("confidence") or 0.0) if isinstance(regime, dict) else 0.0
        drivers: list[str] = []
        if isinstance(primary_driver, dict):
            for key in ("driver", "secondary"):
                value = primary_driver.get(key)
                if isinstance(value, str) and value:
                    drivers.append(value)
        market_regimes[mapped_key] = _regime_bucket(
            market_regimes[mapped_key]["label"],
            status="ok" if confidence > 0 else "info",
            confidence=confidence,
            description=str(regime_key),
            interpretation=f"实时 regime: {regime_key}",
            drivers=drivers,
        )
    observed_dates = []
    for item in metrics:
        if item.get("latest_value") is None or not item.get("latest_date"):
            continue
        try:
            observed_dates.append(datetime.fromisoformat(str(item["latest_date"])[:10]).date().isoformat())
        except ValueError:
            continue
    latest_date = max(observed_dates, default=None)
    return {
        "generated_at": generated_at,
        "latest_date": latest_date,
        "has_data": any(item.get("latest_value") is not None for item in metrics),
        "source": "api",
        "metrics": metrics,
        "market_regime": regime,
        "realtime_regime": realtime,
        "agent_market_regime": agent,
        "market_regimes": market_regimes,
        "primary_driver": primary_driver,
        "environment_filters": {
            "us10y": metrics[2],
            "dxy": metrics[1],
            "us02y": metrics[3],
            "xauusd_price_reaction": {
                "label": "XAUUSD Price Reaction",
                "status": metrics[0]["status"],
                "latest_value": metrics[0]["latest_value"],
                "one_week_change": metrics[0]["one_week_change"],
                "one_month_change": metrics[0]["one_month_change"],
                "interpretation": f"driver={primary_driver.get('driver', 'data_insufficient')}",
                "unit": metrics[0]["unit"],
            },
        },
        "source_trace": [
            {
                "name": "Market Tickers API",
                "trade_date": metrics[0]["latest_date"],
                "file": "api://market/tickers",
                "snapshot_id": None,
                "source_ref": "GET /api/market/tickers",
                "status": metrics[0]["status"],
            },
            {
                "name": "采集宏观快照",
                "trade_date": latest_date,
                "file": macro_payload.get("artifact_path") or "api://market/monitor",
                "snapshot_id": macro_payload.get("snapshot_id"),
                "source_ref": macro_payload.get("snapshot_id") or "GET /api/market/monitor",
                "status": "ok" if indicators else "unavailable",
            },
        ],
    }


def _compute_market_regime(tickers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """基于实际宏观数据推断市场状态，不硬编码。"""
    real_10y = tickers.get("real_10y", {})
    dxy = tickers.get("dxy", {})

    real_yield = real_10y.get("value")
    dxy_val = dxy.get("value")
    regime = "neutral"

    # 简易规则（仅基于可用数据）
    if real_yield is not None and dxy_val is not None:
        if isinstance(real_yield, (int, float)) and isinstance(dxy_val, (int, float)):
            if real_yield < 1.5 and dxy_val < 100:
                regime = "dovish_gold_friendly"
            elif real_yield > 2.5 and dxy_val > 105:
                regime = "hawkish_gold_pressure"
            elif real_yield < 2.0:
                regime = "neutral_soft"
            else:
                regime = "neutral_firm"

    return {
        "regime": regime,
        "confidence": 0.5 if real_yield is not None else 0.0,
        "available": real_yield is not None,
    }


def _compute_primary_driver(tickers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """基于可用数据判断当前主要驱动因子。"""
    xau = tickers.get("xauusd", {})
    dxy = tickers.get("dxy", {})
    change_pct = xau.get("change_pct")
    drivers: list[str] = []

    if change_pct is not None and isinstance(change_pct, (int, float)):
        if change_pct > 0:
            drivers.append("risk_sentiment" if dxy.get("value", 100) < 100 else "inflation_hedge")
        else:
            drivers.append("dollar_strength" if dxy.get("value", 100) > 100 else "rate_pressure")

    if not drivers:
        drivers.append("data_insufficient")

    return {
        "driver": drivers[0],
        "secondary": drivers[1] if len(drivers) > 1 else None,
        "confidence": 0.3 if drivers[0] != "data_insufficient" else 0.0,
    }
