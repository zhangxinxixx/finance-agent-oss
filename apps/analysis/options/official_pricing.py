"""Official OG forward and expiry inputs from an already reconciled settlement artifact.

The formal Black-76 pass still uses a zero discount rate and still withdraws a
Gamma Flip when any open-interest leg lacks a solvable settlement IV. This module
only replaces a parity guess and a delivery-month expiry estimate when the paired
PG62/PG64 artifact matches the selected bulletin and its printed open-interest
controls.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo


CHICAGO = ZoneInfo("America/Chicago")
FORWARD_SOURCE = "pg62_futures_settlement"
EXPIRY_SOURCE = "pg64_expiration_calendar"


def load_official_og_pricing(
    storage_root: Path,
    *,
    trade_date: str,
    source_sha256: str,
    phase: str,
    selected_expiries: list[str] | tuple[str, ...],
    as_of: datetime,
) -> dict[str, dict[str, Any]] | None:
    """Read one frozen settlement artifact, or return None when it is not yet usable."""

    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("official pricing as_of must be timezone-aware")
    try:
        bulletin_phase = _bulletin_phase(phase)
    except ValueError:
        return None
    from apps.analysis.options.settlement_publication import read_settlement_metrics

    metrics = read_settlement_metrics(
        storage_root,
        {
            "trade_date": trade_date,
            "source_sha256": source_sha256,
            "phase": bulletin_phase,
        },
        as_of.astimezone(UTC),
    )
    if metrics is None:
        return None
    return pricing_from_settlement_metrics(
        metrics,
        selected_expiries=selected_expiries,
        trade_date=trade_date,
    )


def pricing_from_settlement_metrics(
    metrics: Mapping[str, Any],
    *,
    selected_expiries: list[str] | tuple[str, ...],
    trade_date: str,
) -> dict[str, dict[str, Any]] | None:
    """Project per-expiry settlement inputs. Incomplete or conflicting controls are unused."""

    selected = tuple(dict.fromkeys(selected_expiries))
    if not selected:
        return None
    session = date.fromisoformat(trade_date)
    months = {str(month.get("expiry")): month for month in metrics.get("months") or [] if isinstance(month, dict)}
    if any(expiry not in months for expiry in selected):
        return None
    controls: dict[tuple[str, str], Mapping[str, Any]] = {}
    for control in metrics.get("controls") or []:
        if not isinstance(control, Mapping) or control.get("field") != "open_interest":
            continue
        key = (str(control.get("expiry")), str(control.get("side")))
        if key[0] not in selected or key[1] not in {"CALL", "PUT"}:
            continue
        if key in controls or control.get("diff") != 0:
            return None
        controls[key] = control
    if set(controls) != {(expiry, side) for expiry in selected for side in ("CALL", "PUT")}:
        return None
    priced_at = ((metrics.get("sources") or {}).get("PG62") or {}).get("acquired_at")
    if not isinstance(priced_at, str) or _aware(priced_at) is None:
        return None
    pricing: dict[str, dict[str, Any]] = {}
    for expiry in selected:
        month = months[expiry]
        try:
            forward = float(month["settlement"])
        except (KeyError, TypeError, ValueError):
            return None
        if not forward > 0:
            return None
        expiry_at = _aware(month.get("last_trade_at"))
        if expiry_at is None:
            return None
        expiry_day = expiry_at.astimezone(CHICAGO).date()
        underlying = month.get("underlying")
        if expiry_day <= session or not isinstance(underlying, str) or not underlying.strip():
            return None
        pricing[expiry] = {
            "f_value": forward,
            "f_source": FORWARD_SOURCE,
            "expiry_date": expiry_day.isoformat(),
            "expiry_source": EXPIRY_SOURCE,
            "underlying": underlying,
            "priced_at": priced_at,
        }
    return pricing


def _bulletin_phase(value: str) -> str:
    token = str(value or "").strip().upper()
    if token in {"PRELIM", "PRELIMINARY"}:
        return "PRELIMINARY"
    if token == "FINAL":
        return "FINAL"
    raise ValueError("official pricing requires a PRELIM or FINAL bulletin")


def _aware(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed
