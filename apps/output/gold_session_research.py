"""Verify the immutable research bundle before handing its registered reader files to the API."""
from hashlib import sha256
import json
from pathlib import Path

from apps.output.final_report import _safe_artifact_dir


def session_reader_markdown(item, artifacts, root):
    """Read a local editorial edition only when both the original and revision match."""
    primary = next((a for a in artifacts if a.is_primary and a.artifact_type == "analysis_md"), None)
    if primary is None or primary.report_id != item.report_id or not primary.sha256:
        return None
    revision = (primary.artifact_metadata or {}).get("reader_markdown")
    if not isinstance(revision, dict) or revision.get("source_sha256") != primary.sha256:
        return None
    return _read_edition(item, root, revision.get("sha256"))


def archive_reader_markdown(item, artifacts, root):
    """A local reader-only companion is bound to both the registered edition and the original bytes."""
    primary = next((a for a in artifacts if a.is_primary and a.artifact_type == "analysis_md"), None)
    if not primary or primary.report_id != item.report_id or not primary.sha256 or not item.run_id:
        return None
    base = root / "outputs" / "report_reader_editions"
    receipt = base / item.run_id / f"{primary.sha256}.json"
    try:
        if receipt.parent.parent != base or receipt.resolve() != receipt or not receipt.is_file():
            return None
        revision = json.loads(receipt.read_bytes())
        original = Path(primary.file_path).resolve()
        if (not isinstance(revision, dict) or not original.is_relative_to(root / "outputs")
                or revision.get("report_id") != item.report_id or revision.get("snapshot_id") != item.snapshot_id
                or revision.get("source_sha256") != primary.sha256
                or sha256(original.read_bytes()).hexdigest() != primary.sha256):
            return None
        body = _read_edition(item, root, revision.get("sha256"))
        # A merged historical morning adds price evidence to the old text.
        # Require its matching frozen supplement as well as the original report.
        if body and item.report_id.startswith("gold_macro_daily:"):
            evidence = receipt.with_name(f"{revision['sha256']}.morning-evidence.json")
            if evidence.resolve() != evidence:
                return None
            raw = evidence.read_bytes()
            if sha256(raw).hexdigest() != revision.get("evidence_sha256"):
                return None
            facts = json.loads(raw)
            structured = next((a for a in artifacts if a.artifact_type == "structured_json"
                               and a.report_id == item.report_id), None)
            if (not isinstance(facts, dict) or facts.get("report_id") != item.report_id
                    or facts.get("snapshot_id") != item.snapshot_id or not structured or not structured.sha256
                    or facts.get("structured_sha256") != structured.sha256):
                return None
        return body
    except (OSError, ValueError):
        return None


def _read_edition(item, root, digest):
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        return None
    base = root / "outputs" / "report_reader_editions"
    path = base / item.run_id / f"{digest}.md"
    try:
        if path.parent.parent != base or path.resolve() != path:
            return None
        raw = path.read_bytes()
        return raw.decode("utf-8") if sha256(raw).hexdigest() == digest else None
    except (OSError, UnicodeError):
        return None


PERIOD_FAMILIES = {
    "gold_close_review_markdown": "gold_close_review",
    "gold_macro_weekly_markdown": "gold_macro_weekly",
}


def verified_session_bundle(item, artifacts, root):
    return _verified_bundle(item, artifacts, root, "gold_session_research")


def verified_period_bundle(item, artifacts, root):
    kind = PERIOD_FAMILIES.get(item.family)
    meta = item.report_metadata or {}
    return (kind is not None and item.report_type == kind and meta.get("output_mode") == "research"
            and bool(meta.get("analysis_cutoff")) and item.lifecycle_status == "generated"
            and all(a.status == "generated" for a in artifacts) and _verified_bundle(item, artifacts, root, kind))


def _verified_bundle(item, artifacts, root, kind):
    meta = item.report_metadata or {}
    if (meta.get("publish_allowed") is not False or meta.get("execution_ready") is not False
            or item.asset != "XAUUSD" or item.report_id != f"{kind}:{item.run_id}"
            or item.snapshot_id != item.report_id or not item.trade_date):
        return False
    try:
        directory = _safe_artifact_dir(storage_root=root, artifact_type=kind,
                                       asset=item.asset, trade_date=item.trade_date.isoformat(), run_id=item.run_id)
        hashes = meta["artifact_sha256"]
        expected = {"analysis.md": "analysis_md", "structured_report.json": "structured_json"}
        if len(artifacts) != len(expected) or set(hashes) != {*expected, "frozen_inputs.json"}:
            return False
        for artifact in artifacts:
            path = Path(artifact.file_path)
            if (expected.pop(path.name) != artifact.artifact_type or artifact.report_id != item.report_id
                    or artifact.sha256 != hashes[path.name] or path != directory / path.name
                    or artifact.is_primary != (path.name == "analysis.md")):
                return False
        for name, digest in hashes.items():
            path = directory / name
            if path.is_symlink() or sha256(path.read_bytes()).hexdigest() != digest:
                return False
        record = json.loads((directory / "structured_report.json").read_bytes())
        return (record["report_id"] == item.report_id and record["snapshot_id"] == item.snapshot_id
                and record["run_id"] == item.run_id and record["trade_date"] == item.trade_date.isoformat()
                and record["generation"] == {k: v for k, v in meta.items() if k != "artifact_sha256"})
    except (KeyError, OSError, ValueError, TypeError):
        return False


def period_snapshot(item):
    """The clock of a byte-verified local review never comes from the current dashboard."""
    return dict(run_id=item.run_id, snapshot_id=item.snapshot_id, trade_date=item.trade_date.isoformat(),
                snapshot_time=item.report_metadata["analysis_cutoff"])
