from datetime import UTC, datetime, timedelta
from uuid import uuid4

from apps.features.macro.fomc_editions import latest_fomc_brief
from apps.worker import fomc_brief


def test_published_edition_preserves_failed_attempt_clock_and_is_replayable(monkeypatch, tmp_path):
    now = datetime.now(UTC)
    decision = now + timedelta(hours=2)
    commits = []

    class Session:
        def commit(self):
            commits.append(True)

    monkeypatch.setattr(fomc_brief, "refresh_fedwatch", lambda *args, **kwargs: None)
    monkeypatch.setattr(fomc_brief, "get_latest_fedwatch_factor_view", lambda *a, **kw: {
        "latest_attempt": {"collected_at": now, "reason": "source_time_in_future"}})
    monkeypatch.setattr(fomc_brief, "collect_fomc_release", lambda **kw: {})
    monkeypatch.setattr(fomc_brief, "_market", lambda *a: {"observations": [], "windows": [], "warnings": []})
    args = dict(session=Session(), storage_root=tmp_path, meeting_date=decision.date(),
                decision_at=decision, press_at=decision + timedelta(minutes=30), run_id=str(uuid4()),
                calendar_url="https://www.federalreserve.gov/", stage="preview")
    brief = fomc_brief.publish_fomc_brief(**args)
    assert brief["latest_fedwatch_attempt"]["collected_at"] == now.isoformat()
    assert latest_fomc_brief(tmp_path, datetime.now(UTC)) == brief
    assert latest_fomc_brief(tmp_path, now - timedelta(hours=1)) is None
    assert fomc_brief.publish_fomc_brief(**args) == brief
    assert commits == [True]
