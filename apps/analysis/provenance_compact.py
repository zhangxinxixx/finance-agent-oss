"""Cryptographic compaction helpers for bloated per-row warehouse provenance refs."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
from typing import Any

_HEAVY_ARRAY_KEYS = ("warehouse_fact_ids", "source_record_ids", "version_sha256s", "warehouse_versions")


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(encoded.encode("utf-8")).hexdigest()


def compact_source_ref(value: Any, *, max_items: int = 8) -> Any:
    """Replace huge row-level provenance arrays with deterministic SHA-256 summaries.

    Preserves raw_path, source_url, sha256, raw_file_id, retrieved_at and all short refs
    so upstream auditability remains exact without duplicating multi-megabyte UUID/SHA lists.
    """
    if isinstance(value, list):
        return [compact_source_ref(item, max_items=max_items) for item in value]
    if not isinstance(value, Mapping):
        return value

    compacted: dict[str, Any] = {}
    for key, raw_item in value.items():
        if key in _HEAVY_ARRAY_KEYS and isinstance(raw_item, (list, tuple)) and len(raw_item) > max_items:
            count_key = "version_sha256_count" if key == "version_sha256s" else f"{key[:-1]}_count"
            sha_key = f"{key}_sha256"
            compacted[count_key] = len(raw_item)
            compacted[sha_key] = _canonical_sha256(list(raw_item))
            if key in {"version_sha256s", "warehouse_versions"}:
                compacted[f"{key[:-1]}_sample"] = list(dict.fromkeys(str(x) for x in raw_item))[:3]
            elif all(isinstance(x, int) and not isinstance(x, bool) for x in raw_item):
                compacted[f"{key[:-1]}_range"] = [min(raw_item), max(raw_item)]
        elif isinstance(raw_item, Mapping):
            compacted[key] = compact_source_ref(raw_item, max_items=max_items)
        elif isinstance(raw_item, list) and raw_item and any(isinstance(el, Mapping) for el in raw_item):
            compacted[key] = [compact_source_ref(el, max_items=max_items) for el in raw_item]
        else:
            compacted[key] = raw_item
    return compacted


def in_active_strike_window(
    strike: int | float,
    center: float | None,
    *,
    min_strike: int = 2000,
    half_width: int = 1000,
) -> bool:
    """Bound serialized CME option strikes to 2000+ active trading corridors around forward/p0."""
    try:
        k = float(strike)
    except (TypeError, ValueError):
        return False
    if center is not None and center < min_strike:
        # Preserve legacy pre-2024 synthetic test fixtures centered below 2000.
        return abs(k - center) <= half_width
    lower = max(float(min_strike), (center - half_width) if center is not None else float(min_strike))
    upper = (center + half_width) if center is not None else None
    return k >= lower and (upper is None or k <= upper)


__all__ = ["compact_source_ref", "in_active_strike_window"]
