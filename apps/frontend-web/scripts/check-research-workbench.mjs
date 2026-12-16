import { QueryClient } from '@tanstack/react-query';
// All DTOs are synthetic, isolated fixtures; no server or market data is used.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { React, renderToStaticMarkup, loader, hookRunner, deferred, tick } from './strategy-test-harness.mjs';
import { classifyPageRequest } from '../src/adapters/pageDataBoundary.mjs';
const fixture = JSON.parse(readFileSync(new URL('./fixtures/research-workbench/partial.synthetic.json', import.meta.url), 'utf8'));
assert.equal(fixture.synthetic, true);
const observation = { mode: 'observation' };
const frozen = { mode: 'frozen_research', snapshotId: 'synthetic/snapshot?exact', runId: 'synthetic-run', researchVersion: 'synthetic-version' };
const frozenDto = () => ({ ...structuredClone(fixture), mode: frozen.mode, identity: { snapshot_id: frozen.snapshotId, run_id: frozen.runId, content_hash: 'synthetic-hash', as_of: null, research_identity: { schema_version: 'research_identity.v1', snapshot_id: frozen.snapshotId, run_id: frozen.runId, research_version: frozen.researchVersion } } });
let response = fixture;
const calls = [];
const load = loader({ '@/adapters/apiClient': { async fetchJson(url, init) { calls.push({ url, init }); if (response instanceof Error) throw response; return structuredClone(response); } } });
const adapter = load('@/adapters/researchWorkbench');
const before = JSON.stringify(fixture);
const data = adapter.normalizeResearchWorkbench(fixture, observation);
assert.equal(data.factors.length, 23);
assert.equal(new Set(data.factors.map(f => f.id)).size, 23);
assert.equal(data.factors[0].facts[0].value, 0, 'zero is a real raw observation');
assert.equal(data.factors[0].facts[0].observed_at, null, 'generated_at never fills observed_at');
assert.equal(data.factors[0].impact_label, 'unknown', 'a mirror cannot promote stored direction');
assert.equal(data.factors[0].mechanism, null);
assert.equal(data.evidence_projection, null, 'no fabricated projection');
assert.equal(JSON.stringify(fixture), before, 'normalization does not mutate source DTO');
assert.equal(adapter.normalizeResearchWorkbench({ ...fixture, status: 'unavailable' }, observation).focus_factor_ids.length, 0);
assert.equal(adapter.normalizeResearchWorkbench({ ...fixture, status: 'unavailable' }, observation).factors[0].facts.length, 0);
for (const change of [{ schema_version: 'v99' }, { mode: 'frozen_research' }, { execution_allowed: true }, { factors: [...fixture.factors, fixture.factors[0]] }]) assert.throws(() => adapter.normalizeResearchWorkbench({ ...fixture, ...change }, observation));
assert.throws(() => adapter.researchWorkbenchUrl({ mode: 'frozen_research' }), /snapshot_id/);
assert.throws(() => adapter.researchWorkbenchUrl({ mode: 'frozen_research', snapshotId: ' exact ' }), /snapshot_id/);
const url = adapter.researchWorkbenchUrl(frozen);
const params = new URL(url, 'http://localhost').searchParams;
assert.equal(params.get('snapshot_id'), frozen.snapshotId); assert.equal(params.get('run_id'), frozen.runId);
assert.ok(!url.includes('latest'));
response = frozenDto(); await adapter.fetchResearchWorkbench(frozen);
assert.equal(calls[0].url, url);
for (const field of ['snapshot_id', 'run_id']) {
  const bad = frozenDto(); bad.identity[field] = 'another';
  assert.throws(() => adapter.normalizeResearchWorkbench(bad, frozen), /不同/);
}
const badVersion = frozenDto(); badVersion.identity.research_identity.research_version = 'another';
assert.throws(() => adapter.normalizeResearchWorkbench(badVersion, frozen), /不同/);
assert.throws(() => adapter.normalizeResearchWorkbench({ ...frozenDto(), status: 'mismatched' }, frozen), /错配/);
// Validate a real transported projection, rather than adding an unused import.
const invalidProjection = adapter.normalizeResearchWorkbench({ ...fixture, evidence_projection: { schema_version: 'unsupported' } }, observation);
assert.equal(invalidProjection.evidence_projection.schema_parsed, false);
assert.equal(invalidProjection.evidence_projection.projection.conclusions.length, 0);

