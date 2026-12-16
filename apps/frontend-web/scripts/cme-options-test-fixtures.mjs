// This fixture is already materialized. It never derives business prose from raw rows.
export function cmeOverviewFixture(text = '后台预生成综合判断') {
  const row = { label: '后台展示项目', value: '后台预生成数值', detail: '后台预生成解释', tone: 'important' };
  const view = { primary_summary: { label: '后台摘要', text }, risk_notices: ['后台风险：部分字段未提供'],
    level_cards: [row], value_rows: [row], report_highlights: [row], analyst_readout: [row],
    report_basis: { summary: '后台CME报告口径', detail: '黄金期货（GC）报告坐标' },
    analysis_range: { min: 3900, max: 4100, source: '后台区间口径' }, near_expiry: null, distribution_expiry: null };
  return { aggregate: view, by_expiry: { OCT26: structuredClone(view), DEC26: structuredClone(view) } };
}

// Synthetic responses only. No market or trading meaning.
export function cmeFixture(complete = false, date = '2026-10-13') {
  return {
    trade_date: date, run_id: `synthetic-${date}`, snapshot_id: `synthetic-${date}`,
    has_data: true,
    // These values represent a stored server projection, not browser derivation.
    presentation: { version: 'cme-presentation.v2', overview: cmeOverviewFixture(),
      open_interest: { call: complete ? 120 : null, put: 80, partial: !complete, scope: 'analysis_range' },
      directional_walls: {
        CALL: { strike: complete ? 4100 : 4050, wallScore: complete ? 2.5 : 0, oi: complete ? 120 : 0,
          deltaOi: complete ? -12 : 0, pnt: null, distancePct: null, gexValue: null, expiry: null, source: 'wall_scores' },
        PUT: { strike: 3900, wallScore: 1.25, oi: 80, deltaOi: 15, pnt: 1.5,
          distancePct: null, gexValue: null, expiry: null, source: 'wall_scores' },
      },
      pin_wall: { strike: 3900, wall_type: 'Put Wall', side: 'PUT', oi: 80, delta_oi: 15, wall_score: 1.25, pnt: 1.5 },
      nearest_support: { strike: 3900, wall_score: 0, distance_pct: -2.5 },
      nearest_resistance: { strike: 4100, wall_score: complete ? 2.5 : null, distance_pct: complete ? 2.5 : null },
      analysis_range: { min: 3900, max: 4100, source: 'synthetic' },
      report_price_gamma_relation: 'at', by_expiry: {},
    },
    data_source: { product: 'OG', status: complete ? 'FINAL' : 'PRELIM', expiries: ['OCT26', 'DEC26'], row_count: 3,
      report_date: date, input_snapshot_ids: [`synthetic-${date}`] },
    parameters: { report_p0: 4000, p0: 4000, used_real_gex: true, model: 'black-76' },
    wall_scores: [
      { strike: 4100, side: 'CALL', wall_type: 'Call Wall', ...(complete ? { oi: 120, wall_score: 2.5 } : {}), delta_oi: -12, pnt: null },
      { strike: 4050, side: 'CALL', wall_type: 'Call Wall', oi: 0, wall_score: 0, delta_oi: 0, pnt: 0 },
      { strike: 3900, side: 'PUT', wall_type: 'Put Wall', oi: 80, wall_score: 1.25, delta_oi: 15, pnt: 1.5 },
    ],
    support_resistance: { resistance: [{ strike: 4100, wall_score: complete ? 2.5 : null, distance_pct: complete ? 2.5 : null }],
      support: [{ strike: 3900, wall_score: 0, distance_pct: -2.5 }] },
    gex: { netgex_aggregate: { net_gex: -150, net_gex_direction: 'negative', gamma_zero: { price: 4000, method: 'synthetic' } },
      by_expiry: {
        OCT26: { gex_top: [
          { strike: 4100, call_gex: complete ? 150 : null, put_gex: -20, net_gex: complete ? 130 : null, total_gex: complete ? 170 : null },
          { strike: 4050, call_gex: 0, put_gex: 0, net_gex: 0, total_gex: 0 },
          { strike: 3900, call_gex: 40, put_gex: -80, net_gex: -40, total_gex: 120 },
        ], summary: { call_gex: complete ? 190 : null, put_gex: -100, net_gex: -150, total_gex: complete ? 290 : null }, iv_skew: {} },
        DEC26: { gex_top: [{ strike: 4200, call_gex: 500, put_gex: -200, net_gex: 300, total_gex: 700 }],
          summary: { call_gex: 500, put_gex: -200, net_gex: 300, total_gex: 700 }, iv_skew: {} },
      } },
    data_quality: { warnings: ['隔离合成响应：不代表真实市场；部分字段未提供。'], categories: { invalid: 1 } },
    source_trace: [{ name: '隔离合成响应', trade_date: date, snapshot_id: `synthetic-${date}`, source_ref: 'synthetic-only', status: 'warn' }],
  };
}
