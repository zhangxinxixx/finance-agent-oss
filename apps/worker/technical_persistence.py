"""Persist the existing technical builder output against exact DWD candles.

The worker is the only layer in this module that may invoke the pure technical
builder.  It does not collect a source, read an artifact, or commit the caller
transaction.  Every stored input is re-read by ``CandleFact.id`` and compared
field-for-field before the result can be marked proven/publishable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.features.technical.snapshot import build_technical_snapshot_from_candles
from database.market_identity import is_xauusd_spot_identity
from database.models.technical_results import TechnicalPublication, TechnicalResult
from database.models.warehouse import AssetDimension, CandleFact, SourceDimension
from database.numeric_source_policy import is_formal_numeric_source
from database.queries.technical_results import (
    TechnicalResultShapeError,
    persist_technical_publication as _persist_technical_publication,
    persist_technical_result as _persist_technical_result,
)


_DAILY = timedelta(days=1)
TECHNICAL_SCHEMA_VERSION = "technical_snapshot.v1"
TECHNICAL_RULE_VERSION = "technical_snapshot.v1"


@dataclass(frozen=True)
class TechnicalBuild:
    """Pure builder output plus the exact input candidates it consumed."""

    header: dict[str, Any]
    output: dict[str, Any]
    inputs: tuple[dict[str, Any], ...]
    levels: tuple[dict[str, Any], ...]


def load_closed_technical_candles(
    session: Session,
    *,
    analysis_cutoff: datetime,
    limit: int = 100,
    source: str | None = None,
) -> list[Any]:
    """Load only completed, PIT-available XAUUSD daily warehouse bars."""

    from database.queries.warehouse_read import list_completed_warehouse_candles

    cutoff = _aware(analysis_cutoff, "analysis_cutoff")
    if type(limit) is not int or not 1 <= limit <= 300000:
        raise TechnicalResultShapeError("limit must be between 1 and 300000")
    return list_completed_warehouse_candles(
        session,
        asset="XAUUSD",
        timeframe="1d",
        as_of=cutoff,
        bar_duration=_DAILY,
        limit=limit,
        source=source,
    )


def _value(row: Any, field: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(field, default)
    return getattr(row, field, default)


def _aware(value: Any, field: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise TechnicalResultShapeError(f"{field} must be an ISO timestamp") from exc
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise TechnicalResultShapeError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise TechnicalResultShapeError(f"{field} must be finite")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TechnicalResultShapeError(f"{field} must be finite") from exc
    if not number == number or number in {float("inf"), float("-inf")}:
        raise TechnicalResultShapeError(f"{field} must be finite")
    return number


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def _source_ref(row: Any) -> dict[str, Any]:
    value = _value(row, "source_ref", {})
    return dict(value) if isinstance(value, Mapping) else {}


def _available_at(row: Any, source_ref: Mapping[str, Any]) -> datetime | None:
    candidates: list[datetime] = []
    for key in ("retrieved_at", "updated_at", "created_at"):
        value = _value(row, key)
        if value is None:
            value = source_ref.get(key)
        if value is not None:
            candidates.append(_aware(value, f"{key}"))
    return max(candidates) if candidates else None


def _source_status(row: Any, source_ref: Mapping[str, Any]) -> str:
    value = _value(row, "quality_status") or source_ref.get("quality_status") or source_ref.get("status")
    value = str(value or "unknown").strip().lower()
    if value in {"accepted", "pass", "valid", "verified"}:
        return "accepted"
    if value in {"observe", "provisional", "stale"}:
        return "observe"
    if value in {"blocked", "invalid", "rejected", "quarantined"}:
        return "blocked"
    return "unknown"


def _identity_ref(row: Any, source_ref: Mapping[str, Any]) -> tuple[str, str]:
    source = str(_value(row, "source") or _value(row, "source_key") or "").strip()
    instrument_type = str(source_ref.get("instrument_type") or "").strip().lower()
    if not source or not instrument_type:
        raise TechnicalResultShapeError("technical candle source and instrument_type are required")
    if not is_formal_numeric_source(source, source_ref, _value(row, "raw_path")):
        raise TechnicalResultShapeError("non-formal numeric source cannot become technical authority")
    if not is_xauusd_spot_identity(asset=str(_value(row, "asset") or ""), source=source, source_ref=source_ref):
        raise TechnicalResultShapeError("technical result requires the XAUUSD spot identity")
    if instrument_type.startswith("futures") or str(source_ref.get("provider_symbol") or "").upper() == "GC=F":
        raise TechnicalResultShapeError("GC futures cannot be persisted as XAUUSD technical data")
    return source, instrument_type


def build_technical_result_from_candles(
    candles: Iterable[Any],
    *,
    analysis_cutoff: datetime,
    asset: str = "XAUUSD",
    timeframe: str = "1d",
    trade_date: date | str | None = None,
    schema_version: str = TECHNICAL_SCHEMA_VERSION,
    rule_version: str = TECHNICAL_RULE_VERSION,
    computed_at: datetime | None = None,
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
) -> TechnicalBuild:
    """Build named technical fields from already-selected exact candle rows."""

    cutoff = _aware(analysis_cutoff, "analysis_cutoff")
    normalized_asset = str(asset).strip().upper()
    normalized_timeframe = str(timeframe).strip().lower()
    if normalized_asset != "XAUUSD":
        raise TechnicalResultShapeError("technical result currently supports XAUUSD only")
    if normalized_timeframe != "1d":
        raise TechnicalResultShapeError("technical result requires the daily 1d timeframe")
    rows = list(candles)
    if not rows:
        raise TechnicalResultShapeError("exact DWD candle rows are required")

    normalized: list[dict[str, Any]] = []
    source_key: str | None = None
    instrument_type: str | None = None
    source_statuses: list[str] = []
    for index, row in enumerate(rows):
        row_asset = str(_value(row, "asset") or "").strip().upper()
        row_timeframe = str(_value(row, "timeframe") or "").strip().lower()
        if row_asset != normalized_asset or row_timeframe != normalized_timeframe:
            raise TechnicalResultShapeError("technical candle asset/timeframe scope mismatch")
        ref = _source_ref(row)
        source, row_instrument_type = _identity_ref(row, ref)
        if source_key is None:
            source_key = source
            instrument_type = row_instrument_type
        elif source != source_key or row_instrument_type != instrument_type:
            raise TechnicalResultShapeError("technical inputs must share one exact source/instrument scope")
        open_time = _aware(_value(row, "open_time"), f"candles[{index}].open_time")
        values = {field: _number(_value(row, field), f"candles[{index}].{field}") for field in ("open", "high", "low", "close")}
        if values["low"] > values["high"] or not values["low"] <= values["open"] <= values["high"] or not values["low"] <= values["close"] <= values["high"]:
            raise TechnicalResultShapeError(f"candles[{index}] has invalid OHLC bounds")
        available_at = _available_at(row, ref)
        if available_at is None:
            raise TechnicalResultShapeError("exact candle availability timestamp is required")
        closed_at = open_time + _DAILY
        if closed_at > cutoff or available_at > cutoff:
            raise TechnicalResultShapeError("future or incomplete candle cannot become technical authority")
        fact_id = _value(row, "warehouse_fact_id")
        if fact_id is None:
            raise TechnicalResultShapeError("exact warehouse_fact_id is required for technical persistence")
        normalized.append({
            "source_row": row,
            "ordinal": index,
            "role": "history",
            "warehouse_fact_id": int(fact_id),
            "batch_id": _value(row, "batch_id"),
            "source_record_id": str(_value(row, "id") or _value(row, "source_record_id") or "").strip(),
            "version_sha256": str(_value(row, "version_sha256") or "").strip(),
            "asset": row_asset,
            "source_key": source,
            "timeframe": row_timeframe,
            "open_time": open_time,
            "closed_at": closed_at,
            "available_at": available_at,
            **values,
            "source_url": ref.get("source_url"),
            "source_reference": ref.get("reference"),
            "raw_path": _value(row, "raw_path") or ref.get("raw_path"),
            "source_status": _source_status(row, ref),
            "instrument_type": row_instrument_type,
        })
        source_statuses.append(normalized[-1]["source_status"])
    normalized.sort(key=lambda item: item["open_time"])
    if any(not row["source_record_id"] or len(row["version_sha256"]) != 64 for row in normalized):
        raise TechnicalResultShapeError("exact source_record_id and version_sha256 are required")
    for ordinal, row in enumerate(normalized):
        row["ordinal"] = ordinal
        row["role"] = "current" if ordinal == len(normalized) - 1 else "history"
    latest = normalized[-1]
    latest_date = latest["open_time"].date()
    requested_date = latest_date if trade_date is None else (date.fromisoformat(trade_date) if isinstance(trade_date, str) else trade_date)
    if requested_date < latest_date or requested_date > cutoff.date():
        raise TechnicalResultShapeError("trade_date must contain the latest exact observation and be within cutoff")
    refs = [
        {
            "source": row["source_key"],
            "source_url": row["source_url"],
            "raw_path": row["raw_path"],
            "retrieved_at": row["available_at"].isoformat(),
            "provider_symbol": _source_ref(row["source_row"]).get("provider_symbol"),
            "instrument_type": row["instrument_type"],
        }
        for row in normalized
    ]
    built = build_technical_snapshot_from_candles(normalized, source_refs=refs)
    snapshot = dict(built["snapshot"])
    structure = built["price_structure"]
    quality_source = "blocked" if "blocked" in source_statuses else "unknown" if "unknown" in source_statuses else "observe" if "observe" in source_statuses else "accepted"
    source_refs = [dict(ref) for ref in refs]
    output = {
        "reference_price": snapshot["price"],
        "open": built["open"],
        "high": built["high"],
        "low": built["low"],
        "close": built["close"],
        "previous_close": snapshot.get("previous_price"),
        "daily_change": snapshot.get("daily_change"),
        "daily_range": snapshot.get("daily_range"),
        "ma20": snapshot.get("ma20"),
        "ma50": snapshot.get("ma50"),
        "rsi14": snapshot.get("rsi14"),
        "atr14": snapshot.get("atr14"),
        "trend": snapshot.get("trend", "neutral"),
        "volatility": snapshot.get("volatility", "normal"),
        "indicator_method": snapshot.get("indicator_method", ""),
        "rsi14_note": snapshot.get("rsi14_note", ""),
        "atr14_note": snapshot.get("atr14_note", ""),
        "structure_status": structure.get("status", "unavailable"),
        "structure_as_of": structure.get("as_of"),
        "structure_previous_date": structure.get("previous_date"),
        "history_sessions": structure.get("history_sessions", len(normalized)),
    }
    computed = _aware(computed_at or cutoff, "computed_at")
    header = {
        "asset": normalized_asset,
        "timeframe": normalized_timeframe,
        "source_key": source_key,
        "instrument_type": instrument_type,
        "trade_date": requested_date,
        "observation_time": latest["open_time"],
        "analysis_cutoff": cutoff,
        "schema_version": schema_version,
        "rule_version": rule_version,
        "status": "ready" if quality_source in {"accepted", "observe"} else "unavailable",
        "quality_status": "pass" if quality_source == "accepted" else "unknown" if quality_source == "observe" else "fail" if quality_source == "blocked" else "unknown",
        "quality_reason": None if quality_source == "accepted" else f"source_status:{quality_source}",
        "source_status": quality_source,
        "source_reason": None if quality_source == "accepted" else f"source_status:{quality_source}",
        "input_identity_status": "proven",
        "publishable": quality_source == "accepted",
        "research_snapshot_id": research_snapshot_id,
        "research_report_id": research_report_id,
        "computed_at": computed,
        "persisted_at": computed,
        "source_refs": source_refs,
    }
    return TechnicalBuild(
        header=header,
        output=output,
        inputs=tuple({key: value for key, value in row.items() if key != "source_row"} for row in normalized),
        levels=tuple(built["levels"]),
    )


def _assert_exact_dwd_inputs(session: Session, inputs: Sequence[Mapping[str, Any]], *, cutoff: datetime) -> None:
    """Re-read each input by its warehouse PK and reject any lineage drift."""

    for index, input_row in enumerate(inputs):
        fact_id = int(input_row["warehouse_fact_id"])
        selected = session.execute(
            select(CandleFact, AssetDimension.code, SourceDimension.source_key)
            .join(AssetDimension, CandleFact.asset_id == AssetDimension.id)
            .join(SourceDimension, CandleFact.source_id == SourceDimension.id)
            .where(CandleFact.id == fact_id)
        ).one_or_none()
        if selected is None:
            raise TechnicalResultShapeError(f"CandleFact {fact_id} does not exist")
        fact, actual_asset, actual_source = selected
        actual_available_candidates = [value for value in (fact.retrieved_at, fact.updated_at, fact.created_at) if value is not None]
        if not actual_available_candidates:
            raise TechnicalResultShapeError("CandleFact availability is unproven")
        actual_available = max(
            value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
            for value in actual_available_candidates
        )
        actual_open_time = fact.open_time.replace(tzinfo=UTC) if fact.open_time.tzinfo is None else fact.open_time.astimezone(UTC)
        expected = {
            "source_record_id": fact.source_record_id,
            "version_sha256": fact.version_sha256,
            "batch_id": fact.batch_id,
            "asset": actual_asset,
            "source_key": actual_source,
            "timeframe": fact.timeframe.lower(),
            "open_time": actual_open_time,
            "closed_at": actual_open_time + _DAILY,
            "available_at": actual_available,
            "open": fact.open,
            "high": fact.high,
            "low": fact.low,
            "close": fact.close,
        }
        for field, actual in expected.items():
            supplied = input_row[field]
            if field in {"open_time", "closed_at", "available_at"}:
                supplied = _aware(supplied, field)
            elif field in {"open", "high", "low", "close"}:
                if _decimal(supplied) != _decimal(actual):
                    raise TechnicalResultShapeError(f"technical input {index} {field} differs from CandleFact")
                continue
            elif field == "timeframe":
                supplied = str(supplied).lower()
            if supplied != actual:
                raise TechnicalResultShapeError(f"technical input {index} {field} differs from CandleFact")
        if input_row["closed_at"] > cutoff:
            raise TechnicalResultShapeError("technical input closes after analysis_cutoff")
        if actual_available > cutoff:
            raise TechnicalResultShapeError("technical input became available after analysis_cutoff")
        actual_status = str(fact.quality_status or "unknown").lower()
        expected_status = input_row["source_status"]
        actual_source_status = (
            "accepted" if actual_status in {"accepted", "pass", "valid", "verified"}
            else "observe" if actual_status in {"observe", "provisional", "stale"}
            else "blocked" if actual_status in {"blocked", "invalid", "rejected", "quarantined"}
            else "unknown"
        )
        if expected_status != actual_source_status:
            raise TechnicalResultShapeError("technical input quality status differs from CandleFact")
        actual_instrument = str(fact.instrument_type or "").strip().lower()
        if actual_instrument and actual_instrument != str(input_row["instrument_type"]).strip().lower():
            raise TechnicalResultShapeError("technical input instrument identity differs from CandleFact")
        if str(fact.provider_symbol or "").strip().upper() == "GC=F":
            raise TechnicalResultShapeError("GC futures cannot become XAUUSD technical authority")


def persist_technical_result(
    session: Session,
    *,
    candles: Iterable[Any] | None = None,
    build: TechnicalBuild | None = None,
    analysis_cutoff: datetime | None = None,
    trade_date: date | str | None = None,
    schema_version: str = TECHNICAL_SCHEMA_VERSION,
    rule_version: str = TECHNICAL_RULE_VERSION,
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
) -> TechnicalResult:
    """Validate exact warehouse lineage, then stage the immutable result."""

    if build is None:
        if candles is None or analysis_cutoff is None:
            raise TechnicalResultShapeError("candles and analysis_cutoff are required")
        build = build_technical_result_from_candles(
            candles,
            analysis_cutoff=analysis_cutoff,
            trade_date=trade_date,
            schema_version=schema_version,
            rule_version=rule_version,
            research_snapshot_id=research_snapshot_id,
            research_report_id=research_report_id,
        )
    cutoff = _aware(build.header["analysis_cutoff"], "analysis_cutoff")
    _assert_exact_dwd_inputs(session, build.inputs, cutoff=cutoff)
    return _persist_technical_result(
        session,
        header=build.header,
        output=build.output,
        inputs=build.inputs,
        levels=build.levels,
    )


def publish_technical_result(
    session: Session,
    *,
    result_id: str,
    channel: str = "market",
    asset: str = "XAUUSD",
    timeframe: str = "1d",
    trade_date: date,
    run_id: str,
    analysis_cutoff: datetime,
    requested_at: datetime | None = None,
    status: str = "ready",
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
    reason: str | None = None,
) -> TechnicalPublication:
    """Append a publication event; caller owns the transaction/commit."""

    return _persist_technical_publication(
        session,
        channel=channel,
        asset=asset,
        timeframe=timeframe,
        trade_date=trade_date,
        run_id=run_id,
        requested_at=requested_at or analysis_cutoff,
        analysis_cutoff=analysis_cutoff,
        status=status,
        result_id=result_id,
        research_snapshot_id=research_snapshot_id,
        research_report_id=research_report_id,
        reason=reason,
    )


def persist_and_publish_technical_result(
    session: Session,
    *,
    candles: Iterable[Any],
    analysis_cutoff: datetime,
    trade_date: date | str | None,
    run_id: str,
    requested_at: datetime | None = None,
    channel: str = "market",
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
) -> tuple[TechnicalResult, TechnicalPublication]:
    build = build_technical_result_from_candles(
        candles,
        analysis_cutoff=analysis_cutoff,
        trade_date=trade_date,
        research_snapshot_id=research_snapshot_id,
        research_report_id=research_report_id,
    )
    result = persist_technical_result(session, build=build)
    publication_status = "ready" if result.status == "ready" else "unavailable"
    publication = publish_technical_result(
        session,
        result_id=result.result_id,
        channel=channel,
        asset=result.asset,
        timeframe=result.timeframe,
        trade_date=result.trade_date,
        run_id=run_id,
        analysis_cutoff=result.analysis_cutoff,
        requested_at=requested_at,
        status=publication_status,
        research_snapshot_id=research_snapshot_id,
        research_report_id=research_report_id,
        reason=None if publication_status == "ready" else (result.quality_reason or "technical inputs unavailable"),
    )
    return result, publication


def persist_latest_technical_result(
    session: Session,
    *,
    analysis_cutoff: datetime,
    run_id: str,
    trade_date: date | str | None = None,
    requested_at: datetime | None = None,
    source: str | None = None,
    limit: int = 100,
    channel: str = "market",
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
) -> tuple[TechnicalResult, TechnicalPublication]:
    """Select DWD bars through the existing PIT reader, then persist/publish."""

    candles = load_closed_technical_candles(
        session,
        analysis_cutoff=analysis_cutoff,
        limit=limit,
        source=source,
    )
    if not candles:
        raise TechnicalResultShapeError("no completed PIT technical candles are available")
    return persist_and_publish_technical_result(
        session,
        candles=candles,
        analysis_cutoff=analysis_cutoff,
        trade_date=trade_date,
        run_id=run_id,
        requested_at=requested_at,
        channel=channel,
        research_snapshot_id=research_snapshot_id,
        research_report_id=research_report_id,
    )


def persist_technical_run_snapshot(
    session: Session,
    *,
    analysis_cutoff: datetime,
    trade_date: date | str,
    run_id: str,
    requested_at: datetime | None = None,
    source: str | None = None,
    limit: int = 100,
    channel: str = "market",
    research_snapshot_id: str | None = None,
    research_report_id: str | None = None,
) -> tuple[TechnicalResult | None, TechnicalPublication]:
    """Materialize one runner-owned technical publication in a savepoint.

    A missing closed/PIT candle set is a durable unavailable event rather than
    an implicit fallback to an older result.  A worker error emits a failed
    event when the technical schema is usable; the caller still owns the outer
    transaction and decides when to commit it.
    """

    cutoff = _aware(analysis_cutoff, "analysis_cutoff")
    requested = requested_at or cutoff
    try:
        with session.begin_nested():
            candles = load_closed_technical_candles(
                session,
                analysis_cutoff=cutoff,
                limit=limit,
                source=source,
            )
            if not candles:
                publication = publish_technical_result(
                    session,
                    result_id=None,  # type: ignore[arg-type]
                    channel=channel,
                    asset="XAUUSD",
                    timeframe="1d",
                    trade_date=date.fromisoformat(trade_date) if isinstance(trade_date, str) else trade_date,
                    run_id=run_id,
                    requested_at=requested,
                    analysis_cutoff=cutoff,
                    status="unavailable",
                    research_snapshot_id=research_snapshot_id,
                    research_report_id=research_report_id,
                    reason="no_completed_pit_candles",
                )
                return None, publication
            return persist_and_publish_technical_result(
                session,
                candles=candles,
                analysis_cutoff=cutoff,
                trade_date=trade_date,
                run_id=run_id,
                requested_at=requested,
                channel=channel,
                research_snapshot_id=research_snapshot_id,
                research_report_id=research_report_id,
            )
    except Exception as exc:
        # The first savepoint is rolled back.  Keep the current request from
        # falling back to an older ready event whenever the schema itself is
        # usable; schema-unavailable errors remain visible to the outer runner.
        with session.begin_nested():
            publication = publish_technical_result(
                session,
                result_id=None,  # type: ignore[arg-type]
                channel=channel,
                asset="XAUUSD",
                timeframe="1d",
                trade_date=date.fromisoformat(trade_date) if isinstance(trade_date, str) else trade_date,
                run_id=run_id,
                requested_at=requested,
                analysis_cutoff=cutoff,
                status="failed",
                research_snapshot_id=research_snapshot_id,
                research_report_id=research_report_id,
                reason=f"{type(exc).__name__}: technical persistence failed",
            )
            return None, publication
