import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { StaticRouter } from 'react-router-dom';
import { loader, React, renderToStaticMarkup } from './strategy-test-harness.mjs';

const { editionEvidence, macroDailyEditionIdentity } = loader({ '@/adapters/apiClient': {} })('@/adapters/editionEvidence');
const id = { reportId: 'gold_macro_daily:test', runId: 'run', snapshotId: 'snapshot', tradeDate: '2026-11-25', asOf: '2026-11-25T20:00:00.123456Z' };
assert.equal(macroDailyEditionIdentity({ report_id: 'final_report:abc', run_id: id.runId, snapshot_id: id.snapshotId, trade_date: id.tradeDate, as_of: id.asOf }), null);
assert.equal(macroDailyEditionIdentity({ report_id: id.reportId, run_id: '', snapshot_id: id.snapshotId, trade_date: id.tradeDate, as_of: id.asOf }), null);
assert.equal(JSON.stringify(macroDailyEditionIdentity({ report_id: id.reportId, run_id: id.runId, snapshot_id: id.snapshotId, trade_date: id.tradeDate, as_of: id.asOf })), JSON.stringify(id));
const overviewSrc = readFileSync(new URL('../src/components/gold-workspace/ResearchOverview.tsx', import.meta.url), 'utf8');
const evidenceHook = readFileSync(new URL('../src/components/gold-workspace/EditionEvidenceRead.tsx', import.meta.url), 'utf8');
assert.match(evidenceHook, /macroDailyEditionIdentity\(report\)/);
assert.match(evidenceHook, /enabled: id !== null/);
assert.doesNotMatch(overviewSrc, /CAUSAL SYNTHESIS|Diagnostics & intel|本版未提供期货结构说明|本版未保存阶段裁决/);
assert.equal(overviewSrc.split('本版未登记现货结构位').length - 1, 1);
assert.match(overviewSrc, /独立行情 · 按各项观测时间展示/);
const keys = { run_id: id.runId, snapshot_id: id.snapshotId, trade_date: id.tradeDate };
const row = { symbol: 'REAL10Y', unit: '%', value: 2, previous_value: 2, change: 0, previous_date: '2026-11-24',
  weekly_anchor_value: 2.25, weekly_anchor_date: '2026-11-18', weekly_change: -0.25, observation_date: '2026-11-25',
  lineage_status: 'verified', status: 'fresh', source_refs: [{ source: 'synthetic' }] };
const cot = { report_type: 'futures_only', readiness: 'ready', alignment_status: 'aligned', quality_status: 'accepted',
  report_date: '2026-11-17', previous_report_date: '2026-11-10', source_refs: [{ source: 'synthetic' }],
  managed_money: { latest: { long: 12, short: 4, net: 8, unit: 'contracts' }, previous: { long: 14, short: 1, net: 13, unit: 'contracts' }, delta: { unit: 'contracts', long: -2, short: 3, net: -5 } },
  open_interest: { unit: 'contracts', previous: 123, value: 123, delta: 0 } };
const daily = { schema_version: 'daily_research.v1', as_of: id.asOf, passport: [row], cot_reports: { futures_only: cot },
  official_etf: { ticker: 'GLD', verification_status: 'official_primary', status: 'partial', source_refs: [{ source: 'synthetic' }],
    gold_holdings_tonnes_reported_on: '2026-11-25', gold_holdings_tonnes: 80, gold_holdings_tonnes_previous_value: 80,
    gold_holdings_tonnes_previous_reported_on: '2026-11-24', gold_holdings_tonnes_delta: 0 } };
const validation = { schema_version: 'analysis_input_validation.v1', can_analyze: true, source_snapshot_id: id.snapshotId, run_id: id.runId,
  cutoff: id.asOf, input_sha256: '1'.repeat(64), derived_payload_sha256: 'f'.repeat(64), domains: { macro: { symbols: ['REAL10Y'] }, positioning: { status: 'available' } }, field_rejections: [] };
