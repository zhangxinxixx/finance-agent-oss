from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import get_decision_result, with_decision_read_fields
from apps.analysis.options.snapshot import with_snapshot_read_fields
from apps.api.main import app
from apps.api.services import options_service
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.worker.pipelines.cme import run_cme_step
from database.models.cme import CmeOptionRow, CmeParseRun, CmeRawFile
from database.models.cme_results import CmeContract, CmeStrike, CmeWall
from database.models.engine import get_db
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_readmodel import CmePublishedDocument
from tests.database import test_cme_compact_results
from tests.helpers.cme_serving import assert_serving_snapshot_matches_typed
from tests.worker.test_cme_persistence import ingest


schema_template = test_cme_compact_results.schema_template
compact_db = test_cme_compact_results.compact_db


@pytest.fixture
def db(compact_db):
    with Session(compact_db[0], expire_on_commit=False) as session:
        yield session


@pytest.fixture
def client(db):
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as value:
            yield value
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def seed_observation(db, third_oi):
    day = "2026-07-15"
    raw = CmeRawFile(source="cme_daily_bulletin", section="options", raw_path="chain-fixture.pdf",
                     sha256="1" * 64, report_date=day, bytes=1, retrieved_at=datetime(2026, 7, 16, tzinfo=UTC))
    db.add(raw)
    db.flush()
    db.add(CmeParseRun(raw_file_id=raw.id, status="FINAL", created_at=raw.retrieved_at))
    for expiry, strike, side, oi in [
        ("AUG26", 1999, "PUT", 99999), ("AUG26", 2000, "CALL", 150),
        ("AUG26", 4000, "CALL", 350), ("AUG26", 4000, "PUT", 100),
        ("SEP26", 3900, "PUT", 90), ("SEP26", 6000, "CALL", 110),
        ("OCT26", 4100, "CALL", third_oi), ("NOV26", 4000, "CALL", 100),
        ("NOV26", 6001, "CALL", 88888),
    ]:
        db.add(CmeOptionRow(raw_file_id=raw.id, trade_date=day, report_date=day, version_type="FINAL",
                            product_code="OG", expiry=expiry, strike=strike, option_type=side,
                            settlement=20, delta=0.4, open_interest=oi, oi_change=-2 if side == "PUT" else 5,
                            total_volume=3, block_volume=1, pnt_volume=2))
    db.commit()
    assert load_source_warehouse(db, "cme-options", dry_run=False)["rejected"] == 0
    db.commit()


