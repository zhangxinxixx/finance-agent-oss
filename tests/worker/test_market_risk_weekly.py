from datetime import date
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.llm.audit import canonical_sha256
from apps.worker.pipelines import market_risk_weekly as pipeline
from database.models.report import ReportBase
from database.models.task import Base, TaskRun, TaskStatus


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    ReportBase.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as session:
        yield session


def test_freeze_recovers_after_failed_commit_and_preserves_error_detail(db_session, tmp_path, monkeypatch):
    day = date(2026, 12, 11)
    uid, rid = pipeline.identity(day, 1)
    packet = {
        "schema": "market_risk_weekly.v1",
        "report_type": pipeline.KIND,
        "report_id": rid,
        "run_id": str(uid),
        "edition": 1,
        "trade_date": str(day),
        "research_cutoff": "2026-12-13 18:00:00 北京时间",
        "series": {},
        "sources": {},
        "gaps": [],
        "capex": {"status": "unavailable"},
        "notes": [],
        "policy": [],
        "leads": [],
        "calendar": [],
    }
    fake_result = {"quality": {"status": "PARTIAL", "core_gaps": []}, "diagnosis": {"label": "neutral"}}
    monkeypatch.setattr(pipeline, "study", lambda _pkt: fake_result)

    # First run fails with an explicit validation error and keeps the message in error_summary.
    with pytest.raises(ValueError, match="bad upstream manifest"):
        pipeline.run(
            db_session,
            tmp_path,
            day,
            edition=1,
            action="freeze",
            prepare_packet=lambda: (_ for _ in ()).throw(ValueError("bad upstream manifest")),
        )
    failed_task = db_session.get(TaskRun, uid)
    assert failed_task is not None
    assert failed_task.status == TaskStatus.failed
    assert "bad upstream manifest" in (failed_task.error_summary or "")

    # Simulate an orphan immutable frozen_inputs.json left on disk when DB commit failed before snapshot_id saved.
    frozen_path, _ = pipeline._paths(tmp_path, day, uid)
    frozen_path.parent.mkdir(parents=True, exist_ok=True)
    frozen_path.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    assert failed_task.snapshot_id is None

    receipt = pipeline.run(db_session, tmp_path, day, edition=1, action="freeze")
    assert receipt["status"] == "already_frozen"
    recovered = db_session.get(TaskRun, uid)
    assert recovered.status == TaskStatus.pending
    assert recovered.snapshot_id == f"{pipeline.KIND}:{canonical_sha256(packet)}"
    assert recovered.error_summary is None
