"""Compare values from two source-bound, already modelled CME structures."""

from datetime import date
from math import fsum, isfinite

from apps.analysis.options.snapshot import OptionsAnalysisResult, read_snapshot_gex_aggregate
from apps.features.options.black76 import black76_delta, sort_expiry_codes
from apps.features.options.bulletin_dates import eligible_cme_bulletin_dates
from apps.features.options.semantics import GEX_SEMANTICS_VERSION


EXPIRY_COMPARISON_POLICY = "expiry_comparison.v2"
GEX_FIELDS = ("net_gex_current", "net_gex_previous", "net_gex_change")
IV_TARGETS = {
    "atm_iv": (0.50, None, "atm_iv_change_pp"),
    "put_25d_iv": (0.25, "PUT", "put_25d_change_pp"),
    "call_25d_iv": (0.25, "CALL", "call_25d_change_pp"),
    "put_10d_iv": (0.10, "PUT", "put_10d_change_pp"),
    "call_10d_iv": (0.10, "CALL", "call_10d_change_pp"),
}
SKEW_FIELDS = {
    "skew_25d": ("put_25d_iv", "call_25d_iv", "skew_25d_change_pp"),
    "tail_skew_10d": ("put_10d_iv", "call_10d_iv", "skew_10d_change_pp"),
}
IV_FIELDS = tuple(item[2] for item in (*IV_TARGETS.values(), *SKEW_FIELDS.values()))


def source_phase(snapshot):
    phase = snapshot.get("data_source", {}).get("status")
    return {"PRELIM": "PRELIMINARY", "PRELIMINARY": "PRELIMINARY", "FINAL": "FINAL"}.get(phase)


def is_adjacent_pair(current, previous, previous_trade_date):
    """Prove the snapshot date against the CME session calendar and frozen inputs."""
    product = current.get("data_source", {}).get("product")
    return (bool(product) and product == previous.get("data_source", {}).get("product")
            and previous_trade_date is not None and previous.get("trade_date") == previous_trade_date
            and previous_cme_trade_date(current.get("trade_date")) == previous_trade_date)


def previous_cme_trade_date(value):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    eligible = eligible_cme_bulletin_dates(day)
    return eligible[1].isoformat() if len(eligible) == 2 else None


def _number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def _delta(current, previous, *, scale, digits):
    now, before = _number(current), _number(previous)
    return round((now - before) * scale, digits) if now is not None and before is not None else None


def _model_method(snapshot, expiry):
    audit = snapshot["audit"]["black76_audit"].get(expiry, {})
    if audit.get("F_source") in (None, "unavailable"):
        return None
    fields = ("expiry_date", "expiry_source", "F_source", "discount_rate", "iv_source", "iv_selection")
    values = tuple(audit.get(field) for field in fields)
    return values if None not in values else None


def _gex_method(snapshot):
    semantics = snapshot.get("gex_semantics") or {}
    audit = snapshot["audit"]["gex_audit"]
    if (semantics.get("shape_proxy_included_in_usd_gex") is not False
            or semantics.get("version") != GEX_SEMANTICS_VERSION
            or (semantics.get("call_contribution_sign"), semantics.get("put_contribution_sign")) != ("+", "-")):
        return None
    values = (semantics.get("version"), semantics.get("scope"), semantics.get("black76_gex_unit"),
              audit.get("gex_definition"), audit.get("gex_scope"))
    return values if None not in values else None


def _in_range(structure, strike):
    return structure.analysis_strike_min <= strike <= structure.analysis_strike_max


def _same_strike_scope(current, previous, expiry):
    # Automatic strike boundaries can move without changing any included leg.
    return all(_in_range(current, row.strike) == _in_range(previous, row.strike)
               for structure in (current, previous) for row in structure.normalized_rows if row.expiry == expiry)


def _signed_legs(structure, expiry, frozen_net):
    """Reconcile each original window to cents before narrowing it to paired legs."""
    legs = {}
    for leg in structure.exposures:
        if leg.expiry != expiry or not _in_range(structure, leg.strike) or not leg.has_model_gex:
            continue
        key = (leg.strike, leg.option_type)
        if (key in legs or leg.option_type not in ("CALL", "PUT")
                or leg.gex_unit != "USD_per_1pct_move_model_gamma" or leg.gex_1pct < 0):
            return {}
        legs[key] = leg.gex_1pct if leg.option_type == "CALL" else -leg.gex_1pct
    return legs if round(fsum(legs.values()), 2) == frozen_net else {}


