"""Knowledge Base read-only index API."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from stat import S_ISREG
from typing import Any


DEFAULT_KNOWLEDGE_ITEMS_PATH = Path("storage/outputs/knowledge/items.json")


def build_knowledge_items() -> dict[str, Any]:
    """返回知识库只读列表。"""
    payload, file_time = _load_knowledge_payload()
    data = payload or {}
    items = _valid_items(data.get("items"))
    stats = _build_stats(items, data.get("stats"))
    status = data.get("status") or ("available" if payload is not None else "unavailable")
    readable = isinstance(data.get("items"), list) and status not in {"error", "unavailable"}
    updated_at = data.get("updated_at") or file_time
    verified = sum(_has_verification_date(item) for item in items)
    sampled = sum(
        isinstance(samples := item.get("backtestSamples"), list)
        and any(isinstance(sample, (str, dict)) and bool(sample) for sample in samples)
        for item in items
    )
    queue = stats["review_queue_count"]
    archive_state = "unavailable"
    sample_state = "unavailable"
    if readable and file_time is not None and items:
        current = len(items) == stats["total"] and not any(item.get("reviewQueued") for item in items)
        archive_state = "available" if current and not queue and status == "available" else "partial"
        sample_state = "available" if status == "available" and verified == sampled == len(items) else "partial"

    return {
        "status": status,
        "source": data.get("source") or ("storage_read_model" if payload is not None else "unavailable"),
        "updated_at": updated_at,
        "items": items,
        "stats": stats,
        "source_refs": data.get("source_refs") if isinstance(data.get("source_refs"), list) else [],
        "sync_health": [
            {
                "key": "archive",
                "name": "知识库归档",
                "status": archive_state,
                "file_present": file_time is not None,
                "updated_at": updated_at,
                "item_count": len(items),
                "review_queue_count": queue,
            },
            {
                "key": "samples",
                "name": "验证与回测样本",
                "status": sample_state,
                "item_count": len(items),
                "verified_item_count": verified,
                "backtested_item_count": sampled,
            },
        ],
    }


def build_knowledge_item(item_id: str) -> dict[str, Any] | None:
    """返回单条知识详情。"""
    payload, _ = _load_knowledge_payload()
    if payload is None:
        return None

    for item in _valid_items(payload.get("items")):
        if item.get("id") == item_id:
            return item
    return None


def _knowledge_items_path() -> Path:
    configured = os.environ.get("FINANCE_AGENT_KNOWLEDGE_ITEMS_PATH")
    return Path(configured) if configured else DEFAULT_KNOWLEDGE_ITEMS_PATH


def _load_knowledge_payload() -> tuple[dict[str, Any] | None, str | None]:
    path = _knowledge_items_path()
    file_time = None
    try:
        metadata = path.stat()
        if not S_ISREG(metadata.st_mode):
            return None, None
        file_time = datetime.fromtimestamp(metadata.st_mtime, UTC).isoformat()
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, file_time
    if isinstance(raw, list):
        return {"items": raw}, file_time
    if isinstance(raw, dict):
        return raw, file_time
    return None, file_time


def _has_verification_date(item: dict[str, Any]) -> bool:
    value = item.get("verifiedAt")
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _valid_items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict) and isinstance(item.get("id"), str) and item.get("id")]


def _build_stats(items: list[dict[str, Any]], raw_stats: Any) -> dict[str, int]:
    stats = {
        "total": len(items),
        "agent_ready": sum(1 for item in items if bool(item.get("agentReady"))),
        "playbook_count": sum(1 for item in items if item.get("type") == "playbook"),
        "playbook_candidate_count": sum(1 for item in items if item.get("type") != "playbook" and _as_int(item.get("confidence")) >= 80),
        "playbook_published_count": sum(1 for item in items if item.get("type") == "playbook" and bool(item.get("agentReady"))),
        "pinned_count": sum(1 for item in items if bool(item.get("pinned"))),
        "review_queue_count": sum(1 for item in items if bool(item.get("reviewQueued"))),
        "total_citations": sum(_as_int(item.get("citations")) for item in items),
    }
    if not isinstance(raw_stats, dict):
        return stats
    for key, value in raw_stats.items():
        if key in stats and isinstance(value, int):
            stats[key] = value
    return stats


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
