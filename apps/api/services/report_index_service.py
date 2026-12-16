from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from string import whitespace
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter
from typing_extensions import TypedDict

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.exc import TimeoutError as PoolTimeout

from apps.api.schemas.common import ArtifactType
from apps.api.services.report_reading.artifacts import _resolve_report_path
from apps.api.services import _storage
from apps.api.services._storage import _iso
from apps.api.services.report_jin10_service import (
    _is_jin10_daily_storage_payload,
    _jin10_report_status,
    _normalize_jin10_quality_audit,
    _read_optional_json,
)
from apps.api.services.report_storage_service import _artifact_markers_by_report, _safe_model_rows
from apps.api.services.report_reading.common import (
    _REPORT_EPOCH,
    _generated_at_from_datetime,
    _generated_at_from_paths,
    _parse_report_timestamp,
    _report_index_family,
    _report_index_sort_key,
    _report_index_title,
)
from apps.api.services.report_reading.authority import (
    _final_report_status_valid,
    _final_report_verified_for_read,
    _gold_publish_allowed,
    _historical_final_report_fields,
    _load_non_authoritative_premarket_run_ids,
    _verified_macro_daily_binding,
    _non_authoritative_premarket_run_ids,
    _safe_final_report_path,
)
from apps.api.services.report_reading.detail import _load_macro_report_lineage
from apps.api.services.report_reading.legacy_macro import (
    _load_macro_event_followup_payload,
    _load_weekly_context_revision_payload,
    _macro_report_md_path,
)
from apps.api.services.report_reading.gold_policy import (
    project_gold_policy_report,
    project_gold_policy_research_identity,
)
from apps.output.gold_session_research import PERIOD_FAMILIES, period_snapshot, verified_period_bundle
from apps.output.market_risk_bundle import FAMILY as MARKET_RISK_FAMILY, verified_market_risk_bundle
from apps.runtime.output_disposition import (
    FAIL_CLOSED_AGENT_NAMES,
    OUTPUT_CLEANUP_KEY,
    is_output_purged,
    purged_output_summary,
)
from database.models.report import ReportArtifact as ReportArtifactModel
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus
from database.models.analysis import AgentOutput, AnalysisSnapshot, FinalAnalysisResult, LLMCallAudit

logger = logging.getLogger(__name__)


class _SnapshotModule(TypedDict, total=False):
    status: Any


class _SnapshotModules(TypedDict, total=False):
    options: _SnapshotModule
    macro: _SnapshotModule
    market_odds: _SnapshotModule


_snapshot_modules = TypeAdapter(_SnapshotModules)
_SHANGHAI = ZoneInfo("Asia/Shanghai")


_OBSERVATION_REPORT_FAMILIES = {
    "observation_report_markdown",
    "observation_strategy_card",
}



@dataclass(frozen=True)
class _TodayWindow:
    start: datetime
    end: datetime
    directories: tuple[str, ...]

    @classmethod
    def at(cls, now: datetime) -> _TodayWindow:
        shanghai = ZoneInfo("Asia/Shanghai")
        local_day = now.astimezone(shanghai).date()
        start = datetime.combine(local_day, time.min, shanghai).astimezone(timezone.utc)
        directories = {
            (day - timedelta(days=offset)).isoformat()
            for day in (now.date(), local_day) for offset in (0, 1)
        }
        return cls(start, start + timedelta(days=1), tuple(sorted(directories, reverse=True)))

    def recent_rows(self, model):
        return or_(
            model.trade_date.in_([date.fromisoformat(day) for day in self.directories]),
            model.created_at.between(self.start, self.end),
            model.updated_at.between(self.start, self.end),
        )


def _date_dirs(base: Path, window: _TodayWindow | None) -> list[Path]:
    candidates = (base / day for day in window.directories) if window else base.iterdir()
    return sorted((path for path in candidates if path.is_dir()), reverse=True)