const queue = [], hookCalls = [];
const runner = hookRunner('@/hooks/useResearchWorkbench', 'useResearchWorkbench', { '@/adapters/apiClient': { fetchJson(url, init) {
  const item = queue.shift(); hookCalls.push({ url, signal: init.signal }); assert.ok(item, `Unexpected ${url}`); return item.promise;
} } }, {}, new QueryClient());
const first = deferred(); queue.push(first);
assert.equal(runner.render(observation).loading, true); runner.flush();
first.resolve(fixture); await tick(); let state = runner.flush();
assert.equal(state.data.status, 'partial'); assert.equal(state.loading, false);
const failed = deferred(); queue.push(failed); state.refetch(); state = runner.flush(); assert.equal(state.loading, true);
failed.reject(Object.assign(new Error('synthetic schema unavailable'), { status: 503 })); await tick(); state = runner.flush();
assert.equal(state.data.factors.length, 23); assert.ok(state.error); assert.equal(state.closed, false);
const mismatch = deferred(); queue.push(mismatch); state.refetch(); runner.flush();
mismatch.reject(Object.assign(new Error('synthetic mismatched'), { status: 409 })); await tick(); state = runner.flush();
assert.equal(state.closed, true); assert.equal(state.data, null, '409 closes retained content');
const old = deferred(), next = deferred(); queue.push(old); state.refetch(); runner.flush();
queue.push(next); assert.equal(runner.render(frozen).data, null, 'selection change closes previous data before effects'); runner.flush();
assert.equal(hookCalls.at(-2).signal.aborted, true); assert.ok(hookCalls.at(-1).url.includes('snapshot_id='));
next.resolve(frozenDto()); await tick(); state = runner.flush(); assert.equal(state.data.identity.snapshot_id, frozen.snapshotId);
old.resolve(fixture); await tick(); state = runner.flush(); assert.equal(state.data.mode, 'frozen_research', 'late observation response cannot replace frozen research');
const empty = deferred(); queue.push(empty); state.refetch(); runner.flush(); empty.resolve({ ...frozenDto(), status: 'unavailable', identity: null }); await tick(); state = runner.flush();
assert.equal(state.data.status, 'unavailable'); assert.equal(state.error, null);
runner.unmount(); assert.equal(runner.writesAfterUnmount, 0);
const missing = hookRunner('@/hooks/useResearchWorkbench', 'useResearchWorkbench', { '@/adapters/apiClient': { fetchJson() { throw new Error('must not request observation fallback'); } } }, {}, new QueryClient());
missing.render({ mode: 'frozen_research' }); missing.flush(); await tick(); assert.equal(missing.flush().closed, true); missing.unmount();

const { StaticRouter } = await import('react-router-dom');
const panels = load('@/components/gold-workspace/ResearchWorkbenchPanels');
const render = (Component, props) => renderToStaticMarkup(React.createElement(StaticRouter, {}, React.createElement(Component, props)));
const html = render(panels.WorkbenchFactors, { data, selected: 'real' });
assert.equal((html.match(/data-factor-id=/g) ?? []).length, 23);
for (const factor of data.factors) assert.ok(html.includes(`id="factor-${factor.id}"`));
assert.ok(html.includes('来源 已关联依据记录')); assert.ok(html.includes('最终模型采用：待核验')); assert.doesNotMatch(html, /MUST_NOT_INFER_FROM_MIRROR|利多/);
const gap = render(panels.WorkbenchExplanation, { data }); assert.match(gap, /因果链与竞争解释/); assert.match(gap, /跨资产同窗响应/); assert.match(gap, /日频对照/); assert.ok(gap.includes('已存解释资料暂缺或尚待核验'));
const chartData = structuredClone(data);
chartData.sections.cross_asset_response = { window: 'synthetic-same-window', series: ['USD/oz', '%', 'index'].map((unit, i) => ({ label: `synthetic-${i}`, unit, source_id: 'synthetic-chart-source', points: [{ date: '2026-01-01', value: 0 }, { date: '2026-01-02', value: null }] })) };
const charts = render(panels.WorkbenchExplanation, { data: chartData });
for (const unit of ['USD/oz', '%', 'index']) assert.ok(charts.includes(unit));
assert.equal((charts.match(/aria-label="synthetic-[0-2] · (?:USD\/oz|%|index) · 已存观测点"/g) ?? []).length, 3); assert.doesNotMatch(charts, /NaN|polyline/);
const href = panels.workbenchReadingHref('?horizon=long&scenario=synthetic&quality=partial', frozen, 'cme');
for (const [k, v] of Object.entries({ horizon: 'long', scenario: 'synthetic', quality: 'partial', snapshot_id: frozen.snapshotId, run_id: frozen.runId, research_version: frozen.researchVersion, factor: 'cme' })) assert.equal(new URL(href, 'http://localhost').searchParams.get(k), v);
let selected, workspaceEnabled;
const navigation = [];
const router = { Link: ({ to, state, children, ...props }) => React.createElement('a', { href: to, ...props }, children), useLocation: () => ({ pathname: '/dashboard/analysis', search: `?mode=frozen_research&snapshot_id=${encodeURIComponent(frozen.snapshotId)}&run_id=${frozen.runId}`, hash: '#factor-cme', key: 'synthetic-location', state: null }), useNavigate: () => (...args) => navigation.push(args) };
const pageRunner = hookRunner('@/components/gold-workspace/GoldWorkspaceResearchPage', 'GoldWorkspaceResearchPage', {
  'react-router-dom': router,
  '@/hooks/useResearchWorkbenchVersions': { useResearchWorkbenchVersions() { return { data: null, loading: false, error: null, closed: false, refetch() {} }; } },
  '@/hooks/useResearchWorkbenchFulltext': { useResearchWorkbenchFulltext() { return { data: null, loading: false, error: null, closed: false, refetch() {} }; } },
  '@/adapters/apiClient': { fetchJson() { throw new Error('page must not issue unmocked reads'); } },
  '@/hooks/useGoldWorkspace': { useGoldWorkspace(enabled) { workspaceEnabled = enabled; return { data: null, loading: false, error: null }; } },
  '@/hooks/useResearchWorkbench': { useResearchWorkbench(selection) { selected = selection; return { data, loading: false, error: null, closed: false, refetch() {} }; } },
});
const tree = pageRunner.render({ frozenReading: null });
assert.equal(workspaceEnabled, false, 'direct frozen URL disables old latest workspace'); assert.equal(selected.snapshotId, frozen.snapshotId);
const nodes = n => !n || typeof n !== 'object' ? [] : Array.isArray(n) ? n.flatMap(nodes) : [n, ...nodes(n.props?.children)];
const tabs = nodes(tree).filter(n => n.props?.role === 'tab'); assert.equal(tabs.length, 8);
assert.deepEqual(tabs.map(n => n.props.children), ['综合判断', '因果与驱动', '因素证据', '黄金背离', '关键位生命周期', '情景与改判', '预测复盘', '观点演进']);
assert.equal(tabs[2].props['aria-selected'], true);
tabs[2].props.onKeyDown({ key: 'ArrowRight', preventDefault() {} }); assert.equal(navigation.at(-1)[0].hash, '#research-explanation'); assert.ok(navigation.at(-1)[0].search.includes('snapshot_id='));
const pageHtml = renderToStaticMarkup(tree); assert.match(pageHtml, /id="factor-cme"/); assert.doesNotMatch(pageHtml, /CrossAssetPanel/);
// A blocked latest edition can coexist with independently bound historical research.
const archiveId = { report_id: 'gold_macro_daily:archived', snapshot_id: 'snapshot-archived', run_id: 'archived', trade_date: '2026-10-13' };
const archivedWorkspace = { research: { ...archiveId, research_identity: archiveId, status: 'historical',
  latest_status: 'unavailable', trade_date: '2026-10-13', topics: [], summary: 'Archived fixture' } };
