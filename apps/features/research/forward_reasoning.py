"""Evidence-bound questions for forward inference, not another signal engine.

The existing macro graph, flow diagnostics and CME features own the calculations.
This projection exposes observed steps and broken links to the research planner,
coordinator and reviewer. An observed relationship never establishes causality.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from math import isfinite

from apps.features.research.flows import build_flow_diagnostics


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _date(value):
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _cutoff(snapshot):
    try:
        value = datetime.fromisoformat(snapshot.get('snapshot_time', '').replace('Z', '+00:00'))
        return value.date() if value.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def _dated_pair(start, end, cutoff):
    start, end = _date(start), _date(end)
    return bool(cutoff and start and end and start < end <= cutoff)


def _observation(row, cutoff, *, window=None, unit=None):
    valid = (row.get('status') == 'fresh' and row.get('source_refs')
             and row.get('lineage_status') == 'verified' and _number(row.get('value'))
             and _number(row.get('change'))
             and _dated_pair(row.get('previous_date'), row.get('observation_date'), cutoff))
    if window is not None:
        valid = valid and (row.get('previous_date'), row.get('observation_date')) == window
    if unit is not None:
        valid = valid and row.get('unit') == unit and row.get('change_unit', unit) == unit
    return {
        'status': 'observed' if valid else 'unavailable',
        'symbol': row.get('symbol'), 'from': row.get('previous_date'),
        'to': row.get('observation_date'),
        'value': row.get('value') if valid else None,
        'change': row.get('change') if valid else None, 'unit': row.get('unit'),
        'source_refs': deepcopy(row.get('source_refs', [])) if valid else [],
        'reason': None if valid else 'missing_unverified_or_nonmatching_observation_window',
    }


def _joint_response(*, rates, rates_ok, dollar, technical, response_ok, window):
    valid = bool(rates_ok and dollar['status'] == 'observed' and response_ok)
    expected, actual, divergence = 'UNAVAILABLE', 'UNAVAILABLE', 'NOT_CONFIRMED'
    condition = 'UNAVAILABLE'
    if valid:
        real, usd, gold = rates['real_bp'], dollar['change'], technical['daily_change']
        actual = 'BULLISH' if gold > 0 else 'BEARISH' if gold < 0 else 'NEUTRAL'
        if real > 0 and usd > 0:
            condition, expected = 'JOINT_PRESSURE', 'BEARISH'
        elif real < 0 and usd < 0:
            condition, expected = 'JOINT_RELIEF', 'BULLISH'
        else:
            condition, expected = 'OFFSET_OR_FLAT_CHANNELS', 'UNIDENTIFIED'
        if (expected, actual) == ('BEARISH', 'BULLISH'):
            divergence = 'POSITIVE_QUALITATIVE_DIVERGENCE'
        elif (expected, actual) == ('BULLISH', 'BEARISH'):
            divergence = 'NEGATIVE_QUALITATIVE_DIVERGENCE'
    return {
        'status': 'observed' if valid else 'unavailable', 'from': window[0], 'to': window[1],
        'condition': condition, 'expected_direction': expected, 'actual_direction': actual,
        'divergence': divergence,
        'real_yield_change_bp': rates['real_bp'] if valid else None,
        'broad_dollar_change_points': dollar['change'] if valid else None,
        'gold_change_usd_per_oz': technical['daily_change'] if valid else None,
        'source_refs': (deepcopy(rates['source_refs'] + dollar['source_refs'] + technical['source_refs'])
                        if valid else []),
        'missing_links': ([] if valid else [
            name for name, present in (
                ('same_window_verified_real_rate_decomposition', rates_ok),
                ('same_window_verified_broad_dollar', dollar['status'] == 'observed'),
                ('same_window_gold_response', response_ok),
            ) if not present
        ]),
        'scope': 'same_window_real_rate_and_broad_dollar_qualitative_check_not_complete_gold_return_model',
        'expected_return_pct': None, 'residual_return_pct': None, 'persistence_confirmed': False,
        'causal_effect_identified': False, 'execution_trigger_confirmed': False,
        'rule': 'Only jointly aligned nonzero rate/USD directions define pressure or relief; offset/flat is not a factor vote. No fitted return, significance or unknown buyer attribution.',
    }


def _step(name, observed, evidence_path, missing_reason):
    research_path = {
        'cme_options': 'domain_evidence.options',
        'cme_options.oi_participation': 'domain_evidence.options.oi_participation',
        # Deterministic PA is not yet present in the pre-freeze planner input.
        'price_action': None,
    }.get(evidence_path, evidence_path)
    return {'id': name, 'status': 'observed' if observed else 'unverified',
            'evidence_path': evidence_path, 'research_evidence_path': research_path,
            'reason': None if observed else missing_reason}


def _chain(name, steps, *, hypothesis, alternative, next_test, falsifier):
    return {
        'id': name, 'status': 'partial' if any(s['status'] == 'observed' for s in steps) else 'unavailable',
        'steps': steps, 'missing_links': [s['id'] for s in steps if s['status'] != 'observed'],
        'hypothesis': hypothesis, 'competing_explanation': alternative,
        'next_observation': next_test, 'falsification': falsifier,
        'causal_effect_identified': False, 'execution_trigger_confirmed': False,
    }


def build_forward_reasoning(snapshot, causal):
    """Expose source-bound observations and conditional tests without mutation.

    Evidence paths use final input coordinates; research_evidence_path resolves
    the planner's domain layout (None means not provided at that stage). Observed nodes
    are facts or existing computations, never a claim that the connecting arrow
    has been identified. Unavailable links remain open even when other steps work.
    """
    cutoff = _cutoff(snapshot)
    daily = snapshot.get('daily_research') or {}
    rows = {}
    for row in daily.get('passport', []):
        if isinstance(row, dict) and row.get('symbol'):
            symbol = row['symbol']
            rows[symbol] = row if symbol not in rows or rows[symbol] == row else {}
    engines = causal.get('engines') or {}
    rates = (engines.get('treasury') or {}).get('windows', {}).get('1d', {})
    rate_window = (rates.get('from'), rates.get('to'))
    rates_ok = (rates.get('status') == 'available' and rates.get('source_refs')
                and _number(rates.get('real_bp'))
                and _dated_pair(*rate_window, cutoff)
                and all(_observation(rows.get(symbol, {}), cutoff, window=rate_window, unit='%')['status'] == 'observed'
                        for symbol in ('US10Y', 'REAL10Y', 'BREAKEVEN_10Y')))
    window = (rates.get('from'), rates.get('to')) if rates_ok else (None, None)
    dollar = _observation(rows.get('BROAD_DOLLAR', {}), cutoff, window=window, unit='index')
    short = _observation(rows.get('US02Y', {}), cutoff, window=window, unit='%')
    response = (engines.get('response') or {}).get('channel_check') or {}
    technical = (snapshot.get('technical') or {}).get('data') or {}
    response_ok = bool(rates_ok and response.get('window_aligned')
                       and response.get('actual_direction') in {'BULLISH', 'BEARISH', 'NEUTRAL'}
                       and response.get('source_refs')
                       and (snapshot.get('technical') or {}).get('status') == 'available'
                       and _number(technical.get('daily_change'))
                       and (technical.get('previous_date'), technical.get('as_of')) == window)
    observations = {
        'short_rate': short, 'broad_dollar': dollar,
        'joint_macro_price_response': _joint_response(
            rates=rates, rates_ok=rates_ok, dollar=dollar, technical=technical,
            response_ok=response_ok, window=window),
        'rates_price_response': {
            'status': 'observed' if response_ok else 'unavailable',
            'from': window[0], 'to': window[1],
            'expected_direction': response.get('expected_direction') if response_ok else 'UNAVAILABLE',
            'actual_direction': response.get('actual_direction') if response_ok else 'UNAVAILABLE',
            'divergence': response.get('divergence') if response_ok else 'NOT_CONFIRMED',
            'source_refs': deepcopy(response.get('source_refs', [])) if response_ok else [],
            'scope': 'real_rate_channel_only_not_a_fitted_return_or_causal_model',
        },
    }
    policy = engines.get('policy') or {}
    steps = [
        _step('policy_distribution', policy.get('status') == 'available',
              'macro_causal.engines.policy', 'verified_market_policy_distribution_missing'),
        _step('short_rate_response', short['status'] == 'observed',
              'macro_causal.forward_reasoning.observations.short_rate', 'same_window_2y_change_missing'),
        _step('real_rate_channel', bool(rates_ok), 'macro_causal.engines.treasury.windows.1d',
              'same_window_real_nominal_breakeven_decomposition_missing'),
        _step('dollar_response', dollar['status'] == 'observed',
              'macro_causal.forward_reasoning.observations.broad_dollar', 'same_window_broad_dollar_missing'),
        _step('gold_response', response_ok, 'macro_causal.engines.response.channel_check',
              'same_window_gold_response_missing'),
    ]
    chains = [_chain('policy_to_gold', steps,
        hypothesis='宏观数据经政策定价、实际利率和美元影响黄金；逐环验证，不把暂停等同持续宽松。',
        alternative='政策、期限溢价、美元或资金承接可能相互抵消；名义利率上涨不等于实际利率上涨。',
        next_test='先补最能区分竞争解释的缺失环节，再检查同一窗口黄金是否接受实际利率与美元变化。',
        falsifier='同窗实际利率、美元或黄金方向不支持所提机制时，撤回该传导解释；异步数据只能作为背景。')]

    flows = build_flow_diagnostics(snapshot)
    raw_etf = daily.get('official_etf') or {}
    etf = flows['etf']
    etf_windows = {}
    for cadence, prefix in (('daily', 'previous'), ('weekly', 'weekly_anchor')):
        metrics = {}
        for name, field, current_key, date_key in (
            ('shares', 'shares', 'shares_outstanding', 'shares_reported_on'),
            ('holdings_tonnes', 'gold_holdings_tonnes', 'gold_holdings_tonnes', 'gold_holdings_tonnes_reported_on'),
        ):
            start, end = raw_etf.get(f'{field}_{prefix}_reported_on' if cadence == 'daily'
                                     else f'{field}_weekly_anchor_date'), raw_etf.get(date_key)
            previous, current = raw_etf.get(f'{field}_{prefix}_value'), raw_etf.get(current_key)
            delta = etf[cadence].get(name)
            valid = (etf['status'] == 'available' and etf['lineage_status'] == 'verified'
                     and _dated_pair(start, end, cutoff) and all(_number(v) for v in (previous, current, delta))
                     and abs(current - previous - delta) < 1e-5)
            metrics[name] = {'status': 'observed' if valid else 'unavailable', 'from': start, 'to': end,
                             'previous': previous if valid else None, 'current': current if valid else None,
                             'change': delta if valid else None}
        etf_windows[cadence] = metrics
    observations['etf'] = {'fund': 'GLD', 'scope': 'single_fund_not_global_flow', **etf_windows,
                           'source_refs': deepcopy(etf['source_refs'])}
    cot = {name: {'status': report['classification_status'], 'classification': report['classification'],
                  'from': report['previous_report_date'], 'to': report['report_date'],
                  'window_status': report['window']['status'],
                  'source_refs': deepcopy(report['source_refs'] + report['window']['source_refs'])}
           for name, report in flows['reports'].items()}
    observations['cftc'] = cot
    etf_ok = any(m['status'] == 'observed' for window_metrics in etf_windows.values() for m in window_metrics.values())
    cot_ok = any(report['status'] == 'confirmed' for report in cot.values())
    chains.append(_chain('funds_to_gold', [
        _step('etf_shares_or_holdings', etf_ok, 'macro_causal.forward_reasoning.observations.etf',
              'dated_source_backed_etf_endpoints_missing'),
        _step('cftc_price_position_window', cot_ok, 'macro_causal.forward_reasoning.observations.cftc',
              'accepted_cftc_and_exact_price_window_missing'),
    ], hypothesis='分开检查ETF申赎、期货仓位和各自价格窗口，检验配置承接与短线去杠杆。',
        alternative='单日减持可与周度增持并存；净多下降可能来自减多或增空，不能合并成今日全球资金流。',
        next_test='分别重验各基金同源份额/吨数端点，以及CFTC同报告窗口long、short和OI与价格。',
        falsifier='基金方向分化、日周冲突或价格窗口不匹配时，撤回一致增配/全面撤退判断。'))

    options = snapshot.get('options') or {}
    data = options.get('data') or {}
    source = data.get('data_source') or {}
    option_day = data.get('trade_date') or source.get('report_date')
    refs = data.get('selected_source_refs') or data.get('source_refs') or source.get('source_refs') or []
    option_valid = bool(options.get('status') == 'available' and refs and cutoff
                        and _date(option_day) and _date(option_day) <= cutoff)
    participation = data.get('oi_participation') or {}
    participation_ok = bool(option_valid and participation.get('status') == 'available'
                            and participation.get('trade_date') == option_day and participation.get('by_expiry'))
    observations['cme'] = {
        'status': 'observed_structure' if option_valid else 'unavailable', 'trade_date': option_day,
        'coordinate': 'GC_futures_not_XAUUSD', 'dealer_position_unknown': True,
        'oi_participation_available': participation_ok,
        'scope': 'dated_structure_not_intraday_confirmation',
        'source_refs': deepcopy(refs) if option_valid else [],
    }
    chains.append(_chain('options_to_price', [
        _step('dated_cme_structure', option_valid, 'cme_options', 'dated_source_backed_cme_snapshot_missing'),
        _step('expiry_call_put_participation', participation_ok, 'cme_options.oi_participation',
              'per_expiry_call_put_oi_and_change_missing'),
        _step('spot_basis_and_closed_bar_confirmation', False, 'price_action',
              'must_independently_verify_basis_and_price_confirmation_not_inferred_from_oi'),
    ], hypothesis='先分到期月和Call/Put看参与度，再看定价与公开OI代理结构，最后独立验证价格是否响应。',
        alternative='Call增仓可能是买入、卖出或组合腿；负GEX代理和持仓集中不识别真实dealer方向或突破因果。',
        next_test='比较近远月OI/ΔOI及来源覆盖，核验模型F/IV/T与GC坐标，再检查合格4H/1H/15m价格结构。',
        falsifier='无已核验基差不得把GC墙搬成现货位；无价格确认不得把增仓、代理零轴或Block/PNT当已触发信号。'))

    agenda = []
    if response_ok and response.get('divergence') == 'MACRO_PRICE_DIVERGENCE':
        agenda.append({'id': 'real_rate_price_divergence', 'question': '黄金为何没有接受同窗实际利率信号（仅实际利率渠道）？',
                       'evidence_path': 'macro_causal.forward_reasoning.observations.rates_price_response',
                       'next_test': '比较同窗美元、基金和仓位的替代机制；未知需求不能直接命名为央行或机构买盘。'})
    joint = observations['joint_macro_price_response']
    if joint['status'] == 'observed' and joint['divergence'] != 'NOT_CONFIRMED':
        agenda.append({'id': 'joint_macro_price_divergence', 'question': '同窗实际利率和广义美元同向，黄金为何仍反向？',
                       'evidence_path': 'macro_causal.engines.response.joint_channel_check',
                       'next_test': '先检验后续同窗响应是否持续，再用来源明确的资金/避险证据比较解释；定性背离不能写成拟合残差或未知买家。'})
    if rates_ok and short['status'] == 'observed' and rates['real_bp'] * short['change'] < 0:
        agenda.append({'id': 'policy_cost_split', 'question': '短端政策压力与实际持金成本为何方向不同？',
                       'evidence_path': 'macro_causal.engines.treasury.windows.1d',
                       'next_test': '拆开近期会议、后续政策路径与实际利率/通胀补偿，不用一个利好或利空标签合并。'})
    for symbol, tenor in (engines.get('turning_point') or {}).get('tenors', {}).items():
        if tenor.get('turn_hypothesis'):
            agenda.append({'id': 'tenor_horizon_conflict_' + symbol,
                           'question': f'{symbol}日变动与周度方向相反，是原趋势中的波动还是拐点观察线索？',
                           'evidence_path': 'macro_causal.engines.turning_point.tenors.' + symbol,
                           'next_test': '先补该期限原结构、失效位与后续收盘历史，再验政策/实际利率或拍卖供给机制；不把日周反向直接升级为反转。'})
    for metric in ('shares', 'holdings_tonnes'):
        a, b = etf_windows['daily'][metric], etf_windows['weekly'][metric]
        if a['status'] == b['status'] == 'observed' and a['change'] * b['change'] < 0:
            agenda.append({'id': 'etf_horizon_conflict_' + metric,
                           'question': '单日ETF方向与周度方向相反，边际减持是否改变配置趋势？',
                           'evidence_path': 'macro_causal.forward_reasoning.observations.etf',
                           'next_test': '保持两个起止窗口，检查后续连续份额与吨数；不从单日外推长期或全球方向。'})
    return {
        'schema_version': 'gold_forward_reasoning.v1', 'as_of': snapshot.get('snapshot_time'),
        'observations': observations, 'chains': chains, 'research_agenda': agenda,
        'authority': 'research_questions_only_not_facts_or_trade_permission',
        'evidence_path_policy': 'evidence_path resolves in synthesis; use research_evidence_path during planning; null means not provided at that stage.',
        'selection_policy': 'Select the question with highest decision value; do not fill every chain or invent a dominant driver.',
        'forward_rule': 'For the selected hypothesis state observed links, missing links, next observable response, competing explanation and falsification over an explicit horizon.',
    }
