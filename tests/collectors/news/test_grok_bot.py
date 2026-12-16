import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from apps.collectors.news.grok_bot import collect_grok_bot_alerts
from apps.data_layer.collection_ingestion import ingest_news_collection
from database.migrations.runtime import run_database_migrations
from database.models.task import TaskRun, TaskStatus
from database.models.warehouse_sources import NewsItemFact
from database.queries.warehouse_news import list_warehouse_news_items


ALERT = {
    "title": "黄金与实际收益率",
    "url": "https://example.org/research/Gold?series=TIPS",
    "publisher": "宏观研究机构",
    "published_at": "2026-11-19T11:30:00-05:00",
    "summary": "本文比较黄金与十年期实际收益率。",
}


@pytest.fixture
def export(tmp_path, monkeypatch):
    path = tmp_path / "handoff.json"
    monkeypatch.setenv("GROK_ALERTS_FILE", str(path))
    return path


def collect(tmp_path, date="2026-11-20"):
    return collect_grok_bot_alerts(retrieved_date=date, storage_root=tmp_path / "storage")


def test_only_reads_explicit_file_and_distinguishes_missing_input(tmp_path, monkeypatch):
    (tmp_path / "alerts.json").write_text(json.dumps({"alerts": [ALERT]}))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GROK_ALERTS_FILE", raising=False)
    unconfigured = collect(tmp_path)
    assert unconfigured.source_refs[0]["reason_code"] == "not_configured"
    monkeypatch.setenv("GROK_ALERTS_FILE", str(tmp_path / "missing.json"))
    missing = collect(tmp_path)
    assert missing.source_refs[0]["reason_code"] == "file_missing"
    for result in [unconfigured, missing]:
        assert result.status == result.source_refs[0]["status"] == "unavailable"
        assert result.source_key == "grok_bot"
        assert not result.items and result.unavailable_feeds and result.warnings
    assert not (tmp_path / "storage").exists()


@pytest.mark.parametrize("content", [b"", b"\xff", b"{", b"[]", b"{}", b'{"alerts": {}}', b'{"alerts": [], "n": NaN}'])
def test_malformed_document_retains_raw_and_reason(tmp_path, export, content):
    export.write_bytes(content)
    result = collect(tmp_path)
    [ref] = result.source_refs
    assert result.status == "unavailable" and not result.items
    assert ref["reason_code"] == "invalid_payload" and result.warnings
    assert (tmp_path / "storage" / ref["raw_path"]).read_bytes() == content


def test_empty_document_is_distinct_and_has_both_artifacts(tmp_path, export):
    export.write_text('{"alerts":[]}')
    result = collect(tmp_path)
    [ref] = result.source_refs
    assert result.status == ref["status"] == "empty"
    assert not result.items and not result.unavailable_feeds
    root = tmp_path / "storage"
    assert json.loads((root / ref["raw_path"]).read_bytes()) == {"alerts": []}
    parsed = json.loads((root / ref["parsed_path"]).read_bytes())
    assert parsed["items"] == [] and parsed["fetched_at"] == ref["fetched_at"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("url", "javascript:alert(1)"),
        ("url", "ftp://example.org/item"),
        ("url", "https:///item"),
        ("url", "https://:443/item"),
        ("url", "https://user:password@example.org/"),
        ("url", "http://127.0.0.1/private"),
        ("url", "https://example.org:99999/"),
        ("url", "https://example.org/" + "x" * 2083),
        ("url", "https://" + "test." * 52 + "org/"),
        ("published_at", "2026-11-20"),
        ("published_at", "2026-11-20T18:30:00"),
        ("published_at", None),
        ("published_at", "yesterday"),
        ("publisher", "x" * 256),
        ("publisher", " "),
        ("title", "x" * 1025),
        ("title", 7),
        ("title", "a\x00b"),
        ("summary", "x" * 4097),
    ],
)
def test_invalid_alert_reports_row_and_field(tmp_path, export, field, value):
    export.write_text(json.dumps({"alerts": [{**ALERT, field: value}]}))
    result = collect(tmp_path)
    assert result.status == "unavailable" and result.items == []
    assert result.source_refs[0]["reason_code"] == "invalid_alert"
    assert "alerts[0]" in result.warnings[0] and field in result.warnings[0]


def test_mixed_export_keeps_valid_original_links_and_rejects_invalid_row(tmp_path, export):
    article = {**ALERT, "source_key": "fed_rss", "verification_status": "official_confirmed"}
    other = {**article, "url": "http://example.org/news/cpi", "summary": "  "}
    export.write_text(json.dumps({"alerts": [article, other, None, {**article, "title": "已修订的标题"}]}))
    result = collect(tmp_path)
    [first, second] = result.items
    assert result.status == result.source_refs[0]["status"] == "partial"
    assert result.source_refs[0]["rejected_item_count"] == 1 and "alerts[2]" in result.warnings[0]
    assert first.url == ALERT["url"] and first.title == "已修订的标题"
    assert first.published_at == "2026-11-19T16:30:00+00:00"
    assert first.summary == ALERT["summary"] and second.summary is None
    assert first.domain == "example.org" and first.raw_payload["publisher"] == ALERT["publisher"]
    assert first.source_key == "grok_bot" and first.source_type == "supplemental"
    assert first.verification_status == "single_source"