let location = { pathname: '/dashboard/analysis', search: '', hash: '', state: null };
let source = archivedWorkspace, closed = false, editionRead = data, reading = false;
const editionPage = hookRunner('@/components/gold-workspace/GoldWorkspaceResearchPage', 'GoldWorkspaceResearchPage', {
  'react-router-dom': { ...router, useLocation: () => location },
  '@/hooks/useResearchWorkbenchVersions': { useResearchWorkbenchVersions: () => ({ data: null }) },
  '@/hooks/useGoldWorkspace': { useGoldWorkspace(enabled) { workspaceEnabled = enabled; return { data: source, loading: false, error: null }; } },
  '@/hooks/useResearchWorkbench': { useResearchWorkbench: () => ({ data: editionRead, loading: reading, error: null, closed }) },
  '@/adapters/apiClient': { fetchJson() { throw new Error('No unmocked report reads'); } },
});
const editionNodes = () => nodes(editionPage.render({ frozenReading: null }));
const overview = () => editionNodes().find(n => n.type?.name === 'ResearchOverview')?.props;
assert.equal(overview().workspace, archivedWorkspace);
assert.equal(editionNodes().find(n => n.props?.id === 'gold-reading-tab-overview').props['aria-selected'], true);
assert.equal(editionNodes().find(n => n.props?.children === '同版研究报告 →').props.to, '/reports/gold_macro_daily%3Aarchived');
reading = true; editionRead = null;
assert.equal(editionNodes().find(n => n.props?.children === '导出研究快照').props.disabled, false, 'independent observations can load while a matched historical report is read');
reading = false; editionRead = data;
source = { research: { ...archivedWorkspace.research, research_identity: { ...archiveId, snapshot_id: 'another-report' } } };
assert.equal(overview().workspace, null, 'contradictory historical bindings never supply research');
source = archivedWorkspace;
location = { ...location, search: '?mode=observation', hash: '#research-overview' };
assert.equal(overview().workspace, null);
assert.equal(overview().observations, null);
assert.equal(workspaceEnabled, false, 'explicit observations never fetch a historical workspace');
location = { ...location, search: '?snapshot_id=snapshot-archived&run_id=archived', hash: '#gold-levels' };
assert.equal(editionNodes().some(n => n.type?.name === 'ResearchObservationHistory'), false, 'frozen levels do not mount live history');
assert.equal(workspaceEnabled, false);
closed = true;
assert.equal(editionNodes().some(n => n.props?.role === 'tabpanel' || n.props?.children === '导出研究快照'), false);
editionPage.unmount();
// This is an observed integration blocker, never silently bypass the shared guard.
const boundary = classifyPageRequest('/api/research/workbench?mode=observation');
assert.equal(boundary.allowed, true, 'real workbench read must pass the shared boundary');
console.log(`Shared boundary integration: ${boundary.allowed ? 'registered' : 'BLOCKED: ' + boundary.reason + ' (outside task write scope)'}`);
console.log('Research workbench PASS: synthetic DTO transport, 23 anchors, mirror unknown, exact binding, unavailable/503/409, refresh/abort/races, independent-unit saved charts, keyboard tabs and preserved query state. No real interface/browser acceptance claimed.');

