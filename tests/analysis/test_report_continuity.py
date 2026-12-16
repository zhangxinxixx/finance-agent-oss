from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from apps.analysis.snapshots.report_continuity import (
    attach_prior_report_contexts,
    load_prior_report_contexts,
    prior_report_context_model_input,
    validate_prior_report_contexts,
)
from apps.llm.audit import canonical_sha256
from apps.worker.gold_period_evidence import identity as period_identity
from apps.worker.research_markdown import store_research_bundle
from database.models.report import ReportArtifact, ReportItem, ensure_report_tables
from database.models.analysis import AnalysisBase, AnalysisSnapshot, LLMCallAudit


CUTOFF = "2026-10-07T01:30:00+00:00"


@pytest.fixture
def registry(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'registry.sqlite'}")
    ensure_report_tables(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        yield tmp_path, session
    engine.dispose()


def snapshot():
    return {
        "snapshot_id": "current-snapshot",
        "run_id": "current-run",
        "asset": "XAUUSD",
        "trade_date": "2026-10-07",
        "snapshot_time": CUTOFF,
        "input_snapshot_ids": {},
        "source_refs": [],
    }


def register(
    db,
    root,
    *,
    name,
    trade_date,
    generated_at,
    cadence="daily",
    body=None,
    family="final_report_markdown",
    report_type="final_report",
    asset="XAUUSD",
    metadata=None,
    data_status="live",
    source_refs=None,
):
    text = body or f"# {name}\n\n完整历史正文。\n"
    path = root / "reports" / name / "main.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    content = path.read_bytes()
    report_metadata = {
        "publish_allowed": True,
        "review_status": "pass",
        "output_mode": "accepted",
        "input_snapshot_ids": {"analysis_snapshot": f"snapshot-{name}"},
        "report_cadence": cadence,
        "analysis_cutoff": (generated_at - timedelta(minutes=5)).isoformat(),
        **(metadata or {}),
    }
    item = ReportItem(
        report_id=f"report-{name}",
        family=family,
        report_type=report_type,
        title=name,
        asset=asset,
        trade_date=date.fromisoformat(trade_date),
        run_id=f"run-{name}",
        snapshot_id=f"snapshot-{name}",
        data_status=data_status,
        lifecycle_status="generated",
        source_refs=source_refs if source_refs is not None else [{"source": "report_registry", "source_ref": f"report-{name}", "captured_at": generated_at.isoformat()}],
        report_metadata=report_metadata,
        # Synthetic receipt clocks: this fixture existed before the cutoff.
        created_at=generated_at,
        updated_at=generated_at,
    )
    item.artifacts = [ReportArtifact(
        artifact_id=f"artifact-{name}",
        artifact_type="analysis_md",
        file_path=str(path.relative_to(root)),
        storage_backend="local_fs",
        generated_at=generated_at,
        created_at=generated_at,
        updated_at=generated_at,
        status="generated",
        sha256=sha256(content).hexdigest(),
        byte_size=len(content),
        content_type="text/markdown",
        is_primary=True,
    )]
    db.add(item)
    db.flush()
    return item, path, text


def test_latest_valid_daily_and_weekly_are_selected_independently_and_attached(registry):
    root, db = registry
    register(db, root, name="daily-old", trade_date="2026-10-04",
             generated_at=datetime(2026, 10, 4, 12, tzinfo=timezone.utc))
    _, _, daily = register(db, root, name="daily-new", trade_date="2026-10-06",
                           generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    _, _, weekly = register(db, root, name="weekly", trade_date="2026-10-03", cadence="weekly",
                            generated_at=datetime(2026, 10, 3, 12, tzinfo=timezone.utc))

    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())

    assert loaded["status"] == "verified"
    assert loaded["contexts"]["daily"]["body"] == daily
    assert loaded["contexts"]["weekly"]["body"] == weekly
    assert loaded["contexts"]["daily"]["formal_state_authority"] is False
    original = snapshot()
    before = deepcopy(original)
    attached = attach_prior_report_contexts(original, loaded)
    assert original == before
    assert attached["input_snapshot_ids"] == {
        "prior_report_daily": "snapshot-daily-new",
        "prior_report_weekly": "snapshot-weekly",
    }
    assert {ref["report_type"] for ref in attached["source_refs"]} == {"final_report"}


def test_missing_weekly_and_missing_validity_metadata_are_explicit(registry):
    root, db = registry
    register(db, root, name="unreviewed", trade_date="2026-10-06",
             generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc),
             metadata={"review_status": None})

    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())

    assert loaded["contexts"]["daily"]["reason_code"] == "no_valid_report"
    assert loaded["contexts"]["daily"]["details"]["rejected_reason_counts"] == {
        "review_validity_not_proven": 1
    }
    assert loaded["contexts"]["weekly"]["reason_code"] == "no_matching_report"
    assert loaded["contexts"]["daily"]["failure_category"] == "cutoff_or_version_rejected"
    assert loaded["contexts"]["weekly"]["failure_category"] == "no_eligible_prior"


