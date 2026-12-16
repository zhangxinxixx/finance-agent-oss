"""Opt-in v1.1 S2 technical research core; no legacy strategy registration."""

from .core import evaluate
from .models import (
    Bar,
    Clock,
    EvaluationInput,
    Result,
    RuleConfig,
    Series,
    Slot,
    Source,
    Spread,
    State,
    ZoneRequest,
    bar_hash,
    fingerprint,
    spread_hash,
)

__all__ = [
    "evaluate",
    "Bar",
    "Clock",
    "EvaluationInput",
    "Result",
    "RuleConfig",
    "Series",
    "Slot",
    "Source",
    "Spread",
    "State",
    "ZoneRequest",
    "bar_hash",
    "spread_hash",
    "fingerprint",
]
