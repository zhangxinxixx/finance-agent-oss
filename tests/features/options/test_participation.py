from copy import deepcopy

import pytest

from apps.features.options.participation import build_oi_participation


def row(**changes):
    return dict({'trade_date': '2026-10-21', 'expiry': 'NOV26', 'option_type': 'CALL', 'strike': 4200,
                 'open_interest': 100, 'oi_change': -10, 'total_volume': 20}, **changes)


def build(rows, expiries=None):
    return build_oi_participation(rows, trade_date='2026-10-21', expiries=expiries or ['NOV26'])


def test_source_totals_keep_sides_and_expiries_separate_and_do_not_mutate():
    rows = [row(), {**row(), 'strike': 1500, 'open_interest': 50, 'oi_change': 5},
            {**row(), 'option_type': 'PUT', 'open_interest': 40},
            {**row(), 'expiry': 'DEC26', 'open_interest': 700},
            {**row(), 'trade_date': '2026-10-20', 'open_interest': 900}]
    before = deepcopy(rows)
    result = build(rows, ['NOV26', 'DEC26'])
    assert rows == before
    assert result['by_expiry']['NOV26']['CALL']['open_interest'] == 150
    assert result['by_expiry']['NOV26']['CALL']['oi_change'] == -5
    assert result['by_expiry']['NOV26']['PUT']['open_interest'] == 40
    assert result['by_expiry']['DEC26']['CALL']['open_interest'] == 700
    assert result['by_expiry']['DEC26']['PUT']['status'] == 'unavailable'
    assert result['by_expiry']['DEC26']['PUT']['open_interest'] is None
    assert result['status'] == 'partial'
    assert result['official_total_reconciliation'] == 'not_performed_by_this_projection'


def test_identical_duplicates_are_counted_once_conflicts_invalidate_group():
    original = row()
    result = build([original, deepcopy(original)])['by_expiry']['NOV26']['CALL']
    assert result['open_interest'] == 100
    assert result['identical_duplicates_removed'] == 1
    conflict = build([original, {**original, 'open_interest': 200}])['by_expiry']['NOV26']['CALL']
    assert conflict['status'] == 'partial' and conflict['conflicting_rows'] == 1
    assert all(conflict[key] is None for key in ('open_interest', 'oi_change', 'total_volume'))


@pytest.mark.parametrize('field,value', [
    ('open_interest', None), ('open_interest', -1), ('open_interest', True),
    ('open_interest', float('nan')), ('oi_change', None), ('oi_change', '5'),
    ('total_volume', float('inf')), ('total_volume', 1.5),
])
def test_missing_or_bad_counts_stay_unknown_not_zero(field, value):
    result = build([{**row(), field: value}])['by_expiry']['NOV26']['CALL']
    assert result[field] is None
    assert result['status'] == 'partial'


def test_empty_and_zero_counts_are_distinct():
    assert build([])['status'] == 'unavailable'
    zeros = {**row(), 'open_interest': 0, 'oi_change': 0, 'total_volume': 0}
    result = build([zeros, {**zeros, 'option_type': 'PUT'}])
    assert result['status'] == 'available'
    assert result['by_expiry']['NOV26']['CALL']['oi_change'] == 0


def test_expiry_selection_is_case_normalized_without_double_counting():
    result = build([row()], ['nov26', 'NOV26'])
    assert list(result['by_expiry']) == ['NOV26']
    assert result['by_expiry']['NOV26']['CALL']['open_interest'] == 100
