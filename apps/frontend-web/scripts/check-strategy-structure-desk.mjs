import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { React, renderToStaticMarkup, loader, hookRunner, tick } from './strategy-test-harness.mjs';
import { classifyPageRequest } from '../src/adapters/pageDataBoundary.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const pageSource = readFileSync(resolve(root, 'src/pages/StrategyPage.tsx'), 'utf8');
const text = (html) => html.replace(/<[^>]*>/g, '');

assert.equal(classifyPageRequest('/api/xauusd-structure/latest?asset=XAUUSD').allowed, true);
assert.equal(classifyPageRequest('/api/xauusd-structure/replay').allowed, true);
assert.match(pageSource, /useState<StrategyView>\(strategyNavigation \? "current" : "short"\)/);
assert.match(pageSource, /import\("@\/components\/strategy\/StrategyStructureDesk"\)/);
assert.doesNotMatch(pageSource, /from "@\/components\/strategy\/StrategyStructureDesk"/);
assert.match(pageSource, /label: "数据证据"[\s\S]*label: "看盘与分析"/);
assert.match(pageSource, /<LiveStrategyWorkspace/);

const load = loader({
  react: React,
  'react-router-dom': { useLocation: () => ({ state: null }) },
  '@/components/strategy/SessionStrategyDesk': { SessionStrategyDesk: () => React.createElement('section', null, '日内短线测试区') },
  '@/hooks/useIntradayPlan': { useIntradayPlan: () => ({ isPending: true }) },
  '@/hooks/useLiveStrategy': { useLiveStrategy: () => ({ data: null, isLoading: false, error: null, refetch() {}, now: new Date(), refreshMs: 0 }) },
  '@/hooks/useGoldAnalysisRefresh': { useGoldAnalysisRefresh: () => ({ phase: 'idle', message: '', busy: false, start() {} }) },
  '@/adapters/goldWorkspace': { fetchGoldWorkspace: async () => ({ research: { run_id: 'synthetic-run', status: 'available' } }) },
  '@/hooks/useStrategy': { useStrategy: () => ({ data: null, isLoading: false, isError: false, error: null, selectedStrategyCardId: null, isDetailLoading: false, detailError: null, isTraceLoading: false, traceError: null, assetOptions: [], selectStrategyCard() {}, refetch() {} }) },
  '@/hooks/useStrategyPageState': { DEFAULT_STRATEGY_ASSET: 'XAUUSD', useStrategyPageState: () => ({ selectedWindow: 'all', setSelectedWindow() {}, setSelectedRegime() {}, assetTabs: [], regimeTabs: [], activeRegime: 'all', selectedAssetSummary: null, visibleHistory: [], selectedWindowLabel: '全部', selectedRegimeLabel: '全部' }) },
  '@/hooks/useShadowEvaluation': { useLatestShadowEvaluation: () => ({ data: null, isLoading: false, error: null, refetch() {} }) },
  '@/hooks/useShadowEvaluationHistory': { useShadowEvaluationHistory: () => ({ data: null, isLoading: false, error: null, refetch() {} }) },
});
const pageHtml = renderToStaticMarkup(React.createElement(load('@/pages/StrategyPage').StrategyPage));
assert.match(text(pageHtml), /看盘与分析/);
assert.match(text(pageHtml), /当前策略/);
assert.match(text(pageHtml), /日内短线测试区/);
assert.doesNotMatch(pageHtml, /strategy-structure-desk/);

let seen = null;
const apiLoad = loader({
  '@/adapters/apiClient': {
    fetchJson: async (path, init) => {
      seen = { path, init };
      return { job_id: 'job-1', status: 'accepted', entry_permission: false };
    },
  },
});
const api = apiLoad('@/adapters/xauusdStructure');
await api.fetchXauusdStructure();
assert.equal(seen.path, '/api/xauusd-structure/latest?asset=XAUUSD');
assert.equal(seen.init, undefined);
await api.retryXauusdStructure('a'.repeat(64), 'twelvedata_xauusd', 'b'.repeat(64));
assert.equal(seen.path, '/api/xauusd-structure/replay');
assert.equal(seen.init.method, 'POST');
const body = JSON.parse(seen.init.body);
assert.equal(body.confirm, 'replay_stored_bars');
assert.equal(body.interpret, true);
assert.equal(body.event_id, 'a'.repeat(64));
assert.equal(body.evidence_hash, 'b'.repeat(64));
await api.replayXauusdStructure('twelvedata_xauusd');
const replayBody = JSON.parse(seen.init.body);
assert.equal(replayBody.interpret, false);
assert.equal(replayBody.event_id, undefined);
assert.equal(replayBody.evidence_hash, undefined);

