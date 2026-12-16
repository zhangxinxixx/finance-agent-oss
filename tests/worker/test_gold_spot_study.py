import gzip
import json
from contextlib import closing

import pytest
from threading import Event
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.routes.gold_spot_study_routes import router
from apps.collectors.market.binance_gold_comparison import BinanceComparison
from apps.worker.gold_spot_context import L3Survival, references
from apps.worker.gold_spot_store import connect, initialize
from apps.worker.gold_spot_stream import Capture, StreamGap
from apps.worker.gold_spot_study import run, study_report
from apps.features.market.spot_microstructure import price_lead_lag


@pytest.fixture
def dirs(tmp_path):
    root, evidence = tmp_path / "run", tmp_path / "archive"
    cfg = initialize(root, evidence, 30, "GOL-27JAN27-CDE")
    return root, evidence, cfg


def test_sync_and_gap_boundaries_bind_raw_files_and_exclude_partial_volume(dirs):
    root, evidence, cfg = dirs
    start = cfg["start"]

    class Adapter:
        ready = True

        def feed(self, frame, now):
            return [json.loads(frame)]

    adapter = Adapter()
    with closing(connect(root)) as db:
        db.execute("INSERT INTO segment(id,market,started) VALUES ('s','bitfinex_xaut_usd',?)", (start + 4,))
        cap = Capture(db, evidence, "bitfinex_xaut_usd", "s", start + 4)
        quote = {"kind": "book", "bids": [[99, 3]], "asks": [[101, 4]], "reset": True}
        cap.frame(adapter, json.dumps(quote), start + 5)
        trade = {"kind": "trade", "price": 101, "size": 3, "side": "buy", "id": "old", "time": start + 6}
        cap.frame(adapter, json.dumps(trade), start + 6)
        cap.advance(start + 60)
        cap.frame(adapter, json.dumps({**trade, "id": "new", "size": 2, "time": start + 64}), start + 64)
        cap.advance(start + 120)
        first, full = db.execute("SELECT * FROM minute ORDER BY end").fetchall()
        assert first["complete"] == 0 and first["metrics"] is None
        assert full["complete"] and json.loads(full["metrics"])["cvd_base"] == 2
        with gzip.open(evidence / full["facts_path"], "rt") as f:
            ts, index, fact = json.loads(f.readline())
        with gzip.open(evidence / full["raw_path"], "rt") as f:
            raw = [json.loads(line) for line in f]
        assert raw[index] == [ts, json.dumps(fact)] and fact["id"] == "new"
        with pytest.raises(StreamGap):
            cap.advance(start + 305)
    with pytest.raises(FileExistsError):
        initialize(root, evidence, 30, "GOL")


def test_reference_receipt_uses_closed_bars_after_declared_delay(dirs, monkeypatch):
    root, _, cfg = dirs

    def collect(**kwargs):
        return {
            "series": [
                {
                    "ticker": "COMEX:GC1!",
                    "status": "available",
                    "delay_seconds": 600,
                    "retrieved_at": "2026-11-28T15:00:00+00:00",
                    "front_contract": "GCG2027",
                    "source_refs": [{"raw_path": "raw/source"}],
                    "bars": [
                        {"time": "2026-11-28T14:49:00+00:00", "close": 3611},
                        {"time": "2026-11-28T14:50:00+00:00", "close": 3612},
                    ],
                }
            ]
        }

    monkeypatch.setattr("apps.worker.gold_spot_context.collect_tradingview_chart", collect)
    with closing(connect(root)) as db:
        references(db, cfg)
        references(db, cfg)
        assert [tuple(row) for row in db.execute("SELECT ticker,close,contract FROM reference_bar")] == [
            ("COMEX:GC1!", 3611.0, "GCG2027")
        ]


def test_l3_snapshot_survival_requires_distinct_sequences_and_short_interval(dirs, monkeypatch):
    root, _, cfg = dirs
    seed = {"a": ("buy", 99, 1), "b": ("sell", 100, 1)}
    samples = iter([(1, seed), (1, seed), (2, {"a": seed["a"]})])

    def fetch(**kwargs):
        seq, orders = next(samples)
        return json.dumps(orders).encode(), seq, orders

    monkeypatch.setattr("apps.worker.gold_spot_context.fetch_coinbase_l3", fetch)
    stamp = [cfg["start"]]
    monkeypatch.setattr("apps.worker.gold_spot_context.time.time", lambda: stamp[0])
    sampler = L3Survival()
    with closing(connect(root)) as db:
        for i in range(3):
            sampler(db, cfg)
            stamp[0] += 60
    report = study_report(root)
    assert report["coinbase_l3"]["id_survival_fraction"] == 0.5
    assert report["coinbase_l3"]["intervals_45_to_90_seconds"] == 1
    assert report["coinbase_l3"]["cancel_ratio"] is None
    assert report["same_minute_spot_comparison"]["minutes"] == 0


