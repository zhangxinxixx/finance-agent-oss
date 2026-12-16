"""Read-only selection of immutable policy snapshots. Read paths never perform a refresh."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import json
import re

from apps.llm.audit import canonical_sha256
from apps.parsers.research.policy_liquidity import ET

KIND = "policy_liquidity"
_TIMESTAMP = "%Y%m%dT%H%M%S%fZ"
_VERSION = re.compile(r"\d{8}T\d{12}Z-[0-9a-f]{64}")


def version_for(record):
    ts = datetime.fromisoformat(record["as_of"]).astimezone(UTC)
    return f"{ts.strftime(_TIMESTAMP)}-{canonical_sha256(record)}"


def folder(root, version):
    if not _VERSION.fullmatch(version):
        raise ValueError("invalid policy version")
    day = datetime.strptime(version.split("-")[0], _TIMESTAMP).date()
    location = root / "features" / KIND / str(day) / version
    if location.resolve() != location:
        raise ValueError("invalid policy archive path")
    return location


def read_version(root, version):
    path = folder(root, version) / "snapshot.json"
    if path.resolve() != path:
        raise ValueError("invalid policy snapshot path")
    record = json.loads(path.read_bytes())
    if record["schema"] != f"{KIND}.v1" or version_for(record) != version:
        raise ValueError("policy snapshot identity or digest mismatch")
    return record


def latest(root, cutoff):
    if not cutoff.tzinfo:
        raise ValueError("policy cutoff needs an explicit timezone")
    stamp = cutoff.astimezone(UTC).strftime(_TIMESTAMP)
    for day in sorted((root / "features" / KIND).glob("????-??-??"), reverse=True):
        if day.name > str(cutoff.astimezone(UTC).date()):
            continue
        for path in sorted(day.iterdir(), reverse=True):
            version = path.name
            if _VERSION.fullmatch(version) and version.split("-")[0] <= stamp:
                return version, read_version(root, version)
    return None, None


def weekly_context(record, version):
    inputs = record["inputs"]
    return dict(
        snapshot_id=f"{KIND}:{version}",
        as_of=record["as_of"],
        report=record["report"],
        events=record["events"],
        refs=inputs["manifest"]["receipts"],
        news_lead=inputs["warehouse"]["news_lead"],
        macro_daily=inputs["warehouse"]["macro_daily"],
    )


def daily_context(context):
    report = context["report"]
    t = report["treasury"]
    plan = report["plan"]
    day = datetime.fromisoformat(context["as_of"]).astimezone(ET).date()
    actions = [r for r in plan["schedule"] if r["operation"] >= str(day)] if plan else []
    qra = t.get("qra")
    if qra and qra["stale"]:
        qra = None
    return dict(
        snapshot_id=context["snapshot_id"],
        as_of=context["as_of"],
        status=report["status"],
        usage="仅作辅助研究。金额为十亿美元，利率为百分数，利差为基点。计划、成交和余额分列，资金变化须交叉核验。"
        "陈旧或缺失项不作当前判断，禁止据此给出交易指令或调整发布资格。",
        rmp=plan["current"] if plan and not plan["stale"] else None,
        next_purchase=actions[:1],
        qra=qra,
        tga_path=t.get("path") if qra else None,
        target=t.get("next_target"),
        settlements=t["windows"][:2],
        observations={
            key: dict(date=row["date"], **row["current"])
            for key, row in report["views"].items()
            if not row["stale"] and key in {"sofr", "effr", "srp", "tga", "acm", "soma"}
        },
        rde=report["rde"]["estimates"][-1] if report["rde"] and not report["rde"]["stale"] else None,
        review=[e["key"] for e in context["events"] if e["review_required"]],
        missing=sorted({g["source"] for g in report["gaps"]}),
        source_urls={
            k: ref["url"]
            for k, ref in context["refs"].items()
            if k in {"rmp", "borrowing", "refund", "sofr", "srf_allot", "rde_csv", "acmfile"}
        },
    )


def as_of(root, cutoff, *, compact=False):
    root = Path(root).resolve()
    version, record = latest(root, cutoff)
    if not record:
        return None
    if cutoff - datetime.fromisoformat(record["as_of"]) > timedelta(days=1):
        return dict(snapshot_id=f"{KIND}:{version}", as_of=record["as_of"], status="stale")
    context = weekly_context(record, version)
    return daily_context(context) if compact else context
