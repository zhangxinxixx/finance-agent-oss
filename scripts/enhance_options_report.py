#!/usr/bin/env python3
"""Render an options analysis prompt, import Markdown, or generate a registered LLM report."""

from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Generate LLM enhancement prompt from options analysis snapshot")
    parser.add_argument(
        "--snapshot-json",
        help="Path to options_analysis.json (optional with --generate, which selects Beijing D-1)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output path for the prompt (default: stdout)",
    )
    parser.add_argument(
        "--agent-response",
        default=None,
        help="Path to agent's Markdown response. If provided, writes enhanced report.",
    )
    parser.add_argument(
        "--report-output",
        default=None,
        help="Path for the enhanced report (only with --agent-response)",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Optional run id used for AgentOutput traceability when persisting enhanced output.",
    )
    parser.add_argument(
        "--generate", action="store_true", help="Generate a new report from the current verified warehouse publication."
    )
    parser.add_argument("--storage-root", type=Path, help="Artifact storage root for --generate")
    args = parser.parse_args()
    if args.generate and (
        not args.storage_root or args.agent_response or args.output or args.report_output or args.run_id
    ):
        parser.error(
            "--generate requires --storage-root and optionally --snapshot-json, without import or prompt output flags"
        )

    snapshot = None
    if args.snapshot_json:
        snap_path = Path(args.snapshot_json)
        if not snap_path.is_file():
            parser.error(f"snapshot not found: {snap_path}")
        snapshot = json.loads(snap_path.read_text(encoding="utf-8"))
    elif not args.generate:
        parser.error("--snapshot-json is required for prompt rendering and manual enhancement")

    if args.generate:
        from apps.llm.gateway import LLMGateway
        from database.models.engine import SessionLocal

        with SessionLocal() as db:
            result = generate_warehouse_report(
                db, snapshot, storage_root=args.storage_root, gateway=LLMGateway.for_report(db=db)
            )
        print(json.dumps(result, ensure_ascii=False))
        return

    if args.agent_response:
        _apply_enhancement(snapshot, args.agent_response, args.report_output, run_id=args.run_id)
        return

    from apps.analysis.options.llm_conclusion import build_conclusion_prompt

    prompt = build_conclusion_prompt(snapshot)
    if args.output:
        Path(args.output).write_text(prompt, encoding="utf-8")
        print(f"Prompt written: {args.output}")
    else:
        print(prompt)


