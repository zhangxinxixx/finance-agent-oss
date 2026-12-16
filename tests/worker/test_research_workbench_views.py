"""Frozen production builders -> actual sink/store, with isolated test data."""
from copy import deepcopy
from datetime import datetime
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.analysis.snapshots.builder import build_analysis_snapshot
from apps.features.research.production_shadow import apply_production_shadow_features
from apps.worker.db_persistence import db_persist_agent_outputs, db_persist_analysis_snapshot
from apps.worker.research_workbench_persistence import (
    ResearchWorkbenchProducerError, db_persist_research_workbench, project_research_workbench,
)
from database.models.task import TaskRun, TaskStatus
from database.models.analysis import AgentOutput
from database.queries.analysis import _sha256_hex
from database.queries.research_workbench_results import (
    ResearchWorkbenchResultError, get_research_workbench_result, save_research_workbench_result,
)
from tests.worker.test_research_workbench_delivery_integration import delivery_engine as delivery_engine
from tests.worker.test_research_workbench_producer import _delivery, offline as offline


def actual_delivery():
    """Use the production Snapshot/daily/workflow/display builders, no LLM."""
    run = str(uuid4())
    cutoff = "2026-11-04T06:00:00+00:00"
    ref = {"source": "twelvedata_xauusd_daily", "symbol": "XAUUSD", "instrument_type": "composite_otc_spot_proxy",
        "source_url": "https://example.test/spot", "raw_path": "isolated/spot.json",
        "retrieved_at": "2026-11-04T05:00:00+00:00", "sha256": "a" * 64,
        "notes": {"dates": ["2026-10-27", "2026-10-30", "2026-11-03"],
            "closes": [4000.1, 4004.2, 4010.3], "highs": [4010, 4020, 4030],
            "lows": [3990, 3992, 3999], "open": 4002, "high": 4030, "low": 3999}}
    refs = {symbol: {"source": "fred", "symbol": symbol, "source_url": f"https://example.test/{symbol}",
        "raw_path": f"isolated/{symbol}.json", "retrieved_at": "2026-11-04T04:00:00+00:00",
        "sha256": "b" * 64} for symbol in ("DGS10", "T10YIE", "DFII10", "DTWEXBGS")}
    def indicator(value, previous, anchor, start="2026-10-27"):
        return {"value": value, "date": "2026-11-03", "previous_value": previous,
            "previous_date": "2026-10-30", "daily_change": .1,
            "weekly_anchor_date": start, "weekly_anchor_value": anchor, "weekly_change": .2}
    snapshot = build_analysis_snapshot(asset="XAUUSD", trade_date="2026-11-04", run_id=run,
        snapshot_time=cutoff, options_snapshot=None, disabled_sources=("jin10",),
        macro_snapshot={"as_of": "2026-11-03", "source_refs": refs, "indicators": {
            "US10Y": indicator(4.5, 4.4, 4.3), "REAL_10Y": indicator(2.1, 2.0, 1.9),
            "REAL10Y": indicator(2.0, 1.9, 1.8), "BROAD_DOLLAR": indicator(120.3, 120.2, 120.1, "2026-10-28")}},
        source_refs=[ref], collected_points=[{"symbol": "XAUUSD", "value": 4010.3,
            "date": "2026-11-03", "source": ref["source"], "raw_path": ref["raw_path"]}],
        include_daily_research=True, include_gold_workflow=True)
    snapshot["gold_workflow"] = apply_production_shadow_features(snapshot, snapshot["gold_workflow"])
    _, outputs = _delivery(run)
    for output in outputs["agents"].values():
        output.snapshot_id = snapshot["snapshot_id"]
    outputs["agents"]["report_render_agent"].input_payload["research_workbench_source"][
        "selected_coordinator"]["snapshot_id"] = snapshot["snapshot_id"]
    # Input aliases are unrelated to this delivery's isolated registered parents.
    snapshot["input_snapshot_ids"] = {}
    # Match the actual immutable JSON freeze (internal level identities are tuples).
    return json.loads(json.dumps(snapshot)), outputs


def views(snapshot, outputs):
    return {view["view_id"]: view for view in project_research_workbench(snapshot, outputs)["views"]}


