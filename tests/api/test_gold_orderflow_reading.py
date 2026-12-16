import json
from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.routes.gold_spot_study_routes import router
from apps.api.services.gold_orderflow_reading import study_reading
from apps.api.services.page_data_boundary import PageDataBoundaryMiddleware
from apps.worker.gold_spot_store import MARKETS, connect, initialize, utc


@pytest.fixture
def study(tmp_path):
    root = tmp_path / "study"
    cfg = initialize(root, tmp_path / "raw", 30, "gold-test")
    return root, cfg["start"], cfg["start"] + 360


def populate(study, sides, *, customize=None):
    root, start, end = study
    with closing(connect(root)) as db, db:
        for market, side in sides.items():
            for segment in ("first", "second"):
                db.execute("INSERT INTO segment(id,market,started) VALUES (?,?,?)", (market + segment, market, start))
            for i in range(6):
                stamp = end - (5 - i) * 60
                buy, sell = {"buy": (2, 0.5), "sell": (1, 3), "quiet": (0, 0), "balanced": (2, 2)}[side]
                facts = dict(
                    market=market,
                    buy_base=buy,
                    sell_base=sell,
                    trade_count=0 if side == "quiet" else 2,
                    mid=2000 + i * (1 if side == "buy" else -1),
                    ofi_base=buy - sell,
                    book_transitions=12,
                    book_start_received_at=start,
                )
                row = {"complete": 1, "segment": market + "first", "facts": facts}
                if customize:
                    customize(market, i, row)
                db.execute(
                    "INSERT INTO minute(segment,market,end,complete,frames,metrics) VALUES (?,?,?,?,?,?)",
                    (row["segment"], market, stamp, row["complete"], 20, json.dumps(row["facts"])),
                )


def test_confirmed_perpetuals_and_conflicting_spot_share_a_window_and_keep_native_volumes(study):
    root, _, end = study
    sides = dict.fromkeys(MARKETS, "buy")
    sides["bitfinex_xaut_usd"] = "sell"

    def customize(market, i, row):
        if market == "bitfinex_xaut_usd":
            row["facts"]["mid"] = 2000 + i
            if i == 5:
                row["facts"]["passive_bid"] = {"absorption_fraction": 0.25, "matched_aggressor_base": 0.5}

    populate(study, sides, customize=customize)
    data = study_reading(root, as_of=end + 1)
    assert data["state"] == "current" and data["window_start_utc"] == utc(end - 300)
    assert data["headline"] == "两个永续市场净主动买入，代币现货尚未确认"
    spot, perp = data["groups"]
    assert spot["state"] == "mixed" and perp["state"] == "buy" and set(perp["aligned_venues"]) == {"Binance", "Bybit"}
    assert "中间价没有下跌" in spot["response"] and "同价买盘补量" in spot["absorption"]
    row = next(r for r in data["markets"] if r["name"] == "Bitfinex")
    assert (row["buy"], row["sell"], row["ofi"], row["trades"]) == (5, 15, -10, 10)
    assert row["mid_change_bps"] == pytest.approx(25) and row["absorption"]["minute_end"] == utc(end)
    assert study_reading(root, as_of=end + 14)["snapshot_id"] == data["snapshot_id"]
    assert data["validation"]["status"] == "unavailable" and data["execution_allowed"] is False


def test_partial_gaps_orderbook_resets_and_corrupt_volume_are_not_confirmation(study):
    root, _, end = study

    def customize(market, i, row):
        if market == "coinbase_paxg_usd" and i == 3:
            row["complete"] = 0
        if market == "bitfinex_xaut_usd" and i == 4:
            row["segment"] = market + "second"
        if market == "kraken_paxg_usd" and i == 2:
            row["facts"] = None
        if market == "bybit_xauusdt" and i == 0:
            row["facts"]["book_start_received_at"] = 0
        if market == "binance_xauusdt" and i == 1:
            row["facts"]["ofi_base"] = None

    populate(study, dict.fromkeys(MARKETS, "buy"), customize=customize)
    result = study_reading(root, as_of=end + 1)
    assert result["state"] == "partial" and result["groups"][0]["covered"] == 0
    assert result["groups"][1]["aligned_venues"] == []
    rows = {r["name"]: r for r in result["markets"]}
    assert rows["Coinbase"]["minutes"] == 4 and rows["Coinbase"]["buy"] is None
    assert rows["Bitfinex"]["reason"] == "窗口跨越重连" and rows["Kraken"]["reason"] == "主动成交量未核实"
    assert rows["Bybit"]["trades"] == 10 and rows["Bybit"]["mid_change_bps"] is None
    assert rows["Binance"]["ofi"] is None


