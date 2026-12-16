"""The default CME positioning input uses one qualified Gold publication."""
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import OperationalError

from database.queries.cme_readmodel import CmePublishedDocument
from scripts import run_gold_mainline_pipeline as pipeline

DAY = date(2026, 10, 22)
CUTOFF = datetime(2026, 10, 25, 12, tzinfo=UTC)


def published():
    return CmePublishedDocument(
        "available", trade_date=DAY, result_id="stored-structure", structure_result_id="stored-structure",
        generated_at=CUTOFF - timedelta(hours=1), run_id="published-run", content_hash="a" * 64,
        content={"trade_date": DAY.isoformat(), "data_source": {"status": "FINAL"},
                 "iv_skew_by_expiry": {"DEC26": {"skew_25d": .14}},
                 "intent": {"type": "call_buying"}},
    )


@pytest.fixture
def reader(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("default CME input cannot read or scan files")
    for method in ("read_text", "read_bytes", "iterdir", "glob", "rglob"):
        monkeypatch.setattr(Path, method, forbidden)
    read = Mock(return_value=published())
    monkeypatch.setattr("database.queries.cme_readmodel.read_cme_published_document", read)
    return read


def load():
    return pipeline._published_cme_options_positioning_context(
        source_date=DAY.isoformat(), decision_as_of=CUTOFF, session=object())


def test_available_consumes_exact_gold_publication_with_database_lineage(reader):
    context = load()
    assert context["option_skew"] == .14
    assert context["cme_input"]["status"] == "available"
    assert context["cme_input"]["cutoff_basis"] == "rebuild_observation_time"
    assert context["source_refs"][0]["source_ref"] == "cme_result:stored-structure"
    assert "path" not in context["source_refs"][0]
    assert reader.call_count == 1
    assert reader.call_args.kwargs == dict(
        kind="snapshot", trade_date=DAY, audience="gold_input", published_as_of=CUTOFF)


@pytest.mark.parametrize("status,reason", [
    ("missing", "publication_missing"), ("blocked", "source_changed"),
    ("blocked", "active_barrier"), ("blocked", "document_identity_mismatch"),
    ("blocked", "publication_time_unproven"), ("blocked", "schema_not_ready"),
])
def test_missing_or_blocked_keeps_reason_and_never_falls_back(reader, status, reason):
    reader.return_value = CmePublishedDocument(status, reason)
    context = load()
    assert context["cme_input"]["status"] == status
    assert context["cme_input"]["reason"] == reason
    assert "option_skew" not in context
    reader.assert_called_once()


def test_database_failure_is_blocked_without_file_or_prior_date_fallback(reader):
    reader.side_effect = OperationalError("fixture", {}, RuntimeError("unavailable"))
    context = load()
    assert context["cme_input"]["status"] == "blocked"
    assert context["cme_input"]["reason"] == "cme_options_database_unavailable"
    reader.assert_called_once()


@pytest.mark.parametrize("mutation", [
    {"generated_at": CUTOFF + timedelta(seconds=1)}, {"generated_at": CUTOFF.replace(tzinfo=None)},
    {"content": {}}, {"trade_date": DAY - timedelta(days=1)}, {"result_id": None},
])
def test_invalid_or_future_projection_cannot_supply_positioning_values(reader, mutation):
    reader.return_value = replace(published(), **mutation)
    context = load()
    assert context["cme_input"]["status"] == "blocked"
    assert context["cme_input"]["reason"] == "cme_options_document_invalid"
    assert "option_skew" not in context
    reader.assert_called_once()
