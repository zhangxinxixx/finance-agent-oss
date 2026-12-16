from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from apps.features.research.level_lifecycle import evaluate_level_interactions


PUBLISHED = datetime(2026, 7, 15, 12, tzinfo=UTC)
PERIOD = timedelta(minutes=15)


def level(role="resistance", **fields):
    return {
        "level_id": role,
        "label": "GC mapped wall",
        "zone_low": D(99),
        "zone_high": D(101),
        "reference_price": D(100),
        "initial_role": role,
        "published_at": PUBLISHED,
        **fields,
    }


# Use the same paths reflected around 100 to test both directions and all edge comparisons.
PATH = {
    "miss": (96, 98, 94, 97),
    "test": (97, 100, 96, 98),
    "break": (98, 104, 97, 103),
    "hold": (103, 105, 101, 104),
    "away": (104, 107, 103, 106),
    "sweep": (98, 103, 95, 97),
    "reclaim": (103, 104, 96, 98),
    "gap": (104, 108, 103, 106),
}


def bar(name, index, role="resistance"):
    opening, high, low, close = PATH[name]
    if role == "support":
        opening, high, low, close = 200 - opening, 200 - low, 200 - high, 200 - close
    at = PUBLISHED + index * PERIOD
    return {"open_time": at - PERIOD, "close_at": at, "open": opening, "high": high, "low": low, "close": close}


@pytest.mark.parametrize("role", ["resistance", "support"])
@pytest.mark.parametrize(
    ("path", "state", "bucket", "touches", "change", "first"),
    [
        (["miss"], "UNTOUCHED", "active_levels", 0, 0, None),
        (["miss", "test", "test"], "TESTED_REJECTED", "active_levels", 2, 2, 2),
        (["miss", "break", "away"], "BROKEN_AWAITING_RETEST", "traversed_levels", 1, 2, 2),
        (["break", "hold", "away", "hold"], "RETESTED_HELD", "traversed_levels", 3, 2, 1),
        (["sweep"], "SWEPT_RECLAIMED", "traversed_levels", 1, 1, 1),
        (["break", "reclaim"], "SWEPT_RECLAIMED", "traversed_levels", 2, 2, 1),
        (["break", "hold", "reclaim"], "SWEPT_RECLAIMED", "traversed_levels", 3, 3, 1),
        (["break", "reclaim", "test"], "TESTED_REJECTED", "traversed_levels", 3, 3, 1),
        (["gap"], "BROKEN_AWAITING_RETEST", "traversed_levels", 0, 1, None),
    ],
)
def test_five_states_and_state_timestamps(role, path, state, bucket, touches, change, first):
    bars = [bar(name, i, role) for i, name in enumerate(path, 1)]
    result = evaluate_level_interactions([level(role)], bars[::-1], bars[-1]["close_at"])
    (record,) = result[bucket]
    assert sum(map(len, result.values())) == 1
    assert record["state"] == state
    assert record["touch_count"] == touches
    assert record["state_changed_at"] == PUBLISHED + change * PERIOD
    assert record["first_touched_at"] == (PUBLISHED + first * PERIOD if first else None)


def test_cutoff_and_publication_boundaries_future_levels_and_input_immutability():
    levels = [level(), level("target", published_at=PUBLISHED + 3 * PERIOD)]
    bars = [
        bar("break", -1),
        bar("test", 0),
        bar("test", 1),
        bar("sweep", 2),
        {**bar("break", 1), "available_at": PUBLISHED + 4 * PERIOD},
    ]
    original = deepcopy((levels, bars))
    result = evaluate_level_interactions(levels, bars, PUBLISHED + PERIOD)
    (record,) = result["active_levels"]
    assert record["touch_count"] == 2 and record["state"] == "TESTED_REJECTED"
    assert record["first_touched_at"] == record["state_changed_at"] == PUBLISHED
    assert result["traversed_levels"] == []
    assert (levels, bars) == original


