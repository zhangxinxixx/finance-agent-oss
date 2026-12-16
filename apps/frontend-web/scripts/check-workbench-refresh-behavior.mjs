import { QueryClient } from '@tanstack/react-query';
import assert from 'node:assert/strict';
import { hookRunner, loader, liveModel, deferred, tick, React, renderToStaticMarkup } from './strategy-test-harness.mjs';

// Run the real panel and all three read hooks. Only transport, the analysis
// completion signal and child rendering are replaced; no server job is started.
const offline = loader({ '@/adapters/apiClient': { fetchJson() { throw new Error('network forbidden'); } } });
const { normalizeGoldWorkspace } = offline('@/adapters/goldWorkspace');
const live = await liveModel();
const calls = { workspace: 0, options: 0, live: 0, market: 0, fedLatest: 0, fedHistory: 0, cme: 0, calendar: 0 };
const listeners = new Map(), intervals = new Map(), timeouts = new Map();
let timerId = 0, completed, failCme = false, archivePending = null;
const window = {
  setInterval(fn, ms) { const id = ++timerId; intervals.set(id, { fn, ms }); return id; },
  clearInterval(id) { intervals.delete(id); },
  setTimeout(fn, ms) { const id = ++timerId; timeouts.set(id, { fn, ms }); return id; },
  clearTimeout(id) { timeouts.delete(id); },
  addEventListener(key, fn) { const set = listeners.get(key) ?? new Set(); set.add(fn); listeners.set(key, set); },
  removeEventListener(key, fn) { listeners.get(key)?.delete(fn); },
  cancelAnimationFrame() {},
};
const document = { visibilityState: 'visible', addEventListener: window.addEventListener, removeEventListener: window.removeEventListener };
const stamp = count => `2026-10-21T02:${String(count).padStart(2, '0')}:00Z`;
const workspaceData = count => normalizeGoldWorkspace({ schema_version: 'gold_workspace.v1', generated_at: stamp(count), price: { value: 2700 + count, unit: 'USD/oz' }, factors: [], research: { status: 'current', run_id: 'completed-research', report_id: 'synthetic-report', snapshot_id: 'synthetic-snapshot', trade_date: '2026-10-21', narrative: '测试研究，无交易含义', topics: [] } });
const components = {};
const mocks = {
  'react-router-dom': { Link() { return null; } },
  '@/adapters/goldWorkspace': {
    async fetchGoldWorkspace(options) {
      calls.workspace += 1;
      if (calls.workspace > 1) assert.equal(options.force, true, 'explicit read bypasses prior workspace flight/cache');
      return workspaceData(calls.workspace);
    },
    async fetchGoldWorkspaceOptions(options = {}) {
      calls.options += 1;
      if (calls.options > 1) assert.equal(options.force, true, 'explicit read refreshes only the options projection');
      return { cme_structure: { status: 'reference', coordinate: 'GC futures' }, read_status: { options: 'completed' } };
    },
  },
  '@/adapters/liveStrategy': { async fetchLiveStrategy() { calls.live += 1; return { ...live, updated_at: stamp(calls.live) }; } },
  '@/adapters/marketMonitor': { async fetchMarketMonitorHistory() { calls.market += 1; return { generated_at: stamp(calls.market), series: [] }; } },
  '@/adapters/cmeOptions': { async fetchCMEOptionsDecision() {
    calls.cme += 1;
    if (failCme) throw new Error('injected CME failure');
    return { status: 'partial', meta: { current_trade_date: stamp(calls.cme) } };
  } },
  '@/adapters/apiClient': { async fetchJson(path) {
    if (path === '/api/market/fedwatch/latest') { calls.fedLatest += 1; return { as_of: stamp(calls.fedLatest) }; }
    if (path.startsWith('/api/market/fedwatch/history')) {
      calls.fedHistory += 1;
      return archivePending ? archivePending.promise : { items: [{ as_of: stamp(calls.fedHistory), meetings: [] }] };
    }
    if (path === '/api/events/calendar-summary') { calls.calendar += 1; return { generated_at: stamp(calls.calendar), events: [] }; }
    throw new Error(`Unexpected transport ${path}`);
  } },
  '@/hooks/useGoldAnalysisRefresh': { useGoldAnalysisRefresh(callback) {
    completed = callback;
    return { busy: false, phase: 'idle', message: '', start() { throw new Error('analysis start forbidden'); } };
  } },
};
for (const [module, names] of Object.entries({
  '@/components/gold-workspace/WorkbenchTopicGrid': ['WorkbenchTopicGrid'],
  '@/components/gold-workspace/WorkbenchStrategySummary': ['WorkbenchStrategySummary'],
  '@/components/reports/MarkdownViewer': ['MarkdownViewer'],
  '@/components/shared/ResearchDetails': ['ResearchDetails'],
})) {
  mocks[module] = Object.fromEntries(names.map(name => { const component = () => null; components[name] = component; return [name, component]; }));
  if (module.includes('/gold-workspace/')) mocks[`./${module.split('/').at(-1)}`] = mocks[module];
}
function nodes(value) {
  if (!value || typeof value !== 'object') return [];
  if (Array.isArray(value)) return value.flatMap(nodes);
  return [value, ...nodes(value.props?.children)];
}
const find = (tree, predicate) => nodes(tree).find(predicate);
const readButton = tree => find(tree, node => node.type === 'button' && node.props.title?.includes('策略摘要'));
const grid = tree => find(tree, node => node.type === components.WorkbenchTopicGrid).props;
const summary = tree => find(tree, node => node.type === components.WorkbenchStrategySummary).props;
const runner = hookRunner('@/components/gold-workspace/GoldWorkspacePanel', 'GoldWorkspacePanel', mocks, { window, document }, new QueryClient());
async function settle() { for (let i = 0; i < 6; i++) { await tick(); runner.flush(); } return runner.flush(); }
runner.render({}); runner.flush();
let tree = await settle();
assert.equal(calls.workspace, 1, 'first paint reads the light workspace once');
assert.equal(calls.options, 1, 'option structure follows without a second workspace read');
assert.ok(Object.entries(calls).every(([, count]) => count === 1), JSON.stringify(calls));
assert.equal(readButton(tree).props.disabled, false);

