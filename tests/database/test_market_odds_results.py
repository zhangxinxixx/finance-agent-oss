"""Real migrations + isolated source catalogs. No runtime storage or credentials."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
import json
import os
from uuid import uuid4

from alembic import command
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from apps.features.market_odds.qualification import QualificationPolicy, content_hash
from database.migrations.runtime import build_alembic_config, get_repository_alembic_head
from database.models.market_odds_results import (
    MarketOddsAlias,
    MarketOddsComparison,
    MarketOddsPoint,
    MarketOddsPublication,
    MarketOddsResult,
    MarketOddsResultBase,
    MarketOddsSourceBinding,
    MarketOddsValidationFlag,
)
from database.models.raw_source import RawSourceFile, RawSourceLoad
from database.queries.market_odds_results import (
    MarketOddsInput,
    MarketOddsPersistenceError,
    SourceBinding,
    append_market_odds_attempt,
    get_latest_market_odds,
    get_market_odds_by_result_id,
    persist_market_odds_result,
    prepare_market_odds_document,
)
from tests.features.test_market_odds_qualification import NOW, point, policy, primary_set

DOMAIN_REVISION = "20261103_0031"
PARENT = "20261103_0030"
DAY = NOW.date()
TABLES = set(MarketOddsResultBase.metadata.tables)


@pytest.fixture(params=["sqlite", "postgresql"])
def store(request, tmp_path):
    admin = None
    schema = None
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'odds.sqlite'}"
        engine = create_engine(url)
        event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    else:
        supplied = os.getenv("ANALYSIS_MEMORY_POSTGRES_URL")
        if not supplied:
            pytest.skip("ANALYSIS_MEMORY_POSTGRES_URL absent; isolated PostgreSQL not run")
        base = make_url(supplied)
        if base.get_backend_name() != "postgresql" or base.host != "127.0.0.1" or base.port != 55449:
            pytest.fail("optional PostgreSQL requires explicitly authorized 127.0.0.1:55449")
        schema = f"market_odds_test_{uuid4().hex}"
        admin = create_engine(base)
        with admin.begin() as c:
            c.execute(text(f'CREATE SCHEMA "{schema}"'))
        target = base.update_query_dict({"options": f"-csearch_path={schema}"}, append=False)
        url = target.render_as_string(hide_password=False)
        engine = create_engine(target)
    config = build_alembic_config(url)
    try:
        command.upgrade(config, DOMAIN_REVISION)
        yield engine, config
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as c:
                c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            admin.dispose()


def bundle(**updates):
    values = dict(
        business_date=DAY,
        parse_id="parse-exact",
        result_version="1",
        parser_version="parser.v1",
        article_id="article:20261103",
        feature_id="feature:exact",
        parser_run_id="run:exact",
        report_id="report:exact",
        published_at=NOW - timedelta(hours=2),
        generated_at=NOW,
        points=(point(),),
        source_bindings=(
            SourceBinding(
                binding_id="history",
                record_kind="unregistered",
                source_key="jin10",
                source_url="https://example.test/article",
                locator="/article",
            ),
        ),
        policy=QualificationPolicy(version="not_configured"),
    )
    values.update(updates)
    return MarketOddsInput(**values)


def save(db, value=None, request="request-1", requested=NOW, **kwargs):
    return persist_market_odds_result(
        db, bundle=value or bundle(), request_id=request, requested_at=requested, **kwargs
    )


def register(db, *, binding="raw", key="jin10", role="report", tag="one", kind="raw_file"):
    raw_id = str(uuid4())
    digest = content_hash(tag)
    url = f"https://example.test/{key}/{tag}"
    db.add(
        RawSourceFile(
            id=raw_id,
            storage_root="isolated-test",
            raw_path=f"raw/{tag}.json",
            sha256=digest,
            byte_size=1,
            source_key=key,
            source_url=url,
            collected_at=NOW,
            state="registered",
            producer_run_id="source-run",
        )
    )
    db.flush()
    record_id = raw_id
    if kind == "raw_load":
        record_id = str(uuid4())
        dataset = {
            "primary_quote": "external_market_odds_quotes",
            "qualification_rule": "external_market_odds_rules",
        }.get(role, "news")
        db.add(
            RawSourceLoad(
                id=record_id,
                raw_file_id=raw_id,
                dataset=dataset,
                expected_records=1,
                loaded_records=1,
                rejected_records=0,
                status="completed",
                completed_at=NOW,
            )
        )
        db.flush()
    return SourceBinding(
        binding_id=binding,
        record_kind=kind,
        record_id=record_id,
        raw_file_id=raw_id if kind == "raw_load" else None,
        sha256=digest,
        source_key=key,
        source_url=url,
        locator="/payload",
        role=role,
    )


def primary_bundle(db, tag="one", at=NOW, **updates):
    sources = (
        register(db, binding="quote", key="test_platform", role="primary_quote", tag=f"quote-{tag}", kind="raw_load"),
        register(
            db, binding="rule", key="test_platform", role="qualification_rule", tag=f"rule-{tag}", kind="raw_load"
        ),
    )
    return bundle(
        parse_id=f"parse-{tag}",
        generated_at=at,
        points=primary_set(at),
        source_bindings=sources,
        policy=policy(),
        **updates,
    )


def view(db):
    return get_latest_market_odds(db, business_date=DAY)


def test_computation_cutoff_defaults_to_parse_but_is_independent():
    b = bundle()
    assert b.computed_at == b.generated_at == NOW
    later = bundle(computed_at=NOW + timedelta(days=1))
    assert later.computed_at > later.generated_at and later.generated_at == NOW
    for invalid in (NOW - timedelta(microseconds=1), NOW.replace(tzinfo=None)):
        with pytest.raises(ValueError):
            bundle(computed_at=invalid)
    for updates in (
        {"panel_count": 2},
        {"panel_count": True},
        {"panel_count": -1},
        {"source_verification_status": "verified"},
    ):
        with pytest.raises(ValueError):
            bundle(**updates)


def test_availability_snapshots_cannot_be_naive_or_attached_to_unregistered_history():
    source = bundle().source_bindings[0]
    for field in ("raw_file_collected_at", "raw_load_completed_at", "news_fact_fetched_at"):
        with pytest.raises(ValueError, match="availability snapshot"):
            SourceBinding.model_validate({**source.model_dump(), field: NOW})
    with pytest.raises(ValueError, match="aware_timestamp_required"):
        SourceBinding(
            binding_id="raw",
            record_kind="raw_file",
            record_id="exact",
            sha256="a" * 64,
            source_key="test",
            locator="/payload",
            raw_file_collected_at=NOW.replace(tzinfo=None),
        )


def test_real_chain_metadata_immutable_triggers_and_empty_roundtrip(store):
    engine, config = store
    script = ScriptDirectory.from_config(config)
    assert script.get_current_head() == get_repository_alembic_head()
    assert script.get_revision(DOMAIN_REVISION).down_revision == PARENT
    inspector = inspect(engine)
    for name, table in MarketOddsResultBase.metadata.tables.items():
        assert {c["name"] for c in inspector.get_columns(name)} == set(table.columns.keys())
    with engine.connect() as c:
        if engine.dialect.name == "sqlite":
            guards = (
                c.execute(text("SELECT tbl_name FROM sqlite_master WHERE type='trigger' AND name LIKE 'market_odds_%'"))
                .scalars()
                .all()
            )
            assert len(guards) == 2 * len(TABLES) and set(guards) == TABLES
        else:
            guards = (
                c.execute(
                    text(
                        "SELECT event_object_table FROM information_schema.triggers WHERE trigger_schema=current_schema() AND event_object_table LIKE 'market_odds_%'"
                    )
                )
                .scalars()
                .all()
            )
            assert len(guards) == 2 * len(TABLES) and set(guards) == TABLES
    before = set(inspector.get_table_names())
    command.downgrade(config, PARENT)
    assert set(inspect(engine).get_table_names()) == before - TABLES
    command.upgrade(config, DOMAIN_REVISION)
    assert set(inspect(engine).get_table_names()) == before


def test_raw_secondary_unproven_history_and_exact_aliases(store):
    engine, _ = store
    with Session(engine) as db:
        outcome = save(db)
        db.commit()
        raw = db.get(MarketOddsPoint, (outcome.result_id, "occurrence-1"))
        assert raw.readable and raw.eligibility == "unknown" and raw.quote_observed_at is None
        assert raw.original_text == point().original_text
        source = db.get(MarketOddsSourceBinding, (outcome.result_id, "history"))
        assert source.record_id is None and source.verification == "unproven"
        assert view(db)["status"] == "available"
        for kind, value in (("report", "report:exact"), ("feature", "feature:exact"), ("parser_run", "run:exact")):
            assert (
                get_latest_market_odds(db, business_date=DAY, alias_kind=kind, alias_value=value)["status"]
                == "available"
            )
            assert (
                get_latest_market_odds(db, business_date=DAY, alias_kind=kind, alias_value=value.split(":")[-1])[
                    "status"
                ]
                == "unavailable"
            )


@pytest.mark.parametrize("kind", ["raw_file", "raw_load"])
def test_exact_registered_supply_and_replay_revalidation(store, kind):
    engine, _ = store
    with Session(engine) as db:
        source = register(db, kind=kind)
        b = bundle(source_bindings=(source,))
        first = save(db, b)
        replay = save(db, b)
        assert replay.replayed and replay.event_seq == first.event_seq
        assert len(db.scalars(select(MarketOddsResult)).all()) == 1
        raw = db.get(RawSourceFile, source.raw_file_id or source.record_id)
        raw.sha256 = "b" * 64
        db.flush()
        with pytest.raises(MarketOddsPersistenceError, match="source_file_mismatch"):
            save(db, b)


@pytest.mark.parametrize(
    "field,value",
    [
        ("record_id", "unknown"),
        ("sha256", "f" * 64),
        ("source_key", "invented"),
        ("source_url", "https://different.test"),
    ],
)
def test_source_mismatch_never_writes_partial_result(store, field, value):
    engine, _ = store
    with Session(engine) as db:
        source = register(db)
        wrong = SourceBinding.model_validate({**source.model_dump(), field: value})
        with pytest.raises(MarketOddsPersistenceError, match="source_file_mismatch"):
            save(db, bundle(source_bindings=(wrong,)))
        assert db.scalar(select(MarketOddsResult)) is None
        assert db.scalar(select(MarketOddsPublication)) is None


def test_load_must_bind_actual_completed_parent(store):
    engine, _ = store
    with Session(engine) as db:
        source = register(db, kind="raw_load")
        wrong = source.model_copy(update={"raw_file_id": "missing"})
        with pytest.raises(MarketOddsPersistenceError, match="source_load_mismatch"):
            save(db, bundle(source_bindings=(wrong,)))
        db.get(RawSourceLoad, source.record_id).status = "failed"
        db.flush()
        with pytest.raises(MarketOddsPersistenceError, match="source_load_mismatch"):
            save(db, bundle(source_bindings=(source,)))


def test_secondary_source_cannot_be_relabelled_primary(store):
    engine, _ = store
    with Session(engine) as db:
        secondary = register(db, binding="quote", role="primary_quote")
        rule = register(db, binding="rule", key="test_platform", role="qualification_rule", tag="rules")
        b = bundle(points=primary_set(), source_bindings=(secondary, rule), policy=policy())
        with pytest.raises(MarketOddsPersistenceError, match="secondary_source"):
            save(db, b)


@pytest.mark.parametrize("dedicated", [False, True])
def test_file_or_ordinary_news_load_does_not_prove_primary_fields(store, dedicated):
    engine, _ = store
    with Session(engine) as db:
        sources = (
            register(
                db,
                binding="quote",
                key="test_platform",
                role="primary_quote",
                kind="raw_load" if dedicated else "raw_file",
            ),
            register(db, binding="rule", key="test_platform", role="qualification_rule", tag="rule", kind="raw_load"),
        )
        if dedicated:
            db.get(RawSourceLoad, sources[0].record_id).dataset = "news"
            db.flush()
        result = save(db, bundle(points=primary_set(), source_bindings=sources, policy=policy()))
        assert db.get(MarketOddsPoint, (result.result_id, "yes")).eligibility == "unknown"
        assert db.scalar(select(MarketOddsComparison)) is None


def test_existing_news_fact_binding_exact_id_hash_and_no_guessed_suffix(store):
    from tests.data_layer.test_news_warehouse_context import add_fact, item

    engine, _ = store
    with Session(engine) as db:
        fact = add_fact(db, item(), with_context=False)
        source = SourceBinding(
            binding_id="fact",
            record_kind="news_fact",
            record_id=str(fact.id),
            sha256=fact.version_sha256,
            source_key=fact.source_key,
            source_url=fact.url,
            locator="/paragraphs/0",
        )
        assert save(db, bundle(source_bindings=(source,))).result_id
        for wrong in (
            source.model_copy(update={"record_id": f"news:{fact.id}"}),
            source.model_copy(update={"sha256": "c" * 64}),
        ):
            with pytest.raises(MarketOddsPersistenceError, match="exact_news_fact_id_required|source_fact_mismatch"):
                save(db, bundle(source_bindings=(wrong,)))


def test_replay_rechecks_primary_load_qualification_not_only_file_hash(store):
    engine, _ = store
    with Session(engine) as db:
        b = primary_bundle(db)
        save(db, b)
        quote_load = db.get(RawSourceLoad, b.source_bindings[0].record_id)
        quote_load.dataset = "news"
        db.flush()
        with pytest.raises(MarketOddsPersistenceError, match="replay_qualification_evidence_changed"):
            save(db, b)
        assert len(db.scalars(select(MarketOddsPublication)).all()) == 1


def test_pending_caller_source_edit_precedes_qualification_and_document(store):
    engine, _ = store
    with Session(engine) as db:
        b = primary_bundle(db)
        db.get(RawSourceLoad, b.source_bindings[0].record_id).dataset = "news"
        outcome = save(db, b)
        assert db.get(MarketOddsPoint, (outcome.result_id, "yes")).eligibility == "unknown"
        assert view(db)["status"] == "available"


def test_exact_decimal_values_survive_migrated_store_without_hash_collision(store):
    engine, _ = store
    with Session(engine) as db:
        p = point(probability="0.123456789012345678", target_numeric="999999999999999999.999999999999999999")
        one = save(db, bundle(points=(p,)))
        db.commit()
        assert db.get(MarketOddsPoint, (one.result_id, p.point_id)).probability == p.probability
        assert db.get(MarketOddsPoint, (one.result_id, p.point_id)).target_numeric == p.target_numeric
        assert view(db)["status"] == "available"
        with pytest.raises(MarketOddsPersistenceError, match="identity_content_conflict"):
            save(db, bundle(points=(point(probability="0.123456789012345679"),)))


def test_latest_bad_blocks_ready_and_older_late_completion(store):
    engine, _ = store
    with Session(engine) as db:
        save(db)
        append_market_odds_attempt(
            db,
            business_date=DAY,
            request_id="later",
            run_id="later-run",
            requested_at=NOW + timedelta(hours=2),
            status="failed",
            event_key="failure",
            reason="parse_failed",
        )
        assert view(db)["reason"] == "parse_failed"
        save(db, request="slow-earlier", requested=NOW + timedelta(hours=1))
        assert view(db)["reason"] == "parse_failed"
        append_market_odds_attempt(
            db,
            business_date=DAY,
            request_id="even-later",
            run_id="new-run",
            requested_at=NOW + timedelta(hours=3),
            status="pending",
            event_key="start",
        )
        assert view(db)["reason"] == "pending"
        assert (
            get_latest_market_odds(db, business_date=DAY, alias_kind="report", alias_value="report:exact")["status"]
            == "unavailable"
        )


def test_same_origin_event_seq_and_request_replay_conflict(store):
    engine, _ = store
    with Session(engine) as db:
        first = save(db)
        append_market_odds_attempt(
            db,
            business_date=DAY,
            request_id="other",
            run_id="other-run",
            requested_at=NOW,
            status="failed",
            event_key="failure",
            reason="same_time_later_seq",
        )
        assert view(db)["reason"] == "same_time_later_seq"
        assert save(db).event_seq == first.event_seq
        assert view(db)["reason"] == "same_time_later_seq"
        with pytest.raises(MarketOddsPersistenceError, match="request_origin_conflict"):
            save(db, requested=NOW + timedelta(minutes=1))


def test_qualified_backend_comparison_and_document_parity(store):
    engine, _ = store
    with Session(engine) as db:
        old = save(db, primary_bundle(db, "old"))
        newer = primary_bundle(db, "new", NOW + timedelta(hours=1))
        points = tuple(
            p.model_copy(update={"probability": Decimal("0.65") if p.outcome_id == "yes" else Decimal("0.35")})
            for p in newer.points
        )
        b = MarketOddsInput.model_validate(
            {
                **newer.model_dump(),
                "points": points,
                "comparisons": [
                    dict(point_id="yes", previous_result_id=old.result_id, previous_point_id="yes", change_pp="5")
                ],
            }
        )
        doc = prepare_market_odds_document(db, b)
        outcome = save(db, b, request="new", requested=NOW + timedelta(hours=1), document=doc)
        db.commit()
        adopted = db.get(MarketOddsComparison, (outcome.result_id, "yes"))
        assert adopted.change_pp == 5 and adopted.status == "adopted"
        current = view(db)
        assert current["json_document"] == doc.json_document and current["markdown_document"] == doc.markdown_document
        data = json.loads(current["json_document"])
        assert data["external_evidence"]["points"][0]["probability"] == "0.65"
        assert all(q["eligibility"] == "eligible" for q in data["qualifications"])
        assert save(db, b, request="new", requested=NOW + timedelta(hours=1)).replayed


@pytest.mark.parametrize("failure", ["fraction_delta", "different_platform", "secondary", "bad_set", "wide_spread"])
def test_unqualified_or_miscomputed_comparison_never_adopted(store, failure):
    engine, _ = store
    with Session(engine) as db:
        previous = save(db, primary_bundle(db, "old"))
        b = primary_bundle(db, "new", NOW + timedelta(hours=1))
        points = b.points
        if failure == "different_platform":
            points = tuple(p.model_copy(update={"platform_id": "other"}) for p in points)
        elif failure == "secondary":
            points = tuple(p.model_copy(update={"quote_origin": "secondary_report"}) for p in points)
        elif failure == "bad_set":
            points = (points[0], points[1].model_copy(update={"probability": Decimal("0.576")}))
        elif failure == "wide_spread":
            points = tuple(p.model_copy(update={"bid": Decimal("0.1"), "ask": Decimal("0.8")}) for p in points)
        change = "1" if failure == "fraction_delta" else "0"
        data = {
            **b.model_dump(),
            "points": points,
            "comparisons": [
                dict(point_id="yes", previous_result_id=previous.result_id, previous_point_id="yes", change_pp=change)
            ],
        }
        with pytest.raises(ValueError, match="comparison|change_pp"):
            save(db, MarketOddsInput.model_validate(data), request="new", requested=NOW + timedelta(hours=1))
        assert db.scalar(select(MarketOddsComparison)) is None
        assert len(db.scalars(select(MarketOddsResult)).all()) == 1


@pytest.mark.parametrize(
    "field", ["json_document", "markdown_document", "parent_content_hash", "template_version", "document_hash"]
)
def test_document_forgery_rejected_before_writing(store, field):
    engine, _ = store
    with Session(engine) as db:
        b = bundle()
        doc = prepare_market_odds_document(db, b).model_dump()
        doc[field] = doc[field].replace("0.6", "0.9") if field in {"json_document", "markdown_document"} else "forged"
        if field in {"json_document", "markdown_document"}:
            # A recomputed hash cannot authorize a forged typed probability.
            doc["document_hash"] = content_hash({k: v for k, v in doc.items() if k != "document_hash"})
        with pytest.raises(ValueError, match="parity|template_version"):
            save(db, b, document=doc)
        assert db.scalar(select(MarketOddsResult)) is None


def test_migrated_immutability_every_table_and_populated_refusal(store):
    engine, config = store
    with Session(engine) as db:
        old = save(db, primary_bundle(db, "old"))
        b = primary_bundle(db, "new", NOW + timedelta(hours=1))
        b = MarketOddsInput.model_validate(
            {
                **b.model_dump(),
                "points": tuple(p.model_copy(update={"validation_flags": ("source_conflict",)}) for p in b.points),
                "comparisons": [
                    dict(point_id="yes", previous_result_id=old.result_id, previous_point_id="yes", change_pp="0")
                ],
            }
        )
        save(db, b, request="new", requested=NOW + timedelta(hours=1))
        db.commit()
    for name in TABLES:
        pk = next(iter(MarketOddsResultBase.metadata.tables[name].primary_key.columns)).name
        for statement in (f'UPDATE "{name}" SET "{pk}"="{pk}"', f'DELETE FROM "{name}"'):
            with pytest.raises(IntegrityError, match="immutable"):
                with engine.begin() as c:
                    c.execute(text(statement))
    before = set(inspect(engine).get_table_names())
    with pytest.raises(RuntimeError, match="market_odds_downgrade_refused_populated"):
        command.downgrade(config, "20261103_0027")
    assert set(inspect(engine).get_table_names()) == before
    with engine.connect() as c:
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == DOMAIN_REVISION


def test_upstream_refusal_rolls_back_new_empty_revision_ddl(store):
    engine, config = store
    # A real upstream populated attempt forces refusal after 0031, 0030 and
    # 0029 have dropped their empty tables; the entire chain must be restored.
    from database.models.flow_results import FlowResultAttempt

    with Session(engine) as db:
        db.add(
            FlowResultAttempt(
                attempt_id=str(uuid4()),
                flow_kind="cot",
                semantic_key="fixture",
                publication_channel="market",
                status="failed",
                reason="isolated",
                attempted_at=NOW,
            )
        )
        db.commit()
    before = set(inspect(engine).get_table_names())
    with pytest.raises(RuntimeError, match="populated 0028"):
        command.downgrade(config, "20261103_0027")
    assert set(inspect(engine).get_table_names()) == before
    with engine.connect() as c:
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == DOMAIN_REVISION
        if engine.dialect.name == "sqlite":
            restored = c.scalar(
                text("SELECT count(*) FROM sqlite_master WHERE type='trigger' AND name LIKE 'market_odds_%'")
            )
        else:
            restored = c.scalar(
                text(
                    "SELECT count(*) FROM information_schema.triggers WHERE trigger_schema=current_schema() AND event_object_table LIKE 'market_odds_%'"
                )
            )
        assert restored == 2 * len(TABLES)
    with Session(engine) as db:
        assert save(db).event_seq > 0


def test_outer_rollback_savepoint_atomicity_and_reader_does_not_flush_or_commit(store):
    engine, _ = store
    with Session(engine) as db:
        save(db)
        transaction = db.get_transaction()
        db.add(MarketOddsAlias(result_id="not-valid", kind="report", value="pending-caller-object"))
        statements = []

        def observe(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", observe)
        try:
            assert view(db)["status"] == "available"
            assert all(s.lstrip().upper().startswith("SELECT") for s in statements)
            assert db.get_transaction() is transaction and transaction.is_active
            assert len(db.new) == 1
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        db.rollback()
    with Session(engine) as db:
        assert db.scalar(select(MarketOddsResult)) is None
        assert db.scalar(select(MarketOddsPublication)) is None
        save(db)
        b = bundle(parse_id="new-parse")
        with pytest.raises(MarketOddsPersistenceError, match="publication_replay_conflict"):
            save(db, b)
        assert len(db.scalars(select(MarketOddsResult)).all()) == 1
        assert db.get_transaction().is_active


def test_two_independent_writers_reconcile_committed_replay_and_conflict(store):
    engine, _ = store
    # Separate DB connections demonstrate persisted uniqueness, not the ORM
    # identity map. Request disorder is also tested with different origins.
    with Session(engine) as writer_one:
        first = save(writer_one)
        writer_one.commit()
    with Session(engine) as writer_two:
        replay = save(writer_two)
        assert replay.replayed and replay.result_id == first.result_id
        with pytest.raises(MarketOddsPersistenceError, match="identity_content_conflict"):
            save(writer_two, bundle(points=(point(probability="0.5"),)))


def test_optional_postgresql_concurrent_identical_insert_winner(store):
    engine, _ = store
    if engine.dialect.name != "postgresql":
        pytest.skip("simultaneous unique-winner test requires optional isolated PostgreSQL")
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, local

    ready = Barrier(2)
    thread = local()

    def before_insert(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO market_odds_result ") and not getattr(thread, "waited", False):
            thread.waited = True
            ready.wait(timeout=10)

    def writer():
        with Session(engine) as db:
            outcome = save(db)
            db.commit()
            return outcome

    event.listen(engine, "before_cursor_execute", before_insert)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(writer) for _ in range(2)]
            results = [f.result(timeout=20) for f in futures]
        assert results[0].result_id == results[1].result_id
        assert sorted(r.replayed for r in results) == [False, True]
    finally:
        event.remove(engine, "before_cursor_execute", before_insert)
    with Session(engine) as db:
        assert len(db.scalars(select(MarketOddsResult)).all()) == 1
        assert len(db.scalars(select(MarketOddsPublication)).all()) == 1


def test_stored_document_parent_hash_is_checked_on_get(store):
    engine, _ = store
    with Session(engine) as db:
        result = save(db)
        db.commit()
    # Simulate a corrupt/imported DB only by temporarily removing the document
    # UPDATE guard in this isolated fixture. The normal immutable path is tested.
    with engine.begin() as c:
        if engine.dialect.name == "sqlite":
            c.execute(text("DROP TRIGGER market_odds_document_immutable_update"))
        else:
            c.execute(text("DROP TRIGGER market_odds_document_immutable ON market_odds_document"))
        c.execute(
            text("UPDATE market_odds_document SET parent_content_hash=:hash WHERE result_id=:id"),
            {"hash": "f" * 64, "id": result.result_id},
        )
    with Session(engine) as db:
        with pytest.raises(MarketOddsPersistenceError, match="document_typed_parity"):
            view(db)


def test_get_never_requalifies_quotes_or_reads_files(store, monkeypatch):
    engine, _ = store
    with Session(engine) as db:
        save(db, primary_bundle(db))
        db.commit()

        def forbidden(*args, **kwargs):
            raise AssertionError("GET must not calculate financial values or read files")

        with monkeypatch.context() as patch:
            patch.setattr("database.queries.market_odds_results.qualify_points", forbidden)
            patch.setattr("database.queries.market_odds_results.validate_comparison", forbidden)
            patch.setattr("builtins.open", forbidden)
            assert view(db)["status"] == "available"


@pytest.mark.parametrize("field", ["collected_at", "completed_at"])
@pytest.mark.parametrize("entry", ["prepare", "persist"])
def test_registered_future_supply_cannot_become_primary_eligible(store, field, entry):
    """Core's real-migration counterexamples, including unflushed writer edits."""
    engine, _ = store
    with Session(engine) as db:
        b = primary_bundle(db)
        model = RawSourceFile if field == "collected_at" else RawSourceLoad
        for row in db.scalars(select(model)):
            setattr(row, field, NOW + timedelta(days=1))
        if entry == "prepare":
            db.flush()
        with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff"):
            if entry == "prepare":
                prepare_market_odds_document(db, b)
            else:
                save(db, b)
        assert b.generated_at == b.computed_at == NOW
        assert db.scalar(select(MarketOddsResult)) is None
        assert db.scalar(select(MarketOddsPublication)) is None


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_source_availability_exact_boundary_and_separate_computation_cutoff(store, offset):
    engine, _ = store
    with Session(engine) as db:
        b = primary_bundle(db)
        at = NOW + timedelta(microseconds=offset)
        for row in db.scalars(select(RawSourceFile)):
            row.collected_at = at
        for row in db.scalars(select(RawSourceLoad)):
            row.completed_at = at
        db.flush()
        if offset > 0:
            with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff"):
                save(db, b)
            b = MarketOddsInput.model_validate({**b.model_dump(), "computed_at": at})
        result = save(db, b)
        db.commit()
        row = db.get(MarketOddsResult, result.result_id)
        assert row.generated_at == NOW and row.computed_at == max(at, NOW)
        assert all(p.quote_observed_at == NOW for p in b.points)
        for source in b.source_bindings:
            stored = db.get(MarketOddsSourceBinding, (result.result_id, source.binding_id))
            assert stored.raw_file_collected_at == stored.raw_load_completed_at == at
            assert stored.news_fact_fetched_at is None
            frozen = json.loads(view(db)["json_document"])["external_evidence"]["source_bindings"]
            snapshot = next(s for s in frozen if s["binding_id"] == source.binding_id)
            assert stored.binding_hash == content_hash(SourceBinding.model_validate(snapshot))
        assert all(p.eligibility == "eligible" for p in db.scalars(select(MarketOddsPoint)))