def test_binance_partial_book_and_aggregate_maker_side():
    adapter = BinanceComparison()
    b = {
        "e": "depthUpdate",
        "s": "XAUUSDT",
        "u": 10,
        "pu": 8,
        "T": 1795850000000,
        "b": [["99", "1"]],
        "a": [["101", "2"]],
    }
    t = {"e": "aggTrade", "s": "XAUUSDT", "a": 27, "T": 1795850000000, "q": "3", "p": "99", "m": True}
    assert adapter.feed(json.dumps(b), 0)[0]["reset"] and not adapter.ready
    assert adapter.feed(json.dumps(t), 0)[0]["side"] == "sell" and adapter.ready
    assert adapter.feed(json.dumps(t), 0) == []
    with pytest.raises(ValueError, match="gap"):
        adapter.feed(json.dumps({**t, "a": 29}), 0)


def test_read_api_cannot_initialize_or_collect(dirs, monkeypatch):
    root, _, _ = dirs
    monkeypatch.setenv("FINANCE_AGENT_GOLD_SPOT_STUDY_ROOT", str(root))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as c:
        assert c.get("/api/market/gold-orderflow-study/status").json()["reason"] == "study_artifact_missing"
        (root / "report.json").write_text('{"window_status":"collecting"}')
        assert c.get("/api/market/gold-orderflow-study/report").json() == {"window_status": "collecting"}
        assert c.get("/api/market/gold-orderflow-study/run").status_code == 422


def test_expired_study_publishes_once_without_restarting_market_capture(dirs, monkeypatch):
    root, _, cfg = dirs
    cfg.update(start=60, end=120)
    (root / "study.json").write_text(json.dumps(cfg))
    monkeypatch.setattr("apps.worker.gold_spot_study.stream_adapters", lambda: {})
    receipts = []
    monkeypatch.setattr("apps.worker.gold_spot_study.references", lambda db, manifest: receipts.append(manifest["end"]))
    run(root, Event())
    final = (root / "final.json").read_bytes()
    assert json.loads(final)["window_status"] == "elapsed"
    assert json.loads(final)["forward_label_reference_closes"] == 0
    assert json.loads(final)["final_reference_tail"]["status"] == "incomplete"
    run(root, Event())
    assert receipts == [120] and (root / "final.json").read_bytes() == final


def test_writer_requires_its_original_evidence_directory(dirs):
    root, evidence, _ = dirs
    (evidence / ".study-id").write_text("another study")
    with pytest.raises(RuntimeError, match="another study"):
        run(root, Event())
    with closing(connect(root)) as db:
        assert db.execute("SELECT count(*) FROM segment").fetchone()[0] == 0


def test_binance_access_denial_delays_only_the_rest_poll(dirs, monkeypatch):
    from apps.worker.gold_spot_context import binance_context

    root, _, cfg = dirs
    monkeypatch.setattr(
        "apps.worker.gold_spot_context.iter_binance_gold",
        lambda **kwargs: [
            {"kind": "oi", "error": "451 unavailable", "http_status": 451},
            {"kind": "funding", "error": "451 unavailable", "http_status": 451},
        ],
    )
    with closing(connect(root)) as db:
        assert binance_context(db, cfg, archived=False) == 86400
        assert db.execute("SELECT status FROM attempt WHERE source='binance_rest'").fetchone()[0] == "unavailable"


def test_returns_do_not_cross_book_reset_or_missing_minute():
    a = [(60 * i, 3000 + i, "a") for i in range(10)]
    b = [(t, p, "old" if t < 240 else "new") for t, p, _ in a if t != 420]
    pair = price_lead_lag({"bitfinex": a, "kraken": b})["pairs"][0]
    assert pair["lags_minutes"]["0"]["n"] == 6
    assert pair["lags_minutes"]["1"]["n"] == 3
    assert pair["lags_minutes"]["5"] == {"n": 0, "pearson": None}


def test_binance_trades_cannot_keep_a_stale_depth_minute_complete(dirs):
    from apps.collectors.market.binance_gold_comparison import MAX_DEPTH_SILENCE_SECONDS

    root, evidence, cfg = dirs
    start = cfg["start"]

    class Adapter:
        ready = True

        def feed(self, frame, now):
            return [json.loads(frame)]

    adapter = Adapter()
    with closing(connect(root)) as db:
        db.execute("INSERT INTO segment(id,market,started) VALUES ('s','binance_xauusdt',?)", (start,))
        cap = Capture(db, evidence, "binance_xauusdt", "s", start)
        book = {"kind": "book", "bids": [[99, 2]], "asks": [[101, 3]], "reset": True}
        for i in range(0, 60, 5):
            cap.advance(start + i)
            cap.frame(adapter, json.dumps({**book, "reset": i == 0}), start + i)
        cap.advance(start + 60)
        for i in range(60, 65):
            cap.advance(start + i)
            cap.frame(
                adapter, json.dumps({"kind": "trade", "side": "buy", "id": str(i), "price": 101, "size": 1}), start + i
            )
        with pytest.raises(StreamGap, match="depth is stale"):
            cap.advance(start + 55 + MAX_DEPTH_SILENCE_SECONDS + 0.1)
        with pytest.raises(StreamGap, match="depth is stale"):
            cap.advance(start + 120)
        assert db.execute("SELECT count(*) FROM minute WHERE complete=1").fetchone()[0] == 1


