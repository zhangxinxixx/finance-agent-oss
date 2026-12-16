from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from apps.collectors.research import weekly_gold
from apps.worker import gold_session_evidence as sessions
from apps.worker import gold_weekly_evidence as weekly
from apps.worker.gold_period_evidence import model_input
from tests.worker.test_gold_period_review import packet_for

DAY = date(2026, 12, 11)
CUTOFF = datetime(2026, 12, 13, 4, 10, tzinfo=UTC)
CLOSE = datetime(2026, 12, 11, 22, tzinfo=UTC)


def test_same_friday_settlement_is_weekly_only_and_requires_both_timely_receipts(monkeypatch, tmp_path):
    item = dict(
        trade_date=str(DAY),
        phase="PRELIMINARY",
        available_at=(CUTOFF - timedelta(minutes=2)).isoformat(),
        sources={s: {"acquired_at": (CUTOFF - timedelta(minutes=4)).isoformat()} for s in ("PG62", "PG64")},
    )
    monkeypatch.setattr(sessions, "verified_open_interest", lambda db, cutoff: dict(binding_id="Friday"))
    monkeypatch.setattr(sessions, "read_settlement_metrics", lambda *args: item)
    assert sessions.settlement_at(None, tmp_path, DAY, CUTOFF) is None
    selected = sessions.settlement_at(None, tmp_path, DAY, CUTOFF, weekly_close=True)
    assert selected["trade_date"] == str(DAY) and selected["inventory_binding"] == "Friday"
    item["phase"] = "UNKNOWN"
    assert sessions.settlement_at(None, tmp_path, DAY, CUTOFF, weekly_close=True) is None
    item["phase"] = "FINAL"
    item["sources"]["PG62"]["acquired_at"] = (CUTOFF + timedelta(hours=1)).isoformat()
    with pytest.raises(ValueError, match="future CME"):
        sessions.settlement_at(None, tmp_path, DAY, CUTOFF, weekly_close=True)


def test_sunday_source_catchup_uses_locked_collector_then_verified_receipt(monkeypatch, tmp_path):
    raw = SimpleNamespace(report_date=str(DAY))
    download = Mock(return_value=dict(status="collected"))
    calculate = Mock()
    monkeypatch.setattr(weekly, "settlement_at", lambda *a, **kw: None)
    monkeypatch.setattr(weekly, "collected_bulletin", Mock(side_effect=[None, raw]))
    monkeypatch.setattr(weekly, "refresh_cme_bulletin", download)
    monkeypatch.setattr(weekly, "publish_settlement_metrics", calculate)
    with weekly.cme_collection_lock(tmp_path):
        assert weekly.ensure_friday_settlement(None, tmp_path, DAY) == "collection_busy"
        download.assert_not_called()
    assert weekly.ensure_friday_settlement(None, tmp_path, DAY) == "settlement_checked"
    download.assert_called_once_with(storage_root=tmp_path, catch_up=True, expected_trade_date=DAY)
    calculate.assert_called_once_with(tmp_path, raw)
    monkeypatch.setattr(weekly, "settlement_at", lambda *a, **kw: {"trade_date": str(DAY)})
    assert weekly.ensure_friday_settlement(None, tmp_path, DAY) == "already_verified"
    assert download.call_count == calculate.call_count == 1


def test_unpublished_friday_does_not_trigger_calculation_on_thursday(monkeypatch, tmp_path):
    monkeypatch.setattr(weekly, "settlement_at", lambda *a, **kw: None)
    monkeypatch.setattr(weekly, "collected_bulletin", lambda *a: SimpleNamespace(report_date="2026-12-10"))
    monkeypatch.setattr(weekly, "refresh_cme_bulletin", lambda **kw: dict(status="awaiting_bulletin"))
    monkeypatch.setattr(weekly, "publish_settlement_metrics", lambda *a: pytest.fail("stale bulletin"))
    assert weekly.ensure_friday_settlement(None, tmp_path, DAY) == "awaiting_bulletin"


