import assert from 'node:assert/strict';
import { React, renderToStaticMarkup, loader, liveModel } from './strategy-test-harness.mjs';

const cmeReason = '公告字段核对未通过，请核对原始持仓记录。';
const cme = await loader({ '@/adapters/apiClient': { fetchJson: async () => ({
  has_data: false, trade_date: '2026-10-05', wall_scores: [], error_reason: cmeReason,
}) } })('@/adapters/cmeOptions').fetchCMEOptionsData('2026-10-05');
assert.equal(cme.has_data, false);
assert.equal(cme.error_reason, cmeReason, 'normalization retains the specific backend reason instead of replacing it with a publication assumption');

async function cmeHttpFailure(body, date, status = 404) {
  const requests = [];
  // Exercise the real ApiError/fetchJson response handling with an offline
  // HTTP response, rather than inferring a business result from an error text.
  const client = loader({}, {
    Headers,
    fetch: async url => {
      requests.push(url);
      return new Response(body, { status });
    },
  })('./adapters/apiClient');
  const result = await loader({ '@/adapters/apiClient': client })('@/adapters/cmeOptions').fetchCMEOptionsData(date);
  assert.deepEqual(requests, [date ? `/api/options/snapshot?date=${date}` : '/api/options/snapshot']);
  assert.equal(result.has_data, false);
  return result;
}
const cme404 = await cmeHttpFailure(JSON.stringify({ detail: 'Options snapshot not found' }), '2026-10-06');
assert.equal(cme404.error_reason, '未找到所选交易日（2026-10-06）可读取的 CME 期权分析快照。');
const cmeLatest404 = await cmeHttpFailure(JSON.stringify({ detail: 'Options snapshot not found' }));
assert.equal(cmeLatest404.error_reason, '当前未找到可读取的 CME 期权分析快照。');
assert.doesNotMatch(cmeLatest404.error_reason, /当前交易日|尚未录入|原始/);

for (const [body, status] of [
  [JSON.stringify({ detail: 'Not Found' }), 404],
  ['<html>404 Not Found</html>', 404],
  ['not-json', 404],
  [null, 404],
  [JSON.stringify({ detail: 'Options snapshot not found' }), 500],
]) {
  const result = await cmeHttpFailure(body, '2026-10-06', status);
  assert.match(result.error_reason, status === 404 ? /接口不可用（404）/ : /数据读取失败/);
  assert.doesNotMatch(result.error_reason, /未找到.*分析快照|尚未录入|原始期权/);
}

const realClient = loader()('./adapters/apiClient');
for (const cause of [
  new Error('Proxy request failed (404)'),
  new realClient.ApiError('请求 /api/unrelated 失败 (404)', {
    status: 404, url: '/api/unrelated', responseBody: JSON.stringify({ detail: 'Options snapshot not found' }),
  }),
]) {
  const result = await loader({ '@/adapters/apiClient': {
    ApiError: realClient.ApiError, fetchJson: async () => { throw cause; },
  } })('@/adapters/cmeOptions').fetchCMEOptionsData('2026-10-06');
  assert.equal(result.has_data, false);
  assert.match(result.error_reason, cause instanceof realClient.ApiError ? /404/ : /连接失败/);
  assert.doesNotMatch(result.error_reason, /未找到.*分析快照|尚未录入|原始期权/);
}

const load = loader({ '@/adapters/apiClient': { fetchJson() { throw new Error('Network forbidden'); } } });
const { readableWarning } = load('@/lib/researchReading');
assert.equal(readableWarning(cme404.error_reason), cme404.error_reason, 'business 404 copy remains readable without asserting raw data ingestion state');
assert.equal(readableWarning(cmeLatest404.error_reason), cmeLatest404.error_reason);

const { LiveStrategyWorkspace } = load('@/components/strategy/LiveStrategyWorkspace');
const data = await liveModel();
data.feasibility.data_ready = false;
data.data_quality.warnings = ['unmapped_risk_alpha', 'unmapped_risk_beta', 'unmapped_risk_alpha'];
data.no_trade.reasons = ['unmapped_risk_beta', 'confirmed_price_event_required', 'no_directional_price_event'];
data.no_trade.waiting_conditions = ['unmapped_recovery_alpha', 'unmapped_recovery_beta', 'unmapped_recovery_alpha'];
data.feasibility.reasons = {};
const html = renderToStaticMarkup(React.createElement(LiveStrategyWorkspace, {
  data, isLoading: false, error: null, tradeDate: null, onRefresh() {},
}));
const strip = html.match(/<section class="live-strategy-risk-strip"[\s\S]*?<\/section>/)?.[0] ?? '';
for (const reason of ['unmapped_risk_alpha', 'unmapped_risk_beta', 'confirmed_price_event_required', 'no_directional_price_event']) {
  assert.equal(strip.split(`data-reason="${reason}"`).length - 1, 1, `risk ${reason} is retained once regardless of translated label`);
}
for (const reason of ['unmapped_recovery_alpha', 'unmapped_recovery_beta']) {
  assert.equal(strip.split(`data-recovery-reason="${reason}"`).length - 1, 1, `recovery ${reason} is retained once regardless of translated label`);
}

