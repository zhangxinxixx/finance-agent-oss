"""Write-once research delivery. No commit, rollback, files, or business calculation.

Reads return detached ORM records from SELECT mappings, so a stale identity map
cannot hide source changes and dirty caller objects are never refreshed/flushed.
The API owns its separate committed-reader session and completion-status policy.
"""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
import json
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, make_transient_to_detached

from apps.runtime.output_disposition import is_output_purged
from database.models.analysis import AgentOutput, AnalysisSnapshot
from database.models.research_workbench_results import ResearchWorkbenchResult
from database.models.task import TaskRun


SCHEMA_VERSION = "research_workbench_result.v1"
MAX_RESULTS = 100


class ResearchWorkbenchResultError(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class ResearchWorkbenchResultList(list):
    """Verified candidates plus per-record failures for an API partial response.

    TaskRun completion is deliberately not a DAO policy; the API must check it.
    """

    def __init__(self):
        super().__init__()
        self.rejected_results: list[dict[str, str]] = []

    @property
    def reason_codes(self) -> list[str]:
        return sorted({item["reason"] for item in self.rejected_results})


def _fail(reason):
    raise ResearchWorkbenchResultError(reason)


def _text(value, reason, maximum=255):
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > maximum:
        _fail(reason)
    return value


def _json(value):
    # Reject non-JSON objects and non-string keys rather than silently coercing
    # them. The encoding also matches existing snapshot/AgentOutput hashes.
    def check(item):
        if isinstance(item, dict):
            if any(not isinstance(key, str) for key in item):
                _fail("invalid_json")
            for child in item.values():
                check(child)
        elif isinstance(item, list):
            for child in item:
                check(child)
        elif item is not None and type(item) not in (str, int, float, bool):
            _fail("invalid_json")
    check(value)
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError, OverflowError):
        _fail("invalid_json")


def _hash(value):
    return sha256(_json(value).encode("utf-8")).hexdigest()


