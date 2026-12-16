"""Assemble guarded report details and serve their registered artifacts."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import TypeAdapter
from typing_extensions import TypedDict

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from apps.analysis.options.report_bundle import options_report_title
from apps.api.schemas.common import (
    ArtifactType,
    DataStatus,
    ReportLifecycleStatus,
    ReviewStatus,
    WarningItem,
)
from apps.api.schemas.llm_audit import LLMAuditSummary
from apps.api.schemas.report import ReportArtifact as ReportArtifactSchema
from apps.api.schemas.report import ReportDetail
from apps.api.schemas.source_trace import SourceRef
from apps.api.services import _storage
from apps.api.services._report_lineage import resolve_report_lineage_context
from apps.api.services._storage import _iso
from apps.api.services._trace_refs import dedupe_source_refs, parse_source_refs
from apps.api.services.gold_mainline_service import get_gold_mainlines_latest
from apps.api.services.gold_result_identity import build_report_result_identity
from apps.api.services.llm_audit_service import audit_summary
from apps.api.services.report_jin10_service import _read_optional_json
from apps.api.services.report_market_odds_service import load_report_market_odds_view
from apps.api.services.report_reading.artifacts import (
    _build_artifact_payload,
    _load_structured_payload,
    _missing_file_warnings,
    _missing_files,
    _missing_standard_artifacts,
    _page_report_artifact_allowed,
    _structured_artifact,
    _pick_legacy_analysis_artifact,
    _pick_report_artifact,
    _resolve_report_asset_path,
    _to_report_artifact_schema,
)
from apps.api.services.report_reading.authority import (
    _enforce_final_report_read_authority,
    _enforce_task_run_report_authority,
    _is_report_read_purged,
    _macro_daily_bundle_readable,
    _safe_final_report_path,
)
from apps.api.services.report_reading.common import (
    _merge_warning_items,
    _normalize_snapshot_ids,
    _parse_report_timestamp,
)
from apps.api.services.report_reading.gold_policy import project_gold_policy_report
from apps.api.services.report_reading.legacy_reports import _build_legacy_report_detail
from apps.api.services.research_identity import build_research_identity
from apps.api.services.run_qualification_service import build_run_qualification, qualification_runs
from apps.output.gold_session_research import PERIOD_FAMILIES, period_snapshot, verified_period_bundle
from apps.output.market_risk_bundle import FAMILY as MARKET_RISK_FAMILY, verified_market_risk_bundle
from apps.runtime.output_disposition import is_output_purged
from database.models.analysis import AnalysisSnapshot
from database.models.report import ReportArtifact as ReportArtifactModel
from database.models.report import ReportItem
from database.queries.report import get_report_artifacts as query_report_artifacts
from database.queries.report import get_report_detail as query_report_detail

logger = logging.getLogger(__name__)


_OBSERVATION_REPORT_FAMILIES = {
    "observation_report_markdown",
    "observation_strategy_card",
}


def get_report_detail(
    db: Session, report_id: str, *, view: Literal["full", "reader", "artifacts"] = "full",
    compact: bool = False,
) -> ReportDetail | None:
    if not _storage.report_storage_trusted():
        return None
    detail = None
    item = None
    registered = False
    try:
        item = query_report_detail(db, report_id)
        if item is not None:
            registered_artifacts = query_report_artifacts(db, report_id, for_reader=True)
            if item.family == MARKET_RISK_FAMILY and not verified_market_risk_bundle(
                item, registered_artifacts, _storage.report_storage_root()
            ):
                return None
            if item.family in PERIOD_FAMILIES and not verified_period_bundle(
                item, registered_artifacts, _storage.report_storage_root()
            ):
                return None
            if item.family == "gold_session_research_markdown":
                from apps.output.gold_session_research import verified_session_bundle

                if not verified_session_bundle(item, registered_artifacts, _storage.report_storage_root()):
                    return None
            if item.family == 'gold_macro_daily_markdown' and not _macro_daily_bundle_readable(item, registered_artifacts):
                return None
            if (
                is_output_purged(item)
                or str(item.lifecycle_status or "").lower() == "purged"
                or any(is_output_purged(artifact) for artifact in registered_artifacts)
            ):
                return None
            detail = _build_report_detail_from_item(item, registered_artifacts)
            replacement = (item.report_metadata or {}).get("superseded_by_report_id")
            if item.family == "cme_options_research_markdown" and replacement:
                successor = query_report_detail(db, replacement)
                if (successor is not None and not is_output_purged(successor)
                        and (successor.report_metadata or {}).get("supersedes_report_id") == item.report_id):
                    detail = detail.model_copy(update={"superseded_by_report_id": successor.report_id})
            registered = True
    except PoolTimeout:
        # A busy registry cannot establish that the report is missing.
        raise
    except SQLAlchemyError:
        pass
    if detail is None:
        if _is_report_read_purged(db, report_id):
            return None
        detail = _build_legacy_report_detail(db, report_id)
    if detail is None:
        return None
    if not registered:
        # A legacy adapter can resolve a basename/stem to the real research
        # identity after the first alias guard ran.  Recheck that identity
        # before any enrichment or filesystem-backed body is exposed.
        resolved_identities = {
            str(identity)
            for identity in (detail.run_id, detail.snapshot_id)
            if identity
        }
        if any(_is_report_read_purged(db, identity) for identity in resolved_identities):
            return None
    detail = _enrich_macro_report_lineage(detail)
    detail = _enforce_task_run_report_authority(db, detail)
    # Optional database enrichment must not prevent historical filesystem reads.
    enrichers = [_enrich_report_detail_with_lineage_warnings] if registered else []
    if view != "artifacts":
        enrichers.append(_enrich_report_detail_with_llm_audits)
    for enrich in enrichers:
        try:
            detail = enrich(db, detail)
        except SQLAlchemyError:
            pass
    detail = _enforce_final_report_read_authority(db, detail)
    if view == "artifacts":
        # All read/withdrawal checks above apply to every artifact endpoint.
        return detail
    if registered and detail.family == MARKET_RISK_FAMILY:
        # This archive has no gold position, key-level expiry, or current market overlay.
        # Its own verified identity and publication restrictions already come from the registry.
        if view == "reader" and compact:
            return detail.model_copy(update={"structured_payload": None})
        return detail
    if view == "reader" and registered and item is not None:
        live_archive = detail.data_status == DataStatus.live and item.family in {"final_report_markdown", "macro_report"}
        approved_morning = (item.family == "gold_macro_daily_markdown"
                            and (item.report_metadata or {}).get("quality_eligible") is True
                            and (item.report_metadata or {}).get("delivery_mode") == "scheduled_morning"
                            and detail.data_status in {DataStatus.live, DataStatus.partial})
        if live_archive or approved_morning:
            from apps.output.gold_session_research import archive_reader_markdown

            reading = archive_reader_markdown(item, registered_artifacts, _storage.report_storage_root())
            if reading:
                detail = detail.model_copy(update={"reader_markdown": reading})
    if registered and item is not None and item.family == "gold_session_research_markdown":
        from apps.output.gold_session_research import session_reader_markdown

        revision = session_reader_markdown(item, registered_artifacts, _storage.report_storage_root())
        if revision:
            detail = detail.model_copy(update={"reader_markdown": revision})
    if detail.run_id and detail.family in {
        "final_report", "final_report_markdown", "gold_macro_daily_markdown",
        "observation_report_markdown", "observation_strategy_card", "strategy_card", "strategy_card_markdown",
    }:
        run = qualification_runs(db, [detail.run_id]).get(detail.run_id)
        detail = detail.model_copy(update={"qualification": build_run_qualification(
            db,
            run_id=detail.run_id,
            snapshot_id=detail.snapshot_id,
            trade_date=detail.trade_date,
            run=run,
            publication_withheld=detail.publish_allowed is False,
        )})
    if detail.family not in PERIOD_FAMILIES:
        detail = _enrich_report_detail_with_gold_macro_context(
            detail, include_current=not (view == "reader" and detail.family in {
                "cme_options_research_markdown", "gold_session_research_markdown",
            })
        )
        detail = _enrich_report_detail_with_market_odds(detail)
    detail = _with_result_identity(detail)
    if view == "reader" and detail.current_context:
        context = detail.current_context
        overview = context.get("gold_macro_overview")
        if isinstance(overview, dict):
            detail = detail.model_copy(update={"current_context": {**context, "gold_macro_overview": _reader_macro_summary(overview)}})
    # This reserved reader field is derived in memory, never trusted from disk.
    if isinstance(detail.structured_payload, dict) and "_reader_trade_plan" in detail.structured_payload:
        payload = dict(detail.structured_payload)
        payload.pop("_reader_trade_plan")
        detail = detail.model_copy(update={"structured_payload": payload})
    if registered and item is not None and item.family == "observation_report_markdown":
        # Validate this registration, never a latest report. Only this optional
        # projection is exception-safe; existing detail service errors propagate.
        from apps.api.services.dashboard_research_service import project_registered_report
        try:
            plan = project_registered_report(db, item, _storage._PROJECT_ROOT).get("final_trade_plan")
        except Exception:
            logger.warning("Optional research trade plan unavailable", extra={"report_id": report_id})
            plan = None
        if plan is not None:
            payload = dict(detail.structured_payload or {})
            payload["_reader_trade_plan"] = plan
            detail = detail.model_copy(update={"structured_payload": payload})
    snapshot_payload = None
    if registered and detail.family in PERIOD_FAMILIES:
        snapshot_payload = period_snapshot(item)
    elif detail.snapshot_id and detail.run_id:
        try:
            snapshot_row = db.scalar(select(AnalysisSnapshot).where(
                AnalysisSnapshot.snapshot_id == detail.snapshot_id,
                AnalysisSnapshot.run_id == detail.run_id))
            if snapshot_row is not None:
                snapshot_payload = snapshot_row.payload
        except SQLAlchemyError:
            pass
    if registered and detail.family == "gold_macro_daily_markdown" and snapshot_payload is None:
        # This bundle was byte-verified above. Use its bound frozen input when
        # no separate AnalysisSnapshot row exists; never substitute latest data.
        snapshot_payload = (detail.structured_payload or {}).get("analysis_input")
    identity = build_research_identity(
        report_id=detail.report_id, run_id=detail.run_id, snapshot_id=detail.snapshot_id,
        trade_date=detail.trade_date, snapshot=snapshot_payload, generated_at=detail.generated_at,
        historical=detail.authority == "historical_only" or (detail.report_identity or {}).get("authority") == "historical_only")
    updates = {"research_identity": identity}
    if view == "reader" and compact:
        # Only trim the response after validating the frozen bundle and binding its identity.
        updates["structured_payload"] = _article_payload(detail)
    return detail.model_copy(update=updates)


def _article_payload(detail: ReportDetail) -> dict[str, Any] | None:
    """Keep the fields used by the article. Specialist pages still read the entire bundle."""
    payload = detail.structured_payload
    if (detail.family == "cme_options_research_markdown" and payload
            and payload.get("schema_version") in {"cme_main_analysis.v1", "cme_options_analysis.v2"}):
        # The dedicated frozen reader is the only consumer of the complete chain.
        fields = ("schema_version", "trade_date", "run_id", "snapshot_id", "data_source", "dealer_position_unknown")
        return {key: payload[key] for key in fields if key in payload}
    if not payload or detail.family not in {
        "gold_macro_daily_markdown", "final_report_markdown", "observation_report_markdown",
        "strategy_card", "strategy_card_markdown", "observation_strategy_card",
    }:
        return payload
    fields = ("schema_version", "report_type", "source_url", "anchor_trade_date", "_reader_trade_plan", "_generation_trace")
    article = {key: payload[key] for key in fields if key in payload}
    refs = payload.get("source_refs")
    if isinstance(refs, list):
        origins = [
            {"asset_type": ref["asset_type"], "source_url": ref["source_url"]}
            for ref in refs if isinstance(ref, dict) and isinstance(ref.get("source_url"), str)
            and str(ref.get("asset_type")).lower() in ("report_md", "meta_json")
        ]
        if origins:
            article["source_refs"] = origins
    if detail.family == "gold_macro_daily_markdown":
        match payload.get("analysis_input"):
            case {
                "input_validation": {"can_analyze": True, "domains": {"options": {"status": "available"}}},
                "options": {"status": "available", "data": {"snapshot_id": snapshot_id}},
                "input_snapshot_ids": {"options": bound_id},
            } if snapshot_id and snapshot_id == bound_id and bound_id in detail.input_snapshot_ids:
                article["cme_input_snapshot_id"] = bound_id
    # The reader removes these two editorial sections from its display copy only.
    if detail.family == "gold_macro_daily_markdown" and isinstance(payload.get("sections"), list):
        article["sections"] = [
            {key: section[key] for key in ("section_id", "title", "body") if key in section}
            for section in payload["sections"]
            if isinstance(section, dict) and section.get("section_id") in ("research_scope", "research_quality")
        ]
    return article


def _with_result_identity(detail: ReportDetail) -> ReportDetail:
    identity = build_report_result_identity(
        storage_root=_storage.report_storage_root(),
        run_id=detail.run_id,
        trade_date=detail.trade_date,
        report_family=detail.family,
        report_snapshot_id=detail.snapshot_id,
        report_identity=detail.report_identity,
    )
    return detail.model_copy(update={"result_identity": identity})


def _enrich_macro_report_lineage(detail: ReportDetail) -> ReportDetail:
    if detail.family != "macro_report":
        return detail
    lineage = _load_macro_report_lineage(detail.trade_date, detail.run_id)
    if lineage is None:
        return detail
    snapshot_id, source_refs, input_snapshot_ids = lineage
    return detail.model_copy(
        update={
            "snapshot_id": snapshot_id,
            "source_refs": dedupe_source_refs([*detail.source_refs, *source_refs]),
            "input_snapshot_ids": list(dict.fromkeys([*detail.input_snapshot_ids, *input_snapshot_ids])),
        }
    )


class _MacroLineageFields(TypedDict, total=False):
    asset: Any
    trade_date: Any
    run_id: Any
    snapshot_id: Any
    source_refs: Any
    input_snapshot_ids: Any


_macro_lineage_fields = TypeAdapter(_MacroLineageFields)


def _load_macro_report_lineage(
    trade_date: str | None,
    run_id: str | None,
) -> tuple[str, list[SourceRef], list[str]] | None:
    if not trade_date or not run_id:
        return None
    snapshot_path = (
        _storage.report_storage_root()
        / "features"
        / "snapshots"
        / "XAUUSD"
        / trade_date
        / run_id
        / "premarket_snapshot.json"
    )
    try:
        snapshot = _macro_lineage_fields.validate_json(snapshot_path.read_bytes())
    except (OSError, ValueError):
        return None
    quality_gate = _read_optional_json(
        _storage.report_storage_root() / "analysis" / "gold_mainlines" / trade_date / run_id / "quality_gate_result.json"
    )
    if not isinstance(snapshot, dict) or not isinstance(quality_gate, dict):
        return None
    expected_snapshot_id = f"XAUUSD:{trade_date}:{run_id}"
    if (
        snapshot.get("asset") != "XAUUSD"
        or snapshot.get("trade_date") != trade_date
        or snapshot.get("run_id") != run_id
        or snapshot.get("snapshot_id") != expected_snapshot_id
        or quality_gate.get("trade_date") != trade_date
        or quality_gate.get("run_id") != run_id
        or quality_gate.get("snapshot_id") != expected_snapshot_id
    ):
        return None
    source_refs = parse_source_refs(snapshot.get("source_refs"))
    input_snapshot_ids = _normalize_snapshot_ids(snapshot.get("input_snapshot_ids"))
    if not source_refs or not input_snapshot_ids:
        return None
    return expected_snapshot_id, source_refs, input_snapshot_ids


def _enrich_report_detail_with_llm_audits(db: Session, detail: ReportDetail) -> ReportDetail:
    """Attach gateway audit summaries without making report detail depend on them."""

    from database.queries.llm_audit import list_llm_call_audits

    rows_by_id = {}
    for report_id, run_id in ((detail.report_id, None), (None, detail.run_id)):
        if not report_id and not run_id:
            continue
        rows, _ = list_llm_call_audits(db, limit=200, report_id=report_id, run_id=run_id)
        rows_by_id.update({row.id: row for row in rows})
    audits = [LLMAuditSummary.model_validate(audit_summary(row)) for row in rows_by_id.values()]
    return detail.model_copy(update={"llm_audits": audits})


def _enrich_report_detail_with_market_odds(detail: ReportDetail) -> ReportDetail:
    if detail.market_odds_evidence is not None:
        return detail
    view = load_report_market_odds_view(
        storage_root=_storage.report_storage_root(),
        trade_date=detail.trade_date,
        article_id=detail.report_id.rsplit(":", 1)[-1],
    )
    return detail.model_copy(update={"market_odds_evidence": view}) if view is not None else detail


def get_report_artifacts(db: Session, report_id: str) -> list[ReportArtifactSchema] | None:
    detail = get_report_detail(db, report_id, view="artifacts")
    if detail is None:
        return None
    return detail.artifacts


def get_report_source(db: Session, report_id: str) -> dict[str, Any] | None:
    return _build_report_artifact_payload(db, report_id, ArtifactType.source_md)


def get_report_analysis(db: Session, report_id: str) -> dict[str, Any] | None:
    detail = get_report_detail(db, report_id, view="artifacts")
    if detail is None:
        return None
    artifact = _pick_report_artifact(detail.artifacts, ArtifactType.analysis_md)
    if artifact is None:
        artifact = _pick_legacy_analysis_artifact(detail.artifacts)
    if (detail.family in {"final_report", "final_report_markdown"}
            and artifact is not None and _safe_final_report_path(artifact.file_path) is None):
        return None
    return _build_artifact_payload(artifact, report_id=detail.report_id)


def get_report_visual(db: Session, report_id: str) -> dict[str, Any] | None:
    return _build_report_artifact_payload(db, report_id, ArtifactType.visual_html)


def get_report_evidence(db: Session, report_id: str) -> dict[str, Any] | None:
    detail = get_report_detail(db, report_id, view="artifacts")
    if detail is None:
        return None
    artifact = _structured_artifact(detail.artifacts, evidence=True)
    return _build_artifact_payload(artifact, report_id=detail.report_id)


def _build_report_artifact_payload(db: Session, report_id: str, artifact_type: ArtifactType) -> dict[str, Any] | None:
    detail = get_report_detail(db, report_id, view="artifacts")
    if detail is None:
        return None
    artifact = _pick_report_artifact(detail.artifacts, artifact_type)
    return _build_artifact_payload(artifact, report_id=detail.report_id)


def get_report_artifact_asset_path(
    db: Session, report_id: str, artifact_type: ArtifactType, asset_path: str
) -> Path | None:
    detail = get_report_detail(db, report_id, view="artifacts")
    if detail is None:
        return None
    artifact = _pick_report_artifact(detail.artifacts, artifact_type)
    if not _page_report_artifact_allowed(artifact):
        return None
    if artifact is None:
        return None
    return _resolve_report_asset_path(artifact.file_path, asset_path)


def _enrich_report_detail_with_lineage_warnings(db: Session, detail: ReportDetail) -> ReportDetail:
    lineage = resolve_report_lineage_context(
        db,
        report_id=detail.report_id,
        report_run_id=detail.run_id,
        report_snapshot_id=detail.snapshot_id,
    )
    warnings = _merge_warning_items(detail.warnings, lineage.warnings)
    normalized_run_id = lineage.resolved_run_id
    normalized_snapshot_id = lineage.resolved_snapshot_id
    if (
        warnings == detail.warnings
        and normalized_run_id == detail.run_id
        and normalized_snapshot_id == detail.snapshot_id
    ):
        return detail
    return detail.model_copy(
        update={"warnings": warnings, "run_id": normalized_run_id, "snapshot_id": normalized_snapshot_id}
    )


def _reader_macro_summary(overview: dict[str, Any]) -> dict[str, Any]:
    """Fields rendered by the report reader, retaining every ranking and verification status."""
    fields = ("as_of", "generated_at", "dominant_mainline", "net_bias", "risk_score", "one_line_conclusion")
    summary = {name: overview[name] for name in fields if name in overview}
    for name, keys in (
        ("theme_rankings", ("mainline_id", "mainline", "rank", "label", "direction", "score")),
        ("verification_matrix", ("status",)),
    ):
        rows = overview.get(name)
        if isinstance(rows, list):
            summary[name] = [{key: row[key] for key in keys if key in row} for row in rows if isinstance(row, dict)]
    return summary


def _enrich_report_detail_with_gold_macro_context(detail: ReportDetail, *, include_current: bool = True) -> ReportDetail:
    # A verified daily-close report explains its frozen bundle. The latest
    # independent mainline artifact is not evidence for this report's run.
    if detail.family == "gold_policy_daily_report":
        return detail
    if detail.asset and str(detail.asset).upper() not in {"XAUUSD", "GC", "GOLD"}:
        return detail
    original = (detail.structured_payload or {}).get("gold_macro_overview")
    if isinstance(original, dict):
        detail = detail.model_copy(update={"gold_macro_overview": original})
    # The CME reader shows only the selected bulletin. Loading the live market
    # overview here would borrow more connections while holding the report's.
    if not include_current:
        return detail
    try:
        payload = get_gold_mainlines_latest(project_root=_storage._PROJECT_ROOT, overview_only=True)
    except Exception as exc:
        logger.warning(
            "Failed to load gold macro overview for report detail",
            exc_info=exc,
            extra={"service": "report_detail", "stage": "gold_macro_overview", "degraded": True},
        )
        return detail
    overview = payload.get("gold_macro_overview") if isinstance(payload, dict) else None
    if not isinstance(overview, dict) or not overview:
        return detail
    # The original report is immutable. Latest independent context is labelled
    # separately and cannot change its research identity or data timestamp.
    context = {"relationship": "current_context_only", "gold_macro_overview": overview,
               "market_odds": None,
               "context_as_of": overview.get("as_of") or overview.get("generated_at") or payload.get("generated_at")}
    return detail.model_copy(update={"current_context": context})


def _build_report_detail_from_item(item: ReportItem, artifacts: list[ReportArtifactModel]) -> ReportDetail:
    schema_artifacts = [_to_report_artifact_schema(artifact) for artifact in artifacts]
    warnings: list[WarningItem] = []
    data_status = _coerce_data_status(item.data_status)
    observation_report = item.family in _OBSERVATION_REPORT_FAMILIES
    if not schema_artifacts:
        data_status = DataStatus.unavailable
        warnings.append(WarningItem(code="report-artifacts-missing", message="No report artifacts registered"))
    else:
        warnings.extend(_missing_file_warnings(schema_artifacts))
    if item.family == "cme_options_research_markdown" and (item.report_metadata or {}).get("cme_main_qualification") == "cme_main_analysis.v1":
        from apps.analysis.options.report_bundle import verified_local_bundle

        incomplete = not verified_local_bundle(item.report_metadata, artifacts, _storage.report_storage_root())
    elif item.family == "cme_options_research_markdown" and (item.report_metadata or {}).get("cme_research_qualification"):
        from apps.analysis.options.report_bundle import verified_settlement_report
        incomplete = not verified_settlement_report(item.report_metadata, artifacts, _storage.report_storage_root())
    else:
        incomplete = _missing_standard_artifacts(schema_artifacts, family=item.family) or _missing_files(schema_artifacts)
    if schema_artifacts and incomplete:
        if data_status == DataStatus.live:
            data_status = DataStatus.partial
        warnings.append(
            WarningItem(code="report-artifacts-partial", message="Standard report artifacts are incomplete")
        )

    input_snapshot_ids: list[str] = []
    report_identity: dict[str, Any] | None = None
    qualification: dict[str, Any] = {}
    metadata = item.report_metadata if isinstance(item.report_metadata, dict) else {}
    if item.family == "macro_report":
        input_snapshot_ids = _normalize_snapshot_ids(metadata.get("input_snapshot_ids"))
    if item.family == "gold_policy_daily_report":
        input_snapshot_ids = _normalize_snapshot_ids(metadata.get("input_snapshot_ids"))
        projection = project_gold_policy_report(item, artifacts)
        report_identity = projection["report_identity"]
        qualification = {key: projection[key] for key in ("publication_status", "output_mode", "publish_allowed")}
        data_status = DataStatus(projection["data_status"])
        if artifacts and not projection["available"] and not any(
            warning.code == "report-artifacts-partial" for warning in warnings
        ):
            warnings.append(
                WarningItem(
                    code="report-artifacts-partial",
                    message="Required Gold Policy artifacts are unreadable or incomplete",
                )
            )
    elif item.family == 'gold_macro_daily_markdown':
        input_snapshot_ids = _normalize_snapshot_ids(metadata.get('input_snapshot_ids'))
        report_identity = {key: metadata.get(key) for key in (
            'analysis_cutoff', 'input_sha256', 'model_input_sha256', 'generation_status',
            'quality_eligible', 'research_quality',
        )}
        report_identity.update(authority='research_candidate', output_mode='candidate',
                               publish_allowed=False, execution_ready=False,
                               model_review_status=metadata.get('review_status'), review_status='pending')
    elif observation_report:
        # Observation reports are deliberately readable, but they never become
        # an accepted final result.  Keep the registry decision visible in the
        # read model even though ReportSummary.review_status has no ``blocked``
        # enum value of its own.
        data_status = DataStatus.partial if data_status == DataStatus.live else data_status
        input_snapshot_ids = _normalize_snapshot_ids(metadata.get("input_snapshot_ids"))
        report_identity = _project_observation_report_identity(
            metadata,
            report_type=item.report_type,
            family=item.family,
        )
        warnings.append(
            WarningItem(
                code="observation-report-non-authoritative",
                message="This report is observe-only and must not replace an accepted final report.",
            )
        )

    lifecycle_status = _coerce_lifecycle_status(item.lifecycle_status)
    review_status = ReviewStatus.not_required
    if item.family == "gold_policy_daily_report" and projection["review_status"] is not None:
        review_status = ReviewStatus(projection["review_status"])
    if observation_report:
        lifecycle_status = ReportLifecycleStatus.needs_review
        review_status = ReviewStatus.pending
    elif item.family == 'gold_macro_daily_markdown':
        # Automatic review has its own model_review_status; it is not
        # formal publication approval or human/benchmark acceptance.
        lifecycle_status = ReportLifecycleStatus.needs_review
        review_status = ReviewStatus.pending

    if observation_report or item.family == 'gold_macro_daily_markdown':
        qualification = {key: report_identity[key] for key in ("authority", "output_mode", "publish_allowed")}
    elif (item.family in {"cme_options_research_markdown", "gold_session_research_markdown", *PERIOD_FAMILIES}
            and metadata.get("output_mode") == "research"
            and metadata.get("publish_allowed") is False):
        qualification.update(output_mode="research", publish_allowed=False)

    generated_at = _parse_report_timestamp(item.updated_at or item.created_at)
    if item.family == MARKET_RISK_FAMILY:
        generated_at = _parse_report_timestamp(metadata.get("generated_at"))
        review_status = ReviewStatus.pending
        qualification = {key: metadata.get(key) for key in (
            "authority", "output_mode", "publish_allowed", "publication_status"
        )}
        report_identity = {**qualification, "analysis_cutoff": metadata.get("analysis_cutoff"),
                           "review_status": "pending", "execution_ready": False, "input_sha256": metadata.get("input_sha256")}
        input_snapshot_ids = [value for value in (item.snapshot_id, metadata.get("policy_liquidity_id")) if value]
    if metadata.get("historical_replay") is True:
        report_identity = {**(report_identity or {}), "authority": "historical_only",
                           "historical_replay": True, "execution_date": metadata.get("execution_date"),
                           "output_mode": "historical_replay", "publish_allowed": False}
        qualification.update(output_mode="historical_replay", publish_allowed=False)
        qualification["authority"] = "historical_only"

    editorial = {}
    if item.family == "cme_options_research_markdown" and data_status == DataStatus.live:
        editorial_key = "reader_brief"
    elif item.family == "gold_macro_daily_markdown" and metadata.get("quality_eligible") is True:
        editorial_key = "reader_markdown"
    elif item.family == "gold_policy_daily_report" and projection["available"] and projection["publication_status"] in {"observe", "degraded"}:
        editorial_key = "reader_markdown"
    else:
        editorial_key = None
    if editorial_key and isinstance(brief := metadata.get(editorial_key), dict):
        primary = next((a for a in artifacts if a.is_primary and a.artifact_type == "analysis_md"), None)
        if (primary is not None and primary.sha256
                and brief.get("source_sha256") == primary.sha256 and isinstance(brief.get("markdown"), str)):
            editorial[editorial_key] = brief["markdown"]

    return ReportDetail(
        run_id=item.run_id,
        snapshot_id=item.snapshot_id,
        data_status=data_status,
        source_refs=parse_source_refs(item.source_refs),
        artifact_refs=schema_artifacts,
        warnings=warnings,
        report_id=item.report_id,
        family=item.family,
        title=options_report_title(item.trade_date, item.title) if item.family == "cme_options_research_markdown" else item.title,
        asset="MARKET" if item.family == MARKET_RISK_FAMILY else item.asset,
        trade_date=_iso(item.trade_date) if item.trade_date else None,
        lifecycle_status=lifecycle_status,
        review_status=review_status,
        generated_at=generated_at,
        artifacts=schema_artifacts,
        input_snapshot_ids=input_snapshot_ids,
        report_identity=report_identity,
        structured_payload=_load_structured_payload(schema_artifacts),
        **editorial,
        **qualification,
    )


def _project_observation_report_identity(
    metadata: dict[str, Any], *, report_type: str | None, family: str
) -> dict[str, Any]:
    """Expose observe-only registry metadata without granting report authority."""
    return {
        "report_type": report_type or "observation_report",
        "family": family,
        "output_mode": "observe",
        "publish_allowed": False,
        "review_status": "blocked",
        "authority": "observation_only",
    }


def _coerce_data_status(raw: str | None) -> DataStatus:
    try:
        return DataStatus(raw or DataStatus.live.value)
    except ValueError:
        return DataStatus.live


def _coerce_lifecycle_status(raw: str | None) -> ReportLifecycleStatus:
    try:
        return ReportLifecycleStatus(raw or ReportLifecycleStatus.generated.value)
    except ValueError:
        return ReportLifecycleStatus.generated
