"""Open expiry labels use a typed map without rewriting immutable legacy bodies."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from tests.helpers.cme_serving import assert_serving_snapshot_matches_typed
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import (
    get_decision_result, get_structure_object,
)
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.features.options.black76 import black76_price
from apps.parsers.cme import pdf_parser
from apps.worker.pipelines.cme import CmePipelineState, run_cme_step
from database.models.cme_results import (
    CME_EXPIRY_SOURCE_LEGACY_NODE, CME_EXPIRY_SOURCE_MAP_NODE, CME_RESULT_TABLES, CmeResultVersion, CmeExpiry,
)
from database.queries.cme import ingest_cme_parse_result
from database.queries.cme_results import CmeResultShapeError, canonical_hash, load_node, normalize_node, persist_result
from tests.data_layer.test_cme_evidence_ingestion import Document
from tests.database.test_cme_continuous_numeric import fingerprint_rows, minimal_header
from tests.database.test_cme_results import pg as result_pg

pg = result_pg
MAP = CmeExpiry


def test_open_keys_are_text_and_old_object_canonical_content_is_identical():
    value = {"DEC26": "estimated_from_delivery_month", "JAN27": None}
    assert canonical_hash(normalize_node(CME_EXPIRY_SOURCE_MAP_NODE, value)) == canonical_hash(
        normalize_node(CME_EXPIRY_SOURCE_LEGACY_NODE, value))
    third = dict(value, FEB27="row_expiry_date", APR28="explicit_date")
    assert normalize_node(CME_EXPIRY_SOURCE_MAP_NODE, third) == third
    assert canonical_hash(normalize_node(CME_EXPIRY_SOURCE_MAP_NODE, third)) == canonical_hash(
        normalize_node(CME_EXPIRY_SOURCE_MAP_NODE, dict(reversed(list(third.items())))))
    for bad in ({1: "estimated"}, {"": "estimated"}, {"X" * 257: "estimated"}, {"FEB27": 123}):
        with pytest.raises(CmeResultShapeError):
            normalize_node(CME_EXPIRY_SOURCE_MAP_NODE, bad)
    assert len(CME_RESULT_TABLES) == 12
    assert {"expiry_label", "f_date_source"} <= set(MAP.__table__.c.keys())


def test_map_absent_null_empty_and_open_labels_have_unique_storage(pg):
    engine, config = pg
    with Session(engine, expire_on_commit=False) as db:
        records = []
        values = [None, {}, {"FEB27": None}, {"FEB27": "row_expiry_date", "MAR27": "estimated_from_delivery_month"}]
        for source in values:
            record = persist_result(db, header=minimal_header(), payload={"expiry_selection": {
                "selection_policy": {"expiry_date_source": source}}})
            records.append(record.id)
            assert load_node(db, "structure", record.id)["expiry_selection"]["selection_policy"]["expiry_date_source"] == source
        absent = persist_result(db, header=minimal_header(), payload={"expiry_selection": {"selection_policy": {}}})
        assert "expiry_date_source" not in load_node(db, "structure", absent.id)["expiry_selection"]["selection_policy"]
        entry = db.scalar(select(MAP).where(MAP.result_id == records[-1]))
        attrs = {c.name: getattr(entry, c.name) for c in MAP.__table__.c}
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(MAP.__table__.insert(), dict(attrs, id=str(uuid4())))
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(MAP.__table__.insert(), dict(attrs, id=str(uuid4()), result_id=absent.id))
        db.commit()
        with pytest.raises(IntegrityError, match="immutable CME result"), db.begin_nested():
            db.execute(MAP.__table__.update().where(MAP.id == entry.id).values(f_date_source="changed"))
        with pytest.raises(IntegrityError, match="frozen with their result"), db.begin_nested():
            db.execute(MAP.__table__.insert(), dict(attrs, id=str(uuid4()), expiry_label="APR27"))
    before = fingerprint_rows(engine)
    with pytest.raises(RuntimeError, match="populated CME"):
        command.downgrade(config, "20261024_0015")
    assert fingerprint_rows(engine) == before


def test_three_expiries_real_parser_producer_twenty_variants_and_database_exports(pg, monkeypatch, tmp_path):
    words, y = [], 130
    for expiry in ("DEC26", "JAN27", "FEB27"):
        for side in ("CALL", "PUT"):
            words += [(10, y, "OG"), (30, y, side), (10, y + 20, expiry)]
            y += 40
            total = 0
            for strike in (4000, 4200, 4400):
                oi = 1000 if (side == "CALL" and strike == 4400) or (side == "PUT" and strike == 4000) else 100
                total += oi
                settlement = black76_price(4200, strike, .2, .2, side)
                words += [(10, y, str(strike)), (330, y, str(settlement)), (400, y, ".5"),
                          (460, y, "0"), (490, y, "3"), (520, y, "2"), (545, y, str(oi)),
                          (565, y, "-"), (580, y, "2")]
                y += 20
            words += [(10, y, "TOTAL"), (460, y, "0"), (490, y, "9"), (520, y, "6"),
                      (545, y, str(total)), (565, y, "-"), (580, y, "6")]
            y += 30
    path = tmp_path / "three-expiries.pdf"
    path.write_bytes(b"three-expiries")
    monkeypatch.setattr(pdf_parser.fitz, "open", lambda _: Document(words, "FINAL"))
    parsed = pdf_parser.parse_pg64_pdf(path)
    assert len(parsed.detail_rows) == 18
    engine, _ = pg
    with Session(engine, expire_on_commit=False) as db:
        loaded = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=parsed)
        db.commit()
        load_source_warehouse(db, "cme-options", record_ids=[loaded.raw_file_id], dry_run=False)
        db.commit()
        state = CmePipelineState(parse_result=parsed, ingest_result=loaded)
        summary = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="map-three-expiries")
        info = summary["persistence"]
        assert summary["export_status"] == "succeeded"
        assert info["publication_status"] == "published"
        assert len(set(info["decision_result_ids"])) == 20
        assert db.scalar(select(func.count()).select_from(CmeResultVersion)) == 21
        obj = get_structure_object(db, info["result_id"])
        sources = obj.expiry_selection["selection_policy"]["expiry_date_source"]
        assert sources == {expiry: "estimated_from_delivery_month" for expiry in ("DEC26", "JAN27", "FEB27")}
        assert db.scalar(select(func.count()).select_from(MAP)) == 3
        assert json.loads(Path(summary["json_path"]).read_text()) == state.snapshot_dict
        assert_serving_snapshot_matches_typed(db, info["result_id"], state.snapshot_dict)
        for key in ("md_path", "visual_json_path", "html_path"):
            assert Path(summary[key]).stat().st_size > 0
        for lookback, identity in enumerate(info["decision_result_ids"], 1):
            dto = get_decision_result(db, identity)
            assert dto["meta"]["lookback_days"] == lookback
            assert db.get(CmeResultVersion, identity).structure_result_id == info["result_id"]
        replay = run_cme_step("option_wall", state, db=db, storage_root=tmp_path, run_id="map-three-expiries")
        assert replay["persistence"]["result_id"] == info["result_id"]
        assert db.scalar(select(func.count()).select_from(MAP)) == 3
