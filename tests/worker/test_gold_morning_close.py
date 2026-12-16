"""Use the scheduled input contract, a synthetic warehouse and no external model."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from apps.analysis.evidence_bundle import export_research_evidence_bundle
from apps.features.research.factor_response import bound_factor_study, study_digest
from apps.worker import gold_factor_evidence, gold_session_evidence
from apps.worker.pipelines.gold_macro_daily import generate_gold_macro_daily, prepare_gold_macro_daily
from apps.worker.pipelines.gold_macro_daily_scheduled import noon_evidence_gaps
from tests.dagster_finance.test_gold_macro_noon import NOON, seed
from tests.worker.test_gold_macro_daily_delivery import db as db_fixture, model_stub

db = db_fixture


def _close(day, price):
    closed = datetime(2026, 10, day, 21, tzinfo=UTC)
    return {
        "open_at": closed - timedelta(minutes=5),
        "close_at": closed,
        "retrieved_at": closed + timedelta(minutes=2),
        "o": price,
        "h": price + 1,
        "l": price - 1,
        "c": price,
        "fact": day,
        "sha256": str(day) * 64,
    }


@pytest.fixture
def morning(tmp_path, db, monkeypatch):
    s = seed(db, tmp_path, noon_inputs=False)
    study = {
        "schema_version": "gold_factor_study.v1",
        "as_of": s["snapshot_time"],
        "daily": [],
        "intraday": [],
        "lineage": {},
        "turn_review": {"report_id": "final_report:wrong-edition"},
    }
    s["gold_factor_study"] = study
    s["input_snapshot_ids"]["gold_factor_study"] = study_digest(study)
    monkeypatch.setattr(
        gold_factor_evidence,
        "inspect",
        lambda _: SimpleNamespace(has_table=lambda name: name == gold_factor_evidence.CandleFact.__tablename__),
    )
    rows = [_close(1, 4000), _close(2, 3990), _close(5, 8888)]
    asia_close = NOON - timedelta(minutes=5)
    rows.append(
        {
            **_close(5, 3985),
            "open_at": asia_close - timedelta(minutes=5),
            "close_at": asia_close,
            "retrieved_at": asia_close + timedelta(minutes=1),
        }
    )
    reads = []

    def read_spot(session, cutoff, timeframe, start):
        assert session is db and timeframe == "5m"
        assert start < rows[0]["open_at"] < cutoff
        reads.append(cutoff)
        return rows

    monkeypatch.setattr(gold_session_evidence, "spot", read_spot)
    return s, rows, reads


def test_monday_combines_friday_close_once_for_writer_review_and_archive(db, tmp_path, morning):
    s, _, reads = morning
    original = deepcopy(s)
    p = prepare_gold_macro_daily(s, source_root=tmp_path, db_session=db)
    assert s == original
    assert p["status"] == "prepared" and p["model_calls"] == 0
    study = bound_factor_study(p["snapshot"])
    note = study["overnight_close"]
    assert note["trade_date"] == "2026-10-02" and note["close"]["price"] == "3990"
    assert note["change"] == "-10" and note["change_pct"] == "-0.250000"
    assert study["turn_review"] is None
    # Internal integrity hashes stay in the frozen input. Prices and provenance
    # are the same for generation, CLI evidence and review.
    assert note["close"]["sha256"] == "2" * 64
    projected = p["model_input"]["gold_factor_study"]["overnight_close"]
    assert projected["close"] == {key: value for key, value in note["close"].items() if key != "sha256"}
    assert projected["change_pct"] == note["change_pct"]
    assert projected["asia_session"]["last_close"]["close_at"] == "2026-10-05T09:55:00+08:00"
    assert projected["asia_session"]["change_from_ny_close"] == "-5"
    assert "隔夜收盘复盘" in p["messages"][1]["content"] and "今早有什么变化" in p["messages"][1]["content"]
    assert "current_xauusd_quote" in noon_evidence_gaps(p, NOON)
    bundle = tmp_path / "bundle"
    export_research_evidence_bundle(p["model_input"], bundle_dir=bundle)
    file = json.loads((bundle / "02_price_action_and_cross_asset.json").read_text())
    assert file["gold_factor_study"]["overnight_close"] == projected
    calls = []
    result = generate_gold_macro_daily(
        p, source_root=tmp_path, storage_root=tmp_path / "storage", gateway=model_stub(calls)
    )
    assert result["status"] == "generated"
    writer, reviewer = calls
    assert writer["max_tokens"] is None
    review = json.loads(reviewer["messages"][1]["content"])
    assert review["evidence"]["gold_factor_study"]["overnight_close"] == projected
    assert any("overnight_close" in q for q in review["questions"])
    assert reads == [datetime.fromisoformat(s["snapshot_time"])]


def test_late_close_not_replaced_by_last_available_bar(db, tmp_path, morning):
    s, rows, _ = morning
    rows[1]["retrieved_at"] = NOON
    rows.append(
        {
            **rows[1],
            "retrieved_at": rows[1]["close_at"],
            "close_at": rows[1]["open_at"],
            "open_at": rows[1]["open_at"] - timedelta(minutes=5),
        }
    )
    p = prepare_gold_macro_daily(s, source_root=tmp_path, db_session=db)
    note = p["model_input"]["gold_factor_study"]["overnight_close"]
    assert note["observed_end_at_bjt"] == "2026-10-03T04:55:00+08:00"
    assert note["close"] is None and note["change"] is None and note["change_pct"] is None
    assert note["asia_session"]["last_close"]["price"] == "3985"
    assert note["asia_session"]["change_from_ny_close"] is None


def test_missing_current_spot_cannot_be_replaced_by_yesterdays_close(db, tmp_path, morning):
    s, _, _ = morning
    s["daily_research"]["execution_timeframes"] = {}
    p = prepare_gold_macro_daily(s, source_root=tmp_path, db_session=db)
    assert p["status"] == "blocked" and p["model_calls"] == 0
    assert "no_trusted_current_spot_observation" in p["snapshot"]["input_validation"]["reason_codes"]


def test_mutated_close_invalidates_frozen_input_before_model(db, tmp_path, morning):
    s, _, _ = morning
    p = prepare_gold_macro_daily(s, source_root=tmp_path, db_session=db)
    p["snapshot"]["gold_factor_study"]["overnight_close"]["close"]["price"] = "1"
    assert bound_factor_study(p["snapshot"]) is None
    with pytest.raises(ValueError, match="frozen_macro_daily_input_changed"):
        generate_gold_macro_daily(
            p,
            source_root=tmp_path,
            storage_root=tmp_path / "storage",
            gateway=lambda **_: pytest.fail("no model on tampered input"),
        )


def test_monday_keeps_weekly_as_baseline_and_only_adds_new_headlines(db, tmp_path, monkeypatch, morning):
    from tests.analysis.test_report_continuity import register_system_weekly
    from apps.worker import gold_period_evidence

    s, _, _ = morning
    week, _, _, body = register_system_weekly(db, tmp_path, friday=NOON.date() - timedelta(days=3))
    since = datetime.fromisoformat(week.report_metadata["analysis_cutoff"])
    cutoff = datetime.fromisoformat(s["snapshot_time"])
    monkeypatch.setattr(gold_factor_evidence, "inspect", lambda _: SimpleNamespace(has_table=lambda name: True))

    def headlines(session, start, at):
        assert session is db and start == since and at == cutoff

        def row(t):
            return dict(
                source="reuters_public_news",
                title="Oil and gold",
                url="https://example.test/markets",
                published=t.isoformat(),
                retrieved=(t + timedelta(minutes=1)).isoformat(),
                fact=1,
            )

        return [row(since), row(since + timedelta(minutes=10)), row(cutoff)]

    monkeypatch.setattr(gold_period_evidence, "headlines", headlines)
    ctx = prepare_gold_macro_daily(s, source_root=tmp_path, db_session=db, system_reports_only=True)
    payload = ctx["model_input"]
    assert payload["prior_report_contexts"]["contexts"]["weekly"]["body"] == body
    updates = payload["gold_factor_study"]["weekend_updates"]
    assert datetime.fromisoformat(updates["since"]) == since
    (item,) = updates["headlines"]
    assert item["evidence_kind"] == "headline_only"
    assert datetime.fromisoformat(item["published_bjt"]) == since + timedelta(minutes=10)
    assert ctx["execution_ready"] is False and ctx["model_calls"] == 0
