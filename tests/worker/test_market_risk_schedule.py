from datetime import UTC, date, datetime
from pathlib import Path

from dagster import build_schedule_context
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from apps.worker.pipelines import market_risk_scheduled as schedule, market_risk_weekly as weekly
from apps.output.market_risk_bundle import verified_market_risk_bundle
from dagster_finance.jobs.market_risk_weekly_job import market_risk_weekly_job
from dagster_finance.schedules.market_risk_weekly_schedule import market_risk_weekly_sunday
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus
from scripts.register_market_risk_weekly import register
from scripts.run_market_risk_weekly import registry
from tests.worker.test_market_risk_delivery import DAY, RID, packet


SUNDAY = datetime.fromisoformat("2026-12-13T12:30:00+08:00")


@pytest.fixture()
def system(tmp_path, monkeypatch):
    path = tmp_path / "serve"
    engine = registry(path, readonly=False)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(path))
    with Session(engine) as session:
        yield path, session
    engine.dispose()


def test_schedule_uses_shanghai_time_and_stable_friday_key():
    slot = datetime(2026, 12, 20, 4, 30, tzinfo=UTC)
    with build_schedule_context(scheduled_execution_time=slot) as context:
        request = market_risk_weekly_sunday(context)
    assert market_risk_weekly_sunday.cron_schedule == "30 12 * * 0"
    assert market_risk_weekly_sunday.execution_timezone == "Asia/Shanghai"
    assert request.run_key == "market_risk_weekly:2026-12-18"
    assert request.tags["trade_date"] == "2026-12-18"
    assert schedule.trade_date(datetime(2027, 1, 3, 4, 30, tzinfo=UTC)) == date(2027, 1, 1)
    for bad in [slot.replace(tzinfo=None), slot.replace(minute=10), slot.replace(day=19)]:
        with pytest.raises(ValueError):
            schedule.trade_date(bad)


def test_real_dagster_execution_replays_once_without_recollection(system, monkeypatch):
    root, db = system
    uid, rid = weekly.identity(DAY, 1)
    calls = []

    def captured(session, location, day, at, run_id):
        calls.append(run_id)
        assert location == root and day == DAY and at == SUNDAY
        return packet() | dict(
            edition=1, run_id=str(uid), report_id=rid, scheduled_for=at.isoformat(), dagster_run_id=run_id
        )

    monkeypatch.setattr(schedule, "collect", captured)
    with build_schedule_context(scheduled_execution_time=SUNDAY) as context:
        req = market_risk_weekly_sunday(context)
    for state in ["generated", "already_registered"]:
        result = market_risk_weekly_job.execute_in_process(run_config=req.run_config, resources={"db_session": db})
        assert result.success
        output = result.output_for_node("market_risk_weekly_op")
        assert output["report_id"] == rid and output["status"] == state
    assert len(calls) == 1
    report = db.get(ReportItem, rid)
    assert report.report_metadata["model_calls"] == 0
    assert report.report_metadata["dagster_run_id"] == calls[0]
    assert report.report_metadata["publish_allowed"] is report.report_metadata["execution_ready"] is False
    assert verified_market_risk_bundle(report, report.artifacts, root)
    _, folder = weekly._paths(root, DAY, uid)
    body = (folder / "analysis.md").read_text()
    assert "系统自动研究稿" in body and "橙红色" not in body and "3.76%" in body and "28bp" in body
    (folder / "analysis.md").write_text("changed")
    assert not verified_market_risk_bundle(report, report.artifacts, root)
    with pytest.raises(ValueError, match="hash"):
        schedule.run_scheduled(db, root, scheduled_for=SUNDAY, dagster_run_id="rerun")
    assert len(calls) == 1


def test_import_is_exact_and_preserves_existing_edition(system, tmp_path, monkeypatch):
    root, target = system
    source = tmp_path / "local"
    engine = registry(source, readonly=False)
    with Session(engine) as original:
        weekly.run(original, source, DAY, edition=2, action="freeze", prepare_packet=packet)
        receipt = weekly.run(original, source, DAY, edition=2, action="generate")
    engine.dispose()
    assert register(target, root, source, DAY, 2)["status"] == "preview"
    assert not (root / "outputs").exists()
    assert target.get(ReportItem, RID) is None
    one = register(target, root, source, DAY, 2, apply=True)
    assert one["input_sha256"] == receipt["input_sha256"]
    assert register(target, root, source, DAY, 2, apply=True)["status"] == "already_registered"
    monkeypatch.setattr(
        schedule, "collect", lambda *_: pytest.fail("do not generate over an existing reviewed edition")
    )
    same = schedule.run_scheduled(target, root, scheduled_for=SUNDAY, dagster_run_id="later")
    assert same["status"] == "already_registered" and same["report_id"] == RID
    assert target.scalar(select(func.count()).select_from(ReportItem)) == 1
    output = Path(same["path"])
    assert output.read_bytes() == Path(receipt["path"]).read_bytes()
    output.write_text("preexisting conflict")
    with pytest.raises(FileExistsError):
        register(target, root, source, DAY, 2, apply=True)
    assert output.read_text() == "preexisting conflict"


def test_missing_core_records_failure_without_freezing_or_publishing(system, monkeypatch):
    root, db = system
    uid, _ = weekly.identity(DAY, 1)
    monkeypatch.setattr(schedule.policy_liquidity, "run", lambda *a, **kw: {"version": "v1"})
    monkeypatch.setattr(
        weekly,
        "prepare",
        lambda *a, **kw: packet() | {"series": {}, "policy_liquidity": {"snapshot_id": "policy_liquidity:v1"}},
    )
    with pytest.raises(ValueError, match="missing weekly core"):
        schedule.run_scheduled(db, root, scheduled_for=SUNDAY, dagster_run_id="missing")
    assert db.get(TaskRun, uid).status == TaskStatus.failed
    assert not weekly._paths(root, DAY, uid)[0].exists()
    assert db.scalar(select(func.count()).select_from(ReportItem)) == 0
