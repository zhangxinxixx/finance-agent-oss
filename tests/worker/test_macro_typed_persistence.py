"""Worker bridge tests for typed macro results and publication events.

All source values are synthetic DWD fixtures. The test exercises the real
``run_macro_step -> typed result -> serving documents -> market publication``
path without collectors, network access, or model calls.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from unittest.mock import patch

from apps.worker.pipelines.macro import MacroPipelineState, run_macro_step
from apps.api.services import macro_service
from database.models.macro_results import MacroOutputNode, MacroResult, MacroResultInput
from database.models.macro_serving import MacroPublication, MacroServingDocument
from database.models.task import TaskRun, TaskStatus, ensure_task_tables
from database.queries.macro_serving import read_macro_document
from tests.database.test_macro_results import _fixture, _seed_fact
from tests.helpers.warehouse import create_collection_schema


def test_macro_collection_keeps_the_task_date_across_utc_midnight(tmp_path, monkeypatch):
    from apps.worker.pipelines import macro

    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    run_id = uuid4()
    started = datetime(2026, 11, 7, 16, 30, tzinfo=UTC)
    with Session(engine, expire_on_commit=False) as session:
        session.add(TaskRun(id=run_id, name="premarket", task_type="premarket",
                            status=TaskStatus.running, started_at=started, trade_date="2026-11-08"))
        session.commit()
        collected_days = []
        def collect(state, **kwargs):
            collected_days.append(state.as_of)
            return {"status": "success"}
        monkeypatch.setattr(macro, "_step_collect", collect)
        state = MacroPipelineState()
        run_macro_step("macro_collect", state, storage_root=tmp_path, run_id=str(run_id), db_session=session)
        publication = session.query(MacroPublication).one()
        assert collected_days == ["2026-11-08"]
        assert publication.trade_date == date(2026, 11, 8)
        assert publication.requested_at == started


@pytest.mark.parametrize("research_enabled", [False, True])
def test_macro_feature_persists_typed_result_documents_and_task_publication(
    tmp_path: Path, research_enabled: bool,
) -> None:
    from dagster_finance.ops.macro import MacroConfig, macro_feature_op

    engine = create_engine(f"sqlite:///{tmp_path / 'macro-persistence.db'}")
    create_collection_schema(engine)
    ensure_task_tables(engine)
    run_id = uuid4()
    started = datetime(2026, 10, 31, 12, tzinfo=UTC)

    with Session(engine, expire_on_commit=False) as session:
        session.add(TaskRun(
            id=run_id,
            name="premarket",
            task_type="premarket",
            status=TaskStatus.success,
            started_at=started,
            trade_date="2026-10-31",
        ))
        session.flush()
        _indicators, _inflation, _growth, _conclusion, _inputs, facts = _fixture(session)
        facts = {key: fact for key, fact in facts.items() if key[0] != "GDP_NOW"}

        growth_source_refs: list[dict[str, object]] = []
        growth_health: dict[str, dict[str, object]] = {}
        if research_enabled:
            previous_gdp = _seed_fact(
                session, source="atlanta_fed_gdpnow", metric="GDP_NOW",
                day=date(2026, 9, 30), value=2.0, reference_period="2026Q3",
            )
            current_gdp = _seed_fact(
                session, source="atlanta_fed_gdpnow", metric="GDP_NOW",
                day=date(2026, 10, 31), value=3.4, reference_period="2026Q4",
            )
            previous_gdp.source_record_id = "atlanta_fed_gdpnow:GDP_NOW:2026-09-30"
            current_gdp.source_record_id = "atlanta_fed_gdpnow:GDP_NOW:2026-10-31"
            current_gdp.previous_value = 2.0
            current_gdp.previous_reference_period = "2026Q3"
            facts[("GDP_NOW", date(2026, 9, 30))] = previous_gdp
            facts[("GDP_NOW", date(2026, 10, 31))] = current_gdp
            growth_source_refs.append({
                "symbol": "GDP_NOW", "source": "atlanta_fed_gdpnow", "source_key": "gdp_now",
                "source_url": "https://example.test/atlanta-gdpnow", "raw_path": "fixture/atlanta-gdpnow.json",
                "retrieved_at": started.isoformat(), "reference_period": "2026Q4",
                "previous_reference_period": "2026Q3", "previous_value": 2.0,
                "release_date": "2026-10-31", "collector_status": "success", "staleness": "current",
                "expected_freshness": "event_driven", "actual_latest_date": "2026-10-31",
                "official_latest_date": "2026-10-31",
            })
            growth_health["gdp_now"] = {
                "source_key": "gdp_now", "symbols": ["GDP_NOW"], "source": "atlanta_fed_gdpnow",
                "source_url": "https://example.test/atlanta-gdpnow", "raw_path": "fixture/atlanta-gdpnow.json",
                "retrieved_at": started.isoformat(), "reference_period": "2026Q4",
                "previous_reference_period": "2026Q3", "previous_value": 2.0,
                "release_date": "2026-10-31", "release_time": None, "release_time_precision": None,
                "actual_latest_date": "2026-10-31", "official_latest_date": "2026-10-31",
                "collector_status": "success", "staleness": "current", "expected_freshness": "event_driven",
            }

        state = MacroPipelineState(
            as_of="2026-10-31",
            run_time=started,
            research_enabled=research_enabled,
            all_source_refs=growth_source_refs + [
                {"symbol": "DGS10", "source": "fred"},
                {"symbol": "T10YIE", "source": "fred"},
                {"symbol": "DXY", "source": "fred"},
                {"symbol": "BLS_EMPLOYMENT_RELEASE", "source": "bls", "raw_path": "fixture/bls-release.json",
                 "release_context": {"headline": {"new_jobs_thousands": 95.0}}},
            ],
            growth_health=growth_health,
            warehouse_record_ids=[fact.source_record_id for fact in facts.values()],
            warehouse_status="loaded",
        )
        if research_enabled:
            # Real collector health can omit prior-period comparison fields;
            # the published metric and its health must use the same DWD pair.
            state.growth_health["gdp_now"].pop("previous_reference_period")
            state.growth_health["gdp_now"].pop("previous_value")
        context = SimpleNamespace(run_id=str(run_id), resources=SimpleNamespace(db_session=session), log=Mock())
        assert macro_feature_op.compute_fn.decorated_fn(context, state, MacroConfig(storage_root=str(tmp_path))) is state
        summary = state.step_summaries["macro_feature"]
        assert summary["status"] == "success"
        assert state.typed_result_id is not None
        assert state.typed_feature_snapshot_id is not None
        assert state.snapshot_dict is not None
        assert state.snapshot_dict["macro_result_id"] == state.typed_result_id
        with Session(engine) as reader:
            assert reader.get(MacroResult, state.typed_result_id) is not None
            assert read_macro_document(reader, result_id=state.typed_result_id, document_kind="snapshot") is not None

        result = session.get(MacroResult, state.typed_result_id)
        assert result is not None
        assert result.trade_date.isoformat() == "2026-10-31"
        assert result.input_identity_status == "proven"
        assert session.scalar(select(MacroServingDocument).where(MacroServingDocument.result_id == result.result_id)) is not None
        liquidity_document = session.scalar(select(MacroServingDocument).where(
            MacroServingDocument.result_id == result.result_id,
            MacroServingDocument.document_kind == "liquidity_view",
            MacroServingDocument.template_version == "liquidity_view.v1",
        ))
        assert liquidity_document is not None
        publication = session.scalar(select(MacroPublication).where(MacroPublication.result_id == result.result_id))
        assert publication is not None
        assert publication.run_id == str(run_id)
        assert publication.requested_at == started
        assert publication.status == "ready"
        served = read_macro_document(session, result_id=result.result_id, document_kind="snapshot").body
        assert served["source_refs"]["BLS_EMPLOYMENT_RELEASE"] == {
            "symbol": "BLS_EMPLOYMENT_RELEASE", "source": "bls", "raw_path": "fixture/bls-release.json"}
        assert state.snapshot_dict["source_refs"]["BLS_EMPLOYMENT_RELEASE"]["release_context"]["headline"]["new_jobs_thousands"] == 95.0

        if research_enabled:
            document = read_macro_document(session, result_id=result.result_id, document_kind="snapshot")
            assert document is not None
            body = document.body
            assert body["employment"] is not None
            assert body["official_etf"] is not None
            assert body["cot_reports"] is not None
            gdp = body["growth"]["metrics"]["GDP_NOW"]
            assert gdp["value"] == 3.4
            assert gdp["previous_value"] == 2.0
            assert gdp["previous_reference_period"] == "2026Q3"
            assert gdp["source_ref"]["source"] == "atlanta_fed_gdpnow"
            assert body["growth"]["collector_health"]["gdp_now"]["source"] == "atlanta_fed_gdpnow"
            assert body["growth"]["collector_health"]["gdp_now"]["previous_reference_period"] == "2026Q3"
            assert "previous_value" not in body["growth"]["collector_health"]["gdp_now"]
            assert "previous_value" not in state.growth_health["gdp_now"]
            previous_inputs = session.scalars(select(MacroResultInput).join(MacroOutputNode, MacroOutputNode.id == MacroResultInput.output_node_id).where(
                MacroResultInput.result_id == result.result_id,
                MacroOutputNode.kind == "growth",
                MacroOutputNode.output_key == "GDP_NOW",
                MacroResultInput.role == "previous",
            )).all()
            assert any(item.value_field == "previous_value" for item in previous_inputs)
            assert any(
                item.observation_date == date(2026, 10, 31)
                and item.reference_period == "2026Q4"
                for item in previous_inputs
            )
        session.commit()

    engine.dispose()


def test_report_render_failure_preserves_ready_market_facts_and_separates_report(tmp_path: Path) -> None:
    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    ensure_task_tables(engine)
    run_id = uuid4()
    started = datetime(2026, 10, 31, 12, tzinfo=UTC)

    with Session(engine, expire_on_commit=False) as session:
        session.add(TaskRun(
            id=run_id, name="premarket", task_type="premarket", status=TaskStatus.success,
            started_at=started, trade_date="2026-10-31",
        ))
        session.flush()
        _indicators, _inflation, _growth, _conclusion, _inputs, facts = _fixture(session)
        facts = {key: fact for key, fact in facts.items() if key[0] != "GDP_NOW"}
        state = MacroPipelineState(
            as_of="2026-10-31", run_time=started, research_enabled=False,
            all_source_refs=[{"symbol": symbol, "source": "fred"} for symbol in ("DGS10", "T10YIE", "DXY")],
            warehouse_record_ids=[fact.source_record_id for fact in facts.values()],
            warehouse_status="loaded",
        )
        run_macro_step("macro_feature", state, storage_root=tmp_path, run_id=str(run_id), db_session=session)
        session.commit()

        with patch(
            "apps.worker.pipelines.macro.render_macro_full_report_markdown",
            side_effect=RuntimeError("synthetic report render failure"),
        ):
            with pytest.raises(RuntimeError, match="synthetic report render failure"):
                run_macro_step("report_render", state, storage_root=tmp_path, run_id=str(run_id), db_session=session)

    with Session(engine, expire_on_commit=False) as reader:
        market = macro_service.get_market_macro_latest(db=reader)
        assert market is not None
        assert market["publication_status"] == "ready"
        assert market["result_id"] == state.typed_result_id
        assert macro_service.get_macro_report_md(db=reader) is None
    engine.dispose()
