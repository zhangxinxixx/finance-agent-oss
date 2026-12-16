from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.main import app
from apps.api.routes import intraday_plan_routes as routes
from apps.api.services import intraday_plan_service as service, page_data_boundary as boundary
from database.models import IntradayPlanBase, IntradayPlanBatch, IntradaySimulatedPosition, MarketCandle
from database.models.engine import get_db
from database.queries import intraday_plan as repo
from tests.database.test_intraday_plan_models import batch, opportunity, position, snapshot

BASE = "/api/intraday-plan"
DAY = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 3, 30, tzinfo=UTC)
BY_DAY = f"{BASE}/by-day?strategy_day={DAY}"
GUARDED = {"raw_path": "/private/raw/secret.json", "path": "semantic", "generated_from": 42}


@pytest.fixture
def api(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    IntradayPlanBase.metadata.create_all(engine)
    MarketCandle.__table__.create(engine)
    with Session(engine) as db:
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
        monkeypatch.setattr(
            routes,
            "get_intraday_plan_latest",
            lambda db, *, asset: service.get_intraday_plan_latest(db, asset=asset, now=NOW),
        )
        statements = []

        @event.listens_for(engine, "before_cursor_execute")
        def capture(connection, cursor, statement, parameters, context, executemany):
            statements.append((statement, parameters))

        # Inspect the actual HTTP body before and after middleware projection.
        project = boundary.project_http_payload

        def check(path, payload):
            projected = project(path, payload)
            if path.startswith(BASE) and "schema_version" in payload:
                assert projected == payload
                assert_no_paths(payload)
            return projected

        monkeypatch.setattr(boundary, "project_http_payload", check)
        client = TestClient(app)
        yield client, db, statements
        client.close()
    engine.dispose()


def assert_no_paths(data):
    if isinstance(data, dict):
        assert boundary._FILESYSTEM_KEYS.isdisjoint(key.lower() for key in data)
        for item in data.values():
            assert_no_paths(item)
    elif isinstance(data, list):
        for item in data:
            assert_no_paths(item)
    elif isinstance(data, str):
        assert "/private/" not in data


def seed(db, *, state="CANDIDATE_ACTIONABLE", lifecycle="TRIGGERED", valid_until=None):
    card = {
        "action_now": {"state": state, "is_trade_instruction": False},
        "what_changed": {"new_evidence": ["frozen fact"], **GUARDED},
        "current_judgment": {"allowed_direction": "LONG_ONLY"},
        "playbooks": [
            {
                "opportunity_id": "opp-1",
                "price_status": state,
                "execution_numbers": {"live_rr": 2, "live_spot_price": 3610},
                "invalidation_and_expiry": {"valid_until": (NOW + timedelta(hours=1)).isoformat()},
            }
        ],
        "active_position": None,
    }
    row = repo.upsert_intraday_plan_batch(
        db,
        **batch(
            as_of=NOW - timedelta(minutes=10),
            decision_card_json=card,
            option_map_json={
                "observed_strikes": [{**GUARDED, "strike": 3620}],
                "calculated_spot_zones": [],
                "estimated_gamma": None,
            },
            allowed_direction="LONG_ONLY",
        ),
    )
    repo.upsert_intraday_opportunity(
        db,
        **opportunity(
            direction="long",
            lifecycle_status=lifecycle,
            entry_zone_low=3608,
            confirm_15m_closed_at=NOW - timedelta(minutes=20),
            trigger_5m_closed_at=NOW - timedelta(minutes=15),
            valid_until=valid_until or NOW + timedelta(hours=1),
        ),
    )
    db.commit()
    return row


def candle(db, close, *, age=0, source="twelvedata_xauusd_5m", ref=None, updated_at=NOW):
    db.add(
        MarketCandle(
            asset="XAUUSD",
            timeframe="5m",
            open_time=NOW - timedelta(minutes=age + 5),
            open=close,
            high=close,
            low=close,
            close=close,
            source=source,
            source_ref=ref,
            created_at=NOW,
            updated_at=updated_at,
        )
    )
    db.commit()


def test_empty_latest(api):
    client, _, statements = api
    response = client.get(f"{BASE}/latest")
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "intraday_plan.latest_ads.v1" and body["status"] == "empty"
    assert body["reason_code"] == "intraday_plan_batch_missing" and body["current_batch"] is None
    assert body["live_quote_projection"]["latest_spot_price"] is None
    assert body["is_trade_instruction"] is False
    assert all(sql.startswith("SELECT") for sql, _ in statements)
    assert client.get(BY_DAY).json()["batches"] == []
    assert client.get(f"{BASE}/latest?asset=GC").status_code == 422


@pytest.mark.parametrize(
    ("price", "state", "rr"),
    [
        (3610, "CANDIDATE_ACTIONABLE", 2),
        (3612, "CANDIDATE_ACTIONABLE", 1.65),
        (3614, "PATTERN_CONFIRMED_PRICE_MISSED", 1.37),
    ],
)
def test_latest_projects_only_one_completed_canonical_bar_without_writes(api, price, state, rr):
    client, db, statements = api
    seed(db)
    candle(db, price, age=1)
    candle(db, 5000, age=-1)  # still forming
    candle(db, 5000, age=0, source="unrelated")
    candle(db, 5000, age=0, source="canonical_xauusd_5m", updated_at=NOW + timedelta(seconds=1))
    db.add(IntradayPlanBatch(**batch(batch_id="pending", sequence_no=99)))  # no autoflush on GET
    statements.clear()
    response = client.get(f"{BASE}/latest")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "available"
    assert data["current_batch"]["day_timeline"][0]["batch_id"] == "batch-1"
    assert data["current_batch"]["as_of"].endswith("Z")
    assert data["decision_card"]["action_now"]["state"] == state
    if price == 3614:
        assert data["decision_card"]["action_now"]["label"] == "形态成立，价格已错过"
    quote = data["live_quote_projection"]
    assert quote["latest_spot_price"] == price and quote["live_rr_at_latest_spot"] == rr
    assert quote["source"] == "twelvedata_xauusd_5m" and quote["price_status"] == state
    assert quote["latest_spot_closed_at"] == "2026-12-07T03:29:00Z"
    assert data["decision_card"]["playbooks"][0]["execution_numbers"]["live_rr"] == rr
    assert data["option_price_map"]["observed_strikes"] == [{"strike": 3620}]
    reads = [(sql, args) for sql, args in statements if "FROM market_candles" in sql]
    assert len(reads) == 1
    sql, args = reads[0]
    assert "ORDER BY market_candles.open_time DESC" in sql and "LIMIT" in sql and args[-2:] == (1, 0)
    history = client.get(BY_DAY).json()
    assert len(history["batches"]) == 1
    assert history["batches"][0]["decision_card"]["playbooks"][0]["execution_numbers"]["live_rr"] == 2
    pa = data["decision_card"]["pa_analysis"]
    assert pa == history["batches"][0]["decision_card"]["pa_analysis"]
    assert pa["origin"] == "historical_projection"
    assert all(frame["candles"] == [] and frame["missing_reason"] for frame in pa["timeframes"])
    assert all(sql.startswith("SELECT") for sql, _ in statements)
    assert len(db.new) == 1 and not db.dirty


@pytest.mark.parametrize(("age", "reason"), [(16, "quote_stale"), (None, "quote_missing"), (-1, "quote_missing")])
def test_suspended_keeps_frozen_batch(api, age, reason):
    client, db, _ = api
    seed(db)
    if age is not None:
        candle(db, 3610, age=age)
    body = client.get(f"{BASE}/latest").json()
    assert body["status"] == "partial" and body["data_quality"]["reason_code"] == reason
    assert body["decision_card"]["action_now"]["state"] == "DATA_SUSPENDED"
    assert body["decision_card"]["playbooks"][0]["execution_numbers"]["live_rr"] is None
    assert body["live_quote_projection"]["live_rr_at_latest_spot"] is None
    assert body["decision_card"]["what_changed"]["new_evidence"] == ["frozen fact"]
    assert client.get(BY_DAY).json()["batches"][0]["decision_card"]["action_now"]["state"] == "CANDIDATE_ACTIONABLE"


@pytest.mark.parametrize("now", [datetime(2026, 12, 7, 19, tzinfo=UTC), datetime(2026, 12, 12, 6, tzinfo=UTC)])
def test_quiet_and_weekend_have_no_actionable_quote(api, now, monkeypatch):
    client, db, _ = api
    seed(db)
    candle(db, 3610)
    monkeypatch.setattr(
        routes,
        "get_intraday_plan_latest",
        lambda db, *, asset: service.get_intraday_plan_latest(db, asset=asset, now=now),
    )
    body = client.get(f"{BASE}/latest").json()
    assert body["decision_card"]["action_now"]["state"] == "SESSION_CLOSED_OR_QUIET"
    assert body["live_quote_projection"]["live_rr_at_latest_spot"] is None


@pytest.mark.parametrize(
    ("state", "lifecycle", "expires", "expected"),
    [
        ("EVENT_PAUSE_WINDOW", "TRIGGERED", False, "EVENT_PAUSE_WINDOW"),
        ("WAIT_H1_RECOVERY", "TRIGGERED", False, "WAIT_H1_RECOVERY"),
        ("CANDIDATE_ACTIONABLE", "TRIGGERED", True, "WAITING_FOR_SETUP"),
        ("WAITING_FOR_SETUP", "ARMED_WAITING_5M", False, "WAITING_FOR_SETUP"),
        ("WAITING_FOR_SETUP", "PATTERN_CONFIRMED_PRICE_MISSED", False, "PATTERN_CONFIRMED_PRICE_MISSED"),
    ],
)
def test_live_price_cannot_override_other_gates(api, state, lifecycle, expires, expected):
    client, db, _ = api
    seed(db, state=state, lifecycle=lifecycle, valid_until=NOW if expires else None)
    candle(db, 3612, age=15)
    assert client.get(f"{BASE}/latest").json()["decision_card"]["action_now"]["state"] == expected


def test_rejected_source_identity_blocks_live_projection(api):
    client, db, _ = api
    seed(db)
    candle(db, 3610, ref={"provider_symbol": "GC=F"})
    assert client.get(f"{BASE}/latest").json()["reason_code"] == "quote_invalid"


def test_day_contains_only_requested_day_including_closed_positions_and_safe_visibility(api):
    client, db, statements = api
    seed(db)
    repo.upsert_intraday_plan_batch(db, **batch(batch_id="previous", strategy_day=DAY - timedelta(days=1)))
    repo.upsert_intraday_plan_batch(db, **batch(batch_id="batch-2", sequence_no=2, as_of=NOW))
    repo.upsert_intraday_simulated_position(db, **position(status="CLOSED_AT_TP2"))
    repo.record_intraday_visibility_snapshot(
        db,
        **snapshot(
            cme_visibility_json={
                "edition": "PRELIMINARY",
                **GUARDED,
                "refs": ["/private/unlisted/item", {"file_path": "anything"}],
            }
        ),
    )
    db.commit()
    statements.clear()
    body = client.get(BY_DAY).json()
    assert body["schema_version"] == "intraday_plan.by_day_ads.v1" and not body["is_trade_instruction"]
    assert [b["batch_id"] for b in body["batches"]] == ["batch-1", "batch-2"]
    assert [p["status"] for p in body["positions"]] == ["CLOSED_AT_TP2"]
    assert [o["opportunity_id"] for o in body["opportunities"]] == ["opp-1"]
    assert body["visibility_summary"][0]["cme_visibility_json"]["edition"] == "PRELIMINARY"
    assert statements and all(sql.startswith("SELECT") for sql, _ in statements)


def test_settled_position_cannot_be_reopened_by_live_price(api):
    client, db, _ = api
    row = seed(db, state="POSITION_MANAGEMENT")
    row.decision_card_json = {**row.decision_card_json, "active_position": {"position_id": "pos-1", "status": "OPEN"}}
    repo.upsert_intraday_simulated_position(db, **position(status="STOPPED_OUT"))
    candle(db, 3610)
    card = client.get(f"{BASE}/latest").json()["decision_card"]
    assert card["action_now"]["state"] == "WAITING_FOR_SETUP" and card["active_position"] is None
    assert client.get(BY_DAY).json()["batches"][0]["decision_card"]["active_position"]["status"] == "OPEN"


@pytest.mark.parametrize("with_reclaim", [False, True], ids=["new-position", "reconfirmed-stop"])
def test_latest_follows_bar_close_ledger_but_history_keeps_publication(api, with_reclaim):
    from tests.worker.test_intraday_plan_pipeline import M, SLOTS, bar, batch as publish, level, market_fixture, monitor, readers

    client, db, statements = api
    at = SLOTS["ASIA_OPEN"]
    market = market_fixture(at)
    deps = readers(market, [level("break", 3500, "resistance", at), level("tp", 3530, "target", at)])
    published = publish(db, "ASIA_OPEN", deps)
    frozen_book = published.decision_card_json["playbooks"][0]
    if with_reclaim:
        market["15m"].append(bar(at + 15 * M, 3503, 3507, 3499, 3505))
        for minute in (5, 10, 15):
            market["5m"].append(bar(at + minute * M, 3503, 3507, 3499 if minute == 15 else 3502, 3505))
        monitor(db, at + 15 * M, deps)
    else:
        market["5m"].extend([bar(at + 5 * M, 3502, 3503, 3500, 3501), bar(at + 10 * M, 3501, 3505, 3501, 3504)])
        monitor(db, at + 10 * M, deps)
    candle(db, 3505)
    statements.clear()
    current = client.get(f"{BASE}/latest").json()["decision_card"]
    book = current["playbooks"][0]
    history = client.get(BY_DAY).json()
    assert history["batches"][0]["decision_card"]["playbooks"][0] == frozen_book
    assert history["batches"][0]["decision_card"]["active_position"] is None
    assert all(statement.startswith("SELECT") for statement, _ in statements)
    if with_reclaim:
        assert book["confirmation_strategy"] == "S3" and "假破" in book["confirmation_15m"]
        assert book["execution_numbers"]["stop_price"] != frozen_book["execution_numbers"]["stop_price"]
        assert book["invalidation_and_expiry"]["stop_price"] == book["execution_numbers"]["stop_price"]
        assert book["execution_numbers"]["stop_price"] == history["opportunities"][0]["invalidation_rule_json"]["setup"]["stop_price"]
        assert current["active_position"] is None
    else:
        assert book["lifecycle_status"] == "TRIGGERED" and frozen_book["lifecycle_status"] == "ARMED_WAITING_5M"
        assert book["trigger_5m_closed_at"] == (at + 10 * M).isoformat().replace("+00:00", "Z")
        position = current["active_position"]
        assert current["action_now"]["state"] == "POSITION_MANAGEMENT"
        with localcontext(prec=50):
            assert Decimal(position["initial_r_usd"]) == Decimal("3504") - Decimal(book["execution_numbers"]["stop_price"])


def test_manual_journal_writes_only_the_matching_journal(api):
    client, db, statements = api
    seed(db)
    repo.upsert_intraday_simulated_position(db, **position())
    db.commit()
    candle(db, 3610)
    assert client.get(f"{BASE}/latest").json()["decision_card"]["action_now"]["state"] == "POSITION_MANAGEMENT"
    payload = {"opportunity_id": "opp-1", "fill_price": 3610.12, "filled_at": NOW.isoformat()}
    assert client.post(f"{BASE}/manual-journal", json={**payload, "opportunity_id": "absent"}).status_code == 404
    assert client.post(f"{BASE}/manual-journal", json={**payload, "is_trade_instruction": True}).status_code == 422
    statements.clear()
    response = client.post(f"{BASE}/manual-journal", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["record_kind"] == "manual_execution_journal" and body["is_trade_instruction"] is False
    updates = [sql for sql, _ in statements if not sql.startswith("SELECT")]
    assert len(updates) == 1 and updates[0].startswith("UPDATE intraday_simulated_positions SET manual_fill_json=")
    db.expire_all()
    saved = db.scalar(select(IntradaySimulatedPosition))
    assert saved.manual_fill_json["fill_price"] == 3610.12 and saved.manual_fill_json["is_trade_instruction"] is False
    assert saved.status == "OPEN" and float(saved.entry_price) == 3610.09


def test_ablation_reads_exact_committed_summary(api, tmp_path, monkeypatch):
    client, _, statements = api
    monkeypatch.setattr(service, "report_storage_root", lambda: tmp_path)
    url = f"{BASE}/ablation-report"
    response = client.get(url)
    assert response.status_code == 200 and response.json()["reason"] == "ablation_report_not_generated"
    report = tmp_path / "outputs/intraday_plan/XAUUSD/ablation/20d/latest.json"
    report.parent.mkdir(parents=True)
    report.write_text(
        json.dumps(
            {"asset": "XAUUSD", "days": 20, "status": "available", "experiments": [{"name": "filter", **GUARDED}]}
        )
    )
    body = client.get(url).json()
    assert body["experiments"] == [{"name": "filter"}] and body["status"] == "available"
    assert body["schema_version"] == "intraday_plan.ablation_ads.v1" and not body["is_trade_instruction"]
    assert client.get(url + "?days=5").json()["status"] == "unavailable"
    report.write_text(
        json.dumps({"asset": "GC", "days": 20, "status": "available", "experiments": [{"name": "invalid"}]})
    )
    assert client.get(url).json()["reason"] == "ablation_report_invalid"
    report.write_text(
        json.dumps(
            {
                "asset": "XAUUSD",
                "days": 20,
                "status": "unavailable",
                "experiments": [],
                "reason": "insufficient_samples",
            }
        )
    )
    assert client.get(url).json()["reason"] == "insufficient_samples"
    report.unlink()
    other = tmp_path.parent / "outside.json"
    report.symlink_to(other)
    assert client.get(url).json()["reason"] == "ablation_report_invalid"
    assert not statements
