import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from apps.api.services.gold_flash_service import get_gold_flash
from apps.features.news.daily_market_brief import build_daily_market_brief
from apps.features.news.event_candidates import build_event_candidates
from apps.worker.gold_flash_snapshot import archive_gold_flash, gold_window


def test_window_requires_seven_consecutive_completed_bars():
    start = datetime(2026, 12, 9, 0, 30, tzinfo=UTC)
    bars = {start + i * timedelta(minutes=5): SimpleNamespace(close=4000 + i, warehouse_fact_id=i)
            for i in range(7)}
    observed = gold_window("2026-12-09T08:32:10+08:00", bars)
    assert (observed["open_price"], observed["end_price"], observed["change_pct"]) == (4000, 4006, 0.15)
    assert observed["start"] == start.isoformat()
    del bars[start + timedelta(minutes=15)]
    assert gold_window(start.isoformat(), bars) is None


def test_gold_flash_uses_snapshot_time_and_expires_articles(tmp_path):
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    def publish(run, age, articles):
        path = tmp_path / "features/news/2026-12-09" / run / "gold_flash.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"as_of": (now - timedelta(hours=age)).isoformat(),
                                    "run_id": run, "editor_status": "ok", "items": articles, "sources": []}))

    publish("zzzz-older", 2, [])
    publish("aaaa-newer", 1, [{"id": "fresh", "published_at": (now - timedelta(hours=4)).isoformat()},
                               {"id": "expired", "published_at": (now - timedelta(hours=24, minutes=30)).isoformat()}])
    result = get_gold_flash(root=tmp_path, now=now)
    assert result["run_id"] == "aaaa-newer"
    assert [x["id"] for x in result["items"]] == ["fresh"]
    stale = get_gold_flash(root=tmp_path, now=now + timedelta(days=2))
    assert stale["status"] == "stale" and stale["items"] == []
    failed = tmp_path / "features/news/2026-12-09/new-attempt/gold_flash.json"
    failed.parent.mkdir()
    failed.write_text(json.dumps({"as_of": now.isoformat(), "run_id": "new-attempt",
                                  "editor_status": "unavailable", "items": [], "sources": []}))
    result = get_gold_flash(root=tmp_path, now=now)
    assert result["status"] == "partial" and result["run_id"] == "aaaa-newer"
    assert result["last_attempt"]["run_id"] == "new-attempt" and [i["id"] for i in result["items"]] == ["fresh"]
    failed.write_text(failed.read_text().replace("unavailable", "empty"))
    assert get_gold_flash(root=tmp_path, now=now)["items"] == []


def _failed_sources() -> list[dict[str, object]]:
    return [
        {"collector": "google_news_rss", "status": "unavailable", "collected_items": 0},
        {"collector": "reuters_public_news", "status": "unavailable", "collected_items": 0},
    ]


def test_failed_discovery_fetch_keeps_the_previous_sourced_edition(tmp_path, monkeypatch) -> None:
    now = datetime(2026, 12, 11, 0, 23, tzinfo=UTC)
    previous = tmp_path / "features/news/2026-12-11/previous/gold_flash.json"
    previous.parent.mkdir(parents=True)
    article = {"id": "kept", "published_at": (now - timedelta(hours=2)).isoformat(), "publisher": "路透社"}
    previous.write_text(json.dumps({
        "as_of": (now - timedelta(hours=4)).isoformat(), "run_id": "previous",
        "editor_status": "ok", "items": [article], "sources": [],
    }))
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED", "1")
    monkeypatch.setattr(
        "apps.worker.gold_flash_editor.edit_gold_flash_items",
        lambda raw_items, *, as_of, run_id, event_candidates: ([], "empty", {}),
    )
    archive_gold_flash(
        raw_items=[], as_of=now.isoformat(), run_id="failed-run", retrieved_date="2026-12-11",
        storage_root=tmp_path, db=None, collectors=_failed_sources(),
    )
    saved = json.loads((tmp_path / "features/news/2026-12-11/failed-run/gold_flash.json").read_text())
    assert saved["editor_status"] == "unavailable"
    assert saved["items"] == []
    result = get_gold_flash(root=tmp_path, now=now)
    assert result["status"] == "partial"
    assert result["run_id"] == "previous"
    assert result["items"] == [article]
    assert result["last_attempt"]["run_id"] == "failed-run"


