#!/usr/bin/env python3
"""Opt-in isolated PostgreSQL CME migration/write/read probe; never production.

Preview: python -m tests.benchmarks.cme_persistence_probe --url URL
Run:     python -m tests.benchmarks.cme_persistence_probe --url URL --execute
Each sample keeps its own schema and artifacts. Only PDF extraction is synthetic;
parser, ODS, common ETL, math, typed repository, twenty publications and export run.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import date, datetime, timedelta
import json
import hashlib
from functools import wraps
from pathlib import Path
import re
import resource
import signal
import threading
import time
import traceback
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, func, or_, select, text
from sqlalchemy.engine import Engine, make_url
from tests.helpers.cme_serving import assert_serving_snapshot_matches_typed
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import get_decision_result, get_structure_result
from apps.analysis.options import persistence as options_persistence
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.features.options.black76 import black76_price
from apps.features.options.selection import select_nearest_two_expiries
from apps.parsers.cme import pdf_parser
from apps.worker.pipelines.cme import CmePipelineState, run_cme_step
from apps.worker.pipelines import cme as cme_pipeline, cme_persistence
from database.migrations.runtime import build_alembic_config
from database.models.cme_publication import CmePublicationEvent
from database.models.cme_results import CME_RESULT_NODE_MODELS, CmeResultBase, CmeResultCheckRef, CmeResultInput, CmeResultVersion
from database.models.cme_evidence import CmeEvidenceBase, CmeParseEvidence, CmeSelectedEvidenceBinding, CmeSelectedEvidenceFact, CmeSourceSelectionGuard, CmeTotalCheck
from database.models.cme_publication import CmePublicationBase
from database.models.cme_serving import CmeServingBase, CmeServingDocument
from database.queries import cme_serving
from database.queries.cme_readmodel import read_cme_published_document
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme import ingest_cme_parse_result
from database.queries.cme_publication import head_key_for_result, read_publication
from database.queries import cme_publication
from database.queries.cme_results import NEAREST_TWO_DECISION_ALGORITHM, NEAREST_TWO_STRUCTURE_ALGORITHM

ROOT = Path(__file__).resolve().parents[2]


def safe_url(value):
    url = make_url(value)
    socket = Path(str(url.query.get("host", "")))
    if (url.drivername != "postgresql+psycopg2" or url.host or url.password
            or url.database != "cme_persistence_probe"
            or not re.fullmatch(r"/tmp/cme-persistence-probe-[A-Za-z0-9_-]+/socket", str(socket))
            or socket.resolve() != socket or not socket.is_dir()
            or not str(url.query.get("port", "")).isdigit()
            or set(url.query) != {"host", "port"}):
        raise ValueError("requires an explicit dedicated /tmp/cme-persistence-probe-*/socket URL, database=cme_persistence_probe, no password/options/TCP")
    return url


class ProbeDeadline(TimeoutError):
    """Operator-selected observation budget; never a financial/SLA threshold."""


@contextmanager
def sample_deadline(seconds):
    if not seconds:
        yield
        return
    def expired(*_):
        raise ProbeDeadline(f"sample observation budget exhausted after {seconds}s")
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


class Metrics:
    def __init__(self, schema):
        self.schema, self.current, self.last = schema, None, None
        self.phases = {}
        self.component_stack = []
        self.statement_labels = {}

    def target(self, connection):
        return f"search_path={self.schema}" in str(connection.engine.url.query.get("options", ""))

    def before(self, connection, cursor, statement, parameters, context, executemany):
        if self.current is not None and self.target(connection):
            context._probe_started = time.perf_counter()
            context._probe_phase = self.current
            phase = self.phases[self.current]
            phase["sql_calls"] += 1
            phase["sql_operations"][statement.lstrip().split(None, 1)[0].upper()] += 1
            phase["executemany_calls"] += int(executemany)
            label = self.statement_labels.get(statement)
            if label is None:
                match = re.search(r'\b(?:FROM|INTO|UPDATE)\s+"?([a-zA-Z_][a-zA-Z_0-9]*)', statement, re.IGNORECASE)
                label = match.group(1) if match else "DDL_or_control"
                if len(self.statement_labels) < 1000:
                    self.statement_labels[statement] = label
            phase["sql_by_table"][label] += 1
            context._probe_components = tuple(self.component_stack)
            for component in context._probe_components:
                component["sql_calls"] += 1
                component["sql_by_table"][label] += 1

    def after(self, connection, cursor, statement, parameters, context, executemany):
        if not hasattr(context, "_probe_started"):
            return
        phase = self.phases[context._probe_phase]
        elapsed = time.perf_counter() - context._probe_started
        phase["sql_seconds"] += elapsed
        phase["max_sql_seconds"] = max(phase["max_sql_seconds"], elapsed)
        for component in context._probe_components:
            component["sql_seconds"] += elapsed

    @contextmanager
    def component(self, name):
        if self.current is None:
            yield
            return
        result = self.phases[self.current]["components"].setdefault(
            name, dict(calls=0, wall_seconds=0.0, sql_calls=0, sql_seconds=0.0, sql_by_table=Counter()))
        result["calls"] += 1
        self.component_stack.append(result)
        started = time.perf_counter()
        try:
            yield
        finally:
            result["wall_seconds"] += time.perf_counter() - started
            self.component_stack.pop()

    def commit(self, connection):
        if (phase := self.current or self.last) is not None and self.target(connection):
            self.phases[phase]["commits"] += 1

    def rollback(self, connection):
        if (phase := self.current or self.last) is not None and self.target(connection):
            self.phases[phase]["rollbacks"] += 1

    @contextmanager
    def recording(self):
        listeners = [("before_cursor_execute", self.before), ("after_cursor_execute", self.after),
                     ("commit", self.commit), ("rollback", self.rollback)]
        for name, callback in listeners:
            event.listen(Engine, name, callback)
        try:
            yield self
        finally:
            for name, callback in listeners:
                event.remove(Engine, name, callback)

    @contextmanager
    def phase(self, name):
        self.current = name
        self.last = name
        result = self.phases[name] = dict(sql_calls=0, sql_seconds=0.0, max_sql_seconds=0.0,
                                          sql_operations=Counter(), executemany_calls=0,
                                          commits=0, rollbacks=0, sql_by_table=Counter(), components={})
        started, cpu = time.perf_counter(), resource.getrusage(resource.RUSAGE_SELF).ru_utime
        try:
            yield result
        finally:
            result["wall_seconds"] = time.perf_counter() - started
            result["user_cpu_seconds"] = resource.getrusage(resource.RUSAGE_SELF).ru_utime - cpu
            self.current = None


@contextmanager
def profile_worker(metrics):
    """Observe real functions without replacing any validation or return value.

    Component counters are inclusive: nested values must not be added together.
    SQL grouping stores only first table identifiers, never SQL text/parameters.
    """
    targets = [
        (cme_pipeline, "freeze_cme_inputs"), (cme_pipeline, "build_options_snapshot"),
        (cme_pipeline, "persist_cme_analysis"), (cme_pipeline, "export_cme_result"),
        (cme_persistence, "_current_audiences"), (cme_persistence, "_confirm_events"),
        (cme_persistence, "generate_cme_serving_documents"), (cme_serving, "put_serving_document"),
        (options_persistence, "_input_refs"), (options_persistence, "persist_structure_result"),
        (options_persistence, "persist_decision_result"), (options_persistence, "persist_result"),
        (cme_publication, "_validate_inputs"),
    ]
    def wrap(function, name):
        @wraps(function)
        def observed(*args, **kwargs):
            with metrics.component(name):
                return function(*args, **kwargs)
        return observed
    with ExitStack() as stack:
        for module, name in targets:
            function = getattr(module, name)
            stack.enter_context(patch.object(module, name, wrap(function, function.__module__ + "." + function.__name__)))
        yield


def verify_membership(db, identities, *, selected_expiries=None):
    """Independent aggregate checks; all producer/publication gates still run."""
    physical, version = CmeResultInput.__table__, CmeResultVersion.__table__
    logical_inputs = select(
        version.c.id.label("result_id"), *(column for column in physical.c if column.name != "result_id"),
    ).select_from(version).join(
        physical, physical.c.result_id == func.coalesce(version.c.input_owner_result_id, version.c.id)
    ).where(
        version.c.id.in_(identities)
    ).subquery()
    ref, edge, binding = logical_inputs.c, CmeSelectedEvidenceFact, CmeSelectedEvidenceBinding
    guard = CmeSourceSelectionGuard
    missing_current_results = len(set(identities) - set(db.scalars(select(ref.result_id).where(
        ref.result_id.in_(identities), ref.role == "current").distinct())))
    bad = db.scalar(select(func.count()).select_from(logical_inputs)
        .outerjoin(binding, binding.id == ref.binding_id)
        .outerjoin(edge, (edge.binding_id == ref.binding_id) & (edge.warehouse_fact_id == ref.warehouse_fact_id))
        .outerjoin(guard, (guard.product_code == ref.product_code) & (guard.trade_date == ref.trade_date))
        .where(ref.result_id.in_(identities), or_(
            binding.id.is_(None), edge.warehouse_fact_id.is_(None), binding.status != "matched",
            ref.source_generation.is_(None), ref.selection_fingerprint.is_(None), ref.guard_fingerprint.is_(None),
            guard.product_code.is_(None), guard.status != "ready",
            guard.selected_fingerprint.is_(None),
            guard.source_generation != ref.source_generation, guard.selected_fingerprint != ref.guard_fingerprint,
            binding.source_generation != ref.source_generation,
            binding.selection_fingerprint != ref.selection_fingerprint,
            edge.source_record_id != ref.source_record_id, edge.version_sha256 != ref.version_sha256,
            edge.batch_id != ref.batch_id)))
    groups = select(ref.result_id, ref.role, ref.binding_id).where(
        ref.result_id.in_(identities)).distinct().subquery()
    actual_members = select(ref.result_id, ref.role, ref.binding_id, ref.warehouse_fact_id).where(
        ref.result_id.in_(identities))
    expected_members = select(groups.c.result_id, groups.c.role, groups.c.binding_id, edge.warehouse_fact_id).select_from(
        groups).join(edge, edge.binding_id == groups.c.binding_id).join(
            CmeOptionFact, CmeOptionFact.id == edge.warehouse_fact_id)
    if selected_expiries is not None:
        expected_members = expected_members.where(CmeOptionFact.expiry.in_(selected_expiries))
    missing_members = db.scalar(select(func.count()).select_from(expected_members.except_(actual_members).subquery()))
    stray_members = db.scalar(select(func.count()).select_from(actual_members.except_(expected_members).subquery()))
    duplicate_groups = select(ref.result_id, ref.role, ref.binding_id).where(ref.result_id.in_(identities)).group_by(
        ref.result_id, ref.role, ref.binding_id).having(func.count() != func.count(func.distinct(ref.warehouse_fact_id)))
    duplicate_members = db.scalar(select(func.count()).select_from(duplicate_groups.subquery()))
    check = CmeTotalCheck
    bad_checks = db.scalar(select(func.count()).select_from(CmeResultCheckRef)
        .outerjoin(check, check.id == CmeResultCheckRef.total_check_id)
        .where(CmeResultCheckRef.result_id.in_(identities), or_(check.id.is_(None), check.status != "pass")))
    check_groups = select(CmeResultCheckRef.result_id, check.binding_id, check.scope, check.expiry, check.side).join(
        check, check.id == CmeResultCheckRef.total_check_id).where(CmeResultCheckRef.result_id.in_(identities)).group_by(
            CmeResultCheckRef.result_id, check.binding_id, check.scope, check.expiry, check.side).having(
                func.count(func.distinct(check.field_code)) != 5).subquery()
    bad_check_groups = db.scalar(select(func.count()).select_from(check_groups))
    expected = select(ref.result_id, ref.binding_id, CmeParseEvidence.scope, CmeOptionFact.expiry, CmeOptionFact.option_type).select_from(
        logical_inputs).join(binding, binding.id == ref.binding_id).join(CmeParseEvidence, CmeParseEvidence.id == binding.evidence_id).join(
            CmeOptionFact, CmeOptionFact.id == ref.warehouse_fact_id).where(ref.result_id.in_(identities)).distinct()
    observed = select(CmeResultCheckRef.result_id, check.binding_id, check.scope, check.expiry, check.side).join(
        check, check.id == CmeResultCheckRef.total_check_id).where(CmeResultCheckRef.result_id.in_(identities)).distinct()
    missing_groups = db.scalar(select(func.count()).select_from(expected.except_(observed).subquery()))
    stray_groups = db.scalar(select(func.count()).select_from(observed.except_(expected).subquery()))
    # Result input/check references are projected to S. Qualification of every
    # parent month is still independently verified, including excluded months.
    parent_ids = select(groups.c.binding_id).distinct()
    parent_counts = select(edge.binding_id).join(binding, binding.id == edge.binding_id).where(
        edge.binding_id.in_(parent_ids)).group_by(edge.binding_id).having(func.count() != func.max(binding.fact_count))
    bad_parent_counts = db.scalar(select(func.count()).select_from(parent_counts.subquery()))
    parent_nonpass = db.scalar(select(func.count()).select_from(check).where(
        check.binding_id.in_(parent_ids), check.status != "pass"))
    parent_check_groups = select(check.binding_id, check.scope, check.expiry, check.side).where(
        check.binding_id.in_(parent_ids), check.total_role == "monthly").group_by(
            check.binding_id, check.scope, check.expiry, check.side).having(func.count(func.distinct(check.field_code)) != 5)
    bad_parent_check_groups = db.scalar(select(func.count()).select_from(parent_check_groups.subquery()))
    parent_expected = select(edge.binding_id, CmeParseEvidence.scope, CmeOptionFact.expiry, CmeOptionFact.option_type).select_from(
        edge).join(binding, binding.id == edge.binding_id).join(CmeParseEvidence, CmeParseEvidence.id == binding.evidence_id).join(
            CmeOptionFact, CmeOptionFact.id == edge.warehouse_fact_id).where(edge.binding_id.in_(parent_ids)).distinct()
    parent_observed = select(check.binding_id, check.scope, check.expiry, check.side).where(
        check.binding_id.in_(parent_ids), check.total_role == "monthly").distinct()
    missing_parent_groups = db.scalar(select(func.count()).select_from(parent_expected.except_(parent_observed).subquery()))
    stray_parent_groups = db.scalar(select(func.count()).select_from(parent_observed.except_(parent_expected).subquery()))
    result = dict(results_without_current_input=missing_current_results,
                  mismatched_input_edges=bad, missing_projected_members=missing_members,
                  stray_projected_members=stray_members, duplicate_input_membership_groups=duplicate_members,
                  incomplete_full_parent_membership_groups=bad_parent_counts,
                  full_parent_nonpass_checks=parent_nonpass,
                  incomplete_full_parent_five_field_groups=bad_parent_check_groups,
                  missing_full_parent_total_scope_groups=missing_parent_groups,
                  stray_full_parent_total_scope_groups=stray_parent_groups,
                  nonpass_or_missing_checks=bad_checks, incomplete_five_field_check_groups=bad_check_groups,
                  missing_total_scope_groups=missing_groups, stray_total_scope_groups=stray_groups)
    if any(result.values()):
        raise AssertionError(f"independent membership/check validation failed: {result}")
    return result


class LockSampler:
    """Sample only this probe's backend locks; peaks are observational lower bounds."""
    def __init__(self, engine, application_name, interval):
        self.engine, self.application_name, self.interval = engine, application_name, interval
        self.stop, self.ready = threading.Event(), threading.Event()
        self.result = dict(samples=0, peak_locks=0, peak_relation_locks=0, peak_distinct_relations=0,
                           interval_seconds=interval, peak_modes={}, errors=[])

    def collect(self):
        try:
            with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                self.ready.set()
                while not self.stop.is_set():
                    rows = connection.execute(text("""
                        SELECT l.pid, count(*) AS locks,
                               count(*) FILTER (WHERE l.locktype='relation') AS relation_locks,
                               count(DISTINCT l.relation) AS relations,
                               jsonb_object_agg(l.mode, true) AS modes
                        FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
                        WHERE a.application_name=:application_name GROUP BY l.pid
                    """), {"application_name": self.application_name}).mappings().all()
                    self.result["samples"] += 1
                    for row in rows:
                        if row["locks"] > self.result["peak_locks"]:
                            self.result["peak_locks"] = row["locks"]
                            self.result["peak_modes"] = row["modes"]
                        self.result["peak_relation_locks"] = max(self.result["peak_relation_locks"], row["relation_locks"])
                        self.result["peak_distinct_relations"] = max(self.result["peak_distinct_relations"], row["relations"])
                    self.stop.wait(self.interval)
        except Exception as error:
            self.result["errors"].append(f"{type(error).__name__}: {error}")
            self.ready.set()

    def __enter__(self):
        self.thread = threading.Thread(target=self.collect, daemon=True)
        self.thread.start()
        if not self.ready.wait(10):
            raise RuntimeError("lock sampler did not start")
        return self.result

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=10)