readButton(tree).props.onClick(); runner.flush(); tree = await settle();
assert.ok(Object.entries(calls).every(([, count]) => count === 2), 'top button refreshes every promised GET source, including the options projection');
assert.equal(grid(tree).evidence.fedwatch.history.data[0].as_of, stamp(2));
assert.equal(grid(tree).evidence.calendar.data.generated_at, stamp(2));
assert.equal(summary(tree).live.updated_at, stamp(2));

failCme = true;
readButton(tree).props.onClick(); runner.flush(); tree = await settle();
assert.equal(grid(tree).evidence.cme.data.meta.current_trade_date, stamp(2), 'failed source retains prior data');
assert.match(grid(tree).evidence.cme.error.message, /CME failure/);
assert.equal(grid(tree).evidence.fedwatch.data.as_of, stamp(3), 'one failure does not prevent a peer update');
assert.equal(grid(tree).evidence.calendar.data.generated_at, stamp(3));
assert.equal(summary(tree).live.updated_at, stamp(3));
assert.equal(readButton(tree).props.disabled, false, 'settled failures permit retry');

failCme = false; archivePending = deferred();
readButton(tree).props.onClick(); runner.flush(); tree = await settle();
assert.equal(grid(tree).evidence.cme.data.meta.current_trade_date, stamp(4));
assert.equal(grid(tree).evidence.cme.isLoading, false);
assert.equal(grid(tree).evidence.fedwatch.history.isLoading, true, 'slow archive remains independently loading');
assert.equal(readButton(tree).props.disabled, true, 'prevent another full manual read while archive is pending');
archivePending.resolve({ items: [{ as_of: stamp(4), meetings: [] }] });
archivePending = null; tree = await settle();

const completion = completed('completed-research'); runner.flush(); await completion; tree = await settle();
assert.ok(Object.entries(calls).every(([, count]) => count === 5), 'analysis completion refreshes all visible models, not workspace alone');
assert.equal(await completion, true);
assert.equal(grid(tree).evidence.fedwatch.history.data[0].as_of, stamp(5));
const mismatch = completed('different-research'); runner.flush();
assert.equal(await mismatch, false, 'read completion still requires the requested research identity');
tree = await settle();

const beforePoll = { ...calls };
// Advance the one-minute clock, independent of the timer callback implementation.
for (const timer of intervals.values()) {
  if (timer.ms === 60000) timer.fn();
}
tree = await settle();
assert.equal(calls.fedHistory, beforePoll.fedHistory, 'lightweight polling never re-downloads the archive');
assert.ok(calls.fedLatest > beforePoll.fedLatest, 'lightweight evidence still updates');

