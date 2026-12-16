"""Disposable PG: GET is bounded SELECT/hash/decode, never calculation or files."""
from dataclasses import replace
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_results import CmeResultVersion
from database.models.cme_serving import CmeServingDocument
from database.queries.cme_document_identity import identity_matches
from database.queries.cme_publication import (
    HeadExpectation, begin_attempt, confirm_publication_visibility, finish_attempt,
    freeze_head_expectations, head_key_for_result, publish_page, publish_structure, transition_publication,
)
from database.queries.cme_readmodel import CmeReadModelUnavailable, list_cme_published_dates, read_cme_published_document
from database.queries.cme_serving import DOCUMENT_TEMPLATE_VERSION, put_serving_document
from tests.database.test_cme_evidence_foundation import TRADE, pg as evidence_pg
from tests.database.test_cme_publication import clone_structure, materialize, result_header

pg = evidence_pg


def publish(engine, *, documents=True, confirm=True):
    with Session(engine, expire_on_commit=False) as db, db.begin():
        structure, variants, sources = materialize(db)
        page = publish_page(db,structure_result_id=structure.id,decision_result_ids=[v.id for v in variants],
                            source_expectations=sources,request_key="reader-page")
        gold = publish_structure(db,result_id=structure.id,source_expectations=sources,request_key="reader-gold")
        attempt = begin_attempt(db,key=head_key_for_result(structure),producer="reader-fixture",
                                request_key="reader-attempt",run_id="run-current")
        finish_attempt(db,attempt_id=attempt.id,status="succeeded",result_id=structure.id)
        if documents:
            documents_for(db,structure,variants)
    events = [*page,gold]
    if confirm:
        for entry in events:
            confirm_publication_visibility(engine,event_id=entry.id)
    return structure,variants,sources,events


def documents_for(db,structure,variants,*,template_version=DOCUMENT_TEMPLATE_VERSION):
    for kind,body in (('snapshot',json.dumps(dict(source='prepared',value=1.25,
                          trade_date=structure.trade_date.isoformat(),snapshot_id=structure.id,
                          data_source=dict(product=structure.product_code,status=structure.source_phase)))),
                      ('markdown','# Prepared CME\n'), ('html','<main>Prepared CME</main>'),
                      ('visual_json',json.dumps(dict(source='prepared-visual',version='cme_options_visual_report.v1',
                          trade_date=structure.trade_date.isoformat(),product=structure.product_code,
                          data_source_status=structure.source_phase,
                          **(dict(snapshot_id=structure.id) if template_version == DOCUMENT_TEMPLATE_VERSION else {}))))):
        put_serving_document(db,result_id=structure.id,kind=kind,body_text=body,template_version=template_version)
    for variant in variants:
        put_serving_document(db,result_id=variant.id,kind="decision",
            template_version=template_version,body_text=json.dumps(dict(schema_version='cme_options_decision.v1',
                data_quality=dict(cme_status=variant.source_phase),meta=dict(product=variant.product_code,
                current_trade_date=variant.trade_date.isoformat(),
                structure_result_id=structure.id,input_snapshot_ids=[structure.id],result_id=variant.id,
                lookback_days=variant.lookback_days))))


def read(db, **kwargs):
    return read_cme_published_document(db,**(dict(kind="snapshot",trade_date=TRADE)|kwargs))


def capture(engine,callback):
    statements=[]
    def collect(_c,_u,sql,params,*_):
        statements.append((sql,params))
    event.listen(engine,"before_cursor_execute",collect)
    try:
        value=callback()
    finally:
        event.remove(engine,"before_cursor_execute",collect)
    return value,statements


