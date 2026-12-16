"""Display expiry windows derived after the saved document has been verified."""
from __future__ import annotations

from apps.features.options.selection import select_nearest_two_expiries


def active_expiry_window(totals, trade_date, *, chronological_if_unknown=False, dates=None):
    rows = [
        {"expiry": code, "open_interest": oi, "expiry_date": (dates or {}).get(code)}
        for code, oi in totals.items()
    ]
    selection = select_nearest_two_expiries(rows, trade_date=trade_date)
    eligible = selection.eligible_expiries
    values = [totals[code] for code in eligible]
    total = sum(values) if all(value is not None for value in values) else None
    selected = eligible[:2]
    if len(eligible) > 2:
        third = eligible[2]
        if (total and 10 * totals[third] >= total) or (
            chronological_if_unknown and all(value is None for value in values)
        ):
            selected.append(third)
    return selected, eligible, total


def with_active_expiries(snapshot):
    source = snapshot.get("data_source") or {}
    totals = dict.fromkeys(source.get("expiries") or [])
    observed = snapshot.get("observed_open_interest")
    dates = {}
    if observed is not None:
        grouped = {}
        for row in observed:
            grouped.setdefault(row["expiry"], []).append(row["open_interest"])
        for code, values in grouped.items():
            totals[code] = sum(values) if None not in values else None
    else:
        saved = snapshot.get("expiry_selection") or {}
        totals.update(dict.fromkeys(saved.get("all_expiries") or []))
        totals.update(saved.get("total_open_interest") or {})
        for code, data in ((snapshot.get("gex") or {}).get("by_expiry") or {}).items():
            summary = data.get("summary") or data
            totals.setdefault(code, None)
            oi = summary.get("total_oi", summary.get("open_interest"))
            if oi is not None:
                totals[code] = oi
        lifecycle = snapshot.get("expiry_lifecycle") or []
        if isinstance(lifecycle, dict):
            lifecycle = [dict(row, expiry=code) for code, row in lifecycle.items() if isinstance(row, dict)]
        for row in lifecycle:
            code = row["expiry"]
            totals.setdefault(code, None)
            oi = row.get("total_oi", row.get("open_interest"))
            if oi is not None:
                totals[code] = oi
            dates[code] = row.get("expiry_date")
    for code in totals:
        if len(code) == 10 and code[4] == "-" and code[7] == "-":
            dates.setdefault(code, code)
    selected, _, _ = active_expiry_window(totals, snapshot["trade_date"],
                                          chronological_if_unknown=observed is None, dates=dates)
    result = {**snapshot, "active_expiries": selected, "expiry_selection": {
        "selected_expiries": selected, "all_expiry_count": len(totals),
        "hidden_expiry_count": len(totals) - len(selected),
        "policy": "nearest_two_plus_10pct_oi_share_cap_3",
    }}
    if observed is not None:
        result["active_observed_open_interest"] = sorted(
            (row for row in observed if row["expiry"] in selected),
            key=lambda row: (selected.index(row["expiry"]), row["side"]),
        )
    return result
