"""Black-76 estimates for the two independently reconciled monthly OG chains."""

from collections import defaultdict
from datetime import UTC, date, datetime, time
import math
from statistics import median

from apps.analysis.options.bulletin_evidence import CHICAGO
from apps.features.options.black76 import (
    CONTRACT_MULTIPLIER,
    black76_delta,
    black76_gamma,
    black76_price,
    black76_theta_annual,
    black76_vega,
    implied_vol_black76,
)


def _parameters(group, contract, day):
    F = contract["F"]
    valuation = datetime.combine(date.fromisoformat(day), time(12, 30), CHICAGO)
    expiry = datetime.fromisoformat(contract["expiry"])
    T = (expiry.astimezone(UTC) - valuation.astimezone(UTC)).total_seconds() / (365 * 86400)
    pairs = defaultdict(dict)
    for r in group:
        if r["settlement"] is not None and 0.005 <= abs(r["strike"] / F - 1) <= 0.05:
            pairs[r["strike"]][r["option_type"]] = r["settlement"]
    discounts = [(p["CALL"] - p["PUT"]) / (F - k) for k, p in pairs.items() if len(p) == 2]
    if len(discounts) < 2 or median(discounts) <= 0:
        raise ValueError("insufficient paired settlements to estimate discount factor")
    D = median(discounts)
    return dict(
        F=F,
        T=T,
        D=D,
        r=-math.log(D) / T,
        pairs=len(discounts),
        valuation=valuation.isoformat(),
        source="Median (Call-Put)/(PG62 F-K), 0.5%-5% moneyness; model-implied discount rate",
    )


def _value(row, p):
    F, T, r = p["F"], p["T"], p["r"]
    K, side, settlement = row["strike"], row["option_type"], row["settlement"]
    oi = row["open_interest"]
    sigma, _ = implied_vol_black76(settlement, F, K, T, side, r, tol=1e-10)
    row.update(
        F=F,
        T=T,
        r=r,
        iv=sigma,
        main=abs(K / F - 1) <= 0.10,
        tick_floor=settlement is not None and settlement <= 0.10,
        zero_regular=row["regular_volume"] == 0,
        deep_itm=(F - K if side == "CALL" else K - F) > F * 0.10,
    )
    sign = 1 if side == "CALL" else -1
    if sigma is None:
        row["model_status"] = "missing_settlement" if settlement is None else "outside_solver_price_bounds"
        return
    error = abs(black76_price(F, K, sigma, T, side, r) - settlement)
    if error > 1e-5:
        raise ValueError(f"Black-76 roundtrip mismatch at {row['expiry']} {side} {K}: {error}")
    delta = sign * black76_delta(F, K, sigma, T, side, r)
    gamma = black76_gamma(F, K, sigma, T, r)
    row.update(
        model_status="modelled",
        delta_model=delta,
        gamma=gamma,
        vega_1vol=black76_vega(F, K, sigma, T, r) / 100,
        theta_day=black76_theta_annual(F, K, sigma, T, side, r) / 365,
        roundtrip_error=error,
        dex_oz=delta * oi * 100,
        gex=sign * gamma * oi * CONTRACT_MULTIPLIER * F**2 * 0.01,
        high_iv=sigma > 1,
    )


def _summary(rows, scope, month):
    valid = [r for r in rows if r["iv"] is not None]
    complete = bool(rows) and all(r["iv"] is not None or r["open_interest"] == 0 for r in rows)

    def net(subset):
        if not subset or any(r["iv"] is None and r["open_interest"] for r in subset):
            return None
        return sum(r["gex"] for r in subset if r["iv"] is not None)

    return dict(
        month=month,
        scope=scope,
        rows=len(rows),
        modelled=len(valid),
        oi=sum(r["open_interest"] for r in rows),
        gamma_oz_per_dollar=sum(r["gamma"] * 100 * r["open_interest"] for r in valid) if complete else None,
        vega_usd_per_vol_point=sum(r["vega_1vol"] * 100 * r["open_interest"] for r in valid) if complete else None,
        theta_usd_per_day=sum(r["theta_day"] * 100 * r["open_interest"] for r in valid) if complete else None,
        min_tick_rows=sum(r["tick_floor"] for r in rows),
        no_regular_rows=sum(r["zero_regular"] for r in rows),
        deep_itm_rows=sum(r["deep_itm"] for r in rows),
        high_iv_rows=sum(r["high_iv"] for r in valid),
        net_gex=net(rows),
        dex_oz=sum(r["dex_oz"] for r in valid) if complete else None,
        exclude_min_tick=net([r for r in rows if not r["tick_floor"]]),
        traded_only=net([r for r in rows if not r["zero_regular"]]),
    )


