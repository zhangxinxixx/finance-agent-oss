from copy import deepcopy

import pytest

from apps.features.research.macro_causal import build_macro_causal


REF = {'source': 'treasury_rates', 'source_url': 'https://home.treasury.gov/resource-center-data-chart-center/interest-rates',
       'raw_path': 'raw/treasury/rates.csv'}


def snapshot():
    rows = [
        {'symbol': symbol, 'value': value, 'change': change, 'unit': '%',
         'previous_date': '2026-10-20', 'observation_date': '2026-10-21',
         'status': 'fresh', 'lineage_status': 'verified', 'source_refs': [deepcopy(REF)]}
        for symbol, value, change in [('US10Y', 5.13, .01), ('REAL10Y', 2.76, -.01),
                                     ('BREAKEVEN_10Y', 2.37, .02), ('US02Y', 4.81, .02),
                                     ('BROAD_DOLLAR', 121.4, -.1)]
    ]
    rows[-1]['unit'] = 'index'
    rows[-1]['source_refs'] = [{'source': 'fred', 'source_url': 'https://fred.stlouisfed.org/series/DTWEXBGS'}]
    etf = {
        'status': 'available', 'source_refs': [{'source': 'ssga_gld', 'raw_path': 'raw/etf/gld.json'}],
        'shares_outstanding': 370900000, 'shares_reported_on': '2026-10-21',
        'shares_previous_value': 371800000, 'shares_previous_reported_on': '2026-10-20',
        'shares_delta': -900000, 'shares_weekly_anchor_value': 369700000,
        'shares_weekly_anchor_date': '2026-10-14', 'shares_weekly_delta': 1200000,
        'gold_holdings_tonnes': 1057.62, 'gold_holdings_tonnes_reported_on': '2026-10-21',
        'gold_holdings_tonnes_previous_value': 1060.18,
        'gold_holdings_tonnes_previous_reported_on': '2026-10-20',
        'gold_holdings_tonnes_delta': -2.56, 'gold_holdings_tonnes_weekly_anchor_value': 1054.2,
        'gold_holdings_tonnes_weekly_anchor_date': '2026-10-14', 'gold_holdings_tonnes_weekly_delta': 3.42,
    }
    return {
        'snapshot_id': 'forward-test', 'snapshot_time': '2026-10-22T04:00:00Z',
        'trade_date': '2026-10-22', 'input_snapshot_ids': {}, 'source_refs': [],
        'daily_research': {'passport': rows, 'official_etf': etf},
        'technical': {'status': 'available', 'data': {
            'previous_date': '2026-10-20', 'as_of': '2026-10-21', 'daily_change': -.5,
            'source_refs': [{'source': 'twelvedata_xauusd_daily', 'raw_path': 'raw/spot/daily.json'}],
        }},
    }


def forward(data):
    return build_macro_causal(data)['forward_reasoning']


def test_missing_input_is_not_neutral_or_closed_chain():
    data = {'snapshot_id': 'empty', 'snapshot_time': '2026-10-22T04:00:00Z'}
    before = deepcopy(data)
    result = forward(data)
    assert data == before
    assert result['research_agenda'] == []
    assert all(chain['status'] == 'unavailable' for chain in result['chains'])
    assert all(chain['missing_links'] for chain in result['chains'])
    assert result['observations']['short_rate']['change'] is None
    assert result['observations']['cme']['oi_participation_available'] is False


def test_same_window_divergence_generates_questions_not_causal_or_trade_claims():
    data = snapshot()
    before = deepcopy(data)
    result = forward(data)
    assert data == before
    questions = {item['id'] for item in result['research_agenda']}
    assert questions == {'real_rate_price_divergence', 'joint_macro_price_divergence', 'policy_cost_split',
                         'etf_horizon_conflict_shares', 'etf_horizon_conflict_holdings_tonnes'}
    assert result['observations']['rates_price_response']['actual_direction'] == 'BEARISH'
    assert result['observations']['rates_price_response']['expected_direction'] == 'BULLISH'
    assert all(chain['causal_effect_identified'] is False for chain in result['chains'])
    assert all(chain['execution_trigger_confirmed'] is False for chain in result['chains'])
    assert all(chain['competing_explanation'] and chain['next_observation'] and chain['falsification']
               for chain in result['chains'])


