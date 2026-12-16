"""Weekly research. An edition binds one immutable input set to one draft."""

from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from apps.collectors.research.market_risk import FRED_REFRESH, capture_public, parse_public
from apps.features.research.market_risk_study import study
from apps.llm.audit import canonical_sha256
from apps.output.final_report import _safe_artifact_dir
from apps.runtime.immutable_artifact import immutable_json_item, immutable_text_item, write_immutable_artifact_bundle
from apps.worker.gold_session_evidence import NY, bjt
from apps.worker.market_risk_evidence import warehouse_inputs
from apps.worker.market_risk_sources import verified_notes
from apps.worker.policy_liquidity_evidence import as_of, read_version, weekly_context
from database.models.report import ReportItem
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep
from database.queries.report import upsert_report_artifact, upsert_report_item

KIND = "market_risk_weekly"


def identity(day, edition):
    if type(day) is not date or day.weekday() != 4 or type(edition) is not int or edition < 1:
        raise ValueError("use a Friday and a positive edition")
    uid = uuid5(NAMESPACE_URL, f"{KIND}/{day}/{edition}")
    return uid, f"{KIND}:{uid}"


def _paths(root, day, uid):
    folder = _safe_artifact_dir(
        storage_root=root, artifact_type=KIND, asset="MARKET", trade_date=str(day), run_id=str(uid)
    )
    inputs = root / "features" / KIND / str(day) / str(uid) / "frozen_inputs.json"
    if inputs.resolve() != inputs:
        raise ValueError("invalid frozen input location")
    return inputs, folder


def _external_inputs(day, root, cutoff, receipts, notes, *, write):
    public = (
        parse_public(receipts, root, day, cutoff)
        if receipts is not None
        else dict(series={}, sources={}, gaps=[], capex={"status": "unavailable"})
    )
    public["notes"] = verified_notes(notes, day, cutoff, root, write=write)
    return public


def _attach_policy(packet, context):
    packet["policy_liquidity"] = context
    if not context or context.get("status") == "stale":
        packet["gaps"].append(dict(source="policy_liquidity", reason="no_recent_verified_snapshot"))
        return
    report = context["report"]
    if report["status"] != "SUCCESS":
        packet["gaps"].extend(report["gaps"])
    # Monday's releases can refer to Friday. Preserve the warehouse vintage, adding only later
    # observations through the trade date and keeping the extra release's own capture time.
    for key, symbol, field in (("sofr", "SOFR", "rate_pct"), ("overnight", "EFFR", "effr_pct")):
        if key not in context["refs"]:
            continue
        values = packet["series"].get(symbol, {})
        added = {
            dt: obs[field]
            for dt, obs in report["funding_history"].items()
            if max(values, default="") < dt <= packet["trade_date"] and obs.get(field) is not None
        }
        if added:
            packet["series"].setdefault(symbol, {}).update(added)
            packet["sources"].setdefault(symbol, []).insert(0, dict(**context["refs"][key], dates=sorted(added)))


def prepare(warehouse, source_root, root, day, *, edition=1, manifest=None, notes=None, collect=False, api_key=None):
    uid, rid = identity(day, edition)
    now = datetime.now(UTC)
    close = datetime.combine(day, time(17), NY)
    if not close <= now < close + timedelta(days=7):
        raise ValueError("only the last completed week may accept new inputs, use verify for archived editions")
    receipts = json.loads(manifest.read_bytes()) if manifest else None
    if collect and receipts is None:
        receipts = capture_public(root, day, api_key=api_key)
    cutoff = datetime.now(UTC)
    supplement = _external_inputs(day, root, cutoff, receipts, notes, write=collect)
    local = warehouse_inputs(warehouse, source_root, day, cutoff)
    overlaps = local["series"].keys() & supplement["series"].keys()
    if overlaps - FRED_REFRESH:
        raise ValueError("two sources claim the same series")
    for key in overlaps:
        if max(supplement["series"][key]) < max(local["series"][key]):
            supplement["gaps"].append(dict(source=key, reason="older_supplement_kept_warehouse_vintage"))
            del supplement["series"][key], supplement["sources"][key]
    packet = dict(
        schema="market_risk_weekly.v1",
        report_type=KIND,
        report_id=rid,
        run_id=str(uid),
        edition=edition,
        trade_date=str(day),
        research_cutoff=bjt(cutoff),
        market_close=close.isoformat(),
        sources={**local["sources"], **supplement["sources"]},
        series={**local["series"], **supplement["series"]},
        gaps=local["gaps"] + supplement["gaps"],
        capex=supplement["capex"],
        notes=supplement["notes"],
        policy=local["policy"],
        fedwatch=local.get("fedwatch"),
        leads=local["leads"],
        calendar=local["calendar"],
        public_capture=receipts,
    )
    _attach_policy(packet, as_of(root, cutoff))
    return packet


