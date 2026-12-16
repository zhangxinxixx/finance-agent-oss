from copy import deepcopy

import pytest

from apps.analysis.options.decision import build_options_decision
from apps.analysis.options.snapshot import with_snapshot_read_fields


@pytest.mark.parametrize(
    ("second_net", "expected_total", "expected_direction"),
    [(None, None, None), (0, 5, "positive"), (-5, 0, "neutral")],
)
def test_legacy_net_gex_backfill_requires_full_expiry_coverage(second_net, expected_total, expected_direction):
    snapshot = {
        "gex": {
            "netgex_aggregate": {"net_gex_direction": "positive"},
            "by_expiry": {
                "OCT26": {"summary": {"net_gex": 5}},
                "NOV26": {"summary": {"net_gex": second_net}},
            },
        },
    }
    original = deepcopy(snapshot)
    result = with_snapshot_read_fields(snapshot)["gex"]
    assert result["netgex_aggregate"] == {
        "net_gex": expected_total,
        "net_gex_direction": expected_direction,
    }
    assert result["by_expiry"]["OCT26"]["summary"]["net_gex"] == 5
    assert result["by_expiry"]["NOV26"]["summary"]["net_gex"] == second_net
    assert snapshot == original


def test_legacy_net_gex_treats_a_declared_expiry_without_a_row_as_missing():
    snapshot = {
        "data_source": {"expiries": ["OCT26", "NOV26"]},
        "gex": {"by_expiry": {"OCT26": {"summary": {"net_gex": 5}}}},
    }
    aggregate = with_snapshot_read_fields(snapshot)["gex"]["netgex_aggregate"]
    assert aggregate == {"net_gex": None, "net_gex_direction": None}


def test_published_model_scope_and_audited_total_take_precedence():
    snapshot = {
        "data_source": {
            "expiries": ["OCT26", "NOV26"],
            "expiry_selection": {"selected_expiries": ["OCT26"]},
        },
        "gex": {"by_expiry": {"OCT26": {"summary": {"net_gex": 5}}}, "netgex_aggregate": {}},
    }
    assert with_snapshot_read_fields(snapshot)["gex"]["netgex_aggregate"] == {
        "net_gex": 5, "net_gex_direction": "positive",
    }
    snapshot["audit"] = {"gex_audit": {"net_gex": 0}}
    assert with_snapshot_read_fields(snapshot)["gex"]["netgex_aggregate"] == {
        "net_gex": 0, "net_gex_direction": "neutral",
    }


@pytest.mark.parametrize("second_summary", [{"net_gex": None}, {}, {"net_gex": 0}])
@pytest.mark.parametrize("stored_total", [{}, {"net_gex": 42}])
def test_legacy_partial_expiry_rolls_back_stale_total_curve_and_flip(second_summary, stored_total):
    snapshot = {
        "data_source": {"expiries": ["JUN26", "AUG26"]},
        "gex": {
            "netgex_aggregate": {
                **stored_total, "net_gex_direction": "positive",
                "gamma_zero": {"price": 4200, "method": "linear_interpolation"},
                "price_grid": [4100, 4300], "net_gex_values": [-1, 1],
            },
            "gamma_flip": {"price": 4200},
            "by_expiry": {"JUN26": {"summary": {"net_gex": 42}}, "AUG26": {"summary": second_summary}},
        },
        "audit": {"gex_audit": {"net_gex": 42, "gamma_zero_full": 4200}},
        "presentation": {"report_price_gamma_relation": "above", "overview": {"aggregate": "stale"}},
    }
    if second_summary.get("net_gex") == 0:
        snapshot["audit"]["data_audit"] = {"black76_rows_by_expiry": {"JUN26": 1, "AUG26": 0}}
    original = deepcopy(snapshot)
    projected = with_snapshot_read_fields(snapshot)
    aggregate = projected["gex"]["netgex_aggregate"]
    assert aggregate["net_gex"] is None
    assert aggregate["net_gex_direction"] is None
    assert aggregate["gamma_zero"]["price"] is None
    assert aggregate["price_grid"] == aggregate["net_gex_values"] == []
    assert projected["gex"]["gamma_flip"]["price"] is None
    assert projected["audit"]["gex_audit"] == {"net_gex": None, "gamma_zero_full": None}
    assert projected["presentation"] == {"report_price_gamma_relation": "unavailable", "overview": None}
    assert projected["gex"]["by_expiry"]["AUG26"]["summary"].get("net_gex") is None

    decision = build_options_decision(
        snapshot, current_rows=[],
        live_price_context={"price": 4500, "gc_equivalent_price": 4500, "basis_status": "validated"},
    )
    assert decision["gamma_summary"]["net_gex"] is None
    assert decision["gamma_summary"]["gamma_zero"] is None
    assert decision["gamma_summary"]["regime"] == "unavailable"
    assert decision["gamma_summary"]["flip_band"] is None
    assert decision["gamma_profile"]["net_gex_values"] == []
    assert decision["scenario_paths"] == []
    assert snapshot == original
