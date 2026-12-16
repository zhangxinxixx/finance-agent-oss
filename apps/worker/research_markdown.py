"""Shared audit and immutable storage for read-only gold research."""

from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select

BJT = ZoneInfo("Asia/Shanghai")


def audited_generation(db, packet, gateway, *, caller, prompt):
    """A received response can be registered again without another paid model call."""
    from apps.llm.audit import canonical_sha256, sanitize_audit_value
    from apps.llm.reader_style import with_reader_style
    from database.models.analysis import LLMCallAudit

    rid = packet["report_id"]
    request_hash = canonical_sha256(sanitize_audit_value(with_reader_style(prompt)))
    attempts = db.scalars(
        select(LLMCallAudit)
        .where(LLMCallAudit.report_id == rid, LLMCallAudit.caller == caller)
        .order_by(LLMCallAudit.created_at.desc())
    ).all()
    audit = attempts[0] if attempts else None
    # One later tick may retry an explicitly refused upstream connection, never uncertain delivery or quota.
    retry = (
        gateway is not None
        and len(attempts) == 1
        and audit.status == "failed"
        and audit.error_type == "InternalServerError"
        and "503" in (audit.error_message or "")
        and "no_available_account" in audit.error_message
        and "连接 ChatGPT 失败" in audit.error_message
        and not audit.response_text
        and audit.request_sha256 == request_hash
    )
    if audit is None or retry:
        if gateway is None:
            raise ValueError("missing original generation audit")
        db.rollback()  # Do not occupy a pool connection during the model call.
        response = gateway.chat_sync(
            messages=prompt,
            max_retries=0,
            request_timeout=900,
            audit_context=dict(
                caller=caller,
                report_id=rid,
                snapshot_id=rid,
                run_id=packet["run_id"],
                trade_date=packet["trade_date"],
                input_payload=packet,
            ),
        )
        if not response.audit_id:
            raise RuntimeError("missing research audit")
        audit = db.get(LLMCallAudit, response.audit_id)
    if (
        not audit
        or audit.status != "success"
        or audit.caller != caller
        or audit.report_id != rid
        or audit.snapshot_id != rid
        or audit.run_id != packet["run_id"]
        or audit.request_sha256 != request_hash
        or not audit.response_text
        or sha256(audit.response_text.encode()).hexdigest() != audit.response_sha256
    ):
        raise ValueError("research requires the original successful model audit")
    return audit


def store_research_bundle(db, root, packet, audit, *, caller, family, title, markdown, summary, refs, metadata):
    """Stage one immutable research bundle. Its owner commits the registry and job status together."""
    from apps.output.final_report import _safe_artifact_dir
    from apps.runtime.immutable_artifact import (
        immutable_json_item,
        immutable_text_item,
        write_immutable_artifact_bundle,
    )
    from database.queries.report import upsert_report_artifact, upsert_report_item

    rid = packet["report_id"]
    directory = _safe_artifact_dir(
        storage_root=root,
        artifact_type=caller,
        asset="XAUUSD",
        trade_date=packet["trade_date"],
        run_id=packet["run_id"],
    )
    path = directory / "analysis.md"
    meta = dict(
        **metadata,
        analysis_cutoff=packet["research_cutoff"],
        generation_audit_id=audit.id,
        output_mode="research",
        publish_allowed=False,
        execution_ready=False,
        historical_replay=packet["historical_replay"],
        execution_date=str(audit.created_at.astimezone(BJT).date()),
        summary=summary,
        input_snapshot_ids={ref["source_key"]: ref["sha256"] for ref in refs},
    )
    record = dict(
        report_id=rid,
        run_id=packet["run_id"],
        snapshot_id=rid,
        trade_date=packet["trade_date"],
        model=audit.model_resolved,
        reasoning_effort=audit.reasoning_effort_resolved,
        analysis_cutoff=packet["research_cutoff"],
        source_refs=refs,
        generation=meta,
    )
    files = write_immutable_artifact_bundle(
        [
            immutable_text_item(path, markdown),
            immutable_json_item(directory / "structured_report.json", record),
            immutable_json_item(directory / "frozen_inputs.json", packet),
        ],
        storage_root=root,
    )
    meta["artifact_sha256"] = {Path(f.target_path).name: f.content_sha256 for f in files}
    base = dict(report_id=rid, metadata=meta, source_refs=refs)
    upsert_report_item(
        db,
        dict(
            **base,
            family=family,
            report_type=caller,
            title=title,
            asset="XAUUSD",
            trade_date=packet["trade_date"],
            run_id=packet["run_id"],
            snapshot_id=rid,
            data_status="stale" if packet["historical_replay"] else "live",
            lifecycle_status="archived" if packet["historical_replay"] else "generated",
        ),
    )
    for f in files:
        file = Path(f.target_path)
        # The frozen evidence stays private to the audit. The reader gets its verified source references.
        if file.name == "frozen_inputs.json":
            continue
        upsert_report_artifact(
            db,
            dict(
                **base,
                artifact_id=f"{rid}:{file.name}",
                artifact_type="analysis_md" if path == file else "structured_json",
                file_path=str(file),
                sha256=f.content_sha256,
                byte_size=file.stat().st_size,
                status="generated",
                is_primary=file == path,
                model_name=audit.model_resolved,
                generated_at=audit.created_at.isoformat(),
                content_type="text/markdown" if path == file else "application/json",
            ),
        )
    return dict(
        status="generated",
        report_id=rid,
        audit_id=audit.id,
        path=str(path),
        model=audit.model_resolved,
        reasoning_effort=audit.reasoning_effort_resolved,
    )
