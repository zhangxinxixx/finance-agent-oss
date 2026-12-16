import json
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from apps.api.routes.system_status_routes import daily_operations
from apps.features.options.verified_open_interest import _checked_monthly_totals
from apps.monitoring.daily_operations import (
    BEIJING, _empty_rows, _news_collection, _options, _registry, _warehouse, build_daily_operations, close_schedule_state,
    persist_daily_operations, read_daily_operations,
)
from database.models.report import ReportArtifact, ReportBase, ReportItem
from database.models.task import TaskRun, TaskStatus

NOW = datetime(2026, 12, 10, 10, 30, tzinfo=UTC)
DAY = NOW.astimezone(BEIJING).date()


@pytest.mark.parametrize("archive_day", ["2026-12-14", "2026-12-15"])
def test_midnight_news_keeps_beijing_date_and_reads_legacy_receipts(tmp_path, archive_day):
    now = datetime(2026, 12, 14, 16, 5, tzinfo=UTC)
    path = tmp_path / "features/news" / archive_day / "batch" / "collection_diagnostics.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "retrieved_date": archive_day, "run_id": "batch", "news_freshness": {"as_of": now.isoformat()},
        "latest_collector_status_by_collector": {
            "reuters_public_news": {"status": "success", "collected_items": 3, "new_items": 1},
        },
    }))
    row = _empty_rows()["news"]
    _news_collection(row, tmp_path, now.astimezone(BEIJING), now)
    assert (row["status"], row["run_id"]) == ("ready", "batch")


def test_news_counts_use_the_observed_collection_edition(tmp_path):
    root = tmp_path / "features/news" / NOW.date().isoformat()
    def receipt(run, stamp, statuses):
        path = root / run / "collection_diagnostics.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"retrieved_date": root.name, "run_id": run,
            "news_freshness": {"as_of": stamp.isoformat()}, "latest_collector_status_by_collector": statuses}))
    past = NOW - timedelta(minutes=10)
    receipt("old", past, {"reuters_public_news": {"status": "success", "collected_items": 1, "new_items": 0}})
    receipt("manual", NOW, {"reuters_public_news": {"status": "success", "collected_items": 127, "new_items": 26},
        "google_news_rss": {"status": "partial", "collected_items": 179, "new_items": 43}})
    receipt("future", NOW + timedelta(minutes=3), {})
    row = {**_empty_rows()["news"], "run_id": "old", "run_state": "partial_success", "observed_at": past.isoformat()}
    _news_collection(row, tmp_path, NOW.astimezone(BEIJING), NOW)
    assert (row["status"], row["run_id"], row["evidence_id"], row["run_state"]) == ("partial", "manual", "manual", None)
    assert row["detail"] == "路透收录 127 条（新增 26 条），Google 新闻收录 179 条（新增 43 条）。"
    row.update(status="running", run_state="running", run_id="scheduled")
    _news_collection(row, tmp_path, NOW.astimezone(BEIJING), NOW)
    assert row["status"] == "running" and row["run_id"] == "scheduled"


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    TaskRun.__table__.create(engine)
    ReportBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def task(db, kind, status, offset):
    row = TaskRun(id=uuid4(), name=kind, task_type=kind, status=status, trade_date=DAY.isoformat(),
                  created_at=NOW - timedelta(minutes=offset))
    db.add(row)
    return row


def report(db, root, family, run, name, *, mode=None):
    content = b"generated research"
    (root / name).write_bytes(content)
    row = ReportItem(report_id=name, family=family, asset="XAUUSD", trade_date=DAY, run_id=str(run.id),
                     title=name, data_status="live", lifecycle_status="generated", created_at=NOW,
                     report_metadata={"delivery_mode": mode} if mode else {})
    db.add(row)
    row.artifacts = [ReportArtifact(artifact_id=name + "-doc", artifact_type="analysis_md",
                     file_path=name, status="generated", is_primary=True, sha256=sha256(content).hexdigest())]
    return row


def health():
    return {"checked_at": NOW.isoformat(), "layers": {
        "scheduler": {"checks": [{"name": "schedule_inventory", "schedules": {
            "premarket_daily": "RUNNING", "gold_macro_daily_weekday_noon": "STOPPED"}}]},
        "infrastructure": {"checks": [{"name": "report-window-scanner.timer", "reason": "inactive_timer"}]},
    }}


def test_premarket_generation_failure_points_to_the_blocked_run(db, tmp_path):
    failed = task(db, "premarket", TaskStatus.blocked, 30)
    failed.error_summary = "research_generation_failed"
    rows = _empty_rows()
    _registry(rows, db, tmp_path, NOW.astimezone(BEIJING), NOW)
    assert rows["premarket"]["run_id"] == str(failed.id)
    assert rows["premarket"]["status"] == rows["composite"]["status"] == "blocked"
    assert "正文生成失败" in rows["premarket"]["detail"]