@pytest.mark.parametrize("third_oi,selected,window_oi", [
    (100, ["AUG26", "SEP26", "OCT26"], 900),
    (99, ["AUG26", "SEP26"], 800),
])
def test_observation_bands_selection_merged_rows_and_pagination(client, db, third_oi, selected, window_oi):
    seed_observation(db, third_oi)
    def query(**params):
        response = client.get("/api/options/chain", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    chain = query(sort_by="total_oi", sort_dir="desc", limit=1)
    assert chain["trade_date"] == "2026-07-15" and chain["record_kind"] == "observation"
    assert chain["snapshot_id"] == client.get("/api/options/observations?date=2026-07-15").json()["snapshot_id"]
    assert chain["anchor_price"] == 4000 and chain["anchor_source"] == "median_listed_strike"
    assert chain["strike_band"] == {"min": 2000, "max": 6000}
    assert chain["selected_expiries"] == selected
    assert [row["expiry"] for row in chain["expiry_summaries"]] == ["AUG26", "SEP26", "OCT26", "NOV26"]
    assert chain["total_chain_oi"] == 900 + third_oi
    assert chain["window_oi"] == window_oi
    assert chain["window_oi_share"] == pytest.approx(window_oi / (900 + third_oi))
    assert chain["total_rows"] == len(selected) + 2 and (chain["page"], chain["limit"]) == (1, 1)
    assert chain["items"] == [{
        "expiry": "AUG26", "strike": 4000, "call_oi": 350, "put_oi": 100, "total_oi": 450,
        "call_delta_oi": 5, "put_delta_oi": -2, "delta_oi": 3, "volume": 6, "block": 2, "pnt": 4,
        "call_settlement": 20, "put_settlement": 20, "call_delta": 0.4, "put_delta": -0.4,
        "call_iv": None, "put_iv": None, "gex": None, "wall_score": None, "wall_type": None,
    }]
    assert query(sort_by="total_oi", sort_dir="desc", limit=1, page=2)["items"][0]["strike"] == 2000
    assert query(page=300)["items"] == []
    assert query(expiry="NOV26")["total_rows"] == 0
    assert query(strike_min=6001)["window_oi"] == 0
    narrowed = query(date="2026-07-15", expiry="aug26", side="PUT", strike_min=3950, strike_max=4000)
    assert narrowed["total_rows"] == 1 and narrowed["window_oi"] == 100
    assert narrowed["window_oi_share"] == pytest.approx(100 / (900 + third_oi))
    assert narrowed["items"][0]["call_oi"] is None
    assert narrowed["items"][0]["delta_oi"] == -2


def test_research_enrichment_matches_typed_and_served_snapshot(client, db, monkeypatch, tmp_path):
    state = ingest(db, monkeypatch, tmp_path)
    result = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="chain-fixture")
    info = result["persistence"]
    assert info["publication_status"] == "published"
    rid = info["result_id"]
    served = assert_serving_snapshot_matches_typed(db, rid, json.loads(Path(result["json_path"]).read_bytes()))
    summary = served["gex"]["by_expiry"]["DEC26"]["summary"]
    assert summary["time_to_expiry"] == served["audit"]["black76_audit"]["DEC26"]["T"]

    def forbidden(*args, **kwargs):
        pytest.fail("GET must not compute option exposures")
    monkeypatch.setattr("apps.features.options.black76.compute_exposures", forbidden)
    response = client.get("/api/options/chain?date=2026-10-22&sort_by=gex&sort_dir=desc")
    assert response.status_code == 200, response.text
    chain = response.json()
    assert chain["record_kind"] == "research" and chain["anchor_price"] == served["parameters"]["report_p0"]
    assert chain["snapshot_id"] == served["snapshot_id"] == rid
    assert chain["selected_expiries"] == ["DEC26"]
    expected = db.scalars(select(CmeStrike).where(CmeStrike.result_id == rid).order_by(CmeStrike.f_net_gex.desc())).all()
    assert len(expected) == len(chain["items"]) == 3
    for strike, row in zip(expected, chain["items"], strict=True):
        assert row["strike"] == strike.f_strike and row["gex"] == pytest.approx(float(strike.f_net_gex))
        for leg in ("CALL", "PUT"):
            contract = db.scalar(select(CmeContract).where(CmeContract.result_id == rid,
                CmeContract.f_strike == row["strike"], CmeContract.f_option_type == leg))
            assert row[f"{leg.lower()}_iv"] == pytest.approx(float(contract.f_iv))
    wall = db.scalar(select(CmeWall).where(CmeWall.result_id == rid, CmeWall.family == "scored_walls")
                     .order_by(CmeWall.f_wall_score.desc()))
    best = client.get("/api/options/chain?date=2026-10-22&sort_by=wall_score&sort_dir=desc&limit=1").json()["items"][0]
    assert (best["wall_score"], best["wall_type"]) == (pytest.approx(float(wall.f_wall_score)), wall.f_wall_wall_type)


def test_chain_validation_and_missing_date(client):
    for params in ({"page": 0}, {"limit": 201}, {"side": "BAD"}, {"sort_by": "id"},
                   {"sort_dir": "reverse"}, {"strike_min": 12, "strike_max": 11}, {"date": "bad"}):
        assert client.get("/api/options/chain", params=params).status_code == 422
    assert client.get("/api/options/chain?date=2000-01-01").status_code == 404


def test_chain_read_time_band_guards_unpruned_warehouse_rows(client, db):
    seed_observation(db, third_oi=100)
    # Bypass ingest filter by mutating an already-referenced warehouse strike out of band
    db.execute(update(CmeOptionFact).where(CmeOptionFact.strike == 2000).values(strike=1999))
    db.commit()

    chain = client.get("/api/options/chain?date=2026-07-15").json()
    strikes = {item["strike"] for item in chain["items"]}
    assert 1999 not in strikes
    assert chain["total_chain_oi"] == 850  # 1000 original minus mutated 150


