"""Selected-expiry participation from source rows, independent of pricing filters.

These contract counts do not identify who bought, sold or holds dealer risk.
Official bulletin TOTAL reconciliation remains a separate upstream check.
"""

from math import isfinite


def _count(value, *, signed=False):
    if (not isinstance(value, (int, float)) or isinstance(value, bool)
            or not isfinite(value) or int(value) != value or (not signed and value < 0)):
        return None
    return int(value)


def build_oi_participation(rows, *, trade_date, expiries):
    """Sum only complete, unambiguous groups; missing fields never become zero."""
    by_expiry = {}
    fields = ('open_interest', 'oi_change', 'total_volume')
    for expiry in dict.fromkeys(str(code).strip().upper() for code in expiries):
        sides = {}
        for side in ('CALL', 'PUT'):
            unique, conflicts, duplicates = {}, 0, 0
            for row in rows:
                if (row.get('trade_date') != trade_date
                        or str(row.get('expiry', '')).strip().upper() != expiry
                        or str(row.get('option_type', '')).upper() != side):
                    continue
                strike = row.get('strike')
                if (not isinstance(strike, (int, float)) or isinstance(strike, bool)
                        or not isfinite(strike) or strike <= 0):
                    conflicts += 1
                    continue
                values = tuple(_count(row.get(field), signed=field == 'oi_change') for field in fields)
                if strike in unique:
                    if unique[strike] == values:
                        duplicates += 1
                    else:
                        conflicts += 1
                else:
                    unique[strike] = values
            totals = {
                field: (sum(values[i] for values in unique.values())
                        if unique and not conflicts and all(values[i] is not None for values in unique.values())
                        else None)
                for i, field in enumerate(fields)
            }
            sides[side] = {
                'status': ('available' if all(value is not None for value in totals.values())
                           else 'partial' if unique or conflicts else 'unavailable'),
                **totals, 'row_count': len(unique),
                'identical_duplicates_removed': duplicates, 'conflicting_rows': conflicts,
            }
        by_expiry[expiry] = sides
    groups = [group for sides in by_expiry.values() for group in sides.values()]
    return {
        'schema_version': 'cme_oi_participation.v1', 'trade_date': trade_date,
        'status': ('available' if groups and all(g['status'] == 'available' for g in groups)
                   else 'partial' if any(g['row_count'] or g['conflicting_rows'] for g in groups) else 'unavailable'),
        'by_expiry': by_expiry,
        'scope': 'selected_expiries_source_rows_before_pricing_and_strike_filters',
        'unit': 'contracts',
        'official_total_reconciliation': 'not_performed_by_this_projection',
        'interpretation': 'OI change measures participation, not buyer/seller direction, conviction or actual dealer inventory.',
    }