def test_aligned_market_hours_use_end_time_with_no_shift_or_imputation(tmp_path):
    p = packet_for("weekly")
    baseline = CLOSE - timedelta(days=7)
    middle = CLOSE - timedelta(hours=2)
    p["candles"]["5m"] = [dict(close_at=t.isoformat(), c=100 + n) for n, t in enumerate((baseline, middle, CLOSE))]
    p["observations"] = {"DXY": dict(source="cnbc", history=[dict(date=str(DAY), value=110)])}
    (tmp_path / "series.json").write_text("raw")

    def frame(ticker, delay, fetched):
        return dict(
            ticker=ticker,
            status="available",
            retrieved_at=fetched.isoformat(),
            resolution_seconds=3600,
            front_contract=None,
            delay_seconds=delay,
            source_refs=[dict(source_url="https://www.tradingview.com", raw_path="series.json")],
            bars=[
                dict(time=(t - timedelta(hours=1)).isoformat(), close=n + 90)
                for n, t in enumerate((baseline, middle + timedelta(hours=1), CLOSE))
            ],
        )

    dxy = frame("TVC:DXY", 0, CUTOFF)
    series = [
        dxy,
        frame("TVC:US10Y", 600, CLOSE + timedelta(minutes=4)),
        frame("TVC:US02Y", None, CUTOFF),
        frame("TVC:US30Y", 0, CUTOFF + timedelta(seconds=1)),
    ]
    gaps = []
    chart = weekly._matched_closes(p, tmp_path, dict(series=series, parsed_path="test.json"), CUTOFF, gaps)
    assert [row[1:] for row in chart["rows"]] == [[100, 90, 90], [101, None, None], [102, 92, None]]
    assert {gap["source"] for gap in gaps} == {"TVC:US02Y", "TVC:US30Y"}
    assert p["observations"]["DXY"]["history"][0]["date"] == "2026-12-11"
    assert p["observations"]["DXY"]["history"][-1]["date"] == "2026-12-04"
    assert p["observations"]["DXY"]["source"].startswith("TradingView")
    dxy["bars"].pop(0)
    p["observations"] = {"DXY": dict(source="cnbc")}
    weekly._matched_closes(p, tmp_path, dict(series=[dxy], parsed_path="test.json"), CUTOFF, [])
    assert p["observations"]["DXY"] == dict(source="cnbc")


def test_one_missing_source_does_not_remove_other_archived_releases(monkeypatch, tmp_path):
    def reply(request):
        if request.url.path.endswith("VIX_History.csv"):
            return httpx.Response(200, text="DATE,OPEN,HIGH,LOW,CLOSE\n12/11/2026,15,18,14,17")
        return httpx.Response(503)

    monkeypatch.setattr(weekly_gold, "collect_tradingview_chart", lambda **kw: dict(series=[], parsed_path="test.json"))
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        results = weekly_gold.collect_weekly_sources(tmp_path, DAY, client=client)
    close = results["observations"]["VIXCLS"]["history"][0]
    assert close["date"] == str(DAY) and close["value"] == 17
    assert sha256((tmp_path / close["raw_path"]).read_bytes()).hexdigest() == close["sha256"]
    assert all(gap["reason"] == "HTTP 503" for gap in results["gaps"])
    assert any(gap["source"] == "Cboe 标普500" for gap in results["gaps"])
    p = packet_for("weekly")
    results["cme_collection"] = "awaiting_bulletin"
    results["warehouse_refresh"] = {}
    weekly.add_weekly_evidence(p, tmp_path, DAY, CUTOFF, results)
    assert p["source_gaps"][-1]["reason"] == "no_verified_friday_pair"
    assert model_input(p)["comparisons"]["weekly"]["observations"]["VIXCLS"] == dict(start=None, end="17", change=None)


def test_fomc_checks_clock_sha_and_single_digit_dates(monkeypatch, tmp_path):
    raw = b'<div id="article"><p class="article__time">December 09, 2026</p><h3 class="title">FOMC statement</h3><p>The Committee decided to raise the target range for the federal funds rate to 4 to 4-1/4 percent.</p></div>'
    digest = sha256(raw).hexdigest()
    file = tmp_path / "raw/fomc_release/2026-12-09" / (digest + ".html")
    file.parent.mkdir(parents=True)
    file.write_bytes(raw)
    item = dict(
        raw_ref=str(file.relative_to(tmp_path)),
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm",
        fetched_at=CUTOFF.isoformat(),
        sha256=digest,
    )
    brief = dict(meeting_date="2026-12-09", decision_at="2026-12-09T19:00:00+00:00", official={"statement": item})
    monkeypatch.setattr(weekly, "latest_fomc_brief", lambda *args: brief)
    notes = weekly._official_meeting(tmp_path, DAY, CUTOFF, [])
    assert "4.25%" in notes[0]["fact"]
    assert notes[0]["published_bjt"] == "2026-12-10T03:00:00+08:00"
    gaps = []
    assert weekly._official_meeting(tmp_path, DAY, CUTOFF - timedelta(seconds=1), gaps) == []
    file.write_text("modified")
    assert weekly._official_meeting(tmp_path, DAY, CUTOFF, gaps) == []
    assert [g["source"] for g in gaps] == ["美联储议息声明"] * 2


