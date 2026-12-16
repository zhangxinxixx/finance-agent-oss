import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
import fitz
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from apps.collectors.cme.downloader import DEFAULT_SECTION_FILE, archive_cme_pdf, build_daily_bulletin_url
from apps.parsers.cme.pdf_parser import CmePdfDetailRow, CmePdfParseResult
from apps.scheduler import cme_refresh as collector
from apps.worker.pipelines.cme_archive import collected_bulletin
from database.models.analysis import DataSourceStatus, ensure_analysis_tables
from database.models.cme import CmeOptionRow
from database.models.raw_source import RawSourceLoad
from database.models.warehouse_sources import CmeOptionFact
from tests.helpers.warehouse import create_collection_schema

NOW = datetime(2026, 10, 25, 6, 15, tzinfo=UTC)


@pytest.mark.parametrize(("clock", "due"), [
    ("2026-10-23T10:15:00-05:00", True),
    ("2026-10-23T11:15:00-05:00", True),
    ("2026-10-24T00:15:00-05:00", False),
    ("2026-10-25T10:15:00-05:00", False),
    ("2026-10-26T13:15:00+08:00", True),
    ("2026-11-02T13:15:00+08:00", False),
    ("2026-11-02T14:15:00+08:00", True),  # Chicago daylight saving ended
    ("2026-10-26T10:14:00-05:00", False),
    ("2026-10-26T12:15:00-05:00", False),
])
def test_publication_windows_weekends_and_dst(clock, due):
    assert collector.cme_collection_is_due(datetime.fromisoformat(clock)) is due


def test_naive_clock_rejected():
    with pytest.raises(ValueError, match="timezone"):
        collector.cme_collection_is_due(datetime(2026, 10, 26, 10, 15))


@pytest.mark.parametrize(("clock", "window"), [
    ("2026-12-10T06:14:59+00:00", "2026-12-09T16:15:00+00:00"),
    ("2026-12-10T07:15:00+00:00", "2026-12-10T06:15:00+00:00"),
    ("2026-12-10T16:15:00+00:00", "2026-12-10T16:15:00+00:00"),
    ("2026-11-02T06:14:59+00:00", "2026-10-30T15:15:00+00:00"),
    ("2026-11-02T06:15:00+00:00", "2026-11-02T06:15:00+00:00"),
])
def test_collection_receipt_window(clock, window):
    assert collector.last_cme_collection_window(datetime.fromisoformat(clock)) == datetime.fromisoformat(window)


def test_weekend_gate_precedes_download_and_database(monkeypatch, tmp_path):
    def unexpected(*args, **kwargs):
        raise AssertionError("weekend must not access network or database")
    monkeypatch.setattr(collector, "download_cme_pdf", unexpected)
    monkeypatch.setattr(collector, "SessionLocal", unexpected)
    result = collector.refresh_cme_bulletin(storage_root=tmp_path, now=datetime(2026, 10, 25, 6, 15, tzinfo=UTC))
    assert result == {"status": "outside_publication_window", "request_count": 0, "research_triggered": False}


@pytest.fixture
def source(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cme.sqlite'}")
    create_collection_schema(engine)
    factory = sessionmaker(bind=engine)
    with factory() as session:
        ensure_analysis_tables(session)
    root = tmp_path / "storage"
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), "Fri, Oct 23, 2026")
        raw = archive_cme_pdf(doc.tobytes(), report_date="latest", section_file=DEFAULT_SECTION_FILE,
                              source_url=build_daily_bulletin_url(), storage_root=root)
    raw = replace(raw, retrieved_at="2026-10-25T06:00:00+00:00")
    row = CmePdfDetailRow("2026-10-23", "OG", "DEC26", 4000, "CALL", 100.0, 0.5, 100, 10, 20, 1, 1, 10, 8, 0, 1.0)
    parsed = CmePdfParseResult("2026-10-23", "205", "PRELIMINARY", "OG", [row], [], {}, [])
    monkeypatch.setattr(collector, "SessionLocal", factory)
    monkeypatch.setattr(collector, "download_cme_pdf", lambda **kwargs: raw)
    monkeypatch.setattr(collector, "parse_pg64_pdf", lambda *args, **kwargs: parsed)
    yield factory, root, raw, parsed
    engine.dispose()


def test_catch_up_loads_both_layers_and_is_idempotent(source):
    factory, root, raw, parsed = source
    first = collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW)
    repeated = collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW)
    assert first["version_type"] == "PRELIMINARY"
    assert first["warehouse"]["status"] == "loaded"
    assert first["warehouse"]["raw_ready"] == 1
    assert first["inserted_rows"] == 1
    assert repeated["inserted_rows"] == 0
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(CmeOptionRow)) == 1
        assert session.scalar(select(func.count()).select_from(CmeOptionFact)) == 1
        status = session.scalar(select(DataSourceStatus).where(DataSourceStatus.source_key == "cme_daily_bulletin"))
        assert status.source_metadata["latest_collection"]["trade_date"] == "2026-10-23"
        assert status.analysis_ready is False
    assert not (root / "features").exists()
    assert not (root / "outputs").exists()