@pytest.mark.parametrize('changes', [
    {'previous_date': '2026-10-19'}, {'observation_date': '2026-10-23'},
    {'lineage_status': 'missing_or_future_source'}, {'source_refs': []},
    {'status': 'stale'}, {'change': float('nan')}, {'change': True},
    {'unit': 'bp'}, {'change_unit': 'bp'},
])
def test_bad_rate_window_or_lineage_cannot_generate_divergence(changes):
    data = snapshot()
    data['daily_research']['passport'][1].update(changes)
    result = forward(data)
    assert result['observations']['rates_price_response']['status'] == 'unavailable'
    assert not {'real_rate_price_divergence', 'joint_macro_price_divergence', 'policy_cost_split'} & {q['id'] for q in result['research_agenda']}
    assert 'real_rate_channel' in result['chains'][0]['missing_links']


@pytest.mark.parametrize('changes', [
    {'previous_date': '2026-10-19'}, {'daily_change': float('inf')}, {'daily_change': True},
])
def test_price_requires_its_own_finite_matching_window(changes):
    data = snapshot()
    data['technical']['data'].update(changes)
    result = forward(data)
    assert result['observations']['rates_price_response']['status'] == 'unavailable'
    assert not {'real_rate_price_divergence', 'joint_macro_price_divergence'} & {q['id'] for q in result['research_agenda']}


def test_policy_quote_does_not_close_dollar_or_price_links(monkeypatch):
    import apps.features.research.macro_causal as module
    monkeypatch.setattr(module, 'build_policy_path', lambda *a, **k: {'status': 'available'})
    data = snapshot()
    data['daily_research']['passport'][-1].update(previous_date='2026-10-15', observation_date='2026-10-16')
    data['daily_research']['passport'].append({
        **data['daily_research']['passport'][-1], 'symbol': 'DXY',
        'previous_date': '2026-10-20', 'observation_date': '2026-10-21',
    })
    data.pop('technical')
    result = build_macro_causal(data)
    missing = result['forward_reasoning']['chains'][0]['missing_links']
    assert 'policy_distribution' not in missing
    assert 'dollar_response' in missing and 'gold_response' in missing
    assert result['transmission_chains'][0]['missing_links'] == missing


@pytest.mark.parametrize('real,usd,gold,condition,divergence', [
    (-.01, -.1, -.5, 'JOINT_RELIEF', 'NEGATIVE_QUALITATIVE_DIVERGENCE'),
    (.01, .1, .5, 'JOINT_PRESSURE', 'POSITIVE_QUALITATIVE_DIVERGENCE'),
    (-.01, -.1, .5, 'JOINT_RELIEF', 'NOT_CONFIRMED'),
    (.01, .1, -.5, 'JOINT_PRESSURE', 'NOT_CONFIRMED'),
    (-.01, .1, -.5, 'OFFSET_OR_FLAT_CHANNELS', 'NOT_CONFIRMED'),
    (.01, -.1, .5, 'OFFSET_OR_FLAT_CHANNELS', 'NOT_CONFIRMED'),
    (0, .1, .5, 'OFFSET_OR_FLAT_CHANNELS', 'NOT_CONFIRMED'),
    (.01, 0, .5, 'OFFSET_OR_FLAT_CHANNELS', 'NOT_CONFIRMED'),
    (.01, .1, 0, 'JOINT_PRESSURE', 'NOT_CONFIRMED'),
])
def test_joint_response_distinguishes_direction_agreement_offset_and_flat(real, usd, gold, condition, divergence):
    data = snapshot()
    data['daily_research']['passport'][1]['change'] = real
    data['daily_research']['passport'][2]['change'] = .01 - real
    data['daily_research']['passport'][-1]['change'] = usd
    data['technical']['data']['daily_change'] = gold
    before = deepcopy(data)
    causal = build_macro_causal(data)
    assert data == before
    response = causal['engines']['response']['joint_channel_check']
    assert response == causal['forward_reasoning']['observations']['joint_macro_price_response']
    assert response['status'] == 'observed'
    assert response['condition'] == condition
    assert response['divergence'] == divergence
    assert response['from'] == '2026-10-20' and response['to'] == '2026-10-21'
    assert response['real_yield_change_bp'] == real * 100
    assert response['source_refs'] and response['missing_links'] == []
    assert response['expected_return_pct'] is response['residual_return_pct'] is None
    assert response['causal_effect_identified'] is response['persistence_confirmed'] is False
    agenda = {item['id'] for item in causal['forward_reasoning']['research_agenda']}
    assert ('joint_macro_price_divergence' in agenda) == (divergence != 'NOT_CONFIRMED')
    if condition == 'OFFSET_OR_FLAT_CHANNELS':
        assert response['expected_direction'] == 'UNIDENTIFIED'


