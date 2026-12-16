"""Read committed macro publications without files, builders or repairs."""
from contextlib import contextmanager
from datetime import date
import hashlib
import json
from uuid import UUID

from sqlalchemy import Connection, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from apps.api.services._storage import _PROJECT_ROOT, _try_db_session  # noqa: F401
from database.models.analysis import AnalysisSnapshot
from database.models.macro_results import MacroCompatibilityBranch, MacroOutputNode, MacroResult, MacroResultInput
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus
from database.numeric_source_policy import quarantine_numeric_payload


class MacroReadError(ValueError):
    def __init__(self, reason):
        self.reason = reason
        self.status_code = 503 if reason in {"database_unavailable", "schema_not_ready"} else 409
        super().__init__(reason)


@contextmanager
def _reader(db=None):
    session = None
    try:
        if db is None:
            session = _try_db_session()
        else:
            bind = db.get_bind()
            session = Session(bind=bind.engine if isinstance(bind, Connection) else bind, autoflush=False)
        if session is None:
            raise MacroReadError("database_unavailable")
        with session.no_autoflush:
            yield session
    except SQLAlchemyError:
        raise MacroReadError("database_unavailable") from None
    finally:
        if session is not None:
            session.close()


def _repository(call, *args, **kwargs):
    from database.queries.macro_serving import MacroServingError
    try:
        return call(*args, **kwargs)
    except MacroServingError as exc:
        if exc.reason in {"document_missing", "publication_missing"}:
            return None
        reason = exc.reason if exc.reason in {
            "schema_not_ready", "document_hash_mismatch", "document_identity_mismatch",
            "publication_blocked", "document_invalid", "identity_mismatch",
        } else "publication_invalid"
        raise MacroReadError(reason) from None


def _publication(session, *, channel, trade_date=None, research_snapshot_id=None):
    from database.queries.macro_serving import read_macro_publication
    value = _repository(read_macro_publication, session, channel=channel, asset="XAUUSD",
                        trade_date=trade_date, research_snapshot_id=research_snapshot_id)
    if value is not None and value.status != "ready":
        raise MacroReadError("publication_blocked")
    return value


def _snapshot(session, publication, *, research=False):
    from database.queries.macro_serving import read_macro_document
    if not research and not publication.feature_snapshot_id:
        raise MacroReadError("feature_snapshot_missing")
    document = _repository(read_macro_document, session, result_id=publication.result_id, document_kind="snapshot")
    if document is None or not isinstance(document.body, dict):
        raise MacroReadError("document_invalid")
    result = session.get(MacroResult, publication.result_id)
    if result is None:
        raise MacroReadError("identity_mismatch")
    body = dict(document.body)
    # Bind display provenance to the exact inputs of this immutable result.
    # The document-level source catalog is not an indicator-to-source mapping.
    body["indicators"] = {key: {**row, "source_refs": []} for key, row in body["indicators"].items()}
    inputs = session.execute(select(MacroOutputNode.output_key, MacroResultInput).join(
        MacroResultInput, MacroResultInput.output_node_id == MacroOutputNode.id,
    ).where(
        MacroOutputNode.result_id == result.result_id,
        MacroOutputNode.kind == "indicator",
        MacroResultInput.role.in_(["current", "component"]),
    ).order_by(MacroOutputNode.output_key, MacroResultInput.ordinal))
    for key, binding in inputs:
        catalog_ref = body["source_refs"].get(binding.metric_symbol, {})
        captured_at = binding.retrieved_at.isoformat() if binding.retrieved_at else None
        same_capture = captured_at and catalog_ref.get("source") == binding.source_key and catalog_ref.get("retrieved_at") == captured_at
        body["indicators"][key]["source_refs"].append({
            **(catalog_ref if same_capture else {}),
            "source": binding.source_key, "symbol": binding.metric_symbol,
            "source_url": binding.source_url, "observation_date": binding.observation_date.isoformat(),
            "retrieved_at": captured_at,
            "source_record_id": binding.source_record_id, "raw_artifact_id": binding.raw_artifact_id,
            "version_sha256": binding.version_sha256, "role": binding.role,
        })
    body.update(
        source="registered_research_snapshot" if research else "registered_macro_feature_snapshot",
        run_id=publication.run_id,
        snapshot_id=publication.research_snapshot_id if research else publication.feature_snapshot_id,
        macro_feature_snapshot_id=publication.feature_snapshot_id,
        trade_date=publication.trade_date.isoformat(), result_id=result.result_id,
        asset=result.asset, result_status=result.status,
        status="partial" if result.status != "ready" else "success",
        publication_status=publication.status, quality_status=result.quality_status,
        quality_reason=result.quality_reason, publishable=result.publishable,
        input_identity_status=result.input_identity_status,
        analysis_cutoff=result.analysis_cutoff.isoformat(), computed_at=result.computed_at.isoformat(),
        input_known_at=result.input_known_at.isoformat(), persisted_at=result.persisted_at.isoformat(),
        data_version=dict(schema_version=result.schema_version, rule_version=result.rule_version,
                          input_set_hash=result.input_set_hash, content_hash=result.content_hash),
    )
    body["compatibility"] = {
        row.branch_key: {"migration_status": row.migration_status,
                         "authoritative_typed": row.authoritative_typed, "payload": row.payload}
        for row in session.scalars(select(MacroCompatibilityBranch).where(
            MacroCompatibilityBranch.result_id == result.result_id
        ))
    }
    if research:
        body.update(facts_status="available", research_status="available")
    return quarantine_numeric_payload(body)