def _receipt(packet, result, status, **extra):
    return dict(
        status=status,
        report_id=packet["report_id"],
        run_id=packet["run_id"],
        input_sha256=canonical_sha256(packet),
        research_cutoff=packet["research_cutoff"],
        series=len(packet["series"]),
        quality=result["quality"],
        diagnosis=result["diagnosis"],
        publish_allowed=False,
        execution_ready=False,
        **extra,
    )


def _inputs(path, task, rid):
    packet = json.loads(path.read_bytes())
    if (
        packet["report_id"] != rid
        or packet["run_id"] != str(task.id)
        or packet["trade_date"] != task.trade_date
        or task.snapshot_id != f"{KIND}:{canonical_sha256(packet)}"
    ):
        raise ValueError("frozen weekly input identity or digest mismatch")
    return packet


def _register(db, task, root, folder, packet, result, editorial, markdown):
    uid, rid = packet["run_id"], packet["report_id"]
    snapshot = task.snapshot_id
    existing = folder / "structured_report.json"
    generated = (
        json.loads(existing.read_bytes())["generation"]["generated_at"]
        if existing.is_file()
        else bjt(datetime.now(UTC))
    )
    refs = [
        dict(
            source_key=key,
            source_url=ref["url"],
            captured_at=ref["retrieved_at"],
            sha256=ref.get("sha256") or canonical_sha256(ref),
            snapshot_id=snapshot,
        )
        for key, entries in packet["sources"].items()
        for ref in entries
    ]
    for ref in packet["notes"] + packet["policy"] + ([packet["fedwatch"]] if packet["fedwatch"] else []):
        refs.append(
            dict(
                source_key=ref.get("source_key") or ref["label"],
                source_url=ref["url"],
                sha256=ref["sha256"],
                captured_at=ref["retrieved_at"],
            )
        )
    meta = dict(
        analysis_cutoff=packet["research_cutoff"],
        generated_at=generated,
        output_mode="research",
        authority="research_candidate",
        publication_status="not_published",
        review_status="pending",
        publish_allowed=False,
        execution_ready=False,
        input_sha256=canonical_sha256(packet),
        editorial_sha256=canonical_sha256(editorial),
        quality=result["quality"]["status"],
    )
    if packet.get("scheduled_for"):
        meta.update(writer="market_risk_weekly", report_cadence="weekly", scheduled_for=packet["scheduled_for"],
                    dagster_run_id=packet["dagster_run_id"], synthesis_method="rules", model_calls=0)
    record = dict(
        report_id=rid,
        snapshot_id=snapshot,
        run_id=uid,
        trade_date=packet["trade_date"],
        source_refs=refs,
        generation=meta,
        results=result,
        capex=packet["capex"],
        editorial=editorial,
    )
    context = packet.get("policy_liquidity")
    if context and context.get("report"):
        meta["policy_liquidity_id"] = context["snapshot_id"]
        record["policy_liquidity"] = context
        refs.extend(
            dict(
                source_key=f"policy_liquidity.{key}",
                source_url=r["url"],
                captured_at=r["retrieved_at"],
                sha256=r["sha256"],
                snapshot_id=context["snapshot_id"],
            )
            for key, r in context["refs"].items()
        )
    outputs = [
        immutable_text_item(folder / "analysis.md", markdown),
        immutable_json_item(folder / "structured_report.json", record),
    ]
    files = write_immutable_artifact_bundle(outputs, storage_root=root)
    base = dict(report_id=rid, metadata=meta, source_refs=refs)
    upsert_report_item(
        db,
        dict(
            **base,
            family=f"{KIND}_markdown",
            report_type=KIND,
            title=f"每周市场风险分析｜{packet['trade_date']} 当周",
            asset=None,
            trade_date=packet["trade_date"],
            run_id=uid,
            snapshot_id=snapshot,
            data_status="live" if meta["quality"] == "SUCCESS" else "partial",
            lifecycle_status="draft",
        ),
    )
    for item in files:
        path = Path(item.target_path)
        primary = path.name == "analysis.md"
        upsert_report_artifact(
            db,
            dict(
                **base,
                artifact_id=f"{rid}:{path.name}",
                artifact_type="analysis_md" if primary else "structured_json",
                file_path=str(path),
                sha256=item.content_sha256,
                byte_size=path.stat().st_size,
                is_primary=primary,
                generated_at=generated,
                status="generated",
                content_type="text/markdown" if primary else "application/json",
            ),
        )