def generate_warehouse_report(db, snapshot, *, storage_root, gateway):
    import fcntl
    from datetime import UTC, datetime
    from tempfile import TemporaryDirectory
    from uuid import NAMESPACE_URL, uuid5

    from apps.analysis.options.bulletin_evidence import collect_pair, required_day
    from database.models.report import ReportItem
    from database.queries.cme_readmodel import read_cme_published_document

    cutoff = datetime.now(UTC)
    day = required_day(cutoff)
    if snapshot is not None and snapshot["trade_date"] != day:
        raise ValueError(f"strict Beijing D-1 expected {day}, supplied {snapshot['trade_date']}")
    document = read_cme_published_document(
        db, kind="snapshot", audience="gold_input", trade_date=day, published_as_of=cutoff
    )
    if document.status != "available" or not document.content or document.content.get("trade_date") != day:
        latest = read_cme_published_document(db, kind="snapshot", audience="gold_input", published_as_of=cutoff)
        latest_day = (latest.content or {}).get("trade_date") if latest.status == "available" else None
        raise ValueError(
            f"no verified warehouse bulletin for Beijing D-1 {day}: {document.status}; "
            f"latest verified warehouse trade_date={latest_day}"
        )
    if snapshot is not None and document.content != snapshot:
        raise ValueError("input differs from the verified warehouse publication")
    snapshot = document.content
    from apps.runtime.report_model import REPORT_MODELS
    provider = gateway.config.get_provider()
    if (
        provider.name != "cockpit"
        or provider.default_model not in REPORT_MODELS
        or gateway.config.fallback_providers
    ):
        raise ValueError(
            "CME reports require a configured report model on cockpit without fallback providers"
        )

    with TemporaryDirectory(prefix="cme-bulletin-") as temporary:
        evidence, details, paths = collect_pair(snapshot, cutoff, Path(temporary))
        identity = [
            day,
            evidence["bulletin"],
            evidence["stage"],
            *(evidence["sources"][section]["sha256"] for section in ("PG62", "PG64")),
        ]
        report_id = f"options_research:{uuid5(NAMESPACE_URL, '/'.join(identity))}"
        locks = Path(storage_root) / "outputs" / "options_research"
        locks.mkdir(parents=True, exist_ok=True)
        with (locks / f".{report_id.split(':')[1]}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            existing = db.get(ReportItem, report_id)
            if existing is not None:
                from apps.analysis.options.main_report import verified_local_bundle

                if not verified_local_bundle(existing.report_metadata, existing.artifacts, Path(storage_root)):
                    raise ValueError("registered CME edition has incomplete local artifacts")
                return {
                    "report_id": report_id,
                    "audit_id": existing.report_metadata["generation_audit_id"],
                    "model": existing.report_metadata["model"],
                    "reused": True,
                }
            return _generate_main_report(
                db, report_id, document.result_id, evidence, details, paths, cutoff, storage_root, gateway
            )


def _replace_short_report(db, current, previous_id):
    from database.models.report import ReportItem

    old = db.get(ReportItem, previous_id)
    if old is None:
        return False
    old_meta, new_meta = old.report_metadata or {}, current.report_metadata or {}
    if (old.family != current.family or old.trade_date != current.trade_date or old.asset != current.asset
            or old_meta.get("cme_research_qualification") != "cme_paired_research.v1"
            or new_meta.get("cme_research_qualification") != "cme_paired_research.v2"
            or old_meta.get("source_status") != new_meta.get("source_status")
            or any(not old_meta.get("input_snapshot_ids", {}).get(k)
                   or old_meta["input_snapshot_ids"][k] != new_meta.get("input_snapshot_ids", {}).get(k)
                   for k in ("PG62", "PG64"))):
        raise ValueError("cannot replace research from another CME edition")
    if old_meta.get("superseded_by_report_id") == current.report_id:
        return False
    old.report_metadata = {**old_meta, "superseded_by_report_id": current.report_id}
    current.report_metadata = {**new_meta, "supersedes_report_id": old.report_id}
    return True


def generate_collected_options_report(db, settlement, *, storage_root, gateway, review_draft_id=None):
    """Run the options research process for the exact edition used by the settlement worker."""
    import fcntl
    from datetime import UTC, datetime
    from uuid import NAMESPACE_URL, uuid5

    from apps.analysis.options.bulletin_evidence import SECTIONS, inspect_pair
    from apps.analysis.options.report_bundle import verified_local_bundle, verified_settlement_report
    from apps.collectors.cme.downloader import bulletin_archive_path
    from apps.features.options.verified_open_interest import verified_open_interest
    from database.models.report import ReportItem
    from database.models.analysis import LLMCallAudit
    from sqlalchemy import select

    cutoff = datetime.now(UTC)
    day, stage = settlement["trade_date"], settlement["phase"]
    hashes = {s: settlement["sources"][s]["sha256"] for s in SECTIONS}
    edition = "/".join((day, settlement["bulletin"], stage, hashes["PG62"], hashes["PG64"]))
    formal_id = f"options_research:{uuid5(NAMESPACE_URL, edition)}"
    previous_id = f"options_research:{uuid5(NAMESPACE_URL, 'cme_paired_research.v1/' + edition)}"
    identity = f"options_research:{uuid5(NAMESPACE_URL, 'cme_paired_research.v2/' + edition)}"
    locks = Path(storage_root) / "outputs" / "options_research"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / f".{identity.split(':')[1]}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = db.get(ReportItem, identity)
        if existing:
            if not any(check(existing.report_metadata, existing.artifacts, Path(storage_root))
                       for check in (verified_local_bundle, verified_settlement_report)):
                raise ValueError("registered CME edition has incomplete local artifacts")
            if _replace_short_report(db, existing, previous_id):
                db.commit()
            return {"report_id": existing.report_id, "reused": True}
        completed = db.scalar(select(LLMCallAudit).where(LLMCallAudit.report_id == identity,
            LLMCallAudit.snapshot_id == identity, LLMCallAudit.caller == "options.invoke_options_llm",
            LLMCallAudit.status == "success").order_by(LLMCallAudit.created_at.desc()).limit(1))
        draft = None
        if review_draft_id:
            draft = db.get(LLMCallAudit, review_draft_id)
            if (draft is None or not draft.response_text
                    or not (draft.status == "unknown" or completed is not None and draft.id == completed.id)
                    or draft.caller != "options.invoke_options_llm" or draft.report_id not in (formal_id, identity)):
                raise ValueError("CME editorial review requires the received draft from this edition")
        elif completed is None and db.scalar(select(LLMCallAudit.id).where(LLMCallAudit.report_id == identity,
                       LLMCallAudit.caller == "options.invoke_options_llm", LLMCallAudit.status == "unknown").limit(1)):
            raise ValueError("CME report delivery is uncertain; review the existing response before another call")
        oi = verified_open_interest(db, cutoff)
        if not oi or (oi["trade_date"], oi["phase"], oi["source_sha256"]) != (day, stage, hashes["PG64"]):
            raise ValueError("CME research requires the selected edition's verified inventory")
        paths = {s: Path(storage_root) / bulletin_archive_path(name, day, hashes[s]) for s, name in SECTIONS.items()}
        evidence, details = inspect_pair(paths, day=day, allow_unprinted_pnt=True)
        if ((evidence["stage"], evidence["bulletin"]) != (stage, settlement["bulletin"])
                or any(evidence["sources"][s]["sha256"] != sha for s, sha in hashes.items())):
            raise ValueError("CME research sources differ from the frozen settlement edition")
        for section, source in evidence["sources"].items():
            source["acquired_at"] = settlement["sources"][section]["acquired_at"]
        missing = [dict(expiry=c["expiry"], side=c["side"], field=c["field"])
                   for c in evidence["validation"] if c.get("status") == "not_printed"]
        evidence["control_review"] = {"passed": len(evidence["validation"]) - len(missing), "not_printed": missing}
        evidence["inventory_binding"] = oi["binding_id"]
        evidence["settlement_available_at"] = settlement["available_at"]
        # Keep the unfiltered two-month, per-expiry model coverage bound to this edition.
        evidence["inventory_coverage"] = [{k: m[k] for k in ("expiry", "rows", "modelled_rows", "open_interest", "modelled_oi")}
                                          for m in settlement["months"]]
        return _generate_main_report(db, identity, None, evidence, details, paths, cutoff, storage_root, gateway,
                                     draft=draft, completed=completed, previous_id=previous_id)


def _verified_research_input(completed, report_id, packet):
    original = (completed.context or {}).get("input_payload") or {}
    prior = original.get("cme_main_analysis", {})
    if (not completed.run_id or original.get("run_id") != completed.run_id
            or original.get("snapshot_id") != report_id
            or any(prior.get(k) != packet.get(k) for k in
                   ("trade_date", "bulletin", "stage", "control_review", "inventory_binding", "params", "skew", "roots"))
            or any(prior.get("sources", {}).get(s, {}).get("sha256") != packet["sources"][s]["sha256"]
                   for s in ("PG62", "PG64"))):
        raise ValueError("successful CME response belongs to different frozen inputs")
    return original


def _generate_main_report(db, report_id, result_id, evidence, details, paths, cutoff, storage_root, gateway,
                          *, draft=None, completed=None, previous_id=None):
    from uuid import uuid4
    from datetime import datetime
    from mimetypes import guess_type

    from apps.analysis.options.agent_output import bind_options_snapshot_lineage, persist_options_agent_output
    from apps.analysis.options.bulletin_evidence import BJT
    from apps.analysis.options.bulletin_model import build_model
    from apps.analysis.options.llm_conclusion import invoke_options_llm, parse_llm_response
    from apps.analysis.options.main_report import (
        attachments,
        inventory_by_side,
        research_packet,
        validate_chapters,
        comparison_and_events,
        edition_tag,
    )
    from apps.analysis.options.report_bundle import options_report_title
    from apps.output.final_report import _safe_artifact_dir
    from apps.runtime.immutable_artifact import (
        immutable_json_item,
        immutable_text_item,
        write_immutable_artifact_bundle,
    )
    from database.models.analysis import LLMCallAudit
    from database.queries.report import upsert_report_artifact, upsert_report_item

    day = evidence["trade_date"]
    model = build_model(evidence, details)
    if evidence.get("control_review"):
        affected = {c["expiry"] for c in evidence["control_review"]["not_printed"]}
        if affected:
            scored = [w for w in model["walls"] if w["expiry"] not in affected]
            inventory = [{k: w[k] for k in ("expiry", "strike", "oi", "gex", "abs_doi", "regular")}
                         for w in model["walls"] if w["expiry"] in affected]
            model["walls"] = scored + sorted(inventory, key=lambda w: (-w["oi"], w["strike"]))
            model["wall_method"] += " For months with an unprinted PNT control, return OI-ranked inventory levels only."
    packet = research_packet(evidence, model)
    if completed is not None:
        original = _verified_research_input(completed, report_id, packet)
        # Only an explicit review of this exact, still unregistered response can start a new call.
        if draft is not None and draft.id == completed.id:
            packet = dict(original["cme_main_analysis"])
            packet["editorial_review"] = {
                "draft_audit_id": draft.id, "draft": draft.response_text, "revised_at": datetime.now(BJT).isoformat(),
            }
            completed = None
    else:
        if evidence.get("inventory_binding"):
            from apps.analysis.options.edition_context import edition_context
            packet["edition_context"] = edition_context(db, Path(storage_root), evidence, details, cutoff)
            cutoff = datetime.now(BJT)
            packet["research_cutoff"] = cutoff.isoformat()
        packet["historical_comparison"], packet["official_events"] = comparison_and_events(
            db, evidence, details, cutoff, Path(storage_root)
        )
        if draft is not None:
            packet["editorial_review"] = {"draft_audit_id": draft.id, "draft": draft.response_text}
    if completed is None:
        packet["inventory_by_side"] = inventory_by_side(evidence["contracts"], details)
    run_id = completed.run_id if completed is not None else str(uuid4())
    ids = {s: r["sha256"] for s, r in evidence["sources"].items()}
    if result_id:
        ids["warehouse_structure"] = result_id
    elif evidence.get("inventory_binding"):
        ids["warehouse_inventory_binding"] = evidence["inventory_binding"]
    elif not evidence.get("historical_replay"):
        raise ValueError("CME warehouse generation requires its verified structure result")
    refs = [
        {"source": "CME", "section": s, "source_url": r["url"], "report_date": day, **r}
        for s, r in evidence["sources"].items()
    ]
    source = {
        "input_snapshot_ids": ids,
        "source_refs": refs,
        "status": evidence["stage"],
        "product": "OG",
        "expiries": list(evidence["contracts"]),
    }
    research = bind_options_snapshot_lineage(
        {
            "schema_version": "cme_main_analysis.v1",
            "trade_date": day,
            "snapshot_id": report_id,
            "data_source": source,
            "cme_main_analysis": packet,
            "dealer_position_unknown": True,
        },
        run_id=run_id,
    )
    if completed is None:
        response = invoke_options_llm(research, gateway=gateway, report_id=report_id)
    else:
        # A successful report call can outlive a failed validation or artifact transaction.
        # Publish its original prompt context and text only after matching the immutable inputs.
        research = original
        response = {"audit_id": completed.id, "model": completed.model_resolved, "provider": completed.provider_resolved,
                    "markdown": parse_llm_response(completed.response_text), "latency_ms": completed.latency_ms}
    audit = db.get(LLMCallAudit, response["audit_id"]) if response.get("audit_id") else None
    if (
        audit is None
        or audit.status != "success"
        or audit.run_id != run_id
        or audit.report_id != report_id
        or audit.snapshot_id != report_id
        or audit.model_resolved != response["model"]
        or audit.model_resolved != gateway.config.get_provider().default_model
        or parse_llm_response(audit.response_text or "") != response["markdown"]
    ):
        raise ValueError("options research generation lacks a matching successful audit")
    validate_chapters(response["markdown"], research["cme_main_analysis"])
    directory = _safe_artifact_dir(
        storage_root, artifact_type="options_research", asset="XAUUSD", trade_date=day, run_id=run_id
    )
    tag = edition_tag(evidence, datetime.now(BJT))
    primary = f"OG_{tag}.md"
    files = write_immutable_artifact_bundle(
        [
            immutable_text_item(directory / primary, response["markdown"]),
            immutable_json_item(directory / "options_analysis.json", research),
            *attachments(directory, evidence, model, details, paths, tag),
        ],
        storage_root=storage_root,
    )
    agent = persist_options_agent_output(
        research,
        artifact_dir=directory,
        run_id=run_id,
        llm_markdown=response["markdown"],
        llm_result={**response, "request_messages": audit.request_messages},
        session=db,
    )
    metadata = {
        "generation_audit_id": audit.id,
        **({"reviewed_draft_audit_id": research["cme_main_analysis"]["editorial_review"]["draft_audit_id"]}
           if research["cme_main_analysis"].get("editorial_review") else {}),
        "model": audit.model_resolved,
        "agent_output_id": agent["agent_output_id"],
        "input_snapshot_ids": ids,
        "source_status": source["status"],
        "output_mode": "research",
        **({"cme_research_qualification": "cme_paired_research.v2", "control_review": evidence["control_review"]}
           if evidence.get("inventory_binding") else {"cme_main_qualification": "cme_main_analysis.v1"}),
        "publish_allowed": False,
    }
    lineage = {"report_id": report_id, "source_refs": refs, "metadata": metadata}
    item = upsert_report_item(
        db,
        {
            **lineage,
            "family": "cme_options_research_markdown",
            "report_type": "options_report",
            "title": options_report_title(day),
            "asset": "XAUUSD",
            "trade_date": day,
            "run_id": run_id,
            "snapshot_id": report_id,
            "data_status": "live",
            "lifecycle_status": "generated",
        },
    )
    for artifact in files:
        path = Path(artifact.target_path)
        kind = {".md": "analysis_md", ".json": "structured_json", ".pdf": "raw_file"}.get(path.suffix, "parsed_file")
        upsert_report_artifact(
            db,
            {
                **lineage,
                "artifact_id": f"{report_id}:{path.name}",
                "artifact_type": kind,
                "file_path": str(path),
                "storage_backend": "local_fs",
                "sha256": artifact.content_sha256,
                "byte_size": path.stat().st_size,
                "status": "generated",
                "content_type": guess_type(path.name)[0],
                "is_primary": path.name == primary,
            },
        )
    if previous_id:
        _replace_short_report(db, item, previous_id)
    db.commit()
    return {"report_id": report_id, "audit_id": audit.id, "model": audit.model_resolved, "directory": str(directory)}


def _apply_enhancement(
    snapshot: dict,
    agent_response_path: str,
    report_output: str | None,
    run_id: str | None = None,
) -> None:
    """Apply the agent's Markdown response to create an enhanced report."""
    from apps.analysis.options.agent_output import persist_options_agent_output
    from apps.analysis.options.llm_conclusion import parse_llm_response

    response_text = Path(agent_response_path).read_text(encoding="utf-8")
    markdown = parse_llm_response(response_text)

    if not markdown:
        print("ERROR parsing agent response: empty markdown", file=sys.stderr)
        sys.exit(1)

    if report_output:
        Path(report_output).write_text(markdown, encoding="utf-8")
        print(f"Enhanced report written: {report_output}")
        persisted = persist_options_agent_output(
            snapshot,
            artifact_dir=Path(report_output).resolve().parent,
            run_id=run_id,
            llm_markdown=markdown,
        )
        print(f"Enhanced agent output persisted: {persisted['agent_output_id']}")
    else:
        print(markdown)


if __name__ == "__main__":
    main()
