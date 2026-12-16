"""Read the intraday chart and plans for exactly one verified daily gold study."""
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.services import _storage
from apps.output.gold_session_research import session_reader_markdown, verified_session_bundle
from apps.output.session_pa import reader_pa
from apps.runtime.output_disposition import is_output_purged
from database.models.report import ReportItem
from database.queries.report import get_report_artifacts


def get_session_strategy(db: Session, report_id: str | None = None) -> dict | None:
    if not _storage.report_storage_trusted():
        return None
    root = _storage.report_storage_root()
    now = datetime.now(UTC)
    query = select(ReportItem).where(
        ReportItem.asset == "XAUUSD", ReportItem.family == "gold_session_research_markdown",
        ReportItem.lifecycle_status.in_(("generated", "archived")), ReportItem.created_at <= now,
    )
    if report_id is not None:
        query = query.where(ReportItem.report_id == report_id)
    # A later replay must not displace the active day's generated edition.
    item = db.scalar(query.order_by(
        ReportItem.trade_date.desc().nullslast(), (ReportItem.lifecycle_status == "generated").desc(),
        ReportItem.created_at.desc(), ReportItem.report_id.desc(),
    ).limit(1))
    if not item or is_output_purged(item):
        return None
    artifacts = get_report_artifacts(db, item.report_id)
    if any(is_output_purged(a) for a in artifacts) or not verified_session_bundle(item, artifacts, root):
        return None
    primary = next(a for a in artifacts if a.is_primary)
    metadata = primary.artifact_metadata or {}
    if not metadata.get("session_pa"):
        return None
    revision = session_reader_markdown(item, artifacts, root)
    if metadata.get("reader_markdown") and not revision:
        return None
    try:
        view, _ = reader_pa(root, item, primary, revision)
        if datetime.fromisoformat(view["as_of"]) > now:
            return None
        historical = view["historical"] or item.lifecycle_status == "archived" or datetime.fromisoformat(view["market_close"]) <= now
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("Unverified gold strategy revision") from exc
    return {**view, "trade_date": item.trade_date.isoformat(), "historical": historical,
            "report_title": item.title, "report_cutoff": item.report_metadata["analysis_cutoff"]}