def _verify_supplements(root, packet):
    day = date.fromisoformat(packet["trade_date"])
    if packet.get("public_capture"):
        cutoff = datetime.fromisoformat(packet["research_cutoff"])
        public = parse_public(packet["public_capture"], root, day, cutoff)
        for key in FRED_REFRESH & public["series"].keys():
            if max(public["series"][key]) < max(packet["series"][key]):
                del public["series"][key], public["sources"][key]
        if public["capex"] != packet["capex"] or any(
            packet[field].get(k) != v for field in ("series", "sources") for k, v in public[field].items()
        ):
            raise ValueError("public evidence does not match weekly freeze")
    for note in packet["notes"]:
        path = root / note["raw_path"]
        if (
            path.resolve() != root / "raw/research_weekly" / str(day) / note["sha256"]
            or sha256(path.read_bytes()).hexdigest() != note["sha256"]
        ):
            raise ValueError("reviewed evidence digest mismatch")
    context = packet.get("policy_liquidity")
    if context and context.get("report"):
        version = context["snapshot_id"].split(":", 1)[1]
        original = read_version(root, version)
        if weekly_context(original, version) != context or datetime.fromisoformat(
            context["as_of"]
        ) > datetime.fromisoformat(packet["research_cutoff"]):
            raise ValueError("weekly policy context mismatch")
        from apps.worker.pipelines.policy_liquidity import verify as verify_policy

        verify_policy(root, version)


def verify(db, root, day, edition):
    uid, rid = identity(day, edition)
    path, folder = _paths(root, day, uid)
    task, item = db.get(TaskRun, uid), db.get(ReportItem, rid)
    if not task or not item or task.status not in {TaskStatus.success, TaskStatus.partial_success}:
        raise ValueError("no completed weekly research for this edition")
    packet = _inputs(path, task, rid)
    _verify_supplements(root, packet)
    if (
        item.run_id != str(uid)
        or item.snapshot_id != task.snapshot_id
        or item.trade_date != day
        or item.lifecycle_status != "draft"
        or item.report_metadata["publish_allowed"] is not False
    ):
        raise ValueError("weekly registration mismatch")
    hashes = {}
    for artifact in item.artifacts:
        file = Path(artifact.file_path)
        if file.parent != folder or file.resolve() != file or artifact.sha256 != sha256(file.read_bytes()).hexdigest():
            raise ValueError("weekly artifact path or hash mismatch")
        hashes[file.name] = artifact.sha256
    if set(hashes) != {"analysis.md", "structured_report.json"}:
        raise ValueError("weekly research bundle incomplete")
    record = json.loads((folder / "structured_report.json").read_bytes())
    result = study(packet)
    if (
        record["run_id"] != str(uid)
        or record["snapshot_id"] != item.snapshot_id
        or record["report_id"] != rid
        or record["results"] != result
        or record["capex"] != packet["capex"]
        or record["generation"]["input_sha256"] != canonical_sha256(packet)
        or record["generation"]["editorial_sha256"] != canonical_sha256(record["editorial"])
        or record.get("policy_liquidity")
        != (packet.get("policy_liquidity") if record["generation"].get("policy_liquidity_id") else None)
        or record["generation"] != item.report_metadata
        or record["source_refs"] != item.source_refs
    ):
        raise ValueError("weekly report does not reproduce from its input")
    from apps.renderer.markdown.market_risk import render

    if render(packet, result, record["editorial"]) != (folder / "analysis.md").read_text():
        raise ValueError("weekly markdown reproduction mismatch")
    return _receipt(packet, result, "verified", artifacts=hashes, path=str(folder / "analysis.md"))


