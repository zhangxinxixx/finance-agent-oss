import assert from 'node:assert/strict';
import { loader, React, renderToStaticMarkup, cases } from './strategy-test-harness.mjs';
import { cmeFixture, cmeOverviewFixture } from './cme-options-test-fixtures.mjs';
async function model(raw = cmeFixture()) {
  return loader({ '@/adapters/apiClient': { fetchJson: async () => structuredClone(raw) } })('@/adapters/cmeOptions').fetchCMEOptionsData();
}
const load = loader();
const fmt = load('@/components/cme-options/cmeOptionsFormat');
const parts = load('@/components/cme-options/OptionsWallTableParts');
const gamma = load('@/components/cme-options/CMEOptionsGammaPanels');
const ladder = load('@/components/cme-options/PriceLadderLevels');
const markup = (component, props) => renderToStaticMarkup(React.createElement(component, props));
const loadTabs = loader({
  '../../hooks/useCMEOptionsChain': { useCMEOptionsChain: () => ({ chainData: null, chainLoading: false }) },
});
const { CMEV338StructureTab, CMEV338ChainTab, CMEV338GexTab } = loadTabs('@/components/cme-options/CMEV338ChainTabs');
const tabActions = { onSelectExpiry() {}, onNavigateTab() {} };
const readDecision = raw => loader({
  '@/adapters/apiClient': { fetchJson: async () => ({ schema_version: 'cme_options_decision.v1', ...raw }) },
})('@/adapters/cmeOptions').fetchCMEOptionsDecision();
await cases([
  ['structure-plot-keeps-missing-side-as-gap-and-observed-zero-as-point', async () => {
    const snapshot = await model();
    const decision = await readDecision({
      large_oi_levels: [
        { expiry: 'OCT26', strike: 3990, call_oi: 120, put_oi: 0 },
        { expiry: 'OCT26', strike: 4000, call_oi: 100, put_oi: null },
        { expiry: 'OCT26', strike: 4010, call_oi: 90, put_oi: 24 },
      ],
    });
    const html = markup(CMEV338StructureTab, { snapshot, decision, selectedExpiry: 'OCT26', ...tabActions });
    const svg = html.match(/<svg[^>]+aria-label="行权价张 \(OI\)分布图"[^>]*>[\s\S]*?<\/svg>/)[0];
    assert.match(svg, /行权价 4000 · 看跌 OI 暂缺 · 看涨 OI 100 张/);
    assert.match(svg, /行权价 3990 · 看跌 OI 0 张 · 看涨 OI 120 张/);
    assert.equal([...svg.matchAll(/<circle[^>]*fill="var\(--cme-put\)"/g)].length, 2);
    assert.equal([...svg.matchAll(/<circle[^>]*fill="var\(--cme-call\)"/g)].length, 3);
    assert.doesNotMatch(svg, /<polyline[^>]*stroke="var\(--cme-put\)"/, 'Put OI line must break across missing strike');
    assert.match(html, /<td data-option-side="PUT">0<\/td>/);
    assert.doesNotMatch(html, /<td data-option-side="PUT">—<\/td>/);
  }],
  ['research-expiry-count-excludes-previous-only-and-chain-only-months', async () => {
    const raw = cmeFixture();
    raw.data_source.expiries = ['JAN27', 'DEC26'];
    raw.active_expiries = ['DEC26', 'JAN27', 'FEB27'];
    const snapshot = await model(raw);
    const decision = await readDecision({
      oi_by_expiry: [
        { expiry: 'NOV26', total: { previous: 35, current: 0 } },
        { expiry: 'DEC26', total: { current: 120 } },
        { expiry: 'JAN27', total: { current: 70 } },
      ],
    });
    const html = markup(CMEV338StructureTab, { snapshot, decision, ...tabActions });
    assert.match(html, /研究合计 · 2 个到期月/);
    assert.match(html, /DEC26 \/ JAN27 · 单位为张/);
  }],
  ['selected-expiry-without-chain-rows-cannot-borrow-another-month', async () => {
    const raw = cmeFixture();
    raw.data_source.expiries = ['OCT26', 'NOV26'];
    raw.active_expiries = ['OCT26', 'NOV26'];
    raw.wall_scores = [{ expiry: 'OCT26', strike: 3990, oi: 200 }];
    const snapshot = await model(raw);
    const decision = await readDecision({
      oi_summary: { call: { current: 79876 } },
      oi_by_expiry: [{ expiry: 'OCT26', call: { current: 79876 } }],
      large_oi_levels: [{ expiry: 'OCT26', strike: 3990, call_oi: 200 }],
    });
    const props = { snapshot, decision, selectedExpiry: 'NOV26', ...tabActions };
    assert.match(markup(CMEV338StructureTab, { ...props, selectedExpiry: 'OCT26' }), /看涨 OI 200 张/);
    const structure = markup(CMEV338StructureTab, props);
    assert.match(structure, /<button[^>]*class="active"[^>]*>[^<]*NOV26）<\/button>/);
    assert.match(structure, />0 个已观测行权价</);
    assert.match(structure, /看涨 OI<\/span><strong>—<\/strong>/);
    assert.doesNotMatch(structure, /行权价张 \(OI\)分布图|GC黄金期货行权价OI分布|79,876|>3,990</);
    const chain = markup(CMEV338ChainTab, props);
    assert.match(chain, /NOV26）无符合筛选条件的行权价记录/);
    assert.doesNotMatch(chain, />3,990</);
  }],
  ['aggregate-gex-contract-distinguishes-missing-zero-and-offsetting-expiries', async () => {
    for (const [second, total, direction] of [[null, null, null], [0, 5, 'positive'], [-5, 0, 'neutral']]) {
      const raw = cmeFixture();
      raw.active_expiries = ['OCT26', 'DEC26'];
      raw.gex.netgex_aggregate = {
        net_gex: total, net_gex_direction: direction ?? 'positive',
        ...(total === null ? { gamma_zero: { price: 4200, method: 'legacy_grid' } } : {}),
      };
      raw.gex.by_expiry.OCT26.summary = { net_gex: 5 };
      raw.gex.by_expiry.DEC26.summary = { net_gex: second };
      const snapshot = await model(raw);
      assert.equal(snapshot.gex.netgex_aggregate.net_gex, total);
      assert.equal(snapshot.gex.netgex_aggregate.net_gex_direction, direction);
      assert.equal(snapshot.gex.by_expiry.OCT26.summary.net_gex, 5);
      assert.equal(snapshot.gex.by_expiry.DEC26.summary.net_gex, second);
      const decision = await readDecision(total === null ? {
        gamma_summary: {
          net_gex: 42, gamma_zero: 4200, regime: 'positive_gamma', method: 'legacy_grid',
          flip_band: { lower: 4190, upper: 4210, step: 20 },
        },
        gamma_profile: { price_grid: [4150, 4250], net_gex_values: [-5, 5] },
      } : { gamma_summary: { net_gex: total, regime: 'unavailable', gamma_zero: null } });
      const html = markup(CMEV338GexTab, { snapshot, decision, ...tabActions });
      assert.match(html, new RegExp(`合并净 GEX</span><strong[^>]*>${total ?? '暂缺'}</strong>`));
      assert.match(html, />OCT26<\/th><th[^>]*>DEC26<\/th>/);
      const netRow = html.match(/<td>净 GEX<\/td><td[^>]*>([^<]+)<\/td><td[^>]*>([^<]+)<\/td>/);
      assert.deepEqual(netRow?.slice(1), ['+5', String(second ?? '—')]);
      const regime = html.match(/Gamma 机制<\/span><strong>([^<]+)<\/strong>/)[1];
      assert.equal(regime, '机制未判定');
      assert.doesNotMatch(html, /正 Gamma（波动受抑）|中性 Gamma/);
      if (total === null) {
        assert.match(html, /Gamma Zero<\/span><strong>—<\/strong>/);
        assert.match(html, /翻转区间<\/span><strong>—<\/strong>/);
        assert.match(html, /跨月 GEX 曲线暂不可用/);
        assert.doesNotMatch(html, /4,200|4,190|GC黄金期货净GEX曲线|legacy_grid/);
      }
    }
  }],
  ['gamma-mechanism-follows-the-decision-enum', async () => {
    const raw = cmeFixture();
    raw.gex.netgex_aggregate = { net_gex: 5, net_gex_direction: 'positive' };
    raw.gex.by_expiry.OCT26.summary = { net_gex: 5 };
    const snapshot = await model(raw);
    for (const [regime, label] of [
      ['positive_gamma', '正 Gamma（波动受抑）'], ['negative_gamma', '负 Gamma（波动放大）'],
      ['neutral', '中性 Gamma'], ['flip_zone', '机制未判定（处于翻转带）'], ['positive', '机制未判定'],
      [undefined, '机制未判定'],
    ]) {
      const decision = await readDecision({ gamma_summary: { net_gex: 5, regime } });
      const html = markup(CMEV338GexTab, { snapshot, decision, ...tabActions });
      assert.equal(html.match(/Gamma 机制<\/span><strong>([^<]+)<\/strong>/)[1], label);
    }
  }],
  ['original-missing-oi-score', async () => {
    const m = await model();
    assert.equal(m.wall_scores[0].oi, null);
    assert.equal(m.wall_scores[0].wall_score, null);
    const html = markup(parts.OptionsWallTableRows, { rows: m.wall_scores });
    assert.match(html, /4100|4,100/); assert.match(html, /—/); assert.match(html, />0\.00</); assert.match(html, />0</);
  }],
  ['invalid-values-and-signed-values', async () => {
    for (const value of [undefined, null, NaN, Infinity, -Infinity, '', ' ', '0', '25', true, false, {}, []]) {
      const raw = cmeFixture(); raw.wall_scores[0].oi = value; raw.wall_scores[0].wall_score = value; raw.wall_scores[0].strike = value;
      raw.support_resistance.resistance[0] = { strike: value, wall_score: value, distance_pct: value };
      raw.gex.by_expiry.OCT26.gex_top[0] = { strike: value, call_gex: value, put_gex: value, net_gex: value, total_gex: value };
      raw.gex.by_expiry.OCT26.summary = { net_gex: value, call_gex: value, put_gex: value, total_gex: value, atm_iv: value, time_to_expiry: value };
      raw.gex.by_expiry.OCT26.iv_skew = { atm_iv: value, skew_25d: value };
      const m = await model(raw);
      for (const row of [m.wall_scores[0], m.support_resistance.resistance[0], m.gex.by_expiry.OCT26.gex_top[0]]) {
        for (const key of Object.keys(row).filter(k => /strike|gex|wall_score|distance_pct|^oi$/.test(k))) assert.equal(row[key], null, key);
      }
      assert.equal(fmt.formatNumber(value), '—'); assert.equal(fmt.formatCompactNumber(value), '—');
      for (const actual of Object.values(m.gex.by_expiry.OCT26.summary).filter(v => typeof v !== 'string')) assert.equal(actual, null);
      assert.equal(m.gex.by_expiry.OCT26.iv_skew.atm_iv, null);
      assert.doesNotMatch(markup(parts.OptionsWallTableRows, { rows: m.wall_scores }), /NaN|Infinity|undefined/);
    }
    const m = await model(cmeFixture(true));
    assert.equal(m.wall_scores[0].delta_oi, -12); assert.equal(m.gex.netgex_aggregate.net_gex, -150);
    assert.match(markup(parts.OptionsWallTableRows, { rows: m.wall_scores }), />-12</);
    assert.equal(fmt.formatNumber(-1.25, 2), '-1.25');
    const overview = load('@/components/cme-options/CMEOptionsOverviewGrid').CMEOptionsOverviewGrid;
    const html = markup(overview, { snapshot: m, wallScores: m.wall_scores, selectedExpiry: 'OCT26' });
    assert.doesNotMatch(html, /NaN|undefined|Infinity/);
  }],
  ['ranking-keeps-zero-excludes-missing', async () => {
    const m = await model();
    for (const direction of ['asc', 'desc']) assert.equal(parts.sortWallRows(m.wall_scores, 'wall_score', direction).at(-1).strike, 4100);
    assert.equal(fmt.resolveDirectionalWall(m, m.wall_scores, 'CALL').strike, 4050);
    const raw = cmeFixture(); raw.wall_scores = []; raw.support_resistance = { support: [], resistance: [] };
    raw.gex.by_expiry.OCT26.gex_top = [{ strike: 4050, call_gex: 0, put_gex: 0, total_gex: 0, net_gex: 0 }];
    raw.presentation.directional_walls.CALL = { strike: 4050, gexValue: 0, source: 'gex' };
    assert.equal(fmt.resolveDirectionalWall(await model(raw), [], 'CALL').gexValue, 0);
    delete raw.presentation;
    assert.equal(fmt.resolveDirectionalWall(await model(raw), [], 'CALL'), null,
      'raw GEX rows cannot become a browser-generated wall when the stored projection is missing');
  }],
  ['exposure-only-uses-persisted-totals', async () => {
    const raw = cmeFixture();
    raw.exposure = { OCT26: { net_dex: 0, vex_top: [{ vex: 999 }], theta_top: [{ theta: 999 }], total_vega: 0, total_theta: -25 } };
    let m = await model(raw);
    assert.equal(m.exposure.OCT26.total_vega, 0); assert.equal(m.exposure.OCT26.total_theta, -25);
    delete raw.exposure.OCT26.total_vega; delete raw.exposure.OCT26.total_theta;
    m = await model(raw);
    assert.equal(m.exposure.OCT26.total_vega, null); assert.equal(m.exposure.OCT26.total_theta, null);
    raw.presentation.open_interest = { call: 987654, put: 0, partial: false, scope: 'analysis_range' };
    m = await model(raw);
    assert.match(markup(gamma.ChangeTable, { snapshot: m }), /987,654/);
    delete raw.presentation.open_interest;
    m = await model(raw);
    assert.equal(m.presentation.open_interest.call, null);
    assert.equal(m.presentation.open_interest.put, null);

  }],
  ['partial-and-all-missing-coverage', async () => {
    const m = await model();
    const summary = markup(gamma.ChangeTable, { snapshot: m });
    assert.match(summary, /持仓.*不可比|不可比.*持仓/); assert.doesNotMatch(summary, /看涨持仓<\/span><span[^>]*>0</);
    assert.equal(ladder.buildPriceLadderLevels(m.support_resistance, null)[0].note.includes('评分 —'), true);
    const raw = cmeFixture(); raw.wall_scores = [{}]; raw.support_resistance.resistance = [{}]; raw.support_resistance.support = [{}];
    raw.gex.by_expiry.OCT26.gex_top = [{}, {}];
    delete raw.presentation;
    const empty = await model(raw);
    assert.equal(empty.wall_scores.length, 1); assert.equal(empty.gex.by_expiry.OCT26.gex_top.length, 2);
    assert.equal(fmt.resolveDirectionalWall(empty, empty.wall_scores, 'CALL'), null);
    assert.equal(ladder.buildPriceLadderLevels(empty.support_resistance, null).length, 0);
    const html = markup(gamma.PriceLadder, { supportResistance: empty.support_resistance, currentPrice: null });
    assert.match(html, /未提供|未绘制/);
    assert.doesNotMatch(markup(gamma.GEXBreakdown, { snapshot: empty, selectedExpiry: 'OCT26' }), /NaN|undefined|Infinity/);
    const overview = load('@/components/cme-options/CMEOptionsOverviewGrid').CMEOptionsOverviewGrid;
    const overviewHtml = markup(overview, { snapshot: empty, wallScores: empty.wall_scores, selectedExpiry: 'OCT26' });
    assert.match(overviewHtml, /预生成展示内容未就绪/); assert.doesNotMatch(overviewHtml, /NaN|undefined|Infinity/);
  }],
  ['overview-displays-only-persisted-prose-and-never-borrows-a-variant', async () => {
    const raw = cmeFixture(true);
    raw.analysis = { synthesis: { summary: '禁止浏览器拼接的原始Agent判断', risk_points: ['禁止浏览器选择的风险'] } };
    const overview = load('@/components/cme-options/CMEOptionsOverviewGrid').CMEOptionsOverviewGrid;
    let m = await model(raw);
    let html = markup(overview, { snapshot: m, wallScores: m.wall_scores });
    assert.match(html, /后台预生成综合判断/); assert.match(html, /后台预生成解释/);
    assert.doesNotMatch(html, /禁止浏览器拼接|禁止浏览器选择/);
    const rawDecision = { schema_version: 'cme_options_decision.v1', status: 'partial',
      presentation: { version: 'cme-presentation.v2', overview: cmeOverviewFixture('后台第20变体判断') } };
    const decisionAdapter = loader({ '@/adapters/apiClient': { fetchJson: async () => structuredClone(rawDecision) } })('@/adapters/cmeOptions');
    const decision = await decisionAdapter.fetchCMEOptionsDecision();
    html = markup(overview, { snapshot: m, wallScores: m.wall_scores, decision });
    assert.match(html, /后台第20变体判断/); assert.doesNotMatch(html, /后台预生成综合判断/);
    assert.equal(fmt.summarizeDecision(decision), '后台第20变体判断');
    const rightColumn = load('@/components/cme-options/CMEOptionsRightColumn').CMEOptionsRightColumn;
    assert.match(markup(rightColumn, { snapshot: await model(cmeFixture()), decision }), /后台第20变体判断/);
    const missingDecision = { gamma_summary: { regime: 'negative_gamma', net_gex: -999, gamma_zero: 4200 },
      intraday_strategy: { status: 'available', summary: '禁止从原始字段生成的金融摘要' } };
    assert.equal(fmt.summarizeDecision(missingDecision), null);
    const rail = markup(rightColumn, { snapshot: await model(cmeFixture()), decision: missingDecision });
    assert.match(rail, /预生成分析摘要未就绪/); assert.doesNotMatch(rail, /负伽马环境|禁止从原始字段生成|净伽马/);
    rawDecision.presentation.overview.aggregate.primary_summary.text = 7;
    const malformed = await decisionAdapter.fetchCMEOptionsDecision();
    assert.equal(malformed.presentation.overview, null, 'invalid persisted prose cannot be coerced into a business explanation');
    html = markup(overview, { snapshot: m, wallScores: m.wall_scores, decision: {} });
    assert.match(html, /预生成展示内容未就绪/); assert.doesNotMatch(html, /后台预生成综合判断|负伽马风险|综合分析暂不可用/);
    html = markup(overview, { snapshot: m, wallScores: m.wall_scores, selectedExpiry: 'MISSING' });
    assert.match(html, /所选到期月预生成展示内容未就绪/); assert.doesNotMatch(html, /后台预生成综合判断/);
    delete raw.presentation.overview;
    m = await model(raw);
    html = markup(overview, { snapshot: m, wallScores: m.wall_scores });
    assert.match(html, /预生成展示内容未就绪/); assert.doesNotMatch(html, /禁止浏览器拼接|负伽马风险|终版确认/);
  }],
  ['typed-http-errors-distinguish-missing-unready-and-blocked-without-leaking-detail', async () => {
    class ApiError extends Error { constructor(message, data) { super(message); Object.assign(this, data); } }
    for (const [status, message] of [[404, /未找到/], [503, /暂未就绪|数据库不可用/], [409, /屏障阻断/]]) {
      const adapter = loader({ '@/adapters/apiClient': { ApiError, fetchJson: async () => {
        throw new ApiError('private SQL /tmp/internal.pdf', { status, url: '/api/options/decision', responseBody: JSON.stringify({ detail: { reason: status === 404 ? 'publication_missing' : 'document_not_ready', message: 'secret SELECT' } }) });
      } } })('@/adapters/cmeOptions');
      const snapshot = await adapter.fetchCMEOptionsData('2026-10-13');
      assert.equal(snapshot.has_data, false); assert.match(snapshot.error_reason, message);
      assert.doesNotMatch(snapshot.error_reason, /private|SELECT|secret|internal/);
      await assert.rejects(adapter.fetchCMEOptionsDecision(), err => err.status === status && message.test(err.message));
      await assert.rejects(adapter.fetchCMEOptionsDates(), err => err.status === status && message.test(err.message));
    }
  }],
  ['complete-professional-path-and-switches', async () => {
    const complete = await model(cmeFixture(true));
    assert.equal(fmt.resolveDirectionalWall(complete, complete.wall_scores, 'CALL').strike, 4100);
    assert.match(markup(gamma.ChangeTable, { snapshot: complete }), /120/);
    assert.match(markup(gamma.GEXBreakdown, { snapshot: complete, selectedExpiry: 'DEC26' }), /500/);
    assert.match(markup(gamma.GEXBreakdown, { snapshot: complete, selectedExpiry: 'MISSING' }), /未回退/);
    for (const completeFlag of [false, true, false]) {
      const m = await model(cmeFixture(completeFlag));
      assert.equal(m.wall_scores[0].oi, completeFlag ? 120 : null);
      assert.equal(m.data_source.status, completeFlag ? 'FINAL' : 'PRELIM');
      assert.equal(m.snapshot_id, 'synthetic-2026-10-13');
    }
  }],
]);