@pytest.mark.parametrize("role", ["target", "boundary"])
@pytest.mark.parametrize("approach", ["support", "resistance"])
def test_direction_neutral_targets_orient_on_approach_and_stay_out_of_tp1(role, approach):
    levels = [
        level(role, level_id="spent"),
        level(role, level_id="next", zone_low=119, zone_high=121, reference_price=120),
    ]
    bars = [bar("break", 1, approach), bar("reclaim", 2, approach)]
    result = evaluate_level_interactions(levels, bars, PUBLISHED + 2 * PERIOD)
    assert [item["level_id"] for item in result["active_levels"]] == ["next"]
    (spent,) = result["traversed_levels"]
    assert spent["level_id"] == "spent" and spent["state"] == "SWEPT_RECLAIMED"


def test_publication_reference_resolves_target_side_even_after_gap():
    result = evaluate_level_interactions([level("target", reference_price="95")], [bar("gap", 1)], PUBLISHED + PERIOD)
    (spent,) = result["traversed_levels"]
    assert spent["state"] == "BROKEN_AWAITING_RETEST" and spent["touch_count"] == 0


def test_break_requires_strict_decimal_buffer_and_a_separate_bar_to_retest():
    data = {**bar("break", 1), "high": "101.3", "close": "101.25"}
    at_edge = evaluate_level_interactions([level()], [data], data["close_at"], D("0.25"))
    assert at_edge["traversed_levels"][0]["state"] != "BROKEN_AWAITING_RETEST"
    beyond = {**data, "close": "101.250000000000000000000000000000000000001"}
    result = evaluate_level_interactions([level()], [beyond], data["close_at"], D("0.25"))
    assert result["traversed_levels"][0]["state"] == "BROKEN_AWAITING_RETEST"
    retest = {**bar("hold", 2), "close": "101.05"}
    result = evaluate_level_interactions([level()], [beyond, retest], retest["close_at"], D("0.25"))
    assert result["traversed_levels"][0]["state"] == "RETESTED_HELD"


def test_close_inside_then_departure_can_resolve_test_without_second_touch():
    inside = {**bar("test", 1), "close": "99.8"}
    (record,) = evaluate_level_interactions([level()], [inside, bar("miss", 2)], PUBLISHED + 2 * PERIOD)[
        "active_levels"
    ]
    assert record["state"] == "TESTED_REJECTED" and record["touch_count"] == 1
    assert record["first_touched_at"] == PUBLISHED + PERIOD and record["state_changed_at"] == PUBLISHED + 2 * PERIOD


def test_timezone_aware_inputs_required():
    with pytest.raises(ValueError, match="timezone-aware"):
        evaluate_level_interactions([], [], PUBLISHED.replace(tzinfo=None))


def test_one_closed_bar_cannot_be_both_the_break_and_its_own_retest():
    breakout = bar("break", 1)
    corrected = {**bar("test", 1), "available_at": PUBLISHED + 2 * PERIOD}
    bars = [corrected, breakout, breakout.copy()]
    (record,) = evaluate_level_interactions([level()], bars, PUBLISHED + PERIOD)["traversed_levels"]
    assert record["state"] == "BROKEN_AWAITING_RETEST" and record["touch_count"] == 1
    (revised,) = evaluate_level_interactions([level()], bars, PUBLISHED + 2 * PERIOD)["active_levels"]
    assert revised["state"] == "TESTED_REJECTED" and revised["touch_count"] == 1
    with pytest.raises(ValueError, match="conflicting 15m"):
        evaluate_level_interactions([level()], [bar("test", 1), breakout], PUBLISHED + PERIOD)


def test_gap_beyond_zone_within_nonzero_break_buffer_still_marks_target_traversed():
    gapped = {
        "open": "101.05",
        "low": "101.05",
        "high": "101.20",
        "close": "101.15",
        "close_at": PUBLISHED + PERIOD,
    }
    result = evaluate_level_interactions([level("target", reference_price="95")], [gapped], gapped["close_at"], D("0.25"))
    assert result["active_levels"] == []
    (spent,) = result["traversed_levels"]
    assert spent["state"] == "UNTOUCHED" and spent["touch_count"] == 0