const source = { ...keys, asset: 'XAUUSD', report_id: id.reportId, family: 'gold_macro_daily_markdown', data_status: 'partial',
  structured_payload: { ...keys, schema_version: 'gold_macro_daily_bundle.v1', analysis_cutoff: id.asOf, input_sha256: validation.input_sha256,
    analysis_input: { ...keys, snapshot_time: id.asOf, daily_research: daily, input_validation: validation } },
  current_context: { daily_research: { ...daily, passport: [{ ...row, value: 999 }] } } };
const derive = (change = () => {}) => {
  const dto = structuredClone(source);
  change(dto, dto.structured_payload.analysis_input, dto.structured_payload.analysis_input.daily_research);
  return editionEvidence(dto, id);
};
const real = (change) => derive(change).metrics.find(m => m.key === 'REAL10Y');
const clean = derive();
const previous = { status: 'verified', snapshot_id: 'previous-snapshot', snapshot_time: '2026-11-24T20:00:00Z' };
const eventTime = '2026-11-25T09:00:00Z';
function zoneTest(_detail, input) {
  input.input_snapshot_ids = { previous_research: previous.snapshot_id };
  input.gold_workflow = { schema_version: 'gold_workflow.v2', analysis_time: id.asOf, previous_research: previous,
    price_action: { schema_version: 'price_action.v1', timeframes: {
      '1h': { status: 'available', ticker: 'OANDA:XAUUSD', zone_known_at: previous.snapshot_time, latest_bar_time: eventTime,
        zone_states: [{ low: 2000, high: 2005, events: [
          { type: 'ZONE_TEST', close: 2005.25, time: previous.snapshot_time },
          { type: 'ZONE_BREAK', close: 1999, time: '2026-11-25T08:00:00Z' },
          { type: 'RECLAIM', close: 2001.25, time: eventTime },
          { type: 'RETEST_FAILED', close: 0, time: '2026-11-26T09:00:00Z' },
        ] }] } } } };
}
const [zone] = derive(zoneTest).priorZoneReviews;
assert.deepEqual(zone.events.map(e => e.label), ['收盘越界，待回测','收回原边界']);
assert.equal(zone.events[1].close, 2001.25);
assert.equal(derive((d, input) => { zoneTest(d,input); input.input_snapshot_ids.previous_research = 'other'; }).priorZoneReviews.length, 0);
assert.equal(derive((d, input) => { zoneTest(d,input); input.gold_workflow.price_action.timeframes['1h'].ticker = 'COMEX:GCG27'; }).priorZoneReviews.length, 0);