def test_empty_schema_and_invalid_inputs_do_not_create_or_flush():
    engine=create_engine("sqlite://")
    with Session(engine) as db:
        pending=result_header()
        db.add(pending)
        view,sql=capture(engine,lambda:read(db))
        assert view.status == "blocked" and view.reason == "schema_not_ready"
        assert pending in db.new
        with pytest.raises(CmeReadModelUnavailable) as error:
            list_cme_published_dates(db)
        assert error.value.reason == "schema_not_ready"
        assert db.scalar(text("SELECT 1")) == 1
        assert all(query.lstrip().upper().startswith("SELECT") for query,_ in sql)
        for kwargs in (dict(kind="unknown"),dict(audience="file"),dict(lookback_days=0),
                       dict(lookback_days=True),dict(kind="decision",audience="gold_input"),
                       dict(now=datetime(2026,10,25)),dict(run_id="")):
            with pytest.raises(ValueError):
                read(db,**kwargs)
    engine.dispose()


def test_page_reads_all_prepared_formats_in_bounded_selects_without_files_math_or_writes(pg,monkeypatch):
    engine,_=pg
    structure,variants,_sources,_events=publish(engine)
    def forbidden(*_,**__):
        raise AssertionError("read path tried to calculate or read a file")
    import apps.analysis.options.persistence as persistence
    import apps.analysis.options.snapshot as snapshot
    monkeypatch.setattr(persistence,"get_structure_result",forbidden)
    monkeypatch.setattr(persistence,"get_decision_result",forbidden)
    monkeypatch.setattr(snapshot,"build_options_snapshot",forbidden)
    monkeypatch.setattr(snapshot,"snapshot_to_dict",forbidden)
    monkeypatch.setattr(Path,"read_bytes",forbidden)
    monkeypatch.setattr(Path,"read_text",forbidden)
    with Session(engine,expire_on_commit=False) as db:
        pending=result_header()
        db.add(pending)
        for kind in ("snapshot","decision","markdown","html","visual_json"):
            view,sql=capture(engine,lambda:read(db,kind=kind,lookback_days=5))
            assert view.status == "available" and view.reason is None
            assert view.result_id == (variants[4].id if kind == "decision" else structure.id)
            assert view.structure_result_id == structure.id and view.trade_date == TRADE
            assert view.run_id == "run-current" and view.generated_at.tzinfo is not None
            assert len(view.content_hash) == 64
            assert isinstance(view.content,dict if kind in {"snapshot","decision","visual_json"} else str)
            assert pending in db.new
            # The first read checks the schema. The same engine reuses that proof.
            assert len(sql) == (3 if kind == "snapshot" else 2)
            assert "cme_publication_head" in sql[-2][0]
            assert "cme_serving_document" in sql[-1][0]
            assert sum("JOIN cme_result_version" in query for query,_ in sql) == 1
            assert all(query.lstrip().upper().startswith("SELECT") for query,_ in sql)
            assert not any(table in query for query,_ in sql for table in (
                "dwh_fact_cme_option", "cme_option_rows", "cme_result_structure", "cme_result_input"))
        latest,sql=capture(engine,lambda:read_cme_published_document(db,kind="snapshot",now=datetime.combine(TRADE,datetime.min.time(),tzinfo=UTC)))
        assert latest.result_id == structure.id and len(sql) == 2
        assert sum("JOIN cme_result_version" in query for query,_ in sql) == 1