class Page:
    def __init__(self, number, words, day):
        self.number, self.words, self.day = number, words, day

    def get_text(self, kind):
        if kind == "words":
            return [(x, y, x + 1, y + 1, word, 0, 0, 0) for x, y, word in self.words]
        return self.day.strftime("%a, %b %d, %Y FINAL BULLETIN #1") if self.number == 0 else "OG CALL DEC26 TOTAL"


class Document:
    def __init__(self, pages, day):
        self.pages = [Page(0, [], day)] + [Page(index + 1, words, day) for index, words in enumerate(pages)]
        self.page_count = len(self.pages)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def load_page(self, index):
        return self.pages[index]


def synthetic_document(contracts, day, expiries):
    """Both sides at each expiry; at most thirty contract rows per PDF page."""
    pages = []
    for expiry_index, expiry in enumerate(expiries):
        strikes = contracts // (2 * len(expiries)) + int(expiry_index < (contracts % (2 * len(expiries))) // 2)
        for side in ("CALL", "PUT"):
            total = 0
            for offset in range(0, strikes, 30):
                words = [(10, 130, "OG"), (30, 130, side), (10, 150, expiry)]
                y = 170
                for index in range(offset, min(offset + 30, strikes)):
                    strike = (4000, 4400)[index] if strikes == 2 else 4200 + (index - strikes // 2) * 5
                    heavy_side = strikes > 1 and ((side == "CALL" and index >= (strikes + 1) // 2) or (side == "PUT" and index < strikes // 2))
                    oi = 100 + expiry_index * 100 + index + (500 if heavy_side else 0)
                    total += oi
                    settlement = black76_price(4200.25, strike, .2, .2, side)
                    words.extend([(10, y, str(strike)), (330, y, str(settlement)), (400, y, ".5"),
                                  (460, y, "0"), (490, y, "3"), (520, y, "2"), (545, y, str(oi)),
                                  (565, y, "-"), (580, y, "2")])
                    y += 16
                if offset + 30 >= strikes:
                    words.extend([(10, y, "TOTAL"), (460, y, "0"), (490, y, str(strikes * 3)),
                                  (520, y, str(strikes * 2)), (545, y, str(total)), (565, y, "-"), (580, y, str(strikes * 2))])
                pages.append(words)
    return Document(pages, day)


def ingest(db, output, contracts, day, expiries, metrics=None):
    component = metrics.component if metrics else lambda _: nullcontext()
    document = synthetic_document(contracts, day, expiries)
    path = output / f"synthetic-final-{day}.pdf"
    path.write_bytes(f"synthetic-extraction-only:{contracts}:{day}".encode())
    with component("parser.parse_pg64_pdf"), patch.object(pdf_parser.fitz, "open", lambda _: document):
        parsed = pdf_parser.parse_pg64_pdf(path)
    if len(parsed.detail_rows) != contracts:
        raise AssertionError(f"parser contract count {len(parsed.detail_rows)} != {contracts}")
    with component("ODS.ingest_cme_parse_result"):
        loaded = ingest_cme_parse_result(db, raw_pdf_path=path, parse_result=parsed)
        db.commit()
    with component("DWD.load_source_warehouse"):
        warehouse = load_source_warehouse(db, "cme-options", record_ids=[loaded.raw_file_id], dry_run=False)
        db.commit()
    return CmePipelineState(parse_result=parsed, ingest_result=loaded), warehouse


def relation_sizes(db, schema, all_cme=False):
    names = list(CmeResultBase.metadata.tables)
    if all_cme:
        names += list(CmeEvidenceBase.metadata.tables) + list(CmePublicationBase.metadata.tables) + list(CmeServingBase.metadata.tables)
    return dict(db.execute(text("""
        SELECT count(*)::bigint AS tables,
               coalesce(sum(pg_relation_size(c.oid)),0)::bigint AS heap_bytes,
               coalesce(sum(pg_indexes_size(c.oid)),0)::bigint AS index_bytes,
               coalesce(sum(pg_total_relation_size(c.oid)),0)::bigint AS total_bytes
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=:schema AND c.relkind='r' AND c.relname=ANY(:names)
    """), {"schema": schema, "names": names}).mappings().one())


def run_sample(admin, url, output, contracts, history_days, interval, expiries, revision,
               migration_baseline=None, migration_only=False, profile=False, append_sample=None):
    schema = append_sample["schema"] if append_sample else "cme_probe_" + uuid4().hex
    application_name = schema
    target = url.update_query_dict({"options": f"-csearch_path={schema} -capplication_name={application_name}"})
    engine = create_engine(target)
    result = dict(schema=schema, contracts_per_date=contracts, history_days=history_days, expiries=expiries,
                  source_dates=history_days + 1, total_source_contracts=contracts * (history_days + 1),
                  expected_decision_variants=0 if migration_only else 20,
                  declared_result_tables=len(CmeResultBase.metadata.tables), phases={})
    if append_sample:
        result.update(source_dates=append_sample["actual_source_dates"] + 1,
                      total_source_contracts=append_sample["actual_source_contracts"] + contracts,
                      sample_mode="append_one_source_date_and_result_bundle",
                      prior_result_versions=append_sample["result_versions"],
                      prior_publication_events=append_sample["publication_events"])
    else:
        result["sample_mode"] = "fresh_schema"
    metrics = Metrics(schema)
    try:
        if not append_sample:
            with admin.begin() as connection:
                connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        with metrics.recording():
            if migration_baseline and not append_sample:
                with metrics.phase("migration_baseline"), LockSampler(admin, application_name, interval) as locks:
                    result["baseline_migration_locks"] = locks
                    command.upgrade(build_alembic_config(target.render_as_string(hide_password=False)), migration_baseline)
            if not append_sample:
                migration_phase = "migration_cme_increment" if migration_baseline else "migration_full_head"
                with metrics.phase(migration_phase), LockSampler(admin, application_name, interval) as locks:
                    result["migration_locks"] = locks
                    command.upgrade(build_alembic_config(target.render_as_string(hide_password=False)), revision)
            with Session(engine, expire_on_commit=False) as db:
                with metrics.phase("before_sizes" if append_sample else "empty_sizes"):
                    prefix = "before" if append_sample else "empty"
                    result[prefix + "_result_relations"] = relation_sizes(db, schema)
                    result[prefix + "_all_cme_relations"] = relation_sizes(db, schema, all_cme=True)
                    result["migration_revision"] = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    db.rollback()
                if migration_only:
                    result.update(status="completed", source_dates=0, total_source_contracts=0)
                    return result
                with metrics.phase("parser_ods_etl"), LockSampler(admin, application_name, interval) as locks:
                    result["ingest_locks"] = locks
                    current = date.fromisoformat(append_sample["source_trade_dates"][-1]) + timedelta(days=1) if append_sample else date(2026, 10, 22)
                    while current.weekday() >= 5:
                        current += timedelta(days=1)
                    if current > date.today():
                        raise ValueError("synthetic source date exceeds the observation date; freeze a valid PIT clock before extending further")
                    dates = [current]
                    while not append_sample and len(dates) < history_days + 1:
                        previous = dates[-1] - timedelta(days=1)
                        while previous.weekday() >= 5:
                            previous -= timedelta(days=1)
                        dates.append(previous)
                    result["source_trade_dates"] = (append_sample["source_trade_dates"] if append_sample else []) + [day.isoformat() for day in reversed(dates)]
                    for day in reversed(dates):
                        state, warehouse = ingest(db, output, contracts, day, expiries, metrics if profile else None)
                with metrics.phase("worker_compute_typed_publish_export"), LockSampler(admin, application_name, interval) as locks, ExitStack() as stack:
                    result["worker_locks"] = locks
                    if profile:
                        stack.enter_context(profile_worker(metrics))
                    summary = run_cme_step("option_wall", state, db=db, storage_root=output, run_id=schema)
                info = summary.get("persistence", {})
                result["worker_summary"] = {key: info.get(key) for key in ("quality_status", "publication_status", "page_publication_status", "gold_publication_status", "visibility_errors")}
                result["export_status"] = summary.get("export_status")
                decisions = info.get("decision_result_ids", [])
                result["decision_variants"] = len(decisions)
                if (info.get("page_publication_status") != "published" or info.get("gold_publication_status") != "published"
                        or summary.get("export_status") != "succeeded" or not summary.get("json_path")):
                    result["worker_reasons"] = info.get("reasons", [])
                    raise AssertionError("synthetic sample did not qualify and export; blocked reads are not successful throughput")
                with metrics.phase("read_structure_20_decisions_and_publications"):
                    structure = get_structure_result(db, info["result_id"])
                    result["selected_expiries"] = list(structure["data_source"]["expiries"])
                    result["selection_policy"] = structure["expiry_selection"]["selection_policy"]["name"]
                    result["source_contracts_current"] = db.scalar(select(func.count()).select_from(CmeOptionFact).where(
                        CmeOptionFact.trade_date == current))
                    result["selected_contracts_current"] = db.scalar(select(func.count()).select_from(CmeOptionFact).where(
                        CmeOptionFact.trade_date == current, CmeOptionFact.expiry.in_(result["selected_expiries"])))
                    result["source_expiries_current"] = list(db.scalars(select(CmeOptionFact.expiry).where(
                        CmeOptionFact.trade_date == current).distinct().order_by(CmeOptionFact.expiry)))
                    source_summary = db.execute(select(CmeOptionFact.expiry.label("expiry"),
                        func.sum(CmeOptionFact.open_interest).label("open_interest"),
                        func.count().label("row_count")).where(CmeOptionFact.trade_date == current)
                        .group_by(CmeOptionFact.expiry)).mappings().all()
                    expected_window = select_nearest_two_expiries(source_summary, trade_date=current.isoformat())
                    if result["selected_expiries"] != expected_window.selected_expiries:
                        raise AssertionError("restored report is not the current source's nearest-two window")
                    exported = json.loads(Path(summary["json_path"]).read_text())
                    assert_serving_snapshot_matches_typed(db, info["result_id"], exported)
                    result["export_matches_restored_structure"] = True
                    if not result["export_matches_restored_structure"]:
                        raise AssertionError("JSON export differs from restored typed structure")
                    rows_model = CME_RESULT_NODE_MODELS["structure__normalized_rows"]
                    result["normalized_rows"] = db.scalar(select(func.count()).select_from(rows_model).where(rows_model.result_id == info["result_id"], rows_model.normalized_ordinal.is_not(None)))
                    identities = [info["result_id"], *decisions]
                    read_ids, lookbacks = [], []
                    for identity in decisions:
                        get_decision_result(db, identity)
                        record = db.get(CmeResultVersion, identity)
                        if record.algorithm_version != NEAREST_TWO_DECISION_ALGORITHM:
                            raise AssertionError("decision does not use the explicit nearest-two algorithm")
                        view = read_publication(db, key=head_key_for_result(record))
                        if view.result_id != identity:
                            raise AssertionError("decision publication did not restore expected result")
                        read_ids.append(identity)
                        lookbacks.append(record.lookback_days)
                    structure_record = db.get(CmeResultVersion, info["result_id"])
                    if structure_record.algorithm_version != NEAREST_TWO_STRUCTURE_ALGORITHM:
                        raise AssertionError("structure does not use the explicit nearest-two algorithm")
                    for audience in ("page", "gold_input"):
                        if read_publication(db, key=head_key_for_result(structure_record, audience=audience)).result_id != info["result_id"]:
                            raise AssertionError("structure publication did not restore expected result")
                    result["independent_membership_validation"] = verify_membership(
                        db, identities, selected_expiries=result["selected_expiries"])
                    result["qualified_result_versions"] = db.scalar(select(func.count()).select_from(CmeResultVersion).where(
                        CmeResultVersion.id.in_(identities), CmeResultVersion.quality_status == "pass"))
                    result["all_twenty_decisions_read_back"] = len(set(read_ids)) == 20 and set(lookbacks) == set(range(1, 21))
                    db.rollback()
                with metrics.phase("read_precomputed_page_and_gold_documents"):
                    for kind in ("snapshot", "decision", "markdown", "html", "visual_json"):
                        body = read_cme_published_document(db, kind=kind, trade_date=current)
                        if body.status != "available":
                            raise AssertionError(f"precomputed {kind} unavailable: {body.reason}")
                    gold_body = read_cme_published_document(db, kind="snapshot", trade_date=current, audience="gold_input")
                    if gold_body.status != "available" or gold_body.result_id != info["result_id"]:
                        raise AssertionError("independent Gold repository publication unavailable")
                    db.rollback()
                with metrics.phase("populated_sizes"):
                    result["serving_documents"] = [dict(row) for row in db.execute(select(
                        CmeServingDocument.kind, CmeServingDocument.template_version,
                        func.count().label("documents"),
                        func.sum(func.octet_length(CmeServingDocument.body_text)).label("body_bytes"),
                    ).group_by(CmeServingDocument.kind, CmeServingDocument.template_version)).mappings()]
                    result["serving_relation"] = dict(db.execute(text("""
                        SELECT pg_relation_size('cme_serving_document') AS heap_bytes,
                               pg_indexes_size('cme_serving_document') AS index_bytes,
                               pg_total_relation_size('cme_serving_document') AS total_bytes
                    """)).mappings().one())
                    result["result_relations"] = relation_sizes(db, schema)
                    result["all_cme_relations"] = relation_sizes(db, schema, all_cme=True)
                    result["result_versions"] = db.scalar(select(func.count()).select_from(CmeResultVersion))
                    result["result_input_edges"] = db.scalar(select(func.count()).select_from(CmeResultInput))
                    result["publication_events"] = db.scalar(select(func.count()).select_from(CmePublicationEvent))
                    result["input_sources_by_role_date"] = [dict(row) for row in db.execute(select(
                        CmeResultInput.role, CmeResultInput.trade_date,
                        func.count().label("edges"),
                        func.count(func.distinct(CmeResultInput.warehouse_fact_id)).label("distinct_facts"),
                    ).group_by(CmeResultInput.role, CmeResultInput.trade_date)
                        .order_by(CmeResultInput.role, CmeResultInput.trade_date)).mappings()]
                    result["actual_source_contracts"] = db.scalar(select(func.count()).select_from(CmeOptionFact))
                    result["actual_source_dates"] = db.scalar(select(func.count(func.distinct(CmeOptionFact.trade_date))))
                    result["migration_revision"] = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    db.rollback()
                if (len(decisions) != 20 or result["export_status"] != "succeeded" or info.get("quality_status") != "pass"
                        or result["actual_source_contracts"] != result["total_source_contracts"]
                        or result["actual_source_dates"] != result["source_dates"]
                        or result["result_versions"] != result.get("prior_result_versions", 0) + 21
                        or result["publication_events"] != result.get("prior_publication_events", 0) + 22
                        or result["qualified_result_versions"] != 21 or not result["all_twenty_decisions_read_back"]
                        or result["source_contracts_current"] != contracts
                        or result["normalized_rows"] != result["selected_contracts_current"]
                        or info.get("page_publication_status") != "published" or info.get("gold_publication_status") != "published"
                        or info.get("visibility_errors")):
                    raise AssertionError("sample did not complete twenty qualified decision variants and export")
        result["status"] = "completed"
    except (Exception, KeyboardInterrupt) as error:
        result["status"] = ("timed_out" if isinstance(error, ProbeDeadline) else
                            "interrupted" if isinstance(error, KeyboardInterrupt) else "failed")
        result["error"] = {"type": type(error).__name__, "message": str(error), "traceback": traceback.format_exc()}
    finally:
        result["phases"] = metrics.phases
        engine.dispose()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="explicit dedicated Unix-socket URL; no environment fallback")
    parser.add_argument("--execute", action="store_true", help="create isolated schemas and synthetic artifacts; otherwise preview only")
    parser.add_argument("--contracts", default="6,120,1200")
    parser.add_argument("--history-days", type=int, default=0)
    parser.add_argument("--expiries", default="DEC26,JAN27", help="one to four expiry codes; four exercises exclusion of distant months while retaining full parent proof")
    parser.add_argument("--migration-only", action="store_true", help="measure migrations and empty relations without ingest/worker")
    parser.add_argument("--migration-baseline", choices=["20261012_0014"], help="separately measure the pre-CME baseline before the CME increment")
    parser.add_argument("--migration-target", choices=["20261025_0021"], help="fixed historical target, only allowed with --migration-only; default freezes current head")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--profile-worker", action="store_true", help="inclusive function-level wall/SQL counters; does not skip validations")
    parser.add_argument("--growth-days", type=int, default=0, help="0..2 additional source dates/result bundles in the last repeat's schema; each round has its own observation budget")
    parser.add_argument("--sample-interval-ms", type=float, default=5)
    parser.add_argument("--max-sample-seconds", type=int, default=0,
                        help="optional per-sample observation budget, 0=unlimited; exhaustion is not an SLA failure")
    args = parser.parse_args()
    url = safe_url(args.url)
    sizes = [int(value) for value in args.contracts.split(",")]
    expiries = args.expiries.split(",")
    if not 1 <= len(expiries) <= 4 or len(set(expiries)) != len(expiries) or any(not re.fullmatch(r"(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2}", code) for code in expiries):
        parser.error("one to four unique expiry codes required")
    if not sizes or any(size < max(6, 2 * len(expiries)) or size > 1200 or size % 6 for size in sizes):
        parser.error("contracts must be multiples of six in [6,1200], at least two per requested expiry (four-expiry smoke: 12)")
    if not 0 <= args.history_days <= 20 or not 1 <= args.repeats <= 3 or not 1 <= args.sample_interval_ms <= 1000:
        parser.error("history-days 0..20, repeats 1..3, sample interval 1..1000ms required")
    if args.max_sample_seconds != 0 and not 30 <= args.max_sample_seconds <= 1800:
        parser.error("max-sample-seconds must be 0 or 30..1800")
    if args.migration_target and not args.migration_only:
        parser.error("historical migration target requires --migration-only")
    if not 0 <= args.growth_days <= 2 or (args.migration_only and args.growth_days):
        parser.error("growth-days must be 0..2 and requires a pipeline sample")
    revision = args.migration_target or ScriptDirectory.from_config(build_alembic_config(url.render_as_string(hide_password=False))).get_current_head()
    if args.migration_only:
        sizes = [0]
    plan = dict(url=url.render_as_string(hide_password=True), contracts=sizes, history_days=args.history_days, expiries=expiries, migration_target=revision,
                migration_baseline=args.migration_baseline, migration_only=args.migration_only,
                profile_worker=args.profile_worker,
                growth_days=args.growth_days,
                repeats=args.repeats, execute=args.execute, max_sample_seconds=args.max_sample_seconds,
                production_scale_known=False)
    print(json.dumps(plan), flush=True)
    if not args.execute:
        return 0
    root = Path(str(url.query["host"])).parent / "runs" / (datetime.now().strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8])
    root.mkdir(parents=True, exist_ok=False)
    report = dict(plan, output_root=str(root), started_at=datetime.now().astimezone().isoformat(), samples=[])
    report["code_sha256"] = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                             for pattern in ("database/models/cme_results.py", "database/queries/cme_results.py", "database/queries/cme_publication.py",
                                             "database/migrations/versions/*0021*", "database/models/cme_result_shapes.py", "apps/analysis/options/persistence.py",
                                             "apps/worker/pipelines/cme.py", "apps/worker/pipelines/cme_persistence.py",
                                             "apps/parsers/cme/pdf_parser.py", "apps/features/options/*.py",
                                             "apps/data_layer/cme_evidence_ingestion.py", "apps/data_layer/warehouse_sources.py",
                                             "database/queries/cme_scoped_read.py", "database/queries/cme_serving.py",
                                             "database/queries/cme_readmodel.py", "database/queries/cme_document_identity.py",
                                             "apps/analysis/options/ui_projection.py", "database/models/cme_serving.py")
                             for path in ROOT.glob(pattern)}
    report["probe_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    admin = create_engine(url)
    try:
        with admin.connect() as connection:
            report["postgres"] = dict(connection.execute(text("""
                SELECT version() AS version, current_setting('max_locks_per_transaction') AS max_locks_per_transaction,
                       current_setting('max_connections') AS max_connections,
                       current_setting('listen_addresses') AS listen_addresses,
                       current_setting('shared_buffers') AS shared_buffers,
                       current_setting('unix_socket_directories') AS unix_socket_directories
            """)).mappings().one())
        if report["postgres"]["max_locks_per_transaction"] != "64" or report["postgres"]["listen_addresses"] != "":
            raise RuntimeError("probe requires default max_locks_per_transaction=64 and no TCP listener")
        for contracts in sizes:
            for repeat in range(args.repeats):
                previous = None
                for growth in range((args.growth_days if repeat == args.repeats - 1 else 0) + 1):
                    output = root / f"contracts-{contracts}-repeat-{repeat + 1}-growth-{growth}"
                    output.mkdir()
                    with sample_deadline(args.max_sample_seconds):
                        sample = run_sample(admin, url, output, contracts, args.history_days, args.sample_interval_ms / 1000, expiries, revision,
                                            migration_baseline=args.migration_baseline, migration_only=args.migration_only,
                                            profile=args.profile_worker, append_sample=previous)
                    sample.update(repeat=repeat + 1, growth_index=growth)
                    report["samples"].append(sample)
                    (root / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
                    print(json.dumps(dict(contracts=contracts, status=sample["status"], schema=sample["schema"], growth_index=growth,
                                          phases=sample["phases"], error=sample.get("error")), default=str), flush=True)
                    if sample["status"] != "completed":
                        return 1
                    previous = sample
    finally:
        admin.dispose()
        report["finished_at"] = datetime.now().astimezone().isoformat()
        (root / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
        print(f"report={root / 'report.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