def test_registry_absence_wrong_asset_and_future_rows_never_fallback(tmp_path, registry):
    empty_engine = create_engine(f"sqlite:///{tmp_path / 'missing-tables.sqlite'}")
    empty_db = sessionmaker(bind=empty_engine)()
    # A missing table is a schema/programming defect, not a transient outage.
    with pytest.raises(OperationalError, match='no such table'):
        load_prior_report_contexts(empty_db, storage_root=tmp_path, snapshot=snapshot())
    empty_db.close()
    empty_engine.dispose()

    root, db = registry
    register(db, root, name="wrong-asset", trade_date="2026-10-06", asset="GC",
             generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    register(db, root, name="future", trade_date="2026-10-08",
             generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())
    assert all(item["reason_code"] == "no_matching_report" for item in loaded["contexts"].values())


@pytest.mark.parametrize("damage", ["tamper", "symlink_escape", "oversized"])
def test_body_integrity_storage_containment_and_size_fail_closed(registry, damage):
    root, db = registry
    item, path, _ = register(db, root, name=damage, trade_date="2026-10-06",
                             generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    if damage == "tamper":
        path.write_text("changed", encoding="utf-8")
    elif damage == "symlink_escape":
        outside = root.parent / f"outside-{root.name}.md"
        outside.write_text("outside", encoding="utf-8")
        path.unlink()
        path.symlink_to(outside)
    else:
        path.write_text("x" * 128, encoding="utf-8")
        item.artifacts[0].sha256 = sha256(path.read_bytes()).hexdigest()
        item.artifacts[0].byte_size = len(path.read_bytes())

    loaded = load_prior_report_contexts(
        db, storage_root=root, snapshot=snapshot(), max_report_bytes=64
    )

    reasons = loaded["contexts"]["daily"]["details"]["rejected_reason_counts"]
    expected = {
        "tamper": "stored_byte_size_mismatch",
        "symlink_escape": "artifact_missing_or_storage_escape",
        "oversized": "body_oversized",
    }[damage]
    assert reasons == {expected: 1}


def test_body_failure_and_cutoff_rejection_remain_separate_in_model_input(registry):
    from apps.analysis.snapshots.report_continuity import prior_report_context_model_input
    root, db = registry
    _, path, _ = register(db, root, name='missing-body', trade_date='2026-10-06',
                          generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    path.unlink()
    item, _, _ = register(db, root, name='late-version', trade_date='2026-10-06',
                          generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    item.updated_at = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)
    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())
    daily = loaded['contexts']['daily']
    assert daily['failure_category'] == 'body_unavailable'
    assert daily['failure_category_counts'] == {'body_unavailable': 1, 'cutoff_or_version_rejected': 1}
    projected = prior_report_context_model_input({**snapshot(), 'prior_report_contexts': loaded})['contexts']['daily']
    assert projected['details'] == daily['details']
    assert projected['failure_category_counts'] == daily['failure_category_counts']
    assert 'body' not in projected


def test_bound_snapshot_schema_error_propagates_without_older_fallback(registry):
    root, db = registry
    # Real SQLite query failure: report tables exist, analysis_snapshots does not.
    register(db, root, name='older-valid', trade_date='2026-10-05',
             generated_at=datetime(2026, 10, 5, 12, tzinfo=timezone.utc))
    item, _, _ = register(db, root, name='legacy-needs-lookup', trade_date='2026-10-06',
                          generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    item.report_metadata.pop('analysis_cutoff')
    with pytest.raises(OperationalError, match='no such table'):
        load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())


def test_legacy_frozen_registry_error_keeps_diagnostics_without_retrying_database():
    from apps.analysis.snapshots.report_continuity import prior_report_context_model_input, CONTEXT_SCHEMA_VERSION
    context = {'schema_version': CONTEXT_SCHEMA_VERSION, 'contexts': {
        cadence: {'status': 'unavailable', 'reason_code': 'report_registry_unavailable',
                  'details': {'error_type': 'OperationalError'}, 'model_input_status': 'not_included'}
        for cadence in ('daily', 'weekly')}}
    before = deepcopy(context)
    projected = prior_report_context_model_input({**snapshot(), 'prior_report_contexts': context})
    assert context == before
    for item in projected['contexts'].values():
        assert item['failure_category'] == 'database_unavailable'
        assert item['details']['error_type'] == 'OperationalError'
        assert 'body' not in item


def test_equal_latest_cutoffs_are_ambiguous_not_filename_sorted(registry):
    root, db = registry
    generated = datetime(2026, 10, 6, 12, tzinfo=timezone.utc)
    register(db, root, name="a", trade_date="2026-10-06", generated_at=generated)
    register(db, root, name="z", trade_date="2026-10-06", generated_at=generated)

    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())

    daily = loaded["contexts"]["daily"]
    assert daily["reason_code"] == "ambiguous_latest_valid_report"
    assert daily["details"]["report_ids"] == ["report-a", "report-z"]


def test_attached_body_tamper_and_future_final_cutoff_remove_lineage(registry):
    root, db = registry
    register(db, root, name="daily", trade_date="2026-10-06",
             generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())
    loaded["contexts"]["daily"]["body"] += "tampered"

    checked = validate_prior_report_contexts(loaded, cutoff=CUTOFF)
    attached = attach_prior_report_contexts(snapshot(), checked)

    assert checked["contexts"]["daily"]["reason_code"] == "attached_body_sha256_mismatch"
    assert "prior_report_daily" not in attached["input_snapshot_ids"]
    valid = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())
    future_checked = validate_prior_report_contexts(valid, cutoff="2026-10-06T10:00:00+00:00")
    assert future_checked["contexts"]["daily"]["reason_code"] == "context_time_not_before_final_cutoff"


