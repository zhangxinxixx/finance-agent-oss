"""Independent macro daily delivery using the existing research/output chain.

Acquisition, model authorization, task ownership and DB commit remain with the
caller. Preparation performs no inference. Generation requires an explicit
gateway and never instantiates a default model client.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from apps.analysis.agents.coordinator import coordinate_agent_outputs
from apps.analysis.agents.research_input import (
    CLI_BUNDLE_SYNTHESIS_MAX_CHARS,
    RESEARCH_PRESENTATION_VERSION,
    SYNTHESIS_INPUT_MAX_CHARS,
    ResearchInputTooLarge,
    encode,
    input_metrics,
)
from apps.analysis.agents.research_synthesis import (
    _build_messages, _build_prompt_payload, enrich_research_coordinator,
)
from apps.analysis.agents.schemas import AgentOutput
from apps.analysis.snapshots.input_validation import prepare_analysis_inputs, research_report_rejection_reasons
from apps.output.final_report import _safe_artifact_dir, write_final_report
from apps.renderer.markdown.gold_reader import reader_audit_details, reader_sections, render_reader_report


class MacroDailySnapshotContractError(ValueError):
    """The frozen snapshot belongs to an unsupported reader contract."""


def prepare_gold_macro_daily(
    snapshot: dict, *, source_root: Path, archive_refs=(), db_session=None,
    prior_report_root: Path | None = None, report_storage_root: Path | None = None,
    allow_reviewed_candidates: bool = False,
    bundle_mode: bool = False, system_reports_only: bool = False,
) -> dict[str, Any]:
    """Read selected existing archives/registry and freeze messages, with no model.

    Registry session and archive selection are explicit; generation only rechecks
    the resulting frozen input and never reloads today's registry into history.
    """
    candidate = deepcopy(snapshot)
    flow = candidate.get('gold_workflow') or {}
    if (candidate.get('asset') != 'XAUUSD'
            or flow.get('reader_report_version') != 'gold_reader.v4'
            or flow.get('reader_presentation') != RESEARCH_PRESENTATION_VERSION):
        raise MacroDailySnapshotContractError('macro_daily_requires_verified_v4_research_contract')
    candidate['report_kind'] = 'gold_macro_daily'
    if db_session is not None:
        from apps.worker.gold_factor_evidence import attach_gold_factor_study
        candidate = attach_gold_factor_study(candidate, db_session, storage_root=report_storage_root or source_root)
    from apps.worker.macro_daily_inputs import attach_macro_daily_inputs
    candidate = attach_macro_daily_inputs(candidate, source_root=source_root,
                                          archive_refs=archive_refs, db_session=db_session,
                                          prior_report_root=prior_report_root,
                                          allow_reviewed_candidates=allow_reviewed_candidates,
                                          system_reports_only=system_reports_only)
    if db_session is not None:
        from apps.worker.gold_factor_evidence import attach_morning_close
        candidate = attach_morning_close(candidate, db_session)
    if "external_market_odds_context" not in candidate:
        from apps.worker.market_odds_evidence import load_market_odds_research_context
        pm_ctx = load_market_odds_research_context(
            storage_root=report_storage_root or source_root,
            cutoff=candidate.get("snapshot_time"),
        )
        if pm_ctx.get("status") == "available":
            candidate["external_market_odds_context"] = pm_ctx
    from apps.worker.policy_liquidity_evidence import as_of as policy_as_of
    from apps.analysis.snapshots.input_validation import _time
    cutoff = _time(candidate.get("snapshot_time"))
    if cutoff:
        context = policy_as_of(report_storage_root or source_root, cutoff, compact=True)
        previous = candidate.get("policy_liquidity")
        if previous is not None and previous != context:
            raise MacroDailySnapshotContractError("policy_liquidity_input_mismatch")
        if context:
            candidate["policy_liquidity"] = context
            candidate.setdefault("input_snapshot_ids", {})["policy_liquidity"] = context["snapshot_id"]
    prepared = prepare_analysis_inputs(candidate, storage_root=source_root, prior_report_root=prior_report_root)
    result = {'status': 'blocked', 'snapshot': prepared,
              'model_calls': 0, 'execution_ready': False,
              'source_roots': {'raw': str(source_root.resolve()),
                               'prior_reports': str((prior_report_root or source_root).resolve())}}
    if not prepared['input_validation']['can_analyze']:
        return result
    coordinator = coordinate_agent_outputs(
        prepared, macro_output=None, options_output=None, risk_output=None,
        created_at=datetime.fromisoformat(prepared['snapshot_time'].replace('Z', '+00:00')),
    )
    result['coordinator'] = coordinator.model_dump(mode='json')
    try:
        payload = _build_prompt_payload(
            prepared,
            coordinator,
            max_chars=CLI_BUNDLE_SYNTHESIS_MAX_CHARS if bundle_mode else SYNTHESIS_INPUT_MAX_CHARS,
        )
        messages = _build_messages(payload)
    except ResearchInputTooLarge as exc:
        result.update(reason='research_input_budget_exceeded', detail=str(exc), truncation=False)
        return result
    result.update(status='prepared', model_input=payload, messages=messages,
                  input_metrics=input_metrics(payload),
                  message_characters=sum(len(m['content']) for m in messages),
                  messages_sha256=sha256(encode(messages).encode()).hexdigest())
    return result


def generate_gold_macro_daily(
    prepared: dict, *, source_root: Path, storage_root: Path, gateway: Any,
    prior_report_root: Path | None = None,
    on_research_result=None,
    on_generation_result=None,
    before_review=None,
    generation_checkpoint: dict | None = None,
    scheduled_for: datetime | None = None,
    allow_repairs: bool = False,
    allow_review_revision: bool = False,
) -> dict[str, Any]:
    """Generate/review one candidate; rejected drafts never produce a report bundle.

    No collection, scheduler, implicit DB or publication occurs here. The caller
    supplies its authorized, bounded gateway and retains task_steps/call audit.
    Format/quality repair is disabled here: at most one generation and one
    reviewer invocation traverse the normal input-binding chain.
    Existing output directories stop before inference to avoid paid reruns.
    """
    if gateway is None or not callable(getattr(gateway, 'chat_sync', gateway)):
        raise ValueError('explicit_authorized_gateway_required')
    if getattr(getattr(gateway, 'config', None), 'fallback_providers', ()):
        raise ValueError('macro_daily_requires_gateway_without_fallback')
    snapshot = prepared['snapshot']
    target = _safe_artifact_dir(storage_root, artifact_type='gold_macro_daily', asset='XAUUSD',
                               trade_date=snapshot['trade_date'], run_id=snapshot['run_id'])
    if target.exists():
        raise FileExistsError('macro daily run already has artifacts; read the existing bundle')
    # Recheck raw hashes, the complete projection and method files before billing.
    prepared_limit = ((prepared.get('model_input') or {}).get('input_contract') or {}).get('size_limit_chars')
    recheck_bundle_mode = bool(isinstance(prepared_limit, int) and prepared_limit > SYNTHESIS_INPUT_MAX_CHARS)
    if recheck_bundle_mode and not getattr(gateway, 'supports_evidence_bundle', False):
        raise ValueError('oversize_bundle_input_requires_bundle_capable_gateway')
    current = prepare_gold_macro_daily(
        snapshot,
        source_root=source_root,
        report_storage_root=storage_root,
        prior_report_root=prior_report_root,
        bundle_mode=recheck_bundle_mode,
    )
    if prepared.get('source_roots', current['source_roots']) != current['source_roots']:
        raise ValueError('frozen_macro_daily_source_roots_changed')
    if current['status'] != 'prepared':
        return {'status': 'blocked', 'reason': 'input_validation_blocked', 'model_calls': 0}
    if (current['model_input'] != prepared.get('model_input')
            or current['messages'] != prepared.get('messages')
            or current['snapshot']['input_validation'] != snapshot['input_validation']):
        raise ValueError('frozen_macro_daily_input_changed')
    output = enrich_research_coordinator(
        current['snapshot'], AgentOutput.model_validate(current['coordinator']), gateway=gateway,
        allow_repairs=allow_repairs,
        allow_review_revision=allow_review_revision,
        generation_checkpoint=generation_checkpoint,
        on_generation_result=(lambda generation: on_generation_result(current, generation))
        if on_generation_result is not None else None,
        before_review=before_review,
    )
    if on_research_result is not None:
        on_research_result(current, output)
    return complete_gold_macro_daily(current, output, storage_root=storage_root, scheduled_for=scheduled_for)


def complete_gold_macro_daily(prepared: dict, output: AgentOutput, *, storage_root: Path,
                              scheduled_for: datetime | None = None) -> dict[str, Any]:
    """Persist a matching reviewed result with the original immutable writer."""
    snapshot = prepared['snapshot']
    reasons = research_report_rejection_reasons(snapshot, output)
    if output.snapshot_id != snapshot['snapshot_id']:
        reasons.append('coordinator_snapshot_mismatch')
    if reasons:
        return {'status': 'blocked', 'reasons': sorted(set(reasons)),
                'coordinator': output.model_dump(mode='json'), 'execution_ready': False}
    sections = reader_sections(snapshot, {'coordinator': output}, {})
    delivery = 'scheduled_morning' if scheduled_for is not None else 'manual'
    label = '上午定时研究候选' if scheduled_for is not None else '手动研究候选'
    basis = snapshot.get('noon_market_basis') if scheduled_for is not None else None
    if basis:
        label = '上午研究 · 已收盘行情'
    title = '黄金宏观早报' if scheduled_for is not None else '黄金宏观日报'
    markdown = render_reader_report(snapshot, sections, title=title, title_suffix=label)
    audit = reader_audit_details(snapshot, {'coordinator': output})
    synthesis = output.input_payload['research_synthesis']
    structured = {
        'schema_version': 'gold_macro_daily_bundle.v1',
        'rendering_version': 'gold_macro_daily.rendering.v1.4',
        'delivery_mode': delivery, 'scheduled_for': scheduled_for.isoformat() if scheduled_for is not None else None,
        **({'noon_market_basis': basis} if basis else {}),
        'report_type': 'gold_macro_daily',
        'snapshot_id': snapshot['snapshot_id'], 'run_id': snapshot['run_id'],
        'asset': snapshot['asset'], 'trade_date': snapshot['trade_date'],
        'analysis_cutoff': snapshot['snapshot_time'],
        'input_sha256': snapshot['input_validation']['input_sha256'],
        'model_input_sha256': prepared['input_metrics']['sha256'],
        'messages_sha256': prepared['messages_sha256'],
        'generation_status': synthesis['generation_status'],
        'review_status': synthesis['review_status'], 'quality_eligible': synthesis['quality_eligible'],
        'research_quality': 'not_evaluated', 'publish_allowed': False,
        'output_mode': 'candidate', 'execution_ready': False,
        'input_snapshot_ids': snapshot['input_snapshot_ids'], 'source_refs': snapshot['source_refs'],
        'content_sha256': {'final_report.md': sha256(markdown.encode()).hexdigest(),
                           'audit_report.md': sha256(audit.encode()).hexdigest()},
        'sections': sections, 'analysis_input': snapshot,
        'coordinator': output.model_dump(mode='json'),
    }
    bundle = write_final_report(
        storage_root=storage_root, artifact_type='gold_macro_daily', asset='XAUUSD',
        trade_date=snapshot['trade_date'], run_id=snapshot['run_id'], markdown=markdown,
        audit_markdown=audit, structured_report=structured,
    )
    return {'status': 'generated', 'report_id': f"gold_macro_daily:{snapshot['run_id']}",
            'bundle': bundle, 'execution_ready': False, 'publish_allowed': False,
            'coordinator': output.model_dump(mode='json')}