def _aware(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _fail("produced_at_invalid")
    return value.astimezone(UTC)


def _hash_text(value):
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        _fail("source_binding_invalid")
    return value


def _validate_payload(payload, snapshot_id, run_id, trade_date):
    from apps.contracts.research_evidence import ResearchEvidenceCollectionV1
    from apps.contracts.research_identity import ResearchIdentityV1
    from apps.contracts.research_workbench import FACTOR_REGISTRY, WorkbenchSections

    allowed = {"schema_version", "default_view_id", "status", "views", "fulltext", "reason_codes", "execution_allowed"}
    if not isinstance(payload, dict) or set(payload) != allowed:
        _fail("payload_invalid")
    if payload["schema_version"] != SCHEMA_VERSION or payload["execution_allowed"] is not False:
        _fail("payload_contract_invalid")
    if payload["status"] not in ("ready", "partial", "blocked"):
        _fail("payload_status_invalid")
    _text(payload["default_view_id"], "default_view_invalid", 128)
    reasons = payload["reason_codes"]
    if not isinstance(reasons, list):
        _fail("reason_codes_invalid")
    for reason in reasons:
        _text(reason, "reason_codes_invalid")
    views = payload["views"]
    if not isinstance(views, list) or not 1 <= len(views) <= 16:
        _fail("views_invalid")
    ids = set()
    factors = {item[0] for item in FACTOR_REGISTRY}
    fields = {"view_id", "label", "horizon_key", "horizon_label", "scenario_key", "scenario_label", "sections",
              "focus_factor_ids", "factor_conclusion_ids", "research_identity", "research_evidence"}
    for view in views:
        if not isinstance(view, dict) or set(view) != fields:
            _fail("view_invalid")
        view_id = _text(view["view_id"], "view_id_invalid", 128)
        if view_id in ids:
            _fail("duplicate_view_id")
        ids.add(view_id)
        _text(view["label"], "view_label_invalid")
        for key in ("horizon_key", "horizon_label", "scenario_key", "scenario_label"):
            if view[key] is not None:
                _text(view[key], "view_metadata_invalid")
        if ((view["horizon_key"] is None) != (view["horizon_label"] is None)
                or (view["scenario_key"] is None) != (view["scenario_label"] is None)):
            _fail("view_metadata_invalid")
        focus = view["focus_factor_ids"]
        conclusions = view["factor_conclusion_ids"]
        if (not isinstance(focus, list) or any(not isinstance(v, str) or v not in factors for v in focus)
                or len(focus) != len(set(focus)) or not isinstance(conclusions, dict)
                or any(key not in factors for key in conclusions)):
            _fail("factor_binding_invalid")
        for conclusion in conclusions.values():
            _text(conclusion, "factor_binding_invalid")
        try:
            WorkbenchSections.model_validate(view["sections"], strict=True)
            identity = (ResearchIdentityV1.model_validate(view["research_identity"], strict=True)
                        if view["research_identity"] is not None else None)
            evidence = (ResearchEvidenceCollectionV1.model_validate(view["research_evidence"])
                        if view["research_evidence"] is not None else None)
        except ValidationError:
            _fail("view_contract_invalid")
        if identity is not None and (identity.snapshot_id != snapshot_id or identity.run_id != run_id
                                     or identity.trade_date != trade_date.isoformat()):
            _fail("research_identity_mismatch")
        if evidence is not None:
            if evidence.binding.snapshot_id != snapshot_id or evidence.binding.run_id != run_id:
                _fail("research_evidence_binding_mismatch")
            if any(value not in {item.conclusion_id for item in evidence.conclusions} for value in conclusions.values()):
                _fail("factor_conclusion_missing")
        elif conclusions:
            _fail("factor_evidence_missing")
    if payload["default_view_id"] not in ids:
        _fail("default_view_missing")
    fulltext = payload["fulltext"]
    if fulltext is not None:
        if (not isinstance(fulltext, dict) or set(fulltext) != {"title", "markdown", "content_hash"}
                or not isinstance(fulltext["title"], str) or not isinstance(fulltext["markdown"], str)):
            _fail("fulltext_invalid")
        if sha256(fulltext["markdown"].encode("utf-8")).hexdigest() != fulltext["content_hash"]:
            _fail("fulltext_hash_mismatch")


def _bindings(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        _fail("source_bindings_missing")
    normalized = []
    seen = set()
    required = {"agent_output_id", "agent_name", "module", "version", "payload_sha256"}
    for binding in value:
        if not isinstance(binding, dict) or not required <= set(binding) or set(binding) - required - {"role"}:
            _fail("source_binding_invalid")
        row = dict(binding)
        for key, limit in (("agent_output_id", 36), ("agent_name", 64), ("module", 64), ("version", 16)):
            _text(row[key], "source_binding_invalid", limit)
        if "role" in row:
            _text(row["role"], "source_binding_invalid", 128)
        _hash_text(row["payload_sha256"])
        if row["agent_output_id"] in seen:
            _fail("duplicate_source_binding")
        seen.add(row["agent_output_id"])
        normalized.append(row)
    return sorted(normalized, key=lambda item: item["agent_output_id"])


def _one(session, model, *conditions):
    return session.execute(select(model.__table__).where(*conditions)).mappings().one_or_none()


def _parents(session, snapshot_id, run_id, bindings):
    snapshot = _one(session, AnalysisSnapshot, AnalysisSnapshot.snapshot_id == snapshot_id)
    if snapshot is None:
        _fail("snapshot_missing")
    if snapshot["run_id"] != run_id:
        _fail("snapshot_run_mismatch")
    try:
        run_uuid = UUID(run_id)
    except (ValueError, TypeError, AttributeError):
        _fail("run_id_invalid")
    if str(run_uuid) != run_id:
        _fail("run_id_invalid")
    task = _one(session, TaskRun, TaskRun.id == run_uuid)
    if task is None:
        _fail("task_run_missing")
    if task["snapshot_id"] != snapshot_id or task["trade_date"] != snapshot["trade_date"].isoformat():
        _fail("task_run_binding_mismatch")
    if not isinstance(snapshot["payload"], dict) or _hash(snapshot["payload"]) != snapshot["payload_sha256"]:
        _fail("snapshot_hash_mismatch")
    for key in ("snapshot_id", "run_id", "asset", "trade_date"):
        expected = snapshot[key].isoformat() if key == "trade_date" else snapshot[key]
        if snapshot["payload"].get(key) != expected:
            _fail("snapshot_payload_identity_mismatch")
    for binding in bindings:
        source = _one(session, AgentOutput, AgentOutput.id == binding["agent_output_id"])
        if source is None:
            _fail("source_output_missing")
        if is_output_purged(source["payload"]) or str(source["status"]).strip().lower() == "purged":
            _fail("source_output_purged")
        if (source["snapshot_id"] != snapshot_id or source["run_id"] != run_id
                or source["analysis_snapshot_db_id"] != snapshot["id"] or source["asset"] != snapshot["asset"]
                or source["trade_date"] != snapshot["trade_date"]
                or any(source[key] != binding[key] for key in ("agent_name", "module", "version"))):
            _fail("source_output_binding_mismatch")
        if (not isinstance(source["payload"], dict) or _hash(source["payload"]) != source["payload_sha256"]
                or source["payload_sha256"] != binding["payload_sha256"]):
            _fail("source_output_hash_mismatch")
        for key in ("snapshot_id", "run_id", "asset", "trade_date", "agent_name", "module", "version"):
            expected = source[key].isoformat() if key == "trade_date" else source[key]
            if key in source["payload"] and source["payload"][key] != expected:
                _fail("source_payload_identity_mismatch")
    return snapshot


def _content_hash(values):
    content = {key: value for key, value in values.items() if key not in {"result_id", "content_hash"}}
    content["trade_date"] = content["trade_date"].isoformat()
    content["produced_at"] = _aware(content["produced_at"]).isoformat()
    return _hash(content)


def _result_id(snapshot_id, run_id):
    return str(uuid5(NAMESPACE_URL, _json([SCHEMA_VERSION, snapshot_id, run_id])))


def _verified(session, values):
    if values is None:
        return None
    values = dict(values)
    if _content_hash(values) != values["content_hash"]:
        _fail("result_hash_mismatch")
    if (values["result_id"] != _result_id(values["snapshot_id"], values["run_id"])
            or values["schema_version"] != SCHEMA_VERSION or values["execution_allowed"] is not False
            or not isinstance(values["payload"], dict) or values["status"] != values["payload"].get("status")):
        _fail("result_contract_invalid")
    bindings = _bindings(values["source_bindings"])
    snapshot = _parents(session, values["snapshot_id"], values["run_id"], bindings)
    if (values["snapshot_db_id"] != snapshot["id"] or values["snapshot_content_hash"] != snapshot["payload_sha256"]
            or values["asset"] != snapshot["asset"] or values["trade_date"] != snapshot["trade_date"]):
        _fail("result_snapshot_binding_mismatch")
    _validate_payload(values["payload"], values["snapshot_id"], values["run_id"], values["trade_date"])
    row = ResearchWorkbenchResult(**values)
    make_transient_to_detached(row)
    return row


def save_research_workbench_result(session: Session, *, snapshot_id, run_id, payload, producer_version,
                                   produced_at, source_bindings=None) -> ResearchWorkbenchResult:
    """Insert immediately without commit or flushing unrelated ORM state.

    PostgreSQL/SQLite ON CONFLICT handles competing inserts without rolling back
    the caller. Identical immutable envelopes return the winner; changes fail.
    """
    _text(snapshot_id, "snapshot_id_invalid")
    _text(run_id, "run_id_invalid")
    _text(producer_version, "producer_version_invalid", 128)
    produced_at = _aware(produced_at)
    payload = json.loads(_json(payload))
    bindings = _bindings(source_bindings)
    with session.no_autoflush:
        snapshot = _parents(session, snapshot_id, run_id, bindings)
        _validate_payload(payload, snapshot_id, run_id, snapshot["trade_date"])
        values = dict(
            result_id=_result_id(snapshot_id, run_id),
            schema_version=SCHEMA_VERSION, snapshot_id=snapshot_id, run_id=run_id,
            snapshot_db_id=snapshot["id"], snapshot_content_hash=snapshot["payload_sha256"],
            asset=snapshot["asset"], trade_date=snapshot["trade_date"], producer_version=producer_version,
            produced_at=produced_at, status=payload["status"], payload=payload, source_bindings=bindings,
            execution_allowed=False,
        )
        values["content_hash"] = _content_hash(values)
        conditions = (ResearchWorkbenchResult.snapshot_id == snapshot_id, ResearchWorkbenchResult.run_id == run_id)
        existing = _one(session, ResearchWorkbenchResult, *conditions)
        if existing is None:
            dialect = session.get_bind(mapper=ResearchWorkbenchResult).dialect.name
            if dialect == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            elif dialect == "sqlite":
                from sqlalchemy.dialects.sqlite import insert
            else:
                _fail("engine_unsupported")
            session.execute(insert(ResearchWorkbenchResult.__table__).values(**values).on_conflict_do_nothing(
                index_elements=["snapshot_id", "run_id"]
            ))
            existing = _one(session, ResearchWorkbenchResult, *conditions)
        row = _verified(session, existing)
        if row is None:
            _fail("concurrent_result_unavailable")
        if row.content_hash != values["content_hash"]:
            _fail("result_conflict")
        return row


def get_research_workbench_result(session: Session, result_id) -> ResearchWorkbenchResult | None:
    _text(result_id, "result_id_invalid", 36)
    with session.no_autoflush:
        return _verified(session, _one(session, ResearchWorkbenchResult, ResearchWorkbenchResult.result_id == result_id))


def find_research_workbench_result(session: Session, snapshot_id, run_id=None) -> ResearchWorkbenchResult | None:
    _text(snapshot_id, "snapshot_id_invalid")
    conditions = [ResearchWorkbenchResult.snapshot_id == snapshot_id]
    if run_id is not None:
        conditions.append(ResearchWorkbenchResult.run_id == _text(run_id, "run_id_invalid"))
    with session.no_autoflush:
        candidates = session.execute(select(ResearchWorkbenchResult.__table__).where(*conditions).limit(2)).mappings().all()
        if len(candidates) > 1:
            _fail("result_ambiguous")
        return _verified(session, candidates[0] if candidates else None)


def list_research_workbench_results(session: Session, *, asset="XAUUSD", limit=30,
                                    snapshot_id=None) -> ResearchWorkbenchResultList:
    _text(asset, "asset_invalid", 32)
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        _fail("limit_invalid")
    statement = select(ResearchWorkbenchResult.__table__).where(ResearchWorkbenchResult.asset == asset)
    if snapshot_id is not None:
        statement = statement.where(ResearchWorkbenchResult.snapshot_id == _text(snapshot_id, "snapshot_id_invalid"))
    statement = statement.order_by(ResearchWorkbenchResult.produced_at.desc(), ResearchWorkbenchResult.result_id.desc())
    with session.no_autoflush:
        results = ResearchWorkbenchResultList()
        for row in session.execute(statement.limit(limit)).mappings().all():
            try:
                results.append(_verified(session, row))
            except ResearchWorkbenchResultError as error:
                results.rejected_results.append({"result_id": row["result_id"], "reason": error.reason})
        return results