def test_same_day_earlier_report_is_selected_by_cutoff_not_trade_date(registry):
    root, db = registry
    register(db, root, name="same-day", trade_date="2026-10-07",
             generated_at=datetime(2026, 10, 7, 1, tzinfo=timezone.utc))
    daily = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())["contexts"]["daily"]
    assert daily["status"] == "verified"
    assert daily["actual_cutoff"] == "2026-10-07T00:55:00+00:00"


def test_unknown_cutoff_never_uses_generated_time(registry):
    root, db = registry
    AnalysisBase.metadata.create_all(db.get_bind())
    item, _, _ = register(db, root, name="unknown-cutoff", trade_date="2026-10-06",
                          generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    item.report_metadata.pop("analysis_cutoff")
    daily = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())["contexts"]["daily"]
    assert daily["status"] == "unavailable"
    assert daily["details"]["rejected_reason_counts"] == {"report_cutoff_invalid": 1}


def test_legacy_registry_cutoff_uses_exact_hashed_analysis_snapshot(registry):
    import json
    root, db = registry
    AnalysisBase.metadata.create_all(db.get_bind())
    item, _, _ = register(db, root, name="legacy", trade_date="2026-10-06",
                          generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    item.report_metadata.pop("analysis_cutoff")
    payload = {"asset": item.asset, "run_id": item.run_id, "snapshot_id": item.snapshot_id,
               "trade_date": item.trade_date.isoformat(), "snapshot_time": "2026-10-06T11:00:00+00:00",
               "input_snapshot_ids": item.report_metadata["input_snapshot_ids"], "source_refs": item.source_refs}
    path = root / "bound-snapshot.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    db.add(AnalysisSnapshot(snapshot_id=item.snapshot_id, asset=item.asset, trade_date=item.trade_date,
                           run_id=item.run_id, snapshot_time=datetime(2026, 10, 6, 11, tzinfo=timezone.utc),
                           status="success", payload=payload, input_snapshot_ids=payload["input_snapshot_ids"],
                           source_refs=payload["source_refs"], artifact_path=str(path),
                           payload_sha256=sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()))
    db.flush()
    daily = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())["contexts"]["daily"]
    assert daily["status"] == "verified"
    assert daily["actual_cutoff"] == payload["snapshot_time"]
    assert daily["cutoff_source"] == "verified_analysis_snapshot.snapshot_time"
    path.write_text('{}', encoding="utf-8")
    invalid = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())["contexts"]["daily"]
    assert invalid["status"] == "unavailable"