def test_binance_record_market_archives_gap_then_reconnects_both_streams(dirs, monkeypatch):
    from contextlib import contextmanager
    from apps.worker.gold_spot_stream import record_market

    root, _, cfg = dirs
    now = [float(cfg["start"])]
    connections = []
    stop = Event()
    monkeypatch.setattr("apps.worker.gold_spot_stream.time.time", lambda: now[0])
    monkeypatch.setattr(stop, "wait", lambda seconds: now.__setitem__(0, now[0] + seconds))

    @contextmanager
    def dial(urls):
        connections.append(tuple(urls))
        times = iter((0, 1, 6, 11))

        class Socket:
            def recv(self, *, timeout):
                offset = next(times)
                if len(connections) == 2:
                    stop.set()
                    raise TimeoutError
                now[0] = cfg["start"] + offset
                market = {"s": "XAUUSDT", "T": now[0] * 1000}
                if offset == 0:
                    return json.dumps({**market, "e": "depthUpdate", "u": 8, "b": [["99", "2"]], "a": [["101", "1"]]})
                return json.dumps(
                    {**market, "e": "aggTrade", "a": (1, 6, 11).index(offset), "m": False, "p": "101", "q": "1"}
                )

        yield Socket()

    monkeypatch.setattr("apps.collectors.market.binance_gold_comparison.binance_socket", dial)
    record_market(root, cfg, "binance_xauusdt", BinanceComparison, stop)
    assert connections == [BinanceComparison.urls] * 2
    with closing(connect(root)) as db:
        segments = list(db.execute("SELECT reason FROM segment ORDER BY started"))
        assert "depth is stale" in segments[0][0] and segments[1][0] == "capture_stopped"
        row = db.execute("SELECT complete,metrics,frames,raw_path FROM minute").fetchone()
        assert tuple(row)[:3] == (0, None, 3) and row["raw_path"]


@pytest.mark.parametrize(
    "history_first, expected_status", [(0, "provider_window_checked"), (80, "outside_available_history")]
)
def test_reference_gap_survives_failure_then_recovers_only_real_source_closes(
    dirs, monkeypatch, history_first, expected_status
):
    from apps.worker.gold_spot_store import REFERENCE

    root, _, cfg = dirs
    start = cfg["start"]
    phase = []

    def iso(t):
        from datetime import UTC, datetime

        return datetime.fromtimestamp(t, UTC).isoformat()

    def payload(indices, history):
        return {
            "ticker": REFERENCE,
            "status": "available",
            "retrieved_at": iso(start + 800 * 60 + (100 if history else 0)),
            "front_contract": None,
            "delay_seconds": 0,
            "source_refs": [{"raw_path": "history" if history else "short"}],
            "bars": [
                {"time": iso(start + (i - 1) * 60), "close": (3600 + i if not history else 3650 + i)} for i in indices
            ],
        }

    def fetch(**kw):
        extended = kw.get("minute_history", False)
        phase.append(extended)
        if extended and phase.count(True) == 1:
            return {"series": [{"ticker": REFERENCE, "status": "unavailable", "error": "TimeoutError"}]}
        indexes = range(history_first, 801) if extended else range(545, 801)
        return {"series": [payload([i for i in indexes if i != 100], extended)]}

    monkeypatch.setattr("apps.worker.gold_spot_context.collect_tradingview_chart", fetch)
    with closing(connect(root)) as db:
        references(db, cfg)
        assert db.execute("SELECT status FROM reference_gap").fetchone()[0] == "pending"
        assert db.execute("SELECT count(*) FROM reference_bar").fetchone()[0] == 256
        references(db, cfg)
        references(db, cfg)
        assert phase == [False, True, False, True, False]
        gap = db.execute("SELECT * FROM reference_gap").fetchone()
        assert (gap["first_close"], gap["last_close"], gap["status"]) == (start, start + 544 * 60, expected_status)
        assert (
            db.execute("SELECT raw_path FROM reference_bar WHERE end=?", (start + 545 * 60,)).fetchone()[0] == "short"
        )
        assert not db.execute("SELECT 1 FROM reference_bar WHERE end=?", (start + 100 * 60,)).fetchone()
    g = study_report(root)["reference_recovery"][0]
    assert g["source_minutes_present"] == 545 - history_first - 1