// Synthetic transport with a valid unavailable projection is a gap, not a binding error.
const unavailableProjection = { schema_version: 'research_evidence_projection.v1', status: 'unavailable', binding_status: 'unavailable', selected_identity: null, evaluation_at: null, collection_status: null, reason_codes: ['synthetic_missing'], evidence: [], conclusions: [], source_verification: 'not_performed', execution_allowed: false };
assert.equal(adapter.normalizeResearchWorkbench({ ...frozenDto(), evidence_projection: unavailableProjection }, frozen).evidence_projection.schema_parsed, true);
const boundProjection = { ...unavailableProjection, status: 'available', binding_status: 'matched', collection_status: 'current', evaluation_at: '2026-01-02T03:00:00Z', selected_identity: { run_id: frozen.runId, snapshot_id: frozen.snapshotId, research_version: frozen.researchVersion, rule_version: 'synthetic-rule', scope: 'synthetic-scope', as_of: '2026-01-01T03:00:00Z', valid_until: '2026-01-03T03:00:00Z' } };
boundProjection.evidence = [{ evidence_id: 'synthetic-evidence', source_id: 'synthetic-source', source_version: 'synthetic-v1', observed_at: null, observation_period: null, published_at: null, available_at: null, ingested_at: null, unit: '%', comparison_window: null, applicable_horizons: ['short'], quality_status: 'unknown', raw_quality_status: null, eligibility: 'unknown', missing_reason: 'synthetic missing', source_refs: [] }];
boundProjection.conclusions = [{ conclusion_id: 'synthetic-conclusion', judgment: 'synthetic saved judgment', quality_status: 'unknown', raw_quality_status: null, stored_eligibility: 'unknown', validity_status: 'unknown', dependencies: [{ evidence_id: 'synthetic-evidence', requirement: 'required' }], stored_impact_label: 'unknown', effective_impact_label: 'unavailable', impact_horizon: 'short', impact_mechanism: null, price_response: 'unknown', counterevidence: [], next_verification: null, display_eligible: false, block_reason_codes: ['synthetic_unknown'], warning_reason_codes: [], execution_allowed: false }];
assert.equal(adapter.normalizeResearchWorkbench({ ...frozenDto(), evidence_projection: boundProjection }, frozen).evidence_projection.schema_parsed, true);
assert.throws(() => adapter.normalizeResearchWorkbench({ ...frozenDto(), evidence_projection: { ...boundProjection, selected_identity: { ...boundProjection.selected_identity, snapshot_id: 'synthetic-other' } } }, frozen), /不同/);
const proven = structuredClone(data); proven.factors[0].consumption_status = 'proven'; proven.factors[0].impact_label = 'bullish';
const stale = render(panels.WorkbenchFactors, { data: proven, selected: null, stale: true }); assert.match(stale, /上次记录 · 待重验/); assert.doesNotMatch(stale, />利多</);

const liquidityQueue = [], liquidityCalls = [];
const browser = { setInterval() { return 1; }, clearInterval() {}, addEventListener() {}, removeEventListener() {} };
const liquidityHook = hookRunner('@/hooks/useWorkbenchEvidence', 'useWorkbenchLiquidity', { '@/adapters/apiClient': { fetchJson(url, init) { liquidityCalls.push({ url, signal: init.signal }); return liquidityQueue.shift().promise; } } }, { window: browser, document: { visibilityState: 'visible', addEventListener() {}, removeEventListener() {} } });
const liquidFirst = deferred(); liquidityQueue.push(liquidFirst); liquidityHook.render(true); liquidityHook.flush();
liquidFirst.resolve({ schema_version: 'liquidity_read_model.v1', status: 'partial', groups: { quantity: { metrics: [{ symbol: 'SYNTHETIC_Q', label: 'synthetic quantity', value: 0, unit: 'B', date: '2026-01-01' }] }, funding: { metrics: [] }, credit: { metrics: [] } } });
await tick(); let liquid = liquidityHook.flush(); assert.equal(liquid.data.groups.quantity.metrics[0].value, 0); assert.equal(liquidityCalls[0].url, '/api/market/macro/liquidity/latest');
const liquidFail = deferred(); liquidityQueue.push(liquidFail); liquid.refetch(); liquidityHook.flush(); liquidFail.reject(new Error('synthetic liquidity failure')); await tick(); liquid = liquidityHook.flush();
assert.equal(liquid.data.groups.quantity.metrics[0].value, 0); assert.ok(liquid.error);
const liquidPending = deferred(); liquidityQueue.push(liquidPending); liquid.refetch(); liquidityHook.flush(); liquidityHook.render(false); liquidityHook.flush(); assert.equal(liquidityCalls.at(-1).signal.aborted, true); liquidPending.resolve({}); await tick(); assert.equal(liquidityHook.flush().data, null); liquidityHook.unmount();
const Liquidity = load('@/components/gold-workspace/WorkbenchLiquidity').WorkbenchLiquidity;
const liquidHtml = render(Liquidity, { source: liquid, refetch() {} });
assert.match(liquidHtml, /数量/); assert.match(liquidHtml, /融资/); assert.match(liquidHtml, /信用/); assert.match(liquidHtml, /synthetic quantity/); assert.match(liquidHtml, /0 B/); assert.match(liquidHtml, /还不能单独说明黄金方向/);
console.log('Saved projection binding and independent liquidity PASS: real adapter shape, zero/null, group units, failure retention and disable abort.');

