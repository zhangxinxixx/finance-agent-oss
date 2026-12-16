"""PIT macro input identity checks against real typed warehouse DTOs."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from apps.features.macro.warehouse_input import load_macro_feature_points
from database.models.warehouse import (
    DateDimension,
    LoadBatch,
    MacroFact,
    MetricDimension,
    SourceDimension,
    WarehouseBase,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    WarehouseBase.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _source(session: Session, key: str) -> SourceDimension:
    row = session.scalar(select(SourceDimension).where(SourceDimension.source_key == key))
    if row is None:
        row = SourceDimension(source_key=key, source_type="fixture", name=key, url=f"https://example.test/{key}")
        session.add(row)
        session.flush()
    return row


def _metric(session: Session, source: SourceDimension, symbol: str) -> MetricDimension:
    row = session.scalar(select(MetricDimension).where(
        MetricDimension.source_id == source.id,
        MetricDimension.symbol == symbol,
        MetricDimension.unit == "index",
        MetricDimension.frequency == "daily",
    ))
    if row is None:
        row = MetricDimension(source_id=source.id, symbol=symbol, unit="index", frequency="daily")
        session.add(row)
        session.flush()
    return row


def _date(session: Session, value: date) -> DateDimension:
    key = int(value.strftime("%Y%m%d"))
    row = session.get(DateDimension, key)
    if row is None:
        row = DateDimension(
            date_key=key, date=value, year=value.year, month=value.month,
            day=value.day, weekday=value.weekday(),
        )
        session.add(row)
        session.flush()
    return row


def _batch(session: Session, cursor: str) -> LoadBatch:
    row = LoadBatch(
        dataset="macro", source_cursor=cursor, transform_version="fixture.v1",
        status="loaded", audit_task_run_id="fixture", audit_task_step_id=cursor,
        as_of=datetime(2026, 10, 31, 12, tzinfo=UTC),
    )
    session.add(row)
    session.flush()
    return row


def _fact(
    session: Session,
    *,
    fact_id: int,
    source: str,
    symbol: str,
    source_record_id: str,
    value: float,
    retrieved_at: datetime,
    day: date = date(2026, 10, 30),
    version: str,
) -> MacroFact:
    source_row = _source(session, source)
    metric = _metric(session, source_row, symbol)
    row = MacroFact(
        id=fact_id,
        batch_id=_batch(session, f"batch-{fact_id}").id,
        version_sha256=version * 64,
        source_record_id=source_record_id,
        metric_id=metric.id,
        date_key=_date(session, day).date_key,
        value=value,
        unit="index",
        retrieved_at=retrieved_at,
        source_url=f"https://example.test/{source}/{symbol}",
        raw_path=f"raw/{source_record_id}.json",
        quality_status="accepted",
    )
    session.add(row)
    session.flush()
    return row


def test_unique_source_ids_preserve_exact_fact_and_version(db):
    cutoff = datetime(2026, 10, 31, tzinfo=UTC)
    fred = _fact(
        db, fact_id=1, source="fred", symbol="DGS10", source_record_id="fred-1",
        value=4.2, retrieved_at=cutoff - timedelta(hours=2), version="a",
    )
    treasury = _fact(
        db, fact_id=2, source="treasury", symbol="DGS10", source_record_id="treasury-1",
        value=4.3, retrieved_at=cutoff - timedelta(hours=1), version="b",
    )
    points = load_macro_feature_points(db, record_ids=[fred.source_record_id, treasury.source_record_id], as_of=cutoff)
    assert {(row["warehouse_fact_id"], row["version_sha256"], row["source"]) for row in points} == {
        (fred.id, fred.version_sha256, "fred"),
        (treasury.id, treasury.version_sha256, "treasury"),
    }


def test_same_requested_id_across_sources_is_ambiguous(db):
    cutoff = datetime(2026, 10, 31, tzinfo=UTC)
    _fact(
        db, fact_id=1, source="fred", symbol="DGS10", source_record_id="duplicate",
        value=4.2, retrieved_at=cutoff - timedelta(hours=2), version="a",
    )
    _fact(
        db, fact_id=2, source="treasury", symbol="DGS10", source_record_id="duplicate",
        value=4.3, retrieved_at=cutoff - timedelta(hours=1), version="b",
    )
    with pytest.raises(RuntimeError, match="DWD_MACRO_INPUTS_AMBIGUOUS"):
        load_macro_feature_points(db, record_ids=["duplicate"], as_of=cutoff)


def test_same_grain_revisions_keep_pit_latest_behavior(db):
    cutoff = datetime(2026, 10, 31, tzinfo=UTC)
    old = _fact(
        db, fact_id=1, source="fred", symbol="DGS10", source_record_id="revision",
        value=4.2, retrieved_at=cutoff - timedelta(hours=2), version="a",
    )
    latest = _fact(
        db, fact_id=2, source="fred", symbol="DGS10", source_record_id="revision",
        value=4.3, retrieved_at=cutoff - timedelta(hours=1), version="b",
    )
    points = load_macro_feature_points(db, record_ids=["revision"], as_of=cutoff)
    assert len(points) == 1
    assert points[0]["warehouse_fact_id"] == latest.id
    assert points[0]["version_sha256"] == latest.version_sha256
    assert points[0]["value"] == 4.3
    assert old.id != latest.id
