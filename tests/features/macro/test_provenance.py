from copy import deepcopy

import pytest

from apps.features.macro.growth import build_growth_features
from apps.features.macro.inflation import build_inflation
from apps.features.macro.snapshot import build_macro_snapshot


def point(identity, symbol, day, value, *, source="fred", retrieved="2026-10-09T10:00:00Z", **extra):
    return dict(
        warehouse_fact_id=identity, version_sha256=f"{identity:064x}",
        symbol=symbol, date=day, value=value, source=source,
        source_url=f"fixture://{source}/{symbol}", raw_path=f"raw/{symbol}.json",
        retrieved_at=retrieved, **extra,
    )


def refs_for(bindings, kind, key):
    return [item for item in bindings if item["output_kind"] == kind and item["output_key"] == key]


def test_core_capture_uses_actual_source_precedence_and_comparison_anchors():
    points = [
        point(1, "DGS10", "2026-10-09", 4.3, source="fred"),
        point(2, "DGS10", "2026-10-09", 4.2, source="treasury_rates"),
        point(3, "DGS10", "2026-10-08", 4.1, source="treasury_rates"),
        point(4, "DGS10", "2026-10-02", 4.0, source="treasury_rates"),
        point(5, "DGS10", "2026-09-09", 3.9, source="treasury_rates"),
    ]
    bindings = []
    output = build_macro_snapshot(points, as_of="2026-10-09", input_bindings=bindings)
    row = output.to_dict()["indicators"]["US10Y"]
    assert row["value"] == 4.2
    assert row["monthly_anchor_date"] == "2026-09-09"
    assert row["monthly_anchor_value"] == 3.9
    assert row["monthly_change"] == 0.3
    actual = refs_for(bindings, "indicator", "US10Y")
    assert [(r["role"], r["macro_fact_id"]) for r in actual] == [
        ("current", 2), ("previous", 3), ("weekly", 4), ("monthly", 5),
    ]
    assert all(r["version_sha256"] == f'{r["macro_fact_id"]:064x}' for r in actual)
    assert "input_bindings" not in row
    assert "warehouse_fact_id" not in str(output.to_dict())


def test_derived_current_and_anchor_legs_follow_the_selected_common_dates():
    points = []
    for identity, symbol, base in [(10, "DGS10", 4.0), (20, "DGS2", 3.5), (30, "T10YIE", 2.0)]:
        for offset, day in enumerate(["2026-09-09", "2026-10-02", "2026-10-08", "2026-10-09"]):
            points.append(point(identity+offset, symbol, day, base+offset/10))
    bindings = []
    output = build_macro_snapshot(points, as_of="2026-10-09", input_bindings=bindings).to_dict()
    curve = refs_for(bindings, "indicator", "YIELD_SPREAD_10Y_2Y")
    assert [(r["role"], r["ordinal"], r["macro_fact_id"]) for r in curve] == [
        ("current", 0, 13), ("current", 1, 23),
        ("previous", 0, 12), ("previous", 1, 22),
        ("weekly", 0, 11), ("weekly", 1, 21),
        ("monthly", 0, 10), ("monthly", 1, 20),
    ]
    real = refs_for(bindings, "indicator", "REAL_10Y")
    assert [(r["role"], r["macro_fact_id"]) for r in real[:2]] == [("component", 13), ("component", 33)]
    assert output["indicators"]["YIELD_SPREAD_10Y_2Y"]["value"] == 0.5
    assert "components" not in output["indicators"]["YIELD_SPREAD_10Y_2Y"]
    assert output["indicators"]["REAL_10Y"]["monthly_anchor_date"] == "2026-09-09"

    # The synthetic real rate moves to the last common date; the single rate
    # still uses its newer current observation.
    points = [p for p in points if p["warehouse_fact_id"] != 33]
    bindings = []
    output = build_macro_snapshot(points, as_of="2026-10-09", input_bindings=bindings).to_dict()
    assert output["indicators"]["US10Y"]["date"] == "2026-10-09"
    assert output["indicators"]["REAL_10Y"]["date"] == "2026-10-08"
    assert [r["macro_fact_id"] for r in refs_for(bindings, "indicator", "REAL_10Y")[:2]] == [12, 32]