def test_scheduled_timer_is_not_delivery_evidence(db, tmp_path):
    snapshot = health()
    snapshot["layers"]["infrastructure"]["checks"].extend([
        {"name": "finance-agent-market-refresh.timer", "status": "ok", "reason": "waiting_first_trigger",
         "next_trigger": (NOW + timedelta(hours=1)).isoformat()},
        {"name": "finance-agent-cme-refresh.timer", "status": "warn", "reason": "timer_not_scheduled"},
    ])
    rows = {row["id"]: row for row in build_daily_operations(db, tmp_path, snapshot, close_timer=None)["items"]}
    for key in ("market", "paper"):
        assert rows[key]["schedule"] == "RUNNING"
        assert rows[key]["status"] != "ready" and rows[key]["observed_at"] is None
    assert rows["bulletin"]["schedule"] == "STOPPED"


def test_failed_batch_keeps_its_valid_macro_and_does_not_borrow_other_reports(db, tmp_path):
    old = task(db, "premarket", TaskStatus.success, 60)
    current = task(db, "premarket", TaskStatus.failed, 30)
    current.error_summary = "CME PDF download: ERR_TIMED_OUT"
    report(db, tmp_path, "macro_report", current, "morning")
    report(db, tmp_path, "final_report_markdown", old, "old-composite")
    report(db, tmp_path, "gold_macro_daily_markdown", old, "manual", mode="manual")
    db.commit()
    result = build_daily_operations(db, tmp_path, health(), close_timer="RUNNING")
    rows = {r["id"]: r for r in result["items"]}
    assert rows["morning"]["status"] == "ready" and rows["morning"]["run_state"] == "failed"
    assert rows["morning"]["run_id"] == str(current.id) and rows["morning"]["href"] == "/reports/morning"
    assert rows["premarket"]["status"] == "failed" and "公报下载超时" in rows["premarket"]["diagnostic"]
    assert rows["composite"]["status"] == "blocked" and rows["composite"]["evidence_id"] == str(current.id)
    assert rows["noon"]["status"] == "disabled" and rows["evening"]["status"] == "not_due"
    assert rows["market"]["status"] == "unknown" and "读取失败" in rows["market"]["diagnostic"]
    (tmp_path / "morning").write_bytes(b"changed")
    rows = _empty_rows()
    _registry(rows, db, tmp_path, NOW.astimezone(BEIJING), NOW)
    assert rows["morning"]["status"] == "blocked" and "摘要" in rows["morning"]["detail"]


def test_noon_uses_task_final_result_and_scheduled_delivery_mode(db, tmp_path):
    noon = task(db, "gold_macro_daily_noon", TaskStatus.success, 10)
    source = task(db, "premarket", TaskStatus.success, 60)
    saved = report(db, tmp_path, "gold_macro_daily_markdown", source, "scheduled", mode="scheduled_noon")
    noon.final_result_id = saved.report_id
    db.commit()
    rows = _empty_rows()
    _registry(rows, db, tmp_path, NOW.astimezone(BEIJING), NOW)
    assert rows["noon"]["evidence_id"] == saved.report_id
    assert rows["noon"]["status"] == "partial"
    saved.report_metadata = {**saved.report_metadata, "generation_status": "success", "review_status": "pass",
                             "quality_eligible": True, "publish_allowed": False}
    _registry(rows, db, tmp_path, NOW.astimezone(BEIJING), NOW)
    assert rows["noon"]["status"] == "ready" and "模型复核" in rows["noon"]["detail"]
    saved.report_metadata = {"delivery_mode": "manual"}
    _registry(rows, db, tmp_path, NOW.astimezone(BEIJING), NOW)
    assert rows["noon"]["status"] == "missing"


def test_freshness_uses_timestamp_and_actual_business_windows(tmp_path):
    directory = tmp_path / "monitoring/warehouse_freshness"
    directory.mkdir(parents=True)
    path = directory / "latest.json"
    snap = {"checked_at": NOW.isoformat(), "status": "attention",
            "items": [{"source": "twelvedata_xauusd:5m", "status": "late", "reason": "最近应到收盘缺失"}]}
    path.write_text(json.dumps(snap))
    rows = _empty_rows()
    _warehouse(rows, tmp_path, NOW, 60)
    assert rows["market"]["status"] == "partial" and "最近应到收盘缺失" in rows["market"]["diagnostic"]
    assert rows["macro"]["status"] == "unknown"
    _warehouse(rows, tmp_path, NOW + timedelta(minutes=61), 60)
    assert rows["market"]["status"] == "stale"
    assert close_schedule_state(health(), systemctl=lambda *_: "") == "STOPPED"
    timers = "finance-agent-gold-daily-close@2026-11-30.timer loaded active waiting"
    assert close_schedule_state(health(), systemctl=lambda *_: timers) == "RUNNING"


