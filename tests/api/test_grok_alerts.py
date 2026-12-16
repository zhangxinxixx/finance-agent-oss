import json
import sys
from dataclasses import replace
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from apps.api.routes.grok_routes import router
from apps.collectors.news.base import NewsCollectionResult, RawNewsItem
from apps.data_layer.warehouse_sources import load_news_items
from apps.worker.pipelines import news
from database.models.engine import get_db
from database.models.task import TaskRun, TaskStep
from database.models.warehouse import LoadBatch
from database.models.warehouse_news import NewsItemContext
from tests.helpers.warehouse import create_collection_schema


PATH = "/api/news/grok/alerts"
PENDING = "/api/news/grok/translations/pending"
ALERT = RawNewsItem(
    source_key="grok_bot",
    source_name="Grok",
    source_type="supplemental",
    feed_key="alerts",
    title="Policy lead",
    url="https://www.federalreserve.gov/fixture",
    domain="www.federalreserve.gov",
    published_at="2026-11-18T10:00:00+00:00",
    fetched_at="2026-11-18T10:01:00+00:00",
    duplicate_key="grok:1",
    raw_payload={"publisher": "Publisher A"},
)


@pytest.fixture
def store(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'alerts.db'}")
    create_collection_schema(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def client(store):
    app = FastAPI()
    app.include_router(router)

    def read_session():
        with Session(store) as db:
            yield db

    app.dependency_overrides[get_db] = read_session
    with TestClient(app, backend_options={"use_uvloop": find_spec("uvloop") is not None}) as client:
        yield client


def pending_ref(*items, fetched_at=ALERT.fetched_at):
    return {"source_key": "grok_bot", "pending_items": list(items), "fetched_at": fetched_at}


def add_step(db, name, **columns):
    db.add(TaskRun(name="fixture", steps=[TaskStep(name=name, **columns)]))


def test_latest_committed_revision_per_grok_key_before_limit(client, store, tmp_path):
    updated = replace(
        ALERT, title="Corrected lead", raw_payload={"publisher": "Publisher B"}, fetched_at="2026-11-19T12:00:00Z",
        summary="Historical English summary",
    )
    other = replace(ALERT, duplicate_key="grok:2", title="Second lead", published_at="2026-11-17T12:00:00Z",
                    summary="美国国债收益率回落。")
    obsolete = replace(ALERT, duplicate_key="grok:withdrawn", published_at="2026-11-18T11:00:00Z")
    with Session(store) as db:

        def load(run, *items):
            result = load_news_items(db, items, run_id=run, storage_root=tmp_path, dry_run=False)
            assert result["inserted"] == len(items)
            return result["load_batch_ids"]

        load("first", ALERT, other, obsolete, replace(other, duplicate_key="old", published_at="2026-11-16T12:00:00Z"))
        newest = "2026-11-19T12:00:00Z"
        load(
            "second",
            updated,
            replace(obsolete, url="javascript:void(0)", fetched_at=updated.fetched_at),
            replace(updated, duplicate_key="missing-time", published_at=None),
            replace(updated, duplicate_key="credentials", url="https://user@host.test/", published_at=newest),
            replace(updated, duplicate_key="malformed", url="https://[", published_at=newest),
        )
        load(
            "other-source",
            replace(updated, source_key="fed_rss", title="Different feed", fetched_at="2026-11-20T12:00:00Z"),
        )
        [batch] = load("failed", replace(updated, title="Blocked revision", fetched_at="2026-11-20T13:00:00Z"))
        db.get(LoadBatch, batch).status = "rejected"
        db.commit()
        load("pending", replace(updated, title="Uncommitted", fetched_at="2026-11-20T14:00:00Z"))
        response = client.get(PATH, params={"limit": 2})

    assert response.status_code == 200
    first, second = response.json()["alerts"]
    assert first == {
        "id": ALERT.duplicate_key,
        "title": updated.title,
        "url": updated.url,
        "publisher": "Publisher B",
        "published_at": "2026-11-18T10:00:00+00:00",
        "content_kind": "event",
    }
    assert second["id"] == other.duplicate_key
    assert second["summary"] == other.summary
    assert [row["id"] for row in client.get(PATH).json()["alerts"]] == [ALERT.duplicate_key, other.duplicate_key, "old"]


def test_empty_limit_and_storage_failure(client, store, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("GET attempted file access or collection")

    monkeypatch.setenv("GROK_ALERTS_FILE", str(tmp_path / "grok.json"))
    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(Path, "glob", forbidden)
    monkeypatch.setattr(news, "_collectors", forbidden)
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.json() == {"alerts": []}
    assert client.get(PENDING).json() == {"pending": []}
    for limit in (0, 101):
        assert client.get(PATH, params={"limit": limit}).status_code == 422
        assert client.get(PENDING, params={"limit": limit}).status_code == 422
    # Remove the test table to exercise a real read error.
    NewsItemContext.__table__.drop(store)
    assert client.get(PATH).status_code == 503
    item = {"id": ALERT.duplicate_key, "published_at": ALERT.published_at, "url": ALERT.url}
    with Session(store) as db:
        add_step(db, "news_collect", source_refs=json.dumps([pending_ref(item)]))
        db.commit()
    assert client.get(PENDING).status_code == 503
    TaskStep.__table__.drop(store)
    assert client.get(PENDING).status_code == 503


def test_cli_pending_resolves_only_after_committed_chinese_delivery(client, store, tmp_path, monkeypatch):
    from apps.runtime import task_recorder
    from scripts import import_grok_alerts

    item = {"id": ALERT.duplicate_key, "url": ALERT.url, "published_at": ALERT.published_at}
    ref = pending_ref(item)
    result = NewsCollectionResult("grok_bot", "unavailable", [], [ref])
    sessions = sessionmaker(store)
    monkeypatch.setattr(task_recorder, "SessionLocal", sessions)
    monkeypatch.setattr(import_grok_alerts, "collect_grok_bot_alerts", lambda **kwargs: result)
    monkeypatch.setattr(sys, "argv", ["import_grok_alerts", str(tmp_path / "export.json")])
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    assert import_grok_alerts.main() == 1  # An all-pending delivery commits a failed CLI step.
    assert client.get(PENDING).json() == {"pending": [item]}

    translated = replace(ALERT, title="利率线索", summary="实际利率回落。", raw_payload={"publisher": "美联储"})
    with sessions() as db:
        def load(run, *items):
            loaded = load_news_items(db, items, run_id=run, storage_root=tmp_path, dry_run=False)
            assert loaded["inserted"] == len(items)
            return loaded["load_batch_ids"]

        load("older", replace(translated, fetched_at="2026-11-18T10:00:59Z"))
        load("other-source", replace(translated, source_key="fed_rss"))
        load("legacy-english", replace(translated, summary="Real yields fell."))
        [batch] = load("failed", translated)
        db.get(LoadBatch, batch).status = "rejected"
        db.commit()
        load("translated", replace(translated, fetched_at="2026-11-18T18:01:00+08:00"))
        assert client.get(PENDING).json() == {"pending": [item]}
        db.commit()
    assert client.get(PENDING).json() == {"pending": []}
    assert import_grok_alerts.main() == 1  # Same source time, later task commit.
    assert client.get(PENDING).json() == {"pending": []}
    ref["fetched_at"] = "2026-11-18T10:02:00Z"
    assert import_grok_alerts.main() == 1
    assert client.get(PENDING).json() == {"pending": [item]}
    ref["fetched_at"] = ALERT.fetched_at
    assert import_grok_alerts.main() == 1
    assert client.get(PENDING).json() == {"pending": [item]}


def test_pending_filters_task_receipts_and_limits_after_reconciliation(client, store, tmp_path):
    older = {"id": "older", "url": ALERT.url, "published_at": ALERT.published_at}
    newer = {**older, "id": "newer", "published_at": "2026-11-19T01:00:00+08:00"}
    translated = replace(ALERT, duplicate_key="newer", title="利率决定", raw_payload={"publisher": "美联储"},
                         published_at=newer["published_at"], fetched_at="2026-11-19T12:00:00Z")
    invalid = [
        dict(older, id=""), dict(older, id="bad-date", published_at="2026-11-18T01:00:00"),
        *[dict(older, id=url, url=url) for url in ("http://[", "ftp://host.test/", "http://127.0.0.1/",
                                                    "https://user:pw@host.test/")],
    ]
    with Session(store) as db:
        add_step(db, "news_collect", source_refs=json.dumps([pending_ref(dict(older, raw_path="private"), *invalid)]))
        add_step(db, "grok_bot", source_refs=json.dumps([
            pending_ref(newer), {"pending_translations": 12}, {"source_key": "grok_bot", "pending_items": []},
            dict(pending_ref(dict(older, id="other")), source_key="fed_rss"),
            pending_ref(dict(older, id="undated"), fetched_at="bad"),
        ]))
        irrelevant = [pending_ref(dict(older, id="irrelevant"))]
        add_step(db, "news_brief", source_refs=json.dumps(irrelevant))
        add_step(db, "grok_bot", output_json=json.dumps({"source_refs": irrelevant}))
        add_step(db, "news_collect", output_json=json.dumps({"collector_statuses": irrelevant}))
        add_step(db, "news_collect", source_refs='[{"pending_items":')
        db.commit()
        add_step(db, "news_collect", source_refs=json.dumps(irrelevant))
        db.flush()
        assert client.get(PENDING).json() == {
            "pending": [dict(newer, published_at="2026-11-18T17:00:00+00:00"), older],
        }
        db.rollback()
        loaded = load_news_items(db, [translated], run_id="recovery", storage_root=tmp_path, dry_run=False)
        assert loaded["inserted"] == 1
        db.commit()
    assert client.get(PENDING, params={"limit": 1}).json() == {"pending": [older]}

    with Session(store) as db:
        refs = [pending_ref(*(dict(older, id=f"same-time-{i:03d}") for i in range(510)))]
        add_step(db, "grok_bot", source_refs=json.dumps(refs))
        db.commit()
    maximum = client.get(PENDING, params={"limit": 100}).json()["pending"]
    assert len(maximum) == len({row["id"] for row in maximum}) == 100
    assert client.get(PENDING).json()["pending"] == maximum[:30]


def test_warehouse_key_collision_cannot_substitute_a_grok_lead_for_primary_evidence(store, tmp_path, monkeypatch):
    older = replace(ALERT, published_at="2020-01-01T00:00:00Z", fetched_at="2020-01-01T01:00:00Z")
    primary = replace(older, source_key="fed_rss", source_type="official", title="Primary observation")
    lead = replace(older, fetched_at="2020-01-02T01:00:00Z")
    state = news.NewsPipelineState(
        raw_items=[primary], warehouse_record_ids=[primary.duplicate_key], warehouse_status="loaded"
    )
    # Calendar publication has a separate transaction owner. Exercise the
    # real DWD read and record the reason sent to that owner.
    failures = []
    monkeypatch.setattr(
        news, "record_calendar_publication_failure", lambda state, **args: failures.append(args["reason"])
    )
    with Session(store) as db:
        result = load_news_items(db, [primary, lead], run_id="collision", storage_root=tmp_path, dry_run=False)
        assert result["inserted"] == 2
        db.commit()
        with pytest.raises(RuntimeError, match="DWD_NEWS_INPUTS_MISSING"):
            news.run_news_step("news_feature", state, storage_root=tmp_path, run_id="collision", db_session=db)
    assert failures == ["DWD_NEWS_INPUTS_MISSING"]
    assert state.event_bundle is None


@pytest.mark.parametrize("primary_available", [False, True])
def test_dagster_collect_preserves_primary_coverage(store, tmp_path, client, monkeypatch, primary_available):
    from dagster_finance.jobs.premarket_job import premarket_job

    pending = {"id": "grok:untranslated", "url": ALERT.url + "/other", "published_at": ALERT.published_at}
    grok_ref = dict(pending_ref(pending), source="grok_bot", url=ALERT.url)

    def fixture_alert(**kwargs):
        now = datetime.now(UTC).isoformat()
        return NewsCollectionResult(
            "grok_bot",
            "partial",
            [replace(ALERT, published_at=now, fetched_at=now)],
            [grok_ref],
        )

    primary_key = "google_news_rss"
    primary_item = replace(
        ALERT,
        source_key=primary_key,
        duplicate_key="google:1",
        source_type="aggregator",
        published_at=datetime.now(UTC).isoformat(),
    )

    def primary(**kwargs):
        if primary_available:
            return NewsCollectionResult(primary_key, "success", [primary_item], [{"source": primary_key}])
        return NewsCollectionResult(primary_key, "unavailable", [], [])

    monkeypatch.setenv("FINANCE_AGENT_DISABLE_JIN10", "1")
    monkeypatch.setenv("NEWS_WEB_SEARCH_FALLBACK_ENABLED", "false")
    module_name = "apps.collectors.news.grok_bot"
    monkeypatch.setitem(sys.modules, module_name, None)
    for value in ("", "  "):
        monkeypatch.setenv("GROK_ALERTS_FILE", value)
        assert "grok_bot" not in dict(news._collectors())

    # The separately delivered adapter is represented only at its collector boundary.
    module = ModuleType(module_name)
    module.collect_grok_bot_alerts = fixture_alert
    monkeypatch.setitem(sys.modules, module_name, module)
    monkeypatch.setenv("GROK_ALERTS_FILE", str(tmp_path / "fixture.json"))
    grok = dict(news._collectors())["grok_bot"]
    assert grok is fixture_alert
    monkeypatch.setattr(news, "_collectors", lambda: [(primary_key, primary), ("grok_bot", grok)])
    monkeypatch.setenv("DATABASE_URL", str(store.url))
    collect_op = "premarket.news_pipeline.news_collect_op"
    news_config = {"ops": {"news_collect_op": {"config": {"storage_root": str(tmp_path)}}}}
    result = premarket_job.execute_in_process(
        op_selection=["premarket.premarket_task_run_init_op", "premarket.news_pipeline.news_init_op", collect_op],
        run_config={"ops": {"premarket": {"ops": {"news_pipeline": news_config}}}},
    )
    state = result.output_for_node(collect_op)
    expected_items = [primary_item] if primary_available else []
    expected_refs = [{"source": primary_key}] if primary_available else []
    assert state.raw_items == state.new_items == expected_items
    assert state.warehouse_record_ids == [item.duplicate_key for item in expected_items]
    assert state.source_refs == expected_refs
    assert state.news_freshness["fallback_required"] is (not primary_available)
    assert state.news_freshness["status"] == ("fresh" if primary_available else "missing")
    assert state.news_collection["coverage_status"] == ("covered" if primary_available else "uncovered")
    collected = state.step_summaries["news_collect"]
    assert collected["warehouse"]["inserted"] == 1 + len(expected_items)
    assert collected["source_refs"] == [*expected_refs, grok_ref]
    [alert] = client.get(PATH).json()["alerts"]
    assert (alert["id"], alert["url"], alert["publisher"]) == (ALERT.duplicate_key, ALERT.url, "Publisher A")
    assert "summary" not in alert
    assert client.get(PENDING).json() == {"pending": [pending]}


def test_content_kind_filter_handles_legacy_null_and_reclassification_without_reviving_old_revision(
    client, store, tmp_path,
):
    legacy_event = replace(ALERT, duplicate_key="grok:legacy", published_at="2026-11-18T08:00:00+00:00")
    explicit_event = replace(
        ALERT,
        duplicate_key="grok:event",
        published_at="2026-11-18T09:00:00+00:00",
        raw_payload={"publisher": "美联储", "candidate_scope": "event"},
    )
    view_item = replace(
        ALERT,
        duplicate_key="grok:view",
        url="https://example.org/views/jpm",
        published_at="2026-11-18T10:00:00+00:00",
        raw_payload={"publisher": "摩根大通", "candidate_scope": "institutional_view"},
    )
    reclassified_old = replace(
        ALERT,
        duplicate_key="grok:reclass",
        url="https://example.org/views/reclass",
        published_at="2026-11-18T11:00:00+00:00",
        fetched_at="2026-11-18T11:01:00+00:00",
        raw_payload={"publisher": "瑞银", "candidate_scope": "event"},
    )
    reclassified_new = replace(
        reclassified_old,
        fetched_at="2026-11-18T12:01:00+00:00",
        raw_payload={"publisher": "瑞银", "candidate_scope": "institutional_view"},
    )
    with Session(store) as db:
        first = load_news_items(
            db,
            [legacy_event, explicit_event, view_item, reclassified_old],
            run_id="batch-1",
            storage_root=tmp_path,
            dry_run=False,
        )
        assert first["inserted"] == 4
        second = load_news_items(
            db,
            [reclassified_new],
            run_id="batch-2",
            storage_root=tmp_path,
            dry_run=False,
        )
        assert second["inserted"] == 1
        db.commit()

    all_rows = client.get(PATH).json()["alerts"]
    assert [(r["id"], r["content_kind"]) for r in all_rows] == [
        ("grok:reclass", "institutional_view"),
        ("grok:view", "institutional_view"),
        ("grok:event", "event"),
        ("grok:legacy", "event"),
    ]
    event_rows = client.get(PATH, params={"content_kind": "event"}).json()["alerts"]
    assert [r["id"] for r in event_rows] == ["grok:event", "grok:legacy"]
    view_rows = client.get(PATH, params={"content_kind": "institutional_view"}).json()["alerts"]
    assert [r["id"] for r in view_rows] == ["grok:reclass", "grok:view"]
    assert client.get(PATH, params={"content_kind": "invalid"}).status_code == 422