def test_missing_legacy_identity_and_missing_monthly_anchor_are_not_invented():
    value = point(1, "DGS10", "2026-10-09", 4.0)
    del value["warehouse_fact_id"], value["version_sha256"]
    bindings = []
    output = build_macro_snapshot([value], as_of="2026-10-09", input_bindings=bindings).to_dict()
    assert bindings == []
    assert "monthly_anchor_date" not in output["indicators"]["US10Y"]
    assert output["indicators"]["US10Y"]["monthly_change"] is None


@pytest.mark.parametrize("identity,version", [(True, "a"*64), (-1, "a"*64), (1, "a"*63), (None, "a"*64)])
def test_capture_rejects_corrupt_explicit_identity(identity, version):
    value = {**point(1, "DGS10", "2026-10-09", 4.0), "warehouse_fact_id": identity, "version_sha256": version}
    with pytest.raises(ValueError, match="macro input requires"):
        build_macro_snapshot([value], as_of="2026-10-09", input_bindings=[])


def test_inflation_keeps_exact_selected_vintage_and_all_equal_duplicate_inputs():
    ps = [
        point(101, "CPIAUCSL", "2025-09-01", 100),
        point(102, "CPIAUCSL", "2026-09-01", 110),
        point(103, "CPIAUCSL", "2026-09-01", 109, retrieved="2026-10-08T10:00:00Z"),
        point(104, "CPIAUCSL", "2026-09-01", 111, retrieved="2026-10-10T10:00:00Z"),
        point(105, "CPIAUCSL", "2026-09-01", 110),
    ]
    bindings = []
    result = build_inflation(ps, as_of="2026-10-09T12:00:00Z", input_bindings=bindings)
    row = result["series"]["headline_cpi"]
    assert row["yoy_pct"] == 10 and row["mom_pct"] is None and row["saar_3m_pct"] is None
    assert [r["macro_fact_id"] for r in refs_for(bindings, "inflation", "headline_cpi")] == [101, 102, 105]
    assert result == build_inflation(ps, as_of="2026-10-09T12:00:00Z")
    ps[-1]["value"] = 111
    bindings = []
    result = build_inflation(ps, as_of="2026-10-09T12:00:00Z", input_bindings=bindings)
    assert result["series"]["headline_cpi"]["reason"] == "conflicting_months"
    assert [r["macro_fact_id"] for r in bindings] == [101, 102, 105]


def growth_bundle():
    context = {"reference_period": "2026-Q3", "previous_reference_period": "2026-Q3", "previous_value": 4.8}
    ps = [
        point(201, "GDP_NOW", "2026-10-08", 4.8, source="atlanta_fed_gdpnow"),
        point(202, "GDP_NOW", "2026-10-09", 4.7, source="atlanta_fed_gdpnow", reference_context=context),
    ]
    refs = [{"symbol": "GDP_NOW", "source_key": "gdp_now", "source": "atlanta_fed_gdpnow", **context}]
    return ps, refs


def test_growth_prior_value_is_bound_to_current_fact_field_not_an_equal_old_row():
    ps, refs = growth_bundle()
    bindings = []
    output = build_growth_features(ps, as_of="2026-10-09", source_refs=refs, input_bindings=bindings).to_dict()
    assert output["metrics"]["GDP_NOW"]["change"] == -0.1
    actual = refs_for(bindings, "growth", "GDP_NOW")
    assert [(r["role"], r["macro_fact_id"], r["value_field"]) for r in actual] == [
        ("current", 202, "value"), ("previous", 202, "previous_value"),
    ]
    assert output == build_growth_features(ps, as_of="2026-10-09", source_refs=refs).to_dict()


@pytest.mark.parametrize("defect", ["missing", "value", "period"])
def test_growth_collector_metadata_cannot_invent_a_dwd_previous_value_binding(defect):
    ps, refs = growth_bundle()
    ps = deepcopy(ps)
    if defect == "missing":
        ps[-1].pop("reference_context")
    elif defect == "value":
        ps[-1]["reference_context"]["previous_value"] = 4.6
    else:
        ps[-1]["reference_context"]["previous_reference_period"] = "2026-Q2"
    bindings = []
    output = build_growth_features(ps, as_of="2026-10-09", source_refs=refs, input_bindings=bindings).to_dict()
    assert output["metrics"]["GDP_NOW"]["previous_value"] == 4.8
    assert [(r["role"], r["macro_fact_id"]) for r in refs_for(bindings, "growth", "GDP_NOW")] == [("current", 202)]