const { ArchivedForecastReview } = loader({})('@/components/gold-workspace/ArchivedForecastReview');
const chapter = '## 五、统一判断及上期复盘\n\n| 上期条件（1–3交易日） | 本期结果 |\n|---|---|\n| 失守后不能收回 | 触及后收回；接近但未触及下一级，持续失守证据不足。 |\n\n### 观察窗\n\n截至复市前\n\n## 六、下一路径\n\n未来目标9999';
const reviewHtml = renderToStaticMarkup(React.createElement(ArchivedForecastReview, { markdown: chapter }));
for (const sample of ['<table','1–3交易日','触及后收回','接近但未触及','证据不足','截至复市前']) assert.ok(reviewHtml.includes(sample));
assert.doesNotMatch(reviewHtml, /未来目标9999/);
assert.match(renderToStaticMarkup(React.createElement(ArchivedForecastReview, { markdown: '## 最新报价\n\n不能代替上期复盘。' })), /未单列上期复盘/);
assert.equal(real().day.change, 0);
assert.equal(real().week.change, -0.25);
assert.equal(real().value, 2);
assert.equal(real((_d, _i, d) => d.as_of = '2026-11-25T19:59:27Z').value, 2, 'observations may be collected before the report cutoff');
assert.equal(clean.holdings.day.change, 0);
assert.equal(clean.holdings.week, null);
assert.equal(clean.positioning[0].positions[0].net, -5);
assert.equal(clean.positioning[0].positions[0].currentNet, 8);
assert.equal(clean.positioning[0].openInterestChange, 0);
assert.equal(derive((_d, _i, d) => delete d.cot_reports.futures_only.open_interest.previous).positioning[0].openInterestChange, null);
assert.equal(clean.positioning[0].positions[1].long, null);
assert.equal(real((_d, input) => input.input_validation.field_rejections = [{ path: 'daily_research.passport[0].previous' }]).day, null);
assert.equal(real((_d, input) => input.input_validation.domains.macro.symbols = []).value, null);
assert.equal(real((_d, _i, d) => d.passport.push({ ...row })).value, null);
assert.equal(real((_d, _i, d) => d.passport[0].weekly_anchor_date = '2026-11-26').week, null);
assert.equal(real((_d, _i, d) => d.passport[0].observation_date = '2026-11-26').value, null);
assert.equal(real((_d, _i, d) => d.passport[0].weekly_change = null).week, null);
assert.equal(derive((_d, _i, d) => d.cot_reports.futures_only.report_type = 'combined').positioning.length, 0);
assert.equal(derive((_d, input) => input.input_validation.domains.positioning.status = 'unavailable').positioning.length, 0);
for (const change of [
  dto => dto.report_id = 'other', (_d, input) => input.run_id = 'old-run', dto => dto.structured_payload.snapshot_id = 'old',
  dto => dto.research_identity = { data_as_of: '2026-11-25T20:00:00.123457Z' },
  (_d, input) => input.snapshot_time = '2026-11-25T20:00:00.123457Z', dto => dto.structured_payload.input_sha256 = '2'.repeat(64),
  (_d, _i, d) => d.as_of = '2026-11-25T20:00:00.123457Z', (_d, input) => input.input_validation.can_analyze = false, dto => dto.review_status = 'rejected',
]) assert.throws(() => derive(change));
const prior = { cadence: 'daily', status: 'verified', model_input_status: 'included_full_body', report_id: 'older',
  asset: 'XAUUSD', body: '早版完整正文', verified_body_sha256: 'd'.repeat(64),
  actual_cutoff: '2026-11-24T20:00:00Z', generated_at: '2026-11-24T20:30:00Z', available_at: '2026-11-24T21:00:00Z' };
const priorRead = edit => derive((_d, input) => {
  input.prior_report_contexts = { asset: 'XAUUSD', schema_version: 'gold_report_context.v1', current_snapshot_id: id.snapshotId, cutoff: id.asOf,
    contexts: { daily: { ...prior, ...edit } } };
}).prior[0];
assert.equal(priorRead({}).status, 'included');
assert.equal(priorRead({ available_at: '2026-11-26T21:00:00Z' }).status, 'unverified');
assert.equal(priorRead({ available_at: id.asOf }).status, 'unverified');
assert.equal(priorRead({ body: '' }).status, 'unverified');
assert.equal(priorRead({ model_input_status: 'not_included' }).status, 'excluded');
assert.equal(priorRead({ model_input_status: 'not_included' }).reportId, null);
console.log('Edition evidence PASS: exact cutoff and bundle identity, day/week endpoints, genuine zeros, missing inputs, independent COT scopes and prior availability. Synthetic fixtures only.');

const charts = loader({ 'echarts/core': { use() {} }, 'echarts/charts': {}, 'echarts/components': {},
  '@/components/charts/EChartBox': {} })('@/components/gold-workspace/EditionRateEvidence');
const nominal = { ...real(), key: 'US10Y' };
const market = { ...nominal, key: 'DXY', unit: 'index' };
const model = (metrics, period = 'day') => charts.buildEditionRateEvidenceModel(metrics, period, id.asOf);
assert.equal(model([nominal, market]).response[1].status, 'aligned');
assert.equal(model([nominal, { ...market, endDate: '2026-11-26' }]).response[1].status, 'misaligned');
assert.equal(model([nominal, { ...market, day: null }]).response[1].status, 'missing');
assert.equal(model([market]).response[1].status, 'no-reference');
assert.equal(model([nominal, market], 'week').signature[0].bp, -25);
const independent = { ...real(), endDate: '2026-11-26', day: { ...real().day, change: 0.00001 } };
const rates = model([nominal, independent]);
const bar = charts.editionRateSignatureOption(rates, {}, null).series;
assert.equal(rates.signature[1].bp, 0.001, 'keep genuine sub-bp changes');
assert.equal(bar[0].data[1].value, null, 'exclude mismatched end date from the same-window plot');
assert.deepEqual(Array.from(bar[1].data[0].value), ['名义10Y', 0], 'plot stored zero');
const curve = model([nominal, { ...nominal, key: 'US02Y' }, { ...nominal, key: 'US05Y', endDate: '2026-11-24' }]).latest;
assert.equal(curve.points.find(p => p.key === 'US05Y').link, 'orphan');
assert.equal(curve.points.find(p => p.key === 'US03M').link, 'missing');
console.log('Rate charts PASS: day/week, both window dates, isolated curve points, stored zero and missing changes.');

