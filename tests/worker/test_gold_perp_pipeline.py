from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from dagster import build_schedule_context
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from apps.api.routes.gold_perp_routes import router
from apps.api.services.source_service import get_data_sources_registry
from apps.worker import gold_perp
from database.models.analysis import DataSourceStatus, FeatureSnapshot
from database.models.engine import get_db
from database.models.gold_perp import GoldPerpBase, GoldPerpKline, GoldPerpLiquidation
from database.models.task import Base, TaskRun, TaskStatus
from database.queries.gold_perp import save_batch, save_reference
from dagster_finance.jobs.gold_perp_job import binance_gold_perp_1m, bybit_gold_perp_hourly

START = datetime(2026, 7, 22, tzinfo=UTC)
RECEIVED = START + timedelta(days=1)


@pytest.fixture
def store(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/qa.db")
    GoldPerpBase.metadata.create_all(engine)
    Base.metadata.create_all(engine)
    FeatureSnapshot.__table__.create(engine)
    DataSourceStatus.__table__.create(engine)
    app = FastAPI()
    app.include_router(router)

    def db_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = db_session
    with Session(engine) as db, TestClient(app) as client:
        yield db, client
    engine.dispose()


def kline(minute, buy="5.00"):
    return dict(event_time=START + timedelta(minutes=minute), open=3000, high=3003, low=2999, close=3001,
                volume="8", quote_volume=24000, taker_buy_volume=buy,
                taker_buy_quote_volume=Decimal(buy) * 3000, trade_count=8)


def batch(kind, rows, retrieved=RECEIVED):
    return dict(kind=kind, rows=rows, retrieved_at=retrieved, source_url=f"https://example.test/{kind}",
                raw_path=f"raw/test/{kind}.json", error=None)


def test_closed_windows_versions_and_no_cvd_across_gaps(store):
    db, client = store
    facts = batch("kline", [kline(i) for i in range(15) if i != 6])
    assert save_batch(db, facts, exchange="binance", run_id="first", mode="archive") == 14
    replay = batch("kline", [kline(0, "5")], RECEIVED + timedelta(minutes=1))
    assert save_batch(db, replay, exchange="binance", run_id="repeat", mode="archive") == 0
    correction = batch("kline", [kline(0, "7")], RECEIVED + timedelta(hours=1))
    assert save_batch(db, correction, exchange="binance", run_id="revised", mode="archive") == 1
    db.commit()

    url = "/api/market/gold-perp/orderflow"
    window = dict(interval="5m", limit=3, end=(START + timedelta(minutes=15)).isoformat())
    unseen = client.get(url, params={**window, "as_of": (RECEIVED - timedelta(seconds=1)).isoformat()}).json()
    assert unseen["status"] == "unavailable" and all(v["delta"] is None for v in unseen["items"])
    view = client.get(url, params={**window, "as_of": RECEIVED.isoformat()}).json()
    assert view["status"] == "partial"
    assert [(v["observed_minutes"], v["delta"], v["cvd"]) for v in view["items"]] == [
        (5, 10, 10), (4, None, None), (5, 10, None),
    ]
    revised = client.get(url, params=window).json()
    assert revised["items"][0]["delta"] == 14 and revised["snapshot_id"] != view["snapshot_id"]
    history = client.get("/api/market/gold-perp/history", params={"series": "kline"}).json()
    assert len(history["items"]) == 14 and history["items"][-1]["run_id"] == "revised"
    assert client.get(url, params={**window, "as_of": "2026-07-22T00:00:00"}).status_code == 422


def test_failed_collection_keeps_independent_evidence(store, monkeypatch, tmp_path):
    db, client = store
    def captures(*args):
        yield batch("kline", [kline(0)])
        yield {**batch("oi", []), "error": "HTTP 403"}
        raise TimeoutError("funding response timed out")
    monkeypatch.setattr(gold_perp, "_batches", captures)
    with pytest.raises(TimeoutError):
        gold_perp.collect_gold_perp(db, source="binance", storage_root=tmp_path)
    assert db.scalar(select(func.count()).select_from(GoldPerpKline)) == 1
    run = db.scalar(select(TaskRun))
    assert run.status == TaskStatus.partial_success and "HTTP 403" in run.error_summary
    record = db.scalar(select(DataSourceStatus))
    assert record.parsed and not record.analysis_ready and record.last_run_id == str(run.id)
    latest = client.get("/api/market/gold-perp/latest").json()
    assert latest["series"]["kline"]["status"] == "stale"
    assert latest["series"]["oi"]["status"] == "unavailable"
    assert latest["last_completed_attempts"]["binance_live"]["status"] == "partial_success"
    from apps.api.services import ds_status_init, source_service
    monkeypatch.setattr(ds_status_init, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(source_service, "_KNOWN_SOURCE_DEFS", [
        s for s in source_service._KNOWN_SOURCE_DEFS if s["source_group"] == "gold_perp"
    ])
    ds_status_init.init_data_source_status()
    db.refresh(record)
    assert record.status == "partial" and "HTTP 403" in record.error_message


def test_actual_liquidation_and_independent_manual_reference(store):
    db, client = store
    event = dict(event_time=START, side="Buy", bankruptcy_price="3010", quantity="2.5", event_key="push:0")
    packet = batch("liquidation", [event, {**event, "event_key": "push:1"}])
    assert save_batch(db, packet, exchange="bybit", mode="live", run_id="capture") == 2
    assert save_batch(db, packet, exchange="bybit", mode="live", run_id="replay") == 0
    assert db.scalar(select(func.count()).select_from(GoldPerpLiquidation)) == 2
    ref = dict(source="coinglass_xau_futures", source_url="https://www.coinglass.com/zh/currencies/XAU/futures",
               observed_at=START.isoformat(), retrieved_at=RECEIVED.isoformat(), raw_path="raw/test.html",
               reference_market={"exchange": "Binance", "instrument": "XAUUSDT", "quote_currency": "USDT"},
               metrics={"funding_rate_pct_8h": 0.0, "open_interest_usd": None}, units={"funding_rate_pct_8h": "%"})
    ref_id, created = save_reference(db, ref, run_id="manual")
    assert created and save_reference(db, ref, run_id="other") == (ref_id, False)
    db.commit()
    latest = client.get("/api/market/gold-perp/latest").json()
    assert latest["coinglass_reference"]["status"] == "partial"
    assert latest["coinglass_reference"]["metrics"]["funding_rate_pct_8h"] == 0
    assert latest["series"]["funding"]["observation"] is None
    assert latest["series"]["liquidation"]["observation"]["side"] == "Buy"


def test_registered_sources_and_stopped_schedules():
    sources = get_data_sources_registry()["sources"]
    assert {s["source_key"] for s in sources if s["domain"] == "gold_perp"} == {
        "binance_xauusdt", "bybit_xauusdt", "coinglass_xau_futures", "gate_xau_usdt_24h",
    }
    assert binance_gold_perp_1m.default_status.name == bybit_gold_perp_hourly.default_status.name == "STOPPED"
    for minute, expected in [(0, True), (1, False), (5, True)]:
        ctx = build_schedule_context(scheduled_execution_time=START + timedelta(minutes=minute))
        assert binance_gold_perp_1m(ctx)["ops"]["gold_perp_capture"]["config"]["include_history"] is expected


def test_manual_coinglass_capture_keeps_last_snapshot_and_rejects_nonlocal(store, tmp_path, monkeypatch):
    from apps.api.routes.data_source_routes import router as ingestion_router
    from apps.api.services.page_data_boundary import project_http_payload

    db, client = store
    client.app.include_router(ingestion_router)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    calls = []
    reference = dict(
        source="coinglass_xau_futures", source_url="https://www.coinglass.com/zh/open-interest/XAU",
        observed_at=START.isoformat(), retrieved_at=RECEIVED.isoformat(), raw_path="raw/private.html",
        reference_market={"exchange": "Binance", "instrument": "XAUUSDT", "quote_currency": "USDT"},
        metrics={"price_change_pct_24h": 1, "open_interest_change_xau_24h": -10,
                 "open_interest_change_pct_xau_24h": -1, "futures_net_flow_24h_usd": 25},
        funding_status="partial", range_status="ready", distribution=None,
    )

    def capture(*, storage_root):
        calls.append(storage_root)
        if len(calls) == 3:
            raise ValueError("bad snapshot")
        return dict(reference)

    monkeypatch.setattr(gold_perp, "fetch_xau_futures", capture)
    read = "/api/market/gold-perp/coinglass"
    write = "/api/ingestion/sources/coinglass_xau_futures/capture"
    headers = {"X-Capture-Source": reference["source"]}
    assert client.get(read).json() == {"snapshot": None, "last_attempt": None}
    assert client.post(write).status_code == 422
    assert client.post(write, headers={"X-Capture-Source": "bybit"}).status_code == 422
    assert client.post(write, headers={**headers, "X-Forwarded-For": "203.0.113.1"}).status_code == 403
    assert calls == []
    first = client.post(write, headers=headers).json()
    assert first["inserted"] == 1
    status = db.scalar(select(DataSourceStatus).where(DataSourceStatus.source_key == reference["source"]))
    assert status.status == "partial" and not status.analysis_ready
    assert db.scalar(select(TaskRun).where(TaskRun.snapshot_id == first["snapshot_id"])).status == TaskStatus.success
    assert client.get(read, params={"as_of": START.isoformat()}).json()["snapshot"] is None
    second = client.post(write, headers=headers).json()
    assert second["snapshot_id"] == first["snapshot_id"] and second["inserted"] == 0
    assert db.scalar(select(func.count()).select_from(FeatureSnapshot)) == 1
    assert client.post(write, headers=headers).status_code == 502
    result = client.get(read).json()
    assert result["last_attempt"]["status"] == "failed"
    assert result["snapshot"]["snapshot_id"] == first["snapshot_id"]
    assert result["snapshot"]["status"] == "partial"
    assert result["snapshot"]["positioning"]["state"] == "short_cover"
    assert result == project_http_payload(read, result)
    assert "raw_path" not in result["snapshot"] and "error" not in result["last_attempt"]
    assert calls == [tmp_path] * 3


def test_gate_manual_window_receipts_isolated_replay_and_partial(store, tmp_path, monkeypatch):
    import httpx

    from apps.api.routes.data_source_routes import router as actions
    from apps.collectors.market import gate_gold

    db, client = store
    client.app.include_router(actions)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    end = int(RECEIVED.timestamp())

    class Frozen(datetime):
        @classmethod
        def now(cls, tz):
            return RECEIVED + timedelta(seconds=20)

    monkeypatch.setattr(gate_gold, "datetime", Frozen)
    fields = dict(mark_price="3710.25", long_users=10, short_users=12, long_taker_size="45", short_taker_size=23,
                  long_liq_size=0, short_liq_size=0)
    rows = [dict(fields, time=end + i * 900, open_interest=1200 + i, top_long_size=140 + i, top_short_size=110 - i)
            for i in range(-97, 1)]
    trades = [dict(contract="XAU_USDT", id=10, price="3710.12", size=12, create_time=end - 10)]
    requests = []
    fail = set()

    def handler(request):
        api = request.url.path.split("/")[-1]
        params = request.url.params
        requests.append(api)
        assert request.url.host == "api.gateio.ws" and request.method == "GET"
        assert params["contract"] == "XAU_USDT"
        if api in fail:
            return httpx.Response(503)
        if api == "contract_stats":
            assert params["limit"] == "98" and params["interval"] == "15m"
            return httpx.Response(200, json=rows)
        assert api == "trades" and params["limit"] == "1000"
        assert int(params["from"]) == end - 3600 and int(params["to"]) == end
        return httpx.Response(200, json=trades)

    original_client = httpx.Client
    monkeypatch.setattr(gold_perp.httpx, "Client", lambda **kw: original_client(transport=httpx.MockTransport(handler), **kw))
    key = "gate_xau_usdt_24h"
    path = f"/api/ingestion/sources/{key}/capture"
    headers = {"X-Capture-Source": key}
    read = "/api/market/gold-perp/gate-flow"
    assert client.get(read).json()["snapshot"] is None
    assert client.post(path, headers={"X-Capture-Source": "coinglass_xau_futures"}).status_code == 422
    assert client.post(path, headers={**headers, "X-Forwarded-For": "203.0.113.25"}).status_code == 403
    assert not requests
    receipt = client.post(path, headers=headers).json()
    assert receipt["inserted"] == 1
    assert client.get(read, params={"as_of": RECEIVED.isoformat()}).json()["snapshot"] is None
    capture = client.get(read).json()
    seen = capture["snapshot"]
    assert seen["snapshot_id"] == receipt["snapshot_id"] and receipt["run_id"] == capture["last_attempt"]["run_id"]
    assert seen["observed"] == 96 and seen["points"][-1]["time"] == end - 900
    assert seen["points"][-1]["mark_price"] == 3710.25
    assert seen["points"][-1]["cvd"] == 96 * 22
    assert seen["totals"]["top_long_change"] == 96 and seen["totals"]["top_short_change"] == -96
    assert seen["footprint"]["trade_count"] == 1
    assert "raw_path" not in str(capture) and "rows" not in seen
    assert client.get("/api/market/gold-perp/coinglass").json()["snapshot"] is None
    assert client.get("/api/market/gold-perp/latest").json()["coinglass_reference"] is None
    assert requests == ["contract_stats", "trades"]
    snapshot = db.scalar(select(FeatureSnapshot).where(FeatureSnapshot.snapshot_id == seen["snapshot_id"]))
    assert len(snapshot.source_refs) == 2 and all((tmp_path / r["raw_path"]).is_file() for r in snapshot.source_refs)
    rows[-1]["long_taker_size"] = 999999  # the open quarter isn't part of the saved reading
    assert client.post(path, headers=headers).json()["inserted"] == 0
    assert db.scalar(select(func.count()).select_from(FeatureSnapshot)) == 1

    fail.add("contract_stats")
    assert client.post(path, headers=headers).status_code == 502
    assert client.get(read).json()["snapshot"] == seen
    assert client.get(read).json()["last_attempt"]["status"] == "failed"
    fail.clear()
    fail.add("trades")
    partial = client.post(path, headers=headers).json()
    assert db.get(TaskRun, UUID(partial["run_id"])).status == TaskStatus.partial_success
    degraded = db.scalar(select(FeatureSnapshot).where(FeatureSnapshot.snapshot_id == partial["snapshot_id"]))
    assert degraded.status == "partial" and degraded.payload["footprint"]["status"] == "unavailable"
    assert degraded.payload["points"] == seen["points"]
    assert requests == ["contract_stats", "trades"] * 2 + ["contract_stats", "contract_stats", "trades"]
