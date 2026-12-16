"""Verified chart projections for legacy intraday batches whose sealed card predates OHLC storage."""

import json
from pathlib import Path

from apps.analysis.strategy.intraday_v1.models import utc
from apps.analysis.strategy.intraday_v11.models import fingerprint
from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle


def _path(root: Path, batch_id: str, manifest: str) -> Path:
    key = fingerprint([batch_id, manifest])
    path = (root / "outputs" / "intraday_plan" / "XAUUSD" / "pa" / f"{key}.json").resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("invalid intraday chart archive location")
    return path


def save_verified_pa(root: Path, analysis: dict, manifest: str, proofs: dict) -> Path:
    path = _path(root, analysis["batch_id"], manifest)
    payload = {"manifest": manifest, "proofs_sha256": fingerprint(proofs), "analysis": analysis}
    write_immutable_artifact_bundle(
        [immutable_json_item(path, {**payload, "sha256": fingerprint(payload)})], storage_root=root,
    )
    return path


def read_verified_pa(root: Path, batch_id: str, cutoff, manifest: str, proofs: dict) -> dict | None:
    try:
        raw = _path(root, batch_id, manifest).read_bytes()
    except FileNotFoundError:
        return None
    doc = json.loads(raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("analysis"), dict):
        raise ValueError("invalid intraday chart archive")
    digest = doc.pop("sha256")
    analysis = doc["analysis"]
    if (
        doc["manifest"] != manifest or doc["proofs_sha256"] != fingerprint(proofs)
        or fingerprint(doc) != digest or analysis["batch_id"] != batch_id
        or utc(analysis["as_of"]) != cutoff or analysis["schema_version"] != "intraday_plan.pa.v1"
        or analysis["origin"] != "verified_archive"
    ):
        raise ValueError("intraday chart archive does not match the frozen batch")
    return analysis
