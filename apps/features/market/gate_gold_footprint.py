"""Build a price-by-time footprint from one Gate XAU_USDT public trades page."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from math import floor, isfinite

_PAGE_LIMIT = 1000
_COLUMN_SECONDS = 300
_COLUMN_COUNT = 12
_MAX_ROWS = 20


def _number(trade: dict, field: str) -> Fraction:
    try:
        value = Decimal(str(trade.get(field)))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid Gate trade {field}") from exc
    if not value.is_finite():
        raise ValueError(f"Non-finite Gate trade {field}")
    native = float(value)
    if not isfinite(native) or (value and not native):
        raise ValueError(f"Gate trade {field} is out of numeric range")
    return Fraction(value)


def _json_number(value: int | Fraction) -> int | float:
    return int(value) if value.denominator == 1 else float(value)


def _totals(sizes: list[Fraction], *, limited: bool = False) -> dict:
    if limited and not sizes:
        return {"buy": None, "sell": None, "delta": None, "trades": 0}
    buy = sum(size for size in sizes if size > 0)
    sell = -sum(size for size in sizes if size < 0)
    return {
        "buy": _json_number(buy),
        "sell": _json_number(sell),
        "delta": _json_number(buy - sell),
        "trades": len(sizes),
    }


def build_gate_footprint(trades: list[dict], *, end: int) -> dict:
    """Aggregate unique trades in [end - 3600, end) with volume in contracts.

    A full source page indicates incomplete coverage even after deduplication.
    Malformed records and inconsistent duplicates raise ValueError.
    """
    start = end - _COLUMN_SECONDS * _COLUMN_COUNT
    limited = len(trades) >= _PAGE_LIMIT
    unique: dict[Fraction, tuple[Fraction, Fraction, Fraction]] = {}
    for trade in trades:
        if trade.get("contract") != "XAU_USDT":
            raise ValueError("Expected Gate trade contract XAU_USDT")
        trade_id = _number(trade, "id")
        if trade_id <= 0 or trade_id.denominator != 1:
            raise ValueError("Expected a positive integer Gate trade id")
        timestamp = _number(trade, "create_time")
        price = _number(trade, "price")
        size = _number(trade, "size")
        if price <= 0 or size == 0:
            raise ValueError("Expected a positive Gate trade price and nonzero size")
        record = (timestamp, price, size)
        if unique.setdefault(trade_id, record) != record:
            raise ValueError(f"Conflicting Gate trade id {trade_id}")

    records = [(time, floor(price * 100), size) for time, price, size in unique.values() if start <= time < end]
    column_sizes: list[list[Fraction]] = [[] for _ in range(_COLUMN_COUNT)]
    rows = []
    step_cents = 1
    first_trade_at = last_trade_at = None
    if records:
        first_trade_at = _json_number(min(time for time, _, _ in records))
        last_trade_at = _json_number(max(time for time, _, _ in records))
        price_cents = [cents for _, cents, _ in records]
        low, high = min(price_cents), max(price_cents)
        # Round the width up in cents so aligned bands fit within the row limit.
        step_cents = max(1, (high - low + _MAX_ROWS - 2) // (_MAX_ROWS - 1))
        cell_sizes: dict[tuple[int, int], list[Fraction]] = defaultdict(list)
        for time, cents, size in records:
            column = (time - start) // _COLUMN_SECONDS
            band = cents // step_cents
            column_sizes[column].append(size)
            cell_sizes[band, column].append(size)

        for band in range(high // step_cents, low // step_cents - 1, -1):
            buckets = [cell_sizes.get((band, column), []) for column in range(_COLUMN_COUNT)]
            rows.append(
                {
                    "low": band * step_cents / 100,
                    "high": (band + 1) * step_cents / 100,
                    "total": _json_number(sum(abs(size) for bucket in buckets for size in bucket)),
                    "cells": [_totals(bucket) if bucket else None for bucket in buckets],
                }
            )

    return {
        "status": "limited" if limited else "available" if records else "empty",
        "start": start,
        "end": end,
        "step": step_cents / 100,
        "trade_count": len(records),
        "first_trade_at": first_trade_at,
        "last_trade_at": last_trade_at,
        "rows": rows,
        "columns": [
            {"time": start + column * _COLUMN_SECONDS, **_totals(sizes, limited=limited)}
            for column, sizes in enumerate(column_sizes)
        ],
    }
