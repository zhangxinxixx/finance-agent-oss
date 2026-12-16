from decimal import Decimal, localcontext

import pytest

from apps.features.market.gate_gold_flow import build_gate_flow_24h

STEP = 900
END = 1_797_133_500
START = END - 96 * STEP
BEFORE = START - STEP


def _row(stamp: int, **overrides) -> dict:
    return {
        "time": stamp,
        "mark_price": 3734.58,
        "open_interest": 400,
        "top_long_size": 90,
        "top_short_size": 80,
        "long_users": 12,
        "short_users": 10,
        "long_taker_size": "7",
        "short_taker_size": 9,
        "long_liq_size": 0,
        "short_liq_size": 2,
        **overrides,
    }


def test_complete_window_sorts_buckets_and_excludes_open_tail():
    opening = _row(
        BEFORE,
        mark_price="3735.00",
        open_interest=405,
        top_long_size=85,
        top_short_size=84,
        long_users=11,
        short_users=12,
    )
    first = _row(START, long_taker_size="0", short_taker_size=0, short_liq_size=0)
    rows = [opening, first, *(_row(stamp) for stamp in range(START + STEP, END, STEP))]
    rows += [_row(BEFORE - STEP, open_interest=999_999), _row(END, long_taker_size=999_999)]

    result = build_gate_flow_24h(list(reversed(rows)), end=END)

    assert set(result) == {"start", "end", "observed", "points", "totals"}
    assert (result["start"], result["end"], result["observed"]) == (START, END, 96)
    assert [p["time"] for p in result["points"]] == list(range(START, END, STEP))
    assert result["points"][0] == {
        "time": START,
        "observed": True,
        "mark_price": Decimal("3734.58"),
        "price_change": Decimal("-0.42"),
        "open_interest": 400,
        "oi_change": -5,
        "top_long": 90,
        "top_long_change": 5,
        "top_short": 80,
        "top_short_change": -4,
        "long_users": 12,
        "long_users_change": 1,
        "short_users": 10,
        "short_users_change": -2,
        "buy": 0,
        "sell": 0,
        "delta": 0,
        "cvd": 0,
        "long_liq": 0,
        "short_liq": 0,
    }
    assert result["points"][1]["cvd"] == -2
    assert result["points"][-1]["cvd"] == -190
    assert result["totals"] == {
        "buy": 665,
        "sell": 855,
        "delta": -190,
        "long_liq": 0,
        "short_liq": 190,
        "oi_change": -5,
        "top_long_change": 5,
        "top_short_change": -4,
        "long_users_change": 1,
        "short_users_change": -2,
        "price_change": Decimal("-0.42"),
    }


def test_gap_stops_cvd_and_differences_require_adjacent_quarters():
    result = build_gate_flow_24h(
        [
            _row(BEFORE),
            _row(START),
            {"time": START + STEP},
            _row(START + 2 * STEP, open_interest=410),
            _row(START + 3 * STEP, open_interest=415),
            _row(END - STEP, open_interest=440),
        ],
        end=END,
    )

    first, gap, third, fourth = result["points"][:4]
    assert result["observed"] == 4
    assert first["cvd"] == -2
    assert gap["observed"] is False
    assert all(value is None for name, value in gap.items() if name not in ("time", "observed"))
    assert result["points"][4]["observed"] is False
    assert third["oi_change"] is None
    assert fourth["oi_change"] == 5
    assert third["delta"] == fourth["delta"] == -2
    assert third["cvd"] is fourth["cvd"] is result["points"][-1]["cvd"] is None
    assert result["totals"]["oi_change"] == 40
    assert result["totals"]["long_liq"] is None