def _payload_qualification(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    fields = {
        key: payload[key] for key in ("lifecycle_status", "authority", "output_mode", "review_status", "publication_status")
        if isinstance(payload.get(key), str)
    }
    if isinstance(payload.get("publish_allowed"), bool):
        fields["publish_allowed"] = payload["publish_allowed"]
    return fields


def _collect_reports(
    base_rel: str, report_type: str, fmt: str, asset: str, md_filename: str | None = None,
    window: _TodayWindow | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    base = _storage.report_storage_root() / "outputs" / base_rel / asset
    if not base.exists():
        return results
    for date_dir in _date_dirs(base, window):
        for run_dir in sorted(date_dir.iterdir(), reverse=True):
            if not run_dir.is_dir():
                continue
            available = (run_dir / md_filename).exists() if md_filename else (run_dir / "strategy_card.json").exists()
            if report_type == "final_report" and _safe_final_report_path(run_dir / "final_report.md") is None:
                continue
            generated_at = (
                _generated_at_from_paths(run_dir / md_filename)
                if md_filename
                else _generated_at_from_paths(run_dir / "strategy_card.json", run_dir / "strategy_card.md")
            )
            qualification = {}
            if report_type == "final_report":
                qualification = _historical_final_report_fields()
            elif report_type == "strategy_card":
                qualification = _payload_qualification(_read_optional_json(run_dir / "strategy_card.json"))
            results.append(
                {
                    **qualification,
                    "type": report_type,
                    "trade_date": date_dir.name,
                    "run_id": run_dir.name,
                    "report_id": run_dir.name,
                    "family": _report_index_family(report_type),
                    "title": _report_index_title(report_type, date_dir.name),
                    "format": fmt,
                    "available": available,
                    "generated_at": generated_at,
                }
            )
    if results or report_type == "final_report" or not md_filename:
        return results
    for date_dir in _date_dirs(base, window):
        if (date_dir / md_filename).exists():
            results.append(
                {
                    "type": report_type,
                    "trade_date": date_dir.name,
                    "run_id": None,
                    "report_id": date_dir.name,
                    "family": _report_index_family(report_type),
                    "title": _report_index_title(report_type, date_dir.name),
                    "format": fmt,
                    "available": True,
                    "generated_at": _generated_at_from_paths(date_dir / md_filename),
                }
            )
    return results


def _collect_reports_from_db(report_type: str, fmt: str, asset: str, window: _TodayWindow | None = None, registered_final_runs: set[str] | None = None) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    storage_root = _storage.report_storage_root()
    if not storage_root.exists():
        return results
    db = _storage._try_db_session()
    if db is None:
        return results
    try:
        from sqlalchemy import select

        from database.models.analysis import FinalAnalysisResult

        rows = db.execute(
            select(
                FinalAnalysisResult.id,
                FinalAnalysisResult.trade_date,
                FinalAnalysisResult.run_id,
                FinalAnalysisResult.snapshot_id,
                FinalAnalysisResult.final_report_path,
                FinalAnalysisResult.strategy_card_json_path,
                FinalAnalysisResult.strategy_card_md_path,
                FinalAnalysisResult.final_report_sha256,
                FinalAnalysisResult.created_at,
                FinalAnalysisResult.updated_at,
                FinalAnalysisResult.strategy_card.isnot(None).label("has_strategy_card"),
                FinalAnalysisResult.payload[OUTPUT_CLEANUP_KEY].label("output_cleanup"),
            )
            .where(FinalAnalysisResult.asset == asset, window.recent_rows(FinalAnalysisResult) if window else True)
            .order_by(FinalAnalysisResult.trade_date.desc(), FinalAnalysisResult.id.desc())
        ).mappings().all()
        for row in rows:
            if is_output_purged(row):
                continue
            # Old FinalAnalysisResult rows can point at internal observation bundles.
            paths = [row.final_report_path, row.strategy_card_json_path, row.strategy_card_md_path]
            if any(path and ({"observation_report", "observation_strategy_card"} & set(Path(path).parts)) for path in paths):
                continue
            if report_type == "final_report":
                if not row.final_report_path or (registered_final_runs and row.run_id in registered_final_runs):
                    continue
                path = _safe_final_report_path(row.final_report_path)
                if path is None:
                    continue
                verified = _final_report_verified_for_read(db, run_id=row.run_id, snapshot_id=row.snapshot_id,
                                                         path=path, digest=row.final_report_sha256)
                available = True
            elif report_type == "strategy_card":
                candidate_paths = [row.strategy_card_json_path, row.strategy_card_md_path]
                if any(candidate_paths):
                    existing_paths = [
                        resolved for path in candidate_paths if path
                        and (resolved := _resolve_report_path(path)) is not None
                        and resolved.is_relative_to(storage_root) and resolved.is_file()
                    ]
                    if not existing_paths:
                        continue
                available = bool(row.has_strategy_card)
            else:
                available = False
            report_id = row.run_id or row.snapshot_id
            results.append(
                {
                    **(_historical_final_report_fields() if report_type == "final_report" and not verified else {}),
                    "type": report_type,
                    "trade_date": _iso(row.trade_date),
                    "run_id": row.run_id,
                    "snapshot_id": row.snapshot_id,
                    "report_id": report_id,
                    "family": _report_index_family(report_type),
                    "title": _report_index_title(report_type, _iso(row.trade_date)),
                    "format": fmt,
                    "available": available,
                    "generated_at": _generated_at_from_datetime(getattr(row, "updated_at", None))
                    or _generated_at_from_datetime(getattr(row, "created_at", None)),
                }
            )
    except PoolTimeout:
        raise
    except Exception:
        pass
    finally:
        db.close()
    return results



def _infer_registry_report_format(artifacts: list[ReportArtifactModel]) -> str:
    artifact_types = {artifact.artifact_type for artifact in artifacts}
    has_markdown = bool(artifact_types & {ArtifactType.source_md, ArtifactType.analysis_md})
    has_json = ArtifactType.structured_json in artifact_types
    has_html = ArtifactType.visual_html in artifact_types
    if has_markdown and has_json:
        return "markdown+json"
    if has_html and has_json:
        return "json+html"
    if has_markdown:
        return "markdown"
    if has_json:
        return "json"
    return "registry"


def _generated_at_from_artifacts(artifacts: list[ReportArtifactModel]) -> str | None:
    latest_dt: datetime | None = None
    for artifact in artifacts:
        for candidate in (artifact.generated_at, artifact.updated_at, artifact.created_at):
            if isinstance(candidate, datetime):
                normalized = _parse_report_timestamp(candidate)
                latest_dt = normalized if latest_dt is None else max(latest_dt, normalized)
                break
    return latest_dt.isoformat() if latest_dt is not None else None


def _collect_registered_reports_from_db(
    asset: str,
    window: _TodayWindow | None = None,
    *,
    dates_only: bool = False,
    report_types: set[str] | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    db = _storage._try_db_session()
    if db is None:
        return results
    try:
        day = window.start.astimezone(_SHANGHAI).date() if window else None
        recent = True
        if window:
            updated_artifacts = select(ReportArtifactModel.report_id).where(or_(
                ReportArtifactModel.generated_at.between(window.start, window.end),
                ReportArtifactModel.updated_at.between(window.start, window.end),
                ReportArtifactModel.created_at.between(window.start, window.end),
            ))
            recent = or_(window.recent_rows(ReportItem), ReportItem.report_id.in_(updated_artifacts))
        filters = [or_(ReportItem.asset == asset, ReportItem.asset.is_(None)), recent]
        if report_types:
            # Combined history needs every family to resolve legacy precedence.
            # Only a registry-only read supplies this filter.
            kind = func.trim(func.coalesce(func.nullif(ReportItem.report_type, ""), ReportItem.family), whitespace)
            requested = kind.in_(report_types)
            if "final_report" in report_types:
                requested = or_(requested, ReportItem.family == "final_report_markdown")
            filters.append(requested)
        rows = _safe_model_rows(
            db,
            ReportItem,
            lambda: db.execute(
                select(
                    ReportItem.report_id,
                    ReportItem.family,
                    ReportItem.report_type,
                    ReportItem.title,
                    ReportItem.asset,
                    ReportItem.trade_date,
                    ReportItem.run_id,
                    ReportItem.snapshot_id,
                    ReportItem.data_status,
                    ReportItem.lifecycle_status,
                    ReportItem.report_metadata.label("report_metadata"),
                    ReportItem.created_at,
                    ReportItem.updated_at,
                )
                .where(*filters)
                .order_by(ReportItem.trade_date.desc(), ReportItem.updated_at.desc(), ReportItem.created_at.desc())
            ).mappings().all(),
        )
        report_ids = [item.report_id for item in rows if item.report_id]
        artifacts_by_report: dict[str, list[Any]] = defaultdict(list)
        if report_ids:
            artifact_rows = _safe_model_rows(
                db,
                ReportArtifactModel,
                lambda: db.execute(
                    select(
                        ReportArtifactModel.artifact_id,
                        ReportArtifactModel.report_id,
                        ReportArtifactModel.artifact_type,
                        ReportArtifactModel.file_path,
                        ReportArtifactModel.sha256,
                        ReportArtifactModel.is_primary,
                        ReportArtifactModel.generated_at,
                        ReportArtifactModel.status,
                        ReportArtifactModel.artifact_metadata.label("artifact_metadata"),
                        ReportArtifactModel.created_at,
                        ReportArtifactModel.updated_at,
                    ).where(ReportArtifactModel.report_id.in_(report_ids))
                ).mappings().all(),
            )
            for artifact in artifact_rows:
                artifacts_by_report[str(artifact.report_id)].append(artifact)
        non_authoritative_run_ids = _non_authoritative_premarket_run_ids(db, (
            item.run_id for item in rows if str(item.report_type or item.family).strip() == "macro_report"
        ))
        # The date picker needs availability and times, never model or delivery labels.
        detail_rows = () if dates_only else rows
        noon_ids = [item.report_id for item in detail_rows if item.family == "gold_macro_daily_markdown"
                    and (item.report_metadata or {}).get("delivery_mode") in {"scheduled_morning", "scheduled_noon"}]
        delivered_noon = {
            (task.final_result_id, task.snapshot_id)
            for task in _safe_model_rows(db, TaskRun, lambda: db.execute(
                select(TaskRun.final_result_id, TaskRun.snapshot_id).where(
                    TaskRun.task_type == "gold_macro_daily_noon", TaskRun.status == TaskStatus.success,
                    TaskRun.final_result_id.in_(noon_ids),
                )
            ).all())
        } if noon_ids else set()
        gold_snapshot_ids = {
            item.snapshot_id
            for item in detail_rows
            if item.report_type == "gold_policy_daily" and item.family == "gold_policy_daily_report" and item.snapshot_id
        }
        snapshots_by_binding = {}
        if gold_snapshot_ids:
            snapshot_rows = _safe_model_rows(
                db,
                AnalysisSnapshot,
                lambda: db.execute(
                    select(AnalysisSnapshot.snapshot_id, AnalysisSnapshot.run_id, AnalysisSnapshot.payload)
                    .where(AnalysisSnapshot.snapshot_id.in_(gold_snapshot_ids))
                ).mappings().all(),
            )
            snapshots_by_binding = {
                (snapshot.snapshot_id, snapshot.run_id): snapshot.payload for snapshot in snapshot_rows
            }
        run_ids = {item.run_id for item in detail_rows if item.run_id and (
            item.family == "gold_macro_daily_markdown"
            or (isinstance(item.report_metadata, dict) and isinstance(item.report_metadata.get("generation_audit_id"), str))
        )}
        generation_audits = {
            (audit.id, audit.run_id, audit.snapshot_id): audit
            for audit in _safe_model_rows(db, LLMCallAudit, lambda: db.execute(
                select(LLMCallAudit.id, LLMCallAudit.run_id, LLMCallAudit.snapshot_id,
                       LLMCallAudit.model_resolved, LLMCallAudit.report_id).where(
                    LLMCallAudit.run_id.in_(run_ids), LLMCallAudit.status == "success",
                )
            ).all())
        } if run_ids else {}
        macro_keys = Counter(
            _index_item_key(item.report_type or item.family, item.trade_date, item.run_id, item.report_id)
            for item in rows if str(item.report_type or item.family).strip() == "gold_macro_daily"
        ) if day is not None else {}
        for item in rows:
            if is_output_purged(item) or str(item.lifecycle_status or "").lower() == "purged":
                continue
            if item.family == "cme_options_research_markdown" and (item.report_metadata or {}).get("superseded_by_report_id"):
                continue
            registered_artifacts = artifacts_by_report.get(str(item.report_id), [])
            artifacts = [
                artifact
                for artifact in registered_artifacts
                if not is_output_purged(artifact)
            ]
            report_type = str(item.report_type or item.family or "").strip()
            if not report_type:
                continue
            is_gold = report_type == "gold_policy_daily" and item.family == "gold_policy_daily_report"
            if is_gold and any(is_output_purged(artifact) for artifact in registered_artifacts):
                continue
            is_final = (report_type == "final_report" or item.family == "final_report_markdown")
            if item.family in _OBSERVATION_REPORT_FAMILIES or report_type in {
                "observation_report", "observation_strategy_card",
            }:
                continue
            generated_at = (
                _generated_at_from_artifacts(artifacts)
                or _generated_at_from_datetime(item.updated_at)
                or _generated_at_from_datetime(item.created_at)
            )
            generated = _parse_report_timestamp(generated_at) if day is not None else None
            in_day = day is None or (generated is not None and generated.astimezone(_SHANGHAI).date() == day)
            if is_final:
                readable = [artifact for artifact in artifacts
                            if artifact.artifact_type == "analysis_md"
                            and _safe_final_report_path(artifact.file_path) is not None]
                if not readable:
                    continue
                report_type = "final_report"
                verified = not dates_only and in_day and _final_report_status_valid(item) and any(
                    _final_report_verified_for_read(db, run_id=item.run_id, snapshot_id=item.snapshot_id,
                                                    path=artifact.file_path, digest=artifact.sha256)
                    for artifact in readable
                )
            trade_date = _iso(item.trade_date) if item.trade_date else ""
            if report_type == "macro_report":
                if item.run_id in non_authoritative_run_ids:
                    continue
                published = _gold_publish_allowed(trade_date, item.run_id)
                if published is False or (published is True and _load_macro_report_lineage(trade_date, item.run_id) is None):
                    continue
            if item.family in PERIOD_FAMILIES and not verified_period_bundle(item, artifacts, _storage.report_storage_root()):
                continue
            if item.family == MARKET_RISK_FAMILY and not verified_market_risk_bundle(
                item, artifacts, _storage.report_storage_root()
            ):
                continue
            is_macro_daily = item.family == 'gold_macro_daily_markdown'
            metadata = item.report_metadata if isinstance(item.report_metadata, dict) else {}
            generation_audit_id = metadata.get("generation_audit_id")
            if is_macro_daily:
                key = _index_item_key(report_type, item.trade_date, item.run_id, item.report_id)
                if not in_day and report_type == "gold_macro_daily" and macro_keys.get(key) == 1:
                    continue
                bundle = _verified_macro_daily_binding(item, artifacts)
                if bundle is None:
                    continue
                generation_audit_id = bundle.audit_id
            index_item = {
                "type": report_type,
                "trade_date": trade_date,
                "run_id": item.run_id,
                "report_id": item.report_id,
                "family": item.family,
                "available": bool(artifacts),
                "generated_at": generated_at,
            }
            if item.family == MARKET_RISK_FAMILY:
                index_item.update(snapshot_id=item.snapshot_id, analysis_cutoff=metadata["analysis_cutoff"])
            if dates_only:
                if is_gold:
                    index_item["available"] = project_gold_policy_report(item, artifacts)["available"]
                results.append(index_item)
                continue
            index_item.update({
                **(_payload_qualification(item.report_metadata) if not is_gold else {}),
                "title": item.title or _report_index_title(report_type, trade_date),
                "data_status": item.data_status,
                "lifecycle_status": item.lifecycle_status,
                "format": _infer_registry_report_format(artifacts),
            })
            if item.family == "cme_options_research_markdown":
                from apps.analysis.options.report_bundle import options_report_title, verified_local_bundle, verified_settlement_report
                index_item["title"] = options_report_title(trade_date, item.title)
                index_item["cme_main_eligible"] = verified_local_bundle(metadata, artifacts, _storage.report_storage_root())
                if metadata.get("source_status") in ("FINAL", "PRELIMINARY") and (
                    index_item["cme_main_eligible"] or verified_settlement_report(metadata, artifacts, _storage.report_storage_root())
                ):
                    index_item["bulletin_phase"] = metadata["source_status"]
            if item.family in PERIOD_FAMILIES:
                from apps.api.services.research_identity import build_research_identity

                identity = build_research_identity(
                    report_id=item.report_id, run_id=item.run_id, snapshot_id=item.snapshot_id,
                    trade_date=trade_date, snapshot=period_snapshot(item), generated_at=generated_at,
                )
                index_item.update(snapshot_id=item.snapshot_id, analysis_cutoff=metadata["analysis_cutoff"],
                                  research_identity=identity)
            if isinstance(generation_audit_id, str):
                audit = generation_audits.get((generation_audit_id, item.run_id, item.snapshot_id))
                if audit and audit.report_id in (None, item.report_id):
                    index_item["generation_model"] = audit.model_resolved
            if isinstance(item.report_metadata, dict) and isinstance(item.report_metadata.get("summary"), str):
                index_item["summary"] = item.report_metadata["summary"]
            if report_type in {"final_report", "strategy_card"}:
                index_item["snapshot_id"] = item.snapshot_id
            if is_final and not verified:
                index_item.update(_historical_final_report_fields())
            if is_macro_daily:
                from apps.api.services.research_identity import build_research_identity

                if (bundle.reviewed_schedule and bundle.reviewed_schedule == (item.report_metadata or {}).get("delivery_mode")
                        and index_item.get("generation_model")
                        and (item.report_id, item.snapshot_id) in delivered_noon):
                    index_item["delivery_mode"] = bundle.reviewed_schedule
                metadata = item.report_metadata or {}
                identity = build_research_identity(
                    report_id=item.report_id, run_id=item.run_id, snapshot_id=item.snapshot_id,
                    generated_at=_parse_report_timestamp(item.updated_at or item.created_at),
                    trade_date=trade_date, snapshot={
                        'run_id': item.run_id, 'snapshot_id': item.snapshot_id, 'trade_date': trade_date,
                        'snapshot_time': metadata.get('analysis_cutoff'),
                    })
                index_item.update(snapshot_id=item.snapshot_id, data_status=item.data_status,
                    lifecycle_status='needs_review', review_status='pending',
                    authority='research_candidate', output_mode='candidate', publish_allowed=False,
                    analysis_cutoff=metadata.get('analysis_cutoff'), research_identity=identity)
            if is_gold:
                index_item.update(
                    snapshot_id=item.snapshot_id,
                    lifecycle_status=item.lifecycle_status,
                    research_identity=project_gold_policy_research_identity(
                        item, snapshots_by_binding.get((item.snapshot_id, item.run_id)),
                    ),
                    **project_gold_policy_report(item, artifacts),
                )
            if (item.report_metadata or {}).get("historical_replay") is True:
                index_item.update(authority="historical_only", output_mode="historical_replay", publish_allowed=False)
            results.append(index_item)
    except PoolTimeout:
        raise
    except Exception:
        pass
    finally:
        db.close()
    return results


def _index_identity(value: Any) -> str | None:
    """Missing values never become string IDs; literal IDs such as 'None' remain valid."""
    return value if isinstance(value, str) and value.strip() else None


def _typed_legacy_report_alias(value: str | None) -> str | None:
    if value:
        for prefix in ("final_report:", "strategy_card:"):
            if value.startswith(prefix):
                return _index_identity(value[len(prefix):])
    return None


def _legacy_index_path_run_id(file_path: Any, asset: str) -> str | None:
    """Only run-directory aliases supported by the final/strategy filesystem index."""
    path = _index_identity(file_path)
    if not path:
        return None
    parts = Path(path).parts
    filenames = {
        "final_report": {"final_report.md", "structured_report.json"},
        "strategy_card": {"strategy_card.json", "strategy_card.md"},
    }
    if len(parts) >= 5 and parts[-4] == asset and parts[-1] in filenames.get(parts[-5], set()):
        return _index_identity(parts[-2])
    return None


def _possible_cleanup_metadata(column):
    # Legacy metadata may store a serialized JSON object or the marker itself.
    return or_(
        column[OUTPUT_CLEANUP_KEY].as_string().is_not(None),
        func.lower(column["status"].as_string()).like("%purged%"),
        cast(column, String).like('"%'),
    )


def _collect_purged_report_anchors(asset: str) -> list[dict[str, Any]]:
    """Load only reader tombstone identities used to fence legacy fallbacks."""
    db = _storage._try_db_session()
    if db is None:
        return []
    anchors: list[dict[str, Any]] = []
    try:
        # A tombstone can bind to another date (or have no date). Select marker
        # candidates across dates and keep the existing identity checks below.
        marked_artifacts = _safe_model_rows(
            db, ReportArtifactModel, lambda: db.execute(
                select(ReportArtifactModel.report_id).where(or_(
                    ReportArtifactModel.status.ilike("%purged%"),
                    _possible_cleanup_metadata(ReportArtifactModel.artifact_metadata),
                )).distinct()
            ).scalars().all(),
        )
        rows = _safe_model_rows(
            db,
            ReportItem,
            lambda: db.execute(
                select(
                    ReportItem.report_id,
                    ReportItem.run_id,
                    ReportItem.snapshot_id,
                    ReportItem.trade_date,
                    ReportItem.lifecycle_status,
                    ReportItem.report_metadata.label("report_metadata"),
                    ReportItem.created_at,
                ).where(
                    or_(ReportItem.asset == asset, ReportItem.asset.is_(None)),
                    or_(
                        func.lower(ReportItem.lifecycle_status) == "purged",
                        _possible_cleanup_metadata(ReportItem.report_metadata),
                        ReportItem.report_id.in_(marked_artifacts),
                    ),
                )
            ).mappings().all(),
        )
        markers = _artifact_markers_by_report(db, rows, include_paths=True)
        for row in rows:
            artifacts = markers.get(row.report_id, ())
            row_purged = is_output_purged(row) or str(row.lifecycle_status or "").lower() == "purged"
            if not (row_purged or any(is_output_purged(artifact) for artifact in artifacts)):
                continue
            marker = purged_output_summary(row) or {}
            run_id = _index_identity(row.run_id) or _index_identity(marker.get("run_id"))
            snapshot_id = _index_identity(row.snapshot_id) or _index_identity(marker.get("snapshot_id"))
            anchors.append(
                {
                    "report_id": _index_identity(row.report_id),
                    "run_id": run_id,
                    "snapshot_id": snapshot_id,
                    "trade_date": _iso(row.trade_date) if row.trade_date else None,
                    "created_at": getattr(row, "created_at", None),
                }
            )
            for artifact in artifacts:
                if not row_purged and not is_output_purged(artifact):
                    continue
                artifact_marker = purged_output_summary(artifact) or {}
                artifact_run = _index_identity(artifact_marker.get("run_id"))
                artifact_snapshot = _index_identity(artifact_marker.get("snapshot_id"))
                if (artifact_run and artifact_run != run_id) or (artifact_snapshot and artifact_snapshot != snapshot_id):
                    anchors.append({"report_id": None, "run_id": artifact_run, "snapshot_id": artifact_snapshot})
                path_run = _legacy_index_path_run_id(getattr(artifact, "file_path", None), asset)
                if path_run and path_run not in {run_id, artifact_run}:
                    anchors.append({"report_id": None, "run_id": path_run, "snapshot_id": None})
        final_rows = _safe_model_rows(
            db,
            FinalAnalysisResult,
            lambda: db.execute(
                select(
                    FinalAnalysisResult.id,
                    FinalAnalysisResult.run_id,
                    FinalAnalysisResult.snapshot_id,
                    FinalAnalysisResult.trade_date,
                    FinalAnalysisResult.created_at,
                    FinalAnalysisResult.payload[OUTPUT_CLEANUP_KEY].label("output_cleanup"),
                ).where(
                    FinalAnalysisResult.asset == asset,
                    FinalAnalysisResult.payload[OUTPUT_CLEANUP_KEY].as_string().is_not(None),
                )
            ).mappings().all(),
        )
        for row in final_rows:
            if not is_output_purged(row):
                continue
            marker = purged_output_summary(row) or {}
            run_id = _index_identity(row.run_id) or _index_identity(marker.get("run_id"))
            anchors.append(
                {
                    "report_id": run_id,
                    "run_id": run_id,
                    "snapshot_id": _index_identity(row.snapshot_id) or _index_identity(marker.get("snapshot_id")),
                    "trade_date": _iso(row.trade_date) if row.trade_date else None,
                    "created_at": getattr(row, "created_at", None),
                }
            )
        failure_rows = _safe_model_rows(
            db,
            AgentOutput,
            lambda: db.execute(
                select(
                    AgentOutput.id,
                    AgentOutput.snapshot_id,
                    AgentOutput.asset,
                    AgentOutput.trade_date,
                    AgentOutput.run_id,
                    AgentOutput.agent_name,
                    AgentOutput.created_at,
                    AgentOutput.payload[OUTPUT_CLEANUP_KEY].label("output_cleanup"),
                ).where(
                    AgentOutput.asset == asset,
                    AgentOutput.payload[OUTPUT_CLEANUP_KEY].as_string().is_not(None),
                    AgentOutput.agent_name.in_(FAIL_CLOSED_AGENT_NAMES),
                )
            ).mappings().all(),
        )
        for row in failure_rows:
            if not is_output_purged(row):
                continue
            marker = purged_output_summary(row) or {}
            run_id = _index_identity(row.run_id) or _index_identity(marker.get("run_id"))
            anchors.append(
                {
                    "report_id": run_id,
                    "run_id": run_id,
                    "snapshot_id": _index_identity(row.snapshot_id) or _index_identity(marker.get("snapshot_id")),
                    "trade_date": _iso(row.trade_date) if row.trade_date else None,
                    "created_at": getattr(row, "created_at", None),
                }
            )
    except PoolTimeout:
        raise
    except Exception:
        return []
    finally:
        db.close()
    return anchors


def _purged_index_identity(item: dict[str, Any], anchors: list[dict[str, Any]]) -> bool:
    if not anchors or str(item.get("type") or "") not in {"final_report", "strategy_card"}:
        return False
    keys = ("report_id", "run_id", "snapshot_id")
    identities = {key: _index_identity(item.get(key)) for key in keys}
    report_alias = _typed_legacy_report_alias(identities["report_id"])
    for anchor in anchors:
        anchor_ids = {key: _index_identity(anchor.get(key)) for key in keys}
        if any(identities[key] and identities[key] == anchor_ids[key] for key in keys):
            return True
        # Registry IDs are typed run aliases; detail also supports typed snapshot
        # aliases.  Bare IDs only match their own field, never an arbitrary union.
        anchor_alias = _typed_legacy_report_alias(anchor_ids["report_id"])
        if report_alias and report_alias in {anchor_ids["run_id"], anchor_ids["snapshot_id"], anchor_alias}:
            return True
        if anchor_alias and anchor_alias in {identities["run_id"], identities["snapshot_id"]}:
            return True
    return False


def _index_item_key(report_type, trade_date, run_id, report_id) -> tuple[str, str]:
    kind = str(report_type or "").strip()
    run = str(run_id or "").strip()
    if not run:
        return kind, str(report_id or "").strip()
    if kind == "final_report":
        return kind, run
    return kind, f"{str(trade_date or '').strip()}:{run}"


def _visible_index_items(reports: list[dict[str, Any]], purged_anchors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        r
        for r in reports
        if r.get("type") not in {"observation_report", "observation_strategy_card"}
        and r.get("family") not in _OBSERVATION_REPORT_FAMILIES
        and not _purged_index_identity(r, purged_anchors)
    ]


def list_registered_index_items(asset: str = "XAUUSD") -> list[dict[str, Any]]:
    """Only registered rows can carry a generation audit; keep normal index precedence."""
    if not _storage.report_storage_trusted():
        return []
    reports = _collect_registered_reports_from_db(asset)
    visible = _visible_index_items(reports, _collect_purged_report_anchors(asset))
    rows = [row for row in _dedupe_reports_index_items(visible) if row.get("available")]
    return sorted(rows, key=_report_index_sort_key, reverse=True)


def _dedupe_reports_index_items(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in reports:
        key = _index_item_key(item.get("type"), item.get("trade_date"), item.get("run_id"), item.get("report_id"))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _collect_jin10_reports(window: _TodayWindow | None = None) -> list[dict[str, Any]]:
    base = _storage.report_storage_root() / "outputs" / "jin10"
    results: list[dict[str, Any]] = []
    if base.exists():
        for date_dir in _date_dirs(base, window):
            for run_dir in sorted((d for d in date_dir.iterdir() if d.is_dir()), reverse=True):
                payload = _read_optional_json(run_dir / "daily_analysis.json") or {}
                agent_payload = _read_optional_json(run_dir / "agent_analysis_report.json")
                quality_audit = _normalize_jin10_quality_audit(agent_payload, payload)
                is_weekly = (
                    str(payload.get("family") or "").strip() == "jin10_weekly_visual"
                    or str(payload.get("report_type") or "").strip().lower() == "weekly"
                )
                report_type = _jin10_index_report_type(
                    payload,
                    is_weekly=is_weekly,
                    title_candidates=(
                        (agent_payload or {}).get("title"),
                        payload.get("title"),
                    ),
                )
                if report_type is None:
                    continue
                item = {
                    **_payload_qualification(payload),
                    "type": report_type,
                    "trade_date": date_dir.name,
                    "run_id": run_dir.name,
                    "report_id": run_dir.name,
                    "title": (
                        (agent_payload or {}).get("title")
                        or payload.get("title")
                    ),
                    "format": "json+html",
                    "available": (
                        (run_dir / "daily_analysis.json").exists()
                        and (run_dir / "daily_analysis.html").exists()
                        and _jin10_report_status(quality_audit) == "ready"
                    ),
                    "generated_at": _generated_at_from_paths(
                        run_dir / "daily_analysis.json",
                        run_dir / "daily_analysis.html",
                        run_dir / "agent_analysis_report.json",
                        run_dir / "agent_analysis_report.md",
                    ),
                    "status": _jin10_report_status(quality_audit),
                }
                if isinstance(payload.get("summary"), str):
                    item["summary"] = payload["summary"]
                if quality_audit is not None:
                    item["quality_audit"] = quality_audit
                results.append(item)
    return results


def _jin10_index_report_type(
    payload: dict[str, Any],
    *,
    is_weekly: bool,
    title_candidates: Iterable[Any] = (),
) -> str | None:
    if is_weekly:
        return "jin10_weekly_report"
    normalized = str(payload.get("report_type") or "").strip().lower()
    family = str(payload.get("family") or "").strip().lower()
    if _is_jin10_daily_storage_payload(payload, title_candidates=title_candidates):
        return "jin10_daily_report"
    if normalized == "positioning" or family == "jin10_positioning_report":
        return "jin10_positioning_report"
    if normalized in {"technical_levels", "technical_level"} or family == "jin10_technical_levels_report":
        return "jin10_technical_levels_report"
    if normalized == "oil" or family == "jin10_oil_report":
        return "jin10_oil_report"
    if normalized == "fx" or family == "jin10_fx_report":
        return "jin10_fx_report"
    if normalized == "market_observation" or family == "jin10_market_observation_report":
        return "jin10_market_observation_report"
    return None


def _collect_index_items(
    asset: str, window: _TodayWindow | None, *, registered_types: set[str] | None = None,
) -> list[dict[str, Any]]:
    if registered_types is not None:
        # Page reads use the registry. Directory backfill stays off this path.
        reports = _collect_registered_reports_from_db(asset, window, report_types=registered_types)
        purged_anchors = _collect_purged_report_anchors(asset)
        return _dedupe_reports_index_items(_visible_index_items(reports, purged_anchors))
    reports = _collect_registered_reports_from_db(asset, window)
    registry_count = len(reports)
    registered_macro_runs = {
        (row["trade_date"], row["run_id"]) for row in reports if row.get("type") == "macro_report" and row.get("run_id")
    }
    disk_reports = _collect_reports("final_report", "final_report", "markdown", asset, "final_report.md", window)
    reports.extend(_collect_reports_from_db("strategy_card", "json+markdown", asset, window))
    disk_reports.extend(_collect_reports("strategy_card", "strategy_card", "json+markdown", asset, None, window))
    jin10_assets = {"OIL": "jin10_oil_report", "FX": "jin10_fx_report"}
    if asset == "XAUUSD" or asset in jin10_assets:
        disk_reports.extend(row for row in _collect_jin10_reports(window)
                            if asset == "XAUUSD" or row["type"] == jin10_assets[asset])

    options_base = _storage.report_storage_root() / "outputs" / "cme_options"
    if asset in {"XAUUSD", "OG"} and options_base.exists():
        for date_dir in _date_dirs(options_base, window):
            available = (date_dir / "options_analysis.json").exists() or (date_dir / "options_analysis.md").exists()
            disk_reports.append(
                {
                    **_payload_qualification(_read_optional_json(date_dir / "options_analysis.json")),
                    "type": "options_report",
                    "trade_date": date_dir.name,
                    "run_id": None,
                    "report_id": date_dir.name,
                    "family": _report_index_family("options_report"),
                    "title": _report_index_title("options_report", date_dir.name),
                    "format": "json+markdown",
                    "available": available,
                    "generated_at": _generated_at_from_paths(
                        date_dir / "options_analysis.json",
                        date_dir / "options_analysis.md",
                    ),
                }
            )

    options_run_base = _storage.report_storage_root() / "outputs" / "cme"
    if asset in {"XAUUSD", "OG"} and options_run_base.exists():
        for date_dir in _date_dirs(options_run_base, window):
            for run_dir in sorted((run for run in date_dir.iterdir() if run.is_dir()), reverse=True):
                available = any(
                    (run_dir / filename).exists()
                    for filename in (
                        "options_analysis_agent_report.md",
                        "options_analysis.md",
                        "options_analysis.json",
                    )
                )
                qualification = _payload_qualification(_read_optional_json(run_dir / "options_analysis.json"))
                if available:
                    disk_reports.append(
                        {
                            **qualification,
                            "type": "options_report",
                            "trade_date": date_dir.name,
                            "run_id": run_dir.name,
                            "report_id": _typed_report_id("cme-archive", run_dir.name),
                            "family": _report_index_family("options_report"),
                            "title": _report_index_title("options_report", date_dir.name),
                            "format": "json+markdown",
                            "available": True,
                            "generated_at": _generated_at_from_paths(
                                run_dir / "options_analysis_agent_report.md",
                                run_dir / "options_analysis.md",
                                run_dir / "options_analysis.json",
                            ),
                        }
                    )
                if available or (run_dir / "options_visual_report.html").exists():
                    disk_reports.append(
                        {
                            **qualification,
                            "type": "options_visual_report",
                            "trade_date": date_dir.name,
                            "run_id": run_dir.name,
                            "report_id": _typed_report_id("cme-archive", run_dir.name),
                            "family": _report_index_family("options_visual_report"),
                            "title": _report_index_title("options_visual_report", date_dir.name),
                            "format": "json+html",
                            "available": True,
                            "generated_at": _generated_at_from_paths(
                                run_dir / "options_visual_report.html",
                                run_dir / "options_analysis_agent_report.md",
                                run_dir / "options_analysis.md",
                                run_dir / "options_analysis.json",
                            ),
                        }
                    )

    macro_base = _storage.report_storage_root() / "outputs" / "macro"
    if asset == "XAUUSD" and macro_base.exists():
        macro_dates = _date_dirs(macro_base, window)
        macro_run_ids = [
            run_dir.name
            for date_dir in macro_dates
            for run_dir in date_dir.iterdir()
            if run_dir.is_dir()
        ]
        non_authoritative_run_ids = _load_non_authoritative_premarket_run_ids(macro_run_ids)
        for date_dir in macro_dates:
            runs = [run_dir for run_dir in date_dir.iterdir() if run_dir.is_dir()]
            if runs:
                for run_dir in sorted(runs, reverse=True):
                    if (date_dir.name, run_dir.name) in registered_macro_runs:
                        continue
                    if run_dir.name in non_authoritative_run_ids:
                        continue
                    published = _gold_publish_allowed(date_dir.name, run_dir.name)
                    if published is False:
                        continue
                    if (
                        published is True
                        and _load_macro_report_lineage(date_dir.name, run_dir.name) is None
                    ):
                        continue
                    report_md = _macro_report_md_path(run_dir)
                    if report_md is not None:
                        disk_reports.append(
                            {
                                "type": "macro_report",
                                "trade_date": date_dir.name,
                                "run_id": run_dir.name,
                                "report_id": _typed_report_id("macro_report", run_dir.name),
                                "family": _report_index_family("macro_report"),
                                "title": _report_index_title("macro_report", date_dir.name),
                                "format": "markdown",
                                "available": True,
                                "generated_at": _generated_at_from_paths(report_md),
                            }
                        )
            else:
                report_md = _macro_report_md_path(date_dir)
                if report_md is not None:
                    disk_reports.append(
                        {
                            "type": "macro_report",
                            "trade_date": date_dir.name,
                            "run_id": None,
                            "report_id": _typed_report_id("macro_report", date_dir.name),
                            "family": _report_index_family("macro_report"),
                            "title": _report_index_title("macro_report", date_dir.name),
                            "format": "markdown",
                            "available": True,
                            "generated_at": _generated_at_from_paths(report_md),
                        }
                    )
    followup_base = _storage.report_storage_root() / "outputs" / "macro_event_followup" / asset
    if followup_base.exists():
        for date_dir in _date_dirs(followup_base, window):
            for run_dir in sorted((run for run in date_dir.iterdir() if run.is_dir()), reverse=True):
                payload = _load_macro_event_followup_payload(run_dir)
                available = payload is not None and all(
                    (run_dir / filename).exists() for filename in ("source.md", "analysis.md", "report_structured.json")
                )
                if not available:
                    continue
                impact_assessment = payload.impact_assessment if isinstance(payload.impact_assessment, dict) else {}
                disk_reports.append(
                    {
                        "type": "macro_event_followup",
                        "trade_date": date_dir.name,
                        "run_id": run_dir.name,
                        "report_id": _typed_report_id("macro_event_followup", f"{date_dir.name}:{run_dir.name}"),
                        "family": _report_index_family("macro_event_followup"),
                        "title": _report_index_title("macro_event_followup", date_dir.name),
                        "format": "markdown+json",
                        "available": True,
                        "anchor_trade_date": payload.anchor_trade_date,
                        "summary": impact_assessment.get("summary"),
                        "generated_at": _generated_at_from_paths(
                            run_dir / "source.md",
                            run_dir / "analysis.md",
                            run_dir / "report_structured.json",
                        ),
                    }
                )
    weekly_revision_base = _storage.report_storage_root() / "outputs" / "weekly_context_revision" / asset
    if weekly_revision_base.exists():
        for date_dir in _date_dirs(weekly_revision_base, window):
            for run_dir in sorted((run for run in date_dir.iterdir() if run.is_dir()), reverse=True):
                payload = _load_weekly_context_revision_payload(run_dir)
                available = payload is not None and all(
                    (run_dir / filename).exists() for filename in ("source.md", "analysis.md", "report_structured.json")
                )
                if not available:
                    continue
                first_revision = payload.claim_revisions[0] if payload.claim_revisions else None
                disk_reports.append(
                    {
                        "type": "weekly_context_revision",
                        "trade_date": date_dir.name,
                        "run_id": run_dir.name,
                        "report_id": _typed_report_id(
                            "weekly_context_revision",
                            f"{date_dir.name}:{run_dir.name}",
                        ),
                        "family": _report_index_family("weekly_context_revision"),
                        "title": _report_index_title("weekly_context_revision", date_dir.name),
                        "format": "markdown+json",
                        "available": True,
                        "anchor_trade_date": payload.anchor.report_date,
                        "anchor_article_id": payload.anchor.article_id,
                        "quality_status": payload.quality_status,
                        "publication_status": payload.publication_status,
                        "publish_allowed": payload.publish_allowed,
                        "summary": first_revision.reason if first_revision is not None else None,
                        "generated_at": _generated_at_from_paths(
                            run_dir / "source.md",
                            run_dir / "analysis.md",
                            run_dir / "report_structured.json",
                        ),
                    }
                )
    for item in disk_reports:
        item.setdefault("lifecycle_status", "generated")
        item.setdefault("authority", None)
        item.setdefault("output_mode", None)
        item.setdefault("publish_allowed", False)
    reports.extend(disk_reports)
    purged_anchors = _collect_purged_report_anchors(asset)
    registered_final_runs = {
        row["run_id"] for row in reports[:registry_count] if row.get("type") == "final_report" and row.get("run_id")
        and not _purged_index_identity(row, purged_anchors)
    }
    reports[registry_count:registry_count] = _collect_reports_from_db("final_report", "markdown", asset, window, registered_final_runs)
    reports = _visible_index_items(reports, purged_anchors)
    return _dedupe_reports_index_items(reports)


def list_reports_index(
    asset: str = "XAUUSD",
    *,
    report_type: str | None = None,
    trade_date: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    status: str | None = None,
    q: str | None = None,
    today_only: bool = False,
    page: int | None = None,
    limit: int | None = None,
    registered_only: bool = False,
) -> dict[str, Any]:
    window = _TodayWindow.at(datetime.now(timezone.utc)) if today_only else None
    types = {part.strip() for part in (report_type or "").split(",") if part.strip()}
    reports = _collect_index_items(
        asset, window, registered_types=types if registered_only else None,
    ) if _storage.report_storage_trusted() else []
    status_fields = (
        "lifecycle_status",
        "review_status",
        "publication_status",
        "quality_status",
        "data_status",
        "authority",
        "output_mode",
        "status",
    )
    search_fields = ("title", "source_title", "summary", "type", "trade_date", "report_id")
    needle = (q or "").strip().casefold()
    status = (status or "").strip().casefold()
    matches = []
    for item in reports:
        day = item["trade_date"]
        if not item.get("available") or (types and item["type"] not in types):
            continue
        if (
            (trade_date and day != trade_date)
            or (date_from and day < date_from)
            or (date_to and (not day or day > date_to))
        ):
            continue
        if window:
            generated = _parse_report_timestamp(item.get("generated_at"))
            if generated is None or not window.start <= generated < window.end:
                continue
        if status and not any(status == str(item.get(key) or "").casefold() for key in status_fields):
            continue
        if needle and not any(needle in str(item.get(key) or "").casefold() for key in search_fields):
            continue
        matches.append(item)

    matches.sort(key=_report_index_sort_key, reverse=True)
    total = len(matches)
    if page is not None or limit is not None:
        page = 1 if page is None else page
        limit = 50 if limit is None else min(limit, 200)
        if page < 1 or limit < 1:
            raise ValueError("page and limit must be positive")
        start = (page - 1) * limit
        matches = matches[start : start + limit]
    return {"asset": asset, "reports": matches, "total": total, "page": page, "limit": limit, "today_only": today_only}


def _typed_report_id(report_type: str, raw_id: str) -> str:
    return f"{report_type}:{raw_id}"



def list_unified_dates(asset: str = "XAUUSD") -> dict[str, Any]:
    if not _storage.report_storage_trusted():
        return {"asset": asset, "dates": [], "total_dates": 0}
    roots = {
        "snapshot": _storage.report_storage_root() / "features" / "snapshots" / asset,
        "final_report": _storage.report_storage_root() / "outputs" / "final_report" / asset,
        "strategy_card": _storage.report_storage_root() / "outputs" / "strategy_card" / asset,
        "observation_report": _storage.report_storage_root() / "outputs" / "observation_report" / asset,
        "observation_strategy_card": _storage.report_storage_root() / "outputs" / "observation_strategy_card" / asset,
        "jin10": _storage.report_storage_root() / "outputs" / "jin10",
    }
    date_modules: dict[str, set[str]] = defaultdict(set)
    date_run_candidates: dict[tuple[str, str], tuple[datetime, bool]] = {}

    def consider_latest_run(
        date_str: str,
        run_id: str | None,
        generated_at: Any,
        *,
        registered: bool = False,
    ) -> None:
        if not run_id:
            return
        run_key = (date_str, str(run_id))
        candidate = (_parse_report_timestamp(generated_at) or _REPORT_EPOCH, registered)
        current = date_run_candidates.get(run_key)
        if (
            current is None
            or (registered and not current[1])
            or (registered == current[1] and candidate[0] > current[0])
        ):
            date_run_candidates[run_key] = candidate

    if roots["snapshot"].exists():
        for date_dir in sorted(roots["snapshot"].iterdir()):
            if not date_dir.is_dir():
                continue
            for run_dir in sorted((run for run in date_dir.iterdir() if run.is_dir()), reverse=True):
                snap_path = run_dir / "premarket_snapshot.json"
                if not snap_path.exists():
                    continue
                try:
                    snap = _snapshot_modules.validate_json(snap_path.read_bytes())
                except Exception:
                    continue
                if snap.get("options", {}).get("status") == "available":
                    date_modules[date_dir.name].add("options")
                if snap.get("macro", {}).get("status") == "available":
                    date_modules[date_dir.name].add("macro")
                if snap.get("market_odds", {}).get("status") == "available":
                    date_modules[date_dir.name].add("market_odds")
                consider_latest_run(date_dir.name, run_dir.name, _generated_at_from_paths(snap_path))

    for report_type, filename, companion_files in (
        ("final_report", "final_report.md", ()),
        ("strategy_card", "strategy_card.json", ("strategy_card.md",)),
        ("observation_report", "final_report.md", ("structured_report.json", "strategy_card.md")),
        ("observation_strategy_card", "strategy_card.json", ("structured_report.json", "strategy_card.md")),
    ):
        root = roots[report_type]
        if not root.exists():
            continue
        for date_dir in sorted(root.iterdir()):
            if not date_dir.is_dir():
                continue
            for run_dir in date_dir.iterdir():
                artifact_path = run_dir / filename
                if not run_dir.is_dir() or not artifact_path.exists():
                    continue
                date_modules[date_dir.name].add(report_type)
                consider_latest_run(
                    date_dir.name,
                    run_dir.name,
                    _generated_at_from_paths(artifact_path, *(run_dir / name for name in companion_files)),
                )

    cme_base = _storage.report_storage_root() / "outputs" / "cme_options"
    if cme_base.exists():
        for date_dir in sorted(cme_base.iterdir()):
            if date_dir.is_dir() and (
                (date_dir / "options_analysis.json").exists() or (date_dir / "options_analysis.md").exists()
            ):
                date_modules[date_dir.name].add("options")

    macro_base = _storage.report_storage_root() / "outputs" / "macro"
    if macro_base.exists():
        for date_dir in sorted(macro_base.iterdir()):
            if not date_dir.is_dir():
                continue
            if _macro_report_md_path(date_dir) is not None:
                date_modules[date_dir.name].add("macro")
            for run_dir in date_dir.iterdir():
                if not run_dir.is_dir():
                    continue
                report_path = _macro_report_md_path(run_dir)
                if report_path is not None:
                    date_modules[date_dir.name].add("macro")
                    consider_latest_run(date_dir.name, run_dir.name, _generated_at_from_paths(report_path))

    if roots["jin10"].exists():
        for date_dir in sorted(roots["jin10"].iterdir()):
            if not date_dir.is_dir():
                continue
            for run_dir in date_dir.iterdir():
                if not run_dir.is_dir() or not (run_dir / "daily_analysis.html").exists():
                    continue
                daily_path = run_dir / "daily_analysis.json"
                payload = _read_optional_json(daily_path) or {}
                is_weekly = (
                    str(payload.get("family") or "").strip() == "jin10_weekly_visual"
                    or str(payload.get("report_type") or "").strip().lower() == "weekly"
                )
                report_type = _jin10_index_report_type(payload, is_weekly=is_weekly)
                if report_type is None:
                    continue
                date_modules[date_dir.name].add(report_type)
                consider_latest_run(
                    date_dir.name, run_dir.name, _generated_at_from_paths(run_dir / "daily_analysis.html", daily_path)
                )

    # Registered report/artifact timestamps are authoritative for a known run.
    # A copied legacy file must not supersede the registry's generated time.
    for report in _collect_registered_reports_from_db(asset, dates_only=True):
        trade_date = str(report.get("trade_date") or "").strip()
        if not trade_date or not report.get("available"):
            continue
        report_type = str(report.get("type") or "").strip()
        report_family = str(report.get("family") or "").strip()
        if report_family in _OBSERVATION_REPORT_FAMILIES:
            date_modules[trade_date].add(report_family.removesuffix("_markdown"))
        elif report_type:
            module = {"macro_report": "macro", "options_report": "options"}.get(report_type, report_type)
            date_modules[trade_date].add(module)
        consider_latest_run(
            trade_date,
            report.get("run_id"),
            report.get("generated_at"),
            registered=True,
        )

    latest_by_day: dict[str, tuple[datetime, str]] = {}
    for (day, run_id), (stamp, _) in date_run_candidates.items():
        candidate = (stamp, run_id)
        if day not in latest_by_day or candidate > latest_by_day[day]:
            latest_by_day[day] = candidate

    dates_out = [
        {
            "trade_date": date_str,
            "modules": sorted(date_modules[date_str]),
            "latest_run_id": latest_by_day[date_str][1] if date_str in latest_by_day else None,
            "has_final_report": "final_report" in date_modules[date_str],
            "has_strategy_card": "strategy_card" in date_modules[date_str],
        }
        for date_str in sorted(date_modules.keys(), reverse=True)
    ]
    return {"asset": asset, "dates": dates_out, "total_dates": len(dates_out)}
