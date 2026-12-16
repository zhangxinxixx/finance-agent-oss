"""Tracked manual/noon runs through existing research, task and report facilities.

Upstream collectors own ingestion. This worker selects an already persisted,
timely snapshot; it never relabels stale inputs or invokes the premarket graph.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
from pathlib import Path
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from apps.analysis.agents.research_input import SYNTHESIS_INPUT_MAX_CHARS
from apps.analysis.agents.schemas import AgentOutput
from apps.worker.pipelines.gold_macro_daily import (
    MacroDailySnapshotContractError, complete_gold_macro_daily, generate_gold_macro_daily, prepare_gold_macro_daily,
)
from apps.worker.report_registry_sink import register_gold_macro_daily_bundle
from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle
from database.models.analysis import AnalysisSnapshot
from database.models.task import TaskRun, TaskStatus, TaskStep, StepStatus
from database.queries.analysis import _sha256_hex


def research_slot(value, *, historical=False):
    stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('scheduled_time_requires_timezone')
    local = stamp.astimezone(ZoneInfo('Asia/Shanghai'))
    if local.weekday() >= 5:
        raise ValueError('not_a_weekday_morning_slot')
    clock = (local.hour, local.minute, local.second, local.microsecond)
    if historical and clock == (12, 0, 0, 0):
        return stamp.astimezone(timezone.utc), f'gold_macro_daily:noon:{local.date().isoformat()}'
    if historical and clock == (10, 35, 0, 0):
        return stamp.astimezone(timezone.utc), f'gold_macro_daily:morning:{local.date().isoformat()}'
    if clock != (10, 0, 0, 0):
        raise ValueError('not_a_weekday_morning_slot')
    return stamp.astimezone(timezone.utc), f'gold_macro_daily:morning-1000:{local.date().isoformat()}'


def _utc(value):
    # SQLAlchemy SQLite drops UTC offsets; these registry columns are UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def noon_evidence_gaps(prepared, cutoff, *, observation_run_id=None):
    """Check the verified bodies supplied to the model and the quote at the noon tick."""
    contexts = prepared['model_input']['prior_report_contexts']['contexts']
    missing = [f'prior_{cadence}' for cadence, context in contexts.items()
               if context.get('model_input_status') != 'included_full_body'
               and context.get('reason_code') not in {'no_matching_report', 'no_valid_report'}]
    snapshot = prepared['snapshot']
    spot = snapshot['input_validation']['domains']['spot']
    if spot.get('quote_available'):
        quoted_at = datetime.fromisoformat(snapshot['daily_research']['spot_anchor']['price_time'].replace('Z', '+00:00'))
        fresh = timedelta(0) <= cutoff - quoted_at <= timedelta(minutes=15)
    else:
        fresh = False
    basis = snapshot.get("noon_market_basis") or {}
    bar = (snapshot["daily_research"].get("dated_spot_observations") or {}).get("close_5m") or {}
    observation = (observation_run_id is not None and snapshot["run_id"] == str(observation_run_id)
                   and basis.get("kind") == "completed_5m"
                   and any(receipt["source"] == bar.get("source") for receipt in basis.get("receipts", []))
                   and bar.get("price") == basis.get("price")
                   and bar.get("observed_at") == basis.get("observed_at")
                   and timedelta(0) <= cutoff - datetime.fromisoformat(bar["observed_at"]) <= timedelta(minutes=15))
    if not fresh and not observation:
        missing.append('current_xauusd_quote')
    return missing


def run_scheduled_gold_macro_daily(db, *, scheduled_for, source_root, storage_root,
                                   prior_report_root, gateway=None, recover=False,
                                   use_warehouse_noon=False,
                                   allow_reviewed_candidates: bool = False,
                                   allow_repairs: bool = False,
                                   allow_review_revision: bool = False):
    cutoff, slot = research_slot(scheduled_for, historical=True)
    if slot.startswith('gold_macro_daily:morning:') and db.get(TaskRun, uuid.uuid5(uuid.NAMESPACE_URL, slot)) is None:
        raise ValueError('retired_morning_slot_requires_existing_run')
    if slot.startswith('gold_macro_daily:noon:'):
        historical_task = db.get(TaskRun, uuid.uuid5(uuid.NAMESPACE_URL, slot))
        if historical_task is None or historical_task.status != TaskStatus.success:
            raise ValueError('retired_noon_slot_requires_completed_run')
    return _run_gold_macro_daily(db, cutoff=cutoff, slot=slot, source_root=source_root,
        storage_root=storage_root, prior_report_root=prior_report_root, gateway=gateway, recover=recover,
        use_warehouse_noon=use_warehouse_noon,
        allow_reviewed_candidates=allow_reviewed_candidates,
        allow_repairs=allow_repairs,
        allow_review_revision=allow_review_revision)


def run_manual_gold_macro_daily(db, *, analysis_cutoff, snapshot, source_root, storage_root,
                               prior_report_root, gateway=None, recover=False,
                               allow_reviewed_candidates: bool = False,
                               allow_repairs: bool = False,
                               allow_review_revision: bool = False):
    """Catch up an explicitly frozen, registered snapshot at its actual cutoff.

    Manual runs may use snapshots registered after noon. They never backdate a
    registry row or change a snapshot's analysis time to qualify for a noon slot.
    A different cutoff requires a separately prepared/registered snapshot.
    """
    cutoff = datetime.fromisoformat(str(analysis_cutoff).replace('Z', '+00:00'))
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError('analysis_cutoff_requires_timezone')
    cutoff = cutoff.astimezone(timezone.utc)
    snapshot = deepcopy(snapshot)
    stamp = datetime.fromisoformat(snapshot['snapshot_time'].replace('Z', '+00:00'))
    if stamp.tzinfo is None or stamp.utcoffset() is None or stamp != cutoff:
        raise ValueError('manual_cutoff_must_match_frozen_snapshot')
    identity = f"{cutoff.isoformat()}:{snapshot['snapshot_id']}:{_sha256_hex(snapshot)}"
    slot = f'gold_macro_daily:manual:{uuid.uuid5(uuid.NAMESPACE_URL, identity)}'
    return _run_gold_macro_daily(db, cutoff=cutoff, slot=slot, source_root=source_root,
        storage_root=storage_root, prior_report_root=prior_report_root, gateway=gateway,
        recover=recover, manual_snapshot=snapshot,
        allow_reviewed_candidates=allow_reviewed_candidates,
        allow_repairs=allow_repairs,
        allow_review_revision=allow_review_revision)


def _run_gold_macro_daily(db, *, cutoff, slot, source_root, storage_root,
                         prior_report_root, gateway, recover, manual_snapshot=None,
                         use_warehouse_noon=False,
                         allow_reviewed_candidates: bool = False,
                         allow_repairs: bool = False,
                         allow_review_revision: bool = False):
    """One owner, one generation and one review, with durable phase boundaries."""
    manual = manual_snapshot is not None
    step_name = 'macro_daily_manual' if manual else 'macro_daily_noon'
    time_binding = {'analysis_cutoff' if manual else 'scheduled_for': cutoff.isoformat()}
    task_id = uuid.uuid5(uuid.NAMESPACE_URL, slot)
    binding = {**time_binding, 'source_root': str(Path(source_root).resolve()),
               'storage_root': str(Path(storage_root).resolve()),
               'prior_report_root': str(Path(prior_report_root).resolve())}
    if manual:
        binding.update(snapshot_id=manual_snapshot['snapshot_id'], snapshot_sha256=_sha256_hex(manual_snapshot),
                       snapshot_order_sha256=sha256(json.dumps(manual_snapshot, ensure_ascii=False).encode()).hexdigest())
    task = db.get(TaskRun, task_id)
    if task is not None:
        step = db.scalar(select(TaskStep).where(TaskStep.task_run_id == task_id, TaskStep.name == step_name))
        if step is None or json.loads(step.input_json) != binding:
            raise ValueError('manual_slot_binding_conflict' if manual else 'noon_slot_binding_conflict')
        if task.status == TaskStatus.success:
            # Re-verify the same files/registration; never manufacture a new ID.
            saved = json.loads(step.output_json)
            expected_mode = 'scheduled_noon' if slot.startswith('gold_macro_daily:noon:') else 'scheduled_morning'
            if not manual and saved.get('delivery_mode') != expected_mode:
                return {'status': 'blocked', 'reason': 'historical_noon_contract_unverified',
                        'task_id': str(task_id), 'report_id': saved.get('report_id'),
                        'scheduled_for': cutoff.isoformat(), 'new_model_calls': 0}
            register_gold_macro_daily_bundle(db, directory=Path(saved['directory']), storage_root=Path(storage_root))
            return {**saved, 'reused': True, 'new_model_calls': 0}
        if not recover:
            return {'status': 'blocked', 'reason': 'existing_slot_requires_explicit_recovery', 'task_id': str(task_id)}
        # Conditional claim prevents two recovery workers from spending at once.
        claimed = db.execute(update(TaskRun).where(
            TaskRun.id == task_id, TaskRun.status.in_([TaskStatus.blocked, TaskStatus.failed]),
        ).values(status=TaskStatus.running))
        db.commit()
        if claimed.rowcount != 1:
            return {'status': 'blocked', 'reason': 'slot_running_or_uncertain', 'task_id': str(task_id)}
    else:
        task = TaskRun(id=task_id, name=slot, task_type='gold_macro_daily_manual'
                       if manual else 'gold_macro_daily_noon', status=TaskStatus.running,
                       trade_date=cutoff.astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat(),
                       started_at=datetime.now(timezone.utc), current_stage='prepare')
        step = TaskStep(task_run_id=task_id, name=step_name, stage='prepare', status=StepStatus.running,
                        input_json=json.dumps(binding), retryable=False, retry_count=0)
        db.add_all([task, step])
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return {'status': 'blocked', 'reason': 'slot_already_claimed', 'task_id': str(task_id)}

    def finish(status, reason, **extra):
        result = {'status': status, 'reason': reason, 'task_id': str(task_id),
                  **time_binding, 'publish_allowed': False, 'execution_ready': False, **extra}
        task.status = TaskStatus.success if status == 'generated' else TaskStatus.blocked
        task.current_stage = step.stage = status
        task.ended_at = step.finished_at = datetime.now(timezone.utc)
        task.error_summary = None if status == 'generated' else reason
        step.status = StepStatus.success if status == 'generated' else StepStatus.blocked
        step.output_json = json.dumps(result, ensure_ascii=False)
        db.commit()
        return result

    checkpoint_root = Path(storage_root).resolve()/'outputs'/'gold_macro_daily_checkpoints'/str(task_id)

    def checkpoint_result(phase, current, **payload):
        path = checkpoint_root/f'{phase}.json'
        content = {'schema_version': 'macro_daily_checkpoint.v2', 'phase': phase,
                   'binding': binding, 'prepared': current, **payload}
        # Text encoding compares exact bytes, including object order. The JSON
        # encoding of the immutable writer canonicalizes keys on repeat writes.
        data = (json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
        write_immutable_artifact_bundle(
            [ImmutableArtifactItem(path=path, encoding='text', content=data)], storage_root=storage_root)
        refs = json.loads(step.artifact_refs) if step.artifact_refs else []
        ref = {'artifact_type': 'research_checkpoint', 'phase': phase,
               'file_path': str(path), 'sha256': sha256(data).hexdigest()}
        existing = next((r for r in refs if r.get('phase') == phase), None)
        if existing is not None and existing != ref:
            raise ValueError('checkpoint_reference_conflict')
        if existing is None:
            refs.append(ref)
        step.artifact_refs = json.dumps(refs)
        task.current_stage = step.stage = phase
        if phase == 'generation_attempt':
            step.output_ref = 'model_attempt_started'
        elif phase == 'review_attempt':
            step.output_ref = 'review_attempt_started'
        db.commit()  # Persist before any subsequent billable operation.

    try:
        checkpoints = {}
        refs = json.loads(step.artifact_refs) if step.artifact_refs else []
        for ref in refs:
            phase = ref.get('phase', 'reviewed')  # v1 saved only the final coordinator.
            if phase not in {'generation_attempt', 'generation', 'review_attempt', 'reviewed'} or phase in checkpoints:
                return finish('blocked', 'checkpoint_phase_mismatch')
            path = Path(ref['file_path']).resolve()
            expected = checkpoint_root/(f'{phase}.json' if 'phase' in ref else 'checkpoint.json')
            if path != expected:
                return finish('blocked', 'checkpoint_path_mismatch')
            content = path.read_bytes()
            if sha256(content).hexdigest() != ref['sha256']:
                return finish('blocked', 'checkpoint_hash_mismatch')
            saved = json.loads(content)
            if saved['binding'] != binding:
                return finish('blocked', 'checkpoint_binding_mismatch')
            if 'phase' in ref and (saved.get('phase') != phase
                                  or saved.get('schema_version') != 'macro_daily_checkpoint.v2'):
                return finish('blocked', 'checkpoint_phase_mismatch')
            if phase == 'generation' and not isinstance(saved.get('generation'), dict):
                return finish('blocked', 'checkpoint_generation_missing')
            checkpoints[phase] = saved
        saved = checkpoints.get('reviewed') or checkpoints.get('generation')
        if saved:
            prepared = saved['prepared']
            saved_bundle_mode = bool(getattr(gateway, 'supports_evidence_bundle', False)) or (
                ((prepared.get('model_input') or {}).get('input_contract') or {}).get('size_limit_chars', 0) > SYNTHESIS_INPUT_MAX_CHARS
            )
            current = prepare_gold_macro_daily(
                prepared['snapshot'],
                source_root=Path(source_root),
                report_storage_root=Path(storage_root),
                prior_report_root=Path(prior_report_root),
                bundle_mode=saved_bundle_mode,
            )
            if (current.get('status') != 'prepared'
                    or current.get('messages') != prepared['messages']
                    or current.get('model_input') != prepared['model_input']
                    or current.get('messages_sha256') != prepared['messages_sha256']
                    or step.input_hash != prepared['messages_sha256']
                    or current['source_roots'] != prepared['source_roots']
                    or current['snapshot']['input_validation'] != prepared['snapshot']['input_validation']
                    or any(item['prepared'] != prepared for item in checkpoints.values())):
                return finish('blocked', 'checkpoint_input_no_longer_verified')
        else:
            if step.output_ref in {'model_attempt_started', 'review_attempt_started'} or checkpoints:
                return finish('blocked', 'model_attempt_uncertain_requires_audit')
            if manual:
                row = db.scalar(select(AnalysisSnapshot).where(
                    AnalysisSnapshot.snapshot_id == manual_snapshot['snapshot_id'],
                    AnalysisSnapshot.asset == 'XAUUSD', AnalysisSnapshot.status.in_(['success', 'partial'])))
            else:
                lower = cutoff - timedelta(minutes=60)
                rows = db.scalars(select(AnalysisSnapshot).where(
                    AnalysisSnapshot.asset == 'XAUUSD', AnalysisSnapshot.trade_date == task.trade_date,
                    AnalysisSnapshot.status.in_(['success', 'partial']),
                    AnalysisSnapshot.snapshot_time <= cutoff,
                    AnalysisSnapshot.created_at <= cutoff,
                ).order_by(AnalysisSnapshot.snapshot_time.desc(), AnalysisSnapshot.snapshot_id.asc())).all()
                row = next((r for r in rows if (use_warehouse_noon or _utc(r.snapshot_time) >= lower)
                            and r.payload.get('gold_workflow', {}).get('reader_report_version') == 'gold_reader.v4'
                            and r.payload.get('gold_workflow', {}).get('reader_presentation') == 'gold_reader.research.v1'), None)
            if row is None:
                return finish('blocked', 'manual_snapshot_not_registered' if manual else 'no_timely_snapshot', new_model_calls=0)
            snapshot = manual_snapshot if manual else row.payload
            if (row.payload_sha256 != _sha256_hex(snapshot)
                    or row.payload_sha256 != _sha256_hex(row.payload)
                    or any(snapshot.get(k) != getattr(row, k) for k in ('snapshot_id', 'run_id', 'asset'))
                    or str(snapshot.get('trade_date')) != row.trade_date.isoformat()
                    or datetime.fromisoformat(snapshot['snapshot_time'].replace('Z', '+00:00')) != _utc(row.snapshot_time)):
                return finish('blocked', 'snapshot_registry_identity_mismatch', new_model_calls=0)
            if use_warehouse_noon:
                anchor = (snapshot.get('daily_research') or {}).get('spot_anchor') or {}
                quoted_at = anchor.get('price_time') if anchor.get('status') in {'verified', 'fresh', 'available'} else None
                current_quote = quoted_at and timedelta(0) <= cutoff - datetime.fromisoformat(quoted_at) <= timedelta(minutes=15)
                if _utc(row.snapshot_time) < lower or not current_quote:
                    from apps.worker.pipelines.gold_macro_noon_input import build_noon_observation, persist_noon_observation
                    observation = build_noon_observation(db, row, cutoff=cutoff, run_id=task_id, source_root=source_root)
                    if observation is not None:
                        persist_noon_observation(db, observation, storage_root)
                        snapshot = observation
                    elif _utc(row.snapshot_time) < lower:
                        return finish('blocked', 'no_timely_snapshot', new_model_calls=0)
            bind = db.get_bind()
            if not isinstance(bind, Engine):
                return finish('blocked', 'prior_registry_isolation_unavailable', new_model_calls=0)
            # Optional history must never abort the task's write transaction.
            # Binding to the Engine checks out a separate connection while db
            # still owns the snapshot/task connection. Never use a SAVEPOINT:
            # Session.begin_nested() can flush pending task writes first.
            with Session(bind=bind, autoflush=False) as prior_db:
                try:
                    prepared = prepare_gold_macro_daily(
                        snapshot,
                        source_root=Path(source_root),
                        db_session=prior_db,
                        report_storage_root=Path(storage_root),
                        prior_report_root=Path(prior_report_root),
                        system_reports_only=not manual,
                        allow_reviewed_candidates=allow_reviewed_candidates,
                        bundle_mode=bool(getattr(gateway, 'supports_evidence_bundle', False)),
                    )
                finally:
                    # Also release aborted read transactions. Creation/cleanup
                    # failures reach the worker's existing blocked-task path.
                    prior_db.rollback()
            task.snapshot_id = snapshot['snapshot_id']
            if prepared['status'] != 'prepared':
                return finish('blocked', 'input_not_ready', new_model_calls=0)
            # A fresh wrapper is insufficient: the frozen input must retain at
            # least one independently qualified domain after native freshness checks.
            domains = prepared['snapshot']['input_validation']['domains']
            if not any(v.get('status') in {'available', 'partial'} for v in domains.values() if isinstance(v, dict)):
                return finish('blocked', 'no_qualified_evidence', new_model_calls=0)
        if not manual:
            gaps = noon_evidence_gaps(prepared, cutoff, observation_run_id=task_id if use_warehouse_noon else None)
            if gaps:
                return finish('blocked', 'noon_evidence_incomplete', missing_inputs=gaps, new_model_calls=0)
        if 'reviewed' in checkpoints:
            result = complete_gold_macro_daily(prepared, AgentOutput.model_validate(saved['coordinator']),
                                              storage_root=Path(storage_root), scheduled_for=None if manual else cutoff)
        else:
            if 'review_attempt' in checkpoints or step.output_ref == 'review_attempt_started':
                return finish('blocked', 'review_attempt_uncertain_requires_audit', new_model_calls=0)
            if gateway is None:
                return finish('blocked', 'model_not_authorized', new_model_calls=0)
            if 'generation' not in checkpoints:
                step.input_hash = prepared['messages_sha256']
                checkpoint_result('generation_attempt', prepared)
            result = generate_gold_macro_daily(prepared, source_root=Path(source_root), storage_root=Path(storage_root),
                prior_report_root=Path(prior_report_root), gateway=gateway, scheduled_for=None if manual else cutoff,
                allow_repairs=allow_repairs,
                allow_review_revision=allow_review_revision,
                generation_checkpoint=checkpoints['generation']['generation'] if 'generation' in checkpoints else None,
                on_generation_result=lambda current, generation: checkpoint_result('generation', current, generation=generation),
                before_review=lambda: checkpoint_result('review_attempt', prepared),
                on_research_result=lambda current, output: checkpoint_result(
                    'reviewed', current, coordinator=output.model_dump(mode='json')))
        if result['status'] != 'generated':
            if 'research_review_not_accepted' in result.get('reasons', []):
                from database.queries.macro_daily_drafts import record_macro_daily_model_draft
                try:
                    with db.begin_nested():
                        record_macro_daily_model_draft(db, task, step, prepared, result.get('coordinator') or {})
                except SQLAlchemyError:
                    logging.getLogger(__name__).warning("Could not record draft provenance for %s", task.id, exc_info=True)
            return finish('blocked', 'research_not_eligible', quality_reasons=result.get('reasons', []))
        directory = Path(result['bundle']['paths'][0]).parent
        registration = register_gold_macro_daily_bundle(db, directory=directory, storage_root=Path(storage_root))
        task.final_result_id = registration['report_id']
        coordinator = result['coordinator']
        review = coordinator['input_payload']['research_synthesis'].get('macro_review') or {}
        return finish('generated', None, report_id=registration['report_id'], directory=str(directory),
                      delivery_mode='manual' if manual else 'scheduled_morning',
                      analysis_cutoff=prepared['snapshot']['snapshot_time'], recovered=bool(checkpoints),
                      data_coverage=prepared['snapshot']['input_validation']['domains'],
                      model={'provider': coordinator.get('llm_provider'), 'model': coordinator.get('llm_model'),
                             'generation_audit_id': coordinator.get('llm_audit_id'),
                             'generation_usage': coordinator.get('llm_usage'), 'review_audit_id': review.get('audit_id'),
                             'cost_usd': None, 'cost_status': 'read_from_gateway_audit_not_estimated'})
    except MacroDailySnapshotContractError as exc:
        db.rollback()
        return finish('blocked', str(exc), new_model_calls=0)
    except Exception as exc:
        db.rollback()
        return finish('blocked', 'worker_' + type(exc).__name__)
