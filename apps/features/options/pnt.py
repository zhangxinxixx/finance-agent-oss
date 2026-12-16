"""CME Daily Bulletin volume counts. PNT already includes Block trades."""

from collections.abc import Iterable
from typing import TypeVar

PNT_ACTIVITY_METHOD = "cme_pnt_includes_block.v1"
LEGACY_PNT_ACTIVITY_METHOD = "legacy_pnt_projection"

_Count = TypeVar("_Count", int, float)


def observed_volume(values: Iterable[_Count | None]) -> _Count | None:
    observed = [value for value in values if value is not None]
    return sum(observed) if observed else None


def complete_volume(values: Iterable[_Count | None]) -> _Count | None:
    counts = list(values)
    return observed_volume(counts) if None not in counts else None