@pytest.fixture
def acquired(source):
    factory, root, raw, _ = source
    receipt = collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW)
    completed_at = NOW + timedelta(seconds=30)
    with factory() as session:
        load = session.scalars(select(RawSourceLoad)).one()
        load.completed_at = completed_at
        session.commit()
        yield session, root, raw, receipt, completed_at


def test_reuse_only_after_original_load_and_before_next_publication(acquired):
    db, root, raw, _, completed = acquired
    assert collected_bulletin(db, root, DEFAULT_SECTION_FILE, completed) == raw
    assert collected_bulletin(db, root, DEFAULT_SECTION_FILE, completed - timedelta(microseconds=1)) is None
    assert collected_bulletin(db, root, DEFAULT_SECTION_FILE, NOW - timedelta(seconds=1)) is None
    assert collected_bulletin(db, root, DEFAULT_SECTION_FILE, datetime(2026, 10, 26, 5, 15, tzinfo=UTC)) is None
    assert collected_bulletin(db, root, "Section01_Test.pdf", completed) is None


def test_cme_archive_requires_exact_load_and_rejects_changed_bytes(acquired):
    db, root, raw, receipt, completed = acquired
    status = db.scalars(select(DataSourceStatus)).one()
    status.source_metadata = {"provider_role": "official"}
    db.commit()
    assert collected_bulletin(db, root, DEFAULT_SECTION_FILE, completed) == raw
    record = root / "monitoring" / "cme_collection" / f"{receipt['run_id']}.json"
    record.write_text(json.dumps({**receipt, "warehouse": {**receipt["warehouse"], "load_batch_ids": []}}))
    assert collected_bulletin(db, root, DEFAULT_SECTION_FILE, completed) is None
    record.write_text(json.dumps({**receipt, "raw_path": "raw/not-the-receipted-file.pdf"}))
    with pytest.raises(ValueError, match="PATH_MISMATCH"):
        collected_bulletin(db, root, DEFAULT_SECTION_FILE, completed)
    record.write_text(json.dumps(receipt))
    path = root / raw.raw_path
    path.write_bytes(path.read_bytes().replace(b"%PDF", b"TYPO", 1))
    with pytest.raises(ValueError, match="CONTENT_MISMATCH"):
        collected_bulletin(db, root, DEFAULT_SECTION_FILE, completed)
    path.unlink()
    assert collected_bulletin(db, root, DEFAULT_SECTION_FILE, completed) is None


def test_final_is_additive_and_retains_preliminary(source, monkeypatch):
    factory, root, raw, parsed = source
    collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW)
    pdf = root / "raw/cme/final.pdf"
    pdf.write_bytes(b"%PDF-fixture-final")
    final_raw = replace(raw, raw_path="raw/cme/final.pdf", sha256=sha256(pdf.read_bytes()).hexdigest())
    monkeypatch.setattr(collector, "download_cme_pdf", lambda **kwargs: final_raw)
    monkeypatch.setattr(collector, "parse_pg64_pdf", lambda *args, **kwargs: replace(parsed, status="FINAL"))
    collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW)
    with factory() as session:
        assert set(session.scalars(select(CmeOptionRow.version_type))) == {"PRELIMINARY", "FINAL"}
        assert set(session.scalars(select(CmeOptionFact.version_type))) == {"PRELIMINARY", "FINAL"}


@pytest.mark.parametrize("warehouse", [
    {"status": "unavailable"},
    {"status": "loaded", "raw_ready": 0},
    {"status": "loaded", "raw_ready": 1, "raw_blocked": [{"reason": "incomplete"}]},
])
def test_failed_warehouse_load_rolls_back_raw_rows(source, monkeypatch, warehouse):
    factory, root, raw, parsed = source
    monkeypatch.setattr(collector, "ingest_collection_records", lambda *args, **kwargs: warehouse)
    with pytest.raises(RuntimeError, match="NOT_LOADED"):
        collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW)
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(CmeOptionRow)) == 0


def test_rejects_unknown_version_before_ingestion(source, monkeypatch):
    factory, root, raw, parsed = source
    monkeypatch.setattr(collector, "parse_pg64_pdf", lambda *args, **kwargs: replace(parsed, status="UNKNOWN"))
    with pytest.raises(ValueError, match="IDENTITY_INVALID"):
        collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW)


def test_friday_only_collection_rejects_another_day_before_ingest(source):
    factory, root, _, _ = source
    with collector.cme_collection_lock(root) as first, collector.cme_collection_lock(root) as second:
        assert first and not second
    expected = NOW.date() - timedelta(days=9)
    result = collector.refresh_cme_bulletin(storage_root=root, catch_up=True, now=NOW, expected_trade_date=expected)
    assert result == {"status": "awaiting_bulletin", "trade_date": "2026-10-23", "research_triggered": False}
    with factory() as session:
        assert session.scalar(select(RawSourceLoad)) is None
    assert not (root / "parsed").exists()
