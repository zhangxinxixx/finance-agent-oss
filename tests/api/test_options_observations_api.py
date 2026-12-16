from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from unittest import mock

import pytest
from fastapi import HTTPException

from apps.api.services import options_observation_service as observations
from database.models.cme_evidence import CmeSourceSelectionGuard
from tests.helpers.cme_observations import _seed_rows, _session, _snapshot
from apps.api.routes.options_routes import api_options_observations, api_options_observation_dates


def _write_report(root: Path, trade_date: str) -> Path:
    path = root / f"storage/outputs/cme/{trade_date}/stored-run/options_analysis.json"
    path.parent.mkdir(parents=True)
    payload = _snapshot()
    payload["trade_date"] = trade_date
    path.write_text(json.dumps(payload))
    return path


def test_latest_routes_show_warehouse_date_without_a_new_report(tmp_path):
    with _session() as session:
        _seed_rows(session)
        old_report = _write_report(tmp_path, "2026-07-14")
        original = old_report.read_bytes()
        with mock.patch("apps.api.services.options_service._PROJECT_ROOT", tmp_path):
            snapshot = api_options_observations(db=session)
            dates = api_options_observation_dates(db=session)["dates"]
        assert snapshot["trade_date"] == dates[0] == "2026-07-15"
        assert snapshot["observation_only"] is True
        assert snapshot["data_source"]["row_count"] == 5
        assert sum(row["open_interest"] for row in snapshot["observed_open_interest"]) == 1328498
        assert snapshot["analysis"] is None
        assert snapshot["gex"]["netgex_aggregate"]["net_gex"] is None
        assert old_report.read_bytes() == original


def test_explicit_historical_selection_keeps_observation_identity(tmp_path):
    with _session() as session:
        _seed_rows(session)
        _write_report(tmp_path, "2026-07-14")
        snapshot = api_options_observations(date="2026-07-14", db=session)
        assert snapshot["trade_date"] == "2026-07-14"
        assert snapshot["observation_only"] is True
        assert snapshot["parameters"] == {}


def test_same_day_different_bulletin_cannot_reuse_old_model(tmp_path):
    with _session() as session:
        _seed_rows(session)
        path = _write_report(tmp_path, "2026-07-15")
        report = json.loads(path.read_text())
        report["selected_source_refs"] = [{"sha256": "older-bulletin"}]
        path.write_text(json.dumps(report))
        with mock.patch("apps.api.services.options_service._PROJECT_ROOT", tmp_path):
            snapshot = api_options_observations(date="2026-07-15", db=session)
        assert snapshot["observation_only"] is True
        assert snapshot["gex"]["netgex_aggregate"]["net_gex"] is None


def test_final_observation_cannot_reuse_preliminary_model(tmp_path):
    with _session() as session:
        _seed_rows(session)
        path = _write_report(tmp_path, "2026-07-15")
        report = json.loads(path.read_text())
        report["data_source"]["status"] = "PRELIM"
        path.write_text(json.dumps(report))
        with mock.patch("apps.api.services.options_service._PROJECT_ROOT", tmp_path):
            snapshot = api_options_observations(date="2026-07-15", db=session)
        assert snapshot["data_source"]["status"] == "FINAL"
        assert snapshot["observation_only"] is True
        assert snapshot["gex"]["netgex_aggregate"]["net_gex"] is None


def test_observation_does_not_calculate_a_decision(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("observations must not calculate research")
    monkeypatch.setattr("apps.analysis.options.decision.build_options_decision", forbidden)
    with _session() as session:
        _seed_rows(session)
        snapshot = api_options_observations(db=session)
        assert snapshot["wall_scores"] == []
        assert snapshot["analysis"] is None


def test_corrupt_newest_warehouse_revision_does_not_fall_back_to_old_report(tmp_path):
    with _session() as session:
        _seed_rows(session)
        _write_report(tmp_path, "2026-07-14")
        session.add(CmeSourceSelectionGuard(
            product_code="OG",
            trade_date=date(2026, 7, 16),
            source_generation=1,
            selected_report_date=date(2026, 7, 17),
            selected_receipt_id=None,
            selected_fingerprint=None,
            status="blocked",
            reason="DWD_CME_REVISION_AMBIGUOUS",
            updated_at=datetime(2026, 7, 17, tzinfo=UTC),
        ))
        session.commit()
        with mock.patch("apps.api.services.options_service._PROJECT_ROOT", tmp_path):
            with pytest.raises(HTTPException) as error:
                api_options_observations(db=session)
            assert error.value.status_code == 409
            assert error.value.detail["reason"] == "source_not_ready"


def test_observation_group_with_missing_oi_stays_unknown():
    with _session() as session:
        _seed_rows(session, missing_open_interest=True)
        snapshot = observations.get_options_display_snapshot("2026-07-15", db=session)
        group = next(row for row in snapshot["observed_open_interest"]
                     if row["expiry"] == "AUG26" and row["side"] == "CALL")
        assert group["open_interest"] is None
        assert group["contracts"] == 2