def register(db, snapshot, outputs, tmp_path):
    db.add(TaskRun(id=UUID(snapshot["run_id"]), name="offline-view-test", status=TaskStatus.running,
        snapshot_id=snapshot["snapshot_id"], trade_date=snapshot["trade_date"]))
    db.commit()
    db_persist_analysis_snapshot(db, snapshot, tmp_path / "never-read.json")
    db_persist_agent_outputs(db, snapshot, outputs["agents"], snapshot["run_id"])


def test_real_builders_sink_committed_readback_and_retry(delivery_engine, tmp_path):
    snapshot, outputs = actual_delivery()
    before = deepcopy(snapshot), deepcopy(outputs)
    expected = project_research_workbench(snapshot, outputs)
    assert expected == project_research_workbench(deepcopy(snapshot), deepcopy(outputs))
    with Session(delivery_engine) as db:
        register(db, snapshot, outputs, tmp_path)
        saved = db_persist_research_workbench(db, snapshot, outputs)
        db.commit()
        assert db_persist_research_workbench(db, snapshot, deepcopy(outputs)) == saved
        db.commit()
    assert (snapshot, outputs) == before
    with Session(delivery_engine) as db:
        row = get_research_workbench_result(db, saved["result_id"])
        assert row.payload == expected
        assert row.producer_version == "research_workbench_producer.v2"
        assert len(row.source_bindings) == 2 and row.snapshot_content_hash == _sha256_hex(snapshot)
    readings = {view["view_id"]: view for view in expected["views"]}
    assert set(readings) == {"current", "weekly-background", "conditional:range", "conditional:bull", "conditional:bear"}
    current = readings["current"]
    assert current["sections"]["summary"]["title"] == outputs["research_assessment"]["summary"]
    assert current["horizon_key"] is None and current["scenario_key"] is None
    weekly = readings["weekly-background"]
    assert weekly["horizon_key"] == "week" and weekly["horizon_label"] == "一周背景"
    chart = weekly["sections"]["daily_comparison"]
    assert chart["window_alignment"] == "independent_windows"
    series = {item["identity"]: item for item in chart["series"]}
    assert series["US10Y"]["points"] == [{"date": "2026-10-27", "value": 4.3}, {"date": "2026-11-03", "value": 4.5}]
    assert series["BROAD_DOLLAR"]["points"][0]["date"] == "2026-10-28"
    assert series["XAUUSD"]["points"] == [{"date": day, "value": value} for day, value in
        zip(snapshot["source_refs"][0]["notes"]["dates"], snapshot["source_refs"][0]["notes"]["closes"])]
    assert all(item["connect_points"] is False for item in chart["series"])
    for record in chart["comparisons"]:
        index = int(record["storage_ref"]["path"].split("[")[1][:-1])
        source = snapshot["daily_research"]["passport"][index]
        assert record["observation"] == source
        assert record["storage_ref"]["content_hash"] == _sha256_hex(source)
    assert series["REAL_10Y"]["identity"] == "REAL_10Y"  # Estimated is never renamed DFII10.
    assert "DXY" not in series and "GLD_HOLDINGS" not in series
    assert expected["execution_allowed"] is False


def test_conditional_body_is_literal_and_cannot_inherit_research_direction():
    from tests.api.test_research_evidence_contract import _collection
    snapshot, outputs = actual_delivery()
    evidence = _collection()
    evidence["binding"].update(snapshot_id=snapshot["snapshot_id"], run_id=snapshot["run_id"])
    outputs["selected_coordinator"].input_payload = {"research_workbench": {
        "research_evidence": evidence, "factor_conclusion_ids": {"real": evidence["conclusions"][0]["conclusion_id"]}}}
    readings = views(snapshot, outputs)
    assert readings["current"]["factor_conclusion_ids"]
    for source in snapshot["gold_workflow"]["scenario_engine"]["scenarios"]:
        view = readings[f"conditional:{source['id']}"]
        assert "条件路径" in view["label"] and "尚未确认" in view["scenario_label"]
        assert view["horizon_key"] is None and view["horizon_label"] is None
        assert view["research_evidence"] is None and view["research_identity"] is None
        assert view["factor_conclusion_ids"] == {} and view["focus_factor_ids"] == []
        assert not view["sections"]["causal_chain"] and view["sections"]["cross_asset_response"] is None
        body = view["sections"]["reassessment_paths"][0]
        for key in ("trigger", "macro_confirmation", "price_path", "invalidation", "status"):
            assert body[key] == source[key]
        assert "weight_pct" not in body and "probability" not in body
        assert body["storage_ref"]["content_hash"] == _sha256_hex(source)
        assert view["sections"]["reassessment_paths"][1]["condition"] == source["trigger"]
    weekly = readings["weekly-background"]
    assert weekly["research_evidence"] is None and weekly["factor_conclusion_ids"] == {}