def run(db, root, day, *, edition=1, action, prepare_packet=None, editorial=None):
    """Register an explicit new edition, or use its existing freeze. Never overwrite a completed edition."""
    uid, rid = identity(day, edition)
    path, folder = _paths(root, day, uid)
    if action == "preview":
        packet = prepare_packet()
        return _receipt(packet, study(packet), "preview", target=str(folder))
    if action == "verify":
        return verify(db, root, day, edition)
    if action not in {"freeze", "generate"}:
        raise ValueError("invalid market risk action")
    task = db.get(TaskRun, uid)
    if db.get(ReportItem, rid):
        receipt = verify(db, root, day, edition)
        if editorial and canonical_sha256(editorial) != db.get(ReportItem, rid).report_metadata["editorial_sha256"]:
            raise ValueError("use a new edition for a changed editorial")
        return {**receipt, "status": "already_registered"}
    if not task:
        if action != "freeze":
            raise ValueError("freeze inputs before generating a weekly report")
        task = TaskRun(id=uid, name=rid, task_type=KIND, trade_date=str(day), started_at=datetime.now(UTC))
        db.add(task)
    elif task.status == TaskStatus.running:
        raise ValueError("weekly research is already running")
    if action == "freeze" and path.is_file():
        if task.snapshot_id is None and task.status == TaskStatus.failed:
            packet = json.loads(path.read_bytes())
            if packet["report_id"] != rid or packet["run_id"] != str(uid) or packet["trade_date"] != str(day):
                raise ValueError("frozen weekly input identity mismatch during recovery")
            task.snapshot_id = f"{KIND}:{canonical_sha256(packet)}"
            result = study(packet)
            receipt = _receipt(packet, result, "already_frozen", path=str(path))
            task.status, task.current_stage, task.error_summary = TaskStatus.pending, "already_frozen", None
            db.commit()
            return receipt
        packet = _inputs(path, task, rid)
        return _receipt(packet, study(packet), "already_frozen", path=str(path))
    task.status, task.current_stage = TaskStatus.running, action
    step = TaskStep(task_run_id=uid, name=action, stage=action, status=StepStatus.running, started_at=datetime.now(UTC))
    task.steps.append(step)
    db.commit()
    try:
        if action == "freeze":
            packet = prepare_packet()
            if packet["report_id"] != rid or packet["trade_date"] != str(day) or packet["run_id"] != str(uid):
                raise ValueError("mismatched weekly input")
            snapshot_id = f"{KIND}:{canonical_sha256(packet)}"
            result = study(packet)
            write_immutable_artifact_bundle([immutable_json_item(path, packet)], storage_root=root)
            task.snapshot_id = snapshot_id
            receipt = _receipt(packet, result, "frozen", path=str(path))
            task.status, step.status = TaskStatus.pending, StepStatus.success
        else:
            from apps.renderer.markdown.market_risk import render

            packet = _inputs(path, task, rid)
            _verify_supplements(root, packet)
            result = study(packet)
            if result["quality"]["status"] == "UNAVAILABLE":
                raise ValueError("missing weekly core input: " + ", ".join(result["quality"]["core_gaps"]))
            markdown = render(packet, result, editorial)
            _register(db, task, root, folder, packet, result, editorial, markdown)
            receipt = _receipt(packet, result, "generated", path=str(folder / "analysis.md"))
            task.status = TaskStatus.partial_success if result["quality"]["status"] == "PARTIAL" else TaskStatus.success
            step.status, task.ended_at = StepStatus.success, datetime.now(UTC)
        task.current_stage = receipt["status"]
        step.finished_at = datetime.now(UTC)
        step.output_json = json.dumps(receipt, ensure_ascii=False)
        task.error_summary = None
        db.commit()
        return receipt
    except Exception as exc:
        db.rollback()
        detail = " ".join(str(exc).split())[:200]
        summary = f"{action} failed: {type(exc).__name__}" + (f": {detail}" if detail else "")
        task.status, step.status = TaskStatus.failed, StepStatus.failed
        task.ended_at = step.finished_at = datetime.now(UTC)
        task.error_summary = step.error = summary
        db.commit()
        raise