def test_partial_fields_preserve_independent_totals_and_use_external_baseline():
    rows = [_row(stamp) for stamp in range(START, END, STEP)]
    rows[0].pop("long_taker_size")
    rows[1]["top_long_size"] = None
    rows[-1]["short_users"] = None
    result = build_gate_flow_24h([{"time": BEFORE, "short_users": 12, "top_long_size": 90}, *rows], end=END)

    assert result["observed"] == 96
    assert result["points"][0]["oi_change"] is None
    assert result["points"][0]["top_long_change"] == 0
    assert result["points"][1]["oi_change"] == 0
    assert result["points"][1]["top_long_change"] is result["points"][2]["top_long_change"] is None
    assert all(point["cvd"] is None for point in result["points"])
    assert result["totals"]["buy"] is result["totals"]["delta"] is None
    assert result["totals"]["sell"] == 864
    assert result["totals"]["long_liq"] == 0
    assert result["totals"]["oi_change"] is result["totals"]["short_users_change"] is None
    assert result["totals"]["top_long_change"] == 0


def test_quantities_and_derived_changes_keep_exact_integer_and_decimal_values():
    large = 10**32 + 1
    rows = [
        {"time": BEFORE, "open_interest": str(large)},
        {"time": START, "open_interest": large + 1, "long_taker_size": large, "short_taker_size": "0.125"},
        {"time": START + STEP, "long_taker_size": "0.125", "short_taker_size": 0},
        *({"time": stamp, "long_taker_size": 0, "short_taker_size": 0} for stamp in range(START + 2 * STEP, END, STEP)),
    ]
    with localcontext() as context:
        context.prec = 5
        result = build_gate_flow_24h(rows, end=END)

    first, second = result["points"][:2]
    assert type(first["buy"]) is int
    assert first["buy"] == large
    assert first["oi_change"] == 1
    assert first["delta"] == Decimal(f"{large - 1}.875")
    assert second["cvd"] == large
    assert result["totals"]["buy"] == Decimal(f"{large}.125")
    assert result["totals"]["delta"] == large


def test_equivalent_duplicates_are_counted_once():
    rows = [_row(START), _row(START, long_taker_size=7, mark_price="3734.580", lsr_taker=0.2)]

    result = build_gate_flow_24h(rows, end=END)

    assert result == build_gate_flow_24h(list(reversed(rows)), end=END)
    assert result["observed"] == 1
    assert result["points"][0]["delta"] == -2


@pytest.mark.parametrize("conflicting_value", [None, "9007199254740993"])
def test_conflicting_duplicate_raises(conflicting_value):
    first = _row(START, open_interest=9_007_199_254_740_992)
    second = _row(START, open_interest=conflicting_value)

    with pytest.raises(ValueError, match="conflicting Gate rows"):
        build_gate_flow_24h([first, second], end=END)


@pytest.mark.parametrize("rows", [[], [{"time": START, "mark_price": None}], [_row(BEFORE), _row(END)]])
def test_requires_usable_observation_in_window(rows):
    with pytest.raises(ValueError, match="no valid Gate observations"):
        build_gate_flow_24h(rows, end=END)


@pytest.mark.parametrize("end", [END + 1, float(END), str(END), True])
def test_rejects_invalid_end(end):
    with pytest.raises(ValueError, match="end must be Unix seconds"):
        build_gate_flow_24h([], end=end)


@pytest.mark.parametrize("stamp", [None, START + 1, float(START), str(START), False])
def test_rejects_invalid_timestamp(stamp):
    with pytest.raises(ValueError, match="Gate time must be Unix seconds"):
        build_gate_flow_24h([_row(stamp)], end=END)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("open_interest", True),
        ("open_interest", 9_007_199_254_740_992.0),
        ("top_long_size", "bad"),
        ("long_taker_size", -1),
        ("short_liq_size", "Infinity"),
        ("mark_price", float("nan")),
        ("long_users", "1.25"),
    ],
)
def test_rejects_invalid_source_number(field, value):
    with pytest.raises(ValueError, match=f"invalid Gate {field}"):
        build_gate_flow_24h([_row(START, **{field: value})], end=END)