def test_snapshot_include_observation_fallback(client, db, monkeypatch, tmp_path):
    seed_observation(db, third_oi=100)
    # Default False returns 404 when no published snapshot exists
    assert client.get("/api/options/snapshot?date=2026-07-15").status_code == 404
    # include_observation_fallback=true returns the observation payload with record_kind='observation'
    resp = client.get("/api/options/snapshot?date=2026-07-15&include_observation_fallback=true")
    assert resp.status_code == 200, resp.text
    obs = resp.json()
    assert obs["record_kind"] == "observation" and obs["trade_date"] == "2026-07-15"

    # Latest request (no date): newer observation (2026-07-15) beats older published research (2026-07-14) only when fallback=true
    older_published = {"snapshot_id": "s1", "trade_date": "2026-07-14", "gex": {"by_expiry": {}}}
    monkeypatch.setattr(
        options_service,
        "read_cme_published_document",
        lambda session, **kwargs: CmePublishedDocument(
            "available", reason=None, trade_date=datetime(2026, 7, 14).date(),
            result_id="r1", structure_result_id="s1", content=older_published, run_id="run1",
        ),
    )
    assert client.get("/api/options/snapshot").json()["trade_date"] == "2026-07-14"
    latest_fb = client.get("/api/options/snapshot?include_observation_fallback=true").json()
    assert latest_fb["trade_date"] == "2026-07-15" and latest_fb["record_kind"] == "observation"


def test_six_v338_p0_contracts_projected_and_backfilled(db, client, monkeypatch, tmp_path):
    # 1. Fresh persisted snapshot & decision via pipeline
    state = ingest(db, monkeypatch, tmp_path)
    result = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="v338-contracts")
    info = result["persistence"]
    served_snapshot = assert_serving_snapshot_matches_typed(db, info["result_id"], json.loads(Path(result["json_path"]).read_bytes()))
    dec26_summary = served_snapshot["gex"]["by_expiry"]["DEC26"]["summary"]
    assert dec26_summary["time_to_expiry"] == served_snapshot["audit"]["black76_audit"]["DEC26"]["T"]
    assert dec26_summary["forward_price"] == dec26_summary["f_value"]
    assert "atm_iv" in dec26_summary
    agg = served_snapshot["gex"]["netgex_aggregate"]
    assert "net_gex" in agg and agg["net_gex_direction"] in {"positive", "negative", "neutral", None}

    decision = get_decision_result(db, info["decision_result_ids"][0])
    assert isinstance(decision["price_context"]["model_f"], dict)
    assert "f_value" in next(iter(decision["price_context"]["model_f"].values()))
    assert isinstance(decision["price_context"]["model_f_values"], dict)
    pnt = decision["pnt_summary"]
    assert pnt["activity_method"] == "cme_pnt_includes_block.v1"
    response = client.get(f"/api/options/decision?date={decision['meta']['current_trade_date']}")
    assert response.status_code == 200, response.text
    assert response.json()["pnt_summary"] == pnt
    for row in decision["pnt_summary"]["top_activity"]:
        assert row["delta_oi"] == row["oi_change"]
    for level in decision["key_levels"]:
        assert "report_distance_pct" in level

    # 2. Historical read-time backfill helpers on legacy-shaped payloads
    legacy_snap = with_snapshot_read_fields({
        "audit": {"black76_audit": {"AUG26": {"T": 0.1234}}, "gex_audit": {"net_gex": -42.0}},
        "gex": {
            "by_expiry": {"AUG26": {"summary": {"f_value": 4100.0}, "iv_skew": {"atm_iv": 0.21}}},
            "netgex_aggregate": {},
        },
        "calibration": {
            "expiry_roll_signal": [{"near_month": "AUG26", "next_month": "SEP26", "near_oi_change": -10, "next_oi_change": 25}],
        },
    })
    aug_sum = legacy_snap["gex"]["by_expiry"]["AUG26"]["summary"]
    assert (aug_sum["time_to_expiry"], aug_sum["forward_price"], aug_sum["atm_iv"]) == (0.1234, 4100.0, 0.21)
    assert legacy_snap["gex"]["netgex_aggregate"] == {"net_gex": None, "net_gex_direction": None}
    roll = legacy_snap["calibration"]["expiry_roll_signal"][0]
    assert (roll["near_expiry"], roll["far_expiry"], roll["near_oi_delta"], roll["far_oi_delta"]) == ("AUG26", "SEP26", -10, 25)

    legacy_dec = with_decision_read_fields({
        "price_context": {"report_p0": 4000.0, "model_f": {"AUG26": {"f_value": 4010.0}}},
        "pnt_summary": {"top_activity": [{"strike": 4050, "oi_change": 33}]},
        "key_levels": [{"strike": 4200}, {"band": {"lower": 3700, "upper": 3900}}],
    })
    assert legacy_dec["price_context"]["model_f_values"] == {"AUG26": 4010.0}
    assert legacy_dec["pnt_summary"]["legacy_activity"][0]["delta_oi"] == 33
    assert legacy_dec["key_levels"][0]["report_distance_pct"] == pytest.approx(5.0)
    assert legacy_dec["key_levels"][1]["report_distance_pct"] == pytest.approx(-5.0)