def _matched_gex(current, previous, expiry, now, before):
    current_legs = _signed_legs(current, expiry, now)
    previous_legs = _signed_legs(previous, expiry, before)
    common = current_legs.keys() & previous_legs.keys()
    if not common:
        return None
    current_net, previous_net = (fsum(legs[key] for key in common) for legs in (current_legs, previous_legs))
    return {
        "common_legs": len(common),
        "current_excluded_legs": len(current_legs) - len(common),
        "previous_excluded_legs": len(previous_legs) - len(common),
        "net_gex_current": round(current_net, 2),
        "net_gex_previous": round(previous_net, 2),
        "net_gex_change": round(current_net - previous_net, 2),
    }


def _bracketed_iv(snapshot, structure, expiry):
    """Qualify the frozen nearest-delta values with real modelled strikes on both sides of the target."""
    audit = snapshot["audit"]["black76_audit"][expiry]
    forward, t = _number(audit.get("F")), _number(structure.time_to_expiry.get(expiry))
    if forward is None or forward <= 0 or t is None or t <= 0:
        return {}
    by_side = {"CALL": [], "PUT": []}
    for leg in structure.exposures:
        if leg.expiry == expiry and leg.has_model_gex and _in_range(structure, leg.strike):
            by_side[leg.option_type].append(black76_delta(forward, leg.strike, leg.iv, t, leg.option_type,
                                                         r=audit["discount_rate"]))
    values = snapshot["gex"]["by_expiry"][expiry].get("iv_skew") or {}
    qualified = {}
    for field, (target, side, _) in IV_TARGETS.items():
        deltas = by_side[side] if side else by_side["CALL"] + by_side["PUT"]
        if deltas and min(deltas) <= target <= max(deltas):
            qualified[field] = values.get(field)
    for field, (put, call, _) in SKEW_FIELDS.items():
        if _number(qualified.get(put)) is not None and _number(qualified.get(call)) is not None:
            qualified[field] = values.get(field)
    return qualified


def _expiry_gex(snapshot, expiry):
    coverage = snapshot["audit"]["data_audit"].get("model_gex_coverage_by_expiry") or {}
    if coverage.get(expiry) is not True:
        return None
    return _number(snapshot["gex"]["by_expiry"][expiry].get("summary", {}).get("net_gex"))


def _skew_explanation(item):
    """Describe the relative IV moves, without inferring trading intent from the spread."""
    def direction(move):
        return "上升" if move > 0 else "下降" if move < 0 else "持平"

    changes = {}
    for delta in ("25", "10"):
        put, call, skew = (item[f"{key}_{delta}d_change_pp"] for key in ("put", "call", "skew"))
        if put is None or call is None or not skew or (put - call) * skew <= 0:
            continue
        if put < 0 and call < 0:
            driver = "两侧隐波都下降，看涨降得更多" if skew > 0 else "两侧隐波都下降，看跌降得更多"
        elif put > 0 and call > 0:
            driver = "两侧隐波都上升，看跌升得更多" if skew > 0 else "两侧隐波都上升，看涨升得更多"
        else:
            driver = f"看跌隐波{direction(put)}，看涨隐波{direction(call)}"
        label = f"偏斜{'上升' if skew > 0 else '下降'}，{driver}"
        changes.setdefault(label, []).append(f"{delta}Δ")
    return "。".join(f"{'、'.join(deltas)} {label}" for label, deltas in changes.items())