// Reloading a pinned homepage URL must also suppress every latest consumer.
const disabledReads = [];
const homeSelection = [];
const emptySource = { data: null, isLoading: false, error: null };
const home = hookRunner('@/components/gold-workspace/GoldWorkspacePanel', 'GoldWorkspacePanel', {
  'react-router-dom': router,
  '@/adapters/apiClient': { fetchJson() { throw new Error('no unmocked homepage reads'); } },
  '@/hooks/useGoldWorkspace': { useGoldWorkspace(enabled) { disabledReads.push(['workspace', enabled]); return { data: null, loading: false, error: null }; } },
  '@/hooks/useLiveStrategy': { useLiveStrategy(asset) { disabledReads.push(['strategy', asset !== null]); return { ...emptySource }; } },
  '@/hooks/useWorkbenchEvidence': { useWorkbenchEvidence(enabled) { disabledReads.push(['evidence', enabled]); return { loading: false, history: emptySource, fedwatch: { ...emptySource, history: emptySource }, cme: emptySource, calendar: emptySource, refetch() {} }; }, useWorkbenchLiquidity(enabled) { disabledReads.push(['liquidity', enabled]); return { ...emptySource, refetch() {} }; } },
  '@/hooks/useGoldAnalysisRefresh': { useGoldAnalysisRefresh(_, enabled) { disabledReads.push(['analysis', enabled]); return { busy: false, phase: 'idle' }; } },
  '@/hooks/useResearchWorkbench': { useResearchWorkbench(selection) { homeSelection.push(selection); return { data: null, loading: false, error: null, closed: false, refetch() {} }; } },
}, { window: { location: { search: `?mode=frozen_research&snapshot_id=${encodeURIComponent(frozen.snapshotId)}&run_id=${frozen.runId}` } } });
home.render({}); assert.ok(disabledReads.every(([, enabled]) => enabled === false), JSON.stringify(disabledReads)); assert.equal(homeSelection[0].snapshotId, frozen.snapshotId); home.unmount();
const { GoldResearchLinks } = load('@/components/gold-workspace/GoldResearchLinks');
const normalizedWorkspace = load('@/adapters/goldWorkspace').normalizeGoldWorkspace({ schema_version: 'gold_workspace.v1', generated_at: fixture.generated_at, price: { key: 'XAUUSD', value: null }, factors: [], research: { status: 'historical', snapshot_id: frozen.snapshotId, run_id: frozen.runId }, warnings: [] });
const exactLinks = render(GoldResearchLinks, { data: normalizedWorkspace, overview: true });
assert.match(exactLinks, /mode=frozen_research/); assert.match(exactLinks, /snapshot_id=synthetic%2Fsnapshot%3Fexact/); assert.match(exactLinks, /run_id=synthetic-run/);
console.log('Pinned homepage reload and native research link URLs PASS: no latest workspace/evidence/liquidity/strategy/analysis reads; exact IDs survive opening a new tab.');

// The backend display assertion and final-model consumption are independent axes.
const allowedProjection = structuredClone(boundProjection);
allowedProjection.reason_codes = [];
Object.assign(allowedProjection.evidence[0], { quality_status: 'passed', eligibility: 'eligible', missing_reason: null,
  observed_at: '2026-01-01T01:00:00Z', available_at: '2026-01-01T02:00:00Z', applicable_horizons: ['short'],
  source_refs: [{ reference_id: 'synthetic-ref', source_id: 'synthetic-source', source_version: 'synthetic-v1', locator: null }] });
Object.assign(allowedProjection.conclusions[0], { quality_status: 'passed', stored_eligibility: 'eligible', validity_status: 'current',
  stored_impact_label: 'bullish', effective_impact_label: 'bullish', impact_mechanism: '工程规则解释', price_response: 'not_realized',
  display_eligible: true, block_reason_codes: [] });
const allowedDto = frozenDto();
allowedDto.evidence_projection = allowedProjection;
Object.assign(allowedDto.factors[0], { conclusion_id: 'synthetic-conclusion', impact_label: 'bullish', impact_horizon: 'short',
  mechanism: '工程规则解释', price_response: 'not_realized', counterevidence: [], next_verification: null, consumption_status: 'unknown' });