def test_final_fetch_respects_observed_delay_and_rechecks_changed_delay(dirs, monkeypatch):
    from apps.worker.gold_spot_study import _final_references
    from apps.worker.gold_spot_store import REFERENCE, GC

    root, _, cfg = dirs
    end = cfg["end"]
    calls, clock = [], [float(end)]

    class Stop:
        def wait(self, seconds):
            clock[0] += seconds
            return False

    monkeypatch.setattr("apps.worker.gold_spot_study.time.time", lambda: clock[0])

    def fetch(db, manifest):
        calls.append(clock[0])
        db.execute(
            "INSERT OR REPLACE INTO reference_feed VALUES (?,?,?,?)", (REFERENCE, clock[0], 600, "delay-evidence")
        )
        if clock[0] >= end + 900 + 600:
            db.executemany(
                "INSERT INTO reference_bar VALUES (?,?,?,?,?,?,?)",
                [(REFERENCE, end + i * 60, 3600 + i, clock[0], 600, None, "tail") for i in range(16)]
                + [(GC, end, 3650, clock[0], 600, "GCG27", "gc")],
            )
        db.commit()

    monkeypatch.setattr("apps.worker.gold_spot_study.references", fetch)
    with closing(connect(root)) as db:
        assert _final_references(db, cfg, Stop())
    assert calls == [end + 960, end + 1560]
    assert study_report(root, final=True)["final_reference_tail"]["status"] == "complete"


def test_existing_study_discovers_gaps_between_old_receipts_only(dirs):
    from apps.worker.gold_spot_context import prepare_reference_history
    from apps.worker.gold_spot_store import REFERENCE

    root, _, cfg = dirs
    t = cfg["start"]
    with closing(connect(root)) as db, db:
        db.executescript("DROP TABLE reference_feed; DROP TABLE reference_gap;")
        db.executemany(
            "INSERT INTO reference_bar VALUES (?,?,?,?,?,?,?)",
            [
                (REFERENCE, t + i * 60, 3600 + i, t + 5000, 0, None, raw)
                for i, raw in [(0, "A"), (2, "A"), (12, "B"), (13, "B")]
            ],
        )
        prepare_reference_history(db, cfg)
        prepare_reference_history(db, cfg)
        assert list(map(tuple, db.execute("SELECT first_close,last_close,status FROM reference_gap"))) == [
            (t + 3 * 60, t + 11 * 60, "pending")
        ]


def test_rest_samples_keep_real_times_and_use_distinct_lag_population(dirs):
    root, _, cfg = dirs
    start = cfg["start"] - 3600
    cfg.update(start=start, end=start + 1800)
    (root / "study.json").write_text(json.dumps(cfg))
    p = cfg["cde_product"]
    with closing(connect(root)) as db, db:
        for i in range(5):
            # Two points arrive near the *following* close, three just after the prior close.
            t = start + i * 60 + (59.7 if i in (3, 4) else 1.0)
            data = json.dumps(dict(mid=3600 + i, spread_bps=1, microprice=3600 + i, bbo_imbalance=0.1))
            db.execute("INSERT INTO sample VALUES (?,?,?,?,?)", (p, t, t - 0.1, "ref", data))
        # A response one second before a close can still carry a stale source time.
        db.execute("INSERT INTO sample VALUES (?,?,?,?,?)", (p, start + 359.6, start + 350, "ref", data))
    r = study_report(root)
    result = r["markets_by_type"]["dated_futures"][p]
    assert (result["qualified_minutes"], result["near_close_samples"]) == (6, 2)
    assert result["last_forecast_input"]["source_age_at_cutoff_s"] == 10
    assert all(p not in (pair["left"], pair["right"]) for pair in r["price_lead_lag"]["pairs"])
    assert any(p in (pair["left"], pair["right"]) for pair in r["snapshot_price_lead_lag"]["pairs"])


def test_intx_polls_each_boundary_after_success_and_backs_off_if_book_unavailable(dirs, monkeypatch):
    from apps.worker.gold_spot_study import _periodic

    root, _, cfg = dirs
    start = cfg["start"] + 10
    now, waits = [start], []
    stop = Event()
    monkeypatch.setattr("apps.worker.gold_spot_study.time.time", lambda: now[0])

    def wait(seconds):
        waits.append(seconds)
        now[0] += seconds
        if len(waits) == 2:
            stop.set()

    def fetch(db, manifest):
        if waits:
            raise ValueError("empty Coinbase derivative book")

    monkeypatch.setattr(stop, "wait", wait)
    _periodic(root, cfg, cfg["intx_product"], 60, fetch, stop)
    assert waits == [48, 1800]