@pytest.mark.parametrize("damage", ["asset", "snapshot", "cadence", "jin10"])
def test_attached_context_binding_and_excluded_source(registry, damage):
    root, db = registry
    register(db, root, name="daily", trade_date="2026-10-06",
             generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())
    if damage == "asset":
        loaded["contexts"]["daily"]["asset"] = "GC"
    elif damage == "snapshot":
        loaded["current_snapshot_id"] = "other-snapshot"
    elif damage == "cadence":
        loaded["contexts"]["daily"]["cadence"] = "weekly"
    else:
        loaded["contexts"]["daily"]["source_refs"].append({"source_url": "https://api.jin10.com/data"})
    attached = attach_prior_report_contexts(snapshot(), loaded)
    assert attached["prior_report_contexts"]["contexts"]["daily"]["status"] == "unavailable"
    assert "prior_report_daily" not in attached["input_snapshot_ids"]


def test_jin10_provenance_report_is_not_selected(registry):
    root, db = registry
    item, _, _ = register(db, root, name="excluded", trade_date="2026-10-06",
                          generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    item.source_refs = [{"source_url": "https://www.jin10.com/article"}]
    daily = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())["contexts"]["daily"]
    assert daily["details"]["rejected_reason_counts"] == {"excluded_jin10_provenance": 1}


def test_final_storage_recheck_detects_file_change_after_registry_load(registry):
    root, db = registry
    _, path, _ = register(db, root, name="daily", trade_date="2026-10-06",
                          generated_at=datetime(2026, 10, 6, 12, tzinfo=timezone.utc))
    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())
    path.write_text("changed after load", encoding="utf-8")

    attached = attach_prior_report_contexts(snapshot(), loaded, storage_root=root)

    assert attached["prior_report_contexts"]["contexts"]["daily"]["reason_code"] == "persisted_body_sha256_mismatch"
    assert "prior_report_daily" not in attached["input_snapshot_ids"]


