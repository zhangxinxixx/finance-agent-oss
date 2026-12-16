"""Real PostgreSQL producer/publication/export tests with synthetic PDF words.

Only PDF extraction is replaced. The parser, ODS, common ETL, analysis math,
typed storage, twenty decisions, publication and export execute normally.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select
from tests.helpers.cme_serving import assert_serving_snapshot_matches_typed
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import get_decision_result, get_structure_result
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.features.options.black76 import black76_price
from apps.parsers.cme import pdf_parser
from apps.worker.pipelines.cme import CmePipelineState, run_cme_step
from apps.worker.pipelines import cme_persistence
from apps.worker.pipelines.cme_persistence import export_cme_result
from database.models.cme_publication import CmeAnalysisAttempt, CmeExportJob, CmePublicationEvent
from database.models.cme_results import CmeResultVersion
from database.queries.cme import ingest_cme_parse_result
from database.queries.cme_publication import head_key_for_result, read_publication
from database.queries.cme_results import CmeResultConflict, load_result_inputs
from database.queries.cme_serving import get_serving_document
from tests.data_layer.test_cme_evidence_ingestion import Document
from tests.database.test_cme_evidence_foundation import pg as evidence_pg


pg = evidence_pg


def ingest(session, monkeypatch, tmp_path, *, bad_total=False, phase="FINAL", day=22, revision=0, month=10):
    words = []
    y = 130
    for side in ("CALL", "PUT"):
        words += [(10,y,"OG"),(30,y,side),(10,y+20,"DEC26")]
        y += 40
        total = 0
        for strike in (4000, 4200, 4400):
            oi = 1000 if (side == "CALL" and strike == 4400) or (side == "PUT" and strike == 4000) else 100
            oi += revision
            total += oi
            settlement = black76_price(4200,strike,.2,.2,side)
            words += [(10,y,str(strike)),(330,y,str(settlement)),(400,y,".5"),
                      (460,y,"0"),(490,y,"3"),(520,y,"2"),(545,y,str(oi)),(565,y,"-"),(580,y,"2")]
            y += 20
        words += [(10,y,"TOTAL"),(460,y,"0"),(490,y,"9"),(520,y,"6"),
                  (545,y,str(total+int(bad_total))),(565,y,"-"),(580,y,"6")]
        y += 30
    path = tmp_path / (f"{phase}-{month}-{day}" + ("-bad.pdf" if bad_total else "-good.pdf"))
    path.write_bytes(path.name.encode())
    def document(_):
        doc = Document(words, phase)
        stamp = datetime(2026, month, day).strftime("%a, %b %d, %Y")
        doc.pages[0].get_text = lambda kind: [] if kind == "words" else f"{stamp} {phase} BULLETIN #1"
        return doc
    monkeypatch.setattr(pdf_parser.fitz,"open",document)
    parsed = pdf_parser.parse_pg64_pdf(path)
    assert len(parsed.detail_rows) == 6
    loaded = ingest_cme_parse_result(session,raw_pdf_path=path,parse_result=parsed)
    session.commit()
    load_source_warehouse(session,"cme-options",record_ids=[loaded.raw_file_id],dry_run=False)
    session.commit()
    return CmePipelineState(parse_result=parsed,ingest_result=loaded)


@pytest.mark.parametrize("bad_total",[False,True])
def test_real_producer_all_variants_and_quality_block(pg,monkeypatch,tmp_path,bad_total):
    engine,_ = pg
    with Session(engine,expire_on_commit=False) as db:
        state=ingest(db,monkeypatch,tmp_path,bad_total=bad_total)
        summary=run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="synthetic-worker")
        info=summary["persistence"]
        assert len(info["decision_result_ids"]) == 20
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 21
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == 22
        assert not info["visibility_errors"]
        structure=db.get(CmeResultVersion,info["result_id"])
        page=read_publication(db,key=head_key_for_result(structure))
        if bad_total:
            assert structure.quality_status == "fail"
            assert page.status == "blocked"
            assert summary["export_status"] == "blocked"
            assert not list(tmp_path.rglob("options_analysis.json"))
        else:
            assert structure.quality_status == "pass"
            assert info["publication_status"] == "published"
            assert summary["export_status"] == "succeeded"
            assert page.result_id == structure.id
            assert Path(summary["json_path"]).is_file()
            assert_serving_snapshot_matches_typed(db, structure.id, state.snapshot_dict)
            for identity in info["decision_result_ids"]:
                decision=get_decision_result(db,identity)
                assert decision["price_context"]["live_p0"] is None
            # Same request cannot create result/event duplicates or revive heads.
            repeated=run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="synthetic-worker")
            assert repeated["persistence"]["result_id"] == structure.id
            assert repeated["persistence"]["replayed"]
            assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 21
            assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == 22
        assert db.scalar(select(CmeAnalysisAttempt.status)) == "succeeded"


def test_export_failure_keeps_published_result_and_retry_uses_database(pg,monkeypatch,tmp_path):
    from database.models.cme_serving import CmeServingDocument
    engine,_=pg
    with Session(engine,expire_on_commit=False) as db:
        state=ingest(db,monkeypatch,tmp_path)
        failed_writes=[]
        original_write=Path.write_bytes
        with monkeypatch.context() as patch:
            def broken(path,data):
                if path.name.startswith("options_analysis.json.") and path.suffix == ".tmp":
                    failed_writes.append((path,data))
                    raise OSError("synthetic export file write failure")
                return original_write(path,data)
            # Rendering belongs to the prepublication document transaction.
            # Fail the actual file export, after that transaction has committed.
            patch.setattr(Path,"write_bytes",broken)
            summary=run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="export-retry")
        info=summary["persistence"]
        assert summary["export_status"] == "failed"
        assert len(failed_writes) == 1
        assert not list(tmp_path.rglob("options_analysis.json"))
        assert state.snapshot_dict is not None  # downstream input does not depend on files
        result=db.get(CmeResultVersion,info["result_id"])
        assert read_publication(db,key=head_key_for_result(result)).result_id == result.id
        assert read_publication(db,key=head_key_for_result(result,audience="gold_input")).result_id == result.id
        stored={row.kind:row.body_text for row in db.scalars(select(CmeServingDocument).where(
            CmeServingDocument.result_id == result.id))}
        assert set(stored) == {"snapshot","markdown","visual_json","html"}
        assert failed_writes[0][1] == stored["snapshot"].encode("utf-8")
        job=db.get(CmeExportJob,info["export_job_id"])
        assert job.status == "failed" and job.error_code == "OSError" and job.attempt_count == 1
        job.next_retry_at=datetime.now(UTC)-timedelta(seconds=1)
        db.commit()
        # Retry copies the committed bodies. The existing typed-object restore
        # supplies artifact metadata, without calculation/render/document replay.
        def forbidden(*args,**kwargs):
            raise AssertionError("export must reuse prepared documents without calculation or rendering")
        for path in (
            "apps.worker.pipelines.cme.build_options_snapshot",
            "apps.worker.pipelines.cme_persistence.build_options_decision",
            "apps.worker.pipelines.cme_persistence.render_options_report_markdown",
            "apps.worker.pipelines.cme_persistence.build_options_visual_report_vm",
            "apps.worker.pipelines.cme_persistence.render_options_visual_html",
            "apps.worker.pipelines.cme_persistence.generate_cme_serving_documents",
            "apps.analysis.options.persistence.get_structure_result",
            "apps.analysis.options.persistence.get_decision_result",
        ):
            monkeypatch.setattr(path,forbidden)
        result=export_cme_result(db,info,storage_root=tmp_path,run_id="export-retry")
        assert result["status"] == "succeeded"
        for key,kind in (("json_path","snapshot"),("md_path","markdown"),
                         ("visual_json_path","visual_json"),("html_path","html")):
            assert Path(result[key]).read_text(encoding="utf-8") == stored[kind]
        assert db.get(CmeExportJob,job.id).attempt_count == 2
        assert db.scalar(select(CmeAnalysisAttempt.status)) == "succeeded"
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 21
        assert db.scalar(select(func.count()).select_from(CmeServingDocument)) == 24


def test_changed_source_between_freeze_and_publish_rolls_back_entire_result(pg,monkeypatch,tmp_path):
    from apps.data_layer.cme_evidence_ingestion import lock_cme_source_writes
    from apps.worker.pipelines import cme
    from database.models.cme_evidence import CmeSourceSelectionGuard
    from database.queries.cme_evidence import SourceSelectionConflict, advance_source_guard
    engine,_=pg
    with Session(engine,expire_on_commit=False) as db:
        state=ingest(db,monkeypatch,tmp_path)
        original=cme.build_options_snapshot
        def source_advances(*args,**kwargs):
            result=original(*args,**kwargs)
            with Session(engine) as writer,writer.begin():
                lock_cme_source_writes(writer)
                guard=writer.scalar(select(CmeSourceSelectionGuard))
                advance_source_guard(writer,product_code=guard.product_code,trade_date=guard.trade_date,
                    expected_generation=guard.source_generation,expected_fingerprint=guard.selected_fingerprint,
                    selected_fingerprint="c"*64,selected_report_date=guard.selected_report_date,
                    selected_receipt_id=guard.selected_receipt_id,status="pending")
            return result
        monkeypatch.setattr(cme,"build_options_snapshot",source_advances)
        with pytest.raises(SourceSelectionConflict):
            run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="source-race")
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 0
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == 0
        assert db.scalar(select(CmeAnalysisAttempt.status)) == "failed"
        assert not list(tmp_path.rglob("options_analysis.json"))


@pytest.mark.parametrize("target",["gold_input","decision"])
def test_manual_barrier_keeps_audiences_independent_and_blocks_old_export_retry(pg,monkeypatch,tmp_path,target):
    from database.queries.cme_publication import freeze_head_expectations, transition_publication, SourceExpectation
    from database.models.cme_evidence import CmeSourceSelectionGuard
    engine,_=pg
    with Session(engine,expire_on_commit=False) as db:
        state=ingest(db,monkeypatch,tmp_path)
        first=run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="first")
        original_info=first["persistence"]
        record=db.get(CmeResultVersion,original_info["result_id"])
        gold=head_key_for_result(record,audience="gold_input")
        target_result = record if target == "gold_input" else db.get(CmeResultVersion, original_info["decision_result_ids"][0])
        target_key = gold if target == "gold_input" else head_key_for_result(target_result)
        source=db.scalar(select(CmeSourceSelectionGuard))
        transition_publication(db,key=target_key,action="revoke",result_id=target_result.id,
            source_expectations=[SourceExpectation(source.product_code,source.trade_date,source.source_generation,source.selected_fingerprint)],
            expectation=freeze_head_expectations(db,[target_key])[target_key],request_key="manual-revoke",reason="manual_review")
        db.commit()
        # A different attempt may publish page while Gold remains revoked.
        second=run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="second")
        assert second["persistence"]["page_publication_status"] == ("published" if target == "gold_input" else "held")
        assert second["persistence"]["gold_publication_status"] == ("held" if target == "gold_input" else "published")
        assert second["export_status"] == "blocked"
        assert (state.snapshot_dict is None) == (target == "gold_input")
        assert read_publication(db,key=target_key).status == "blocked"
        assert read_publication(db,key=head_key_for_result(record)).result_id == record.id
        # Replaying the original success and directly retrying its old job are
        # also subject to current audience gates, with no new publish events.
        count=db.scalar(select(func.count()).select_from(CmePublicationEvent))
        replay=run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="first")
        assert replay["persistence"]["gold_publication_status" if target == "gold_input" else "page_publication_status"] == "held"
        assert replay["export_status"] == "blocked"
        assert export_cme_result(db,original_info,storage_root=tmp_path,run_id="old-export")["status"] == "blocked"
        assert db.scalar(select(func.count()).select_from(CmePublicationEvent)) == count


def test_reference_prelim_is_frozen_before_compute_and_has_real_input_fks(pg,monkeypatch,tmp_path):
    from apps.worker.pipelines import cme
    from database.models.cme_results import CmeResultInput
    from database.queries.warehouse_cme import get_cme_option_rows
    engine,_=pg
    with Session(engine,expire_on_commit=False) as db:
        ingest(db,monkeypatch,tmp_path,phase="PRELIMINARY")
        old={row.warehouse_fact_id for row in get_cme_option_rows(db,report_date="2026-10-22",version_type="PRELIMINARY")}
        state=ingest(db,monkeypatch,tmp_path)
        original=cme.build_options_snapshot
        def newer_prelim_arrives(*args,**kwargs):
            result=original(*args,**kwargs)
            with Session(engine) as writer:
                ingest(writer,monkeypatch,tmp_path,phase="PRELIMINARY",revision=1)
            return result
        monkeypatch.setattr(cme,"build_options_snapshot",newer_prelim_arrives)
        summary=run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="frozen-reference")
        assert summary["persistence"]["quality_status"] == "pass"
        refs=list(db.scalars(select(CmeResultInput).where(
            CmeResultInput.result_id==summary["persistence"]["result_id"],CmeResultInput.role=="reference")))
        assert {ref.warehouse_fact_id for ref in refs} == old
        assert all(ref.binding_id is None for ref in refs)
        assert old != {row.warehouse_fact_id for row in get_cme_option_rows(db,report_date="2026-10-22",version_type="PRELIMINARY")}


def test_selection_failure_records_failed_attempt_without_result(pg,monkeypatch,tmp_path):
    from database.queries.warehouse_cme import WarehouseCmeReadError
    engine,_=pg
    with Session(engine,expire_on_commit=False) as db:
        state=ingest(db,monkeypatch,tmp_path)
        def unavailable(*a,**kw):
            raise WarehouseCmeReadError("DWD_CME_FACTS_MISSING")
        monkeypatch.setattr("apps.worker.pipelines.cme_persistence.read_cme_scoped_edition",unavailable)
        with pytest.raises(WarehouseCmeReadError):
            run_cme_step("option_wall",state,db=db,storage_root=tmp_path,run_id="selection-failure")
        assert db.scalar(select(CmeAnalysisAttempt.status)) == "failed"
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 0


def test_history_and_previous_typed_structure_are_frozen_as_decision_inputs(pg,monkeypatch,tmp_path):
    from apps.analysis.options import persistence
    from apps.api.services.options_service import get_options_decision
    from apps.worker.pipelines import cme, cme_persistence
    from database.models.cme_results import CmeResultInput
    engine,_=pg
    with Session(engine,expire_on_commit=False) as db:
        previous=ingest(db,monkeypatch,tmp_path,day=21,phase="PRELIMINARY")
        old=run_cme_step("option_wall",previous,db=db,storage_root=tmp_path,run_id="previous-day")["persistence"]
        assert old["quality_status"] == "pass", old
        original_documents = {identity: get_serving_document(db, result_id=identity, kind="decision").body_text
                              for identity in old["decision_result_ids"]}
        prior_snapshot = json.loads(get_serving_document(db, result_id=old["result_id"], kind="snapshot").body_text)
        prior_atm = prior_snapshot["gex"]["by_expiry"]["DEC26"]["iv_skew"]["atm_iv"]
        current=ingest(db,monkeypatch,tmp_path,day=22)

        build_comparison = cme_persistence.build_expiry_comparison
        def legacy_comparison(*args, **kwargs):
            comparison = build_comparison(*args, **kwargs)
            for item in comparison["items"]:
                item.pop("previous_iv")
            return comparison

        with monkeypatch.context() as legacy:
            legacy.setattr(cme_persistence, "EXPIRY_COMPARISON_POLICY", "expiry_comparison.v1")
            legacy.setattr(persistence, "EXPIRY_COMPARISON_POLICY", "expiry_comparison.v1")
            legacy.setattr(cme_persistence, "build_expiry_comparison", legacy_comparison)
            before_upgrade = run_cme_step("option_wall", current, db=db, storage_root=tmp_path,
                                          run_id="current-day")["persistence"]
        legacy_served = get_options_decision("2026-10-22", db=db)
        assert all("previous_iv" not in row for row in legacy_served["expiry_comparison"]["items"])
        original_documents.update({identity: get_serving_document(db, result_id=identity, kind="decision").body_text
                                   for identity in before_upgrade["decision_result_ids"]})

        actual_freeze = cme.freeze_cme_inputs
        captured = {}
        def freeze(*args, **kwargs):
            value = actual_freeze(*args, **kwargs)
            captured["frozen"] = value
            return value
        monkeypatch.setattr(cme, "freeze_cme_inputs", freeze)
        new=run_cme_step("option_wall",current,db=db,storage_root=tmp_path,run_id="current-day")["persistence"]
        assert new["quality_status"] == "pass"
        assert new["result_id"] == before_upgrade["result_id"]
        assert set(new["decision_result_ids"]).isdisjoint(before_upgrade["decision_result_ids"])
        for identity in new["decision_result_ids"]:
            record=db.get(CmeResultVersion,identity)
            assert record.previous_structure_result_id == old["result_id"], {
                "history": list(captured["frozen"].history_rows), "reasons": new["reasons"],
                "frozen_previous": captured["frozen"].previous_structure_result_id,
                "previous_view": read_publication(db, key=head_key_for_result(db.get(CmeResultVersion, old["result_id"]))),
                "refs": [(r.warehouse_fact_id, r.guard_fingerprint) for r in db.scalars(select(CmeResultInput).where(CmeResultInput.result_id==old["result_id"]))],
                "sources": captured["frozen"].sources,
            }
            days = {row.trade_date for row in load_result_inputs(db, [record])[identity]}
            assert {day.isoformat() for day in days} == {"2026-10-21","2026-10-22"}
            stored = get_serving_document(db, result_id=identity, kind="decision")
            item = json.loads(stored.body_text)["expiry_comparison"]
            assert item["previous_snapshot_id"] == old["result_id"]
            assert item["previous_phase"] == "PRELIMINARY"
            assert item["current_phase"] == "FINAL"
            assert item["previous_trade_date"] == "2026-10-21"
            served = get_options_decision("2026-10-22", lookback_days=record.lookback_days, db=db)
            assert item == served["expiry_comparison"]
            assert [month["expiry"] for month in item["items"]] == ["DEC26"]
            assert prior_atm is not None
            assert item["items"][0]["atm_iv_change_pp"] is not None
            assert item["items"][0]["previous_iv"]["atm_iv"] == prior_atm
        assert all(get_serving_document(db, result_id=identity, kind="decision").body_text == body
                   for identity, body in original_documents.items())


def test_new_attempt_reuses_legacy_tied_decisions_and_rejects_changed_content(pg, monkeypatch, tmp_path):
    engine, _ = pg
    build_decision = cme_persistence.build_options_decision
    with Session(engine, expire_on_commit=False) as db:
        previous = ingest(db, monkeypatch, tmp_path, day=21)
        run_cme_step("option_wall", previous, db=db, storage_root=tmp_path, run_id="tie-previous")
        state = ingest(db, monkeypatch, tmp_path, phase="PRELIMINARY", revision=1)

        def legacy_decision(*args, **kwargs):
            decision = build_decision(*args, **kwargs)
            increases = decision["oi_change_rankings"]["largest_increases"]
            assert len(increases) == 6 and {row["delta"] for row in increases} == {1}
            increases.reverse()
            return decision

        with monkeypatch.context() as patch:
            patch.setattr(cme_persistence, "build_options_decision", legacy_decision)
            original = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="tie-legacy")
        original_result = original["persistence"]["result_id"]
        original_variants = original["persistence"]["decision_result_ids"]
        legacy_payload = get_decision_result(db, original_variants[0])
        assert legacy_payload["oi_change_rankings"]["largest_increases"][0]["strike"] == 4400

        replay = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="tie-replay")
        assert replay["persistence"]["result_id"] == original_result
        assert replay["persistence"]["decision_result_ids"] == original_variants
        assert get_decision_result(db, original_variants[0]) == legacy_payload

        def changed_decision(*args, **kwargs):
            decision = build_decision(*args, **kwargs)
            decision["oi_change_rankings"]["largest_increases"][0]["volume"] += 1
            return decision

        monkeypatch.setattr(cme_persistence, "build_options_decision", changed_decision)
        with pytest.raises(CmeResultConflict):
            run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="tie-changed")
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 42
        attempts = {row.run_id: row for row in db.scalars(select(CmeAnalysisAttempt))}
        assert attempts["tie-legacy"].input_set_hash == attempts["tie-replay"].input_set_hash
        assert attempts["tie-replay"].status == "succeeded"
        assert attempts["tie-changed"].error_code == "CmeResultConflict"
        structure = db.get(CmeResultVersion, original_result)
        assert read_publication(db, key=head_key_for_result(structure)).result_id == original_result


def test_default_history_sql_does_not_read_more_than_thirty_calendar_days(pg,monkeypatch,tmp_path):
    from sqlalchemy import event
    from apps.worker.pipelines.cme_persistence import freeze_cme_inputs
    from database.queries.warehouse_cme import get_cme_option_rows
    engine,_=pg
    with Session(engine,expire_on_commit=False) as db:
        ingest(db,monkeypatch,tmp_path,month=9,day=21)
        ingest(db,monkeypatch,tmp_path,month=10,day=22)
        current=get_cme_option_rows(db,report_date="2026-10-22")
        statements=[]
        def capture(conn,cursor,statement,parameters,context,executemany):
            statements.append(statement)
        event.listen(engine,"before_cursor_execute",capture)
        try:
            frozen=freeze_cme_inputs(db,current,run_id="thirty-calendar-days")
        finally:
            event.remove(engine,"before_cursor_execute",capture)
        assert list(frozen.history_rows) == ["2026-10-22"]
        assert any("SELECT DISTINCT dwh_fact_cme_option.trade_date" in sql
                   and "dwh_fact_cme_option.trade_date >=" in sql
                   and "dwh_fact_cme_option.trade_date <" in sql for sql in statements)


def test_fractional_reference_prices_publish_twenty_variants_and_export_exactly(pg, monkeypatch, tmp_path):
    import json
    from apps.worker.pipelines import cme

    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        state = ingest(db, monkeypatch, tmp_path)
        original = cme.build_options_snapshot

        def fractional_snapshot(*args, **kwargs):
            kwargs.update(user_f=4200.25, report_p0=4190.125)
            return original(*args, **kwargs)

        monkeypatch.setattr(cme, "build_options_snapshot", fractional_snapshot)
        summary = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="fractional-prices")
        info = summary["persistence"]
        assert info["publication_status"] == "published"
        assert summary["export_status"] == "succeeded"
        assert len(info["decision_result_ids"]) == 20
        typed = get_structure_result(db, info["result_id"])
        exported = json.loads(Path(summary["json_path"]).read_text())
        assert exported == state.snapshot_dict
        assert_serving_snapshot_matches_typed(db, info["result_id"], exported)
        assert typed["parameters"]["f_value"] == 4200.25
        assert typed["parameters"]["report_p0"] == 4190.125
        for identity in info["decision_result_ids"]:
            dto = get_decision_result(db, identity)
            assert dto["price_context"]["report_p0"] == 4190.125
            assert {value["f_value"] for value in dto["price_context"]["model_f"].values()} == {4200.25}
