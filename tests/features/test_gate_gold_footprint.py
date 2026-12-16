import json

import pytest

from apps.features.market.gate_gold_footprint import build_gate_footprint

_END = 1797133500
_START = _END - 3600


def _trade(trade_id=1, *, time=_START, price="3734.00", size=1):
    return {
        "id": trade_id,
        "contract": "XAU_USDT",
        "create_time": time,
        "create_time_ms": _END,
        "price": price,
        "size": size,
    }


def test_half_open_time_and_price_bands_conserve_contracts():
    trades = [
        _trade(7, time=_END - 0.001, price="3734.01", size=5),
        _trade(6, time=_START + 300, price="3734.01", size="-11"),
        _trade(4, time=_START + 299.999, price="3734.009", size=2),
        _trade(2, time=_START, price=3734, size="-3"),
        _trade("2", time=str(_START), price="3734.00", size=-3),
        _trade(1, time=_START - 0.001, price="9999", size=99),
        _trade(8, time=_END, price="9999", size=-99),
    ]
    result = build_gate_footprint(trades, end=_END)

    assert result["status"] == "available"
    assert (result["start"], result["end"], result["step"]) == (_START, _END, 0.01)
    assert result["trade_count"] == 4
    assert (result["first_trade_at"], result["last_trade_at"]) == (_START, _END - 0.001)
    assert [column["time"] for column in result["columns"]] == list(range(_START, _END, 300))
    high, low = result["rows"]
    assert (high["low"], high["high"], high["total"]) == (3734.01, 3734.02, 16)
    assert (low["low"], low["high"], low["total"]) == (3734, 3734.01, 5)
    assert high["cells"][0] is None
    assert low["cells"][0] == {"buy": 2, "sell": 3, "delta": -1, "trades": 2}
    assert high["cells"][1] == {"buy": 0, "sell": 11, "delta": -11, "trades": 1}
    assert high["cells"][-1] == {"buy": 5, "sell": 0, "delta": 5, "trades": 1}
    assert result["columns"][2] == {"time": _START + 600, "buy": 0, "sell": 0, "delta": 0, "trades": 0}
    for field, total in {"buy": 7, "sell": 14, "delta": -7, "trades": 4}.items():
        assert sum(column[field] for column in result["columns"]) == total
        assert sum(cell[field] for row in result["rows"] for cell in row["cells"] if cell is not None) == total
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_wide_price_range_has_bounded_cent_bands():
    result = build_gate_footprint([_trade(price="3733.28"), _trade(2, price="4135.34")], end=_END)
    rows = result["rows"]

    assert 12 <= len(rows) <= 20
    assert result["step"] > 0.01
    assert result["step"] * 100 == pytest.approx(round(result["step"] * 100))
    assert rows[0]["low"] <= 4135.34 < rows[0]["high"]
    assert rows[-1]["low"] <= 3733.28 < rows[-1]["high"]
    assert all(upper["low"] == lower["high"] for upper, lower in zip(rows, rows[1:]))
    assert all(row["cells"] == [None] * 12 for row in rows[1:-1])


@pytest.mark.parametrize("page_count", [999, 1000])
def test_page_limit_uses_raw_page_size_before_deduplication(page_count):
    trades = [_trade(trade_id, time=_END - 1, size=-1) for trade_id in range(1, page_count)]
    result = build_gate_footprint(trades + [trades[0]], end=_END)

    assert result["status"] == ("limited" if page_count == 1000 else "available")
    assert result["trade_count"] == page_count - 1
    empty_volume = None if page_count == 1000 else 0
    for column in result["columns"][:-1]:
        assert (column["buy"], column["sell"], column["delta"], column["trades"]) == (empty_volume,) * 3 + (0,)
    assert result["columns"][-1] == {
        "time": _END - 300,
        "buy": 0,
        "sell": page_count - 1,
        "delta": 1 - page_count,
        "trades": page_count - 1,
    }


@pytest.mark.parametrize("trades", [[], [_trade(time=_END)]])
def test_empty_window(trades):
    result = build_gate_footprint(trades, end=_END)

    assert result["status"] == "empty"
    assert result["trade_count"] == 0
    assert result["first_trade_at"] is result["last_trade_at"] is None
    assert result["rows"] == []
    assert len(result["columns"]) == 12


def test_fractional_sizes_sum_before_json_conversion():
    trades = [_trade(size="0.1"), _trade(2, size="0.2"), _trade(3, size="-0.3")]
    result = build_gate_footprint(trades, end=_END)

    assert result["columns"][0] == {"time": _START, "buy": 0.3, "sell": 0.3, "delta": 0, "trades": 3}
    assert result["rows"][0]["total"] == 0.6


@pytest.mark.parametrize("field, value", [("size", -1), ("price", "3734.01"), ("create_time", _START + 0.001)])
def test_same_id_with_conflicting_trade_data_raises(field, value):
    with pytest.raises(ValueError, match="Conflicting Gate trade id"):
        build_gate_footprint([_trade(), _trade("1") | {field: value}], end=_END)


@pytest.mark.parametrize(
    "field, value",
    [
        ("contract", "BTC_USDT"),
        ("id", None),
        ("id", "1.5"),
        ("create_time", "NaN"),
        ("create_time", float("inf")),
        ("size", "-Infinity"),
        ("size", 0),
        ("price", "NaN"),
        ("price", "0"),
        ("price", "-30"),
        ("price", "bad"),
    ],
)
def test_invalid_trade_raises(field, value):
    with pytest.raises(ValueError, match=field):
        build_gate_footprint([_trade() | {field: value}], end=_END)