def test_reviewed_candidate_continuity_requires_opt_in_and_stays_non_authoritative(registry):
    root, db = registry
    gen_at = datetime(2026, 10, 6, 12, tzinfo=timezone.utc)
    item, _, _ = register(
        db,
        root,
        name="obs-daily",
        trade_date="2026-10-06",
        generated_at=gen_at,
        family="observation_report",
        report_type="observation_report",
        data_status="partial",
        metadata={
            "publish_allowed": False,
            "quality_eligible": True,
            "review_status": "pass",
            "output_mode": "observation",
            "status": "observation",
        },
    )

    strict_result = load_prior_report_contexts(db, storage_root=root, snapshot=snapshot())
    assert strict_result["contexts"]["daily"]["status"] == "unavailable"

    opt_in = load_prior_report_contexts(
        db, storage_root=root, snapshot=snapshot(), allow_reviewed_candidates=True
    )
    daily = opt_in["contexts"]["daily"]
    assert daily["status"] == "verified"
    assert daily["availability_basis"] == "reviewed_candidate_continuity"
    assert daily["candidate_continuity_tier"] == "reviewed_non_accepted_candidate"
    assert daily["formal_state_authority"] is False
    assert daily["accepted_authority"] is False

    attached = attach_prior_report_contexts(snapshot(), opt_in, storage_root=root)
    projected = prior_report_context_model_input(attached)["contexts"]["daily"]
    assert projected["candidate_continuity_tier"] == "reviewed_non_accepted_candidate"
    assert projected["formal_state_authority"] is False

    db.delete(item)
    db.flush()
    register(
        db,
        root,
        name="obs-jin10",
        trade_date="2026-10-06",
        generated_at=gen_at,
        family="observation_report",
        report_type="observation_report",
        data_status="partial",
        source_refs=[{"source_url": "https://www.jin10.com/article"}],
        metadata={
            "publish_allowed": False,
            "quality_eligible": True,
            "review_status": "pass",
            "output_mode": "observation",
            "status": "observation",
        },
    )
    rejected_jin10 = load_prior_report_contexts(
        db, storage_root=root, snapshot=snapshot(), allow_reviewed_candidates=True
    )
    assert rejected_jin10["contexts"]["daily"]["status"] == "unavailable"
    assert "excluded_jin10_provenance" in rejected_jin10["contexts"]["daily"]["details"]["rejected_reason_counts"]


def test_macro_morning_uses_previous_weekday_only_and_omits_missing_weekly(registry):
    root, db = registry
    current = {**snapshot(), "report_kind": "gold_macro_daily"}
    older = datetime(2026, 10, 5, 10, tzinfo=timezone.utc)
    yesterday = older + timedelta(days=1)
    identity = {"family": "gold_macro_daily_markdown", "report_type": "gold_macro_daily"}
    register(db, root, name="older", trade_date="2026-10-05", generated_at=older, **identity)
    register(db, root, name="other-family", trade_date="2026-10-06", generated_at=yesterday)
    register(db, root, name="old-week", trade_date="2026-09-20", cadence="weekly",
             generated_at=datetime(2026, 9, 20, 12, tzinfo=timezone.utc))
    register(db, root, name="yesterday-afternoon", trade_date="2026-10-06",
             generated_at=yesterday, **identity)
    register(db, root, name="yesterday-noon-slot", trade_date="2026-10-06",
             generated_at=yesterday, metadata={"analysis_cutoff": "2026-10-06T11:55:00+08:00",
                                               "delivery_mode": "scheduled_noon"}, **identity)
    contexts = load_prior_report_contexts(db, storage_root=root, snapshot=current)["contexts"]
    assert all(item["status"] == "unavailable" for item in contexts.values())
    register(db, root, name="previous-day", trade_date="2026-10-06", generated_at=yesterday,
             metadata={"analysis_cutoff": "2026-10-06T10:35:00+08:00", "output_mode": "candidate", "publish_allowed": False, "quality_eligible": True},
             source_refs=[{"source": "verified_prior_report_context", "source_ref": "older-history"}],
             **identity)
    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=current)
    result = attach_prior_report_contexts(current, loaded, storage_root=root)
    selected = result["prior_report_contexts"]["contexts"]["daily"]
    assert selected["report_id"] == "report-previous-day" and selected["status"] == "verified"
    assert selected["accepted_authority"] is False


WEEK_END = date(2026, 12, 11)


def macro_snapshot(day="2026-12-14"):
    return {**snapshot(), "report_kind": "gold_macro_daily", "trade_date": day,
            "snapshot_time": f"{day}T01:30:00+00:00"}