def test_dated_snapshots_never_move_backwards_or_borrow_today(tmp_path, monkeypatch):
    snapshot = dict(schema_version="daily_operations.v1", day=DAY.isoformat(), timezone="Asia/Shanghai",
                    checked_at=NOW.isoformat(), items=list(_empty_rows().values()))
    persist_daily_operations(tmp_path, snapshot)
    persist_daily_operations(tmp_path, {**snapshot, "checked_at": (NOW - timedelta(minutes=1)).isoformat()})
    assert read_daily_operations(tmp_path, DAY, NOW)["checked_at"] == NOW.isoformat()
    assert read_daily_operations(tmp_path, DAY, NOW + timedelta(hours=3))["observation"] == "stale"
    assert read_daily_operations(tmp_path, DAY, NOW + timedelta(days=1))["observation"] == "archived"
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    with pytest.raises(HTTPException) as ex:
        daily_operations(date(2026, 12, 9))
    assert ex.value.status_code == 404
    (tmp_path / f"monitoring/daily_operations/{DAY}.json").write_text("{}")
    with pytest.raises(HTTPException) as ex:
        daily_operations(DAY)
    assert ex.value.status_code == 503


def test_incomplete_cme_totals_name_missing_fields_and_keep_code_for_debugging():
    db = Mock()
    db.get.return_value = SimpleNamespace(updated_at=NOW, status="blocked", reason="CME_TOTAL_UNKNOWN",
                                          selected_receipt_id=15, source_generation=2, selected_fingerprint="edition")
    db.execute.return_value.all.return_value = [
        ("open_interest", "pass", 34), ("oi_change", "pass", 34), ("globex_volume", "unknown", 34),
        ("outcry_volume", "unknown", 34), ("pnt_volume", "unknown", 34),
    ]
    row = _empty_rows()["options"]
    _options(row, db, NOW.astimezone(BEIJING), NOW,
             {"source_date": "2026-12-09", "edition": "PRELIMINARY", "evidence_id": "pdf-digest"})
    assert row["status"] == "blocked" and row["reason_code"] == "CME_TOTAL_UNKNOWN"
    assert "UNKNOWN" not in row["detail"] and "68/170" in row["detail"]
    assert all(text in row["detail"] for text in ("电子盘成交量", "场内成交量", "协商成交量", "不能用于策略"))
    db.scalar.assert_not_called()


def test_oi_results_require_both_fields_for_every_official_month_and_side():
    groups = {("JAN27", "CALL"), ("JAN27", "PUT")}
    checks = [SimpleNamespace(expiry="JAN27", side=side, field_code=field, status="pass", actual=x, expected=x)
              for side, values in (("CALL", (100, -3)), ("PUT", (50, 0)))
              for field, x in zip(("open_interest", "oi_change"), values, strict=True)]
    totals, months, _ = _checked_monthly_totals(groups, checks)
    assert months == {"JAN27": 150} and totals["CALL"]["oi_change"] == -3 and totals["PUT"]["oi_change"] == 0
    assert _checked_monthly_totals(groups, checks[:-1]) is None
    assert _checked_monthly_totals(groups, [*checks, checks[0]]) is None
    checks[0].actual = 101
    assert _checked_monthly_totals(groups, checks) is None
    checks[0].actual = checks[0].expected
    checks[0].status = "unknown"
    assert _checked_monthly_totals(groups, checks) is None


def test_weekly_monitor_uses_sunday_delivery_and_verifies_the_friday_edition(db, tmp_path):
    from apps.monitoring.daily_operations import _weekly
    from tests.analysis.test_report_continuity import register_system_weekly

    item, path, _, _ = register_system_weekly(db, tmp_path)
    now = datetime(2026, 12, 13, 6, 0, tzinfo=UTC)
    from uuid import UUID
    task_row = TaskRun(id=UUID(item.run_id), name=item.report_id, task_type="gold_macro_weekly",
                       status=TaskStatus.success, trade_date="2026-12-11", snapshot_id=item.snapshot_id,
                       created_at=now - timedelta(hours=3))
    db.add(task_row)
    db.commit()

    def state(at):
        row = _empty_rows()["weekly"]
        row["schedule"] = "RUNNING"
        _weekly(row, db, tmp_path, at.astimezone(BEIJING), at)
        return row

    row = state(now)
    assert row["status"] == "ready" and row["evidence_id"] == item.report_id
    assert row["href"] == "/reports/gold_macro_weekly%3A" + item.run_id
    assert state(now + timedelta(days=1))["status"] == "not_due"
    assert state(now + timedelta(days=7))["status"] == "missing"
    path.write_text("unregistered text")
    assert state(now)["status"] == "blocked"