def test_warehouse_catchup_only_refreshes_stale_symbols_and_released_events():
    from apps.worker.gold_weekly_refresh import missing_sources

    plan = missing_sources({}, None, CLOSE, [])
    inputs = {
        k: dict(history=[dict(date=str(DAY), retrieved_at=CUTOFF.isoformat())])
        for group in plan.values()
        for k in group
    }
    pricing = dict(as_of=CLOSE.isoformat())
    assert not missing_sources(inputs, pricing, CLOSE, [])
    older = dict(history=[dict(date="2026-12-10", retrieved_at=CUTOFF.isoformat())])
    inputs.update(SOFR=older, EFFR=older, BAMLH0A0HYM2=older, DGS2=older, T10YIE=older)
    inputs["COT_GOLD_mm_long"] = dict(history=[dict(date="2026-12-01")])
    result = missing_sources(
        inputs,
        pricing,
        CLOSE,
        [
            dict(at="2026-12-10T21:30:00+08:00", title="Producer Price Index (PPI)"),
            dict(at="2026-12-15T21:30:00+08:00", title="Consumer Price Index"),
        ],
    )
    assert set(result) == {"treasury_rates", "fred", "COT_GOLD"}
    assert result["fred"] == ("PPIFIS", "T10YIE")
    assert result["treasury_rates"] == ("DGS2",)
    assert "COT_GOLD_mm_net" in result["COT_GOLD"]
    assert "fedwatch" in missing_sources(inputs, dict(as_of=(CLOSE - timedelta(hours=1)).isoformat()), CLOSE, [])


def test_rejected_warehouse_write_rolls_back_just_its_source(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from apps.worker import gold_weekly_refresh as refresh

    engine = create_engine("sqlite://")
    monkeypatch.setattr(
        refresh,
        "collect_fred_series",
        lambda **kw: SimpleNamespace(points=[SimpleNamespace(symbol="T10YIE", date=str(DAY))], source_refs=[]),
    )
    monkeypatch.setattr(
        refresh,
        "collect_treasury_rate_curves",
        lambda **kw: SimpleNamespace(points=[SimpleNamespace(symbol="DGS2", date=str(DAY))], source_refs=[]),
    )

    def persist(session, **kw):
        symbol = kw["all_points"][0].symbol
        session.execute(text("insert into proof values (:symbol)"), dict(symbol=symbol))
        session.info["macro_warehouse_ingestion"] = dict(
            status="loaded", raw_ready=1, raw_blocked=[], rejected=int(symbol == "DGS2"), load_batch_ids=[1]
        )
        return 1, 1

    monkeypatch.setattr(refresh, "persist_macro_points", persist)
    with Session(engine) as db:
        db.execute(text("create table proof(symbol text)"))
        gaps = []
        receipts = refresh.refresh_missing(
            db, tmp_path, dict(treasury_rates=("DGS2",), fred=("T10YIE",)), "run-id", gaps, DAY
        )
        assert receipts["treasury_rates"]["status"] == "failed"
        assert receipts["fred"]["status"] == "loaded"
        assert db.scalars(text("select * from proof")).all() == ["T10YIE"]
        assert gaps[0]["source"] == "treasury_rates"
    engine.dispose()


def test_issuer_history_keeps_raw_but_only_loads_requested_week(monkeypatch, tmp_path):
    from apps.worker import gold_weekly_refresh as refresh

    raw = tmp_path / "issuer.xlsx"
    raw.write_bytes(b"original")
    dates = ["2022-01-01", "2026-12-04", "2026-12-11", "2026-12-14"]
    rows = [SimpleNamespace(date=d, symbol="GLD_shares_outstanding") for d in dates]
    rows.append(SimpleNamespace(date="2026-12-11", symbol="GLD_total_net_assets_usd"))
    monkeypatch.setattr(
        refresh, "collect_official_gld", lambda **_: SimpleNamespace(points=rows, source_refs=[{"raw_path": str(raw)}])
    )
    mock = Mock(return_value=(2, 1))
    monkeypatch.setattr(refresh, "persist_macro_points", mock)
    session = SimpleNamespace(
        info={
            "macro_warehouse_ingestion": dict(
                status="loaded", raw_ready=1, raw_blocked=[], rejected=0, load_batch_ids=[7, 8]
            )
        }
    )
    receipt = refresh._macro_source(session, tmp_path, "gld", ("GLD_shares_outstanding",), "run", DAY)
    assert receipt["loaded"] == 2 and receipt["status"] == "loaded"
    assert [p.date for p in mock.call_args.kwargs["all_points"]] == ["2026-12-04", "2026-12-11"]
    assert raw.read_bytes() == b"original"


def test_weekly_distinguishes_a_printed_zero_from_an_unprinted_cme_total(tmp_path):
    packet = packet_for("weekly")
    packet["options"] = dict(
        trade_date=str(DAY),
        available_at=CUTOFF.isoformat(),
        validation=[
            dict(expiry="JAN27", side="CALL", field="pnt_volume", expected=None, actual=0),
            dict(expiry="JAN27", side="PUT", field="pnt_volume", expected=0, actual=0),
        ],
    )
    weekly.add_weekly_evidence(packet, tmp_path, DAY, CUTOFF, None)
    timing = model_input(packet)["options_timing"]
    assert timing["available_after_close"] and timing["matches_friday"]
    assert timing["unprinted_totals"] == [dict(expiry="JAN27", side="CALL", field="pnt_volume")]