def register_system_weekly(db, root, *, friday=WEEK_END, generation_delay=timedelta(days=2, hours=3),
                           historical_replay=False, has_artifact_clock=True,
                           body="# 黄金宏观周报\n\n周末冻结的完整观点。\n"):
    AnalysisBase.metadata.create_all(db.connection())
    caller, run_uuid, report_id = period_identity(friday, "weekly")
    run_id = str(run_uuid)
    generated = datetime.combine(friday, datetime.min.time(), tzinfo=timezone.utc) + generation_delay
    available = generated + timedelta(minutes=30)
    cutoff = generated - timedelta(minutes=10)
    digest = sha256(body.encode("utf-8")).hexdigest()
    audit = LLMCallAudit(
        call_id=run_id, status="success", caller=caller, request_sha256="a" * 64,
        report_id=report_id, run_id=run_id, snapshot_id=report_id, trade_date=friday,
        response_text=body, response_sha256=digest, created_at=generated,
    )
    db.add(audit)
    db.flush()
    packet = dict(report_id=report_id, run_id=run_id, trade_date=str(friday), report_type=caller,
                  cadence="weekly", research_cutoff=cutoff.isoformat(), historical_replay=historical_replay)
    result = store_research_bundle(
        db, root, packet, audit, caller=caller, family=f"{caller}_markdown", title="黄金宏观周报",
        markdown=body, summary="周末研究", refs=[{"source_key": "weekly-prices", "sha256": "b" * 64}],
        metadata=dict(cadence="weekly", source_sha256=digest, evidence_sha256=canonical_sha256(packet)),
    )
    item = db.get(ReportItem, report_id)
    for row in (item, *item.artifacts):
        row.created_at = row.updated_at = available
    if not has_artifact_clock:
        next(artifact for artifact in item.artifacts if artifact.is_primary).generated_at = None
    db.commit()
    return item, Path(result["path"]), audit, body


@pytest.mark.parametrize("day", ["2026-12-14", "2026-12-16"])
@pytest.mark.parametrize("has_artifact_clock", [True, False])
def test_macro_binds_system_weekly_and_replays_frozen_body_offline(registry, day, has_artifact_clock):
    root, db = registry
    item, path, audit, body = register_system_weekly(db, root, has_artifact_clock=has_artifact_clock)
    current = macro_snapshot(day)
    daily_date = "2026-12-11" if day == "2026-12-14" else "2026-12-15"
    daily, _, daily_body = register(
        db, root, name="prior-morning", trade_date=daily_date,
        generated_at=datetime.fromisoformat(f"{daily_date}T02:00:00+00:00"),
        family="gold_macro_daily_markdown", report_type="gold_macro_daily",
        metadata={"output_mode": "candidate", "publish_allowed": False, "quality_eligible": True},
    )
    db.commit()
    attached = attach_prior_report_contexts(
        current, load_prior_report_contexts(db, storage_root=root, snapshot=current), storage_root=root,
    )
    weekly = attached["prior_report_contexts"]["contexts"]["weekly"]
    assert weekly["status"] == "verified"
    assert weekly["report_id"] == item.report_id and weekly["run_id"] == item.run_id
    assert weekly["snapshot_id"] == item.snapshot_id and weekly["trade_date"] == str(WEEK_END)
    assert weekly["actual_cutoff"] == item.report_metadata["analysis_cutoff"]
    assert weekly["generated_at"] == audit.created_at.isoformat()
    assert weekly["available_at"] == item.created_at.isoformat()
    assert weekly["generation_audit_id"] == audit.id and weekly["artifact_sha256"] == item.report_metadata["artifact_sha256"]
    assert weekly["verified_body_sha256"] == sha256(path.read_bytes()).hexdigest()
    assert weekly["body"] == body and weekly["provenance"] == item.source_refs
    assert weekly["data_category"] == "historical_opinion"
    assert weekly["formal_state_authority"] is weekly["accepted_authority"] is False
    assert item.report_metadata["publish_allowed"] is item.report_metadata["execution_ready"] is False
    assert attached["input_snapshot_ids"] == {"prior_report_daily": daily.snapshot_id, "prior_report_weekly": item.snapshot_id}
    assert attached["prior_report_contexts"]["contexts"]["daily"]["body"] == daily_body

    frozen = json.loads(json.dumps(attached, ensure_ascii=False))
    db.close()
    replay = attach_prior_report_contexts(frozen, frozen["prior_report_contexts"], storage_root=root)
    assert replay == attached
    projected = prior_report_context_model_input(replay)["contexts"]["weekly"]
    assert projected["body"] == body and projected["report_id"] == item.report_id
    assert projected["accepted_authority"] is projected["formal_state_authority"] is False
    replay["trade_date"] = "2026-12-21"
    assert prior_report_context_model_input(replay)["contexts"]["weekly"]["reason_code"] == "attached_weekly_research_receipt_invalid"


