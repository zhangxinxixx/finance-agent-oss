"""A task-owned receipt for reading one rejected macro draft from its two model audits."""
import hashlib
import json
import re
from datetime import date
from uuid import uuid5

from sqlalchemy import select

from database.models.analysis import LLMCallAudit
from database.models.task import StepStatus, TaskStep


_DRAFT = 'macro_daily_model_draft'
_GENERATOR = 'research_synthesis.enrich_research_coordinator'
_REVIEWER = 'macro_causal_reviewer'


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _audit_json(text):
    if not isinstance(text, str):
        return {}
    raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip(), flags=re.IGNORECASE) if text.strip().startswith('```') else text
    try:
        obj = json.loads(raw)
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _issues(checks):
    if not isinstance(checks, list) or not all(isinstance(c, dict) and type(c.get('passed')) is bool for c in checks):
        return []
    failed = [c.get('reason') for c in checks if not c['passed']]
    return failed if all(isinstance(reason, str) and reason.strip() for reason in failed) else []


def _audit(db, receipt, *, generation, content):
    key, caller = ('generation', _GENERATOR) if generation else ('review', _REVIEWER)
    expected = receipt[key]
    fields = [LLMCallAudit.response_sha256, LLMCallAudit.response_text, LLMCallAudit.model_resolved]
    if content and generation and receipt.get('method_sha256'):
        message = LLMCallAudit.request_messages[1]
        fields.extend((message['role'].as_string().label('role'), message['content'].as_string().label('method')))
    query = select(*fields).where(
        LLMCallAudit.id == expected['id'], LLMCallAudit.caller == caller, LLMCallAudit.status == 'success',
        LLMCallAudit.snapshot_id == receipt['snapshot_id'], LLMCallAudit.run_id == receipt['run_id'],
        LLMCallAudit.trade_date == date.fromisoformat(receipt['trade_date']), LLMCallAudit.response_text.is_not(None),
    )
    if generation:
        query = query.where(LLMCallAudit.request_sha256 == receipt['request_sha256'])
    if 'response_sha256' in expected:
        query = query.where(LLMCallAudit.response_sha256 == expected['response_sha256'])
    return db.execute(query).one_or_none()


def record_macro_daily_model_draft(db, task, step, prepared, coordinator):
    """Stage provenance in the task's existing transaction; never alter its result."""
    syn = (coordinator.get('input_payload') or {}).get('research_synthesis') or {}
    review = syn.get('macro_review') or {}
    snap = prepared['snapshot']
    if (step.task_run_id != task.id or review.get('status') != 'needs_revision' or not _issues(review.get('checks'))
            or not coordinator.get('llm_audit_id') or not review.get('audit_id')
            or not task.snapshot_id or not snap.get('run_id') or not snap.get('trade_date') or not snap.get('snapshot_time')
            or snap.get('snapshot_id') != task.snapshot_id or coordinator.get('snapshot_id') != task.snapshot_id
            or not step.input_hash or prepared.get('messages_sha256') != step.input_hash):
        return False
    receipt = {'task_id': str(task.id), 'snapshot_id': task.snapshot_id, 'run_id': str(snap['run_id']),
               'trade_date': str(snap['trade_date']), 'as_of': snap['snapshot_time'], 'request_sha256': step.input_hash,
               'generation': {'id': coordinator['llm_audit_id']}, 'review': {'id': review['audit_id']}}
    messages = prepared.get('messages') or []
    if (len(messages) == 3 and [msg.get('role') for msg in messages] == ['system', 'user', 'user']
            and messages[1]['content'].startswith('# 黄金宏观日报研究与表达方法\n')):
        receipt['method_sha256'] = _sha(messages[1]['content'])
    gen = _audit(db, receipt, generation=True, content=True)
    rev = _audit(db, receipt, generation=False, content=True)
    if not gen or not rev or _sha(gen.response_text) != gen.response_sha256 or _sha(rev.response_text) != rev.response_sha256:
        return False
    body = _audit_json(gen.response_text).get('reader_narrative')
    checked_body = (syn.get('analysis') or {}).get('reader_narrative')
    if (not isinstance(body, str) or not body.strip() or not isinstance(checked_body, str)
            or body.strip() != checked_body.strip()
            or _audit_json(rev.response_text).get('checks') != review['checks']):
        return False
    receipt['body_sha256'] = _sha(body)
    receipt['generation']['response_sha256'] = gen.response_sha256
    receipt['review']['response_sha256'] = rev.response_sha256
    receipt_id = uuid5(task.id, _DRAFT)
    encoded = json.dumps(receipt, ensure_ascii=False, sort_keys=True)
    existing = db.get(TaskStep, receipt_id)
    if existing:
        return existing.output_json == encoded
    db.add(TaskStep(id=receipt_id, task_run_id=task.id, name=_DRAFT, status=StepStatus.success, output_json=encoded))
    return True


def read_macro_daily_model_draft(db, task, *, include_method=True):
    row = db.scalar(select(TaskStep.output_json).where(TaskStep.id == uuid5(task.id, _DRAFT),
        TaskStep.task_run_id == task.id, TaskStep.name == _DRAFT, TaskStep.status == StepStatus.success))
    receipt = _audit_json(row)
    if (receipt.get('task_id') != str(task.id) or not task.snapshot_id or receipt.get('snapshot_id') != task.snapshot_id
            or not all(isinstance(receipt.get(key), str) and receipt[key]
                       for key in ('as_of', 'run_id', 'trade_date', 'body_sha256', 'request_sha256'))
            or not all(isinstance(receipt.get(stage), dict) and receipt[stage].get('response_sha256')
                       for stage in ('generation', 'review'))):
        return None
    try:
        gen = _audit(db, receipt, generation=True, content=include_method)
        rev = _audit(db, receipt, generation=False, content=False)
    except (KeyError, TypeError, ValueError):
        return None
    if not gen or not rev:
        return None
    if _sha(gen.response_text) != gen.response_sha256 or _sha(rev.response_text) != rev.response_sha256:
        return None
    body = _audit_json(gen.response_text).get('reader_narrative')
    issues = _issues(_audit_json(rev.response_text).get('checks'))
    if not isinstance(body, str) or _sha(body) != receipt['body_sha256'] or not issues:
        return None
    method = None
    if (include_method and receipt.get('method_sha256') and gen.role == 'user' and isinstance(gen.method, str)
            and _sha(gen.method) == receipt['method_sha256']):
        method = gen.method
    return {'task_id': str(task.id), 'trade_date': receipt['trade_date'], 'as_of': receipt['as_of'],
            'model': gen.model_resolved, 'body_markdown': body, 'review_issues': issues, 'method_markdown': method,
            'review_status': 'needs_revision', 'publish_allowed': False}
