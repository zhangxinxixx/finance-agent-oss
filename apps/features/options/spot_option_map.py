"""Map published GC option observations with a synchronized GC/spot quote pair."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Context, Decimal, InvalidOperation, localcontext
from typing import Any


def _number(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(UTC)
    return None


def _expiry_scopes(decision):
    scopes = {
        row.get("expiry")
        for group in ("oi_by_expiry", "large_oi_levels", "nearby_large_oi_levels")
        for row in decision.get(group) or []
    }
    scopes.update(row.get("expiry_scope") for row in decision.get("key_levels") or [])
    return scopes - {None, "aggregate"}


def _metadata(decision, scopes):
    meta = decision.get("meta") or {}
    prices = decision.get("price_context") or {}
    edition = decision.get("edition") or meta.get("edition") or (decision.get("data_quality") or {}).get("cme_status")
    if isinstance(edition, list):
        edition = edition[0] if len(edition) == 1 else None
    expiry = decision.get("option_expiry") or meta.get("option_expiry") or prices.get("option_expiry")
    if expiry is None and len(scopes) == 1:
        expiry = next(iter(scopes))
    return {
        "bulletin_trade_date": decision.get("bulletin_trade_date")
        or meta.get("bulletin_trade_date")
        or meta.get("current_trade_date"),
        "edition": {"PRELIM": "PRELIMINARY", "PRELIMINARY": "PRELIMINARY", "FINAL": "FINAL"}.get(edition, "NONE"),
        "oi_as_of_date": decision.get("oi_as_of_date") or meta.get("oi_as_of_date"),
        "option_expiry": expiry,
        "underlying_gc_contract": decision.get("underlying_gc_contract")
        or meta.get("underlying_gc_contract")
        or prices.get("underlying_gc_contract"),
    }


def _sync_basis(decision, meta, candles, cutoff, max_skew, scopes):
    prices = decision.get("price_context") or {}
    gc = _number(prices.get("report_p0"))
    at = _timestamp(prices.get("report_p0_timestamp"))
    source = prices.get("report_p0_source")
    if gc is None and meta["option_expiry"]:
        anchor = (prices.get("model_f") or {}).get(meta["option_expiry"])
        # A model forward can only substitute when explicitly sourced to GC settlement.
        if isinstance(anchor, Mapping) and anchor.get("f_source") in {"gc_settlement", "CME settlement"}:
            gc = _number(anchor.get("f_value"))
            at = _timestamp(anchor.get("quote_at"))
            source = anchor["f_source"]
    matched_at = spot = reason = None
    if not decision or decision.get("status") == "unavailable" or meta["edition"] == "NONE":
        reason = "options_decision_unavailable"
    elif gc is None or gc <= 0:
        reason = "missing_gc_price"
    elif source in {"near_expiry_parity_fallback", "parity_inferred", "forward_fallback"}:
        reason = "gc_price_is_model_estimate"
    elif at is None:
        reason = "missing_gc_quote_at"
    elif at > cutoff:
        reason = "future_gc_quote"
    elif len(scopes) > 1 and not meta["option_expiry"]:
        reason = "ambiguous_gc_expiry"
    elif scopes and meta["option_expiry"] not in scopes:
        reason = "gc_expiry_mismatch"
    else:
        candidates = []
        for bar in candles:
            end = _timestamp(bar.get("close_at"))
            price = _number(bar.get("close"))
            available = _timestamp(bar["available_at"]) if bar.get("available_at") is not None else end
            if end is None or end > cutoff or available is None or available > cutoff or price is None or price <= 0:
                continue
            skew = abs(end - at)
            if skew <= max_skew:
                candidates.append((skew, end, available, price))
        if candidates:
            # Prefer the earlier close for equidistant bars.
            _, matched_at = min((skew, end) for skew, end, _, _ in candidates)
            versions = [(available, price) for _, end, available, price in candidates if end == matched_at]
            latest = max(available for available, _ in versions)
            closes = {price for available, price in versions if available == latest}
            if len(closes) == 1:
                spot = closes.pop()
            else:
                reason = "conflicting_spot_bar"
                matched_at = None
        else:
            reason = "no_synchronized_spot_bar"
    return {
        "status": "unmapped" if reason else "mapped",
        "reason_code": reason,
        "basis_usd": gc - spot if spot is not None else None,
        "gc_price": gc,
        "gc_quote_at": at,
        "gc_price_source": source,
        "spot_price": spot,
        "spot_quote_at": matched_at,
    }


# Model pin/flip/hub levels are excluded from observed and calculated walls.
_WALL_ROLES = {
    "call_wall",
    "put_wall",
    "primary_resistance",
    "secondary_resistance",
    "primary_support",
    "secondary_support",
    "tail_protection",
}


def _walls(decision):
    return [
        (row.get("expiry_scope"), row["role"], strike)
        for row in decision.get("key_levels") or []
        if row.get("role") in _WALL_ROLES and (strike := _number(row.get("strike"))) is not None
    ]


def _strike_evidence(decision, walls):
    rows = {}
    concentrations = {}
    for group in ("large_oi_levels", "nearby_large_oi_levels"):
        for row in decision.get(group) or []:
            strike = _number(row.get("strike"))
            if strike is None:
                continue
            key = (row.get("expiry"), strike)
            rows[key] = {
                "call_oi": _number(row.get("call_oi")),
                "put_oi": _number(row.get("put_oi")),
                "delta_oi": _number(row.get("total_oi_change")),
                "volume": _number(row.get("volume")),
            }
            concentrations[key] = rows[key]
    # Both selections are truncated, and legacy zeros can mean missing.
    pnt_summary = decision.get("pnt_summary") or {}
    pnt_rows = pnt_summary.get("top_activity") or pnt_summary.get("legacy_activity") or []
    for row in pnt_rows:
        strike, pnt = _number(row.get("strike")), _number(row.get("pnt"))
        side = row.get("option_type")
        if strike is not None and pnt is not None and pnt > 0 and side in {"CALL", "PUT"}:
            entry = rows.setdefault((row.get("expiry"), strike), {})
            entry.setdefault("pnt", {})[side] = pnt
            entry.setdefault(f"{side.lower()}_oi", _number(row.get("open_interest")))
    for expiry, _, strike in walls:
        rows.setdefault((expiry, strike), {})
    observed = [
        {
            "strike": strike,
            "expiry": expiry,
            "epistemic_layer": "OBSERVED",
            "coordinate_space": "GC_futures",
            **{field: row.get(field) for field in ("call_oi", "put_oi", "delta_oi", "volume", "pnt")},
        }
        for (expiry, strike), row in rows.items()
    ]
    return observed, concentrations


def _zone_type(role, counts):
    if role in {"call_wall", "put_wall", "oi_concentration"}:
        return role
    calls, puts = counts.get("call_oi"), counts.get("put_oi")
    if calls is not None and puts is not None:
        if role.endswith("resistance") and calls > puts:
            return "call_wall"
        if (role.endswith("support") or role == "tail_protection") and puts > calls:
            return "put_wall"
    return "structure_level"


def _visible_at(decision, cutoff):
    meta = decision.get("meta") or {}
    for stamp in (decision.get("published_at"), meta.get("generated_at")):
        if stamp is not None:
            at = _timestamp(stamp)
            if at is None or at > cutoff:
                return False
    return True


def _wall_groups(walls):
    groups = {}
    for expiry, role, strike in walls:
        groups.setdefault((expiry, role), set()).add(strike)
    return groups


def _revision(decision, previous, meta, walls, observed):
    if (
        not previous
        or decision.get("status") == "unavailable"
        or meta["edition"] != "FINAL"
        or not meta["bulletin_trade_date"]
    ):
        return None
    old_meta = _metadata(previous, _expiry_scopes(previous))
    if (
        old_meta["edition"] != "PRELIMINARY"
        or old_meta["bulletin_trade_date"] != meta["bulletin_trade_date"]
        or previous.get("status") == "unavailable"
    ):
        return None
    old, new = _wall_groups(_walls(previous)), _wall_groups(walls)
    shifts = []
    for key in sorted(old.keys() | new.keys(), key=lambda key: (key[0] or "", key[1])):
        before, after = sorted(old.get(key, ())), sorted(new.get(key, ()))
        if before != after:
            shifts.append({"expiry": key[0], "role": key[1], "previous": before, "current": after})
    changes = {}
    for side in ("call", "put", "total"):
        before = _number(((previous.get("oi_summary") or {}).get(side) or {}).get("delta"))
        after = _number(((decision.get("oi_summary") or {}).get(side) or {}).get("delta"))
        if before != after:
            changes[side] = {
                "previous": before,
                "current": after,
                "change": after - before if before is not None and after is not None else None,
            }
    old_rows, _ = _strike_evidence(previous, _walls(previous))
    old_deltas = {(row["expiry"], row["strike"]): row["delta_oi"] for row in old_rows}
    new_deltas = {(row["expiry"], row["strike"]): row["delta_oi"] for row in observed}
    strike_changes = []
    for key in sorted(old_deltas.keys() | new_deltas.keys(), key=lambda item: (item[0] or "", item[1])):
        in_old = key in old_deltas
        in_new = key in new_deltas
        if not in_old or not in_new or old_deltas[key] != new_deltas[key]:
            strike_changes.append(
                {
                    "expiry": key[0],
                    "strike": key[1],
                    "previous": old_deltas[key] if in_old else None,
                    "current": new_deltas[key] if in_new else None,
                }
            )
    return {
        "from_edition": "PRELIMINARY",
        "to_edition": "FINAL",
        "wall_strike_shifts": shifts,
        "oi_delta_changes": changes,
        "strike_oi_delta_changes": strike_changes,
        "material_change": bool(shifts or changes or strike_changes),
    }


def build_spot_option_price_map(
    options_decision: Mapping[str, Any] | None,
    spot_candles_5m: Sequence[Mapping[str, Any]],
    as_of: datetime,
    previous_options_decision: Mapping[str, Any] | None = None,
    max_sync_skew_seconds: int = 300,
    zone_half_width_usd: Decimal = Decimal("2.00"),
) -> dict[str, Any]:
    """Build a Decimal-valued map from a decision visible at as_of and closed spot bars.

    Keep unknown contract and OI dates null. A scoped bulletin anchor applies only
    to its expiry. The caller supplies the edition available at the research cutoff.
    """
    cutoff = _timestamp(as_of)
    if cutoff is None:
        raise ValueError("timezone-aware as_of required")
    if max_sync_skew_seconds < 0 or zone_half_width_usd < 0:
        raise ValueError("sync skew and zone half width must be nonnegative")
    decision = options_decision or {}
    visible = _visible_at(decision, cutoff)
    if not visible:
        decision = {}
    if previous_options_decision and not _visible_at(previous_options_decision, cutoff):
        previous_options_decision = None
    scopes = _expiry_scopes(decision)
    meta = _metadata(decision, scopes)
    walls = _walls(decision)
    observed, concentrations = _strike_evidence(decision, walls)
    with localcontext(Context(prec=50)):
        sync = _sync_basis(decision, meta, spot_candles_5m, cutoff, timedelta(seconds=max_sync_skew_seconds), scopes)
        if not visible:
            sync["reason_code"] = "decision_not_visible_at_cutoff"
        basis = sync["basis_usd"]
        zones = []
        if basis is not None:
            oi_levels = [(expiry, "oi_concentration", strike) for expiry, strike in concentrations]
            for expiry, role, strike in [*oi_levels, *walls]:
                if len(scopes) > 1 and expiry in {None, "aggregate"}:
                    continue
                if meta["option_expiry"] and expiry not in {None, "aggregate", meta["option_expiry"]}:
                    continue
                count_expiry = meta["option_expiry"] if expiry in {None, "aggregate"} else expiry
                mapped = strike - basis
                zones.append(
                    {
                        "expiry": expiry,
                        "role": role,
                        "zone_type": _zone_type(role, concentrations.get((count_expiry, strike), {})),
                        "strike": strike,
                        "mapped_spot_price": mapped,
                        "mapped_spot_band": [mapped - zone_half_width_usd, mapped + zone_half_width_usd],
                        "epistemic_layer": "CALCULATED",
                        "coordinate_space": "XAUUSD_spot",
                    }
                )
        gamma = decision.get("gamma_summary") or {}
        flip = _number(gamma.get("gamma_zero"))
        pins = [
            {"strike": strike, "expiry": row.get("expiry_scope"), "coordinate_space": "GC_futures"}
            for row in decision.get("key_levels") or []
            if row.get("role") == "magnet_pin" and (strike := _number(row.get("strike"))) is not None
        ]
        return {
            **meta,
            "gc_quote_at": sync["gc_quote_at"],
            "spot_quote_at": sync["spot_quote_at"],
            "coordinate_space": "GC_futures" if basis is None else "XAUUSD_spot",
            "sync_basis": sync,
            "observed_strikes": observed,
            "calculated_spot_zones": zones,
            "estimated_gamma": {
                "epistemic_layer": "ESTIMATED",
                "gamma_flip_gc_proxy": flip,
                "gamma_flip_spot_proxy": flip - basis
                if flip is not None and basis is not None and len(scopes) <= 1
                else None,
                "pin_zone": pins,
                "method": gamma.get("method"),
                "dealer_position_unknown": True,
                "assumption_note": "Black-76 gamma uses public OI signed by option type. Dealer positions are unknown.",
            },
            "edition_revision_diff": _revision(decision, previous_options_decision, meta, walls, observed),
        }