const { EventFlowTimelinePanel } = load('@/components/event-flow/EventFlowTimelinePanel');
const event = {
  id: 'fixture-event', date: '2026-10-21', time: '12:00', title: 'Original source headline about supply disruptions', desc: '',
  type: '地缘政治', importance: '高', status: '已公布', impact: '未评估',
  verification_status: 'single_source', verification_needed: ['oil_response', 'oil_response'],
  verification_chain: { has_official_source: false, missing_confirmations: ['oil_response', 'real_rates_response'] },
  primary_mainline: 'geopolitical_war_risk', source_refs: [], reference_count: 0, related_news_items: [],
};
const renderEvent = value => renderToStaticMarkup(React.createElement(EventFlowTimelinePanel, { timeline: [value] }));
let eventHtml = renderEvent(event);
assert.match(eventHtml, /<h3[^>]*>Original source headline about supply disruptions<\/h3>/, 'foreign events retain their actual identifying headline');
assert.match(eventHtml, /中文标题待补/, 'original titles are not presented as a Chinese translation');
assert.match(eventHtml, /摘要尚未提供/);
assert.ok(eventHtml.indexOf('<h3') < eventHtml.indexOf('黄金影响'), 'event content precedes impact metadata');
assert.ok(eventHtml.indexOf('待验证条件') < eventHtml.indexOf('查看主线、验证链与相关快讯'), 'pending conditions stay visible before evidence disclosure');
assert.equal((eventHtml.match(/<li>/g) ?? []).length, 2, 'exact duplicate confirmation codes appear once');
assert.doesNotMatch(eventHtml, /官方\/多源验证链/, 'the detailed chain is lazily mounted');
assert.doesNotMatch(eventHtml, /相关快讯依据/, 'related news stays in the disclosure');
assert.doesNotMatch(eventHtml, /查看事件列表/, 'no duplicate table of the same events');
assert.match(eventHtml, /事件时间 2026-10-21 12:00.*高重要性.*已公布.*简报定价.*来源验证.*独立来源.*引用.*转载/);
assert.equal(renderEvent({ ...event, desc: event.title }).split(event.title).length - 1, 1);
const longTitle = '隔离测试的中文事件标题'.repeat(10);
eventHtml = renderEvent({ ...event, title: longTitle, desc: '这是已提供的中文事件摘要。', verification_needed: [], verification_chain: null });
assert.ok(eventHtml.includes(longTitle), 'the primary headline is not mechanically truncated');
assert.match(eventHtml, /这是已提供的中文事件摘要。/);
assert.match(eventHtml, /未提供独立待验证条件/);
assert.doesNotMatch(eventHtml, /中文标题待补/);

const { EventFlowImpactAnalysisPanel } = load('@/components/event-flow/EventFlowImpactAnalysisPanel');
const renderImpact = validations => renderToStaticMarkup(React.createElement(EventFlowImpactAnalysisPanel, {
  timeline: validations.map((market_validation, i) => ({ ...event, id: String(i), title: `窗口样本${i}`, market_validation })),
  table: [], chain: [], sentiment: [], radar: [],
})).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
const zeroChange = { status: 'partial', pricing_status: 'priced', windows: { '30m': { XAUUSD: { pct_change: 0 } } } };
const emptyWindows = { status: 'unavailable', windows: {}, confirmation_summary: { observed_count: 0, contradicted_count: 0 } };
const noWindows = renderImpact([emptyWindows, { status: 'available', windows: { '5m': { XAUUSD: {} } } }]);
assert.match(noWindows, /有行情观测 0\/2/);
assert.match(noWindows, /窗口背离 —/);
assert.equal(noWindows.split('没有可核验的行情窗口').length - 1, 1);
assert.equal(noWindows.split('查看本事件验证记录').length - 1, 2);
const someWindows = renderImpact([emptyWindows, zeroChange, { ...zeroChange, status: 'error' }, { ...zeroChange, status: 'unavailable' }]);
assert.match(someWindows, /有行情观测 1\/4/);
assert.match(someWindows, /窗口背离 —/);
const withChecks = renderImpact([zeroChange, { ...zeroChange, confirmation_summary: { contradicted_count: 0 } }]);
assert.match(withChecks, /窗口背离 0\/1/);
assert.match(someWindows, /窗口样本1.*部分定价.*黄金 30分钟 0%/);
assert.equal(someWindows.split('黄金 30分钟 0%').length - 1, 1, 'failed and unavailable windows must not expose stale movements');
assert.match(someWindows, /行情窗口读取失败/);
assert.match(someWindows, /窗口样本3.*没有可核验的行情窗口/);
const { extractObservedEventWindowRows } = load('@/components/event-flow/eventEvidenceFormat');
const observedOnly = renderImpact([{ ...zeroChange, confirmation_summary: { observed_count: 1 } }]);
assert.match(observedOnly, /黄金 30分钟 0% 观测 1/);
assert.doesNotMatch(observedOnly, /观测 1 · 确认/);
assert.match(renderImpact([{ ...zeroChange, confirmation_summary: { confirmed_count: 0, contradicted_count: 0 } }]), /确认 0 · 背离 0/);
const [windowRow] = extractObservedEventWindowRows({ windows: { '30m': { XAUUSD: {
  baseline_time: '2026-12-10T12:00:00Z', after_time: '2026-12-10T12:30:00Z',
  baseline_close: 3000, after_close: 3000, source: 'twelvedata_xauusd_5m', pct_change: 0,
} } } });
assert.equal(windowRow.value, 0);
assert.equal(windowRow.afterClose, 3000);
assert.equal(windowRow.end, '2026-12-10T12:30:00Z');
assert.deepEqual(Array.from(windowRow.sources), ['twelvedata_xauusd_5m']);
const { aggregateEventAssets } = load('@/components/event-flow/eventFlowFormat');
const assets = aggregateEventAssets([{ assets: '黄金 / 美元/日元 / 黄金', impact: '未评估' }]);
assert.deepEqual(Array.from(assets, item => [item.name, item.count, item.dominant]), [['黄金', 1, '未评估'], ['美元/日元', 1, '未评估']]);