def test_minimal_alert_preserves_case_sensitive_article_identity(tmp_path, export):
    minimal = dict(ALERT)
    del minimal["summary"]
    other = {**minimal, "url": minimal["url"].replace("/Gold", "/gold"), "summary": minimal["title"]}
    export.write_text(json.dumps({"alerts": [minimal, other]}))
    first, second = collect(tmp_path).items
    assert first.duplicate_key != second.duplicate_key
    assert first.summary is None and second.summary is None


def test_retry_and_title_revision_round_trip_through_news_ingestion(tmp_path, export):
    root = tmp_path / "storage"
    document = json.dumps({"alerts": [ALERT, ALERT]}, indent=2).encode()
    export.write_bytes(document)
    first = collect(tmp_path)
    [item] = first.items
    [ref] = first.source_refs
    assert first.status == "success" and ref["status"] == "available"
    assert ref["raw_path"] == item.raw_path and ref["parsed_path"] == item.parsed_path
    raw = root / item.raw_path
    parsed = root / item.parsed_path
    assert raw.read_bytes() == document
    parsed_bytes = parsed.read_bytes()
    assert json.loads(parsed_bytes)["items"] == [item.to_dict()]

    export.write_bytes(document)
    retry = collect(tmp_path, date="2026-11-21")
    assert retry.items == [item]
    revised_title = "实际收益率分析更新"
    export.write_text(json.dumps({"alerts": [{**ALERT, "title": revised_title}]}))
    revision = collect(tmp_path, date="2026-11-21")
    [revised] = revision.items
    assert revised.duplicate_key == item.duplicate_key
    assert revised.raw_path != item.raw_path and revised.parsed_path != item.parsed_path
    assert raw.read_bytes() == document and parsed.read_bytes() == parsed_bytes

    export.write_text('{"alerts":[]}')
    empty = collect(tmp_path)
    db_url = f"sqlite:///{tmp_path / 'warehouse.sqlite'}"
    run_database_migrations(db_url)
    engine = create_engine(db_url)
    producer = uuid4()
    with Session(engine) as session:
        session.add(TaskRun(id=producer, name="local export", status=TaskStatus.success))
        session.flush()
        for result, inserted, skipped in [(first, 1, 0), (retry, 0, 1), (revision, 1, 0)]:
            loaded = ingest_news_collection(
                session, result.items, source_refs=result.source_refs, storage_root=root, run_id=str(producer)
            )
            assert (loaded["inserted"], loaded["skipped"], loaded["raw_ready"]) == (inserted, skipped, 1)
            assert loaded["rejected"] == 0 and loaded["raw_blocked"] == []
        replay = ingest_news_collection(
            session, retry.items, source_refs=retry.source_refs, storage_root=root, run_id=str(uuid4())
        )
        assert (replay["inserted"], replay["skipped"], replay["load_batch_ids"]) == (0, 1, [])
        receipt = ingest_news_collection(
            session, empty.items, source_refs=empty.source_refs, storage_root=root, run_id=str(producer)
        )
        assert receipt["raw_registered"] == 1 and receipt["inserted"] == 0
        session.commit()
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(NewsItemFact)) == 2
        [row] = list_warehouse_news_items(session, str(producer))
        assert row["source_key"] == "grok_bot" and row["title"] == revised_title
        assert row["duplicate_key"] == item.duplicate_key and row["url"] == item.url
        assert row["raw_payload"]["publisher"] == ALERT["publisher"]
        assert row["verification_status"] == "single_source" and row["source_type"] == "supplemental"
    engine.dispose()

def test_recurring_url_preserves_separate_publications(tmp_path, export):
    export.write_text(json.dumps({"alerts": [
        {**ALERT, "published_at": stamp} for stamp in (
            "2026-11-12 15:00 UTC", "2026-11-12T10:00:00-05:00", "2026-11-16T10:00:00Z"
        )
    ]}))
    result = collect(tmp_path)
    assert result.status == "success"
    assert len({item.duplicate_key for item in result.items}) == 2