const explained = adapter.normalizeResearchWorkbench(allowedDto, frozen);
assert.equal(explained.factors[0].mechanism, '工程规则解释');
assert.equal(explained.factors[0].impact_label, 'bullish');
assert.equal(explained.factors[0].consumption_status, 'unknown', 'never fabricate final model consumption');
for (const consumption_status of ['mirror', 'proven']) {
  const dto = structuredClone(allowedDto); dto.factors[0].consumption_status = consumption_status;
  assert.equal(adapter.normalizeResearchWorkbench(dto, frozen).factors[0].impact_label, 'bullish');
}
for (const patch of [{ conclusion_id: null }, { conclusion_id: ' synthetic-conclusion' }, { conclusion_id: 'not-linked' },
  { impact_label: 'bearish' }, { impact_horizon: 'long' }, { mechanism: 'different' }, { price_response: 'confirmed' },
  { counterevidence: ['different'] }, { next_verification: 'different' }]) {
  const dto = structuredClone(allowedDto); Object.assign(dto.factors[0], patch);
  const factor = adapter.normalizeResearchWorkbench(dto, frozen).factors[0];
  assert.equal(factor.impact_label, 'unknown', `conflicting ${Object.keys(patch)[0]}`); assert.equal(factor.mechanism, null);
}
const noProjection = structuredClone(allowedDto); noProjection.evidence_projection = null; noProjection.factors[0].consumption_status = 'proven';
assert.equal(adapter.normalizeResearchWorkbench(noProjection, frozen).factors[0].impact_label, 'unknown', 'proven alone never grants a display label');
const denied = structuredClone(allowedDto); denied.evidence_projection = boundProjection;
assert.equal(adapter.normalizeResearchWorkbench(denied, frozen).factors[0].impact_label, 'unknown');
const noDependency = structuredClone(allowedDto); noDependency.evidence_projection.conclusions[0].dependencies[0].evidence_id = 'missing';
assert.equal(adapter.normalizeResearchWorkbench(noDependency, frozen).factors[0].impact_label, 'unknown');
const optionalOnly = structuredClone(allowedDto); optionalOnly.evidence_projection.conclusions[0].dependencies[0].requirement = 'optional';
assert.equal(adapter.normalizeResearchWorkbench(optionalOnly, frozen).factors[0].impact_label, 'unknown');
for (const field of ['run_id', 'research_version']) {
  const dto = structuredClone(allowedDto); dto.evidence_projection.selected_identity[field] = 'different';
  assert.throws(() => adapter.normalizeResearchWorkbench(dto, frozen), /不同/);
}
const observationProjection = { ...structuredClone(allowedDto), mode: 'observation', identity: null };
assert.equal(adapter.normalizeResearchWorkbench(observationProjection, observation).factors[0].impact_label, 'unknown');
const explainedHtml = render(panels.WorkbenchExplanation, { data: explained });
for (const value of ['工程规则解释', 'synthetic saved judgment', '利多', '未兑现', '最终模型采用：待核验', '不等于正式 Gold 或执行许可']) assert.ok(explainedHtml.includes(value), value);
assert.ok(!explainedHtml.includes('synthetic-conclusion') && !explainedHtml.includes('synthetic-rule'), 'raw identities stay in diagnostics');
const refDto = structuredClone(allowedDto);
refDto.factors[0].facts.push({ ...refDto.factors[0].facts[0], kind: 'input_reference', label: '工程输入引用', value: 'synthetic-input-hash' });
refDto.factors[0].facts[0].source_id = 'fred';
const refData = adapter.normalizeResearchWorkbench(refDto, frozen);
const refHtml = render(panels.WorkbenchFactors, { data: refData, selected: null });
assert.ok(refHtml.includes('美国经济数据库') && refHtml.includes('输入来源 1 项'));
assert.ok(!refHtml.includes('synthetic-input-hash') && !refHtml.includes('工程输入引用'), 'input references are not primary observations');
assert.ok(refHtml.includes('输入来源质量：部分可用') && refHtml.includes('引用资料存在缺口'), 'reference quality warnings remain visible');
const invalidFactDto = structuredClone(refDto); invalidFactDto.factors[0].facts[0].kind = 'unsupported';
assert.throws(() => adapter.normalizeResearchWorkbench(invalidFactDto, frozen), /事实类型/);
const invalidFactTime = structuredClone(refData); invalidFactTime.factors[0].facts[0].observed_date = '2026-02-30'; invalidFactTime.factors[0].facts[0].observed_at = '2026-02-30T12:00:00Z';
const invalidTimeHtml = render(panels.WorkbenchFactors, { data: invalidFactTime, selected: null });
assert.ok(invalidTimeHtml.includes('日期待核验') && invalidTimeHtml.includes('时间待核验'));
assert.ok(!invalidTimeHtml.includes('2026-02-30'));
invalidFactTime.factors[0].facts[0].value = '2026-02-30';
assert.ok(!render(panels.WorkbenchFactors, { data: invalidFactTime, selected: null }).includes('2026-02-30'));
invalidFactTime.factors[0].facts[0].value = '2026-01-01T20:30:00Z';
assert.ok(render(panels.WorkbenchFactors, { data: invalidFactTime, selected: null }).includes('2026-01-02 04:30:00 北京时间'));
const expandedPanels = loader({ '@/adapters/apiClient': { fetchJson() { throw new Error('offline diagnostics only'); } }, '@/components/shared/ResearchDetails': { ResearchDetails: ({ label, children }) => React.createElement('details', { open: true }, React.createElement('summary', null, label), children) } })('@/components/gold-workspace/ResearchWorkbenchPanels');
const expanded = render(expandedPanels.WorkbenchFactors, { data: refData, selected: null });
assert.ok(expanded.includes('来源') && expanded.includes('质量') && expanded.includes('观测时点'), 'source disclosure stays readable');
assert.ok(!expanded.includes('consumption_status：') && !expanded.includes('source_version：'), 'raw field names stay out of the reading surface');
const sourceDiagnostic = render(expandedPanels.WorkbenchExplanation, { data: explained });
assert.ok(sourceDiagnostic.includes('未关联的结论不代表当前展示判断'));
assert.ok(!sourceDiagnostic.includes('<pre'), 'no raw JSON projection dump in explanation disclosure');
const presentation = load('@/components/gold-workspace/goldPresentation');
for (const invalid of ['2026-02-30', '2025-02-29', '2026-00-01', '0000-01-01', '2026-01-01T24:00:00Z', '2026-02-30T12:00:00Z', '2026-01-01T12:00:00', ' 2026-01-01T12:00:00Z', '2026-01-01T12:00:00+24:00']) assert.equal(presentation.researchTime(invalid), '时间待核验', invalid);
assert.equal(presentation.researchDate('2024-02-29'), '2024-02-29');
assert.equal(presentation.researchDate('2026-02-29'), null);
assert.equal(presentation.researchTime('2026-01-01'), '2026-01-01（仅日期）');
assert.equal(presentation.researchTime('2026-01-01T20:30:00Z'), '2026-01-02 04:30:00 北京时间');
assert.equal(presentation.researchTime('2026-01-02T04:30:00+08:00'), '2026-01-02 04:30:00 北京时间');
const focusHtml = render(panels.WorkbenchFocus, { read: { data: explained, loading: false, error: null, closed: false, refetch() {} }, workspace: null, selection: frozen });
assert.ok(render(expandedPanels.WorkbenchFocus, { read: { data: explained, loading: false, error: null, closed: false, refetch() {} }, workspace: null, selection: frozen }).includes('2026-01-02 11:00:00 北京时间'), 'source time remains available in source disclosure');
assert.ok(!focusHtml.includes('后端') && !focusHtml.includes('读模型生成时间'));
assert.ok(!pageHtml.includes('synthetic-hash') && !pageHtml.includes('snapshot_id:') && !pageHtml.includes('run_id:'));
const invalidChart = structuredClone(chartData); invalidChart.sections.cross_asset_response.series[0].points[0].date = '2026-02-30';
const invalidChartHtml = render(panels.WorkbenchExplanation, { data: invalidChart });
assert.ok(!invalidChartHtml.includes('2026-02-30'));
console.log('Independent stored explanation PASS: exact conclusion link/fields/binding, denied and malformed projections, separate consumption axis, input-reference disclosure, strict calendar and Beijing timestamps.');

