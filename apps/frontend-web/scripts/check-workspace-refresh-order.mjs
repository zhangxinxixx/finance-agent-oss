import { QueryClient } from '@tanstack/react-query';
import assert from 'node:assert/strict';
import { hookRunner, deferred, loader, tick } from './strategy-test-harness.mjs';

const requests = [];
const noop = () => {};
const payload = id => ({
  schema_version: 'gold_workspace.v1',
  generated_at: '2026-10-24T05:00:00Z',
  price: { value: 1234 },
  factors: [],
  read_status: { quotes: 'completed', macro: 'completed', research: 'completed', options: 'completed' },
  cme_structure: { status: 'unavailable', coordinate: 'GC futures', levels: [] },
  research: {
    status: 'historical', report_id: id, run_id: id, snapshot_id: id,
    trade_date: '2026-10-24', narrative: `合成测试研究 ${id}`, summary: id,
  },
});
const runner = hookRunner('@/hooks/useGoldWorkspace', 'useGoldWorkspace', {
  '@/adapters/apiClient': { fetchJson(url) {
    const gate = deferred();
    requests.push({ url, gate });
    return gate.promise;
  } },
}, {
  window: { setInterval: () => 1, clearInterval: noop, addEventListener: noop, removeEventListener: noop },
  document: { visibilityState: 'visible', addEventListener: noop, removeEventListener: noop },
}, new QueryClient());

runner.render(true);
let state = runner.flush();
assert.equal(requests[0].url, '/api/gold/workspace?include_options=false');

const refreshing = state.refetch({ force: true });
assert.equal(requests[1].url, '/api/gold/workspace?include_options=false&refresh=true');
requests[1].gate.resolve(payload('after-commit'));
await tick();
state = runner.flush();
assert.equal(state.data.research.run_id, 'after-commit');
assert.equal(state.enriching, true);
const optionsPath = '/api/gold/workspace/options';
assert.equal(requests[2].url, optionsPath + '?refresh=true');
requests[2].gate.resolve(payload('after-commit'));
await refreshing;
await tick();
state = runner.flush();
assert.equal(state.data.research.run_id, 'after-commit');
assert.equal(state.enriching, false);

requests[0].gate.resolve(payload('before-commit'));
await tick();
state = runner.flush();
assert.equal(state.data.research.run_id, 'after-commit', 'late initial GET must not overwrite the forced read');
assert.equal(requests.length, 3, 'superseded initial read must not start another enrichment');

const staleRefresh = state.refetch();
const currentRefresh = state.refetch({ force: true });
requests[4].gate.resolve(payload('after-commit'));
await tick();
requests[5].gate.resolve(payload('after-commit'));
await currentRefresh;
requests[3].gate.reject(new Error('superseded refresh failure'));
assert.equal(await staleRefresh, null);
assert.equal(runner.flush().error, null);

const optionsFailure = new Error('CME workspace refresh failure');
const incompleteRefresh = runner.flush().refetch();
requests[6].gate.resolve(payload('new-base'));
await tick();
requests[7].gate.reject(optionsFailure);
assert.equal(await incompleteRefresh, null);
assert.equal(runner.flush().data.research.run_id, 'new-base');
assert.equal(runner.flush().error, optionsFailure);
runner.unmount();
assert.equal(runner.writesAfterUnmount, 0);
console.log('Workspace refresh ordering: force reaches server and late old responses cannot overwrite new research.');

// Only completed, source-bound CME projections may supply a GC structure level.
const cme = { status: 'historical', coordinate: 'GC futures', trade_date: '2026-10-23', version_type: 'PRELIM',
  source_refs: [{source:'fixture'}], levels: [{ role:'primary_resistance', label:'压力墙', meaning:'测试公告结构',
    coordinate:'GC futures', expiry:'DEC26', price:4000 }] };
