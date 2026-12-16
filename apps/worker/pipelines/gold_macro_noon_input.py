"""Freeze an observation-only noon input from a known morning edition and settled warehouse bars."""
from copy import deepcopy
from datetime import UTC, timedelta
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select

from apps.analysis.snapshots.builder import _formal_snapshot_content_id, _formal_snapshot_section
from apps.features.market_data.formal_snapshot_loader import load_formal_market_snapshots
from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle
from database.models.raw_source import RawSourceFile, RawSourceLoad
from database.queries.analysis import upsert_analysis_snapshot


def build_noon_observation(db, base, *, cutoff, run_id, source_root):
    prices = load_formal_market_snapshots(db, as_of=cutoff).market_prices
    spot = prices.xauusd_spot
    if (spot.close is None or spot.bar_close_time is None or spot.alignment_status != "aligned"
            or spot.quality_status == "blocked" or not timedelta(0) <= cutoff - spot.bar_close_time <= timedelta(minutes=15)):
        return None
    prior_prices = (base.payload.get("market_prices") or {}).get("data") or {}
    root = Path(source_root).resolve()
    receipts = []
    for bar in (spot, prices.gc_futures):
        if bar.close is None:
            continue
        # An identical GC observation was already available in the verified parent.
        if bar is prices.gc_futures and bar.model_dump(mode="json") == prior_prices.get("gc_futures"):
            continue
        for ref in bar.source_refs:
            if not ref.raw_path or not (bar.bar_close_time <= ref.retrieved_at <= cutoff):
                return None
            path = (root / ref.raw_path).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                return None
            digest = sha256(path.read_bytes()).hexdigest()
            proof = db.execute(select(RawSourceFile.id, RawSourceFile.created_at.label("raw_created"),
                                      RawSourceLoad.created_at.label("load_created"), RawSourceLoad.completed_at).select_from(RawSourceFile)
                .join(RawSourceLoad, RawSourceLoad.raw_file_id == RawSourceFile.id)
                .where(RawSourceFile.storage_root == str(root), RawSourceFile.raw_path == ref.raw_path,
                       RawSourceFile.sha256 == digest, RawSourceFile.source_key == ref.source,
                       RawSourceFile.collected_at == ref.retrieved_at, RawSourceFile.collected_at <= cutoff,
                       RawSourceFile.created_at <= cutoff, RawSourceLoad.created_at <= cutoff,
                       RawSourceLoad.completed_at <= cutoff, RawSourceLoad.status == "completed",
                       RawSourceLoad.dataset == "candles", RawSourceLoad.loaded_records == RawSourceLoad.expected_records,
                       RawSourceLoad.loaded_records > 0, RawSourceLoad.rejected_records == 0)
                .order_by(RawSourceLoad.completed_at, RawSourceFile.id).limit(1)).first()
            if proof is None:
                return None
            known_at = max(proof.raw_created, proof.load_created, proof.completed_at)
            receipts.append({"raw_file_id": proof.id, "raw_path": ref.raw_path, "sha256": digest,
                             "source": ref.source, "known_at": known_at.astimezone(UTC).isoformat()})
    result = deepcopy(base.payload)
    result.pop("input_validation", None)
    result.update(run_id=str(run_id), snapshot_id=f"XAUUSD:{base.trade_date}:{run_id}", snapshot_time=cutoff.isoformat())
    result["market_prices"] = _formal_snapshot_section(prices, section_name="market_prices", snapshot_time=result["snapshot_time"])
    result["input_snapshot_ids"]["market_prices"] = _formal_snapshot_content_id(prices)
    result["input_snapshot_ids"]["noon_parent"] = base.snapshot_id
    result["noon_market_basis"] = {
        "kind": "completed_5m", "price": spot.close, "observed_at": spot.bar_close_time.isoformat(),
        "parent_snapshot_id": base.snapshot_id, "parent_sha256": base.payload_sha256,
        "parent_snapshot_time": base.payload["snapshot_time"], "receipts": receipts,
    }
    return result


def persist_noon_observation(db, snapshot, storage_root):
    path = Path(storage_root).resolve() / "features" / "gold_macro_noon" / snapshot["trade_date"] / snapshot["run_id"] / "input.json"
    write_immutable_artifact_bundle([immutable_json_item(path, snapshot)], storage_root=Path(storage_root))
    return upsert_analysis_snapshot(db, {**snapshot, "payload": snapshot, "status": "partial"}, str(path))
