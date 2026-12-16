"""Registry-to-output checks for independent, non-publishable weekly market research."""

from hashlib import sha256
import json
import re

from apps.output.final_report import _safe_artifact_dir

FAMILY = "market_risk_weekly_markdown"


def verified_market_risk_bundle(item, artifacts, root):
    """Read the two generated artifacts only. No warehouse, model or collection at page read time."""
    meta = item.report_metadata or {}
    digest = meta.get("input_sha256")
    if (
        item.report_type != "market_risk_weekly"
        or not item.run_id
        or not item.trade_date
        or item.report_id != f"market_risk_weekly:{item.run_id}"
        or not isinstance(digest, str)
        or not re.fullmatch("[a-f0-9]{64}", digest)
        or item.snapshot_id != f"market_risk_weekly:{digest}"
        or item.lifecycle_status != "draft"
        or meta.get("output_mode") != "research"
        or meta.get("authority") != "research_candidate"
        or meta.get("review_status") != "pending"
        or meta.get("publication_status") != "not_published"
        or meta.get("publish_allowed") is not False
        or meta.get("execution_ready") is not False
    ):
        return False
    required = {"analysis_md": "analysis.md", "structured_json": "structured_report.json"}
    if len(artifacts) != 2 or {a.artifact_type for a in artifacts} != required.keys():
        return False
    try:
        directory = _safe_artifact_dir(
            storage_root=root,
            artifact_type="market_risk_weekly",
            asset="MARKET",
            trade_date=str(item.trade_date),
            run_id=item.run_id,
        )
        for a in artifacts:
            path = directory / required[a.artifact_type]
            if (
                str(path) != a.file_path
                or path.resolve() != path
                or item.report_id != a.report_id
                or a.is_primary != (a.artifact_type == "analysis_md")
                or a.status != "generated"
            ):
                return False
            raw = path.read_bytes()
            if not raw or sha256(raw).hexdigest() != a.sha256:
                return False
            if a.artifact_type == "structured_json":
                record = json.loads(raw)
                if (
                    not isinstance(record, dict)
                    or record.get("generation") != meta
                    or record.get("report_id") != item.report_id
                    or record.get("run_id") != item.run_id
                    or record.get("snapshot_id") != item.snapshot_id
                    or record.get("trade_date") != str(item.trade_date)
                ):
                    return False
    except (OSError, ValueError):
        return False
    return True