const { EventFlowOverviewPanel } = load('@/components/event-flow/EventFlowOverviewPanel');
const ev1 = {
  ...event,
  id: 'ev-1',
  title: 'Trading Day: Tech it away',
  desc: 'Tech shares pulled back on rising yield expectations.',
};
const ev2 = {
  ...event,
  id: 'ev-2',
  title: 'US sanctions Greece-, Panama-based law firm over aid to Iranian shipping',
  desc: 'Treasury Department designated maritime services firm.',
};
const overviewHtml = renderToStaticMarkup(React.createElement(EventFlowOverviewPanel, {
  data: {
    has_data: true,
    source: 'jin10',
    status: 'available',
    updated_at: '2026-10-21T12:00:00Z',
    timeline: [ev1, ev2],
    table: [],
    brief_summary: null,
  },
}));
assert.ok(overviewHtml.includes('Trading Day: Tech it away'), 'first English event title is retained in overview');
assert.ok(overviewHtml.includes('US sanctions Greece'), 'second English event title is retained in overview');
assert.doesNotMatch(overviewHtml, /<span[^>]*>原文事件<\/span>/, 'overview does not collapse distinct events to generic 原文事件');
assert.match(overviewHtml, /原文/, 'foreign badge is present in overview');
assert.match(overviewHtml, /中文标题待补/, 'shows notice that Chinese title is pending in overview');

console.log('UX review behavior passed: CME business 404 classification (dated/latest), non-business HTTP/proxy errors, reason preservation, reason-code identity, duplicate-code removal, original and long event titles, visible pending conditions and lazy evidence; external requests = 0.');

// The display path may show newer typed observations, never borrow older research.
const observationRequests = [];
const observationClient = loader({}, { Headers, fetch: async url => {
  observationRequests.push(url);
  return new Response(JSON.stringify(url.startsWith('/api/options/observations') ? {
    trade_date: '2026-10-22', observation_only: true, has_data: true, wall_scores: [], parameters: {},
    observed_open_interest: [{ expiry: 'DEC26', side: 'CALL', contracts: 2, open_interest: 0 },
      { expiry: 'DEC26', side: 'PUT', contracts: 1, open_interest: null }],
  } : { detail: { reason: 'publication_blocked' } }), { status: url.startsWith('/api/options/observations') ? 200 : 409 });
} })('./adapters/apiClient');
const currentObservation = await loader({ '@/adapters/apiClient': observationClient })('@/adapters/cmeOptions').fetchCMEOptionsData(undefined, true);
assert.equal(currentObservation.trade_date, '2026-10-22');
assert.equal(currentObservation.observation_only, true);
assert.equal(currentObservation.observed_open_interest[0].open_interest, 0);
assert.equal(currentObservation.observed_open_interest[1].open_interest, null);
assert.equal(currentObservation.gex.netgex_aggregate.net_gex, null);
assert.deepEqual(observationRequests, ['/api/options/observations', '/api/options/snapshot?date=2026-10-22']);
const blockedRequests = [];
const blockedObservationClient = loader({}, { Headers, fetch: async url => {
  blockedRequests.push(url);
  return new Response(JSON.stringify({ detail: { reason: 'source_not_ready' } }), { status: 409 });
} })('./adapters/apiClient');
const blockedObservation = await loader({ '@/adapters/apiClient': blockedObservationClient })('@/adapters/cmeOptions').fetchCMEOptionsData(undefined, true);
assert.equal(blockedObservation.has_data, false);
assert.deepEqual(blockedRequests, ['/api/options/observations'], 'bad newest observations cannot fall back to an older published report');