def test_one_print_per_spot_venue_is_disclosed_in_the_headline_explanation(study):
    root, _, end = study

    def sparse(market, i, row):
        if MARKETS[market][0] == "spot":
            active = market != "coinbase_paxg_usd" and i == 5
            row["facts"].update(buy_base=0, sell_base=0.001 if active else 0, trade_count=int(active))

    populate(study, dict.fromkeys(MARKETS, "buy"), customize=sparse)
    result = study_reading(root, as_of=end + 10)
    assert result["groups"][0]["state"] == "sell"
    assert "Bitfinex、Kraken 的方向判断仅有单笔成交支撑" in result["meaning"]


@pytest.mark.parametrize(
    "spot,perp,states",
    [
        ("buy", "buy", ["buy", "buy"]),
        ("buy", "sell", ["buy", "sell"]),
        ("quiet", "quiet", ["quiet", "quiet"]),
        ("balanced", "quiet", ["balanced", "quiet"]),
    ],
)
def test_inventory_never_substitutes_for_executions(study, spot, perp, states):
    root, _, end = study
    populate(study, {m: spot if g == "spot" else perp for m, (g, _) in MARKETS.items()})
    data = study_reading(root, as_of=end)
    assert [g["state"] for g in data["groups"]] == states
    if spot == "quiet":
        assert all(r["trades"] == 0 and r["side"] == "quiet" for r in data["markets"])
        assert "未见成交" in data["headline"] and "没有成交记录" in data["groups"][0]["response"]


def test_empty_single_venue_stale_finished_and_cutoff(study):
    root, start, end = study
    assert study_reading(root, as_of=start - 1)["window_end_utc"] is None
    populate(study, {"binance_xauusdt": "buy"})
    early = study_reading(root, as_of=end - 1)
    assert early["window_end_utc"] == utc(end - 60) and early["state"] == "partial"
    assert early["markets"][-1]["mid_change_bps"] is None
    assert study_reading(root, as_of=end + 180)["state"] == "stale"
    assert study_reading(root, as_of=start + 31 * 86400)["state"] == "ended"
    (root / "report.json").write_text("{")
    live = study_reading(root, as_of=end)
    assert live["groups"][1]["state"] == "partial" and "阶段报告读取失败" in live["validation"]["detail"]


def test_route_reads_existing_store_without_writing_or_creating_sources(study, monkeypatch):
    root, _, end = study
    populate(study, dict.fromkeys(MARKETS, "sell"))
    app = FastAPI()
    app.include_router(router)
    monkeypatch.setenv("FINANCE_AGENT_GOLD_SPOT_STUDY_ROOT", str(root))
    monkeypatch.setattr("apps.api.services.gold_orderflow_reading.time.time", lambda: end + 10)
    with TestClient(app) as client:
        url = "/api/market/gold-orderflow-study/reading"
        before = (root / "study.sqlite").read_bytes()
        response = client.get(url)
        assert response.status_code == 200 and response.json()["state"] == "current"
        assert (root / "study.sqlite").read_bytes() == before
        assert client.post(url).status_code == 405
        missing = root / "not-configured"
        monkeypatch.setenv("FINANCE_AGENT_GOLD_SPOT_STUDY_ROOT", str(missing))
        assert client.get(url).json()["reason"] == "study_artifact_missing" and not missing.exists()


def test_same_window_gold_price_requires_six_contiguous_closes_known_at_read_time(study):
    root, start, end = study
    populate(study, dict.fromkeys(MARKETS, "buy"))
    with closing(connect(root)) as db, db:
        # Last receipt is valid, but arrived after the initial reading.
        for i in range(6):
            stamp = start + (i + 1) * 60
            db.execute(
                "INSERT INTO reference_bar VALUES (?,?,?,?,?,?,?)",
                ("OANDA:XAUUSD", stamp, 3000 + i, stamp + (10 if i == 5 else 0), 0, None, "raw/test"),
            )
        db.execute(
            "INSERT INTO reference_bar VALUES (?,?,?,?,?,?,?)", ("COMEX:GC1!", end, 4000, end, 0, "GCZ", "raw/gc")
        )
    first = study_reading(root, as_of=end + 1)
    assert first["reference"]["observed"] == 5 and first["reference"]["change_bps"] is None
    published = study_reading(root, as_of=end + 10)
    assert published["reference"]["change_bps"] == pytest.approx(5 / 3000 * 10000)
    assert "上涨" in published["reference"]["detail"] and first["snapshot_id"] != published["snapshot_id"]
    with closing(connect(root)) as db, db:
        db.execute("DELETE FROM reference_bar WHERE ticker=? AND end=?", ("OANDA:XAUUSD", end - 60))
    assert study_reading(root, as_of=end + 30)["reference"]["change_bps"] is None