const compact = { read_status:{options:'completed'}, cme_structure:cme };
let response = compact;
const { fetchGoldWorkspaceOptions } = loader({ '@/adapters/apiClient': { async fetchJson(url) {
  assert.equal(url, optionsPath);
  return response;
} } })('@/adapters/goldWorkspace');
const compactRead = await fetchGoldWorkspaceOptions();
assert.equal(compactRead.cme_structure.levels[0].price, 4000);
response = { ...compact, cme_structure:{...cme,status:'unavailable',reason:'source_changed',message:'已发布公告来源变更'} };
const blockedRead = await fetchGoldWorkspaceOptions();
assert.equal(blockedRead.cme_structure.levels.length, 0);
assert.equal(blockedRead.cme_structure.message, '已发布公告来源变更');
response = { ...compact, cme_structure:{...cme, source_refs:[]} };
assert.equal((await fetchGoldWorkspaceOptions()).cme_structure.levels.length, 0);
response = { ...compact, read_status:{options:'timeout'} };
assert.equal((await fetchGoldWorkspaceOptions()).cme_structure.status, 'unavailable');
response = { ...compact, read_status:{options:'not_requested'} };
await assert.rejects(fetchGoldWorkspaceOptions(), /有效读取状态/);

// Home, analysis and risk use this same light projection. Reuse it immediately,
// but never satisfy a topic-enabled read with a projection that omitted topics.
const client = new QueryClient();
const light = { includeOptions: false, includeTopics: false, includeCommentary: false };
const topic = { ...light, includeTopics: true };
const calls = [];
const mount = (options, enabled = true) => {
  const h = hookRunner('@/hooks/useGoldWorkspace', 'useGoldWorkspace', {
    '@/adapters/goldWorkspace': { async fetchGoldWorkspace(projection) {
      calls.push(projection);
      return payload(projection.includeTopics ? 'topic' : 'light');
    } },
  }, {}, client);
  h.render(enabled, options); h.flush(); return h;
};
const seed = mount(light); await tick();
assert.equal(seed.flush().data.research.run_id, 'light'); seed.unmount();
const warm = mount(light);
assert.equal(warm.flush().data.research.run_id, 'light'); assert.equal(calls.length, 1);
await warm.flush().refetch(); await tick();
assert.equal(warm.flush().data.research.run_id, 'light'); assert.equal(calls.length, 2);
warm.unmount();
const other = mount(topic); await tick();
assert.equal(other.flush().data.research.run_id, 'topic'); assert.equal(calls.length, 3);
other.unmount();
const frozen = mount(light, false); await tick();
assert.equal(frozen.flush().data, null); assert.equal(calls.length, 3); frozen.unmount();
console.log('Workspace navigation: cached home projection, exact topic variant, explicit refresh and frozen isolation passed.');

const ratesClient = new QueryClient();
const ratesError = new Error('workspace refresh failure');
let nextWorkspace = payload('retained');
const rates = hookRunner('@/hooks/useGoldWorkspace', 'useGoldWorkspace', {
  '@/adapters/goldWorkspace': { async fetchGoldWorkspace() {
    if (nextWorkspace instanceof Error) throw nextWorkspace;
    return nextWorkspace;
  } },
}, {}, ratesClient);
rates.render(true, light);
rates.flush();
await tick();
const retained = rates.flush().data;
nextWorkspace = ratesError;
assert.equal(await rates.flush().refetch(), null);
assert.equal(rates.flush().data, retained, 'manual refresh failure preserves the loaded snapshot');
assert.equal(rates.flush().error, ratesError);
nextWorkspace = payload('recovered');
await ratesClient.invalidateQueries({ queryKey: ['gold-workspace'] });
assert.equal(rates.flush().data.research.run_id, 'recovered');
assert.equal(rates.flush().error, null, 'a successful automatic read clears the manual failure');
nextWorkspace = ratesError;
await rates.flush().refetch();
assert.equal(rates.flush().error, ratesError);
nextWorkspace = payload('manual-recovery');
await rates.flush().refetch();
assert.equal(rates.flush().data.research.run_id, 'manual-recovery');
assert.equal(rates.flush().error, null, 'a successful manual read clears the manual failure');
rates.unmount();
ratesClient.clear();
