"""HTTP contract for paged history and the Shanghai notification window."""

import json
import os
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from apps.api.main import app
from apps.api.services import report_index_service as index
from database.models.report import ReportArtifact, ReportItem
from tests.api.test_gold_policy_report_delivery_api import _make_session_factory


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(index._storage, "_PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(index._storage, "_try_db_session", lambda: None)
    return TestClient(app)


def write_report(root, relative_path, payload=None, generated=None):
    path = root / "storage/outputs" / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload or {}))
    if generated is not None:
        os.utime(path, (generated.timestamp(), generated.timestamp()))


def get_index(client, **params):
    response = client.get("/api/reports/index", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_history_filters_then_pages_in_existing_order(tmp_path, client):
    qualification = dict(
        lifecycle_status="needs_review", authority="research_candidate", output_mode="candidate", publish_allowed=False
    )
    for day in (10, 11, 12, 13):
        write_report(tmp_path, f"cme/2026-11-{day}/MyRun-{day}/options_analysis.json", qualification)
    write_report(tmp_path, "macro/2026-11-11/Other/macro_full_report.md")

    history = get_index(client)
    assert (history["asset"], history["total"], history["page"], history["limit"], history["today_only"]) == (
        "XAUUSD",
        9,
        None,
        None,
        False,
    )
    params = dict(
        report_type="options_report, options_visual_report",
        date_from="2026-11-11",
        date_to="2026-11-12",
        q="mYrUn",
        status="NEEDS_REVIEW",
        limit=2,
    )
    first, second = (get_index(client, page=page, **params) for page in (1, 2))
    assert first["total"] == second["total"] == 4
    assert (second["page"], second["limit"]) == (2, 2)
    assert [row["trade_date"] for row in first["reports"] + second["reports"]] == [
        "2026-11-12",
        "2026-11-12",
        "2026-11-11",
        "2026-11-11",
    ]
    assert {row["type"] for row in second["reports"]} == {"options_report", "options_visual_report"}
    assert all(row.items() >= qualification.items() for row in second["reports"])
    assert get_index(client, page=3, **params)["reports"] == []
    (macro,) = get_index(client, report_type="macro_report", trade_date="2026-11-11")["reports"]
    assert (macro["lifecycle_status"], macro["authority"], macro["output_mode"], macro["publish_allowed"]) == (
        "generated",
        None,
        None,
        False,
    )
    assert get_index(client, limit=250)["limit"] == 200
    assert get_index(client, page=1)["limit"] == 50
    assert get_index(client, asset="OG")["total"] == 8
    assert get_index(client, asset="BTCUSD")["total"] == 0


@pytest.mark.parametrize("params", [{"page": 0}, {"limit": -1}, {"asset": "../macro"}, {"trade_date": "invalid"}])
def test_invalid_query(client, params):
    assert client.get("/api/reports/index", params=params).status_code == 422


def test_today_polls_recent_directories_and_db_updates_with_cross_date_purge(tmp_path, client, monkeypatch):
    # Midnight has passed in Shanghai but UTC is still on November 25.
    generated = datetime(2026, 11, 25, 17, tzinfo=timezone.utc)
    stale = datetime(2026, 11, 25, 15, tzinfo=timezone.utc)

    window = index._TodayWindow.at(generated)
    monkeypatch.setattr(index._TodayWindow, "at", lambda now: window)
    for day, run, stamp in [
        (24, "utc-yesterday", generated),
        (25, "local-yesterday", generated),
        (26, "local-today", generated),
        (26, "stale", stale),
        (20, "archive", generated),
        (26, "purged", generated),
    ]:
        write_report(tmp_path, f"strategy_card/XAUUSD/2026-11-{day}/{run}/strategy_card.json", generated=stamp)

    factory = _make_session_factory()
    monkeypatch.setattr(index._storage, "_try_db_session", factory)
    with factory.begin() as db:
        db.add(
            ReportItem(
                report_id="old-purge",
                family="strategy_card",
                title="purged",
                run_id="purged",
                trade_date=date(2026, 9, 1),
                lifecycle_status="purged",
            )
        )
        db.add(
            ReportItem(
                report_id="old-trade",
                family="options_report",
                title="recent artifact",
                report_metadata={"summary": "Overnight Liquidity"},
                trade_date=date(2026, 9, 1),
                created_at=stale,
                updated_at=stale,
            )
        )
        db.flush()
        db.add(
            ReportArtifact(
                artifact_id="recent",
                report_id="old-trade",
                artifact_type="structured_json",
                file_path="options.json",
                generated_at=generated,
                created_at=stale,
                updated_at=stale,
            )
        )

    original_iterdir = Path.iterdir
    base = tmp_path / "storage/outputs/strategy_card/XAUUSD"

    def recent_only(path):
        assert path not in (base, base / "2026-11-20"), f"unexpected historical traversal: {path}"
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", recent_only)
    result = get_index(client, today_only=True)
    assert result["today_only"] and result["total"] == 4
    assert {row["report_id"] for row in result["reports"]} == {
        "utc-yesterday",
        "local-yesterday",
        "local-today",
        "old-trade",
    }
    assert [row["report_id"] for row in get_index(client, today_only=True, q="LIQUID")["reports"]] == ["old-trade"]


@pytest.mark.parametrize("typed_kind", ["options_analysis", "\toptions_analysis\r\n"])
def test_registered_type_filter_keeps_visible_editions_and_avoids_unrelated_macro_reads(client, monkeypatch, typed_kind):
    factory = _make_session_factory()
    monkeypatch.setattr(index._storage, "_try_db_session", factory)
    with factory.begin() as db:
        for rid, family, kind, day in (
            ("typed", "cme", typed_kind, 12),
            ("fallback", "options_report", None, 11),
            ("replaced", "cme_options_research_markdown", "options_report", 10),
            ("removed", "cme", "options_analysis", 9),
            ("macro", "gold_macro_daily_markdown", "gold_macro_daily", 8),
        ):
            db.add(ReportItem(
                report_id=rid, run_id=rid, title=rid, family=family, report_type=kind,
                asset="XAUUSD", trade_date=date(2026, 11, day),
                report_metadata={"superseded_by_report_id": "fallback"} if rid == "replaced" else {},
                lifecycle_status="purged" if rid == "removed" else "generated",
            ))
            db.flush()
            db.add(ReportArtifact(
                artifact_id=f"{rid}:data", report_id=rid, artifact_type="structured_json", file_path=f"{rid}.json",
            ))

    verified = []
    monkeypatch.setattr(index, "_verified_macro_daily_binding", lambda item, artifacts: verified.append(item.report_id))
    scoped = get_index(client, registered_only=True, report_type="options_analysis, options_report")
    assert verified == []
    assert [row["report_id"] for row in scoped["reports"]] == ["typed", "fallback"]
    assert scoped["total"] == 2
    assert get_index(client, registered_only=True, report_type="options_report", page=1, limit=1)["reports"] == scoped["reports"][1:]
    assert verified == []
    complete = get_index(client, registered_only=True)
    assert verified == ["macro"]
    assert scoped["reports"] == complete["reports"]
    assert get_index(client, registered_only=True, report_type="gold_macro_daily")["total"] == 0
    assert verified == ["macro", "macro"]


def test_dates_skip_generation_audits_but_still_verify_report_availability(client, monkeypatch):
    factory = _make_session_factory()
    monkeypatch.setattr(index._storage, "_try_db_session", factory)
    with factory.begin() as db:
        for family, kind in (
            ("gold_macro_daily_markdown", "gold_macro_daily"),
            ("gold_policy_daily_report", "gold_policy_daily"),
            ("options_report", "options_report"),
        ):
            db.add(ReportItem(
                report_id=family, run_id="run", title=family, family=family,
                report_type=kind,
                asset="XAUUSD", trade_date=date(2026, 11, 12), snapshot_id="snapshot",
                report_metadata={"generation_audit_id": "audit", "delivery_mode": "scheduled_noon"},
            ))
            db.flush()
            db.add(ReportArtifact(
                report_id=family, artifact_id=family + ":source", artifact_type="structured_json",
                file_path="missing.json",
            ))
    reads = []

    @event.listens_for(factory.kw["bind"], "before_cursor_execute")
    def record(_conn, _cursor, sql, *_):
        reads.append(sql)

    # Missing macro inputs exclude the entry. Missing daily-close files prevent availability.
    rows = index._collect_registered_reports_from_db("XAUUSD", dates_only=True)
    assert {row["type"]: row["available"] for row in rows} == {"gold_policy_daily": False, "options_report": True}
    assert all("FROM llm_call_audits" not in sql and "FROM analysis_snapshots" not in sql for sql in reads)


def test_registered_only_index_skips_directory_backfill(monkeypatch):
    row = {
        "type": "final_report",
        "run_id": "registered-run",
        "trade_date": "2026-11-25",
        "report_id": "final_report:registered-run",
        "available": True,
        "title": "registered",
        "generated_at": "2026-11-25T00:00:00Z",
    }

    def boom(*_args, **_kwargs):
        raise AssertionError("directory backfill")

    monkeypatch.setattr(index._storage, "report_storage_trusted", lambda: True)
    monkeypatch.setattr(index, "_collect_registered_reports_from_db", lambda _asset, _window=None, *, report_types=None: [row])
    monkeypatch.setattr(index, "_collect_purged_report_anchors", lambda _asset: [])
    for name in ("_collect_reports", "_collect_jin10_reports", "_collect_reports_from_db"):
        monkeypatch.setattr(index, name, boom)

    listed = index.list_reports_index(registered_only=True)
    assert [item["report_id"] for item in listed["reports"]] == ["final_report:registered-run"]
    assert listed["total"] == 1
    with pytest.raises(AssertionError, match="directory backfill"):
        index.list_reports_index()


def test_registered_index_keeps_purges_and_duplicate_precedence(monkeypatch):
    row = {"type": "macro_report", "run_id": "shared", "trade_date": "2026-11-25", "available": True}
    rows = [
        {**row, "report_id": "first"},
        {**row, "report_id": "shadowed", "generation_model": "gpt-6.2-astra"},
        {**row, "type": "final_report", "run_id": "retired", "report_id": "typed:retired"},
        {**row, "type": "observation_report", "report_id": "observation"},
        {**row, "run_id": "missing", "report_id": "unavailable", "available": False},
    ]
    monkeypatch.setattr(index._storage, "report_storage_trusted", lambda: True)
    monkeypatch.setattr(index, "_collect_registered_reports_from_db", lambda asset: rows)
    monkeypatch.setattr(index, "_collect_purged_report_anchors", lambda asset: [{"run_id": "retired"}])
    assert [r["report_id"] for r in index.list_registered_index_items()] == ["first"]
    monkeypatch.setattr(index._storage, "report_storage_trusted", lambda: False)
    assert index.list_registered_index_items() == []