def test_missing_load_completion_rejected_even_for_report_role(store):
    engine, _ = store
    with Session(engine) as db:
        source = register(db, kind="raw_load")
        db.get(RawSourceLoad, source.record_id).completed_at = None
        with pytest.raises(MarketOddsPersistenceError, match="source_availability_missing:raw_load_completed_at"):
            save(db, bundle(source_bindings=(source,)))
        assert db.scalar(select(MarketOddsResult)) is None


def test_prepare_does_not_flush_pending_availability_but_writer_does(store):
    engine, _ = store
    with Session(engine) as db:
        b = primary_bundle(db)
        raw = db.get(RawSourceFile, b.source_bindings[0].raw_file_id)
        raw.collected_at = NOW + timedelta(days=1)
        transaction = db.get_transaction()
        statements = []

        def observe(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", observe)
        try:
            doc = prepare_market_odds_document(db, b)
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        assert all(s.lstrip().upper().startswith("SELECT") for s in statements)
        assert raw in db.dirty and db.get_transaction() is transaction and transaction.is_active
        assert all(q["eligibility"] == "eligible" for q in json.loads(doc.json_document)["qualifications"])
        with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff"):
            save(db, b, document=doc)
        assert db.scalar(select(MarketOddsResult)) is None


@pytest.mark.parametrize("offset", [1, -1])
def test_replay_availability_cannot_change_original_evaluation(store, offset):
    engine, _ = store
    with Session(engine) as db:
        b = primary_bundle(db)
        result = save(db, b)
        frozen = MarketOddsInput.model_validate(json.loads(view(db)["json_document"])["external_evidence"])
        load = db.get(RawSourceLoad, b.source_bindings[0].record_id)
        load.completed_at = NOW + timedelta(seconds=offset)
        with pytest.raises(
            MarketOddsPersistenceError, match="source_available_after_cutoff|source_availability_snapshot_mismatch"
        ):
            save(db, frozen)
        assert len(db.scalars(select(MarketOddsPublication)).all()) == 1
        # An explicitly later caller cutoff is a new computation, never a replay.
        later = MarketOddsInput.model_validate({**b.model_dump(), "computed_at": NOW + timedelta(days=1)})
        with pytest.raises(MarketOddsPersistenceError, match="identity_content_conflict"):
            save(db, later)
        assert db.get(MarketOddsResult, result.result_id).computed_at == NOW


@pytest.mark.parametrize("field", ["collected_at", "completed_at"])
def test_adopted_previous_point_rechecks_its_own_cutoff_not_current_cutoff(store, field):
    engine, _ = store
    with Session(engine) as db:
        old = primary_bundle(db, "old")
        previous = save(db, old)
        current = primary_bundle(db, "new", NOW + timedelta(hours=1))
        source = old.source_bindings[0]
        row = (
            db.get(RawSourceFile, source.raw_file_id)
            if field == "collected_at"
            else db.get(RawSourceLoad, source.record_id)
        )
        setattr(row, field, NOW + timedelta(minutes=30))
        db.flush()
        current = MarketOddsInput.model_validate(
            {
                **current.model_dump(),
                "comparisons": [
                    dict(point_id="yes", previous_result_id=previous.result_id, previous_point_id="yes", change_pp="0")
                ],
            }
        )
        for action in (lambda: prepare_market_odds_document(db, current), lambda: save(db, current, request="new")):
            with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff"):
                action()
        assert db.scalar(select(MarketOddsComparison)) is None
        assert len(db.scalars(select(MarketOddsResult)).all()) == 1


def test_previous_computation_cannot_follow_current_cutoff(store):
    engine, _ = store
    with Session(engine) as db:
        old = primary_bundle(db, "old", computed_at=NOW + timedelta(hours=2))
        previous = save(db, old)
        current = primary_bundle(
            db,
            "new",
            NOW + timedelta(hours=1),
            comparisons=(
                dict(
                    point_id="yes",
                    previous_result_id=previous.result_id,
                    previous_point_id="yes",
                    change_pp="0",
                ),
            ),
        )
        with pytest.raises(MarketOddsPersistenceError, match="previous_computation_after_current_cutoff"):
            save(db, current, request="new")
        assert db.scalar(select(MarketOddsComparison)) is None


def test_comparison_cannot_upgrade_frozen_unknown_after_catalog_changes(store):
    engine, _ = store
    with Session(engine) as db:
        old = primary_bundle(db, "old")
        quote_load = db.get(RawSourceLoad, old.source_bindings[0].record_id)
        quote_load.dataset = "news"
        previous = save(db, old)
        assert db.get(MarketOddsPoint, (previous.result_id, "yes")).eligibility == "unknown"
        quote_load.dataset = "external_market_odds_quotes"
        current = primary_bundle(
            db,
            "new",
            NOW + timedelta(hours=1),
            comparisons=(
                dict(
                    point_id="yes",
                    previous_result_id=previous.result_id,
                    previous_point_id="yes",
                    change_pp="0",
                ),
            ),
        )
        with pytest.raises(MarketOddsPersistenceError, match="replay_qualification_evidence_changed"):
            save(db, current, request="new")
        assert db.scalar(select(MarketOddsComparison)) is None


def test_caller_cannot_forge_availability_snapshot(store):
    engine, _ = store
    with Session(engine) as db:
        source = register(db)
        source = SourceBinding.model_validate({**source.model_dump(), "raw_file_collected_at": NOW - timedelta(days=1)})
        with pytest.raises(MarketOddsPersistenceError, match="source_availability_snapshot_mismatch"):
            save(db, bundle(source_bindings=(source,)))


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_news_fact_availability_comes_from_fetched_at_and_rechecks_replay(store, offset):
    from tests.data_layer.test_news_warehouse_context import add_fact, item

    engine, _ = store
    with Session(engine) as db:
        at = NOW + timedelta(microseconds=offset)
        fact = add_fact(db, item(fetched_at=at.isoformat()), with_context=False)
        source = SourceBinding(
            binding_id="fact",
            record_kind="news_fact",
            record_id=str(fact.id),
            sha256=fact.version_sha256,
            source_key=fact.source_key,
            source_url=fact.url,
            locator="/paragraphs/0",
        )
        b = bundle(source_bindings=(source,))
        if offset > 0:
            with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff:news_fact_fetched_at"):
                prepare_market_odds_document(db, b)
            with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff:news_fact_fetched_at"):
                save(db, b)
            return
        saved = save(db, b)
        stored = db.get(MarketOddsSourceBinding, (saved.result_id, "fact"))
        assert stored.news_fact_fetched_at == at and stored.raw_file_collected_at is None
        fact.fetched_at = NOW + timedelta(days=1)
        with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff:news_fact_fetched_at"):
            save(db, b)


def test_raw_file_report_also_requires_collected_at_before_cutoff(store):
    engine, _ = store
    with Session(engine) as db:
        source = register(db)
        db.get(RawSourceFile, source.record_id).collected_at = NOW + timedelta(seconds=1)
        with pytest.raises(MarketOddsPersistenceError, match="source_available_after_cutoff:raw_file_collected_at"):
            save(db, bundle(source_bindings=(source,)))


@pytest.mark.parametrize("flags", [None, (), ("source_conflict", "needs_manual_review", "source_conflict")])
def test_original_display_fields_are_typed_and_preserved_in_complete_documents(store, flags):
    engine, _ = store
    with Session(engine) as db:
        p = point(outcome_label="  金价超过3000美元？\n", direction="up", validation_flags=flags)
        b = bundle(
            points=(p,),
            feature_schema_version="1.0",
            source_verification_status="conflicted",
            extraction_status="needs_review",
            panel_count=1,
        )
        doc = prepare_market_odds_document(db, b)
        saved = save(db, b, document=doc)
        db.commit()
        feature = db.get(MarketOddsResult, saved.result_id)
        assert (
            feature.feature_schema_version,
            feature.source_verification_status,
            feature.extraction_status,
            feature.panel_count,
        ) == (
            "1.0",
            "conflicted",
            "needs_review",
            1,
        )
        typed = db.get(MarketOddsPoint, (saved.result_id, p.point_id))
        assert typed.outcome_label == p.outcome_label and typed.direction == "up"
        assert typed.validation_flags_known == (flags is not None)
        children = db.scalars(select(MarketOddsValidationFlag).order_by(MarketOddsValidationFlag.ordinal)).all()
        assert tuple(c.flag for c in children) == (flags or ())
        for reader in (lambda: view(db), lambda: get_market_odds_by_result_id(db, result_id=saved.result_id)):
            result = reader()
            assert result["json_document"] == doc.json_document and result["markdown_document"] == doc.markdown_document
            payload = json.loads(result["json_document"])["external_evidence"]
            assert payload["feature_schema_version"] == "1.0" and payload["panel_count"] == 1
            assert payload["points"][0]["outcome_label"] == p.outcome_label
            assert payload["points"][0]["direction"] == "up"
            assert payload["points"][0]["validation_flags"] == (list(flags) if flags is not None else None)
        assert typed.eligibility == "unknown"


def test_missing_original_display_fields_remain_unknown(store):
    engine, _ = store
    with Session(engine) as db:
        saved = save(db)
        payload = json.loads(get_market_odds_by_result_id(db, result_id=saved.result_id)["json_document"])[
            "external_evidence"
        ]
        assert payload["feature_schema_version"] is None and payload["panel_count"] is None
        assert payload["source_verification_status"] == payload["extraction_status"] == "unknown"
        assert all(payload["points"][0][f] is None for f in ("direction", "outcome_label", "validation_flags"))


@pytest.mark.parametrize(
    "table,column",
    [
        ("market_odds_result", "feature_schema_version"),
        ("market_odds_point", "outcome_label"),
        ("market_odds_validation_flag", "flag"),
    ],
)
def test_new_display_columns_are_part_of_typed_document_parity(store, table, column):
    engine, _ = store
    with Session(engine) as db:
        result = save(
            db,
            bundle(feature_schema_version="1.0", points=(point(outcome_label="Above", validation_flags=("review",)),)),
        )
        db.commit()
    # Corruption simulation only: remove this isolated fixture's immutable guard.
    with engine.begin() as c:
        trigger = f"{table}_immutable_update" if engine.dialect.name == "sqlite" else f"{table}_immutable"
        suffix = "" if engine.dialect.name == "sqlite" else f" ON {table}"
        c.execute(text(f'DROP TRIGGER "{trigger}"{suffix}'))
        c.execute(
            text(f'UPDATE "{table}" SET "{column}"=:value WHERE result_id=:id'),
            {"value": "forged", "id": result.result_id},
        )
    with Session(engine) as db:
        for reader in (
            lambda: get_latest_market_odds(db),
            lambda: get_market_odds_by_result_id(db, result_id=result.result_id),
        ):
            with pytest.raises(MarketOddsPersistenceError, match="typed_result_hash_mismatch"):
                reader()


def test_unknown_flag_collection_cannot_hide_appended_child_rows(store):
    engine, _ = store
    with Session(engine) as db:
        result = save(db)
        db.add(
            MarketOddsValidationFlag(result_id=result.result_id, point_id="occurrence-1", ordinal=0, flag="injected")
        )
        db.flush()
        with pytest.raises(MarketOddsPersistenceError, match="typed_validation_flags_mismatch"):
            get_market_odds_by_result_id(db, result_id=result.result_id)


@pytest.mark.parametrize("status", ["failed", "pending", "unavailable"])
def test_latest_stored_business_day_and_exact_historical_identity_are_separate(store, status):
    engine, _ = store
    with Session(engine) as db:
        assert get_latest_market_odds(db)["reason"] == "not_published"
        first = save(db)
        next_day = DAY + timedelta(days=4)
        # Business day wins before request order, even with an earlier request.
        second = save(
            db,
            bundle(business_date=next_day, parse_id="later-day"),
            request="second",
            requested=NOW - timedelta(days=2),
        )
        assert get_latest_market_odds(db)["result_id"] == second.result_id
        append_market_odds_attempt(
            db,
            business_date=next_day,
            request_id="new-bad",
            run_id="new-bad",
            requested_at=NOW,
            status=status,
            event_key="bad",
            reason="blocked" if status != "pending" else None,
        )
        assert get_latest_market_odds(db)["status"] == "unavailable"
        assert get_latest_market_odds(db, alias_kind="report", alias_value="report:exact")["status"] == "unavailable"
        assert view(db)["result_id"] == first.result_id
        for result_id in (first.result_id, second.result_id):
            historical = get_market_odds_by_result_id(db, result_id=result_id)
            assert historical["status"] == "available" and historical["identity"] == "historical"
            assert historical["result_id"] == result_id and "event_seq" not in historical
        assert get_market_odds_by_result_id(db, result_id="report:exact")["reason"] == "result_not_found"
        assert get_market_odds_by_result_id(db, result_id="exact")["reason"] == "result_not_found"
        assert get_latest_market_odds(db)["status"] == "unavailable"


def test_exact_history_and_dateless_latest_are_select_only_no_qualification_or_file_access(store, monkeypatch):
    engine, _ = store
    with Session(engine) as db:
        saved = save(db, primary_bundle(db))
        db.commit()
        db.add(MarketOddsAlias(result_id="invalid", kind="report", value="unflushed"))
        transaction = db.get_transaction()
        statements = []

        def forbidden(*args, **kwargs):
            raise AssertionError("read-only DAO must not flush, commit, read files or requalify")

        def observe(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", observe)
        try:
            with monkeypatch.context() as patch:
                patch.setattr("database.queries.market_odds_results.qualify_points", forbidden)
                patch.setattr("database.queries.market_odds_results.validate_comparison", forbidden)
                patch.setattr("builtins.open", forbidden)
                patch.setattr(db, "flush", forbidden)
                patch.setattr(db, "commit", forbidden)
                assert get_latest_market_odds(db)["identity"] == "current"
                assert get_market_odds_by_result_id(db, result_id=saved.result_id)["identity"] == "historical"
                assert get_market_odds_by_result_id(db, result_id="missing")["status"] == "unavailable"
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        assert statements and all(s.lstrip().upper().startswith("SELECT") for s in statements)
        assert len(db.new) == 1 and db.get_transaction() is transaction and transaction.is_active