const beforeFrozen = { ...calls };
runner.render({ frozenReading: { workspace: workspaceData(6), expandedSections: [], scrollTop: 0 } });
runner.flush(); tree = await settle();
assert.equal(readButton(tree), undefined);
assert.equal(await completed('completed-research'), false);
assert.deepEqual(calls, beforeFrozen, 'frozen reading and completion callback issue no requests');
runner.unmount();

// A slow CME structure read cannot hold the first readable workspace hostage.
const primary = deferred(), optionsRead = deferred();
const phases = [];
const optionsPayload = marker => ({
  cme_structure: { status: 'reference', coordinate: 'GC futures', marker },
  read_status: { options: 'completed' },
});
const phased = hookRunner('@/hooks/useGoldWorkspace', 'useGoldWorkspace', {
  '@/adapters/goldWorkspace': {
    fetchGoldWorkspace(options) {
      phases.push(options.includeOptions);
      return primary.promise;
    },
    fetchGoldWorkspaceOptions() {
      phases.push('options');
      return optionsRead.promise;
    },
  },
}, { window, document }, new QueryClient());
phased.render(true); phased.flush();
assert.deepEqual(phases, [false]);
primary.resolve(workspaceData(1));
await tick(); let partial = phased.flush();
assert.equal(partial.data.generated_at, stamp(1));
assert.equal(partial.loading, false);
assert.equal(partial.enriching, true);
assert.deepEqual(phases, [false, 'options']);
optionsRead.resolve(optionsPayload('walls'));
await tick(); partial = phased.flush();
assert.equal(partial.data.generated_at, stamp(1), 'options read must keep the first workspace');
assert.equal(partial.data.cme_structure.marker, 'walls');
assert.equal(partial.enriching, false);
phased.unmount();
assert.equal(phased.writesAfterUnmount, 0);

// A forced options read supersedes an older structure projection.
const quick = deferred(), oldOptions = deferred(), newOptions = deferred();
let optionReads = 0;
const racing = hookRunner('@/hooks/useGoldWorkspace', 'useGoldWorkspace', {
  '@/adapters/goldWorkspace': {
    fetchGoldWorkspace() { return quick.promise; },
    fetchGoldWorkspaceOptions() {
      return ++optionReads === 1 ? oldOptions.promise : newOptions.promise;
    },
  },
}, { window, document }, new QueryClient());
racing.render(true); racing.flush(); quick.resolve(workspaceData(1));
await tick(); let racingState = racing.flush();
const forced = racingState.refetch({ force: true });
newOptions.resolve(optionsPayload('new')); await forced; await tick(); racingState = racing.flush();
oldOptions.resolve(optionsPayload('old')); await tick(); racingState = racing.flush();
assert.equal(racingState.data.generated_at, stamp(1), 'options read must not replace workspace research');
assert.equal(racingState.data.cme_structure.marker, 'new', 'obsolete structure cannot overwrite a forced read');
assert.equal(racingState.enriching, false);
racing.unmount();

// Units are semantic, not interchangeable percent decorations.
const { WorkbenchMarketTicker } = offline('@/components/gold-workspace/WorkbenchMarketTicker');
const tickerData = normalizeGoldWorkspace({ schema_version: 'gold_workspace.v1', generated_at: stamp(1), price: { value: 0, change: 1, change_unit: 'percentage_points' }, factors: [
  { key: 'REAL10Y', value: 1.5, unit: '%', change: 0.12, change_unit: 'percentage_points', change_window: '1d' },
  { key: 'DXY', value: 100, unit: 'index', change: 0.3, change_unit: 'percent', change_window: '1d' },
  { key: 'US10Y', value: 4.2, unit: '%', change: 2, change_unit: 'bp', change_window: '1d' },
] });
const html = renderToStaticMarkup(React.createElement(WorkbenchMarketTicker, { data: tickerData, reviewOnly: false }));
assert.match(html, /0\.12 百分点/);
assert.match(html, /0\.30 %/);
assert.match(html, /2\.00 bp/);
assert.match(html, /1\.00 百分点/);
console.log('Workbench refresh: all 7 read sources, completion identity, retained failures, independent loading, archive cadence, frozen no-GET and unit semantics passed; real network calls = 0.');
