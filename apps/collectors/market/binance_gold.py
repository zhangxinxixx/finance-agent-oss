"""Public Binance USDⓈ-M XAUUSDT perpetual observations.

Kline base volumes and OI quantities use XAU. Quote volumes use USDT.
Historical OI value is Binance's published total notional for this USDT-quoted
contract (sumOpenInterestValue / sum_open_interest_value), without repricing.
Instantaneous OI has no notional. Funding rates are settled decimal fractions.
"""

import csv
import hashlib
import io
import json
from collections.abc import Iterator
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

import httpx

from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle

SYMBOL = "XAUUSDT"
_REST = "https://fapi.binance.com"
_ARCHIVE = "https://data.binance.vision/data/futures/um"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_KLINE_FIELDS = (
    "open_time", "open", "high", "low", "close", "volume", "close_time",
    "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore",
)
_ARCHIVE_FIELDS = {
    "kline": _KLINE_FIELDS,
    "oi": ("create_time", "symbol", "sum_open_interest", "sum_open_interest_value"),
    "funding": ("calc_time", "funding_interval_hours", "last_funding_rate"),
}


def _sources(day: date | None, cutoff: datetime, include_history: bool) -> tuple[tuple[str, str], ...]:
    if day is not None:
        return (
            ("kline", f"{_ARCHIVE}/daily/klines/{SYMBOL}/1m/{SYMBOL}-1m-{day}.zip"),
            ("oi", f"{_ARCHIVE}/daily/metrics/{SYMBOL}/{SYMBOL}-metrics-{day}.zip"),
            ("funding", f"{_ARCHIVE}/monthly/fundingRate/{SYMBOL}/{SYMBOL}-fundingRate-{day:%Y-%m}.zip"),
        )
    end_ms = int(cutoff.timestamp()) * 1000 - 1
    current = (
        ("kline", f"{_REST}/fapi/v1/klines?symbol={SYMBOL}&interval=1m&endTime={end_ms}&limit=15"),
        ("oi", f"{_REST}/fapi/v1/openInterest?symbol={SYMBOL}"),
    )
    if not include_history:
        return current
    return (*current, ("oi", f"{_REST}/futures/data/openInterestHist?symbol={SYMBOL}&period=5m&limit=12"),
            ("funding", f"{_REST}/fapi/v1/fundingRate?symbol={SYMBOL}&limit=8"))


def _number(value: object) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"invalid decimal: {value!r}") from exc
    if not number.is_finite():
        raise ValueError(f"non-finite decimal: {value!r}")
    return number


def _optional_number(value: object) -> Decimal | None:
    return None if value is None or value == "" else _number(value)


def _utc_ms(value: object) -> datetime:
    milliseconds = int(str(value))
    if not 10**12 <= milliseconds < 10**13:
        raise ValueError("expected a Binance millisecond timestamp")
    return _EPOCH + timedelta(milliseconds=milliseconds)


def _symbol(value: object) -> None:
    if value != SYMBOL:
        raise ValueError(f"expected {SYMBOL}, received symbol {value!r}")


def _kline(record: dict, cutoff: datetime) -> dict | None:
    open_time = _utc_ms(record["open_time"])
    close_time = _utc_ms(record["close_time"])
    if open_time.second or open_time.microsecond or close_time - open_time != timedelta(milliseconds=59_999):
        raise ValueError("invalid Binance 1m kline time bounds")
    if close_time >= cutoff:
        return None
    row = {
        "event_time": open_time,
        **{field: _number(record[field]) for field in (
            "open", "high", "low", "close", "volume", "quote_volume", "taker_buy_volume", "taker_buy_quote_volume",
        )},
        "trade_count": int(str(record["count"])),
    }
    if not (0 < row["low"] <= min(row["open"], row["close"]) <= max(row["open"], row["close"]) <= row["high"]):
        raise ValueError("inconsistent Binance OHLC")
    if (not 0 <= row["taker_buy_volume"] <= row["volume"]
            or not 0 <= row["taker_buy_quote_volume"] <= row["quote_volume"] or row["trade_count"] < 0):
        raise ValueError("inconsistent Binance trade count or taker volume")
    return row


def _oi(time: datetime, interval: str, quantity: object, notional: object) -> dict:
    row = {
        "event_time": time, "interval": interval,
        "open_interest": _number(quantity), "open_interest_quote": _optional_number(notional),
    }
    if row["open_interest"] < 0 or (row["open_interest_quote"] is not None and row["open_interest_quote"] < 0):
        raise ValueError("negative Binance open interest")
    return row


def _funding(time: datetime, rate: object, mark_price: object, hours: str | None = None) -> dict:
    interval_hours = int(hours) if hours is not None else None
    if interval_hours is not None and interval_hours <= 0:
        raise ValueError("expected a positive Binance funding interval")
    return {"event_time": time, "funding_rate": _number(rate), "mark_price": _optional_number(mark_price),
            "interval_hours": interval_hours}