def test_grok_supplies_translation_and_pending_rows_can_be_redelivered(tmp_path, export):
    first = dict(ALERT, title="FOMC raises rates by 25 bps", publisher="U.S. Treasury",
                 summary="利率市场：real yields rise")
    second = dict(ALERT, url="https://example.org/other")
    export.write_text(json.dumps({"alerts": [first, second]}))
    partial = collect(tmp_path)
    assert [r.url for r in partial.items] == [second["url"]]
    assert partial.source_refs[0]["reason_code"] == "grok_translation_required"
    assert partial.source_refs[0]["pending_translations"] == 1
    [pending] = partial.source_refs[0]["pending_items"]
    assert set(pending) == {"id", "url", "published_at"}
    assert pending["url"] == first["url"]
    assert pending["published_at"] == "2026-11-19T16:30:00+00:00"
    assert "待专用 Grok 补译" in partial.warnings[0]
    source = dict(first, title_zh="FOMC 加息 25 bps", publisher_zh="美国财政部", summary_zh="利率市场：实际收益率上升")
    export.write_text(json.dumps({"alerts": [source, second]}))
    completed = collect(tmp_path)
    assert completed.status == "success"
    translated = completed.items[0]
    assert (translated.title, translated.raw_payload["publisher"], translated.summary) == (
        source["title_zh"], source["publisher_zh"], source["summary_zh"])
    assert translated.url == first["url"] and translated.duplicate_key == pending["id"]
    assert not completed.source_refs[0].get("pending_items")
    assert json.loads((tmp_path / "storage" / translated.raw_path).read_text())["alerts"][0]["title"] == first["title"]
    assert collect(tmp_path).items == completed.items


@pytest.mark.parametrize("field,value", [
    ("title_zh", "FOMC 加息 50 bps"), ("title_zh", "FOMC raises rates 25 bps"),
    ("publisher_zh", None), ("summary_zh", "仍有 unresolved words"),
])
def test_untranslated_or_changed_values_stay_out_of_facts(tmp_path, export, field, value):
    row = dict(ALERT, title="FOMC raises rates by 25 bps", title_zh="FOMC 加息 25 bps",
               publisher="Federal Reserve Board", publisher_zh="美国联邦储备委员会",
               summary="The decision was unanimous", summary_zh="决定一致通过")
    row[field] = value
    export.write_text(json.dumps({"alerts": [row]}))
    result = collect(tmp_path)
    assert result.status == "unavailable" and result.items == []
    assert result.source_refs[0]["pending_translations"] == 1


def test_partial_chinese_delivery_keeps_raw_and_does_not_reload_valid_rows(tmp_path, export):
    from database.models.raw_source import RawSourceLoad

    db_url = f"sqlite:///{tmp_path / 'partial.sqlite'}"
    run_database_migrations(db_url)
    engine = create_engine(db_url)
    export.write_text(json.dumps({"alerts": [ALERT, dict(ALERT, url="https://example.org/english", title="Missing Chinese title")]}))
    result = collect(tmp_path)
    assert result.status == "partial" and len(result.items) == 1
    with Session(engine) as session:
        for count in (1, 0):
            summary = ingest_news_collection(session, result.items, source_refs=result.source_refs,
                                             storage_root=tmp_path / "storage", run_id=str(uuid4()))
            assert (summary["inserted"], summary["skipped"], summary["raw_ready"]) == (count, 1 - count, 0)
            session.commit()
        assert session.scalar(select(func.count()).select_from(RawSourceLoad)) == 0
        assert session.scalar(select(func.count()).select_from(NewsItemFact)) == 1
    engine.dispose()


def test_traditional_script_requires_simplified_translation(tmp_path, export):
    row = dict(ALERT, title="黃金與美國國債")
    export.write_text(json.dumps({"alerts": [row]}))
    assert collect(tmp_path).source_refs[0]["pending_translations"] == 1
    export.write_text(json.dumps({"alerts": [dict(row, title_zh="黄金与美国国债")]}))
    assert collect(tmp_path).items[0].title == "黄金与美国国债"


def test_repackaged_delivery_skips_same_publication_and_translation(tmp_path, export):
    url = f"sqlite:///{tmp_path / 'news.db'}"
    run_database_migrations(url)
    engine = create_engine(url)
    with Session(engine) as db:
        for rows, expected in [([ALERT], (1, 0)), ([dict(ALERT, url=ALERT["url"] + "2"), ALERT], (1, 1))]:
            export.write_text(json.dumps({"alerts": rows}))
            result = collect(tmp_path)
            load = ingest_news_collection(db, result.items, source_refs=result.source_refs,
                                          storage_root=tmp_path / "storage", run_id=str(uuid4()))
            assert (load["inserted"], load["skipped"]) == expected
            assert load["raw_blocked"] == []
            db.commit()
        assert db.scalar(select(func.count()).select_from(NewsItemFact)) == 2