def test_default_thirty_calendar_dates_sql_bounds_explicit_history_and_newest_barrier(pg):
    engine,_=pg
    structure,_variants,sources,_events=publish(engine)
    boundary=datetime.combine(TRADE+timedelta(days=29),datetime.min.time(),tzinfo=UTC)
    with Session(engine) as db:
        assert read_cme_published_document(db,kind="snapshot",now=boundary).result_id == structure.id
        after=boundary+timedelta(days=1)
        view,sql=capture(engine,lambda:read_cme_published_document(db,kind="snapshot",now=after))
        assert view.status == "missing" and view.trade_date is None
        assert len(sql) == 1 and "cme_serving_document" not in sql[0][0]
        assert "business_date >=" in sql[-1][0] and "business_date <=" in sql[-1][0]
        assert read(db,now=after).result_id == structure.id
        assert list_cme_published_dates(db,now=boundary) == [TRADE.isoformat()]
        assert list_cme_published_dates(db,now=after) == []
        assert list_cme_published_dates(db,now=after,start=TRADE,end=TRADE) == [TRADE.isoformat()]
    new_key=replace(head_key_for_result(structure),business_date=TRADE+timedelta(days=1))
    with Session(engine) as db,db.begin():
        transition_publication(db,key=new_key,action="block",source_expectations=sources,
            request_key="latest-date-barrier",expectation=HeadExpectation(),reason="bad newer bulletin")
    with Session(engine) as db:
        latest=read_cme_published_document(db,kind="snapshot",now=boundary)
        assert latest.status == "blocked" and latest.reason == "active_barrier"
        assert latest.trade_date == new_key.business_date and latest.content is None
        assert list_cme_published_dates(db,now=boundary) == [new_key.business_date.isoformat(),TRADE.isoformat()]
        assert read(db).result_id == structure.id


def test_page_twentieth_barrier_does_not_replace_independent_gold_and_guards_refresh(pg):
    engine,_=pg
    structure,variants,sources,_events=publish(engine)
    with Session(engine,expire_on_commit=False) as reader:
        assert read(reader).status == "available"
        cached=reader.get(CmeSourceSelectionGuard,("OG",TRADE))
        with Session(engine) as db,db.begin():
            key=head_key_for_result(variants[-1])
            transition_publication(db,key=key,action="revoke",
                source_expectations=sources,request_key="twentieth-barrier",
                expectation=freeze_head_expectations(db,[key])[key],result_id=variants[-1].id,
                reason="manual reject")
        assert read(reader).status == "blocked"
        assert read(reader,audience="gold_input").result_id == structure.id
        with Session(engine) as db,db.begin():
            guard=db.get(CmeSourceSelectionGuard,("OG",TRADE))
            guard.status="pending"
        assert cached.status == "ready"
        rejected=read(reader,audience="gold_input")
        assert rejected.status == "blocked" and rejected.reason == "source_not_ready"
        assert cached.status == "pending"
        cached_result=reader.get(CmeResultVersion,structure.id)
        with Session(engine) as db,db.begin():
            db.get(CmeSourceSelectionGuard,("OG",TRADE)).status="ready"
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE cme_result_version DISABLE TRIGGER USER"))
            connection.execute(text("UPDATE cme_result_version SET quality_status='unknown' WHERE id=:id"),
                               {"id":structure.id})
            connection.execute(text("ALTER TABLE cme_result_version ENABLE TRIGGER USER"))
        assert cached_result.quality_status == "pass"
        assert read(reader,audience="gold_input").reason == "result_quality_blocked"


def test_gold_pit_requires_visibility_and_document_generation_and_no_missing_fallback(pg):
    engine,_=pg
    structure,variants,_sources,events=publish(engine,documents=False,confirm=False)
    with Session(engine) as db:
        assert read(db,audience="gold_input").reason == "document_not_ready"
        pit=read(db,audience="gold_input",published_as_of=datetime.now(UTC))
        assert pit.status == "blocked" and pit.reason == "publication_time_unproven"
    for entry in events:
        confirm_publication_visibility(engine,event_id=entry.id)
    before_projection=datetime.now(UTC)
    with Session(engine) as db,db.begin():
        documents_for(db,structure,variants)
    with Session(engine) as db:
        late=read(db,audience="gold_input",published_as_of=before_projection)
        assert late.status == "blocked" and late.reason == "publication_time_unproven"
        assert read(db,audience="gold_input",published_as_of=datetime.now(UTC)).status == "available"
        missing=read(db,audience="gold_input",trade_date=TRADE-timedelta(days=1))
        assert missing.status == "missing" and missing.reason == "publication_missing"
    proven_cutoff=datetime.now(UTC)
    with Session(engine) as db,db.begin():
        guard=db.get(CmeSourceSelectionGuard,("OG",TRADE))
        guard.source_generation+=1
        guard.selected_fingerprint="b"*64
        guard.status="blocked"
        guard.reason="new rejected bulletin"
    with Session(engine) as db:
        assert read(db,audience="gold_input").reason == "source_changed"
        assert read(db,audience="gold_input",published_as_of=proven_cutoff).reason == "publication_time_unproven"


