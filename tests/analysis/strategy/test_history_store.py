from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.analysis.strategy.history_store import (
    HISTORY_SCHEMA_VERSION,
    HistoryWriteResult,
    StrategyHistoryConflictError,
    StrategyHistoryStore,
    evaluate_strategy_history_gate,
)


def _strategy(*, version: str = "live_strategy.rules.v2", updated_at: str = "2026-07-18T09:00:00+08:00") -> dict[str, object]:
    return {
        "asset": "XAUUSD",
        "strategy_id": "xauusd-live",
        "strategy_version": version,
        "updated_at": updated_at,
        "strategy_status": "WATCHING",
        "setups": [{"direction": "long", "entry_zone": [3350, 3355]}],
    }


def test_write_read_normalizes_utc_and_returns_refs(tmp_path: Path) -> None:
    store = StrategyHistoryStore(tmp_path)

    result = store.write(_strategy())

    assert isinstance(result, HistoryWriteResult)
    assert result.created is True
    assert result.schema_version == HISTORY_SCHEMA_VERSION
    assert result.artifact_ref == "strategy_history/XAUUSD/2026-07-18/xauusd-live/live_strategy.rules.v2.json"
    assert store.read(result.artifact_ref)["updated_at"] == "2026-07-18T01:00:00Z"


def test_same_content_is_idempotent_and_different_content_conflicts(tmp_path: Path) -> None:
    store = StrategyHistoryStore(tmp_path)
    first = store.write(_strategy())
    second = store.write(_strategy(updated_at="2026-07-18T01:00:00Z"))

    assert second.created is False
    assert second.path == first.path
    with pytest.raises(StrategyHistoryConflictError):
        store.write(_strategy(updated_at="2026-07-18T01:01:00Z"))


@pytest.mark.parametrize(
    "payload",
    [
        {"asset": "../XAUUSD", "strategy_id": "x", "strategy_version": "v1", "updated_at": "2026-07-18T00:00:00Z"},
        {"asset": "XAUUSD", "strategy_id": "../x", "strategy_version": "v1", "updated_at": "2026-07-18T00:00:00Z"},
        {"asset": "XAUUSD", "strategy_id": "x", "strategy_version": "../v1", "updated_at": "2026-07-18T00:00:00Z"},
    ],
)
def test_path_components_reject_traversal(tmp_path: Path, payload: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        StrategyHistoryStore(tmp_path).write(payload)


def test_list_latest_sorts_by_utc_timestamp_and_applies_limit(tmp_path: Path) -> None:
    store = StrategyHistoryStore(tmp_path)
    store.write(_strategy(version="v1", updated_at="2026-07-18T01:00:00Z"))
    store.write(_strategy(version="v2", updated_at="2026-07-18T04:00:00Z"))
    store.write(_strategy(version="v3", updated_at="2026-07-18T03:00:00Z"))

    latest = store.list_latest(asset="XAUUSD", strategy_id="xauusd-live", limit=2)

    assert [record["strategy_version"] for record in latest] == ["v2", "v3"]
    assert all(record["schema_version"] == HISTORY_SCHEMA_VERSION for record in latest)
    assert all(record["payload"]["asset"] == "XAUUSD" for record in latest)
    with pytest.raises(ValueError):
        store.list_latest(asset="XAUUSD", limit=101)


def test_read_rejects_malformed_json(tmp_path: Path) -> None:
    store = StrategyHistoryStore(tmp_path)
    ref = "strategy_history/XAUUSD/2026-07-18/xauusd-live/v1.json"
    path = tmp_path / ref
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid strategy history artifact"):
        store.read(ref)


def test_read_rejects_non_object_json(tmp_path: Path) -> None:
    store = StrategyHistoryStore(tmp_path)
    ref = "strategy_history/XAUUSD/2026-07-18/xauusd-live/v1.json"
    path = tmp_path / ref
    path.parent.mkdir(parents=True)
    path.write_text("[1, 2, 3]", encoding="utf-8")

    with pytest.raises(ValueError, match="must contain a JSON object"):
        store.read(ref)


def test_read_rejects_escape_and_symlink(tmp_path: Path) -> None:
    store = StrategyHistoryStore(tmp_path)
    with pytest.raises(ValueError):
        store.read("../outside.json")

    outside = tmp_path.parent / "outside-history.json"
    outside.write_text(json.dumps(_strategy()), encoding="utf-8")
    link = tmp_path / "strategy_history" / "XAUUSD" / "2026-07-18" / "xauusd-live" / "v1.json"
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError):
        store.read(link)

    broken = link.with_name("broken.json")
    broken.symlink_to(tmp_path / "missing.json")
    with pytest.raises(ValueError):
        store.read(broken)


def test_history_gate_reports_all_rejections_in_order():
    strategy = {
        "asset": "OTHER",
        "strategy_version": " ",
        "updated_at": 0,
        "strategy_status": "SUSPENDED_DATA",
        "live_market": {"status": "stale"},
        "data_quality": {"canonical_candle": {"status": "stale"}},
    }
    assert evaluate_strategy_history_gate(strategy) == [
        "schema_version_required",
        "asset_identity_required",
        "strategy_id_required",
        "strategy_version_required",
        "updated_at_required",
        "strategy_suspended_data",
        "canonical_market_unavailable",
        "canonical_data_unavailable",
    ]
    assert evaluate_strategy_history_gate(None) == ["strategy_payload_unavailable"]


@pytest.mark.parametrize(
    ("overrides", "reasons"),
    [
        ({}, []),
        ({"live_market": None}, ["canonical_market_unavailable"]),
        ({"data_quality": None}, ["data_quality_unavailable"]),
        ({"data_quality": {}}, ["data_quality_unavailable"]),
        ({"data_quality": {"canonical_candle": None}}, ["data_quality_unavailable"]),
        ({"data_quality": {"canonical_candle": []}}, ["canonical_data_unavailable"]),
    ],
)
def test_history_gate_distinguishes_missing_and_unavailable_evidence(overrides, reasons):
    strategy = {
        **_strategy(),
        "schema_version": "live_strategy.v1",
        "live_market": {"status": "available"},
        "data_quality": {"canonical_candle": {"status": "available"}},
        **overrides,
    }
    assert evaluate_strategy_history_gate(strategy) == reasons


@pytest.mark.parametrize("field", ["strategy_id", "strategy_version", "updated_at"])
@pytest.mark.parametrize("blank", [False, True], ids=["missing", "whitespace"])
def test_history_gate_requires_nonblank_identity_fields(field, blank):
    strategy = {
        **_strategy(),
        "schema_version": "live_strategy.v1",
        "live_market": {"status": "available"},
        "data_quality": {"canonical_candle": {"status": "available"}},
    }
    if blank:
        strategy[field] = " \t"
    else:
        del strategy[field]
    assert evaluate_strategy_history_gate(strategy) == [f"{field}_required"]


def test_history_writers_share_the_exported_freeze_gate():
    from apps.analysis.strategy import history_store
    from dagster_finance.ops import xauusd_shadow
    from scripts import run_live_strategy_history

    assert {"LIVE_STRATEGY_ASSET", "LIVE_STRATEGY_SCHEMA_VERSION", "evaluate_strategy_history_gate"} <= set(
        history_store.__all__
    )
    for writer in (xauusd_shadow, run_live_strategy_history):
        assert not hasattr(writer, "_history_gate")
        assert writer.evaluate_strategy_history_gate is history_store.evaluate_strategy_history_gate
