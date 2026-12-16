from datetime import datetime, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from apps.api.services import ds_status_init, source_service
from database.models.analysis import DataSourceStatus


def test_startup_registers_missing_sources_without_overwriting_receipts(monkeypatch):
    engine = create_engine("sqlite://")
    DataSourceStatus.__table__.create(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(ds_status_init, "SessionLocal", sessions)
    monkeypatch.setattr(ds_status_init, "_find_latest_artifact", lambda *args: None)
    monkeypatch.setattr(source_service, "_KNOWN_SOURCE_DEFS", [
        source_service._KNOWN_SOURCE_INDEX[key] for key in ("cme_daily_bulletin", "fed_rss")
    ])
    with sessions.begin() as db:
        db.add(DataSourceStatus(
            source_key="cme_daily_bulletin", source_name="CME", status="degraded",
            configured=True, raw_ingested=True, parsed=True, row_count=4407,
            latest_raw_time=datetime(2026, 12, 15, 8, 49, tzinfo=timezone.utc),
            error_message="missing final", last_run_id="collection-run",
            source_metadata={"edition": "PRELIMINARY"},
        ))

    first = ds_status_init.init_data_source_status()
    second = ds_status_init.init_data_source_status()
    with sessions() as db:
        cme, fed = db.scalars(select(DataSourceStatus).order_by(DataSourceStatus.source_key))
        assert (cme.status, cme.error_message) == ("degraded", "missing final")
        assert cme.latest_raw_time is not None and cme.last_run_id == "collection-run"
        assert cme.row_count == 4407 and cme.source_metadata == {"edition": "PRELIMINARY"}
        assert fed.source_key == "fed_rss" and fed.configured
        assert (first, second) == (1, 0)
