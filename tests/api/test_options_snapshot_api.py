from copy import deepcopy

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from apps.api.routes import options_routes
from apps.api.services import options_service
from tests.database import test_cme_compact_results as compact_fixtures

compact_db = compact_fixtures.compact_db
schema_template = compact_fixtures.schema_template


@pytest.mark.parametrize("archive", [
    "storage/outputs/cme/2026-06-01/run-options-001/options_analysis.json",
    "storage/outputs/cme_options/2026-06-01/options_analysis.json",
])
def test_unpublished_file_cannot_supply_research_or_observation(compact_db, tmp_path, monkeypatch, archive):
    path = tmp_path / archive
    path.parent.mkdir(parents=True)
    path.write_text('{"trade_date":"2026-06-01","snapshot_id":"unpublished","run_id":"run-options-001"}')
    monkeypatch.setattr(options_service, "_PROJECT_ROOT", tmp_path)
    with Session(compact_db[0]) as session:
        for fallback in (False, True):
            with pytest.raises(HTTPException) as exc:
                options_routes.api_options_snapshot(date="2026-06-01", db=session, include_observation_fallback=fallback)
            assert exc.value.status_code == 404
            assert exc.value.detail["reason"] == "publication_missing"


@pytest.mark.parametrize("oi,expected", [
    ({}, ["DEC26", "JAN27", "FEB27"]),
    ({"DEC26": 700, "JAN27": 100, "FEB27": 100, "MAR27": 100}, ["DEC26", "JAN27", "FEB27"]),
    ({"DEC26": 701, "JAN27": 100, "FEB27": 99, "MAR27": 100}, ["DEC26", "JAN27"]),
    ({"DEC26": 700, "JAN27": 100, "FEB27": 100}, ["DEC26", "JAN27"]),
])
def test_research_expiry_projection_preserves_source(monkeypatch, oi, expected):
    body = {
        "trade_date": "2026-11-23",
        "data_source": {"expiries": ["MAR27", "OCT26", "DEC26", "JAN27", "FEB27"]},
        "gex": {"by_expiry": {code: {"summary": {"total_oi": value}} for code, value in oi.items()}},
    }
    original = deepcopy(body)
    monkeypatch.setattr(options_routes, "get_options_snapshot", lambda *args, **kwargs: body)
    result = options_routes.api_options_snapshot(db=None)
    assert result["active_expiries"] == expected
    assert result["expiry_selection"]["hidden_expiry_count"] == 5 - len(expected)
    assert "active_observed_open_interest" not in result
    assert result["data_source"] == original["data_source"] and body == original


def test_display_policy_keeps_published_model_window_in_source(monkeypatch):
    published_selection = {"selected_expiries": ["DEC26", "JAN27"], "open_interest_coverage": 0.7}
    body = {
        "trade_date": "2026-11-23",
        "data_source": {"expiries": ["DEC26", "JAN27", "FEB27"], "expiry_selection": published_selection},
        "expiry_selection": published_selection,
        "expiry_lifecycle": [{"expiry": e, "open_interest": oi} for e, oi in
                             [("DEC26", 40), ("JAN27", 30), ("FEB27", 30)]],
    }
    monkeypatch.setattr(options_routes, "get_options_snapshot", lambda *a, **kw: body)
    display = options_routes.api_options_snapshot(db=None)
    assert display["data_source"]["expiry_selection"] == published_selection
    assert display["expiry_selection"] == {
        "selected_expiries": ["DEC26", "JAN27", "FEB27"], "all_expiry_count": 3, "hidden_expiry_count": 0,
        "policy": "nearest_two_plus_10pct_oi_share_cap_3",
    }