def test_chart_minutes_keep_gaps_zero_activity_quote_units_and_book_resets(study):
    root, start, end = study

    def customize(market, i, row):
        f = row["facts"]
        f["obi"] = 0 if i == 1 else 0.25
        if market == "binance_xauusdt":
            if i == 1:
                f.update(buy_base=2, sell_base=2)
            elif i == 2:
                f.update(buy_base=0, sell_base=0, trade_count=0)
            elif i == 3:
                row["complete"] = 0
            elif i == 4:
                row["segment"] = market + "second"
            elif i == 5:
                row["segment"] = market + "second"
                f.update(buy_base=None, book_start_received_at=end - 30)
        if market == "kraken_paxg_usd" and i == 2:
            f["market"] = "wrong_market"

    populate(study, dict.fromkeys(MARKETS, "buy"), customize=customize)
    data = study_reading(root, as_of=end + 8)
    h = data["history"]
    assert h["times"] == list(range(start + 60, end + 1, 60))
    venues = {v["name"]: v for v in h["venues"]}
    assert (venues["Binance"]["base"], venues["Binance"]["quote"]) == ("XAU", "USDT")
    assert (venues["Bitfinex"]["base"], venues["Coinbase"]["quote"]) == ("XAUT", "USD")
    first, balanced, quiet, gap, resumed, unknown = venues["Binance"]["points"]
    assert (first["state"], first["pressure"], first["delta"]) == ("buy", 0.6, 1.5)
    assert (balanced["state"], balanced["pressure"], balanced["obi"]) == ("balanced", 0, 0)
    assert (quiet["state"], quiet["trades"], quiet["delta"], quiet["pressure"]) == ("quiet", 0, 0, None)
    assert gap is None and first["segment"] != resumed["segment"] != unknown["segment"]
    assert unknown["state"] == "unavailable" and unknown["buy"] is None and unknown["mid"] == 2005
    assert venues["Kraken"]["points"][2] is None
    assert next(r for r in data["markets"] if r["name"] == "Binance")["net_fraction"] is None
    assert next(r for r in data["markets"] if r["name"] == "Bitfinex")["net_fraction"] == 0.6


def test_http_reading_preserves_empty_minutes_around_the_only_quote(study, monkeypatch):
    root, start, _ = study

    def sparse(market, index, row):
        if market == "binance_xauusdt":
            row["complete"] = int(index == 1)
            row["facts"]["mid"] = 20

    populate(study, {"binance_xauusdt": "buy", "bybit_xauusdt": "buy"}, customize=sparse)
    monkeypatch.setenv("FINANCE_AGENT_GOLD_SPOT_STUDY_ROOT", str(root))
    monkeypatch.setattr("apps.api.services.gold_orderflow_reading.time.time", lambda: start + 181)
    app = FastAPI()
    app.include_router(router)
    app.add_middleware(PageDataBoundaryMiddleware)
    with TestClient(app) as client:
        response = client.get("/api/market/gold-orderflow-study/reading")
    assert response.status_code == 200
    history = response.json()["history"]
    points = next(venue["points"] for venue in history["venues"] if venue["name"] == "Binance")
    assert history["times"] == [start + 60, start + 120, start + 180]
    assert [point and point["mid"] for point in points] == [None, 20, None]


def test_history_has_at_most_sixty_synchronized_slots_and_a_stable_snapshot(study):
    root, start, _ = study
    populate(study, {"binance_xauusdt": "sell"})
    end = start + 90 * 60
    with closing(connect(root)) as db, db:
        db.execute(
            "INSERT INTO minute SELECT segment,market,?,complete,frames,raw_path,facts_path,metrics FROM minute WHERE end=?",
            (end, start + 360),
        )
    data = study_reading(root, as_of=end + 10)
    h = data["history"]
    assert h["times"] == list(range(end - 59 * 60, end + 1, 60))
    for v in h["venues"]:
        assert v["points"][:-1] == [None] * 59
        assert (v["points"][-1] is None) == (v["name"] != "Binance")
    assert study_reading(root, as_of=end + 20)["snapshot_id"] == data["snapshot_id"]
