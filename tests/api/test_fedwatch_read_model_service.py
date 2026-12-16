"""API & service read-model tests for FedWatch official_policy and compact history projection."""

from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from apps.api.services.fedwatch_read_model_service import (
    get_fedwatch_factor_history,
    get_latest_fedwatch_factor_view,
)
from apps.features.macro.fedwatch import build_fedwatch_factors
from database.models.fedwatch import ensure_fedwatch_tables
from database.models.fedwatch_results import ensure_fedwatch_result_tables
from database.queries.fedwatch_results import save_fedwatch_result
from tests.features.test_fedwatch import NOW, TARGET, snapshot


def _seed_db() -> Session:
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    ensure_fedwatch_tables(engine)
    ensure_fedwatch_result_tables(engine)
    session = Session(engine)
    source = snapshot()
    factor = build_fedwatch_factors(source, as_of=NOW, target_reference=TARGET)
    save_fedwatch_result(
        session,
        factor,
        snapshot=source,
        input_bindings=[
            {
                "input_kind": "dwd_context",
                "dwd_table": "dwh_fedwatch_context",
                "dwd_record_id": "synthetic-context-1",
                "source_snapshot_id": source["snapshot_id"],
                "version_sha256": "b" * 64,
                "content_hash": source["content_hash"],
                "source_as_of": source["as_of"],
                "collected_at": source["collected_at"],
                "source_ref": {"source": "synthetic_fixture", "is_source_evidence": False},
            }
        ],
    )
    session.commit()
    return session


def test_latest_view_exposes_official_policy_and_blocks_repricing_when_stale() -> None:
    db = _seed_db()
    try:
        stale_view = get_latest_fedwatch_factor_view(
            db,
            as_of="2099-01-01T00:00:00+00:00",
            allowed_staleness_seconds=3600,
        )
        assert stale_view["source_health"]["status"] == "stale"
        assert stale_view["repricing"]["status"] == "unavailable"
        assert stale_view["official_policy"]["lower"] == TARGET["lower"]
        assert stale_view["official_policy"]["upper"] == TARGET["upper"]
    finally:
        db.close()


def test_history_compact_view_projects_lightweight_summary_and_keeps_full_default() -> None:
    db = _seed_db()
    try:
        full_hist = get_fedwatch_factor_history(
            db,
            meeting_date=None,
            limit=10,
            as_of="2099-01-01T00:00:00+00:00",
        )
        assert full_hist["count"] == 1
        assert full_hist["items"][0]["meetings"]
        assert full_hist["items"][0]["next_meeting"]["bins"]
        assert full_hist["items"][0]["official_policy"]["midpoint"] == (TARGET["lower"] + TARGET["upper"]) / 2

        compact_hist = get_fedwatch_factor_history(
            db,
            meeting_date=full_hist["items"][0]["next_meeting"]["meeting_date"],
            limit=10,
            as_of="2099-01-01T00:00:00+00:00",
            view="compact",
        )
        assert compact_hist["count"] == 1
        item = compact_hist["items"][0]
        assert "meetings" not in item
        assert "bins" not in item["next_meeting"]
        assert "comparisons" not in item["next_meeting"]
        assert item["meeting_count"] == len(full_hist["items"][0]["meetings"])
        assert item["official_policy"]["lower"] == TARGET["lower"]
        assert item["target_meeting"]["meeting_date"] == item["next_meeting"]["meeting_date"]
        assert item["source_as_of"] is not None
    finally:
        db.close()