def build_expiry_comparison(
    snapshot: dict,
    structure: OptionsAnalysisResult,
    *,
    previous_trade_date: str | None,
    previous_snapshot: dict | None,
    previous_structure: OptionsAnalysisResult | None,
) -> dict:
    """Compare frozen summaries and, for shifted windows, reconcile matched model legs in the worker."""
    value = dict(status="unavailable", previous_trade_date=previous_trade_date, previous_snapshot_id=None,
                 previous_phase=None, current_phase=source_phase(snapshot), items=[])
    if previous_snapshot is None or previous_structure is None:
        return {**value, "reason": "previous_snapshot_unavailable"}
    previous_id = previous_snapshot.get("snapshot_id")
    previous_phase = source_phase(previous_snapshot)
    if (not previous_id or previous_id == snapshot.get("snapshot_id") or not previous_phase or not value["current_phase"]
            or not is_adjacent_pair(snapshot, previous_snapshot, previous_trade_date)):
        return {**value, "reason": "snapshot_identity_mismatch"}
    value.update(previous_snapshot_id=previous_id, previous_phase=previous_phase)
    current_months, previous_months = set(structure.expiries), set(previous_structure.expiries)
    common = current_months & previous_months
    if not common:
        return {**value, "reason": "no_matching_expiries"}
    if structure.feature_version != previous_structure.feature_version:
        return {**value, "reason": "comparison_method_mismatch"}

    method = _gex_method(snapshot)
    aggregate_qualified = (method is not None and method == _gex_method(previous_snapshot) and all(
        _number(read_snapshot_gex_aggregate(body)["net_gex"]) is not None for body in (snapshot, previous_snapshot)
    ))
    same_scope = all(_same_strike_scope(structure, previous_structure, expiry) for expiry in common)
    if not same_scope:
        value["current_strike_range"] = [structure.analysis_strike_min, structure.analysis_strike_max]
        value["previous_strike_range"] = [previous_structure.analysis_strike_min, previous_structure.analysis_strike_max]
    for expiry in sort_expiry_codes(common):
        model_method = _model_method(snapshot, expiry)
        if model_method is None or model_method != _model_method(previous_snapshot, expiry):
            continue
        item = dict.fromkeys((*GEX_FIELDS, *IV_FIELDS))
        if aggregate_qualified:
            now, before = (_expiry_gex(body, expiry) for body in (snapshot, previous_snapshot))
            if now is not None and before is not None:
                if same_scope:
                    item.update(net_gex_current=now, net_gex_previous=before,
                                net_gex_change=_delta(now, before, scale=1, digits=2))
                elif matched := _matched_gex(structure, previous_structure, expiry, now, before):
                    item["matched_gex"] = matched
        now_iv = _bracketed_iv(snapshot, structure, expiry)
        previous_iv = _bracketed_iv(previous_snapshot, previous_structure, expiry)
        comparable_previous_iv = {}
        for field, (_, _, change_field) in (*IV_TARGETS.items(), *SKEW_FIELDS.items()):
            before = previous_iv.get(field)
            change = _delta(now_iv.get(field), before, scale=100, digits=4)
            item[change_field] = change
            comparable_previous_iv[field] = before if change is not None else None
        if explanation := _skew_explanation(item):
            item["skew_explanation"] = explanation
        if any(metric is not None for metric in item.values()):
            value["items"].append({"expiry": expiry, **item, "previous_iv": comparable_previous_iv})

    if not value["items"]:
        return {**value, "reason": "metric_coverage_unavailable"}
    if current_months != previous_months:
        return {**value, "status": "partial", "reason": "selected_expiry_window_changed"}
    if not same_scope:
        return {**value, "status": "partial", "reason": "strike_window_changed"}
    if len(value["items"]) != len(common) or any(
        item[field] is None for item in value["items"] for field in (*GEX_FIELDS, *IV_FIELDS)
    ):
        return {**value, "status": "partial", "reason": "metric_coverage_partial"}
    return {**value, "status": "available"}


def has_expiry_gex(comparison: dict) -> bool:
    return any(item.get(field) is not None for item in comparison.get("items", ()) for field in (*GEX_FIELDS, "matched_gex"))


def without_expiry_gex(comparison: dict) -> dict:
    if not has_expiry_gex(comparison):
        return comparison
    items = []
    for item in comparison["items"]:
        if any(item.get(field) is not None for field in IV_FIELDS):
            iv_only = {**item, **dict.fromkeys(GEX_FIELDS)}
            iv_only.pop("matched_gex", None)
            items.append(iv_only)
    return {**comparison, "items": items, "status": "partial" if items else "unavailable",
            "reason": "selected_expiry_gex_unavailable"}
