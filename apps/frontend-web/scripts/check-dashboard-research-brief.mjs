import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import vm from 'node:vm';
const require = createRequire(import.meta.url), ts = require('typescript'), React = require('react');
const { renderToStaticMarkup } = require('react-dom/server'), router = require('react-router-dom');
const root = path.resolve(new URL('../src', import.meta.url).pathname), cache = new Map();
let goldRequest, locationState = null;
function load(file) {
  if (cache.has(file)) return cache.get(file).exports;
  const module = { exports: {} }; cache.set(file, module);
  const code = ts.transpileModule(readFileSync(file, 'utf8').replaceAll('import.meta.env', '({})'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  vm.runInNewContext(code, { module, exports: module.exports, Intl, Date, URLSearchParams, console, require(name) {
    if (/useJin10Calendar|useEventFlowLiveFlash/.test(name)) throw new Error(`Forbidden homepage dependency: ${name}`);
    if (name === '@/adapters/apiClient') return { fetchJson() { throw new Error('Unexpected network request'); } };
    if (name === '@/hooks/useGoldWorkspace') return { useGoldWorkspace: () => goldRequest };
    if (name === '@/hooks/useGoldAnalysisRefresh') return { useGoldAnalysisRefresh: () => ({ phase: 'idle', message: '', task: null, start() {} }) };
    // Chart coverage has its own behavioral tests; this suite checks research and page states.
    if (name.endsWith('.css')) return {};
    if (name === 'react-router-dom') return { ...router, useLocation: () => ({ state: locationState }), useOutletContext: () => null };
    if (!name.startsWith('@/') && !name.startsWith('.')) return require(name);
    const stem = name.startsWith('@/') ? path.join(root, name.slice(2)) : path.resolve(path.dirname(file), name);
    const target = [stem + '.ts', stem + '.tsx', ...(stem.endsWith('.mjs') ? [stem] : [])].find(existsSync);
    if (!target) throw new Error(name);
    return load(target);
  } }, { filename: file });
  return module.exports;
}
const { DashboardResearchBrief: Brief } = load(path.join(root, 'components/dashboard/DashboardResearchBrief.tsx'));
const model = load(path.join(root, 'components/dashboard/DashboardResearchBriefModel.ts'));
const { DashboardPage } = load(path.join(root, 'components/dashboard/DashboardPage.tsx'));
const { GoldWorkspacePanel } = load(path.join(root, 'components/gold-workspace/GoldWorkspacePanel.tsx'));
const { QueryClient, QueryClientProvider } = require('@tanstack/react-query');
const metric = (value, data_date, source, extra = {}) => ({ value, data_date, source, ...extra });
const summary = {
  generated_at: '2099-01-01T12:00:00Z',
  integrated_macro: { research_identity: { schema_version: 'research_identity.v1', report_id: null, run_id: 'selected-run', snapshot_id: 'selected-snapshot', trade_date: '2026-10-06', research_version: 'fixture-v1', data_as_of: '2026-10-06T17:30:00Z', generated_at: '2026-10-06T18:00:00Z', key_level_validity: { status: 'historical', data_as_of: '2026-10-06T17:30:00Z', valid_until: null, reason_codes: [] } }, trade_date: '2026-10-06', run_id: 'selected-run', as_of: '2026-10-06T17:30:00Z', authority: 'observation_only', publish_allowed: false,
    reasoning: '# 完整解释\n\n黄金 4023.75，美债 4.123%，源日期 2026-10-05。利率上升压制持有黄金的相对收益。\n\n## 最后依据\n\n全文末段：突破 4098.25 后才核查条件，不能据此认定趋势。',
    dominant_driver: ['真实后端驱动'], trade_implication: '后端交易含义', trigger_upgrade: ['升级条件 4098.25'], trigger_downgrade: [], invalidation: ['后端失效条件'], risks: ['后端风险'],
    source_refs: [{ name: '同一观察稿', trade_date: '2026-10-06', source_ref: 'observation_report:selected-run' }] },
  market_summary: { XAUUSD: metric(4999, '2026-10-07', 'GC proxy', { instrument_kind: 'futures' }), DXY: metric(101.23, '2026-10-05', 'FRED'), US02Y: metric(3.95, '2026-10-04', 'Treasury'), US10Y: metric(4.123, '2026-10-03', 'Treasury'), REAL_10Y: metric(1.82, '2026-10-02', 'FRED') },
  realtime_quotes: { GC: { price: 5001 }, DXY: { price: 102.345, price_time: '2026-10-07T00:02:03Z', source: 'DXY feed' } },
  latest_reports: [{ title: '更新期权报告', type: 'options', trade_date: '2026-10-07', run_id: 'other-run', report_id: 'unrelated', status: 'ready' }], source_trace: [], latest_supplemental_report: null,
};
const result = { summary, has_data: true, view_model: null };
const render = (element, client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) => renderToStaticMarkup(
  React.createElement(
    QueryClientProvider,
    { client },
    React.createElement(router.StaticRouter, { location: "/dashboard" }, element),
  ),
);
const brief = () => render(React.createElement(Brief, { dashboardResult: result, today: '2026-10-07' }));
let html = brief();
for (const text of ['4023.75', '4.123', '2026-10-05', '全文末段', '4098.25', '真实后端驱动', '后端失效条件', '后端风险', '研究观察稿', '今天尚无更新', '2026-10-07 01:30:00 北京时间', '未取得可验证现价', '102.345', '2026-10-07 08:02:03 北京时间', 'DXY feed', '2026-10-04', '2026-10-03', '2026-10-02']) assert.ok(html.includes(text), text);
for (const text of ['4999', '5001', '2099', 'Accepted', '中性', '/reports/unrelated', '降级条件']) assert.ok(!html.includes(text), `must not render ${text}`);
assert.ok(html.includes('/reports/observation_report%3Aselected-run'));
for (const disclosure of html.matchAll(/<details[^>]*>[\s\S]*?<\/details>/g)) assert.ok(!disclosure[0].includes('全文末段'), 'research narrative remains outside technical disclosures');
const tree = Brief({ dashboardResult: result, today: '2026-10-07' });
const footer = tree.props.children.find(child => child?.type === 'footer');
assert.equal(footer.props.children[0].props.state.dashboardResult, result);
assert.equal(footer.props.children[1].props.state.dashboardResult, result);
assert.equal(model.beijingToday(new Date('2026-10-06T16:01:00Z')), '2026-10-07');
assert.equal(model.beijingToday(new Date('2026-10-06T15:59:00Z')), '2026-10-06');
assert.equal(model.buildDashboardResearchBrief(summary, '2026-10-06').stale, false);
assert.equal(model.buildDashboardResearchBrief(summary, '2026-10-07').stale, true);
assert.ok(model.beijingTime('2026-10-07T08:00:00').includes('时区未提供'));
summary.realtime_quotes.XAUUSD = { price: 4028.12, trade_date: '2026-10-07', source: 'Spot feed' };
html = brief(); assert.ok(html.includes('4028.12')); assert.ok(html.includes('观测日期：2026-10-07（非即时行情）'));
assert.ok(!html.includes('未取得可验证现价'));
summary.realtime_quotes.XAUUSD.price_time = '2026-10-07T02:00:00Z';
assert.ok(brief().includes('行情时点：2026-10-07 10:00:00 北京时间'));
summary.realtime_quotes.XAUUSD.price_time = null;
summary.realtime_quotes.XAUUSD.time = '2026-10-07T17:05:00+08:00';
summary.realtime_quotes.XAUUSD.source = 'twelvedata_xauusd_5m';
assert.ok(brief().includes('5分钟K线时点：2026-10-07 17:05:00 北京时间'));
assert.ok(brief().includes('5分钟K线读数，非逐笔现价。'));
// The actual brief footer carries the same result into the report and detail routes.
assert.equal(footer.props.children[0].props.to, model.researchReportTarget(summary));
summary.integrated_macro.source_refs = [];
assert.equal(model.researchReportTarget(summary), null, 'never create report identity from run');
summary.latest_reports.push({ title: '同一研究', type: 'final_report', trade_date: '2026-10-06', run_id: 'selected-run', report_id: 'registered-id', status: 'ready' });
assert.equal(model.researchReportTarget(summary), '/reports/registered-id');
summary.latest_reports.at(-1).status = 'pending';
assert.equal(model.researchReportTarget(summary), null, 'pending report is not a readable full report');
summary.latest_reports.at(-1).status = 'ready';
summary.latest_reports.at(-1).trade_date = '2026-10-07';
assert.equal(model.researchReportTarget(summary), null, 'run and date must both match');
summary.integrated_macro.reasoning = ''; assert.ok(brief().includes('选中研究未提供分析正文'));
summary.integrated_macro.reasoning = '全文末段保留 4023.75';
const { normalizeGoldWorkspace } = load(path.join(root, 'adapters/goldWorkspace.ts'));
const current = normalizeGoldWorkspace({ schema_version: 'gold_workspace.v1', generated_at: '2026-10-07T13:00:00Z', price: { key: 'XAUUSD', status: 'unavailable' }, factors: [], research: { status: 'historical', report_id: 'fixture-report', run_id: 'selected-run', snapshot_id: 'selected-snapshot', trade_date: '2026-10-06', narrative: summary.integrated_macro.reasoning, summary: summary.integrated_macro.reasoning, research_identity: summary.integrated_macro.research_identity } });
goldRequest = { data: current, loading: false, error: new Error('refresh failed'), refetch() {} };
html = render(React.createElement(GoldWorkspacePanel));
assert.match(html, /最新观测读取失败/);
assert.match(html, /当日综合判断待更新/);
assert.ok(!html.includes('全文末段保留 4023.75'), 'an archived conclusion cannot become the default after a failed refresh');
goldRequest.loading = true;
html = render(React.createElement(GoldWorkspacePanel));
assert.match(html, /当日综合判断待更新/);
assert.ok(!html.includes('全文末段保留 4023.75'), 'refreshing must not promote an archived conclusion');
locationState = { dashboardResult: result };
html = render(React.createElement(DashboardPage));
assert.ok(html.includes('已返回同一研究结果') && html.includes('全文末段保留 4023.75'));
assert.ok(!html.includes('读取失败') && html.includes('返回最新黄金工作台'));
locationState = { dashboardResult: { has_data: false, summary: null } };
assert.ok(render(React.createElement(DashboardPage)).includes('所选研究结果不可用'));
locationState = null;
const homeClient = new QueryClient();
const renderHome = () => render(React.createElement(DashboardPage), homeClient);
const liveDashboardHtml = renderHome();
assert.match(liveDashboardHtml, /正在加载市场总览/, 'v3.3.8 DashboardOverview initial SSR renders loading state safely');
assert.ok(!liveDashboardHtml.includes('全文末段保留 4023.75'), 'initial overview must not render archived conclusions');
const homeProjection = homeClient.getQueryCache().find({ queryKey: ['gold-workspace'], exact: false }).queryKey;
homeClient.setQueryData(homeProjection, {
  ...current, warnings: ['因子颜色表示观测变化的机制参考，不是已证实的涨跌贡献；不同发布频率不能当作同一时点。'],
  research: { ...current.research, bias: 'neutral', output_mode: 'candidate', review_status: 'pending',
    latest_status: 'unavailable', latest_reason: 'input_validation_blocked', latest_trade_date: '2026-10-07',
    summary: '10 月 6 日候选稿的开头。\n\n全文末段保留 4023.75',
    trade_plan: { reason: '历史报告的策略原因' } },
});
const sources = [
  ['binance_xauusdt', 'Binance 黄金永续'], ['bybit_xauusdt', 'Bybit 黄金永续'], ['coinglass_xau_futures', 'CoinGlass 黄金期货'],
];
homeClient.setQueryData(['data-status-summary'], { sources: sources.map(([name, label]) => ({ name, label })) });
homeClient.setQueryData(['dashboard-overview', {includeLiveContext: false}], {
  risk_alerts: [...sources.map(([key]) => `Data source ${key}: not_connected`), '金价波动扩大', '金价波动扩大'],
  latest_reports: [
    { title: '2026-10-06 黄金宏观日报（研究候选）', report_id: 'fixture-report', trade_date: '2026-10-06', status: 'ready' },
    { title: '独立宏观观察', report_id: 'separate-report', trade_date: '2026-10-07', status: 'ready',
      output_mode: 'historical_replay', data_status: 'stale' },
    { title: '生成中的报告', run_id: 'run-without-document', trade_date: '2026-10-07', status: 'pending' },
  ],
});
homeClient.setQueryData(['market-monitor'], {
  agent_market_regime: { createdAt: '2026-05-31', summary: '五月的阶段判断' },
});
assert.doesNotMatch(renderHome(), /历史报告的策略原因/, 'loading the live gate must not borrow an archived reason');
homeClient.setQueryData(['live-strategy', 'XAUUSD'], {
  clockOffset: 0,
  data: {
    status: 'partial', strategy_status: 'SUSPENDED_DATA', update_reason: { reason_code: 'test', message: '本次门控暂停原因' },
    live_market: { status: 'stale', timestamps: {} }, data_quality: { gold_baseline: { status: 'unavailable' } },
    feasibility: { data_ready: false }, no_trade: { waiting_conditions: ['confirmed_price_event_required'] },
  },
});
const loadedHome = renderHome();
for (const once of ['2026-10-06 黄金宏观日报（研究候选）', '10 月 6 日候选稿的开头。', '待复核', '2026-10-07 的研究数据未通过核验', '本次门控暂停原因', '金价波动扩大']) {
  assert.equal(loadedHome.split(once).length - 1, 1, once);
}
assert.match(loadedHome, /href="\/reports\/fixture-report"/);
assert.match(loadedHome, /href="\/reports\/separate-report"/);
assert.match(loadedHome, /历史回放 · 数据过期/);
assert.match(loadedHome, /现货与本版研究价暂不可比。需用新行情重新核对入场条件/);
assert.match(loadedHome, /3 个来源标记为未连接/);
assert.match(loadedHome, /当前策略[\s\S]+<details><summary>恢复后再核对<\/summary><p>等待关键位价格事件确认/);
for (const [, label] of sources) assert.ok(loadedHome.includes(label));
assert.match(loadedHome, /href="\/data-ingestion"/);
assert.doesNotMatch(loadedHome, /Data source|not_connected|因子颜色表示|五月的阶段判断|2026-05-31|研究倾向：中性观望|全文末段保留 4023.75|历史报告的策略原因|href="\/reports\/run-without-document"/);
assert.doesNotMatch(loadedHome.match(/<article class="v338-panel v338-compass-main">([\s\S]*?)<\/article>/)[1], /v338-compass-balance|指标对黄金的可能影响/);
const homeFactor = (key, value, unit = '%') => ({
  key, label: key, value, unit, observed_at: '2026-10-06', source: 'test read model', status: 'recent',
});
const yieldLegs = [homeFactor('US02Y', 3.25), homeFactor('US10Y', 4), homeFactor('US30Y', 4.5)];
assert.match(loadedHome, /href="\/market-monitor#market-factors"[^>]*>因子分析/);
assert.doesNotMatch(loadedHome, /日周月对比|十维已核因子|全因子证据矩阵|转多观察阈值/);
const spreadCell = factors => {
  homeClient.setQueryData(homeProjection, previous => ({
    ...previous, factors: normalizeGoldWorkspace({ ...current, factors }).factors,
  }));
  return renderHome().match(/<div class="home-spreads">([\s\S]*?)<\/div><div class="v338-anchor-bars"/)[1].replace(/<[^>]*>/g, "");
};
assert.match(spreadCell(yieldLegs), /10Y − 2Y暂缺30Y − 10Y暂缺/);
assert.match(spreadCell([
  ...yieldLegs, homeFactor('YIELD_SPREAD_10Y_2Y', 0), homeFactor('YIELD_SPREAD_30Y_10Y', -12.5, 'bp'),
]), /10Y − 2Y0%.*30Y − 10Y-12\.50 bp/);
homeClient.setQueryData(['dashboard-overview', {includeLiveContext: false}], previous => ({
  ...previous, risk_alerts: sources.map(([key]) => `Data source ${key}: not_connected`),
}));
assert.doesNotMatch(renderHome(), /市场提醒/, 'connection notices alone must not produce a market alert');
const renderReportState = (changes, readStatus = 'completed') => {
  homeClient.setQueryData(homeProjection, { ...current, read_status: { ...current.read_status, research: readStatus },
    research: { ...current.research, ...changes } });
  return renderHome().match(/<article class="v338-panel v338-compass-main">([\s\S]*?)<\/article>/)[1];
};
assert.doesNotMatch(renderHome(), /dashboard\/analysis\?report_id=/, 'unproven research identity cannot pin a report');
const matched = { ...current.research.research_identity, report_id: current.research.report_id };
renderReportState({research_identity: matched});
for (const hash of ['', '#research-review', '#topic-oil']) {
  assert.ok(renderHome().includes(`href="/dashboard/analysis?report_id=fixture-report${hash}"`), 'same-edition homepage link '+hash);
}
// A missing current report and a readable, unpublished archive have different owners.
const overviewKey = ['dashboard-overview', { includeLiveContext: false }];
const beforeArchive = homeClient.getQueryData(overviewKey);
const snapshot = { ...matched, data_as_of: '2026-10-06T02:35:00Z' };
const candidate = { ...snapshot, title: '黄金研究候选', type: 'gold_macro_daily', status: 'ready', data_status: 'partial',
  analysis_cutoff: snapshot.data_as_of, generated_at: '2026-10-06T04:05:00Z', output_mode: 'candidate', review_status: 'pending' };
homeClient.setQueryData(overviewKey, { latest_reports: [candidate] });
homeClient.setQueryData(['report-workspace', candidate.report_id], { ...current, research: {
  ...current.research, ...candidate, status: 'historical', as_of: snapshot.data_as_of, research_identity: snapshot,
  narrative: '# 关注信用利差', summary: '今早报价 3654.02。', publish_allowed: false,
} });
const archiveCard = renderReportState({ status: 'unavailable', report_id: null, latest_reason: 'research_record_unavailable' });
assert.match(archiveCard.replace(/<[^>]+>/g, ''), /历史候选稿 · 待复核 · 未发布.*2026-10-06 10:35 北京时间.*仅供复盘.*关注信用利差.*今早报价 3654\.02。/);
assert.doesNotMatch(archiveCard, /本期研究暂缺|当期没有可读研究|综合判断|本期对黄金/);
assert.match(archiveCard, /数据截止 2026-10-06 10:35:00 北京时间[\s\S]*报告生成 2026-10-06 12:05:00 北京时间/);
assert.match(archiveCard, /部分可用[\s\S]+刷新行情不会更新这份历史研究/);
assert.match(renderHome(), /本期研究暂缺[\s\S]*?href="\/dashboard\/analysis\?report_id=fixture-report"[^>]*>查看历史研究/);
homeClient.setQueryData(overviewKey, beforeArchive);
const inProgress = renderReportState({ latest_status: 'unavailable', latest_run_status: 'running', latest_reason: 'research_not_completed', latest_trade_date: '2026-10-08' });
assert.match(inProgress, /2026-10-08 的研究任务正在运行/);
assert.doesNotMatch(inProgress, /失败|未通过核验/);
const needsRevision = renderReportState({ latest_status: 'unavailable', latest_run_status: 'blocked', latest_reason: 'research_draft_needs_revision', latest_trade_date: '2026-10-08' });
assert.match(needsRevision, /2026-10-08 的初稿已写好，复核要求修订/);
assert.doesNotMatch(needsRevision, /阅读校订稿/);
const modelDraft = { latest_status: 'unavailable', latest_reason: 'research_draft_needs_revision', latest_trade_date: '2026-10-08', latest_run_id: 'task-id', has_model_draft: true };
const rawPreview = { task_id: 'task-id', trade_date: '2026-10-08', conclusion: '**最新原稿的判断**，回踩仍待验证。',
  review_comments: ['一句话结论中的“回踩”需要具体参照。'] };
const previewFor = (draft_preview) => normalizeGoldWorkspace({ ...current, research: { ...current.research, ...modelDraft, draft_preview } }).research.draft_preview;
const verifiedPreview = previewFor(rawPreview);
assert.equal(verifiedPreview.conclusion, rawPreview.conclusion);
assert.equal(previewFor({ ...rawPreview, task_id: 'other-run' }), null);
assert.equal(previewFor({ ...rawPreview, trade_date: '2026-10-06' }), null);
const draftCard = renderReportState({ ...modelDraft, draft_preview: verifiedPreview, research_identity: matched });
assert.doesNotMatch(renderHome(), /dashboard\/analysis\?report_id=/, 'newer draft never links its own thesis to the older report edition');
assert.match(draftCard, /href="\/reports\/drafts\/task-id"[^>]*>2026-10-08 黄金宏观日报原稿/);
assert.match(draftCard, /复核未通过/);
assert.match(draftCard, /<strong>最新原稿的判断<\/strong>/);
assert.match(draftCard.replace(/<[^>]+>/g, ''), /原稿结论最新原稿的判断，回踩仍待验证。/);
assert.match(draftCard, /<summary>查看这段结论的复核意见<\/summary>[\s\S]*一句话结论中的“回踩”需要具体参照。/);
assert.doesNotMatch(draftCard, /全文末段保留|校订稿|\/revisions\/|href="\/reports\/fixture-report"/);
const missingLead = renderReportState({ ...modelDraft, draft_preview: null });
assert.match(missingLead, /本版暂无可摘录的结论/);
assert.doesNotMatch(missingLead, /全文末段保留|最新原稿的判断/);
assert.match(renderHome(), /href="\/reports\/fixture-report"/, 'the previous registered report remains a separate recent item');
assert.doesNotMatch(renderReportState({ ...modelDraft, has_model_draft: false }), /href="\/reports\/drafts\//);
const noAttemptDate = renderReportState({ latest_status: 'unavailable', latest_reason: 'input_validation_blocked' });
assert.match(noAttemptDate, /最近一次的研究数据未通过核验/);
assert.doesNotMatch(noAttemptDate, /2026-10-06 的研究任务|本期.*未通过/);
const verified = renderReportState({ status: 'current', latest_status: 'available', bias: 'bullish' });
assert.match(verified, /本期对黄金的判断为偏多/);
assert.doesNotMatch(renderHome(), /查看历史研究|本期研究暂缺|历史候选稿|仅供复盘/);
assert.doesNotMatch(renderReportState({ status: 'current', latest_status: 'available', bias: 'bullish', output_mode: 'candidate' }), /本期对黄金的判断/);
const timedOut = renderReportState({ status: 'unavailable', report_id: null }, 'timeout');
assert.match(timedOut, /暂时无法读取报告/);
assert.doesNotMatch(timedOut, /暂无可读报告|黄金研究报告<svg|href="\/reports\/fixture-report"/);
goldRequest = { data: null, loading: false, error: new Error('initial failed'), refetch() {} };
html = render(React.createElement(GoldWorkspacePanel));
assert.ok(html.includes('读取失败') && html.includes('读取最新观测'));
assert.ok(!html.includes('全文末段保留 4023.75'));
goldRequest.error = null;
const emptyDashboard = render(React.createElement(GoldWorkspacePanel));
assert.match(emptyDashboard, /data-workspace-state="empty"/, 'empty workspace must expose its real DOM state');
assert.match(emptyDashboard, /工作台判断、策略和因子尚未可用/, 'empty workspace must show the current empty-state copy');
assert.match(emptyDashboard, /读取工作台/, 'empty workspace must keep its explicit workspace retry/read action');
assert.match(emptyDashboard, /已返回的独立证据仍可查看/, 'independent evidence status must remain visible while workspace is empty');
assert.doesNotMatch(emptyDashboard, /黄金观测尚未可用/, 'legacy generic empty-state copy must not return');
goldRequest.loading = true;
const loadingDashboard = render(React.createElement(GoldWorkspacePanel));
assert.match(loadingDashboard, /data-workspace-state="loading"/, 'loading workspace must expose its real DOM state');
assert.match(loadingDashboard, /正在读取工作台判断、策略和因子/, 'loading workspace must show the current loading copy');
assert.match(loadingDashboard, /已返回的独立证据先行显示/, 'independent evidence status must remain visible while workspace loads');
assert.doesNotMatch(loadingDashboard, /当前研究判断/, 'loading workspace must not render a current research judgment');
console.log('Dashboard research brief: real current-page SSR, full text/numbers, independent clocks, Beijing dates, same report/navigation, frozen/error/loading/empty and no Jin10/event flash imports passed.');
