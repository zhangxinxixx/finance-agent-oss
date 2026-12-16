"""Point-in-time read-only loader for Polymarket market-odds research context.

Supplies verified, cutoff-bounded supplemental market-odds context to gold
main-research snapshots and coordinator/market-odds agents without ever
triggering network calls or overriding core readiness/regime rules.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from apps.features.market_odds.polymarket_evidence import (
    POLYMARKET_ARTIFACT_NAME,
    SUPPLEMENTAL_INFLUENCE_POLICY,
    PolymarketOddsSnapshot,
)
from apps.worker.market_odds import ANALYSIS_ARTIFACT_NAME

_MAX_AGE_HOURS = 72


def _parse_utc(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def load_market_odds_research_context(
    *,
    storage_root: Path | str,
    cutoff: datetime | str | None = None,
    max_age_hours: int = _MAX_AGE_HOURS,
) -> dict[str, Any]:
    """Load the latest Polymarket market-odds summary observed at or before ``cutoff``."""

    root = Path(storage_root).expanduser().resolve()
    cutoff_dt = _parse_utc(cutoff) if cutoff is not None else datetime.now(UTC)
    if cutoff_dt is None:
        cutoff_dt = datetime.now(UTC)
    earliest_allowed = cutoff_dt - timedelta(hours=max_age_hours)

    base = root / "features" / "market_odds" / "polymarket"
    if not base.is_dir():
        return {
            "status": "unavailable",
            "reason": "no_polymarket_market_odds_archive",
            "provider_role": "supplemental_source",
            "influence_policy": dict(SUPPLEMENTAL_INFLUENCE_POLICY),
        }

    for date_dir in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
        for snap_dir in sorted((p for p in date_dir.iterdir() if p.is_dir()), reverse=True):
            feature_path = snap_dir / POLYMARKET_ARTIFACT_NAME
            if not feature_path.is_file():
                continue
            try:
                snapshot = PolymarketOddsSnapshot.model_validate_json(feature_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            obs_dt = _parse_utc(snapshot.published_at)
            if obs_dt is None or obs_dt > cutoff_dt:
                continue
            if obs_dt < earliest_allowed:
                return {
                    "status": "stale",
                    "reason": "latest_polymarket_snapshot_exceeds_max_age",
                    "snapshot_id": snapshot.snapshot_id,
                    "as_of": snapshot.published_at,
                    "provider_role": "supplemental_source",
                    "influence_policy": dict(SUPPLEMENTAL_INFLUENCE_POLICY),
                }
            if snapshot.extraction_status != "accepted":
                continue

            analysis_path = root / "outputs" / "market_odds" / "polymarket" / date_dir.name / snap_dir.name / ANALYSIS_ARTIFACT_NAME
            analysis: dict[str, Any] = {}
            if analysis_path.is_file():
                try:
                    loaded = json.loads(analysis_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        analysis = loaded
                except (OSError, ValueError, json.JSONDecodeError):
                    analysis = {}

            accepted_items = [item for item in snapshot.items if item.extraction_status == "accepted"]
            return {
                "status": "available",
                "schema_version": "market_odds_research_context.v1",
                "source_kind": snapshot.source_kind,
                "provider_role": "supplemental_source",
                "data_category": "external_opinion",
                "snapshot_id": snapshot.snapshot_id,
                "report_id": snapshot.report_id,
                "trade_date": snapshot.trade_date,
                "as_of": snapshot.published_at,
                "headline": analysis.get("headline"),
                "overview": analysis.get("overview"),
                "gold_implication": analysis.get("gold_analysis"),
                "domain_cards": analysis.get("domain_cards") or [],
                "traditional_references": [r.model_dump(mode="json") for r in snapshot.traditional_references],
                "accepted_item_count": len(accepted_items),
                "total_item_count": len(snapshot.items),
                "source_refs": list(snapshot.source_refs),
                "influence_policy": dict(SUPPLEMENTAL_INFLUENCE_POLICY),
            }

    return {
        "status": "unavailable",
        "reason": "no_accepted_polymarket_snapshot_before_cutoff",
        "provider_role": "supplemental_source",
        "influence_policy": dict(SUPPLEMENTAL_INFLUENCE_POLICY),
    }