def test_gold_barrier_does_not_borrow_or_block_the_page_bundle(pg):
    engine,_=pg
    structure,variants,sources,_events=publish(engine)
    with Session(engine) as db,db.begin():
        key=head_key_for_result(structure,audience="gold_input")
        transition_publication(db,key=key,action="revoke",source_expectations=sources,
            request_key="gold-only-barrier",expectation=freeze_head_expectations(db,[key])[key],
            result_id=structure.id,reason="Gold rejected")
    with Session(engine) as db:
        assert read(db).result_id == structure.id
        rejected=read(db,audience="gold_input")
        assert rejected.status == "blocked" and rejected.reason == "active_barrier"
    with Session(engine,expire_on_commit=False) as db,db.begin():
        other_parent=clone_structure(db,structure)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE cme_result_version DISABLE TRIGGER USER"))
        connection.execute(text("UPDATE cme_result_version SET structure_result_id=:parent WHERE id=:id"),
                           {"parent":other_parent.id,"id":variants[-1].id})
        connection.execute(text("ALTER TABLE cme_result_version ENABLE TRIGGER USER"))
    with Session(engine) as db:
        # Even requesting the structure must check an unrequested twentieth
        # decision; a plausible individual head cannot stand in for a bundle.
        assert read(db).reason == "page_bundle_unpaired"


def test_run_id_matches_current_parent_successful_attempt_and_invalid_documents_block(pg):
    engine,_=pg
    old,_old_variants,sources,_events=publish(engine)
    with Session(engine,expire_on_commit=False) as db,db.begin():
        newer=clone_structure(db,old)
        variants=[result_header(variant=day,structure_id=newer.id) for day in range(1,21)]
        db.add_all(variants)
        db.flush()
        publish_page(db,structure_result_id=newer.id,decision_result_ids=[v.id for v in variants],
                     source_expectations=sources,request_key="replacement-page")
        publish_structure(db,result_id=newer.id,source_expectations=sources,request_key="replacement-gold")
        attempt=begin_attempt(db,key=head_key_for_result(newer),producer="reader-fixture",request_key="newer",run_id="run-new")
        finish_attempt(db,attempt_id=attempt.id,status="succeeded",result_id=newer.id)
        put_serving_document(db,result_id=newer.id,kind="snapshot",body_text=json.dumps(
            dict(prepared=True,trade_date=newer.trade_date.isoformat(),snapshot_id=newer.id,
                 data_source=dict(product=newer.product_code,status=newer.source_phase))))
        put_serving_document(db,result_id=newer.id,kind="visual_json",body_text='not-json')
        put_serving_document(db,result_id=variants[0].id,kind="decision",body_text='{"unsafe":NaN}')
    with Session(engine) as db:
        assert read(db,run_id="run-current").reason == "run_not_current"
        assert read(db,run_id="run-new").result_id == newer.id
        assert read(db,kind="decision",run_id="run-new").reason == "document_not_ready"
        assert read(db,kind="decision",lookback_days=1).reason == "document_invalid"
        assert read(db,kind="visual_json").reason == "document_invalid"
    # Simulate legacy/corrupt data bypassing the new INSERT/immutability trigger
    # only in this disposable schema; the read must still verify the body hash.
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE cme_serving_document DISABLE TRIGGER cme_serving_write_once"))
        connection.execute(text("UPDATE cme_serving_document SET content_sha256=:hash WHERE result_id=:id"),
                           {"hash":"a"*64,"id":newer.id})
        connection.execute(text("ALTER TABLE cme_serving_document ENABLE TRIGGER cme_serving_write_once"))
    with Session(engine) as db:
        assert read(db).reason == "document_hash_mismatch"