const jointFixture = (_dto, input) => {
  input.gold_workflow = { macro_causal: { schema_version: 'gold_macro_causal.v4', snapshot_id: id.snapshotId, as_of: id.asOf,
    engines: { response: { joint_channel_check: { status: 'unavailable', from: '2026-11-24', to: id.tradeDate } } } } };
};
assert.equal(derive(jointFixture).jointResponse.label, '同窗证据不足');
assert.equal(derive((dto, input) => { jointFixture(dto,input); input.gold_workflow.macro_causal.snapshot_id = 'other'; }).jointResponse, null);
assert.equal(derive((dto, input) => { jointFixture(dto,input); input.gold_workflow.macro_causal.engines.response.joint_channel_check.to = '2026-11-26'; }).jointResponse, null);

const { IndexedPrices } = loader({ '@/adapters/apiClient': {} })('@/components/gold-workspace/ResearchComparisonCharts');
const indexed = IndexedPrices({ rows: [
  {date:'2026-11-20', XAUUSD:99, DXY:null}, {date:'2026-11-21', XAUUSD:100, DXY:200},
  {date:'2026-11-22', XAUUSD:null, DXY:201}, {date:'2026-11-24', XAUUSD:101, DXY:198},
] }).props.children[0].props;
assert.deepEqual(Array.from(indexed.dates), ['2026-11-21','2026-11-22','2026-11-24']);
assert.deepEqual(Array.from(indexed.lines[0].values), [100,null,101]);
assert.deepEqual(Array.from(indexed.lines[1].values), [100,null,99]);
assert.equal(IndexedPrices({rows:[{date:'2026-11-20',XAUUSD:0,DXY:200},{date:'2026-11-21',XAUUSD:1,DXY:200}]}).type, 'p');

const { ResearchOverview } = loader({
  '@/adapters/apiClient': {}, './EditionEvidenceRead': { useEditionEvidence: () => ({ evidence: clean }) },
})('@/components/gold-workspace/ResearchOverview');
const overviewReport = {
  topics: [
    { key:'state', status:'historical', falsification:'本版唯一改判条件' },
    { key:'flows', status:'historical', judgment:'本版独立资金判断' },
  ], summary:'报告原文', bias:'neutral', key_levels:[],
  horizons:{short_term:{status:'historical',horizon:'日内'},long_term:{status:'historical',summary:'周背景',horizon:'周／月宏观背景'}},
};
const view = (longTerm, workspace = { research: overviewReport }, read = null) => ResearchOverview({
  workspace, read, observations:null, stale:false, longTerm, onPeriodChange(){}, navigateTo(){} });
const components = tree => Array.isArray(tree) ? tree.flatMap(components) : !tree?.props ? [] :
  [tree, ...components(tree.props.children)];
