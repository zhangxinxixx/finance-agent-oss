"""Compute the read-only settlement view after the existing CME collection window."""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.analysis.options.settlement_publication import publish_settlement_metrics
from apps.collectors.cme.downloader import DEFAULT_SECTION_FILE
from apps.worker.pipelines.cme_archive import collected_bulletin
from database.models.engine import SessionLocal


def publish_structure(root: Path, raw) -> dict:
    """Use the verified settlement for this bulletin without invoking report generation."""
    from uuid import uuid4
    from apps.analysis.options.settlement_publication import read_settlement_metrics
    from apps.features.options.verified_open_interest import verified_open_interest
    from apps.worker.pipelines.cme import CmePipelineState, run_cme_step
    from database.queries.cme_readmodel import read_cme_published_document

    with SessionLocal() as db:
        now = datetime.now(UTC)
        interest = verified_open_interest(db, now)
        if not interest or interest["source_sha256"] != raw.sha256 or read_settlement_metrics(root, interest, now) is None:
            raise ValueError("期权页面等待同一份公报的持仓和结算结果")
        saved = read_cme_published_document(db, kind="snapshot", trade_date=raw.report_date)
        if saved.status == "available":
            source = (saved.content.get("data_source") or {}).get("input_snapshot_ids") or {}
            if source.get("raw_file_sha256") == raw.sha256:
                return {"status": "reused", "result_id": saved.result_id}
        elif saved.reason not in {"publication_missing", "source_changed", "run_not_current", "result_quality_blocked"}:
            raise ValueError(f"期权页面未通过发布检查：{saved.reason}")
        summary = run_cme_step("option_wall", CmePipelineState(raw_file=raw), db=db,
                               storage_root=root, run_id=str(uuid4()))
        if summary["status"] != "success":
            raise ValueError(f"本次公告结构未完成：{summary['status']}")
        return {"status": "published", "result_id": summary["persistence"]["result_id"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage-root", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report-only", action="store_true", help="Generate the research report from the settled edition.")
    mode.add_argument("--structure-only", action="store_true", help="Update the options page from the collected and settled bulletin.")
    args = parser.parse_args(argv)
    root = args.storage_root.resolve()
    with SessionLocal() as db:
        raw = collected_bulletin(db, root, DEFAULT_SECTION_FILE, datetime.now(UTC))
    if raw is None:
        print(json.dumps({"status": "no_collected_edition"}))
        return
    if args.structure_only:
        print(json.dumps(publish_structure(root, raw)))
        return
    if args.report_only:
        from apps.analysis.options.settlement_publication import read_settlement_metrics
        from apps.features.options.verified_open_interest import verified_open_interest
        from apps.llm.gateway import LLMGateway
        from scripts.enhance_options_report import generate_collected_options_report

        with SessionLocal() as db:
            now = datetime.now(UTC)
            interest = verified_open_interest(db, now)
            if not interest or interest["source_sha256"] != raw.sha256:
                raise ValueError("CME report requires the verified inventory from this collection")
            settlement = read_settlement_metrics(root, interest, now)
            if settlement is None:
                raise ValueError("matched CME settlement analysis has not completed")
            gateway = LLMGateway.for_report(db=db, stream=False, timeout=360)
            report = generate_collected_options_report(db, settlement, storage_root=root, gateway=gateway)
        print(json.dumps({"report_id": report["report_id"], "reused": report.get("reused", False)}))
        return
    result, created = publish_settlement_metrics(root, raw)
    print(json.dumps({"status": "computed" if created else "reused", "trade_date": result["trade_date"],
                      "phase": result["phase"], "pg64_sha256": raw.sha256, "net_gex": result["net_gex"]}))


if __name__ == "__main__":
    main()
