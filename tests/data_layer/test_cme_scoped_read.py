"""Real synthetic parse/ODS/ETL: whole source proof, two-month SQL payload."""
from datetime import date

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.parsers.cme import pdf_parser
from database.models.cme import CmeParseRun
from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme import ingest_cme_parse_result
from database.queries.cme_scoped_read import read_cme_scoped_edition
from database.queries.warehouse_cme import WarehouseCmeReadError
from tests.data_layer.test_cme_evidence_ingestion import Document, db as evidence_db, synthetic_parse
from tests.database.test_cme_evidence_foundation import pg as evidence_pg


db = evidence_db
pg = evidence_pg


def ingest(session, monkeypatch, tmp_path, *, expiries=("DEC26", "JAN27", "FEB27"),
           phase="FINAL", bad_expiry=None, missing=None, suffix="source", apply=True, total_only=False):
    words = []
    y = 130
    for index, expiry in enumerate(expiries):
        for side in ("CALL", "PUT"):
            oi = 10 + index * 100
            words += [(10,y,"OG"), (30,y,side), (10,y+20,expiry),
                      (10,y+40,"4200"), (330,y+40,"100.25"), (400,y+40,".5"),
                      (460,y+40,"0"), (490,y+40,"3"), (520,y+40,"2"), (545,y+40,str(oi))]
            if missing != "oi_change":
                words += [(565,y+40,"-"), (580,y+40,"2")]
            words += [(10,y+60,"TOTAL"), (460,y+60,"0"), (490,y+60,"3"),
                      (520,y+60,"2"), (545,y+60,str(oi + int(expiry == bad_expiry))),
                      (565,y+60,"-"), (580,y+60,"2")]
            y += 90
    if total_only:
        words += [(10,y,"OG"), (30,y,"PUT"), (10,y+20,"MAR27"), (10,y+40,"TOTAL"),
                  (460,y+40,"0"), (490,y+40,"3"), (520,y+40,"2"), (545,y+40,"10")]
    monkeypatch.setattr(pdf_parser.fitz,"open",lambda _: Document(words,phase))
    path = tmp_path / f"{suffix}.pdf"
    path.write_bytes(suffix.encode())
    parsed = pdf_parser.parse_pg64_pdf(path)
    assert len(parsed.detail_rows) == len(expiries) * 2
    result = ingest_cme_parse_result(session,raw_pdf_path=path,parse_result=parsed)
    session.commit()
    if apply:
        load_source_warehouse(session,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
        session.commit()
    return result


def read(session, **kwargs):
    return read_cme_scoped_edition(session,product="OG",trade_date="2026-10-22",**kwargs)


def assert_projection(session):
    statements = []
    def capture(_, __, sql, parameters, *___):
        statements.append((sql, parameters))
    event.listen(session.bind,"before_cursor_execute",capture)
    try:
        result = read(session)
    finally:
        event.remove(session.bind,"before_cursor_execute",capture)
    assert result.selection.selected_expiries == ["DEC26", "JAN27"]
    assert {r.expiry for r in result.rows} == {"DEC26", "JAN27"}
    assert len(result.rows) == 4 and result.binding.fact_count == 6
    assert len(result.checks) == 30 and {c.expiry for c in result.checks} == {"DEC26", "JAN27", "FEB27"}
    assert result.selection.total_row_count == 6 and result.selection.selected_row_count == 4
    assert result.selection.row_coverage == .666667
    assert result.selection.open_interest_coverage == round(240 / 660, 6)
    assert result.quality_status == "pass" and result.reason is None
    assert result.guard.status == "pending"
    assert result.input_known_at.tzinfo is not None
    numerical = [(sql, params) for sql, params in statements
                 if f"{CmeOptionFact.__tablename__}.settlement" in sql]
    assert len(numerical) == 1
    sql, params = numerical[0]
    assert "expiry IN" in sql and "binding_id =" in sql
    assert "FEB27" not in repr(params) and "DEC26" in repr(params) and "JAN27" in repr(params)
    assert not [sql for sql, _ in statements if sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]
    assert not [obj for obj in session.identity_map.values() if isinstance(obj, CmeOptionFact)]
    return result


def test_full_proof_and_coverage_precede_sql_two_month_projection(db,monkeypatch,tmp_path):
    ingest(db,monkeypatch,tmp_path)
    result = assert_projection(db)
    assert result.binding_id == result.binding.id
    assert result.full_selection_fingerprint == result.binding.selection_fingerprint
    assert not result.missing_expiries


def test_audit_preserves_checks_for_total_with_no_selected_strike(db,monkeypatch,tmp_path):
    ingest(db,monkeypatch,tmp_path,total_only=True)
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
        read(db)
    result = read(db,audit_unqualified=True)
    assert result.quality_status == "unknown"
    assert {check.field_code for check in result.checks if check.expiry == "MAR27"} == {
        "open_interest", "oi_change", "globex_volume", "outcry_volume", "pnt_volume",
    }


def test_postgres_scoped_projection_and_read_only_transaction(pg,monkeypatch,tmp_path):
    engine,_ = pg
    with Session(engine,expire_on_commit=False) as session:
        ingest(session,monkeypatch,tmp_path,phase="PRELIMINARY")
        assert_projection(session)
        session.rollback()
        newer = ingest(session,monkeypatch,tmp_path,suffix="new-final",bad_expiry="FEB27",apply=False)
        with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
            read(session,audit_unqualified=True)
        session.rollback()
        load_source_warehouse(session,"cme-options",record_ids=[newer.raw_file_id],dry_run=False)
        session.commit()
        with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
            read(session)
        assert read(session,audit_unqualified=True).quality_status == "fail"
        session.rollback()
        cached_parse = session.scalar(select(CmeParseRun).where(CmeParseRun.raw_file_id == newer.raw_file_id))
        old_notes = cached_parse.notes_json
        session.commit()
        path = tmp_path / "new-final.pdf"
        parsed = synthetic_parse(monkeypatch,path,empty=True)
        with Session(engine) as writer:
            ingest_cme_parse_result(writer,raw_pdf_path=path,parse_result=parsed)
            writer.commit()
        assert cached_parse.notes_json == old_notes  # deliberately stale ORM pointer
        with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED|DWD_CME_EVIDENCE_MISSING"):
            read(session,audit_unqualified=True)


def test_fixed_window_reports_missing_month_and_does_not_substitute(db,monkeypatch,tmp_path):
    ingest(db,monkeypatch,tmp_path,expiries=("DEC26", "FEB27"))
    result = read(db,expiries={"DEC26", "JAN27"})
    assert [r.expiry for r in result.rows] == ["DEC26", "DEC26"]
    assert result.missing_expiries == ("JAN27",)
    assert result.selection.total_row_count == 4 and result.selection.selected_row_count == 2
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_FACTS_MISSING"):
        read(db,expiries={"JAN27"})


@pytest.mark.parametrize("missing,expected", [(None,"fail"), ("oi_change","unknown")])
def test_bad_far_month_total_blocks_default_but_complete_audit_is_explicit(db,monkeypatch,tmp_path,missing,expected):
    ingest(db,monkeypatch,tmp_path,bad_expiry="FEB27" if missing is None else None,missing=missing)
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
        read(db)
    result = read(db,audit_unqualified=True)
    assert result.quality_status == expected and result.reason == result.guard.reason
    assert result.guard.status == "blocked" and len(result.rows) == 4
    assert any(c.status != "pass" for c in result.checks if c.expiry == "FEB27")


def test_same_raw_unapplied_new_parse_cannot_reuse_old_binding(db,monkeypatch,tmp_path):
    ingest(db,monkeypatch,tmp_path)
    ingest(db,monkeypatch,tmp_path,bad_expiry="FEB27",apply=False)
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED|DWD_CME_EVIDENCE_MISSING"):
        read(db,audit_unqualified=True)


def test_unapplied_final_cannot_be_hidden_behind_applied_preliminary(db,monkeypatch,tmp_path):
    ingest(db,monkeypatch,tmp_path,phase="PRELIMINARY")
    assert {r.version_type for r in read(db).rows} == {"PRELIMINARY"}
    ingest(db,monkeypatch,tmp_path,phase="FINAL",suffix="new-final",apply=False)
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
        read(db,audit_unqualified=True)


@pytest.mark.parametrize("apply", [False, True])
def test_new_empty_final_never_uses_old_preliminary_binding(db,monkeypatch,tmp_path,apply):
    ingest(db,monkeypatch,tmp_path,phase="PRELIMINARY")
    path = tmp_path / "empty-final.pdf"
    path.write_bytes(b"new-empty-final")
    parsed = synthetic_parse(monkeypatch,path,empty=True)
    result = ingest_cme_parse_result(db,raw_pdf_path=path,parse_result=parsed)
    db.commit()
    if apply:
        load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
        db.commit()
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
        read(db,audit_unqualified=True)


def test_unselected_far_month_bad_fact_is_not_hidden_by_sql_projection(db,monkeypatch,tmp_path):
    ingest(db,monkeypatch,tmp_path)
    far = db.scalar(select(CmeOptionFact).where(CmeOptionFact.expiry == "FEB27"))
    far.quality_status = "invalid"
    db.commit()
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
        read(db,audit_unqualified=True)


def test_receipt_rejection_and_missing_binding_never_become_audit_sources(db,monkeypatch,tmp_path):
    ingest(db,monkeypatch,tmp_path)
    guard = db.get(CmeSourceSelectionGuard,("OG",date(2026,10,22)))
    receipt = db.get(LoadBatch,guard.selected_receipt_id)
    receipt.rejected = 1
    db.commit()
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_QUALITY_BLOCKED"):
        read(db,audit_unqualified=True)
    receipt.rejected = 0
    guard.source_generation += 1
    db.commit()
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_EVIDENCE_MISSING"):
        read(db,audit_unqualified=True)


def test_blocked_guard_not_created_or_flushed_by_reader(db):
    pending = CmeSourceSelectionGuard(product_code="UNRELATED",trade_date=date(2026,10,22))
    db.add(pending)
    with pytest.raises(WarehouseCmeReadError,match="DWD_CME_EVIDENCE_MISSING"):
        read(db)
    assert pending in db.new
    assert db.scalar(select(CmeSourceSelectionGuard).where(
        CmeSourceSelectionGuard.product_code == "OG")) is None