def test_missing_sources_keep_only_current_and_explicit_conditional_required():
    snapshot, outputs = _delivery()
    assert list(views(snapshot, outputs)) == ["current"]
    snapshot["gold_workflow"]["scenario_engine"] = {"scenarios": [
        {"id": "fake", "name": "已发生", "trigger": "未来", "status": "confirmed"},
        {"id": "empty", "status": "conditional"}]}
    assert list(views(snapshot, outputs)) == ["current"]
    actual, outputs = actual_delivery()
    actual["daily_research"]["passport"] = []
    actual["gold_workflow"] = {}
    actual["technical"] = {"status": "unavailable"}
    assert list(views(actual, outputs)) == ["current"]


def test_explicit_assessment_path_uses_selected_renderer_binding_and_declared_horizon(delivery_engine, tmp_path):
    snapshot, outputs = _delivery(str(uuid4()))
    source = {"id": "assessment-path", "status": "conditional", "path": "若同窗确认才重新检查",
        "limitations": ["披露尚未到达"], "horizon_key": "week", "horizon_label": "源声明的一周窗口"}
    outputs["research_assessment"]["scenarios"] = [source]
    view = views(snapshot, outputs)["conditional:assessment-path"]
    assert view["horizon_key"] == "week" and view["horizon_label"] == "源声明的一周窗口"
    body = view["sections"]["reassessment_paths"][0]
    assert body["path"] == source["path"] and body["limitations"] == source["limitations"]
    assert body["storage_ref"]["renderer"]["snapshot_id"] == snapshot["snapshot_id"]
    assert body["storage_ref"]["renderer"]["module"] == "report_render"
    assert body["storage_ref"]["path"] == "input_payload.research_workbench_source.research_assessment.scenarios[0]"
    assert body["storage_ref"]["content_hash"] == _sha256_hex(source)
    with Session(delivery_engine) as db:
        register(db, snapshot, outputs, tmp_path)
        saved = db_persist_research_workbench(db, snapshot, outputs)
        db.commit()
    with Session(delivery_engine) as db:
        renderer = db.scalar(select(AgentOutput).where(
            AgentOutput.snapshot_id == snapshot["snapshot_id"], AgentOutput.module == "report_render"))
        stored_source = renderer.payload["input_payload"]["research_workbench_source"]["research_assessment"]["scenarios"][0]
        assert stored_source == source
        saved_view = next(v for v in get_research_workbench_result(db, saved["result_id"]).payload["views"]
            if v["view_id"] == "conditional:assessment-path")
        assert saved_view["sections"]["reassessment_paths"][0] == body


@pytest.mark.parametrize("mutation,reason", [
    ("missing_anchor", "missing_or_invalid_numeric_endpoint_or_change"),
    ("future_value", "unordered_or_future_endpoints"),
    ("future_available", "available_at_invalid_or_future"),
    ("future_ref", "source_missing_invalid_or_future"),
    ("future_same_day", "observation_time_invalid_or_future"),
    ("future_anchor_source", "available_at_invalid_or_future"),
    ("wrong_identity", "endpoint_source_or_contract_changed"),
])
def test_gaps_preserve_original_evidence_without_plotting_bad_pair(mutation, reason):
    snapshot, outputs = actual_delivery()
    row = next(row for row in snapshot["daily_research"]["passport"] if row["symbol"] == "US10Y")
    if mutation == "missing_anchor":
        row["weekly_anchor_value"] = None
    elif mutation == "future_value":
        row["observation_date"] = "2026-11-05"
    elif mutation == "future_available":
        row["source_refs"][0]["available_at"] = "2026-11-04T06:00:01+00:00"
    elif mutation == "future_ref":
        row["source_refs"][0]["retrieved_at"] = "2026-11-05T00:00:00+00:00"
    elif mutation == "future_same_day":
        row["observation_date"] = "2026-11-04T06:00:01+00:00"
    elif mutation == "future_anchor_source":
        row["current_source"] = {"source": "fred", "symbol": "DGS10"}
        row["weekly_anchor_source"] = {"source": "fred", "symbol": "DGS10",
            "available_at": "2026-11-04T06:00:01+00:00"}
    else:
        row["current_source"] = {"source": "fred", "symbol": "DGS10"}
        row["weekly_anchor_source"] = {"source": "fred", "symbol": "DFII10"}
    chart = views(snapshot, outputs)["weekly-background"]["sections"]["daily_comparison"]
    record = next(item for item in chart["comparisons"] if item["symbol"] == "US10Y")
    assert record["observation"] == row and reason in record["comparison"]["constraints"]
    assert not record["comparison"]["comparison_allowed"]
    assert "US10Y" not in {item["identity"] for item in chart["series"]}


