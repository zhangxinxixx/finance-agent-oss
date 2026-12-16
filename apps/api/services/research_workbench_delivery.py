"""SELECT-only delivery of committed, attested research; never produce content."""
from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from pydantic import ValidationError

from apps.api.schemas.research_workbench import (
    ResearchWorkbenchFulltextV1, ResearchWorkbenchVersionsV1, WorkbenchDelivery,
    WorkbenchFulltextIdentity, WorkbenchVersion, WorkbenchView,
)
from apps.api.services.research_workbench_service import (
    WorkbenchReadError, _canonical, _evidence, _frozen, _reader, _time,
)
from database.models.task import TaskRun, TaskStatus
from database.queries.research_workbench_results import (
    ResearchWorkbenchResultError, find_research_workbench_result,
    get_research_workbench_result, list_research_workbench_results,
)


def validate_ids(**values):
    for key, value in values.items():
        limit = 36 if key == "result_id" else 128 if key == "view_id" else 255
        if value is not None and (not _canonical(value) or len(value) > limit):
            raise WorkbenchReadError("invalid_parameters", 422)


def select_result(session, *, result_id=None, snapshot_id=None, run_id=None, view_id=None):
    """No latest query, even when the requested tuple does not exist."""
    result = (get_research_workbench_result(session, result_id) if result_id is not None
              else find_research_workbench_result(session, snapshot_id, run_id))
    if result is None:
        return None, None
    if ((snapshot_id is not None and snapshot_id != result.snapshot_id)
            or (run_id is not None and run_id != result.run_id)):
        raise WorkbenchReadError("result_binding_mismatch")
    selected = view_id if view_id is not None else result.payload["default_view_id"]
    view = next((v for v in result.payload["views"] if v["view_id"] == selected), None)
    if view is None:
        raise WorkbenchReadError("result_view_mismatch")
    return result, view


def readable_snapshot(session, result, now):
    """Validate the real parent and availability separately from DAO integrity."""
    snapshot = _frozen(session, result.snapshot_id, result.run_id)
    if snapshot is None:
        raise WorkbenchReadError("snapshot_not_found")
    task = session.get(TaskRun, UUID(result.run_id))
    reasons = []
    if task.status != TaskStatus.success or snapshot.status != "success":
        reasons.append("research_not_completed")
    if result.status == "blocked":
        reasons.append("research_delivery_blocked")
    as_of = _time(snapshot.payload.get("snapshot_time"))
    produced_at = _time(result.produced_at)
    if as_of is None or produced_at is None:
        raise WorkbenchReadError("research_time_invalid")
    if as_of > now or produced_at > now:
        reasons.append("research_not_yet_available")
    if produced_at < as_of:
        raise WorkbenchReadError("research_time_mismatch")
    for view in result.payload["views"]:
        identity = view["research_identity"]
        if identity is None:
            continue
        # The DAO checks snapshot/run/trade_date; match the saved time/binding too.
        if identity.get("binding", {}).get("status") != "matched" or _time(identity.get("as_of")) != as_of:
            raise WorkbenchReadError("saved_research_identity_mismatch")
        times = [identity.get("as_of"), identity.get("generated_at")]
        times.extend((identity.get("time_metadata") or {}).values())
        for value in times:
            if value is None:
                continue
            stamp = _time(value)
            if stamp is None:
                raise WorkbenchReadError("research_time_invalid")
            if stamp > now:
                reasons.append("research_not_yet_available")
        # Collection axes must match this source's saved identity, including
        # rule/scope/version, before any interface advertises the result.
        _evidence(view, identity, now, [])
    return snapshot, list(dict.fromkeys(reasons))


def view_metadata(result):
    views = [WorkbenchView.model_validate({key: v[key] for key in WorkbenchView.model_fields})
             for v in result.payload["views"]]
    # The frontend groups explicit metadata and requires consistent group labels.
    for dimension in ("horizon", "scenario"):
        labels = {}
        for view in views:
            key, label = getattr(view, f"{dimension}_key"), getattr(view, f"{dimension}_label")
            if key in labels and labels[key] != label:
                raise WorkbenchReadError("view_metadata_mismatch")
            labels[key] = label
    return views


