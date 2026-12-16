"""Read market-monitor history from typed warehouse observations.

The reader is deliberately side-effect free: it never reads feature JSON,
creates tables, calls a provider, or treats collection time as publication
time. The response distinguishes source observations from qualified chart points.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta, timezone
from math import isfinite
from typing import Any

from apps.api.services.market_history_window import DAILY_WINDOWS, FIXED_DAY_WINDOWS
from apps.features.market_data.canonical_candles import is_xauusd_compatible_row
from apps.features.market_data.source_role_policy import qualify_market_source
from database.queries.warehouse_read import list_completed_warehouse_candles, list_warehouse_macro_observations

MAX_WINDOW_DAYS = 366
MAX_POINTS_PER_SERIES = 1000
ALLOWED_TIMEFRAMES = DAILY_WINDOWS

_BRENT_SOURCE = "yahoo_finance_bz_f"
_BRENT_SYMBOL = "BZ=F"
_CANDLE_UNITS = {"XAUUSD": "USD/oz", "DXY": "index", "BRENT": "USD/barrel"}


def _brent_identity_ok(row: Any) -> bool:
    ref = row.source_ref if isinstance(row.source_ref, dict) else {}
    # The general oil policy also accepts other primary sources. This history
    # contract deliberately admits only the known Brent futures benchmark.
    return (
        row.asset == "BRENT"
        and row.source == _BRENT_SOURCE
        and ref.get("provider_symbol") == _BRENT_SYMBOL
        and ref.get("instrument_type") == "futures_benchmark"
        and ref.get("source_role") == "oil_primary"
        and qualify_market_source(asset=row.asset, source=row.source, source_ref=ref).quality_status == "accepted"
    )


# DTWEXBGS is intentionally exposed as USD_BROAD; it is not DXY.
MACRO_SERIES: dict[str, tuple[str, str, str]] = {
    "US02Y": ("fred", "DGS2", "%"),
    "US10Y": ("fred", "DGS10", "%"),
    "US30Y": ("fred", "DGS30", "%"),
    "REAL_10Y": ("fred", "DFII10", "%"),
    "T10YIE": ("fred", "T10YIE", "%"),
    "USD_BROAD": ("fred", "DTWEXBGS", "index"),
    "GLD_HOLDINGS": ("spdr_gld", "GLD_gold_holdings_tonnes", "tonnes"),
}
_GOOD_QUALITY = {"accepted", "valid", "available", "success", "ok"}
_BAD_QUALITY = {"blocked", "invalid", "rejected", "quarantined", "stale", "error"}
_UNIT_ALIASES = {
    "%": {"%", "percent", "percentage", "pct"},
    "index": {"index", "index_points", "points"},
    "tonnes": {"tonnes", "tonne", "metric_tonnes", "mt"},
}


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _validate_window(start_date: date, end_date: date) -> None:
    if not isinstance(start_date, date) or isinstance(start_date, datetime):
        raise ValueError("start_date must be a date")
    if not isinstance(end_date, date) or isinstance(end_date, datetime):
        raise ValueError("end_date must be a date")
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    if (end_date - start_date).days + 1 > MAX_WINDOW_DAYS:
        raise ValueError(f"history window must fit within {MAX_WINDOW_DAYS} days")


def _valid_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(float(value))


def _quality(row: Any) -> str:
    metadata = row.observation_metadata if isinstance(row.observation_metadata, dict) else {}
    value = metadata.get("quality_status")
    return str(value).strip().lower() if value not in (None, "") else "unknown"


def _unit_ok(value: Any, expected: str) -> bool:
    return str(value or "").strip().lower() in _UNIT_ALIASES[expected]


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def _row_ref(row: Any) -> dict[str, Any] | None:
    refs = getattr(row, "source_refs", None)
    if isinstance(refs, list) and refs and isinstance(refs[0], dict):
        return _json_value(dict(refs[0]))
    return None


def _macro_observation(row: Any, *, expected_unit: str) -> dict[str, Any]:
    quality = _quality(row)
    unit = str(getattr(row, "unit", None) or "") or None
    qualified = quality in _GOOD_QUALITY and _valid_number(row.value) and _unit_ok(unit, expected_unit)
    if quality in _BAD_QUALITY:
        reason = f"quality_{quality}"
    elif quality == "unknown":
        reason = "quality_unknown"
    elif not _valid_number(row.value):
        reason = "value_missing_or_non_finite"
    elif not _unit_ok(unit, expected_unit):
        reason = "unit_missing_or_mismatch"
    elif quality not in _GOOD_QUALITY:
        reason = "quality_unrecognized"
    else:
        reason = None
    return {
        "date": row.observation_date.isoformat(),
        "value": float(row.value) if _valid_number(row.value) else None,
        "qualified": qualified,
        "quality_status": quality,
        "reason": reason,
        "unit": unit,
        "frequency": row.frequency,
        "source": row.source_key,
        "symbol": row.symbol,
        "retrieved_at": _json_value(_utc(row.retrieved_at)),
        "published_at": None,
        "raw_ref": _row_ref(row),
        "version_sha256": row.version_sha256,
        "warehouse_fact_id": row.warehouse_fact_id,
        "read_as_of_eligible": row.retrieved_at is not None,
        "pit_publication_time_known": False,
    }


def _metadata(field: str, expected_unit: str, observations: list[dict[str, Any]]) -> dict[str, Any]:
    good = [item for item in observations if item["qualified"]]
    dates = [item["date"] for item in good]
    frequencies = Counter(str(item.get("frequency") or "unknown") for item in observations)
    frequency = next(iter(frequencies)) if len(frequencies) == 1 else "mixed" if frequencies else None
    reasons = Counter(str(item["reason"]) for item in observations if item["reason"])
    return {
        "field": field,
        "unit": expected_unit,
        "native_frequency": frequency,
        "valid_points": len(set(dates)),
        "observed_points": len({item["date"] for item in observations if item["value"] is not None}),
        "observed_start": min((item["date"] for item in observations), default=None),
        "observed_end": max((item["date"] for item in observations), default=None),
        "actual_start": min(dates) if dates else None,
        "actual_end": max(dates) if dates else None,
        "latest_observation_date": max(dates) if dates else None,
        "expected_points": None,
        "coverage_ratio": None,
        "gap_reason": (reasons.most_common(1)[0][0] if reasons else "calendar_unavailable" if good else "no_read_as_of_eligible_observations"),
        "rejection_reasons": dict(reasons),
        "calendar_status": "unavailable",
        "coverage_reason": "No authoritative trading/disclosure calendar; weekends and holidays are not counted as missing.",
        "line_eligible": False,
        "expected_calendar_known": False,
        "observations": observations,
    }


def _candle_quality(row: Any) -> tuple[bool, str | None]:
    ref = row.source_ref if isinstance(row.source_ref, dict) else {}
    quality = str(ref.get("quality_status") or "unknown").lower()
    daily_spot_fallback = (
        row.asset == "XAUUSD" and row.source == "twelvedata_xauusd_daily"
        and quality == "accepted_fallback" and ref.get("provider_symbol") == "XAU/USD"
        and ref.get("provider_timeframe") == "1day"
        and qualify_market_source(asset=row.asset, source=row.source, source_ref=ref).quality_status == "observe"
    )
    if quality not in _GOOD_QUALITY and not daily_spot_fallback:
        return False, f"quality_{quality}"
    if not all(_valid_number(getattr(row, field, None)) for field in ("open", "high", "low", "close")):
        return False, "ohlc_missing_or_non_finite"
    if row.low > min(row.open, row.close) or row.high < max(row.open, row.close) or row.low > row.high:
        return False, "invalid_ohlc_order"
    provider_timeframe = str(ref.get("provider_timeframe") or "").lower()
    if provider_timeframe and provider_timeframe not in {"1d", "1day", "daily", "day"}:
        return False, "provider_timeframe_not_daily"
    return True, None


def _choose_candle_source(rows: list[Any], *, asset: str) -> tuple[str | None, list[Any]]:
    groups: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        if row.asset != asset or str(row.timeframe).lower() != "1d":
            continue
        if asset == "XAUUSD" and not is_xauusd_compatible_row(row):
            continue
        if asset == "BRENT" and not _brent_identity_ok(row):
            continue
        if asset == "DXY":
            ref = row.source_ref or {}
            if row.source != "yahoo_finance_dx_y_nyb" or ref.get("provider_symbol") not in (None, "DX-Y.NYB", "DXY"):
                continue
        groups[str(row.source)].append(row)
    if not groups:
        return None, []
    priority = {"twelvedata_xauusd_daily": 0, "canonical_xauusd_daily": 1, "twelvedata_xauusd": 2}
    source = sorted(groups, key=lambda key: (priority.get(key, 100), key))[0]
    return source, groups[source]


def _candle_observation(row: Any, *, asset: str) -> dict[str, Any]:
    qualified, reason = _candle_quality(row)
    ref = dict(row.source_ref) if isinstance(row.source_ref, dict) else {}
    return {
        "date": row.open_time.astimezone(UTC).date().isoformat(),
        "date_basis": "bar_open_utc",
        "open_time": row.open_time.isoformat(),
        "closed_at": (row.open_time + timedelta(days=1)).isoformat(),
        "value": float(row.close) if _valid_number(row.close) else None,
        "qualified": qualified,
        "quality_status": str(ref.get("quality_status") or "unknown"),
        "reason": reason,
        "unit": _CANDLE_UNITS[asset],
        "frequency": "daily",
        "source": row.source,
        "provider": ref.get("provider"),
        "provider_symbol": ref.get("provider_symbol"),
        "provider_timeframe": ref.get("provider_timeframe"),
        "instrument_type": ref.get("instrument_type"),
        "source_role": ref.get("source_role"),
        "retrieved_at": _json_value(ref.get("retrieved_at")),
        "source_created_at": _json_value(row.created_at),
        "source_updated_at": _json_value(row.updated_at),
        "available_at": _json_value(max(
            (value for value in (_utc(row.created_at), _utc(row.updated_at), _utc(ref.get("retrieved_at")))
             if value is not None), default=None,
        )),
        "published_at": None,
        "raw_ref": _json_value(ref) or None,
        "version_sha256": row.version_sha256,
        "warehouse_fact_id": row.warehouse_fact_id,
        "read_as_of_eligible": True,
        "availability_basis": "source_record_timestamps",
        "pit_publication_time_known": False,
    }


def read_market_history(session, *, start_date: date, end_date: date, as_of: datetime, timeframe: str, resolution: str = "native") -> dict[str, Any]:
    """Read a bounded, source-separated history from typed DWD facts."""
    _validate_window(start_date, end_date)
    timeframe = str(timeframe or "").upper()
    if timeframe not in ALLOWED_TIMEFRAMES:
        raise ValueError(f"unsupported history timeframe: {timeframe}")
    if timeframe in FIXED_DAY_WINDOWS and (end_date - start_date).days + 1 != FIXED_DAY_WINDOWS[timeframe]:
        raise ValueError(f"history window must contain exactly {FIXED_DAY_WINDOWS[timeframe]} calendar days")
    if as_of is None or as_of.tzinfo is None:
        raise ValueError("as_of must be timezone aware")
    as_of = _utc(as_of)
    if end_date > as_of.date():
        raise ValueError("end_date must not be after as_of")
    if as_of is None:
        raise ValueError("as_of is required")
    if resolution not in {"native", "1d"}:
        raise ValueError("only native/1d resolution is supported")

    values: dict[str, dict[str, Any]] = defaultdict(dict)
    metadata: dict[str, dict[str, Any]] = {}
    all_dates: set[str] = set()
    invalid: list[dict[str, Any]] = []

    for field, (source, symbol, expected_unit) in MACRO_SERIES.items():
        rows = list_warehouse_macro_observations(session, source_key=source, symbol=symbol, start_date=start_date, end_date=end_date, as_of=as_of, limit=MAX_POINTS_PER_SERIES)
        observations = sorted((_macro_observation(row, expected_unit=expected_unit) for row in rows), key=lambda item: item["date"])
        metadata[field] = _metadata(field, expected_unit, observations)
        for item in observations:
            all_dates.add(item["date"])
            if item["qualified"]:
                values[item["date"]][field] = item["value"]
            else:
                invalid.append({"date": item["date"], "field": field, "reason": item["reason"]})

    for field, unit in _CANDLE_UNITS.items():
        rows = list_completed_warehouse_candles(
            session, asset=field, timeframe="1d", as_of=as_of, bar_duration=timedelta(days=1),
            start_time=datetime.combine(start_date, time.min, tzinfo=UTC),
            end_time=datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=UTC),
            limit=10000,
        )
        source, chosen = _choose_candle_source(rows, asset=field)
        observations = []
        day_counts = Counter(row.open_time.astimezone(UTC).date() for row in chosen)
        for row in chosen:
            day = row.open_time.astimezone(UTC).date()
            if day < start_date or day > end_date:
                continue
            item = _candle_observation(row, asset=field)
            if day_counts[day] > 1:
                item.update(qualified=False, reason="ambiguous_daily_bar_boundaries")
            observations.append(item)
            all_dates.add(item["date"])
            if item["qualified"]:
                values[item["date"]][field] = item["value"]
                if field == "XAUUSD":
                    values[item["date"]]["xauusd_ohlc"] = {
                        name: float(getattr(row, name)) for name in ("open", "high", "low", "close")
                    }
            else:
                invalid.append({"date": item["date"], "field": field, "reason": item["reason"]})
        metadata[field] = _metadata(field, unit, observations)
        metadata[field]["source"] = source
        metadata[field]["date_basis"] = "bar_open_utc"
        metadata[field]["query_truncated"] = len(rows) == 10000
        if field == "BRENT":
            metadata[field].update(
                benchmark="Brent crude oil futures benchmark",
                provider_symbol=_BRENT_SYMBOL,
                instrument_type="futures_benchmark",
                source_role="oil_primary",
                expected_source=_BRENT_SOURCE,
            )
        if len(rows) == 10000:
            invalid.append({"date": end_date.isoformat(), "field": field, "reason": "query_cap_reached"})

    fields = ("XAUUSD", "DXY", *MACRO_SERIES, "BRENT")
    series = [
        {"date": day, "xauusd_ohlc": values[day].get("xauusd_ohlc"), **{field: values[day].get(field) for field in fields}}
        for day in sorted(all_dates)
    ]
    # Keep the legacy field ordering stable.  ``field_coverage`` and each
    # series metadata entry carry the qualification count; the field list is a
    # schema declaration, not a claim that every field has a current value.
    available_fields = list(fields)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "timeframe": timeframe,
        "resolution": resolution,
        "window": {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
                   "as_of": as_of.isoformat(), "date_basis": "observation_date",
                   "limit_policy": "daily_window_not_row_limit"},
        "source_timeframe": "1d",
        "series": series,
        "available_points": len(series),
        "available_fields": available_fields,
        "field_coverage": {field: metadata[field]["valid_points"] for field in metadata},
        "series_metadata": metadata,
        "degraded": bool(invalid) or any(metadata[field]["valid_points"] < 2 for field in ("XAUUSD", "DXY", "US10Y", "REAL_10Y")),
        "message": "历史按真实观测日读取；无权威预期日历时不计算覆盖率，也不把读取时间当作公布时间。",
        "invalid_fields": invalid,
        "invalid_numeric_fields": [item for item in invalid if item["reason"] in {"value_missing_or_non_finite", "ohlc_missing_or_non_finite"}],
        "coverage_note": "逐系列资格与覆盖范围见 series_metadata；缺少日历时不声明连续性。",
        "data_gaps": [],
    }


def read_intraday_history(session, *, limit: int = 30, timeframe: str = "15M") -> dict[str, Any]:
    from apps.api.services.market_candle_service import get_market_candles

    points: list[dict[str, Any]] = []
    service_timeframe = {
        "5M": "5m",
        "15M": "15m",
        "30M": "30m",
        "1H": "1h",
        "4H": "4h",
    }[timeframe]
    candle_payload = get_market_candles(
        session=session,
        asset="XAUUSD",
        timeframe=service_timeframe,
        limit=limit,
    )

    for candle in candle_payload["candles"]:
        key = str(candle["time"])
        points.append(
            {
                "date": key,
                "XAUUSD": candle["close"],
                "xauusd_ohlc": {
                    "open": candle["open"],
                    "high": candle["high"],
                    "low": candle["low"],
                    "close": candle["close"],
                },
                "DXY": None,
            }
        )

    coverage = candle_payload["coverage"]
    degraded = bool(coverage.get("degraded"))
    message = coverage.get("reason") or "分钟和小时周期仅提供 canonical XAUUSD；DXY 保持日线。"
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "timeframe": timeframe,
        "source_timeframe": candle_payload["source_timeframe"],
        "provider": candle_payload["provider"],
        "series": points,
        "available_points": len(points),
        "available_fields": ["XAUUSD", "DXY"],
        "degraded": degraded,
        "message": message,
        "source_trace": candle_payload["source_trace"],
    }

def finite_history_value(value: Any) -> Any:
    """Return ``None`` for numeric values that cannot be represented in JSON."""

    try:
        return value if isfinite(value) else None
    except (TypeError, ValueError):
        return value
