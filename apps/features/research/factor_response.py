"""Gold responses on matched observation intervals. All inputs belong to one cutoff."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
from statistics import correlation


def _neighbour(stamp, step, direction):
    if step is not None:
        return stamp + direction * step
    day = stamp + timedelta(days=direction)
    while day.weekday() >= 5:
        day += timedelta(days=direction)
    return day


def _moves(series, unit, step):
    changes = {}
    for end, value in series.items():
        if step is None and end.weekday() >= 5:
            continue
        previous = series.get(_neighbour(end, step, -1))
        if previous is None or not isfinite(previous) or not isfinite(value):
            continue
        if unit == "%":
            if previous <= 0 or value <= 0:
                continue
            change = 100 * (value / previous - 1)
        else:
            change = (value - previous) * (100 if unit == "bp" else 1)
        changes[end] = round(change, 10)
    return changes


def _sample(pairs, gold_ends, width):
    edges = [pairs[t] for t in gold_ends[-width:] if t in pairs]
    x = [edge[0] for edge in edges]
    y = [edge[1] for edge in edges]
    minimum = (3 * width + 3) // 4
    r = None
    if len(edges) >= minimum and len(set(x)) > 1 and len(set(y)) > 1:
        r = round(correlation(x, y), 3)
    return {"pairs": len(edges), "window": width, "min_pairs": minimum, "r": r}


def _count_next(record, move):
    record["observed"] += 1
    record["gold_up_next"] += int(move > 0)
    record["gold_down_next"] += int(move < 0)


def compare_factor(gold, factor, *, key, label, family, change_unit, source, step=None):
    """Pair changes over identical edges. Gaps, future outcomes and flat flips have no vote."""
    gold_returns = _moves(gold, "%", step)
    moves = _moves(factor, change_unit, step)
    gold_ends = sorted(gold_returns)[-60:]
    pairs = {t: (moves[t], gold_returns[t]) for t in gold_ends if t in moves}
    points = [{"end": t.isoformat(), "factor_change": round(x, 5), "gold_pct": round(y, 5),
               "factor_level": factor[t], "gold_close": gold[t]} for t, (x, y) in pairs.items()]
    latest = None
    if points:
        end = max(pairs)
        previous_end = _neighbour(end, step, -1)
        previous = moves.get(previous_end)
        turn = None
        if previous is not None and previous * moves[end] < 0:
            turn = "up" if moves[end] > 0 else "down"
        latest = {**points[-1], "previous_factor_change": previous, "factor_turn": turn,
                  "previous_gold_pct": gold_returns.get(previous_end)}
    flips = {side: {"observed": 0, "gold_up_next": 0, "gold_down_next": 0} for side in ("up", "down")}
    base = {"observed": 0, "gold_up_next": 0, "gold_down_next": 0}
    for t, (current, _) in pairs.items():
        previous = moves.get(_neighbour(t, step, -1))
        next_return = gold_returns.get(_neighbour(t, step, 1))
        if previous is None or not current or not previous or next_return is None:
            continue
        _count_next(base, next_return)
        if current * previous < 0:
            _count_next(flips["up" if current > 0 else "down"], next_return)
    return {"key": key, "label": label, "family": family, "change_unit": change_unit, "source": source,
            "window20": _sample(pairs, gold_ends, 20), "window60": _sample(pairs, gold_ends, 60),
            "last_pair": latest, "after_factor_turn": flips,
            "next_gold_baseline": base, "points": points}


def study_digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def bound_factor_study(snapshot):
    study = snapshot.get("gold_factor_study")
    if not isinstance(study, dict) or study.get("schema_version") != "gold_factor_study.v1":
        return None
    try:
        cutoff = datetime.fromisoformat(str(snapshot.get("snapshot_time")).replace("Z", "+00:00"))
        digest = study_digest(study)
    except (TypeError, ValueError):
        return None
    if (cutoff.utcoffset() is None or study.get("as_of") != cutoff.astimezone(UTC).isoformat()
            or (snapshot.get("input_snapshot_ids") or {}).get("gold_factor_study") != digest):
        return None
    return study


def compact_factor_study(study):
    """Keep exact paired points in the frozen chart, send summary statistics to the writer."""
    compact = {k: v for k, v in study.items() if k not in ("lineage", "daily", "intraday")}
    for cadence in ("daily", "intraday"):
        compact[cadence] = [{k: v for k, v in row.items() if k != "points"} for row in study[cadence]]
    return compact