def test_missing_additive_migration_returns_not_ready_without_failed_transaction(pg):
    engine,config=pg
    command.downgrade(config,"20261024_0015")
    with Session(engine) as db:
        view,statements=capture(engine,lambda:read(db))
        assert view.status == "blocked" and view.reason == "schema_not_ready"
        assert db.scalar(select(text("1"))) == 1
        assert all(query.lstrip().upper().startswith("SELECT") for query,_ in statements)
        with pytest.raises(CmeReadModelUnavailable) as error:
            list_cme_published_dates(db)
        assert error.value.reason == "schema_not_ready"
        assert db.scalar(text("SELECT 1")) == 1


def identity_body(kind,structure,decision):
    if kind == 'snapshot':
        return dict(trade_date=structure.trade_date.isoformat(),snapshot_id=structure.id,
                    data_source=dict(product=structure.product_code,status=structure.source_phase))
    if kind == 'decision':
        return dict(schema_version='cme_options_decision.v1',data_quality=dict(cme_status=decision.source_phase),
            meta=dict(product=decision.product_code,
            current_trade_date=decision.trade_date.isoformat(),structure_result_id=structure.id,
            result_id=decision.id,input_snapshot_ids=[structure.id],lookback_days=decision.lookback_days))
    return dict(version='cme_options_visual_report.v1',trade_date=structure.trade_date.isoformat(),
                product=structure.product_code,snapshot_id=structure.id,data_source_status=structure.source_phase)


def identity_mutations(kind,body):
    if kind == 'snapshot':
        paths = [('trade_date',),('snapshot_id',),('data_source','product'),('data_source','status')]
    elif kind == 'decision':
        paths = [('schema_version',),('data_quality','cme_status'),*[('meta',key) for key in (
            'product','current_trade_date','structure_result_id','result_id','input_snapshot_ids','lookback_days')]]
    else:
        paths = [('version',),('trade_date',),('product',),('snapshot_id',),('data_source_status',)]
    for path in paths:
        for remove in (True,False):
            changed = deepcopy(body)
            owner = changed if len(path) == 1 else changed[path[0]]
            if remove:
                owner.pop(path[-1])
            else:
                owner[path[-1]] = {'input_snapshot_ids':['wrong-parent'],'lookback_days':20}.get(path[-1],'wrong-identity')
            yield changed
    if kind == 'decision':
        for value in ([],[body['meta']['structure_result_id']]*2,body['meta']['structure_result_id']):
            changed = deepcopy(body)
            changed['meta']['input_snapshot_ids'] = value
            yield changed
        for value in (True,float(body['meta']['lookback_days'])):
            changed = deepcopy(body)
            changed['meta']['lookback_days'] = value
            yield changed


@pytest.mark.parametrize('kind',['snapshot','decision','visual_json'])
def test_pure_identity_contract_rejects_missing_or_changed_fields_without_mutation(kind):
    structure = result_header()
    decision = result_header(variant=5,structure_id=structure.id)
    result = decision if kind == 'decision' else structure
    body = identity_body(kind,structure,decision)
    original = deepcopy(body)
    assert identity_matches(body,kind=kind,result=result,structure=structure)
    for changed in identity_mutations(kind,body):
        assert not identity_matches(changed,kind=kind,result=result,structure=structure)
    assert body == original
    assert not identity_matches(body,kind=kind,result=result,structure=result_header())