def _skew(rows, F):
    result = {}
    valid = [r for r in rows if r["iv"] is not None]
    nearest = min((abs(r["strike"] - F) for r in valid), default=None)
    result["atm_iv"] = median([r["iv"] for r in valid if abs(r["strike"] - F) == nearest]) if valid else None
    for point in (10, 25):
        for side in ("CALL", "PUT"):
            wing = sorted(
                (abs(r["delta_model"]), r["iv"])
                for r in valid
                if r["option_type"] == side and (r["strike"] >= F if side == "CALL" else r["strike"] <= F)
            )
            target = point / 100
            value = next((iv for delta, iv in wing if delta == target), None)
            for (x, a), (y, b) in zip(wing, wing[1:]):
                if x < target < y:
                    value = a + (b - a) * (target - x) / (y - x)
                    break
            result[f"{side}_{point}d_iv"] = value
        put, call = (result[f"{s}_{point}d_iv"] for s in ("PUT", "CALL"))
        result[f"skew_{point}d_put_minus_call"] = put - call if None not in (put, call) else None
    return result


def _walls(rows, F):
    groups = defaultdict(list)
    for row in rows:
        if row["main"]:
            groups[row["strike"]].append(row)
    walls = []
    for k, legs in groups.items():
        if not all(r["iv"] is not None for r in legs):
            continue
        walls.append(
            dict(
                expiry=legs[0]["expiry"],
                strike=k,
                gex=sum(abs(r["gex"]) for r in legs),
                oi=sum(r["open_interest"] for r in legs),
                abs_doi=sum(abs(r["oi_change"]) for r in legs),
                regular=sum(r["regular_volume"] for r in legs),
                pnt=sum(r["pnt_volume"] for r in legs),
            )
        )
    weights = dict(gex=0.30, oi=0.20, abs_doi=0.15, regular=0.15, pnt=0.10)
    for w in walls:
        w["wallscore"] = 0.10 * (1 - min(abs(w["strike"] / F - 1) / 0.10, 1))
    for field, weight in weights.items():
        values = [w[field] for w in walls]
        if values and max(values) > min(values):
            lo, hi = min(values), max(values)
            for w in walls:
                w["wallscore"] += weight * (w[field] - lo) / (hi - lo)
    return sorted(walls, key=lambda w: -w["wallscore"])


def _curve(rows, reference):
    if not rows or any(r["iv"] is None and r["open_interest"] for r in rows):
        return [], []
    valid = [r for r in rows if r["iv"] is not None]

    def net(price):
        total = 0.0
        for row in valid:
            F = price + row["F"] - reference
            sign = 1 if row["option_type"] == "CALL" else -1
            total += (
                sign
                * black76_gamma(F, row["strike"], row["iv"], row["T"], row["r"])
                * row["open_interest"]
                * CONTRACT_MULTIPLIER
                * F**2
                * 0.01
            )
        return total

    curve = [dict(price=reference * (1 + i / 200), net_gex=net(reference * (1 + i / 200))) for i in range(-60, 61)]
    signed = [p for p in curve if p["net_gex"] != 0]
    roots = []
    for left, right in zip(signed, signed[1:]):
        if left["net_gex"] * right["net_gex"] >= 0:
            continue
        lo, hi = left["price"], right["price"]
        for _ in range(36):
            mid = (lo + hi) / 2
            if left["net_gex"] * net(mid) > 0:
                lo = mid
            else:
                hi = mid
        roots.append((lo + hi) / 2)
    return curve, roots


