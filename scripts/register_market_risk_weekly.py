"""Register one verified, unpublished local edition with the configured Finance-Agent instance."""

import argparse
from datetime import UTC, date, datetime
from hashlib import sha256
import json
from pathlib import Path
import sys

from sqlalchemy.orm import Session

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle
from apps.runtime.storage_paths import configured_storage_root
from apps.worker.pipelines import market_risk_weekly as weekly
from apps.worker.pipelines.policy_liquidity import verify as verify_policy
from apps.worker.policy_liquidity_evidence import folder, read_version
from database.models.report import ReportItem
from database.models.task import StepStatus, TaskRun, TaskStep
from scripts.run_market_risk_weekly import registry


def edition_files(source, packet, frozen, outputs):
    """Only files reachable from this edition. Warehouse references already live in the target."""
    paths = {frozen, outputs / "analysis.md", outputs / "structured_report.json"}
    refs = list((packet.get("public_capture") or {}).get("receipts", {}).values()) + packet["notes"]
    context = packet.get("policy_liquidity")
    if context and context.get("report"):
        version = context["snapshot_id"].split(":", 1)[1]
        while version:
            record = read_version(source, version)
            verify_policy(source, version)
            location = folder(source, version)
            paths.update((location / "analysis.md", location / "snapshot.json"))
            refs.extend(record["inputs"]["manifest"]["receipts"].values())
            version = record["previous"]
    for ref in refs:
        path = source / ref["raw_path"]
        if not path.is_relative_to(source / "raw") or sha256(path.read_bytes()).hexdigest() != ref["sha256"]:
            raise ValueError("unverified input file")
        paths.add(path)
    for path in sorted(paths):
        if path.resolve() != path or not path.is_relative_to(source):
            raise ValueError("unsafe source path")
        yield path.relative_to(source)


def register(db, root, source, day, edition, *, apply=False):
    if (
        root.is_relative_to(source)
        or source.is_relative_to(root)
        or root.resolve() != root
        or source.resolve() != source
    ):
        raise ValueError("use separate resolved storage roots")
    uid, rid = weekly.identity(day, edition)
    frozen, outputs = weekly._paths(source, day, uid)
    engine = registry(source, readonly=True)
    try:
        with Session(engine) as original:
            expected = weekly.verify(original, source, day, edition)
            status = original.get(TaskRun, uid).status
    finally:
        engine.dispose()
    packet = json.loads(frozen.read_bytes())
    study = json.loads((outputs / "structured_report.json").read_bytes())
    if (
        packet["edition"] != edition
        or packet["report_type"] != weekly.KIND
        or study["generation"]["execution_ready"] is not False
    ):
        raise ValueError("wrong edition or authority")
    target_input, target_outputs = weekly._paths(root, day, uid)
    targets = []
    preserved = 0
    for relative in edition_files(source, packet, frozen, outputs):
        dest = root / relative
        if dest.resolve() != dest:
            raise ValueError("unsafe target path")
        data = (source / relative).read_bytes()
        if dest.exists():
            if dest.read_bytes() != data:
                raise FileExistsError(f"different content at {relative}")
            preserved += 1
        else:
            targets.append(ImmutableArtifactItem(dest, data, "binary"))
    receipt = dict(
        report_id=rid,
        input_sha256=expected["input_sha256"],
        artifacts=expected["artifacts"],
        files_present=preserved,
        files_to_copy=len(targets),
        target=str(target_input),
        publish_allowed=False,
        execution_ready=False,
    )
    if db.get(ReportItem, rid):
        current = weekly.verify(db, root, day, edition)
        if (
            targets
            or current["artifacts"] != expected["artifacts"]
            or current["input_sha256"] != expected["input_sha256"]
        ):
            raise ValueError("different or incomplete registered edition")
        return dict(receipt, status="already_registered")
    if db.get(TaskRun, uid):
        raise ValueError("the target run already exists without a completed report")
    if not apply:
        return dict(receipt, status="preview")

    now = datetime.now(UTC)
    task = TaskRun(
        id=uid,
        name=rid,
        task_type=weekly.KIND,
        trade_date=str(day),
        snapshot_id=study["snapshot_id"],
        status=status,
        current_stage="registered",
        started_at=now,
    )
    db.add(task)
    db.flush()
    # Write the public evidence first. A partially copied tree cannot expose a report in the database.
    bundles = {}
    for item in targets:
        bundles.setdefault(item.path.parent, []).append(item)
    for directory, files in sorted(bundles.items(), key=lambda pair: pair[0].is_relative_to(root / "features")):
        write_immutable_artifact_bundle(files, storage_root=root)
    weekly._register(
        db,
        task,
        root,
        target_outputs,
        packet,
        study["results"],
        study["editorial"],
        (outputs / "analysis.md").read_text(),
    )
    db.flush()
    db.expire_all()
    observed = weekly.verify(db, root, day, edition)
    if observed["artifacts"] != expected["artifacts"] or observed["input_sha256"] != expected["input_sha256"]:
        raise ValueError("target report does not reproduce the original")
    task.ended_at = datetime.now(UTC)
    task.steps.append(
        TaskStep(
            name="register",
            stage="register",
            status=StepStatus.success,
            started_at=now,
            finished_at=task.ended_at,
            output_json=json.dumps(receipt, ensure_ascii=False),
        )
    )
    db.commit()
    return dict(receipt, status="registered", copied=len(targets))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-storage", type=Path, required=True)
    parser.add_argument("--week-end", type=date.fromisoformat, required=True)
    parser.add_argument("--edition", type=int, required=True)
    parser.add_argument("--apply", action="store_true", help="write only this edition, default is preview")
    args = parser.parse_args()
    root = configured_storage_root()
    if not root or not root.is_dir():
        parser.error("configure the destination FINANCE_AGENT_STORAGE_ROOT")
    from database.models.engine import SessionLocal

    with SessionLocal() as db:
        print(
            json.dumps(
                register(
                    db, root, args.source_storage.resolve(strict=True), args.week_end, args.edition, apply=args.apply
                ),
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