def _live_rows(kind: str, path: str, body: bytes, cutoff: datetime) -> Iterator[dict]:
    data = json.loads(body, parse_float=Decimal)
    if path == "/fapi/v1/openInterest":
        if not isinstance(data, dict):
            raise ValueError("expected a current OI object")
        _symbol(data["symbol"])
        yield _oi(_utc_ms(data["time"]), "instant", data["openInterest"], None)
        return
    if not isinstance(data, list):
        raise ValueError(f"expected an array from {path}")
    for item in data:
        if kind == "kline":
            if not isinstance(item, list):
                raise ValueError("expected positional Binance kline fields")
            row = _kline(dict(zip(_KLINE_FIELDS, item, strict=True)), cutoff)
            if row is not None:
                yield row
        else:
            if not isinstance(item, dict):
                raise ValueError(f"expected an object in {path}")
            _symbol(item["symbol"])
            if kind == "oi":
                yield _oi(_utc_ms(item["timestamp"]), "5m", item["sumOpenInterest"], item.get("sumOpenInterestValue"))
            else:
                yield _funding(_utc_ms(item["fundingTime"]), item["fundingRate"], item.get("markPrice"))


def _archive_rows(kind: str, filename: str, body: bytes, day: date, cutoff: datetime) -> Iterator[dict]:
    csv_name = Path(filename).with_suffix(".csv").name
    with ZipFile(io.BytesIO(body)) as archive:
        if archive.namelist() != [csv_name]:
            raise ValueError(f"expected a single member named {csv_name}")
        with archive.open(csv_name) as member, io.TextIOWrapper(member, encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source, strict=True)
            missing = set(_ARCHIVE_FIELDS[kind]).difference(reader.fieldnames or ())
            if missing:
                raise ValueError(f"{csv_name} missing CSV columns: {', '.join(sorted(missing))}")
            for record in reader:
                if "symbol" in record:
                    _symbol(record["symbol"])
                if kind == "funding":
                    time = _utc_ms(record["calc_time"])
                    if (time.year, time.month) != (day.year, day.month):
                        raise ValueError(f"{csv_name} contains an out-of-month funding time")
                    if time.date() == day:
                        yield _funding(time, record["last_funding_rate"], None, record["funding_interval_hours"])
                    continue
                if kind == "oi":
                    time = datetime.strptime(record["create_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
                    row = _oi(time, "5m", record["sum_open_interest"], record["sum_open_interest_value"])
                else:
                    row = _kline(record, cutoff)
                    if row is None:
                        continue
                if row["event_time"].date() != day:
                    raise ValueError(f"{csv_name} contains an out-of-day observation")
                yield row


def _save(root: Path, relative: Path, body: bytes) -> None:
    # The immutable writer's text encoding compares existing bytes verbatim, including ZIPs.
    write_immutable_artifact_bundle([ImmutableArtifactItem(root / relative, body, "text")], storage_root=root)


def iter_binance_gold(
    *, storage_root: Path, archive_date: date | None = None, client: httpx.Client | None = None,
    include_history: bool = True,
) -> Iterator[dict]:
    """Yield each source independently. archive_date selects a single UTC day."""
    cutoff = datetime.now(UTC).replace(second=0, microsecond=0)
    context = nullcontext(client) if client is not None else httpx.Client(
        timeout=20, headers={"User-Agent": "finance-agent/0.1"}
    )
    with context as caller:
        for kind, url in _sources(archive_date, cutoff, include_history):
            path = httpx.URL(url).path
            filename = Path(path).name
            if archive_date is None:
                filename = f"{SYMBOL}-{filename}.json"
            result = {"kind": kind, "source_url": url, "raw_path": None, "rows": [], "error": None}
            retrieved_at = datetime.now(UTC)
            try:
                response = caller.get(url, follow_redirects=False)
                retrieved_at = datetime.now(UTC)
                response.raise_for_status()
                body = response.content
                digest = hashlib.sha256(body).hexdigest()
                relative = Path("raw/market/binance_gold") / SYMBOL / digest / filename
                _save(storage_root, relative, body)
                result["raw_path"] = relative.as_posix()
                if archive_date is None:
                    records = _live_rows(kind, path, body, cutoff)
                else:
                    checksum = caller.get(url + ".CHECKSUM", follow_redirects=False)
                    checksum.raise_for_status()
                    if checksum.content.split() != [digest.encode("ascii"), filename.encode("ascii")]:
                        raise ValueError(f"SHA-256 checksum or filename mismatch for {filename}")
                    _save(storage_root, relative.with_suffix(".zip.CHECKSUM"), checksum.content)
                    records = _archive_rows(kind, filename, body, archive_date, cutoff)
                rows = sorted(records, key=lambda row: row["event_time"])
                if not rows:
                    raise ValueError(f"no {kind} observations for {archive_date or 'live request'}")
                if rows[-1]["event_time"] > retrieved_at:
                    raise ValueError(f"future {kind} event time")
                result["rows"] = rows
            except (
                httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError, OSError, BadZipFile, ZlibError, csv.Error,
            ) as exc:
                result["error"] = f"{type(exc).__name__}: {exc}"
                if isinstance(exc, httpx.HTTPStatusError):
                    result["http_status"] = exc.response.status_code
            yield {**result, "retrieved_at": retrieved_at}