for (const [weekly, band] of [[false,'EditionDayReadings'],[true,'EditionWeekReading']]) {
  const tags=components(view(weekly)).map(t => t.type.name || t.type);
  assert(tags.indexOf('ResearchTake') >= 0 && tags.indexOf('ResearchTake') < tags.indexOf(band));
  assert(tags.indexOf(band) < tags.indexOf('ReadingHeading'));
  assert(!tags.includes('EditionEvidenceDesk'), 'factor charts belong in their dossier, below the overview navigation');
  assert(tags.includes('EditionWindowMatrix'));
}
const observationRead = { mode:'observation', sections:{summary:{title:'独立观测记录', next_verification:'独立观测验证'}} };
const renderOverview = workspace => renderToStaticMarkup(React.createElement(StaticRouter, {location:'/dashboard/analysis'}, view(false, workspace, observationRead)));
const overviewHtml = renderOverview({research:overviewReport});
for (const once of ['报告原文','本版唯一改判条件','本版独立资金判断']) assert.equal(overviewHtml.split(once).length - 1, 1, once);
assert.doesNotMatch(overviewHtml, /独立观测验证|深度证据专题与执行联动入口|CAUSAL SYNTHESIS|Diagnostics & intel|本版未登记现货结构位/);
assert.match(renderOverview(null), /独立观测验证/, 'an independent workbench summary retains its own validation when no report is selected');
const quoted = renderToStaticMarkup(React.createElement(StaticRouter, { location: '/dashboard/analysis' }, ResearchOverview({
  workspace: { research: { ...overviewReport, report_id: 'final_report:abc', as_of: '2026-12-10T17:39:33+00:00', status: 'historical' } },
  read: observationRead, stale: false, longTerm: false, onPeriodChange() {}, navigateTo() {},
  observations: { price: { value: 3654.36, observed_at: '2026-12-11T04:45:00+00:00', status: 'fresh', change: -1.18, change_unit: '%', source: 'twelvedata_xauusd_5m' },
    factors: [{ key: 'DXY', value: 105.67, observed_at: '2026-12-10', status: 'recent', change: 0, change_unit: '' }] },
})));
assert.match(quoted, /独立行情/);
assert(quoted.indexOf('本版判断') < quoted.indexOf('独立行情'), 'show the selected report before independent observations');
assert.match(quoted, /3,654\.36/);
assert.match(quoted, /105\.67/);
assert.match(quoted, /\/reports\/final_report%3Aabc/);
assert.equal(quoted.split('报告原文').length - 1, 1);
const realOverviewLoad = loader({
  '@/adapters/apiClient': { fetchJson() { throw new Error('historical report requested macro evidence'); } },
});
const { ResearchOverview: RealOverview } = realOverviewLoad('@/components/gold-workspace/ResearchOverview');
const { QueryClient: RealQueryClient, QueryClientProvider: RealQueryProvider } = realOverviewLoad('@tanstack/react-query');
const historical = renderToStaticMarkup(React.createElement(RealQueryProvider, { client: new RealQueryClient({ defaultOptions: { queries: { retry: false } } }) },
  React.createElement(StaticRouter, { location: '/dashboard/analysis' }, React.createElement(RealOverview, {
    workspace: { research: { ...overviewReport, report_id: 'final_report:live', run_id: 'run', snapshot_id: 'snap', trade_date: '2026-12-10', as_of: '2026-12-10T17:39:33.298614+00:00', status: 'historical' } },
    read: observationRead,
    observations: { price: { value: 3654.36, observed_at: '2026-12-11T04:45:00+00:00', status: 'fresh', change: -1.18, change_unit: '%', source: 'twelvedata_xauusd_5m' }, factors: [] },
    stale: false, longTerm: false, onPeriodChange() {}, navigateTo() {},
  }))));
assert.doesNotMatch(historical, /historical report requested macro evidence|正在读取本版定量证据|CAUSAL SYNTHESIS|Diagnostics & intel/);
assert.equal(historical.split('本版未登记现货结构位').length - 1, 1);
assert.match(historical, /独立行情 · 按各项观测时间展示/);
assert.match(historical, /3,654\.36/);
assert.equal(historical.split('本版唯一改判条件').length - 1, 1);
assert.equal(historical.split('本版独立资金判断').length - 1, 1);
console.log('5173 reading sequence PASS: day and week keep distinct panels before attribution, shared price base retains missing pairs and joint diagnosis stays edition-bound.');

