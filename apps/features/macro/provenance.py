"""Capture explicit input identities at the point a feature consumes them.

Bindings are a producer side channel, not a financial feature or public DTO.
Legacy points without warehouse identity remain usable without invented refs.
"""

from collections.abc import Mapping
import re
from typing import Any, Literal, TypedDict


class MacroInputBinding(TypedDict):
    output_kind: Literal["indicator", "inflation", "growth"]
    output_key: str
    role: Literal["current", "previous", "weekly", "monthly", "component"]
    ordinal: int
    macro_fact_id: int
    version_sha256: str
    value_field: Literal["value", "previous_value"]


def append_input_binding(
    bindings: list[MacroInputBinding] | None,
    point: Mapping[str, Any],
    *,
    output_kind: Literal["indicator", "inflation", "growth"],
    output_key: str,
    role: Literal["current", "previous", "weekly", "monthly", "component"],
    ordinal: int = 0,
    value_field: Literal["value", "previous_value"] = "value",
) -> None:
    if bindings is None:
        return
    fact_id = point.get("warehouse_fact_id")
    version = point.get("version_sha256")
    if fact_id is None and version is None:
        return
    if isinstance(fact_id, bool) or not isinstance(fact_id, int) or fact_id <= 0:
        raise ValueError("macro input requires an exact positive warehouse_fact_id")
    if not isinstance(version, str) or re.fullmatch(r"[0-9a-f]{64}", version) is None:
        raise ValueError("macro input requires an exact version_sha256")
    bindings.append({
        "output_kind": output_kind,
        "output_key": output_key,
        "role": role,
        "ordinal": ordinal,
        "macro_fact_id": fact_id,
        "version_sha256": version,
        "value_field": value_field,
    })