def test_legal_hash_but_wrong_body_identity_blocks_page_gold_and_pit_without_fallback(pg):
    engine,_ = pg
    structure,variants,_sources,_events = publish(engine)
    # Corrupt only this disposable schema to exercise historical/imported bad
    # projections whose self-consistent hashes alone cannot prove identity.
    for kind in ('snapshot','decision','visual_json'):
        result = variants[4] if kind == 'decision' else structure
        with Session(engine) as db:
            document = db.scalar(select(CmeServingDocument).where(CmeServingDocument.result_id == result.id,
                CmeServingDocument.kind == kind,CmeServingDocument.template_version == DOCUMENT_TEMPLATE_VERSION))
            document_id, original = document.id, document.body_text
        for changed in identity_mutations(kind,json.loads(original)):
            body = json.dumps(changed)
            digest = sha256(body.encode()).hexdigest()
            with engine.begin() as connection:
                connection.execute(text('ALTER TABLE cme_serving_document DISABLE TRIGGER cme_serving_write_once'))
                connection.execute(text('UPDATE cme_serving_document SET body_text=:body,content_sha256=:digest WHERE id=:id'),
                    dict(body=body,digest=digest,id=document_id))
                connection.execute(text('ALTER TABLE cme_serving_document ENABLE TRIGGER cme_serving_write_once'))
            audiences = ('page',) if kind == 'decision' else ('page','gold_input')
            with Session(engine) as db:
                for audience in audiences:
                    for cutoff in (None,datetime.now(UTC)):
                        view,sql = capture(engine,lambda:read_cme_published_document(db,kind=kind,audience=audience,
                            lookback_days=5,now=datetime.combine(TRADE,datetime.min.time(),tzinfo=UTC),
                            trade_date=TRADE, published_as_of=cutoff))
                        assert view.status == 'blocked' and view.reason == 'document_identity_mismatch'
                        assert view.content is None and view.trade_date == TRADE and view.result_id == result.id
                        assert all(query.lstrip().upper().startswith('SELECT') for query,_ in sql)
                        assert not any('dwh_fact_cme_option' in query for query,_ in sql)
        with engine.begin() as connection:
            connection.execute(text('ALTER TABLE cme_serving_document DISABLE TRIGGER cme_serving_write_once'))
            connection.execute(text('UPDATE cme_serving_document SET body_text=:body,content_sha256=:digest WHERE id=:id'),
                dict(body=original,digest=sha256(original.encode()).hexdigest(),id=document_id))
            connection.execute(text('ALTER TABLE cme_serving_document ENABLE TRIGGER cme_serving_write_once'))
    with Session(engine) as db:
        assert read(db).status == read(db,audience='gold_input').status == 'available'


def test_old_template_does_not_supply_a_missing_current_projection(pg):
    engine,_ = pg
    structure,variants,_sources,_events = publish(engine,documents=False)
    legacy_template = 'cme-serving.v1'
    assert DOCUMENT_TEMPLATE_VERSION != legacy_template
    with Session(engine) as db,db.begin():
        documents_for(db,structure,variants,template_version=legacy_template)
    with Session(engine) as db:
        for audience in ('page','gold_input'):
            view = read(db,audience=audience)
            assert view.status == 'blocked' and view.reason == 'document_not_ready'
        assert len(list(db.scalars(select(CmeServingDocument)))) == 24
    with Session(engine) as db,db.begin():
        documents_for(db,structure,variants)
    with Session(engine) as db:
        assert read(db).status == read(db,audience='gold_input').status == 'available'
        assert len(list(db.scalars(select(CmeServingDocument)))) == 48


def test_revised_markdown_preserves_historical_document_and_snapshot(pg):
    from database.queries.cme_serving import MARKDOWN_TEMPLATE_VERSION

    engine, _ = pg
    structure, _, _, _ = publish(engine)
    with Session(engine) as db:
        old = read(db, kind="markdown")
        assert old.status == "available"
        cutoff = datetime.now(UTC)
        document = put_serving_document(db, result_id=structure.id, kind="markdown",
                                        body_text="# 中文口径", template_version=MARKDOWN_TEMPLATE_VERSION)
        db.commit()
        assert document.content_sha256 != old.content_hash
        assert read(db, kind="markdown").content == "# 中文口径"
        assert read(db, kind="markdown", published_as_of=cutoff).content == old.content
        assert read(db, kind="snapshot").result_id == structure.id