def _price_expiry(group, contract, trade_date):
    params = _parameters(group, contract, trade_date)
    for row in group:
        _value(row, params)
    return params


def settlement_metrics(audit, details):
    """Settlement-price research using printed OI controls and the full unfiltered OG chains."""
    months = []
    for expiry, contract in audit["contracts"].items():
        group = [row for row in details if row["expiry"] == expiry]
        params = _price_expiry(group, contract, audit["trade_date"])
        skew = _skew(group, params["F"])
        valid = [row for row in group if row["iv"] is not None]
        oi = sum(row["open_interest"] for row in group)
        modelled_oi = sum(row["open_interest"] for row in valid)
        peaks = []
        for side in ("CALL", "PUT"):
            legs = [row for row in group if row["option_type"] == side]
            maximum = max(row["open_interest"] for row in legs)
            peaks.extend({key: row[key] for key in ("option_type", "strike", "open_interest", "oi_change")}
                         for row in legs if maximum > 0 and row["open_interest"] == maximum)
        months.append(dict(expiry=expiry, last_trade_at=contract["expiry"], underlying=contract["underlying"],
                           settlement=params["F"], rate=params["r"], year_fraction=params["T"],
                           rows=len(group), modelled_rows=len(valid), open_interest=oi, modelled_oi=modelled_oi,
                           atm_iv=skew["atm_iv"], skew_25d=skew["skew_25d_put_minus_call"],
                           net_gex=sum(row["gex"] for row in valid) if modelled_oi == oi else None,
                           peaks=peaks))
    complete = all(month["net_gex"] is not None for month in months)
    roots = _curve(details, months[0]["settlement"])[1] if complete else None
    return dict(months=months, net_gex=sum(m["net_gex"] for m in months) if complete else None,
                gamma_flips=roots, printed_controls=len(audit["validation"]))


def build_model(audit, details):
    summaries, walls, params, skews = [], [], {}, {}
    for month, contract in audit["contracts"].items():
        group = [r for r in details if r["expiry"] == month]
        params[month] = _price_expiry(group, contract, audit["trade_date"])
        if not any(r["iv"] is not None and r["open_interest"] for r in group):
            raise ValueError(f"{month} missing modelled inventory")
        walls.extend(_walls(group, contract["F"]))
        skews[month] = _skew(group, contract["F"])
    for month in [*params, "combined"]:
        group = [r for r in details if month == "combined" or r["expiry"] == month]
        for scope, subset in [
            ("full", group),
            ("main", [r for r in group if r["main"]]),
            ("tail", [r for r in group if not r["main"]]),
        ]:
            summaries.append(_summary(subset, scope, month))
    reference = next(iter(params.values()))["F"]
    curve, roots = _curve(details, reference)
    flow = sorted(details, key=lambda r: abs(r["oi_change"]), reverse=True)
    return dict(
        params=params,
        skew=skews,
        summary=summaries,
        walls=walls,
        gamma_curve=curve,
        roots=roots,
        active_flow=[
            {k: r[k] for k in ("expiry", "option_type", "strike", "oi_change", "regular_volume", "pnt_volume", "main")}
            for r in flow
        ],
        model="Black-76 American approximation, settlement IV, OI-signed GEX per 1% GC move",
        range_method="main +/-10% native futures settlement; full curve +/-30% with parallel dollar shifts",
        wall_method="Within each expiry/main range min-max, constant component earns zero. Distance declines linearly to range edge. Block subset not added to PNT.",
        max_roundtrip=max(r["roundtrip_error"] for r in details if r["iv"] is not None),
        greek_scope="gross long-option gamma/vega/theta and signed long-option delta; not dealer position",
        valuation_coverage=sum(r["iv"] is not None for r in details) / len(details),
        proxy_rows=0,
        interpolated_leg_ivs=0,
    )