@pytest.mark.parametrize("mutation", ["unselected", "futures", "future_retrieval", "mismatched_arrays"])
def test_spot_chart_requires_exact_selected_safe_source(mutation):
    snapshot, outputs = actual_delivery()
    ref = snapshot["source_refs"][0]
    if mutation == "unselected":
        ref["raw_path"] = "isolated/unselected.json"
    elif mutation == "futures":
        ref["instrument_type"] = "future"
    elif mutation == "future_retrieval":
        ref["retrieved_at"] = "2026-11-04T06:00:01+00:00"
    else:
        ref["notes"]["closes"].pop(0)
    chart = views(snapshot, outputs)["current"]["sections"]["daily_comparison"]
    assert "XAUUSD" not in {item["identity"] for item in chart["series"]}
    if mutation in {"future_retrieval", "mismatched_arrays"}:
        assert chart["gaps"]


def test_future_spot_endpoint_is_preserved_as_rejected_point_never_plotted():
    snapshot, outputs = actual_delivery()
    snapshot["source_refs"][0]["notes"]["dates"][-1] = "2026-11-04T06:00:01+00:00"
    snapshot["technical"]["data"]["as_of"] = "2026-11-04T06:00:01+00:00"
    chart = views(snapshot, outputs)["current"]["sections"]["daily_comparison"]
    spot = next(item for item in chart["series"] if item["identity"] == "XAUUSD")
    assert len(spot["points"]) == 2 and spot["connect_points"] is False
    assert chart["gaps"][0]["rejected_points"] == [{"ordinal": 2, "date": "2026-11-04T06:00:01+00:00",
        "value": 4010.3, "reason": "future_or_invalid_point"}]


def test_sink_rejects_snapshot_substitution_and_old_producer_rewrite(delivery_engine, tmp_path):
    snapshot, outputs = actual_delivery()
    with Session(delivery_engine) as db:
        register(db, snapshot, outputs, tmp_path)
        changed = deepcopy(snapshot)
        changed["daily_research"]["passport"][0]["value"] = 999
        with pytest.raises(ResearchWorkbenchProducerError, match="snapshot_content_mismatch"):
            db_persist_research_workbench(db, changed, outputs)
        old_payload = project_research_workbench(snapshot, outputs)
        old_payload["views"] = old_payload["views"][:1]
        chart = old_payload["views"][0]["sections"]["daily_comparison"]
        old_payload["views"][0]["sections"]["daily_comparison"] = chart["saved_comparison"]
        bindings = [{"role": "report_renderer" if source.module == "report_render" else "selected_coordinator",
            **{key: getattr(source, key) for key in ("agent_name", "module", "version", "payload_sha256")},
            "agent_output_id": source.id} for source in db.scalars(select(AgentOutput))]
        row = save_research_workbench_result(db, snapshot_id=snapshot["snapshot_id"], run_id=snapshot["run_id"],
            payload=old_payload, producer_version="research_workbench_producer.v1",
            produced_at=datetime.fromisoformat(outputs["produced_at"]), source_bindings=bindings)
        db.commit()
        with pytest.raises(ResearchWorkbenchResultError, match="result_conflict"):
            db_persist_research_workbench(db, snapshot, outputs)
        stored = get_research_workbench_result(db, row.result_id)
        assert stored.content_hash == row.content_hash and stored.payload == old_payload