@pytest.mark.parametrize("translation,accepted", [
    ("黄金 ETF 增加 25 百万美元，利率上升 5 个基点", True),
    ("黄金 ETF 增加 25 亿美元，利率上升 5 个基点", False),
    ("黄金 ETF 增加 5 百万美元，利率上升 25 个基点", False),
])
def test_financial_unit_scale_and_number_binding(tmp_path, export, translation, accepted):
    export.write_text(json.dumps({"alerts": [dict(ALERT, title="Gold ETF gains 25 million USD, rates rise 5 bps",
                                                 title_zh=translation)]}))
    result = collect(tmp_path)
    assert bool(result.items) == accepted
    assert bool(result.source_refs[0].get("pending_translations")) != accepted


@pytest.mark.parametrize("source,translation,accepted", [
    ("Gold ETF inflows $2.5bn", "黄金 ETF 流入 $2.5 十亿", True),
    ("Gold ETF inflows $2.5bn", "黄金 ETF 流入 $2.5", False),
    ("Treasury issues $50B", "财政部发行 $50 十亿", True),
    ("Treasury issues $50B", "财政部发行 $50", False),
    ("NFP rises 250k", "NFP 增加 250 千", True),
    ("NFP rises 250k", "NFP 增加 250", False),
    ("Gold fell -$50", "黄金下跌 -$50", True),
    ("Gold fell -$50", "黄金上涨 +$50", False),
    ("Rates \u221225 bps", "利率 -25 个基点", True),
    ("Rates \u221225 bps", "利率 25 bps", False),
    ("Gold $100, oil \u20ac50", "黄金 \u20ac100，原油 $50", False),
    ("ETF 25 million USD, reserves 5 million oz", "ETF 25 百万盎司，储备 5 百万美元", False),
    ("Vanke bonds fall", "万科债券下跌", True),
    ("Mastercard revenue", "万事达营收", True),
])
def test_financial_abbreviations_signs_currency_binding_and_chinese_words(tmp_path, export, source, translation, accepted):
    export.write_text(json.dumps({"alerts": [dict(ALERT, title=source, title_zh=translation)]}))
    result = collect(tmp_path)
    assert bool(result.items) == accepted
    assert bool(result.source_refs[0].get("pending_translations")) != accepted


@pytest.mark.parametrize("bad_kind", ["macro", "", 123])
def test_invalid_content_kind_rejects_row_with_field_name(tmp_path, export, bad_kind):
    export.write_text(json.dumps({"alerts": [{**ALERT, "content_kind": bad_kind}]}))
    result = collect(tmp_path)
    assert result.status == "unavailable" and result.items == []
    assert result.source_refs[0]["reason_code"] == "invalid_alert"
    assert "content_kind" in result.warnings[0]


def test_content_kind_defaults_preserves_through_translation_and_tracks_reclassification(tmp_path, export):
    default_export = dict(ALERT)
    view_english = dict(
        ALERT,
        url="https://example.org/views/goldman",
        title="Goldman raises year-end gold view",
        title_zh="高盛上调年底黄金观点",
        publisher="Goldman Sachs",
        publisher_zh="高盛",
        summary="Real rate sensitivity remains supportive.",
        summary_zh="实际利率敏感度仍具支撑。",
        content_kind="institutional_view",
    )
    export.write_text(json.dumps({"alerts": [default_export, view_english]}))
    result = collect(tmp_path)
    assert result.status == "success"
    default_item, view_item = result.items
    assert default_item.raw_payload["candidate_scope"] == "event"
    assert view_item.raw_payload["candidate_scope"] == "institutional_view"

    url = f"sqlite:///{tmp_path / 'content-kind.db'}"
    run_database_migrations(url)
    engine = create_engine(url)
    root = tmp_path / "storage"
    with Session(engine) as db:
        first_load = ingest_news_collection(
            db, result.items, source_refs=result.source_refs, storage_root=root, run_id=str(uuid4()),
        )
        assert (first_load["inserted"], first_load["skipped"]) == (2, 0)
        db.commit()

        # 显式传入 content_kind="event" 与默认/legacy 相同，应直接跳过。
        export.write_text(json.dumps({"alerts": [{**default_export, "content_kind": "event"}]}))
        same_kind = collect(tmp_path)
        same_load = ingest_news_collection(
            db, same_kind.items, source_refs=same_kind.source_refs, storage_root=root, run_id=str(uuid4()),
        )
        assert (same_load["inserted"], same_load["skipped"]) == (0, 1)

        # 同一条线索从 event 重分类为 institutional_view 时，必须写入新修订版本。
        export.write_text(json.dumps({"alerts": [{**default_export, "content_kind": "institutional_view"}]}))
        reclassified = collect(tmp_path)
        reclass_load = ingest_news_collection(
            db, reclassified.items, source_refs=reclassified.source_refs, storage_root=root, run_id=str(uuid4()),
        )
        assert (reclass_load["inserted"], reclass_load["skipped"]) == (1, 0)
        db.commit()
    engine.dispose()