def _registered_research(session):
    """Select identity before availability; newer unfinished research blocks fallback."""
    report = session.scalar(select(ReportItem).where(
        ReportItem.family.in_(["observation_report_markdown", "final_report_markdown"]), ReportItem.asset == "XAUUSD",
    ).order_by(ReportItem.trade_date.desc(), ReportItem.created_at.desc()).limit(1))
    latest = session.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.asset == "XAUUSD").order_by(
        AnalysisSnapshot.trade_date.desc(), AnalysisSnapshot.created_at.desc()).limit(1))
    if latest is not None and (latest.payload or {}).get("input_validation"):
        if report is None or latest.trade_date > report.trade_date or (
            latest.trade_date == report.trade_date and latest.run_id != report.run_id
            and latest.created_at.replace(tzinfo=None) >= report.created_at.replace(tzinfo=None)
        ):
            raise MacroReadError("research_not_completed")
    if report is None:
        return None
    if report.data_status not in {"live", "available", "partial"} or report.lifecycle_status in {
        "blocked", "failed", "draft", "archived",
    }:
        raise MacroReadError("research_unavailable")
    try:
        run = session.get(TaskRun, UUID(str(report.run_id)))
    except ValueError:
        raise MacroReadError("identity_mismatch") from None
    if run is None or run.status != TaskStatus.success or run.name != "premarket" or run.task_type != "premarket":
        raise MacroReadError("research_not_completed")
    frozen = session.scalar(select(AnalysisSnapshot).where(
        AnalysisSnapshot.snapshot_id == report.snapshot_id, AnalysisSnapshot.run_id == report.run_id,
        AnalysisSnapshot.asset == "XAUUSD", AnalysisSnapshot.trade_date == report.trade_date,
    ))
    if (frozen is None or frozen.status != "success" or run.snapshot_id != frozen.snapshot_id
            or run.trade_date != report.trade_date.isoformat()):
        raise MacroReadError("identity_mismatch")
    if (hashlib.sha256(json.dumps(frozen.payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            != frozen.payload_sha256
            or (frozen.payload or {}).get("macro") != frozen.macro
            or (frozen.payload or {}).get("input_snapshot_ids") != frozen.input_snapshot_ids):
        raise MacroReadError("identity_mismatch")
    publication = _publication(session, channel="research", research_snapshot_id=frozen.snapshot_id)
    if (publication is None or publication.run_id != report.run_id
            or publication.research_report_id != report.report_id
            or publication.result_id != (frozen.input_snapshot_ids or {}).get("macro_result")):
        raise MacroReadError("research_projection_missing")
    return publication


def get_macro_latest(*, db=None):
    with _reader(db) as session:
        research = _registered_research(session)
        if research is not None:
            return _snapshot(session, research, research=True)
        publication = _publication(session, channel="market")
        return _snapshot(session, publication) if publication is not None else None


def get_market_macro_latest(*, db=None):
    with _reader(db) as session:
        publication = _publication(session, channel="market")
        return _snapshot(session, publication) if publication is not None else None


def get_macro_report_md(date_str=None, *, db=None):
    from database.queries.macro_serving import read_macro_document
    trade_date = None
    if date_str is not None:
        trade_date = date.fromisoformat(date_str)
        if trade_date.isoformat() != date_str:
            raise ValueError("date must use YYYY-MM-DD")
    with _reader(db) as session:
        publication = _publication(session, channel="market", trade_date=trade_date)
        if publication is None:
            return None
        for kind, version in (("full_report", "macro_research.v2"), ("full_report", "legacy_macro_report.v1"),
                              ("snapshot_report", "legacy_macro_report.v1")):
            document = _repository(read_macro_document, session, result_id=publication.result_id, document_kind=kind,
                                   template_version=f"{version}:{publication.run_id}")
            if document is not None:
                if not isinstance(document.body, str):
                    raise MacroReadError("document_invalid")
                return document.body
        return None
