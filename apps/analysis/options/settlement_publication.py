"""Frozen, read-only settlement research for one archived monthly gold option bulletin."""

import fcntl
import json
from datetime import UTC, datetime
from pathlib import Path

from apps.collectors.cme.downloader import CmeRawFile, build_daily_bulletin_url, bulletin_archive_path, download_cme_pdf
from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle

SCHEMA = "cme.og_settlement.v1"


def _path(root, day, sha):
    return root / "outputs" / "cme_settlement" / "OG" / day / sha / "v1.json"


def read_settlement_metrics(root, interest, as_of):
    path = _path(root, interest["trade_date"], interest["source_sha256"])
    try:
        result = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    if (result["schema_version"] != SCHEMA or result["trade_date"] != interest["trade_date"]
            or result["sources"]["PG64"]["sha256"] != interest["source_sha256"]):
        raise ValueError("CME settlement research identity differs from its archive")
    if result["phase"] != interest["phase"] or datetime.fromisoformat(result["available_at"]) > as_of:
        return None
    return result


def publish_settlement_metrics(root: Path, pg64: CmeRawFile, *, companion: CmeRawFile | None = None):
    """Value an edition once. Both collectors keep their original acquisition timestamps."""
    from apps.analysis.options.bulletin_evidence import SECTIONS, inspect_pair
    from apps.analysis.options.bulletin_model import settlement_metrics

    target = _path(root, pg64.report_date, pg64.sha256)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if target.exists():
            existing = json.loads(target.read_bytes())
            if existing["schema_version"] != SCHEMA or existing["sources"]["PG64"]["sha256"] != pg64.sha256:
                raise ValueError("CME settlement research cache identity mismatch")
            return existing, False

        companion_record = target.with_name("pg62-receipt.json")
        if companion_record.is_file():
            pg62 = CmeRawFile(**json.loads(companion_record.read_bytes()))
            if companion is not None and companion.sha256 != pg62.sha256:
                raise ValueError("PG62 conflicts with the frozen companion for this OG edition")
        else:
            pg62 = companion or download_cme_pdf(section_file=SECTIONS["PG62"], storage_root=root, max_attempts=1)
        receipts = {"PG64": pg64, "PG62": pg62}
        paths = {}
        for section, receipt in receipts.items():
            name = SECTIONS[section]
            relative = bulletin_archive_path(name, pg64.report_date, receipt.sha256)
            if (receipt.report_date != pg64.report_date or receipt.date_source != "pdf"
                    or receipt.section != name or receipt.source_url != build_daily_bulletin_url(name)
                    or receipt.raw_path != relative.as_posix()):
                raise ValueError(f"{section} receipt differs from the requested OG edition")
            paths[section] = root / relative
        audit, rows = inspect_pair(paths, day=pg64.report_date, holdings_only=True)
        for section, source in audit["sources"].items():
            receipt = receipts[section]
            if source["sha256"] != receipt.sha256 or source["bytes"] != receipt.bytes:
                raise ValueError(f"{section} archived bytes differ from its receipt")
            source["acquired_at"] = receipt.retrieved_at
        if any(datetime.fromisoformat(r.retrieved_at) > datetime.now(UTC) for r in receipts.values()):
            raise ValueError("CME source acquisition after calculation")
        write_immutable_artifact_bundle([immutable_json_item(companion_record, pg62.to_dict())], storage_root=root)
        metrics = settlement_metrics(audit, rows)
        result = dict(schema_version=SCHEMA, trade_date=pg64.report_date, phase=audit["stage"],
                      bulletin=audit["bulletin"], available_at=datetime.now(UTC).isoformat(), sources=audit["sources"],
                      controls=audit["validation"], **metrics)
        write_immutable_artifact_bundle([immutable_json_item(target, result)], storage_root=root)
        return result, True
