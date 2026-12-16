"""Source-bound tenor observations, not a fitted turning-point classifier.

Two comparison anchors do not supply a price structure, a persistence test or
independent mechanism evidence. Keep those gaps open instead of defaulting to
No Turn, a score or a reversal confirmation.
"""

from copy import deepcopy
from datetime import date, datetime
from math import isclose, isfinite


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _date(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _window(row, *, cadence, cutoff):
    anchor, delta = ('previous', 'change') if cadence == '1d' else ('weekly_anchor', 'weekly_change')
    start, end = row.get(anchor + '_date'), row.get('observation_date')
    previous, current, change = row.get(anchor + '_value'), row.get('value'), row.get(delta)
    valid = bool(
        row.get('status') == 'fresh' and row.get('lineage_status') == 'verified'
        and row.get('source_refs') and row.get('unit') == '%'
        and row.get('change_unit', '%') == '%'
        and cutoff and _date(start) and _date(end) and _date(start) < _date(end) <= cutoff
        and all(_number(value) for value in (previous, current, change))
        and isclose(current - previous, change, abs_tol=1e-6, rel_tol=1e-8)
    )
    return {
        'status': 'observed' if valid else 'unavailable', 'from': start, 'to': end,
        'previous_pct': previous if valid else None, 'current_pct': current if valid else None,
        'change_bp': round(change * 100, 6) if valid else None,
        'direction': ('UP' if change > 0 else 'DOWN' if change < 0 else 'FLAT') if valid else 'UNAVAILABLE',
        'source_refs': deepcopy(row.get('source_refs', [])) if valid else [],
        'reason': None if valid else 'missing_unverified_inconsistent_or_non_pct_yield_endpoints',
    }


def build_treasury_turning(rows, *, as_of):
    """Describe 2Y/10Y/30Y separately without mutating supplied facts.

The phase stays UNCONFIRMED until a separate owner supplies prior registered
structure, closed-observation history and independently verified mechanisms.
Opposing daily/weekly moves create competing hypotheses, not a confirmed turn.
"""
    try:
        stamp = datetime.fromisoformat(as_of.replace('Z', '+00:00'))
        cutoff = stamp.date() if stamp.tzinfo else None
    except (ValueError, AttributeError):
        cutoff = None
    tenors = {}
    for symbol, role in (
        ('US02Y', 'policy_path_sensitive_not_a_Fed_commitment'),
        ('US10Y', 'check_same_window_real_yield_and_breakeven_before_gold_direction'),
        ('US30Y', 'check_long_real_yield_term_premium_and_supply_not_10y_breakeven_subtraction'),
    ):
        matches = [row for row in rows if isinstance(row, dict) and row.get('symbol') == symbol]
        # Ambiguous duplicate observations must not silently become the last row.
        row = matches[0] if matches and all(item == matches[0] for item in matches) else {}
        windows = {cadence: _window(row, cadence=cadence, cutoff=cutoff) for cadence in ('1d', '1w')}
        day, week = windows['1d'], windows['1w']
        comparable = bool(day['status'] == week['status'] == 'observed'
                          and _date(week['from']) < _date(day['from']))
        pattern, hypothesis = 'INSUFFICIENT_COMPARABLE_WINDOWS', None
        support, counter = [], []
        if comparable:
            d, w = day['direction'], week['direction']
            if (d, w) == ('DOWN', 'UP'):
                pattern, hypothesis = 'DAILY_PULLBACK_WITHIN_WEEKLY_RISE', 'possible_yield_top_not_confirmed'
            elif (d, w) == ('UP', 'DOWN'):
                pattern, hypothesis = 'DAILY_REBOUND_WITHIN_WEEKLY_DECLINE', 'possible_yield_bottom_not_confirmed'
            elif d == w and d != 'FLAT':
                pattern = 'DAILY_AND_WEEKLY_' + d
            else:
                pattern = 'FLAT_OR_MIXED_ANCHOR_CHANGES_NOT_A_RANGE_CLASSIFICATION'
            if hypothesis:
                support = ['1d_direction_opposes_weekly_change']
                counter = ['1w_change_still_opposes_proposed_turn']
        tenors[symbol] = {
            'status': 'partial' if any(w['status'] == 'observed' for w in windows.values()) else 'unavailable',
            'role': role, 'windows': windows, 'pattern': pattern,
            'phase': 'UNCONFIRMED', 'previous_phase': None, 'turn_hypothesis': hypothesis,
            'support': support, 'counterevidence': counter,
            'missing_evidence': [
                *(['comparable_daily_weekly_endpoints'] if not comparable else []),
                'prior_registered_structure_and_invalidation_level',
                'closed_daily_history_for_break_retest_and_persistence',
                'independent_policy_real_rate_or_auction_supply_mechanism',
            ],
            'next_observation': '先登记本期限结构与失效位，再核验后续收盘突破/回测、持续性及独立机制；未提供历史前不报确认阶段。',
            'invalidation': '若后续回到原结构或机制不支持，撤回拐点假设；旧判断失效不等于反向确认。',
            'score': None, 'turn_confirmed': False,
        }
    return {
        'schema_version': 'treasury_turning_evidence.v1', 'as_of': as_of,
        'status': 'partial' if any(t['status'] == 'partial' for t in tenors.values()) else 'unavailable',
        'tenors': tenors,
        'curve_window_aligned': {
            cadence: all(t['windows'][cadence]['status'] == 'observed' for t in tenors.values())
            and len({(t['windows'][cadence]['from'], t['windows'][cadence]['to']) for t in tenors.values()}) == 1
            for cadence in ('1d', '1w')
        },
        'authority': 'observed_anchor_changes_and_research_gaps_not_turn_or_trade_confirmation',
        'gold_rule': '名义利率方向不能直接决定黄金方向；不以10Y替代全曲线，不给2Y/30Y扣减10Y通胀补偿。',
    }