const reads = [];
const jobs = [];
const intervals = [];
const cleared = [];
let jobState = { job_id: 'job-1', status: 'running', entry_permission: false };
const model = {
  schema_version: 'xauusd_structure_read.v1', asset: 'XAUUSD', source_family: 'twelvedata_xauusd',
  as_of: '2026-11-27T02:01:37+00:00', scanned_at: '2026-11-27T02:01:40+00:00', status: 'stale', freshness: 'stale',
  stance: 'wait', stance_label: '等待', structure_stance: 'veto', structure_stance_label: '否决', reason: 'market_stale',
  entry_permission: false, formal_qualification: 'not_granted', qualification_note: '研究不是交易资格。',
  timeframes: {}, higher_timeframe: {}, background_4h: {}, chart_boundary: {
    chart_symbol: 'OANDA:XAUUSD', chart_provider: 'TradingView', system_source_family: 'twelvedata_xauusd',
    same_source: false, same_clock: false, note: '来源不同。',
  },
  events: [],
};
const seenViews = [];
const runner = hookRunner('@/components/strategy/StrategyStructureDesk', 'StrategyStructureDesk', {
  './StrategyStructureDeskView': { StrategyStructureDeskView(props) { seenViews.push(props); return null; } },
  '@/adapters/xauusdStructure': {
    fetchXauusdStructure: async () => { reads.push('latest'); return model; },
    fetchXauusdStructureJob: async (id) => { jobs.push(id); return jobState; },
    replayXauusdStructure: async () => ({ job_id: 'job-1', status: 'accepted', entry_permission: false }),
    retryXauusdStructure: async (eventId, sourceFamily, evidenceHash) => {
      jobs.push({ eventId, sourceFamily, evidenceHash });
      return { job_id: 'job-2', status: 'accepted', entry_permission: false };
    },
  },
}, {
  window: {
    setInterval(fn, ms) { const id = intervals.length + 1; intervals.push({ id, fn, ms }); return id; },
    clearInterval(id) { cleared.push(id); },
  },
});
runner.render();
runner.flush();
await tick();
const mounted = runner.render();
assert.equal(reads.length, 1);
assert.ok(intervals.some((item) => item.ms === 15000));
assert.equal(mounted.props.busy, false);
assert.equal(typeof mounted.props.onRefresh, 'function');
assert.equal(typeof mounted.props.onReplay, 'function');
mounted.props.onRefresh();
runner.flush();
await tick();
runner.render();
assert.equal(reads.length, 2);
mounted.props.onReplay();
await tick();
const replaying = runner.render();
assert.equal(replaying.props.busy, true);
runner.flush();
assert.ok(intervals.some((item) => item.ms === 2000));
jobState = { job_id: 'job-1', status: 'ok', entry_permission: false };
intervals.find((item) => item.ms === 2000).fn();
await tick();
runner.flush();
await tick();
const settled = runner.render();
assert.equal(settled.props.busy, false);
assert.ok(reads.length >= 3);
settled.props.onRetry('event-1', 'c'.repeat(64));
await tick();
const retrying = runner.render();
assert.equal(retrying.props.retrying, 'event-1');
assert.equal(retrying.props.busy, true);
assert.equal(jobs.at(-1).evidenceHash, 'c'.repeat(64));
runner.unmount();
assert.ok(cleared.length >= 1);

const chartLoad = loader();
const DeskView = chartLoad('@/components/strategy/StrategyStructureDeskView').StrategyStructureDeskView;
const oldHour = {
  event_id: 'old-hour', evidence_hash: 'older', kind: 'confirmation_1h', timeframe: '1h', direction: 'bearish',
  source: 'twelvedata_xauusd_1h', event_close_time: '2026-11-18T01:00:00Z', available_at: '2026-11-28T08:24:17Z',
  swing_price: 180, close_price: 173, research: { status: 'missing' }, reversal_conditions: [],
};
const lastBreak = {
  ...oldHour, event_id: 'recent-break', kind: 'breakout_15m', timeframe: '15m', direction: 'bullish',
  source: 'twelvedata_xauusd_15m', event_close_time: '2026-11-27T19:45:00Z', available_at: '2026-11-28T08:24:15Z',
  swing_price: 105.25, close_price: 108.75,
};
const lastBar = { latest_close: '2026-11-27T22:00:00Z', latest_close_price: 112.5, timeframe: '15m', source: lastBreak.source, freshness: 'stale' };
function renderDesk(frame, overrides = {}) {
  return renderToStaticMarkup(React.createElement(DeskView, {
    model: { ...model, events: [oldHour, lastBreak], timeframes: { '15m': frame }, ...overrides },
    error: null, notice: null, retrying: null, onRetry() {}, onRefresh() {},
  }));
}
const staleDesk = renderDesk(lastBar);
assert.match(staleDesk, /等待新的15分钟收盘/);
assert.match(staleDesk, /112\.50/);
assert.doesNotMatch(staleDesk, /aria-label="所选事件"|<iframe|最近入库/);
assert.ok(staleDesk.indexOf('event-recent-break') < staleDesk.indexOf('event-old-hour'), 'late backfills must stay at their market close on the timeline');
assert.match(renderDesk({ ...lastBar, latest_close_price: undefined }), /收盘价未提供/);
assert.match(renderDesk({ ...lastBar, latest_close_price: 0 }), /class="structure-reading-level is-zero"[^>]*>0</);
const freshDesk = text(renderDesk({ ...lastBar, freshness: 'fresh', stance_event_id: lastBreak.event_id }, {
  status: 'available', freshness: 'fresh', stance_label: '突破跟随候选', reason: 'breakout_15m',
}));
assert.match(freshDesk, /本次研判的结构位105\.25/);
assert.doesNotMatch(text(staleDesk), /本次研判的结构位/);
const plain = renderToStaticMarkup(React.createElement(chartLoad('@/components/charts/TradingViewChart').TradingViewChart, {}));
assert.match(plain, />15m</);
assert.match(plain, />1h</);
assert.match(plain, />4h</);
assert.doesNotMatch(plain, />5m</);
console.log('strategy structure desk ok');
