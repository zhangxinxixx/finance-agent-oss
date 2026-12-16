"""Verify the stored artifacts of a CME gold options main report."""

import hashlib
from pathlib import Path


def options_report_title(day, stored_title=None):
    if not day:
        return stored_title or "黄金期权结构报告"
    if stored_title and stored_title not in {
        f"{day} CME 黄金期权深度研究（初版）",
        f"{day} CME 黄金期权深度研究（终版）",
        f"{day} CME 黄金期权主分析",
    }:
        return stored_title
    return f"黄金期权结构报告（{day}）"


def verified_local_bundle(metadata, artifacts, root):
    if (metadata or {}).get("cme_main_qualification") != "cme_main_analysis.v1":
        return False
    return _verified_files(artifacts, root)


def verified_settlement_report(metadata, artifacts, root):
    return ((metadata or {}).get("cme_research_qualification") in {"cme_paired_research.v1", "cme_paired_research.v2"}
            and _verified_files(artifacts, root))


def _verified_files(artifacts, root):
    paths = [Path(a.file_path).resolve() for a in artifacts]
    if not all(p.is_relative_to(root.resolve()) for p in paths):
        return False
    if sorted(p.suffix for p in paths) != [".csv", ".json", ".json", ".md", ".pdf", ".pdf", ".xlsx", ".zip"]:
        return False
    try:
        return all(hashlib.sha256(p.read_bytes()).hexdigest() == a.sha256 for p, a in zip(paths, artifacts))
    except OSError:
        return False