// Follow saved mainline links into the same research workspace as the router.
const pageLoad = loader({
  '@/adapters/apiClient': {},
  '@/hooks/useGoldWorkspace': { useGoldWorkspace: enabled => ({ data: enabled ? liveWorkspace : null, loading: false }) },
});
const { mergedWorkspaceDestination } = pageLoad('@/components/workbenchNavigation');
const { DashboardAnalysisPage } = pageLoad('@/pages/DashboardAnalysisPage');
const { QueryClient, QueryClientProvider, hashKey } = pageLoad('@tanstack/react-query');
const mainlineReport = {
  ...overviewReport, ...keys, report_id: id.reportId, as_of: id.asOf, status: 'historical',
  summary: '主线测试原判断', narrative: '本版主线正文样本', key_levels: [{ role: 'reclaim', price: 1201 }],
  topics: [
    { key: 'levels', status: 'historical', facts: 'GC采用独立期货结构。', falsification: '' },
    { key: 'oil', group: 'funds', status: 'historical', label: '能源', judgment: '本版能源判断', sections: [], pending: [] },
    { key: 'credit', group: 'funds', status: 'historical', label: '信用', judgment: '本版信用判断', sections: [], pending: [] },
  ],
  research_identity: { ...keys, report_id: id.reportId, data_as_of: id.asOf },
};
const liveWorkspace = {
  research: mainlineReport, warnings: [], cme_structure: { levels: [], status: 'unavailable' }, read_status: { options: 'timeout' },
};
// Product modules run in VM realms. Canonicalize their JSON keys in the cache's realm.
const client = new QueryClient({ defaultOptions: { queries: { queryKeyHashFn: key => hashKey(JSON.parse(JSON.stringify(key))) } } });
client.setQueryData(['report-workspace', id.reportId], liveWorkspace);
client.setQueryData(['report-edition-evidence', id], {
  ...clean, metrics: [...clean.metrics.filter(metric => metric.key !== 'XAUUSD_DAILY'),
    { key: 'XAUUSD_DAILY', value: 1234.5, endDate: id.tradeDate, source: 'twelvedata_xauusd_daily' }],
});
function redirectedPage(search, expectedHash, pathname = '/gold-mainlines') {
  const location = mergedWorkspaceDestination({ pathname, search, hash: '' });
  assert.equal(location.pathname, '/dashboard/analysis');
  assert.equal(location.hash, expectedHash);
  assert.equal(new URLSearchParams(location.search).get('report_id'), new URLSearchParams(search).get('report_id'));
  return renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
    React.createElement(StaticRouter, { location }, React.createElement(DashboardAnalysisPage))));
}
const reportSearch = '?report_id=' + encodeURIComponent(id.reportId);
const main = redirectedPage(reportSearch, '#research-overview');
for (const label of ['主线测试原判断', '报告内金价（XAUUSD）', '1,234.50', '收复 1201', 'GC采用独立期货结构。']) assert.ok(main.includes(label), label);
assert.doesNotMatch(main, /本版未登记现货结构位|CAUSAL SYNTHESIS|Diagnostics & intel/);
assert.ok(main.includes('/reports/' + encodeURIComponent(id.reportId)));
const levels = redirectedPage('?section=evidence', '#gold-levels');
assert.match(levels, /当前CME结构读数未能核验/);
assert.match(levels, /1,201/);
assert.match(levels, /GC采用独立期货结构/);
const fulltext = redirectedPage(reportSearch + '&section=report', '#research-fulltext');
assert.match(fulltext, /本版主线正文样本/);
const themes = redirectedPage(reportSearch + '&section=themes&topic=credit', '#topic-credit');
assert.match(themes, /本版信用判断/);
assert.doesNotMatch(themes, /本版能源判断/);
const energy = redirectedPage(reportSearch, '#topic-oil', '/oil-geopolitics');
assert.match(energy, /本版能源判断/);
assert.doesNotMatch(energy, /本版信用判断/);
client.setQueryData(['report-workspace', id.reportId], { ...liveWorkspace, research: {
  ...mainlineReport, research_identity: { ...mainlineReport.research_identity, data_as_of: '2026-11-25T20:00:00.123457Z' },
} });
assert.doesNotMatch(redirectedPage(reportSearch, '#research-overview'), /主线测试原判断|1,234\.50|收复 1201|GC采用独立期货结构/);
client.clear();
console.log('Merged mainline workspace PASS: saved sections and report ID, exact edition cutoff, bound spot/GC evidence and independent CME timeout.');