// Real API client and shared request guard; only the browser fetch is synthetic.
let transportReply = fixture, transportStatus = 200;
const transportCalls = [];
const actualClient = loader({}, { Headers, fetch: async (url, init) => {
  transportCalls.push({ url, init });
  return new Response(JSON.stringify(transportReply), { status: transportStatus, headers: { 'Content-Type': 'application/json' } });
} })('./adapters/apiClient');
const guardedAdapter = loader({ '@/adapters/apiClient': actualClient })('@/adapters/researchWorkbench');
assert.equal((await guardedAdapter.fetchResearchWorkbench(observation)).mode, 'observation');
transportReply = allowedDto;
assert.equal((await guardedAdapter.fetchResearchWorkbench(frozen)).factors[0].mechanism, '工程规则解释');
assert.equal(transportCalls[0].url, '/api/research/workbench?mode=observation');
assert.equal(transportCalls[1].url, adapter.researchWorkbenchUrl(frozen));
assert.equal(transportCalls[1].init.headers.get('Accept'), 'application/json');
for (const code of [503, 409]) {
  transportStatus = code;
  await assert.rejects(guardedAdapter.fetchResearchWorkbench(frozen), error => error.status === code);
}
console.log('Actual fetchJson/shared request guard PASS with synthetic fetch: both modes, exact endpoint/query, headers and typed 503/409 propagation; no real API/browser acceptance claimed.');

// Unmodified Core HTTP capture from isolated synthetic SQLite data. Keep its
// different UTC serializations and sub-millisecond valid_until precision.
const httpFixture = JSON.parse(readFileSync(new URL('./fixtures/research-workbench/key-pages.actual-http.synthetic.json', import.meta.url), 'utf8'));
assert.equal(httpFixture.frozen.status_code, 200);
const httpDto = httpFixture.frozen.body;
const httpSelection = { mode: 'frozen_research', snapshotId: httpFixture.selection.snapshot_id, runId: httpFixture.selection.run_id };
assert.equal(httpDto.identity.as_of, '2026-10-31T12:00:00+00:00');
assert.equal(httpDto.evidence_projection.selected_identity.as_of, '2026-10-31T12:00:00Z');
const httpBefore = JSON.stringify(httpDto);
const assertHttpExplanations = dto => {
  const normalized = adapter.normalizeResearchWorkbench(dto, httpSelection);
  assert.equal(normalized.evidence_projection.schema_parsed, true);
  assert.equal(normalized.execution_allowed, false);
  assert.equal(normalized.factors.length, 23);
  for (const [id, direction] of [['real', 'bullish'], ['gld', 'bearish']]) {
    const factor = normalized.factors.find(row => row.id === id);
    const stored = httpDto.factors.find(row => row.id === id);
    assert.equal(factor.impact_label, direction);
    assert.equal(factor.mechanism, stored.mechanism);
    assert.equal(factor.consumption_status, stored.consumption_status, 'time equivalence never promotes consumption');
  }
  assert.equal(normalized.factors.find(row => row.id === 'real').consumption_status, 'mirror');
  const markup = render(panels.WorkbenchFactors, { data: normalized, selected: 'real' });
  assert.match(markup, /利多/); assert.match(markup, /利空/);
  assert.ok(markup.includes(httpDto.factors.find(row => row.id === 'real').mechanism));
  return normalized;
};
assertHttpExplanations(httpDto);
assert.equal(JSON.stringify(httpDto), httpBefore);
// Positive/negative offsets, date rollover, leap day and fractional zero padding.
for (const [asOf, validUntil] of [
  ['2026-10-31T20:00:00+08:00', '2026-11-04T23:14:23.16464-05:00'],
  ['2026-11-01T02:00:00+14:00', '2026-11-05T18:14:23.1646400+14:00'],
  ['2026-10-31T12:00:00.000Z', '2026-11-05T04:14:23.164640Z'],
]) {
  const dto = structuredClone(httpDto);
  dto.identity.as_of = dto.identity.research_identity.as_of = asOf;
  dto.identity.research_identity.valid_until = validUntil;
  assertHttpExplanations(dto);
}
const leapDto = structuredClone(httpDto);
leapDto.identity.as_of = leapDto.identity.research_identity.as_of = '2024-02-29T23:00:00-01:00';
leapDto.evidence_projection.selected_identity.as_of = '2024-03-01T00:00:00Z';
assertHttpExplanations(leapDto);
const timeFields = [
  { getIdentity: dto => dto.identity, fields: ['as_of'] },
  { getIdentity: dto => dto.identity.research_identity, fields: ['as_of', 'valid_until'] },
];
const invalidTimes = ['2026-10-31T12:00:00', '2026-02-30T12:00:00Z', '2026-02-29T12:00:00Z',
  '2026-04-31T12:00:00Z', '2026-13-01T12:00:00Z', '2026-10-31T24:00:00Z',
  '2026-10-31T12:00:00+24:00', '2026-10-31T12:00:00+00:60', '0000-01-01T00:00:00Z',
  'invalid', '', 123, ' 2026-10-31T12:00:00Z'];
