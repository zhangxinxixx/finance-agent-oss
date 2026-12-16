"""Worker orchestration for primary-source Polymarket market-odds refresh.

Collects live Polymarket contracts, attaches persisted traditional market
references (spot prices, FedWatch, CME options) from local DB/storage without
triggering external collection for them, runs deterministic thematic analysis,
and persists immutable feature + analysis bundles.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from apps.analysis.market_odds.thematic_analysis import build_market_odds_thematic_analysis
from apps.analysis.services.market_odds_comparison import compare_market_odds
from apps.collectors.market_odds.polymarket import (
    PolymarketCollectionResult,
    collect_polymarket_market_odds,
)
from apps.features.market_odds.polymarket_evidence import (
    POLYMARKET_ARTIFACT_NAME,
    PolymarketOddsSnapshot,
    TraditionalMarketReference,
    build_polymarket_odds_snapshot,
    write_polymarket_odds_snapshot,
)

ANALYSIS_ARTIFACT_NAME = "analysis.json"
LATEST_ATTEMPT_NAME = "latest_attempt.json"


def market_odds_settings() -> dict[str, int]:
    def _int(name: str, default: int, lower: int, upper: int) -> int:
        value = int(os.environ.get(name, default))
        if not lower <= value <= upper:
            raise ValueError(f"invalid_{name}")
        return value

    poll = _int("MARKET_ODDS_POLL_INTERVAL_MINUTES", 120, 15, 1440)
    staleness = _int("MARKET_ODDS_STALENESS_MINUTES", 360, 30, 4320)
    return {
        "poll_interval_minutes": poll,
        "allowed_staleness_seconds": staleness * 60,
    }


def _parse_utc(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _latest_attempt_path(storage_root: Path) -> Path:
    return storage_root / "outputs" / "market_odds" / "polymarket" / LATEST_ATTEMPT_NAME


def _read_latest_attempt(storage_root: Path) -> dict[str, Any] | None:
    path = _latest_attempt_path(storage_root)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _iter_polymarket_feature_files(storage_root: Path) -> list[tuple[str, str, Path]]:
    base = storage_root / "features" / "market_odds" / "polymarket"
    if not base.is_dir():
        return []
    found: list[tuple[str, str, Path]] = []
    for date_dir in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
        for snap_dir in sorted((p for p in date_dir.iterdir() if p.is_dir()), reverse=True):
            artifact = snap_dir / POLYMARKET_ARTIFACT_NAME
            if artifact.is_file():
                found.append((date_dir.name, snap_dir.name, artifact))
    return found


def load_traditional_market_references(
    session: Session | None,
    *,
    storage_root: Path,
    as_of: datetime,
) -> tuple[list[TraditionalMarketReference], list[dict[str, Any]]]:
    """Read already-persisted spot/macro/FedWatch/CME references without live collection."""

    refs: list[TraditionalMarketReference] = []
    internal_events: list[dict[str, Any]] = []
    stale_cutoff = as_of - timedelta(days=5)

    if session is not None:
        try:
            from database.queries.warehouse_read import (
                list_completed_warehouse_candles,
                list_warehouse_macro_observations,
            )

            # 1. Spot candles for XAUUSD / XAGUSD
            for asset, label in (("XAUUSD", "现货黄金 XAUUSD"), ("XAGUSD", "现货白银 XAGUSD")):
                candles = list_completed_warehouse_candles(
                    session,
                    asset=asset,
                    timeframe="1d",
                    as_of=as_of,
                    bar_duration=timedelta(days=1),
                    limit=2,
                )
                if candles:
                    latest = candles[0]
                    obs_dt = latest.open_time
                    if obs_dt.tzinfo is None:
                        obs_dt = obs_dt.replace(tzinfo=UTC)
                    change_text = None
                    if len(candles) >= 2 and candles[1].close:
                        pct = (float(latest.close) - float(candles[1].close)) / float(candles[1].close) * 100.0
                        change_text = f"日变动 {pct:+.2f}%"
                    refs.append(
                        TraditionalMarketReference(
                            key=asset,
                            label=label,
                            asset=asset,
                            value=round(float(latest.close), 2),
                            unit="USD/oz",
                            change_text=change_text,
                            observed_at=obs_dt.astimezone(UTC).isoformat(),
                            source=str(latest.source or "warehouse_candle"),
                            status="available" if obs_dt >= stale_cutoff else "stale",
                        )
                    )

            # 2. Macro & Oil observations
            macro_specs = (
                ("DCOILWTICO", "WTI", "WTI 原油", "USD/bbl"),
                ("DXY", "DXY", "美元指数 DXY", ""),
                ("DGS2", "US02Y", "美国 2Y 国债收益率", "%"),
                ("DGS10", "US10Y", "美国 10Y 国债收益率", "%"),
                ("DFII10", "REAL10Y", "美国 10Y 实际利率", "%"),
                ("T10YIE", "T10YIE", "10Y 通胀补偿", "%"),
            )
            for symbol, ref_asset, label, unit in macro_specs:
                rows = list_warehouse_macro_observations(session, symbol=symbol, as_of=as_of, limit=2)
                if not rows:
                    continue
                latest = rows[0]
                obs_date = getattr(latest, "observation_date", None)
                obs_iso = f"{obs_date.isoformat()}T00:00:00+00:00" if obs_date is not None else None
                obs_dt = _parse_utc(obs_iso) if obs_iso else None
                change_text = None
                if len(rows) >= 2 and rows[1].value is not None and latest.value is not None:
                    diff = float(latest.value) - float(rows[1].value)
                    if unit == "%":
                        change_text = f"较前值 {diff * 100:+.1f}bp"
                    else:
                        change_text = f"较前值 {diff:+.2f}"
                refs.append(
                    TraditionalMarketReference(
                        key=ref_asset,
                        label=label,
                        asset=ref_asset,
                        value=round(float(latest.value), 3) if latest.value is not None else None,
                        unit=unit,
                        change_text=change_text,
                        observed_at=obs_iso,
                        source=str(latest.source_key or "warehouse_macro"),
                        status="available" if (obs_dt is not None and obs_dt >= stale_cutoff) else "stale",
                    )
                )
        except Exception:  # noqa: BLE001
            # Never fail Polymarket refresh because an optional reference table is missing
            pass

        # 3. Persisted CME FedWatch snapshot + strictly comparable FOMC events
        try:
            from database.queries.fedwatch_results import get_latest_fedwatch_result

            fw = get_latest_fedwatch_result(session, as_of=as_of.isoformat())
            if isinstance(fw, dict):
                path = fw.get("market_implied_path") if isinstance(fw.get("market_implied_path"), dict) else {}
                next_meeting = path.get("next_meeting") if isinstance(path.get("next_meeting"), dict) else None
                fw_as_of = str(fw.get("as_of") or (fw.get("health") or {}).get("source_as_of") or "").strip() or None
                if next_meeting and next_meeting.get("meeting_date"):
                    meeting_date = str(next_meeting["meeting_date"])
                    hike_p = next_meeting.get("hike_probability")
                    hold_p = next_meeting.get("hold_probability")
                    cut_p = next_meeting.get("cut_probability")
                    parts = []
                    if isinstance(hike_p, (int, float)):
                        parts.append(f"加息 {hike_p * 100:.1f}%")
                    if isinstance(hold_p, (int, float)):
                        parts.append(f"维持 {hold_p * 100:.1f}%")
                    if isinstance(cut_p, (int, float)):
                        parts.append(f"降息 {cut_p * 100:.1f}%")
                    fw_dt = _parse_utc(fw_as_of) if fw_as_of else None
                    refs.append(
                        TraditionalMarketReference(
                            key="FEDWATCH",
                            label=f"CME FedWatch ({meeting_date})",
                            asset="FEDWATCH",
                            value=" / ".join(parts) if parts else "缺失",
                            unit="",
                            observed_at=fw_as_of,
                            source="cme_fedwatch",
                            status="available" if (fw_dt is not None and fw_dt >= stale_cutoff) else "stale",
                        )
                    )
                    # Emit comparable internal FOMC events matching Polymarket predicates
                    trade_date = as_of.date().isoformat()
                    for predicate, target_bp, prob_val in (
                        ("hike_25bp", 25.0, hike_p),
                        ("hold", 0.0, hold_p),
                        ("cut_25bp", -25.0, cut_p),
                    ):
                        if not isinstance(prob_val, (int, float)):
                            continue
                        internal_events.append(
                            {
                                "event_id": f"cme_fedwatch:{meeting_date}:{predicate}",
                                "underlying": "FED_POLICY_RATE",
                                "event_type": "policy_outcome",
                                "predicate": predicate,
                                "target_value": target_bp,
                                "target_unit": "bp",
                                "probability_semantics": "event_occurs_before_horizon",
                                "horizon_start": trade_date,
                                "horizon_end": meeting_date,
                                "probability": float(prob_val),
                                "observed_at": fw_as_of,
                                "source_refs": [
                                    {
                                        "source": "cme_fedwatch",
                                        "snapshot_id": fw.get("snapshot_id"),
                                        "meeting_date": meeting_date,
                                        "observed_at": fw_as_of,
                                    }
                                ],
                            }
                        )
        except Exception:  # noqa: BLE001
            pass

    # 4. Latest CME Gold Options summary from persisted outputs (if present)
    try:
        cme_base = storage_root / "outputs" / "options" / "XAUUSD"
        if cme_base.is_dir():
            for date_dir in sorted((p for p in cme_base.iterdir() if p.is_dir()), reverse=True)[:3]:
                for run_dir in sorted((p for p in date_dir.iterdir() if p.is_dir()), reverse=True):
                    snap_file = run_dir / "options_snapshot.json"
                    if not snap_file.is_file():
                        continue
                    cme_payload = json.loads(snap_file.read_text(encoding="utf-8"))
                    walls = cme_payload.get("walls") if isinstance(cme_payload, dict) else None
                    call_w = (walls or {}).get("call_oi_walls") or []
                    put_w = (walls or {}).get("put_oi_walls") or []
                    top_call = call_w[0].get("strike") if call_w and isinstance(call_w[0], dict) else None
                    top_put = put_w[0].get("strike") if put_w and isinstance(put_w[0], dict) else None
                    if top_call or top_put:
                        text_parts = []
                        if top_call:
                            text_parts.append(f"Call 墙 ${float(top_call):,.0f}")
                        if top_put:
                            text_parts.append(f"Put 墙 ${float(top_put):,.0f}")
                        refs.append(
                            TraditionalMarketReference(
                                key="CME_GOLD_OPTIONS",
                                label=f"CME 黄金期权结构 ({date_dir.name})",
                                asset="CME_GOLD_OPTIONS",
                                value=" / ".join(text_parts),
                                unit="",
                                observed_at=f"{date_dir.name}T00:00:00+00:00",
                                source="cme_daily_bulletin",
                                status="available" if _parse_utc(f"{date_dir.name}T00:00:00+00:00") >= stale_cutoff else "stale",
                            )
                        )
                    raise StopIteration
    except StopIteration:
        pass
    except Exception:  # noqa: BLE001
        pass

    return refs, internal_events


def _compute_internal_comparisons(
    snapshot: PolymarketOddsSnapshot,
    internal_events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    if not internal_events:
        return comparisons
    for item in snapshot.items:
        if item.extraction_status != "accepted":
            continue
        ext_dict = item.model_dump(mode="json")
        ext_dict["observed_at"] = item.quote_observed_at
        ext_dict["analysis_eligible"] = True
        for internal in internal_events:
            res = compare_market_odds(external=ext_dict, internal=internal)
            if res["comparison_status"] == "not_comparable":
                continue
            comparisons.append(
                {
                    **res,
                    "external_item_id": item.item_id,
                    "internal_event_id": internal.get("event_id"),
                }
            )
    return comparisons


def refresh_polymarket_market_odds(
    session: Session | None,
    *,
    storage_root: Path | str,
    now: datetime | None = None,
    collector=None,
    force: bool = False,
    scheduled_for: str | None = None,
    run_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Execute one idempotent Polymarket market-odds refresh + thematic analysis."""

    clock = _parse_utc(now) if now is not None else datetime.now(UTC)
    root = Path(storage_root).expanduser().resolve()
    settings = market_odds_settings()
    latest_attempt = _read_latest_attempt(root)

    due = force or latest_attempt is None
    if not due and latest_attempt is not None:
        last_at_raw = latest_attempt.get("collected_at") or latest_attempt.get("attempted_at")
        if last_at_raw:
            last_at = _parse_utc(last_at_raw)
            if scheduled_for is not None:
                tick = _parse_utc(scheduled_for)
                if tick > clock:
                    raise ValueError("market_odds_schedule_in_future")
                due = last_at < tick or latest_attempt.get("status") == "failed"
            else:
                due = (
                    (clock - last_at).total_seconds() >= settings["poll_interval_minutes"] * 60
                    or latest_attempt.get("status") == "failed"
                )
        else:
            due = True

    if dry_run:
        existing = _iter_polymarket_feature_files(root)
        return {
            "status": "dry_run",
            "due": due,
            "force": force,
            "storage_root": root.as_posix(),
            "poll_interval_minutes": settings["poll_interval_minutes"],
            "existing_snapshot_count": len(existing),
            "latest_existing_snapshot": existing[0][1] if existing else None,
            "latest_attempt": latest_attempt,
            "written": [],
            "skipped": ["collection_and_persistence"] if not due else [],
            "failed": [],
        }

    if not due and latest_attempt is not None:
        return {
            "status": "skipped",
            "reason": "poll_interval_not_due",
            "snapshot_id": latest_attempt.get("snapshot_id"),
            "trade_date": latest_attempt.get("trade_date"),
            "as_of": latest_attempt.get("collected_at"),
            "written": [],
            "skipped": [str(latest_attempt.get("snapshot_id") or "latest")],
            "failed": [],
        }

    collect_fn = collector or collect_polymarket_market_odds
    collected: PolymarketCollectionResult = collect_fn(
        storage_root=root,
        now=clock,
        persist_raw=True,
    )

    if collected.status == "failed" or not collected.events:
        attempt = {
            "status": "failed",
            "reason": "polymarket_collection_failed",
            "snapshot_id": collected.snapshot_id,
            "trade_date": collected.trade_date,
            "collected_at": collected.collected_at,
            "attempted_at": clock.isoformat(),
            "run_id": run_id,
            "raw_path": collected.raw_path,
            "errors": collected.errors,
        }
        _write_json_atomic(_latest_attempt_path(root), attempt)
        return {
            **attempt,
            "item_count": 0,
            "accepted_item_count": 0,
            "written": [collected.raw_path] if collected.raw_path else [],
            "skipped": [],
            "failed": ["polymarket_collection"],
        }

    traditional_refs, internal_events = load_traditional_market_references(
        session,
        storage_root=root,
        as_of=clock,
    )
    snapshot = build_polymarket_odds_snapshot(
        collected.raw_payload,
        raw_bytes=collected.raw_bytes,
        raw_path=collected.raw_path,
        snapshot_id=collected.snapshot_id,
        generated_at=clock.isoformat(),
        traditional_references=traditional_refs,
        internal_reference_events=internal_events,
    )
    comparisons = _compute_internal_comparisons(snapshot, internal_events)
    analysis = build_market_odds_thematic_analysis(
        snapshot,
        internal_comparisons=comparisons,
        generated_at=clock.isoformat(),
    )

    feature_dir = root / "features" / "market_odds" / "polymarket" / snapshot.trade_date / snapshot.snapshot_id
    output_dir = root / "outputs" / "market_odds" / "polymarket" / snapshot.trade_date / snapshot.snapshot_id
    feature_path = write_polymarket_odds_snapshot(snapshot, output_dir=feature_dir)
    analysis_path = _write_json_atomic(output_dir / ANALYSIS_ARTIFACT_NAME, analysis)

    accepted_count = sum(1 for item in snapshot.items if item.extraction_status == "accepted")
    overall_status = "ok" if snapshot.extraction_status == "accepted" and collected.status == "ok" else "partial"
    attempt = {
        "status": overall_status,
        "snapshot_id": snapshot.snapshot_id,
        "report_id": snapshot.report_id,
        "trade_date": snapshot.trade_date,
        "collected_at": snapshot.published_at,
        "attempted_at": clock.isoformat(),
        "run_id": run_id,
        "extraction_status": snapshot.extraction_status,
        "collection_status": collected.status,
        "event_count": snapshot.event_count,
        "item_count": len(snapshot.items),
        "accepted_item_count": accepted_count,
        "comparable_internal_count": len(comparisons),
        "headline": analysis.get("headline"),
        "raw_path": collected.raw_path,
        "feature_path": feature_path.as_posix(),
        "analysis_path": analysis_path.as_posix(),
        "errors": collected.errors,
    }
    attempt_path = _write_json_atomic(_latest_attempt_path(root), attempt)

    return {
        **attempt,
        "source_refs": snapshot.source_refs,
        "written": [
            p for p in (collected.raw_path, feature_path.as_posix(), analysis_path.as_posix(), attempt_path.as_posix())
            if p
        ],
        "skipped": [],
        "failed": [e["query"] for e in collected.errors] if collected.errors else [],
    }