def fulltext_record(result):
    fulltext = result.payload["fulltext"]
    if fulltext is not None and sha256(fulltext["markdown"].encode("utf-8")).hexdigest() != fulltext["content_hash"]:
        raise WorkbenchReadError("fulltext_hash_mismatch")
    return fulltext


def delivery_metadata(result, view):
    fulltext = fulltext_record(result)
    return WorkbenchDelivery(result_id=result.result_id, content_hash=result.content_hash,
        default_view_id=result.payload["default_view_id"], selected_view_id=view["view_id"],
        views=view_metadata(result), fulltext={"available": bool(fulltext and fulltext["markdown"]),
            "content_hash": fulltext["content_hash"] if fulltext else None,
            "title": fulltext["title"] if fulltext else None})


def get_research_workbench_versions(db=None, *, snapshot_id=None, limit=30):
    validate_ids(snapshot_id=snapshot_id)
    if type(limit) is not int or not 1 <= limit <= 50:
        raise WorkbenchReadError("invalid_limit", 422)
    now = datetime.now(timezone.utc)
    response = ResearchWorkbenchVersionsV1(generated_at=now.isoformat())
    try:
        with _reader(db) as session:
            rows = list_research_workbench_results(session, snapshot_id=snapshot_id, limit=limit)
            response.reason_codes.extend(rows.reason_codes)
            # Consume the list subclass diagnostics explicitly, including an all-bad catalog.
            if rows.rejected_results:
                response.reason_codes.append("catalog_results_rejected")
            for result in rows:
                try:
                    snapshot, reasons = readable_snapshot(session, result, now)
                    if reasons:
                        response.reason_codes.extend(reasons)
                        continue
                    views = view_metadata(result)
                    fulltext = fulltext_record(result)
                    response.items.append(WorkbenchVersion(result_id=result.result_id,
                        snapshot_id=result.snapshot_id, run_id=result.run_id, content_hash=result.content_hash,
                        trade_date=result.trade_date.isoformat(), as_of=snapshot.payload["snapshot_time"],
                        produced_at=result.produced_at.isoformat(), label=f"{result.trade_date.isoformat()} · {(result.payload.get('fulltext') or {}).get('title') or '已存研究'}",
                        default_view_id=result.payload["default_view_id"], views=views,
                        fulltext_available=bool(fulltext and fulltext["markdown"])))
                except WorkbenchReadError as exc:
                    response.reason_codes.append(exc.reason)
                except ValidationError:
                    response.reason_codes.append("stored_workbench_contract_invalid")
    except SQLAlchemyError:
        raise WorkbenchReadError("database_unavailable", 503) from None
    response.reason_codes = list(dict.fromkeys(response.reason_codes))
    response.status = "partial" if response.reason_codes else "available" if response.items else "unavailable"
    return response


def get_research_workbench_fulltext(db=None, *, result_id, view_id, snapshot_id=None, run_id=None):
    validate_ids(result_id=result_id, view_id=view_id, snapshot_id=snapshot_id, run_id=run_id)
    if result_id is None or view_id is None:
        raise WorkbenchReadError("invalid_parameters", 422)
    response = ResearchWorkbenchFulltextV1(identity=WorkbenchFulltextIdentity(
        result_id=result_id, view_id=view_id))
    try:
        with _reader(db) as session:
            result, _ = select_result(session, result_id=result_id, view_id=view_id,
                                      snapshot_id=snapshot_id, run_id=run_id)
            if result is None:
                return response
            _, reasons = readable_snapshot(session, result, datetime.now(timezone.utc))
            view_metadata(result)
            response.identity = WorkbenchFulltextIdentity(result_id=result.result_id, view_id=view_id,
                snapshot_id=result.snapshot_id, run_id=result.run_id, content_hash=result.content_hash)
            if reasons:
                return response
            fulltext = fulltext_record(result)
            if fulltext and fulltext["markdown"]:
                response.status = "available"
                response.title = fulltext["title"]
                response.markdown = fulltext["markdown"]
                response.content_hash = fulltext["content_hash"]
    except SQLAlchemyError:
        raise WorkbenchReadError("database_unavailable", 503) from None
    except ResearchWorkbenchResultError as exc:
        raise WorkbenchReadError(exc.reason) from None
    except ValidationError:
        raise WorkbenchReadError("stored_workbench_contract_invalid") from None
    return response