def test_historical_pnt_read_preserves_original_selection_without_rebuilding_rank():
    historical = {
        "intent_summary": {"type": "I2"},
        "intraday_strategy": {"status": "unavailable"},
        "pnt_summary": {
            "totals": {"call": 2370, "put": 1810, "total": 4180},
            "pnt_totals": {"call": 1185, "put": 905, "total": 2090},
            "block_totals": {"call": 1185, "put": 905, "total": 2090},
            "top_activity": [
                {"expiry": "JAN27", "strike": 4000, "pnt": 470, "block": 470, "total_activity": 940},
                {"expiry": "FEB27", "strike": 4200, "pnt": 800, "block": 0, "total_activity": 800},
                {"expiry": "FEB27", "strike": 4150, "pnt": 0, "block": 100, "total_activity": 100},
            ],
        },
    }
    frozen = deepcopy(historical)
    view = with_decision_read_fields(historical)
    assert historical == frozen
    assert view["intent_summary"] == historical["intent_summary"]
    assert view["intraday_strategy"] == historical["intraday_strategy"]
    assert with_decision_read_fields(view) == view
    pnt = view["pnt_summary"]
    assert pnt["activity_method"] == "legacy_pnt_projection"
    assert pnt["pnt_totals"]["total"] == pnt["block_totals"]["total"] == 2090
    assert pnt["totals"]["total"] is None and pnt["top_activity"] == []
    assert [row["strike"] for row in pnt["legacy_activity"]] == [4000, 4200, 4150]
    assert [row["total_activity"] for row in pnt["legacy_activity"]] == [470, 800, None]
    assert pnt["legacy_activity"][1]["block"] is None


@pytest.mark.parametrize("reason", [
    "active_barrier", "publication_blocked", "result_quality_blocked", "run_not_current", "document_not_ready",
])
def test_blocked_research_can_only_display_verified_observation(client, db, monkeypatch, reason):
    seed_observation(db, third_oi=100)
    monkeypatch.setattr(options_service, "read_cme_published_document",
                        lambda *a, **kw: CmePublishedDocument("blocked", reason=reason))
    params = {"date": "2026-07-15"}
    for path in ("snapshot", "chain"):
        url = f"/api/options/{path}"
        blocked = client.get(url, params=params)
        assert blocked.status_code == (503 if reason == "document_not_ready" else 409)
        assert blocked.json()["detail"]["reason"] == reason
        response = client.get(url, params={**params, "include_observation_fallback": True})
        assert response.status_code == 200
        payload = response.json()
        assert payload["record_kind"] == "observation"
        if path == "chain":
            assert payload["selected_expiries"] == ["AUG26", "SEP26", "OCT26"]
            assert payload["items"] and all(r["gex"] is None for r in payload["items"])
        else:
            assert payload["observation_only"] is True
            assert payload["active_expiries"] == client.get("/api/options/observations", params=params).json()["active_expiries"]
            assert len(payload["data_source"]["expiries"]) == 4
            active = payload["active_expiries"]
            rows = [r for r in payload["observed_open_interest"] if r["expiry"] in active]
            assert payload["active_observed_open_interest"] == sorted(rows, key=lambda r: (active.index(r["expiry"]), r["side"]))
        missing = client.get(url, params={"date": "2000-01-01", "include_observation_fallback": True})
        assert missing.status_code == blocked.status_code and missing.json() == blocked.json()


@pytest.mark.parametrize("reason", ["document_hash_mismatch", "source_changed", "database_unavailable", "unrecognized"])
def test_explicit_observation_fallback_does_not_mask_other_failures(client, db, monkeypatch, reason):
    seed_observation(db, third_oi=99)
    monkeypatch.setattr(options_service, "read_cme_published_document",
                        lambda *a, **kw: CmePublishedDocument("blocked", reason=reason))
    for path in ("chain", "snapshot"):
        response = client.get(f"/api/options/{path}?include_observation_fallback=true")
        assert response.status_code == (503 if reason == "database_unavailable" else 409)
        assert response.json()["detail"]["reason"] == ("publication_blocked" if reason == "unrecognized" else reason)
