"""Synthetic parser -> ODS -> actual common warehouse boundary regressions."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from apps.data_layer.cme_evidence_ingestion import resolve_selected_evidence
from apps.data_layer.collection_ingestion import ingest_collection_records
from apps.data_layer.warehouse_etl import WarehouseError
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.parsers.cme import pdf_parser
from database.models.cme import CmeOptionRow, CmeParseRun, CmeRawFile
from database.models.cme_evidence import CmeSourceSelectionGuard, CmeTotalObservation, CmeTotalCheck, CmeSelectedEvidenceBinding
from database.models.warehouse import LoadBatch
from database.queries.cme import ingest_cme_parse_result
from database.queries.warehouse_cme import get_cme_option_rows
from tests.helpers.warehouse import create_collection_schema
from tests.database.test_cme_evidence_foundation import pg as evidence_pg


pg = evidence_pg


class Page:
    def __init__(self, number, words=(), phase="FINAL"):
        self.number, self.words, self.phase = number, words, phase

    def get_text(self, kind):
        if kind == "words":
            return [(x,y,x+1,y+1,t,0,0,0) for x,y,t in self.words]
        return f"Thu, Oct 22, 2026 {self.phase} BULLETIN #1" if self.number == 0 else "OG CALL NOV26 TOTAL"


class Document:
    def __init__(self, words, phase):
        self.pages = [Page(0,phase=phase), Page(1,words,phase)]
        self.page_count = 2

    def __enter__(self):
        return self

    def __exit__(self,*_):
        pass

    def load_page(self,index):
        return self.pages[index]


def synthetic_parse(monkeypatch, path, *, phase="FINAL", missing=None, total=10, actual=10, duplicate=None, empty=False):
    words = [(10,130,"OG"),(30,130,"CALL"),(10,150,"NOV26")]
    if not empty:
        values = {"strike":(10,"4500"),"outcry_volume":(460,"0"),"globex_volume":(490,"3"),
            "pnt_volume":(520,"2"),"open_interest":(545,str(actual)),"oi_change":(580,"2")}
        words += [(x,170,t) for key,(x,t) in values.items() if key != missing]
        if missing != "oi_change":
            words += [(565,170,"-")]
    for y, expected in [(190,total)] + ([(210,duplicate)] if duplicate is not None else []):
        words += [(10,y,"TOTAL"),(460,y,"0"),(490,y,"3"),(520,y,"2"),(545,y,str(expected)),(565,y,"-"),(580,y,"2")]
    monkeypatch.setattr(pdf_parser.fitz,"open",lambda _:Document(words,phase))
    return pdf_parser.parse_pg64_pdf(path)


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'a2.sqlite'}")
    event.listen(engine,"connect",lambda c,_:c.execute("PRAGMA foreign_keys=ON"))
    create_collection_schema(engine)
    with Session(engine,expire_on_commit=False) as session:
        yield session
    engine.dispose()


def ingest(db, monkeypatch, tmp_path, **kwargs):
    path = tmp_path / f"{kwargs.get('phase','FINAL')}.pdf"
    path.write_bytes(path.name.encode())
    result = synthetic_parse(monkeypatch,path,**kwargs)
    loaded = ingest_cme_parse_result(db,raw_pdf_path=path,parse_result=result)
    return result,loaded


def guard(db):
    return db.get(CmeSourceSelectionGuard,("OG",date(2026,10,22)))


def test_edition_membership_drops_only_documented_extreme_strikes():
    from types import SimpleNamespace
    from apps.data_layer.cme_evidence_ingestion import facts_for_evidence_edition

    class _Rows:
        def __init__(self, rows):
            self._rows = rows
        def all(self):
            return self._rows

    class _Session:
        def __init__(self, rows):
            self.rows = rows
        def execute(self, *_args, **_kwargs):
            return _Rows(self.rows)

    evidence = SimpleNamespace(id="e", config_version=("a" * 64) + ":[4500,2000]")
    inside = SimpleNamespace(expiry="DEC26", strike=4500, option_type="CALL")
    outside = SimpleNamespace(expiry="DEC26", strike=10000, option_type="CALL")
    documented = facts_for_evidence_edition(_Session([("DEC26", 10000, "CALL")]), [inside, outside], evidence)
    assert documented == [inside]
    undocumented = facts_for_evidence_edition(_Session([]), [inside, outside], evidence)
    assert undocumented == [inside, outside]
    unbanded = SimpleNamespace(id="e", config_version="a" * 64)
    assert facts_for_evidence_edition(_Session([]), [inside, outside], unbanded) == [inside, outside]


def test_dash_volume_omitted_total_and_wide_oi_change_pass_hard_check(db, monkeypatch, tmp_path):
    """2026-11-24 FINAL shape: detail dashes, omitted TOTAL volume, change left of x=575."""
    words = [(10, 130, "OG"), (30, 130, "CALL"), (10, 150, "DEC26")]
    words += [
        (18.8, 170, "4500"), (459.6, 170, "----"), (489.6, 170, "----"), (519.6, 170, "----"),
        (559.2, 170, "6"), (579.6, 170, "UNCH"),
        (18.8, 180, "4600"), (459.6, 180, "----"), (500.4, 180, "1"), (519.6, 180, "----"),
        (559.2, 180, "1"), (566.4, 180, "+"), (590.4, 180, "1"),
        (18.8, 200, "TOTAL"), (500.4, 200, "1"), (560.4, 200, "7"), (565.2, 200, "+"), (572.4, 200, "1"),
    ]
    monkeypatch.setattr(pdf_parser.fitz, "open", lambda _: Document(words, "FINAL"))
    path = tmp_path / "FINAL.pdf"
    path.write_bytes(b"bulletin")
    parsed = pdf_parser.parse_pg64_pdf(path)
    totals = {(row["field_code"]): (row["observed_value"], row["presence"]) for row in parsed.parse_evidence["totals"]}
    assert totals["outcry_volume"] == (0, "present")
    assert totals["globex_volume"] == (1, "present")
    assert totals["pnt_volume"] == (0, "present")
    assert totals["oi_change"] == (1, "present")
    loaded = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=parsed)
    db.commit()
    load_source_warehouse(db, "cme-options", record_ids=[loaded.raw_file_id], dry_run=False)
    db.commit()
    selected = get_cme_option_rows(db, report_date="2026-10-22")
    binding, checks, reason = resolve_selected_evidence(db, selected)
    assert binding is not None and reason is None
    assert {c.field_code: c.status for c in checks} == {field: "pass" for field in
        ("outcry_volume", "globex_volume", "pnt_volume", "open_interest", "oi_change")}


@pytest.mark.parametrize("globex", ["----", "?"])
def test_omitted_total_volume_does_not_hide_nonzero_detail(db, monkeypatch, tmp_path, globex):
    words = [
        (10, 130, "OG"), (30, 130, "CALL"), (10, 150, "APR27"),
        (18, 170, "3000"), (460, 170, "1"), (490, 170, globex), (520, 170, "----"),
        (545, 170, "55"), (580, 170, "UNCH"),
        (18, 200, "TOTAL"), (545, 200, "55"), (580, 200, "UNCH"),
    ]
    monkeypatch.setattr(pdf_parser.fitz, "open", lambda _: Document(words, "FINAL"))
    path = tmp_path / "FINAL.pdf"
    path.write_bytes(b"bulletin")
    parsed = pdf_parser.parse_pg64_pdf(path)
    loaded = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=parsed)
    load_source_warehouse(db, "cme-options", record_ids=[loaded.raw_file_id], dry_run=False)
    _, checks, reason = resolve_selected_evidence(db, get_cme_option_rows(db, report_date=parsed.trade_date))
    assert reason == "CME_TOTAL_MISMATCH"
    assert [c.status for c in checks if c.field_code == "globex_volume"] == [
        "unknown" if globex == "?" else "pass"
    ]
    assert [(c.field_code, c.expected, c.actual, c.diff) for c in checks if c.status == "fail"] == [
        ("outcry_volume", 0, 1, 1)
    ]


def test_nullable_source_capture_preserves_zero_missing_and_total_occurrences(monkeypatch,tmp_path):
    result = synthetic_parse(monkeypatch,tmp_path/"x.pdf",missing="oi_change",duplicate=10)
    evidence = result.parse_evidence
    assert result.detail_rows[0].oi_change == 0  # legacy field unchanged
    by_field = {c["field_code"]:c for c in evidence["coverage"]}
    assert (by_field["outcry_volume"]["observed_value"],by_field["outcry_volume"]["presence"]) == (0,"present")
    assert (by_field["oi_change"]["observed_value"],by_field["oi_change"]["presence"]) == (None,"missing")
    oi = [o for o in evidence["totals"] if o["field_code"] == "open_interest"]
    assert [o["occurrence_ordinal"] for o in oi] == [0,1]
    assert oi[0]["row_locator"] != oi[1]["row_locator"]
    assert pdf_parser._observed_fields([(565,"NEW")])["oi_change"] == (None,"unparsed")
    assert pdf_parser._observed_fields([(565,"UNCH")])["oi_change"] == (0,"present")
    assert pdf_parser._observed_fields([(565,"−"),(580,"2")])["oi_change"] == (None,"unparsed")
    assert pdf_parser._observed_fields([(565,"-"),(580,"-2")])["oi_change"] == (None,"ambiguous")


@pytest.mark.parametrize("missing,total,duplicate,expected",[
    (None,10,10,"pass"), (None,11,None,"fail"),
    ("oi_change",10,None,"unknown"), (None,10,11,"unknown"),
    ("open_interest",10,None,"unknown"),
])
def test_ods_to_common_loader_independently_checks_totals(db,monkeypatch,tmp_path,missing,total,duplicate,expected):
    parsed, result = ingest(db,monkeypatch,tmp_path,missing=missing,total=total,duplicate=duplicate)
    db.commit()
    loaded = load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
    db.commit()
    assert loaded["rejected"] == (1 if missing == "open_interest" else 0)
    assert guard(db).status == ("pending" if expected == "pass" else "blocked")
    assert guard(db).status != "ready"
    if parsed.detail_rows:
        selected = get_cme_option_rows(db,report_date="2026-10-22")
        binding, checks, reason = resolve_selected_evidence(db,selected)
        assert binding is not None
        assert expected in {c.status for c in checks}
        assert (reason is None) == (expected == "pass")
    assert db.scalar(select(func.count()).select_from(CmeTotalObservation)) == len(parsed.parse_evidence["totals"])


def test_repeated_receipt_preserves_ready_generation_and_exact_binding(db,monkeypatch,tmp_path):
    _,result = ingest(db,monkeypatch,tmp_path)
    db.commit()
    load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
    db.commit()
    source = guard(db)
    generation, fingerprint, receipt = source.source_generation,source.selected_fingerprint,source.selected_receipt_id
    source.status = "ready"  # simulate separately authorized publication
    db.commit()
    loaded = load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
    db.commit()
    assert loaded["inserted"] == 0 and loaded["skipped"] == 1
    assert (guard(db).source_generation,guard(db).selected_fingerprint,guard(db).status) == (generation,fingerprint,"ready")
    assert guard(db).selected_receipt_id != receipt
    selected = get_cme_option_rows(db,report_date="2026-10-22")
    binding,checks,reason = resolve_selected_evidence(db,selected)
    assert binding is not None and len(checks) == 5 and reason is None


def test_actual_selected_final_never_binds_current_prelim(db,monkeypatch,tmp_path):
    _,final = ingest(db,monkeypatch,tmp_path)
    db.commit()
    load_source_warehouse(db,"cme-options",record_ids=[final.raw_file_id],dry_run=False)
    db.commit()
    original_generation = guard(db).source_generation
    _,prelim = ingest(db,monkeypatch,tmp_path,phase="PRELIMINARY",total=999)
    db.commit()
    load_source_warehouse(db,"cme-options",record_ids=[prelim.raw_file_id],dry_run=False)
    db.commit()
    selected = get_cme_option_rows(db,report_date="2026-10-22")
    assert {r.version_type for r in selected} == {"FINAL"}
    binding,checks,reason = resolve_selected_evidence(db,selected)
    assert binding is not None and reason is None and all(c.status == "pass" for c in checks)
    assert guard(db).source_generation == original_generation


def test_empty_reparse_and_bad_receipt_block_without_new_facts(db,monkeypatch,tmp_path):
    _,result = ingest(db,monkeypatch,tmp_path)
    db.commit()
    load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
    db.commit()
    first = guard(db).source_generation
    parsed = synthetic_parse(monkeypatch,tmp_path/"FINAL.pdf",empty=True)
    ingest_cme_parse_result(db,raw_pdf_path=tmp_path/"FINAL.pdf",parse_result=parsed)
    # ODS still has legacy normalized rows; the new immutable empty edition
    # cannot be paired with those old rows to manufacture coverage.
    db.commit()
    load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
    db.commit()
    assert guard(db).status == "blocked" and guard(db).source_generation > first


def test_same_raw_corrected_and_reverted_edition_preserves_real_knowledge_time(db,monkeypatch,tmp_path):
    from database.models.warehouse_sources import CmeOptionFact
    for actual in (10,12,10):
        _,result = ingest(db,monkeypatch,tmp_path,actual=actual,total=actual)
        db.commit()
        load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
        db.commit()
        selected = get_cme_option_rows(db,report_date="2026-10-22")
        assert [r.open_interest for r in selected] == [actual]
        binding,checks,reason = resolve_selected_evidence(db,selected)
        assert binding is not None and reason is None and all(c.status == "pass" for c in checks)
    assert db.scalar(select(func.count()).select_from(CmeOptionFact)) == 3
    assert guard(db).source_generation == 3


def test_cme_catalog_business_failure_commits_bad_receipt_and_blocked_guard(db,monkeypatch,tmp_path):
    import apps.data_layer.collection_ingestion as collection
    _,result = ingest(db,monkeypatch,tmp_path)
    db.commit()
    def registration_failure(_session,summary,*_,**__):
        summary["raw_blocked"].append({"raw_path":"FINAL.pdf","reason":"RAW_REGISTRATION_REJECTED"})
    monkeypatch.setattr(collection,"_register_sources",registration_failure)
    summary = ingest_collection_records(db,"cme-options",record_ids=[result.raw_file_id],storage_root=tmp_path)
    db.commit()
    assert summary["rejected"] == 1 and summary["status"] == "partial"
    assert guard(db).status == "blocked"
    receipt = db.get(LoadBatch,guard(db).selected_receipt_id)
    assert receipt.status == "partial" and receipt.error_code == "DWH_CME_RAW_REGISTRATION_REJECTED"
    assert receipt.rejected == 1


def test_dry_run_never_creates_guard_unknown_scope_apply_rejected(db,monkeypatch,tmp_path):
    _,result = ingest(db,monkeypatch,tmp_path)
    db.commit()
    statements = []
    def capture(_c,_cu,statement,*_): statements.append(statement)
    event.listen(db.get_bind(),"before_cursor_execute",capture)
    try:
        load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id])
    finally:
        event.remove(db.get_bind(),"before_cursor_execute",capture)
    assert all(s.lstrip().upper().startswith("SELECT") for s in statements)
    assert guard(db) is None
    raw = CmeRawFile(source="cme",section="PG64",raw_path="unknown.pdf",sha256="f"*64,
        report_date="2026-10-22",retrieved_at=pdf_parser.datetime.now(pdf_parser.UTC),bytes=1)
    db.add(raw)
    db.commit()
    with pytest.raises(WarehouseError,match="DWH_CME_SCOPE_UNKNOWN"):
        load_source_warehouse(db,"cme-options",record_ids=[raw.id],dry_run=False)
    db.rollback()
    assert db.scalar(select(func.count()).select_from(LoadBatch)) == 0


def test_outer_rollback_undoes_guard_receipt_binding_and_facts(db,monkeypatch,tmp_path):
    _,result = ingest(db,monkeypatch,tmp_path)
    db.commit()
    loaded = load_source_warehouse(db,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
    assert loaded["inserted"] == 1 and guard(db) is not None
    db.rollback()
    assert guard(db) is None
    assert db.scalar(select(func.count()).select_from(LoadBatch)) == 0
    assert db.scalar(select(func.count()).select_from(CmeSelectedEvidenceBinding)) == 0
    assert db.scalar(select(func.count()).select_from(CmeTotalCheck)) == 0


def test_pg_loader_locks_before_savepoint_and_keeps_outer_lock(pg,monkeypatch,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    engine,_ = pg
    with Session(engine,expire_on_commit=False) as session:
        _,result = ingest(session,monkeypatch,tmp_path)
        session.commit()
    statements = []
    def record(_c,_cu,statement,*_): statements.append(statement)
    event.listen(engine,"before_cursor_execute",record)
    first = Session(engine,expire_on_commit=False)
    entered,finished = Event(),Event()
    def second():
        with Session(engine) as session:
            entered.set()
            load_source_warehouse(session,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
            session.commit()
            finished.set()
    try:
        load_source_warehouse(first,"cme-options",record_ids=[result.raw_file_id],dry_run=False)
        advisory = next(i for i,s in enumerate(statements) if "pg_advisory_xact_lock" in s)
        savepoint = next(i for i,s in enumerate(statements) if s.startswith("SAVEPOINT"))
        fact_insert = next(i for i,s in enumerate(statements) if s.startswith("INSERT INTO dwh_fact_cme_option"))
        assert advisory < savepoint < fact_insert
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(second)
            assert entered.wait(3)
            assert not finished.wait(0.2)  # nested release did not release outer lock
            first.commit()
            future.result(timeout=10)
            assert finished.is_set()
    finally:
        first.rollback()
        first.close()
        event.remove(engine,"before_cursor_execute",record)


def test_pg_backfill_and_multipage_maintenance_share_global_before_cursor(pg,monkeypatch,tmp_path,capsys):
    from scripts.backfill_data_warehouse import main
    from apps.data_layer.warehouse_maintenance import reconcile_warehouse
    from sqlalchemy.orm import sessionmaker
    engine,_ = pg
    factory = sessionmaker(engine,expire_on_commit=False)
    with factory() as session:
        _,final = ingest(session,monkeypatch,tmp_path)
        _,prelim = ingest(session,monkeypatch,tmp_path,phase="PRELIMINARY")
        session.commit()
    assert main(["--dataset","cme-options","--record-id",final.raw_file_id,"--apply"],session_factory=factory) == 0
    capsys.readouterr()
    with factory() as session:
        assert guard(session).status == "pending"
    statements = []
    def record(_c,_cu,statement,*_): statements.append(statement)
    event.listen(engine,"before_cursor_execute",record)
    try:
        with factory() as session:
            result = reconcile_warehouse(session,storage_root=tmp_path,datasets=["cme-options"],page_size=1,max_pages=3)
            session.commit()
            assert result["datasets"][0]["processed"] == 2
            assert guard(session).selected_receipt_id is not None
        advisory = next(i for i,s in enumerate(statements) if "pg_advisory_xact_lock" in s)
        cursor_lock = next(i for i,s in enumerate(statements) if "dwh_ingestion_cursor" in s and "FOR UPDATE" in s)
        assert advisory < cursor_lock
    finally:
        event.remove(engine,"before_cursor_execute",record)


def test_pg_collection_page_failure_rolls_back_receipt_and_guard(pg,monkeypatch,tmp_path):
    import apps.data_layer.collection_ingestion as collection
    engine,_ = pg
    with Session(engine,expire_on_commit=False) as session:
        _,result = ingest(session,monkeypatch,tmp_path)
        session.commit()
        def fail_registration(*_,**__):
            raise RuntimeError("synthetic raw registration failure")
        monkeypatch.setattr(collection,"_register_sources",fail_registration)
        with pytest.raises(RuntimeError,match="registration failure"):
            ingest_collection_records(session,"cme-options",record_ids=[result.raw_file_id],storage_root=tmp_path)
        session.rollback()
        assert guard(session) is None
        assert session.scalar(select(func.count()).select_from(LoadBatch)) == 0
        assert session.scalar(select(func.count()).select_from(CmeSelectedEvidenceBinding)) == 0


@pytest.mark.parametrize("mutation",["new_final","bad_receipt","new_report_date"])
def test_pg_real_loader_source_change_waits_for_frozen_generation(pg,monkeypatch,tmp_path,mutation):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4
    from apps.data_layer.cme_evidence_ingestion import lock_cme_source_writes
    from database.queries.cme_evidence import lock_source_guard
    engine,_ = pg
    with Session(engine,expire_on_commit=False) as session:
        parsed,original = ingest(session,monkeypatch,tmp_path,phase="PRELIMINARY" if mutation == "new_final" else "FINAL")
        session.commit()
        load_source_warehouse(session,"cme-options",record_ids=[original.raw_file_id],dry_run=False)
        session.commit()
        guard(session).status = "ready"
        session.commit()
        initial = guard(session).source_generation
        if mutation == "new_final":
            _,revised = ingest(session,monkeypatch,tmp_path,phase="FINAL")
            raw_id = revised.raw_file_id
        elif mutation == "bad_receipt":
            # A supported legacy reparse can produce failed source quality;
            # it must not leave the previously published FINAL effective.
            failed = replace(parsed,status="UNKNOWN",notes={},parse_evidence=None)
            revised = ingest_cme_parse_result(session,raw_pdf_path=tmp_path/"FINAL.pdf",parse_result=failed)
            raw_id = revised.raw_file_id
        else:
            # A later report_date for the same trade scope is deliberately an
            # invalid ODS identity under the current ETL contract. Even its
            # rejected zero-fact receipt must use the existing scope lock.
            raw_id = str(uuid4())
            session.add(CmeRawFile(id=raw_id,source="cme_daily_bulletin",section="PG64",raw_path="raw/revision.pdf",
                sha256="e"*64,report_date="2026-10-23",bytes=1,retrieved_at=datetime.now(UTC)+timedelta(seconds=1)))
            session.flush()
            session.add(CmeParseRun(raw_file_id=raw_id,status="FINAL",notes_json="{}",detail_rows_count=1,summary_rows_count=0))
            session.add(CmeOptionRow(raw_file_id=raw_id,product_code="OG",trade_date="2026-10-22",report_date="2026-10-23",
                version_type="FINAL",expiry="NOV26",strike=4500,option_type="CALL",open_interest=10,oi_change=-2))
        session.commit()
    frozen = Session(engine,expire_on_commit=False)
    entered,done = Event(),Event()
    def apply_revision():
        with Session(engine) as session:
            entered.set()
            result = load_source_warehouse(session,"cme-options",record_ids=[raw_id],dry_run=False)
            session.commit()
            done.set()
            return result
    try:
        lock_cme_source_writes(frozen)
        current = lock_source_guard(frozen,product_code="OG",trade_date=date(2026,10,22))
        assert current.source_generation == initial and current.status == "ready"
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(apply_revision)
            assert entered.wait(3) and not done.wait(0.2)
            frozen.commit()
            result = future.result(timeout=15)
        with Session(engine) as session:
            current = guard(session)
            assert current.source_generation > initial
            assert current.status == ("pending" if mutation == "new_final" else "blocked")
            assert session.scalar(select(func.count()).select_from(CmeSourceSelectionGuard)) == 1
            if mutation == "new_report_date":
                assert result["inserted"] == 0 and result["rejected"] == 1
                assert current.selected_report_date == date(2026,10,23)
    finally:
        frozen.rollback()
        frozen.close()


@pytest.mark.parametrize("phase", ["PRELIMINARY", "FINAL"])
def test_reparse_v3_volume_evidence_for_same_bulletin(db, monkeypatch, tmp_path, phase):
    """Reproduce receipt 463469's APR27 CALL failure on a small edition with the same totals."""
    from copy import deepcopy

    path = tmp_path / "PG64.pdf"
    path.write_bytes(b"immutable test bulletin")
    words = [
        (10, 130, "OG"), (30, 130, "CALL"), (10, 150, "APR27"),
        (18, 170, "3000"), (460, 170, "----"), (490, 170, "----"), (520, 170, "----"),
        (545, 170, "55"), (580, 170, "UNCH"),
        (18, 180, "4000"), (460, 180, "----"), (490, 180, "1640"), (520, 180, "350"),
        (545, 180, "60597"), (565, 180, "+"), (580, 180, "1150"),
        (18, 200, "TOTAL"), (490, 200, "1640"), (520, 200, "350"),
        (545, 200, "60652"), (565, 200, "+"), (580, 200, "1150"),
    ]
    bulletin = Document(words, phase)
    bulletin.pages[0].get_text = lambda kind: f"Fri, Dec 04, 2026 {phase} BULLETIN #1"
    monkeypatch.setattr(pdf_parser.fitz, "open", lambda _: bulletin)
    parsed = pdf_parser.parse_pg64_pdf(path)
    assert parsed.trade_date == "2026-12-04"
    legacy = deepcopy(parsed)
    evidence = legacy.parse_evidence
    evidence["parser_version"] = "pg64-presence.v3"
    for cell in evidence["coverage"]:
        if cell["field_code"].endswith("_volume") and cell["observed_value"] == 0:
            cell.update(presence="unparsed", observed_value=None)
    for total in evidence["totals"]:
        if total["field_code"] == "outcry_volume":
            total.update(presence="missing", observed_value=None, reason="source_missing")
    fingerprint = pdf_parser.evidence_edition_fingerprint(evidence, legacy.detail_rows)
    evidence["edition_fingerprint"] = legacy.notes["parse_evidence_edition"] = fingerprint

    def load(result):
        ingest = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=result)
        load_source_warehouse(db, "cme-options", record_ids=[ingest.raw_file_id], dry_run=False)
        db.commit()
        selected = get_cme_option_rows(db, report_date=result.trade_date)
        return resolve_selected_evidence(db, selected)

    old, checks, reason = load(legacy)
    assert reason == "CME_TOTAL_UNKNOWN"
    assert {c.field_code for c in checks if c.status == "unknown"} == {
        "globex_volume", "outcry_volume", "pnt_volume",
    }
    corrected, checks, reason = load(parsed)
    decoded = db.scalars(select(CmeTotalObservation).where(
        CmeTotalObservation.evidence_id == corrected.evidence_id,
        CmeTotalObservation.field_code == "outcry_volume",
    )).one()
    assert (decoded.observed_value, decoded.reason) == (0, "pg64_omitted_zero_volume")
    assert reason is None and all(c.status == "pass" for c in checks)
    assert {c.field_code: c.actual for c in checks} == {
        "outcry_volume": 0, "globex_volume": 1640, "pnt_volume": 350,
        "open_interest": 60652, "oi_change": 1150,
    }
    assert corrected.evidence_id != old.evidence_id
    assert db.scalar(select(func.count()).select_from(CmeTotalCheck).where(
        CmeTotalCheck.binding_id == old.id, CmeTotalCheck.status == "unknown",
    )) == 3