@pytest.mark.parametrize(("damage", "reason"), [
    ("unregistered", "no_matching_report"),
    ("failed", "quality_blocked"),
    ("withdrawn", "weekly_research_withdrawn"),
    ("purged_companion", "weekly_research_withdrawn"),
    ("historical_replay", "unsupported_data_status"),
    ("audit_failed", "weekly_research_generation_audit_invalid"),
    ("audit_wrong_day", "weekly_research_generation_audit_invalid"),
    ("not_weekend", "weekly_research_not_generated_on_weekend"),
    ("late_companion", "registry_revision_not_available_before_cutoff"),
    ("changed_main", "stored_byte_size_mismatch"),
    ("changed_structured", "weekly_research_bundle_invalid"),
    ("changed_frozen", "weekly_research_bundle_invalid"),
])
def test_ineligible_system_weekly_never_uses_older_or_other_weekly_report(registry, damage, reason):
    root, db = registry
    current = macro_snapshot()
    register_system_weekly(db, root, friday=WEEK_END - timedelta(days=7))
    register(db, root, name="other-weekly-family", trade_date=str(WEEK_END), cadence="weekly",
             generated_at=datetime(2026, 12, 13, 12, tzinfo=timezone.utc))
    delay = timedelta(days=3, hours=1) if damage == "not_weekend" else timedelta(days=2, hours=3)
    item, path, audit, _ = register_system_weekly(
        db, root, generation_delay=delay, historical_replay=damage == "historical_replay",
    )
    if damage == "unregistered":
        db.delete(item)
    elif damage == "failed":
        item.report_metadata = {**item.report_metadata, "generation_status": "failed"}
    elif damage == "withdrawn":
        item.report_metadata = {**item.report_metadata, "publication_status": "withdrawn"}
    elif damage == "purged_companion":
        next(artifact for artifact in item.artifacts if not artifact.is_primary).artifact_metadata = {
            "output_cleanup": {"schema_version": 1, "status": "purged"},
        }
    elif damage == "audit_failed":
        audit.status = "failed"
    elif damage == "audit_wrong_day":
        audit.trade_date = WEEK_END - timedelta(days=7)
    elif damage == "late_companion":
        next(artifact for artifact in item.artifacts if not artifact.is_primary).updated_at = datetime.fromisoformat(
            current["snapshot_time"],
        )
    elif damage in {"changed_main", "changed_structured", "changed_frozen"}:
        name = {"changed_main": "analysis.md", "changed_structured": "structured_report.json",
                "changed_frozen": "frozen_inputs.json"}[damage]
        path.with_name(name).write_text("{}", encoding="utf-8")
    db.commit()

    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=current, allow_reviewed_candidates=True)
    checked = attach_prior_report_contexts(current, loaded, storage_root=root)
    weekly = prior_report_context_model_input(checked)["contexts"]["weekly"]
    assert weekly["status"] == "unavailable" and "body" not in weekly
    assert "prior_report_weekly" not in checked["input_snapshot_ids"]
    if damage == "unregistered":
        assert path.is_file() and weekly["reason_code"] == reason
    else:
        assert weekly["details"]["rejected_reason_counts"] == {reason: 1}