for (const { getIdentity, fields } of timeFields) {
  for (const field of fields) {
    const mismatches = field === 'as_of'
      ? ['2026-10-31T12:00:01Z', '2026-10-31T12:00:00+01:00', '2026-10-31T12:00:00.000001Z']
      : ['2026-11-05T04:14:24.164640Z', '2026-11-05T04:14:23.164641Z'];
    for (const value of [...invalidTimes, ...mismatches]) {
      const dto = structuredClone(httpDto); getIdentity(dto)[field] = value;
      assert.throws(() => adapter.normalizeResearchWorkbench(dto, httpSelection), /不同/, `${field} must reject ${value}`);
    }
  }
}
for (const field of ['as_of', 'valid_until']) {
  for (const value of invalidTimes) {
    const dto = structuredClone(httpDto);
    dto.evidence_projection.selected_identity[field] = value;
    const closed = adapter.normalizeResearchWorkbench(dto, httpSelection);
    assert.equal(closed.evidence_projection.schema_parsed, false);
    assert.ok(closed.factors.every(row => row.impact_label === 'unknown' && row.mechanism === null));
  }
  const different = structuredClone(httpDto);
  different.evidence_projection.selected_identity[field] = field === 'as_of' ? '2026-10-31T12:00:01Z' : '2026-11-05T04:14:23.164641Z';
  assert.throws(() => adapter.normalizeResearchWorkbench(different, httpSelection), /不同/);
}
for (const field of ['snapshot_id', 'run_id', 'research_version', 'scope', 'rule_version']) {
  const dto = structuredClone(httpDto);
  dto.identity.research_identity[field] = ` ${dto.identity.research_identity[field]}`;
  assert.throws(() => adapter.normalizeResearchWorkbench(dto, httpSelection), /不同|错配/, 'identity IDs must never be trimmed');
}
for (const field of ['snapshot_id', 'run_id', 'research_version', 'scope', 'rule_version']) {
  for (const change of [value => `${value}-different`, value => ` ${value}`, value => `${value} `]) {
    const dto = structuredClone(httpDto);
    dto.evidence_projection.selected_identity[field] = change(dto.evidence_projection.selected_identity[field]);
    if (dto.evidence_projection.selected_identity[field].trim() !== dto.evidence_projection.selected_identity[field]) {
      const closed = adapter.normalizeResearchWorkbench(dto, httpSelection);
      assert.ok(closed.factors.every(row => row.impact_label === 'unknown' && row.mechanism === null));
    } else assert.throws(() => adapter.normalizeResearchWorkbench(dto, httpSelection), /不同/);
  }
}
transportReply = httpDto; transportStatus = 200;
assert.equal((await guardedAdapter.fetchResearchWorkbench(httpSelection)).factors.find(row => row.id === 'real').impact_label, 'bullish');
const requested = new URL(transportCalls.at(-1).url, 'http://localhost');
const captured = new URL(httpFixture.frozen.url, 'http://localhost');
assert.equal(requested.pathname, captured.pathname);
assert.deepEqual([...requested.searchParams], [...captured.searchParams]);
console.log('Core HTTP capture regression PASS: saved real bullish/gld bearish explanations, unchanged consumption/execution, equivalent offsets, strict dates, distinct instants and exact IDs. Offline replay only; browser acceptance remains with Core.');

const savedSectionsDto = structuredClone(httpDto);
savedSectionsDto.sections.summary = { title: '已保存总判断', mechanism: '已保存机制', change: '已保存变化', counterevidence: '已保存反证', gap: '已保存缺口', next_verification: '已保存条件' };
savedSectionsDto.sections.focus_summaries = [{ id: 'saved-chain', label: '已存关系', factor_id: 'real', fact_summary: '已存事实与窗口' }, { id: 'invalid', label: '未知映射', factor_id: 'not-registered' }];
savedSectionsDto.sections.competing_explanations = [{ label: '已存候选', evidence: '已存依据', status: '待核验' }];
const savedSections = adapter.normalizeResearchWorkbench(savedSectionsDto, httpSelection);
assert.equal(savedSections.sections.summary.title, '已保存总判断');
assert.equal(savedSections.sections.focus_summaries.length, 1);
assert.equal(savedSections.sections.competing_explanations[0].status, '待核验');
assert.equal(savedSections.factors.find(f => f.id === 'real').consumption_status, httpDto.factors.find(f => f.id === 'real').consumption_status);
const independentSections = adapter.normalizeResearchWorkbench({ ...savedSectionsDto, mode: 'observation', identity: null, evidence_projection: null }, { mode: 'observation' });
assert.equal(independentSections.sections.summary, null); assert.equal(independentSections.sections.focus_summaries.length, 0);
console.log('Stored text sections PASS: same-version text preserved, unknown factor mapping omitted, independent observations never acquire saved judgment.');

await import("./check-home-real-reading.mjs");

await import("./check-edition-evidence.mjs");
