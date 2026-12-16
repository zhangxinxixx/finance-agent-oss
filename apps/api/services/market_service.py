from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from apps.api.services._storage import _PROJECT_ROOT
from apps.api.services.market_report_reader import MarketReportReader
from apps.api.services.market_overview import build_market_monitor_overview, _compute_market_regime, _compute_primary_driver
from apps.api.services.agent_read_model import build_market_regime_agent_summary
from apps.api.services.macro_service import MacroReadError, get_market_macro_latest
from apps.api.services.market_history_service import read_market_history, read_intraday_history
from apps.features.market_data import is_xauusd_compatible_row
from database.models import engine as db_engine
from database.queries.warehouse_read import (
    list_completed_warehouse_candles,
    list_warehouse_macro_observations,
)


logger = logging.getLogger(__name__)
_BAR_DURATION = {"5m": timedelta(minutes=5), "1h": timedelta(hours=1), "1d": timedelta(days=1)}


def get_macro_latest():
    """A blocked macro projection must not hide independent market sources."""
    try:
        return get_market_macro_latest()
    except MacroReadError as exc:
        return {"status": "unavailable", "reason": exc.reason, "indicators": {}}


def get_jin10_daily_report_latest() -> dict[str, Any] | None:
    return MarketReportReader(_PROJECT_ROOT).get_jin10_daily_report_latest()


def get_jin10_daily_report(date: str, run_id: str) -> dict[str, Any] | None:
    return MarketReportReader(_PROJECT_ROOT).get_jin10_daily_report(date, run_id)


def get_jin10_weekly_report_latest() -> dict[str, Any] | None:
    return MarketReportReader(_PROJECT_ROOT).get_jin10_weekly_report_latest()


def get_jin10_weekly_report(date: str, run_id: str) -> dict[str, Any] | None:
    return MarketReportReader(_PROJECT_ROOT).get_jin10_weekly_report(date, run_id)


def get_market_odds_snapshot(date_str: str | None = None, run_id: str | None = None) -> dict[str, Any] | None:
    return MarketReportReader(_PROJECT_ROOT).get_market_odds_snapshot(date_str, run_id)


def get_market_odds_report(date_str: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    return MarketReportReader(_PROJECT_ROOT).get_market_odds_report(date_str, run_id)


def get_spot_tickers() -> dict[str, Any]:
    tickers: dict[str, dict[str, Any]] = {}
    sources = ["jin10_news_only"]

    try:
        candles = [
            candle for timeframe in ("5m", "1h", "1d")
            if (candle := _latest_market_candle(asset="XAUUSD", timeframe=timeframe)) is not None
        ]
        if candles:
            candle = max(candles, key=lambda item: item["open_time"])
            from apps.scheduler.market_hours import xauusd_collection_is_open
            now = datetime.now(timezone.utc)
            tickers["xauusd"] = {
                "price": candle["close"], "change_pct": None, "bid": None, "ask": None,
                "source": candle["source"], "time": candle["open_time"].isoformat(),
                "price_time": (candle["open_time"] + _BAR_DURATION[candle["timeframe"]]).isoformat(),
                "change_abs": None, "previous_close": None, "previous_close_date": None,
                "comparison_reason": "same_source_previous_close_missing",
                "market_open": xauusd_collection_is_open(now),
                "source_refs": [candle["source_ref"]] if candle["source_ref"] else [],
            }
            # The collected UTC daily series is the comparison authority;
            # a neighbouring intraday bar is not yesterday's close.
            if candle["source"].startswith("twelvedata"):
                previous_day = candle["open_time"].date() - timedelta(days=1)
                while previous_day.weekday() >= 5:
                    previous_day -= timedelta(days=1)
                with _market_session_factory()() as session:
                    prior = list_warehouse_macro_observations(session, source_key="twelvedata_xauusd_daily",
                        symbol="XAUUSD", start_date=previous_day, end_date=previous_day,
                        as_of=now, limit=1)
                if prior and prior[0].value is not None and prior[0].value > 0:
                    previous = prior[0]
                    change = candle["close"] - previous.value
                    tickers["xauusd"].update(change_abs=change, change_pct=change / previous.value * 100,
                        previous_close=previous.value, previous_close_date=previous.observation_date.isoformat(),
                        comparison_reason=None, comparison_basis="provider_utc_daily_close",
                        comparison_source_refs=previous.source_refs)
            sources.append("market_candles")
    except Exception as exc:
        logger.debug("Spot candle fallback failed for market tickers", exc_info=exc, extra={"service": "market_tickers", "stage": "spot_fallback"})
    return {"tickers": tickers, "sources": sources}


def get_market_tickers(*, macro: dict[str, Any] | None = None) -> dict[str, Any]:
    spot = get_spot_tickers()
    tickers = spot["tickers"]
    sources = spot["sources"]
    try:
        if macro is None:
            macro = get_macro_latest()
        if macro:
            indicators = macro.get("indicators", {})
            macro_map = {
                "dxy": ["DXY", "dxy"],
                "real_10y": ["REAL_10Y", "real_10y", "REAL10Y"],
                "t10yie": ["T10YIE", "t10yie"],
                "yield_spread_2y_3m": ["YIELD_SPREAD_2Y_3M", "yield_spread_2y_3m"],
                "on_rrp": ["ON_RRP", "on_rrp"],
                "tga": ["TGA", "tga"],
            }
            for ticker_key, sym_keys in macro_map.items():
                for sym_key in sym_keys:
                    if sym_key in indicators:
                        val = indicators[sym_key]
                        tickers[ticker_key] = {"value": val.get("value") if isinstance(val, dict) else val, "unit": val.get("unit", "") if isinstance(val, dict) else "", "date": val.get("date") if isinstance(val, dict) else None, "source": "macro_latest"}
                        break
    except Exception as exc:
        logger.debug("Macro snapshot fallback failed for market tickers", exc_info=exc, extra={"service": "market_tickers", "stage": "macro"})
    sources.append("macro_latest")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sources": sources,
        "tickers": tickers,
        "market_regime": _compute_market_regime(tickers),
        "primary_driver": _compute_primary_driver(tickers),
    }


