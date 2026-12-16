from copy import deepcopy

import pytest

from apps.features.macro.treasury_turning import build_treasury_turning


AS_OF = '2026-10-22T04:00:00Z'


def yield_row(symbol='US10Y', *, change=.01, weekly_change=-.03):
    return {
        'symbol': symbol, 'value': 5.13, 'unit': '%',
        'observation_date': '2026-10-21', 'previous_date': '2026-10-20',
        'previous_value': 5.13 - change, 'change': change,
        'weekly_anchor_date': '2026-10-14', 'weekly_anchor_value': 5.13 - weekly_change,
        'weekly_change': weekly_change, 'status': 'fresh', 'lineage_status': 'verified',
        'source_refs': [{'source': 'treasury', 'raw_path': 'raw/treasury/yields.json'}],
    }


def test_tenors_are_separate_source_backed_windows_not_confirmed_turns():
    rows = [yield_row('US02Y'), yield_row('US10Y', change=-.01, weekly_change=.03),
            yield_row('US30Y', change=.01, weekly_change=.03)]
    before = deepcopy(rows)
    result = build_treasury_turning(rows, as_of=AS_OF)
    assert rows == before
    assert result['status'] == 'partial'
    assert result['curve_window_aligned'] == {'1d': True, '1w': True}
    two, ten, thirty = [result['tenors'][key] for key in ('US02Y', 'US10Y', 'US30Y')]
    assert two['pattern'] == 'DAILY_REBOUND_WITHIN_WEEKLY_DECLINE'
    assert ten['pattern'] == 'DAILY_PULLBACK_WITHIN_WEEKLY_RISE'
    assert thirty['pattern'] == 'DAILY_AND_WEEKLY_UP'
    assert two['windows']['1d']['change_bp'] == 1
    assert ten['windows']['1w']['change_bp'] == 3
    assert two['windows']['1w']['from'] == '2026-10-14'
    assert two['windows']['1d']['source_refs'] == rows[0]['source_refs']
    assert two['support'] and two['counterevidence']
    for tenor in result['tenors'].values():
        assert tenor['phase'] == 'UNCONFIRMED'
        assert tenor['previous_phase'] is None and tenor['score'] is None
        assert tenor['turn_confirmed'] is False
        assert 'prior_registered_structure_and_invalidation_level' in tenor['missing_evidence']


def test_missing_tenors_are_not_filled_with_10y_and_unknown_is_not_no_turn():
    result = build_treasury_turning([yield_row()], as_of=AS_OF)
    assert result['curve_window_aligned'] == {'1d': False, '1w': False}
    for symbol in ('US02Y', 'US30Y'):
        assert result['tenors'][symbol]['status'] == 'unavailable'
        assert result['tenors'][symbol]['windows']['1d']['current_pct'] is None
        assert result['tenors'][symbol]['phase'] == 'UNCONFIRMED'
    assert build_treasury_turning([], as_of=AS_OF)['status'] == 'unavailable'


@pytest.mark.parametrize('changes', [
    {'status': 'stale'}, {'lineage_status': 'missing_or_future_source'}, {'source_refs': []},
    {'unit': 'bp'}, {'change_unit': 'bp'}, {'observation_date': '2026-10-23'},
    {'observation_date': 'invalid'}, {'value': True}, {'value': float('nan')},
])
def test_unqualified_or_future_yields_remain_unavailable(changes):
    row = yield_row()
    row.update(changes)
    result = build_treasury_turning([row], as_of=AS_OF)['tenors']['US10Y']
    assert result['status'] == 'unavailable'
    assert result['turn_hypothesis'] is None
    assert result['windows']['1d']['change_bp'] is None
    assert result['windows']['1d']['source_refs'] == []


@pytest.mark.parametrize('changes', [
    {'previous_value': None}, {'previous_value': 4.0}, {'change': True}, {'change': float('inf')},
    {'previous_date': '2026-10-21'}, {'previous_date': '2026-10-22'},
])
def test_daily_failure_does_not_erase_independent_weekly_observation(changes):
    row = yield_row()
    row.update(changes)
    result = build_treasury_turning([row], as_of=AS_OF)['tenors']['US10Y']
    assert result['status'] == 'partial'
    assert result['windows']['1w']['status'] == 'observed'
    assert result['windows']['1d']['status'] == 'unavailable'
    assert result['turn_hypothesis'] is None


def test_weekly_anchor_must_precede_daily_anchor_before_comparing_horizons():
    row = yield_row()
    row['weekly_anchor_date'] = row['previous_date']
    result = build_treasury_turning([row], as_of=AS_OF)['tenors']['US10Y']
    assert result['windows']['1w']['status'] == 'observed'
    assert result['pattern'] == 'INSUFFICIENT_COMPARABLE_WINDOWS'
    assert result['turn_hypothesis'] is None


def test_curve_alignment_requires_same_actual_windows_not_only_same_retrieval():
    rows = [yield_row('US02Y'), yield_row('US10Y'), yield_row('US30Y')]
    rows[2]['previous_date'] = '2026-10-19'
    result = build_treasury_turning(rows, as_of=AS_OF)
    assert result['curve_window_aligned'] == {'1d': False, '1w': True}
    assert result['tenors']['US30Y']['windows']['1d']['status'] == 'observed'


@pytest.mark.parametrize('as_of', [None, '', '2026-10-22T04:00:00', '2026-10-20T04:00:00Z'])
def test_missing_naive_or_earlier_cutoff_cannot_qualify_observations(as_of):
    result = build_treasury_turning([yield_row()], as_of=as_of)
    assert result['status'] == 'unavailable'


def test_conflicting_duplicates_are_rejected_not_last_row_wins():
    row = yield_row()
    conflicting = {**row, 'change': -.01, 'previous_value': 5.14}
    for rows in ([row, conflicting, row], [conflicting, row], [row, conflicting]):
        assert build_treasury_turning(rows, as_of=AS_OF)['tenors']['US10Y']['status'] == 'unavailable'
    assert build_treasury_turning([row, deepcopy(row)], as_of=AS_OF)['tenors']['US10Y']['status'] == 'partial'


def test_flat_endpoints_do_not_prove_range_or_a_turn():
    row = yield_row(change=0, weekly_change=0)
    tenor = build_treasury_turning([row], as_of=AS_OF)['tenors']['US10Y']
    assert tenor['pattern'] == 'FLAT_OR_MIXED_ANCHOR_CHANGES_NOT_A_RANGE_CLASSIFICATION'
    assert tenor['turn_hypothesis'] is None
    assert tenor['phase'] == 'UNCONFIRMED'