@pytest.mark.parametrize('changes', [
    {'previous_date': '2026-10-15', 'observation_date': '2026-10-16'},
    {'status': 'stale'}, {'lineage_status': 'missing_or_future_source'}, {'source_refs': []},
    {'change': float('nan')}, {'change': True}, {'value': float('inf')}, {'unit': '%'},
    {'change_unit': '%'},
    {'observation_date': '2026-10-23'}, {'previous_date': None},
])
def test_bad_broad_dollar_blocks_joint_not_real_rate_channel(changes):
    data = snapshot()
    data['daily_research']['passport'][-1].update(changes)
    result = forward(data)
    joint = result['observations']['joint_macro_price_response']
    assert joint['status'] == 'unavailable'
    assert joint['source_refs'] == []
    assert 'same_window_verified_broad_dollar' in joint['missing_links']
    assert result['observations']['rates_price_response']['status'] == 'observed'
    ids = {q['id'] for q in result['research_agenda']}
    assert 'real_rate_price_divergence' in ids and 'joint_macro_price_divergence' not in ids


def test_dxy_is_not_a_replacement_for_missing_official_broad_dollar():
    data = snapshot()
    data['daily_research']['passport'][-1]['symbol'] = 'DXY'
    joint = forward(data)['observations']['joint_macro_price_response']
    assert joint['status'] == 'unavailable'
    assert 'same_window_verified_broad_dollar' in joint['missing_links']


def test_conflicting_duplicate_rate_or_dollar_cannot_create_joint_claim():
    for index in (1, -1):
        data = snapshot()
        row = deepcopy(data['daily_research']['passport'][index])
        row['change'] *= -1
        data['daily_research']['passport'].extend([row, deepcopy(data['daily_research']['passport'][index])])
        result = forward(data)
        assert result['observations']['joint_macro_price_response']['status'] == 'unavailable'
        assert 'joint_macro_price_divergence' not in {q['id'] for q in result['research_agenda']}


def test_tenor_conflict_generates_a_research_question_not_reverse_confirmation():
    from tests.features.macro.test_treasury_turning import yield_row
    data = snapshot()
    data['daily_research']['passport'][0] = yield_row()
    causal = build_macro_causal(data)
    tenor = causal['engines']['turning_point']['tenors']['US10Y']
    assert tenor['turn_hypothesis'] == 'possible_yield_bottom_not_confirmed'
    assert tenor['turn_confirmed'] is False
    ids = {q['id'] for q in causal['forward_reasoning']['research_agenda']}
    assert 'tenor_horizon_conflict_US10Y' in ids
    assert 'tenor_horizon_conflict_US02Y' not in ids


def test_etf_windows_remain_separate_with_single_fund_scope():
    etf = forward(snapshot())['observations']['etf']
    assert etf['scope'] == 'single_fund_not_global_flow'
    assert etf['daily']['shares'] == {
        'status': 'observed', 'from': '2026-10-20', 'to': '2026-10-21',
        'previous': 371800000, 'current': 370900000, 'change': -900000,
    }
    assert etf['weekly']['shares']['from'] == '2026-10-14'
    assert etf['weekly']['shares']['change'] == 1200000


@pytest.mark.parametrize('changes', [
    {'shares_previous_reported_on': None}, {'shares_reported_on': '2026-10-23'},
    {'shares_delta': -800000}, {'shares_previous_value': None}, {'source_refs': []},
    {'shares_previous_value': float('inf')},
])
def test_incomplete_or_conflicting_etf_endpoints_do_not_create_horizon_claim(changes):
    data = snapshot()
    data['daily_research']['official_etf'].update(changes)
    assert 'etf_horizon_conflict_shares' not in {q['id'] for q in forward(data)['research_agenda']}


def test_cftc_without_exact_price_window_remains_unconfirmed():
    from tests.features.research.test_flows import _snapshot
    data = _snapshot(notes_dates=['2026-09-02', '2026-09-08'])
    result = forward(data)
    assert result['observations']['cftc']['combined']['status'] == 'unconfirmed'
    assert 'cftc_price_position_window' in result['chains'][1]['missing_links']
    assert result['observations']['cftc']['combined']['source_refs']


def test_cme_missing_participation_and_future_snapshot_are_not_confirmations():
    data = snapshot()
    data['options'] = {'status': 'available', 'data': {
        'trade_date': '2026-10-21', 'selected_source_refs': [{'source': 'cme', 'report_date': '2026-10-21'}],
    }}
    result = forward(data)
    assert result['observations']['cme']['status'] == 'observed_structure'
    assert result['observations']['cme']['dealer_position_unknown'] is True
    assert 'expiry_call_put_participation' in result['chains'][2]['missing_links']
    assert 'spot_basis_and_closed_bar_confirmation' in result['chains'][2]['missing_links']
    data['options']['data']['trade_date'] = '2026-10-23'
    assert forward(data)['observations']['cme']['status'] == 'unavailable'