def get_market_monitor_overview() -> dict[str, Any]:
    macro = get_macro_latest() or {}
    return build_market_monitor_overview(
        get_market_tickers(macro=macro), macro,
        latest_candle=_latest_market_candle,
        agent_summary_loader=build_market_regime_agent_summary,
    )


def get_market_monitor_history(limit: int = 30, timeframe: str = "1M", *,
                               start_date: date | None = None, end_date: date | None = None,
                               as_of: datetime | None = None, resolution: str = "native") -> dict[str, Any]:
    from apps.api.services.market_history_window import INTRADAY_WINDOWS, history_window

    normalized_timeframe = str(timeframe or "1M").upper()
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    if normalized_timeframe in INTRADAY_WINDOWS:
        if start_date is not None or end_date is not None or as_of is not None or resolution != "native":
            raise ValueError("explicit daily windows are not supported by the legacy intraday endpoint")
        session_factory = _market_session_factory()
        with session_factory() as session:
            return read_intraday_history(session, limit=limit, timeframe=normalized_timeframe)
    start, end, cutoff = history_window(timeframe=normalized_timeframe, start_date=start_date,
                                       end_date=end_date, as_of=as_of, resolution=resolution)
    session_factory = _market_session_factory()
    with session_factory() as session:
        return read_market_history(session, start_date=start, end_date=end, as_of=cutoff,
                                   timeframe=normalized_timeframe, resolution=resolution)


def _row_value(row: Any, field: str) -> Any:
    if isinstance(row, dict):
        value = row[field]
    else:
        value = getattr(row, field)
    if field == "open_time" and isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _latest_market_candle(*, asset: str, timeframe: str) -> dict[str, Any] | None:
    try:
        session_factory = _market_session_factory()
        with session_factory() as session:
            rows = list_completed_warehouse_candles(
                session, asset=asset, timeframe=timeframe, as_of=datetime.now(timezone.utc),
                bar_duration=_BAR_DURATION[timeframe], limit=20,
            )
    except Exception as exc:
        logger.debug("Market candle fallback unavailable for %s %s: %s", asset, timeframe, exc)
        return None
    if asset == "XAUUSD":
        rows = [row for row in rows if is_xauusd_compatible_row(row)]
    if not rows:
        return None
    row = rows[-1]
    return {
        "open_time": _row_value(row, "open_time"),
        "close": _row_value(row, "close"),
        "timeframe": timeframe,
        "source_ref": _row_value(row, "source_ref"),
        "source": _row_value(row, "source") if hasattr(row, "source") or isinstance(row, dict) and "source" in row else None,
    }


def _market_session_factory():
    return db_engine.SessionLocal