def test_system_weekly_does_not_relax_other_callers_and_rechecks_frozen_companions(registry):
    root, db = registry
    _, path, _, _ = register_system_weekly(db, root)
    current = macro_snapshot()
    other_caller = {**current, "report_kind": "gold_macro_options_composite"}
    generic = load_prior_report_contexts(db, storage_root=root, snapshot=other_caller)
    assert generic["contexts"]["weekly"]["details"]["rejected_reason_counts"] == {"publishability_not_proven": 1}

    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=current)
    late = deepcopy(loaded)
    late["contexts"]["weekly"]["available_at"] = current["snapshot_time"]
    assert attach_prior_report_contexts(current, late)["prior_report_contexts"]["contexts"]["weekly"]["reason_code"] == (
        "context_availability_not_verified_before_cutoff"
    )
    path.with_name("frozen_inputs.json").write_text("{}", encoding="utf-8")
    attached = attach_prior_report_contexts(current, loaded, storage_root=root)
    weekly = attached["prior_report_contexts"]["contexts"]["weekly"]
    assert weekly["reason_code"] == "weekly_research_bundle_invalid"
    assert "prior_report_weekly" not in attached["input_snapshot_ids"]


def test_weekly_audit_outage_preserves_the_verified_previous_morning(registry, monkeypatch):
    root, db = registry
    register_system_weekly(db, root)
    _, _, daily_body = register(
        db, root, name="prior-morning", trade_date=str(WEEK_END),
        generated_at=datetime(2026, 12, 11, 2, tzinfo=timezone.utc),
        family="gold_macro_daily_markdown", report_type="gold_macro_daily",
    )

    def unavailable(model, _):
        assert model is LLMCallAudit
        raise OperationalError(None, None, ConnectionError(), connection_invalidated=True)

    monkeypatch.setattr(db, "get", unavailable)
    loaded = load_prior_report_contexts(db, storage_root=root, snapshot=macro_snapshot())
    assert loaded["status"] == "partial"
    assert loaded["contexts"]["daily"]["body"] == daily_body
    assert loaded["contexts"]["weekly"]["failure_category"] == "database_unavailable"


def test_macro_daily_preparation_replays_system_weekly_messages_without_registry(registry):
    from apps.worker.pipelines.gold_macro_daily import prepare_gold_macro_daily
    from tests.analysis.test_input_validation import valid_snapshot

    root, db = registry
    monday = valid_snapshot(root)
    monday["gold_workflow"].update(
        reader_report_version="gold_reader.v4", reader_presentation="gold_reader.research.v1", production_shadow=True,
    )
    item, _, _, body = register_system_weekly(db, root, friday=date(2026, 10, 2))
    prepared = prepare_gold_macro_daily(monday, source_root=root, db_session=db)
    assert prepared["status"] == "prepared" and prepared["model_calls"] == 0
    weekly = prepared["model_input"]["prior_report_contexts"]["contexts"]["weekly"]
    assert weekly["report_id"] == item.report_id and weekly["body"] == body
    sent = json.loads(prepared["messages"][-1]["content"].split("\n", maxsplit=1)[1])
    assert sent["prior_report_contexts"]["contexts"]["weekly"]["body"] == body

    frozen = json.loads(json.dumps(prepared["snapshot"], ensure_ascii=False))
    db.close()
    replay = prepare_gold_macro_daily(frozen, source_root=root)
    assert replay["messages_sha256"] == prepared["messages_sha256"]


def test_weekly_review_checks_exact_previous_friday_and_excludes_a_comparison(registry):
    from apps.analysis.snapshots.report_continuity import previous_weekly_context
    root, db = registry
    item, path, audit, original = register_system_weekly(db, root)
    friday = WEEK_END + timedelta(days=7)
    cutoff = datetime(2026, 12, 20, 4, 10, tzinfo=timezone.utc)
    ctx = previous_weekly_context(db, root, friday, cutoff, item.report_id)
    assert ctx["status"] == "verified" and ctx["body"] == original
    assert ctx["generation_audit_id"] == audit.id
    assert ctx["accepted_authority"] is False and ctx["formal_state_authority"] is False
    assert previous_weekly_context(db, root, friday + timedelta(days=7), cutoff, item.report_id)["status"] == "unavailable"
    item.report_metadata = {**item.report_metadata, "comparison_of": "gold_macro_weekly:original"}
    db.flush()
    assert previous_weekly_context(db, root, friday, cutoff, item.report_id)["reason_code"] == "comparison_edition"
    day = load_prior_report_contexts(db, storage_root=root, snapshot=macro_snapshot())
    assert day["contexts"]["weekly"]["status"] == "unavailable"