def test_editor_empty_remains_empty_when_an_article_was_available(tmp_path, monkeypatch) -> None:
    now = datetime(2026, 12, 11, 0, 23, tzinfo=UTC)
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED", "1")
    monkeypatch.setattr(
        "apps.worker.gold_flash_editor.edit_gold_flash_items",
        lambda raw_items, *, as_of, run_id, event_candidates: ([], "empty", {}),
    )
    article = {
        "title": "金价在美联储决议前于3800美元下方盘整 - 财联社",
        "source_key": "google_news_rss",
        "domain": "cls.cn",
        "url": "https://news.google.com/rss/articles/kept",
        "published_at": (now - timedelta(hours=2)).isoformat(),
        "raw_payload": {"publisher": "财联社"},
        "duplicate_key": "kept",
    }
    archive_gold_flash(
        raw_items=[article], as_of=now.isoformat(), run_id="edited-empty", retrieved_date="2026-12-11",
        storage_root=tmp_path, db=None, collectors=_failed_sources(),
    )
    saved = json.loads((tmp_path / "features/news/2026-12-11/edited-empty/gold_flash.json").read_text())
    assert saved["editor_status"] == "empty"
    assert "headline_translations" not in saved
    assert get_gold_flash(root=tmp_path, now=now)["items"] == []


def test_translations_use_exact_brief_evidence_and_replays_keep_both_editions(tmp_path, monkeypatch):
    as_of = "2026-12-11T12:00:00+00:00"
    evidence = "Gold steady as traders await Fed decision"
    translated = "交易员等待美联储决议，金价持稳"
    article = {
        "title": "Gold holds steady", "summary": evidence, "source_key": "reuters_public_news",
        "domain": "reuters.com", "url": "https://www.reuters.com/markets/gold",
        "published_at": "2026-12-11T11:00:00+00:00",
    }
    bundle = build_event_candidates([article], as_of=as_of)
    brief = build_daily_market_brief(event_bundle=bundle, as_of=as_of, impact_assessments=[], market_reactions=[])
    original = brief.candidate_events[0]["what_happened"]
    assert original == evidence != article["title"]
    calls = []

    def compile_batch(material, *, as_of, run_id, headlines):
        calls.append((run_id, headlines))
        return SimpleNamespace(content=json.dumps({
            "items": [], "headline_translations": {"H1": translated},
        }), audit_id="offline")

    monkeypatch.setattr("apps.worker.gold_flash_editor._compile_batch", compile_batch)
    params = dict(
        raw_items=[item.to_dict() for item in bundle.raw_news_items], event_candidates=bundle.event_candidates,
        as_of=as_of, retrieved_date=as_of[:10], storage_root=tmp_path, db=None, collectors=[],
    )
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED", "0")
    old_path, old_status = archive_gold_flash(run_id="old", **params)
    old_bytes = (tmp_path / old_path).read_bytes()
    assert old_status == "disabled" and "headline_translations" not in json.loads(old_bytes)
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED", "1")
    path, status = archive_gold_flash(run_id="new", **params)
    new_bytes = (tmp_path / path).read_bytes()
    saved = json.loads(new_bytes)
    assert status == "empty" and saved["items"] == []
    assert saved["headline_translations"] == {original: translated}
    assert archive_gold_flash(run_id="new", **params) == (path, status)
    assert archive_gold_flash(run_id="old", **params) == (old_path, old_status)
    assert (tmp_path / path).read_bytes() == new_bytes
    assert (tmp_path / old_path).read_bytes() == old_bytes
    assert calls == [("new", {"H1": evidence})]
