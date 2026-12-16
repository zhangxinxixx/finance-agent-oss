import { QueryClient } from '@tanstack/react-query';
// Explicit synthetic contracts; offline transport replay, never production acceptance.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import { React, renderToStaticMarkup, loader, hookRunner, deferred, tick } from './strategy-test-harness.mjs';
import { classifyPageRequest } from '../src/adapters/pageDataBoundary.mjs';
const fixture = JSON.parse(readFileSync(new URL('./fixtures/research-workbench/delivery.synthetic.json', import.meta.url), 'utf8'));
assert.equal(fixture.synthetic, true);
const globals = { crypto: webcrypto, TextEncoder, Uint8Array };
const calls = [];
let response = fixture.workbench;
const load = loader({ '@/adapters/apiClient': { async fetchJson(url, init) { calls.push({ url, init }); return structuredClone(response); } } }, globals);
const adapter = load('@/adapters/researchWorkbench');
const nav = load('@/components/research-workbench/deliveryNavigation');
const { fulltextSelection, fulltextDownloadContent } = load('@/components/research-workbench/ResearchFulltext');
const version = fixture.versions.items[0];
const selection = nav.versionSelection(version);
const data = adapter.normalizeResearchWorkbench(fixture.workbench, selection);
const exact = fulltextSelection(data);
const origin = 'http://localhost';
assert.equal(data.delivery.views.length, 4);
assert.equal(data.factors.length, 23);
assert.ok(exact);
assert.notEqual(data.identity.content_hash, data.delivery.content_hash, 'snapshot and result hashes are distinct objects');
assert.equal(exact.resultContentHash, data.delivery.content_hash);
let url = new URL(adapter.researchWorkbenchUrl(selection), origin);
for (const [key, value] of Object.entries(fixture.fulltext.identity)) if (key !== 'content_hash') assert.equal(url.searchParams.get(key), value);
assert.ok(!url.href.includes('latest'));
assert.equal(adapter.normalizeResearchWorkbench(fixture.workbench, { mode: 'frozen_research', resultId: version.result_id }).identity.snapshot_id, version.snapshot_id, 'result-only links resolve without snapshot/latest');
assert.equal(adapter.homeWorkbenchSelection(null, new URLSearchParams('result_id=synthetic-result-a')).resultId, 'synthetic-result-a');
for (const key of ['result_id', 'view_id', 'snapshot_id', 'run_id', 'content_hash']) {
  const bad = structuredClone(fixture.workbench); bad.identity[key] = 'different';
  assert.throws(() => adapter.normalizeResearchWorkbench(bad, selection), /不同|错配|hash/);
}
for (const field of ['result_id', 'selected_view_id', 'content_hash', 'default_view_id']) {
  const bad = structuredClone(fixture.workbench); bad.delivery[field] = 'different';
  assert.throws(() => adapter.normalizeResearchWorkbench(bad, selection));
}
assert.throws(() => adapter.researchWorkbenchUrl({ ...selection, resultId: ' padded ' }));
assert.throws(() => adapter.researchWorkbenchUrl({ ...selection, viewId: '' }));
const legacy = structuredClone(fixture.workbench); delete legacy.delivery; delete legacy.identity.result_id; delete legacy.identity.view_id;
assert.equal(adapter.normalizeResearchWorkbench(legacy, { mode: 'frozen_research', snapshotId: version.snapshot_id }).delivery, null);
assert.throws(() => adapter.normalizeResearchWorkbench(legacy, selection));
const metadataMissing = structuredClone(fixture.workbench); delete metadataMissing.delivery.views[0].horizon_key;
assert.throws(() => adapter.normalizeResearchWorkbench(metadataMissing, selection));
const duplicated = structuredClone(fixture.workbench); duplicated.delivery.views.push(duplicated.delivery.views[0]);
assert.throws(() => adapter.normalizeResearchWorkbench(duplicated, selection));
response = fixture.versions;
const versions = await adapter.fetchResearchWorkbenchVersions();
url = new URL(calls.at(-1).url, origin); assert.equal(url.pathname, '/api/research/workbench/versions'); assert.equal(url.searchParams.get('limit'), '30');
assert.equal(versions.items[0].result_id, version.result_id);
assert.throws(() => adapter.researchWorkbenchVersionsUrl(null, 31));
assert.throws(() => adapter.normalizeResearchWorkbenchVersions({ ...fixture.versions, items: [...fixture.versions.items, ...fixture.versions.items] }));
assert.throws(() => adapter.normalizeResearchWorkbenchVersions(fixture.versions, 'different-snapshot'));
assert.equal(adapter.normalizeResearchWorkbenchVersions({ ...fixture.versions, status: 'unavailable', items: [] }).items.length, 0);
assert.equal(adapter.normalizeResearchWorkbenchVersions({ ...fixture.versions, status: 'partial', reason_codes: ['synthetic_bad_record_omitted'] }).status, 'partial');
response = fixture.fulltext;
const fulltext = await adapter.fetchResearchWorkbenchFulltext(exact);
url = new URL(calls.at(-1).url, origin);
assert.equal(url.pathname, '/api/research/workbench/fulltext');
for (const [key, value] of Object.entries(fixture.fulltext.identity)) if (key !== 'content_hash') assert.equal(url.searchParams.get(key), value);
assert.equal([...url.searchParams].length, 4);
for (const key of ['result_id', 'view_id', 'snapshot_id', 'run_id', 'content_hash']) {
  const bad = structuredClone(fixture.fulltext); bad.identity[key] = 'different';
  await assert.rejects(adapter.normalizeResearchWorkbenchFulltext(bad, exact), /不同/);
}
await assert.rejects(adapter.normalizeResearchWorkbenchFulltext({ ...fixture.fulltext, markdown: 'tampered body' }, exact), /SHA256/);
await assert.rejects(adapter.normalizeResearchWorkbenchFulltext({ ...fixture.fulltext, content_hash: 'b'.repeat(64) }, exact), /hash/);
await assert.rejects(adapter.normalizeResearchWorkbenchFulltext({ ...fixture.fulltext, status: 'unavailable' }, exact));
const unavailable = { ...fixture.fulltext, status: 'unavailable', markdown: null, content_hash: null };
assert.equal((await adapter.normalizeResearchWorkbenchFulltext(unavailable, exact)).status, 'unavailable');
const exported = fulltextDownloadContent(fulltext, data.identity.as_of);
assert.ok(exported.endsWith(fixture.fulltext.markdown), 'download preserves saved markdown verbatim');
for (const token of [version.result_id, version.snapshot_id, version.run_id, fulltext.content_hash, data.identity.as_of, 'execution_allowed']) assert.ok(exported.includes(token));
const { MarkdownViewer } = load('@/components/reports/MarkdownViewer');
const html = renderToStaticMarkup(React.createElement(MarkdownViewer, { content: fulltext.markdown, readingMode: 'full' }));
assert.doesNotMatch(html, /<script>|dangerouslySetInnerHTML/);
console.log('Delivery adapters PASS: exact tuples, result-only and legacy reads, bounded catalog, source/hash binding, raw stored markdown export and safe existing viewer. Synthetic contracts only.');

// Arbitrary producer keys: grouping never guesses day/week from labels or prose.
const horizons = nav.groupedViewOptions(data.delivery, 'horizon');
assert.equal(horizons.find(o => o.key === 'beta').target.view_id, 'slower');
assert.equal(horizons.find(o => o.key === 'gamma').target, null, 'no current-scenario counterpart is disabled');
assert.equal(nav.groupedViewOptions(data.delivery, 'scenario').find(o => o.key === 'stress').target.view_id, 'stress');
const allNull = structuredClone(data.delivery); allNull.views = [allNull.views[0]];
Object.assign(allNull.views[0], { horizon_key: null, horizon_label: null, scenario_key: null, scenario_label: null });
assert.equal(nav.groupedViewOptions(allNull, 'horizon').length, 0);
assert.equal(nav.groupedViewOptions(allNull, 'scenario').length, 0);
const search = '?filter=one&filter=two&encoded=a%20b&snapshot_id=old&run_id=old&result_id=old&view_id=old&version=old&fulltext=1';
const nextSearch = nav.deliverySearch(search, nav.viewSelection(data, data.delivery.views[1]));
assert.ok(nextSearch.startsWith('?filter=one&filter=two&encoded=a%20b&'));
url = new URL(nextSearch, origin);
assert.equal(url.searchParams.get('view_id'), 'slower'); assert.equal(url.searchParams.get('snapshot_id'), version.snapshot_id);
assert.equal(url.searchParams.has('version'), false); assert.equal(url.searchParams.has('fulltext'), false);
assert.deepEqual(url.searchParams.getAll('filter'), ['one', 'two']);
assert.equal(new URL(nav.deliverySearch(nextSearch, selection, true), origin).searchParams.get('fulltext'), '1');
const { ResearchViewGroup, ResearchVersions } = load('@/components/research-workbench/ResearchDeliveryControls');
let selected;
const children = node => !node || typeof node !== 'object' ? [] : Array.isArray(node) ? node.flatMap(children) : [node, ...children(node.props?.children)];
const groupTree = ResearchViewGroup({ data, dimension: 'horizon', disabled: false, onSelect: value => { selected = value; } });
let buttons = children(groupTree).filter(n => n.type === 'button');
assert.equal(buttons.find(b => b.props.children === '源期限丙').props.disabled, true);
const enabled = buttons.find(b => b.props.children === '源期限乙'); assert.equal(enabled.props.disabled, false); enabled.props.onClick(); assert.equal(selected.viewId, 'slower');
const scenarioTree = ResearchViewGroup({ data, dimension: 'scenario', disabled: false, onSelect: value => { selected = value; } });
children(scenarioTree).find(n => n.type === 'button' && n.props.children === '源情景乙').props.onClick(); assert.equal(selected.viewId, 'stress');
children(scenarioTree).find(n => n.type === 'select').props.onChange({ target: { value: 'remote' } }); assert.equal(selected.viewId, 'remote');
const versionTree = ResearchVersions({ read: { data: versions, loading: false, error: null, closed: false, refetch() {} }, selected: null, onSelect: value => { selected = value; } });
const select = children(versionTree).find(n => n.type === 'select'); assert.equal(select.props.disabled, false); select.props.onChange({ target: { value: version.result_id } });
assert.equal(selected.resultId, version.result_id);
selected = null;
children(versionTree).find(n => n.type === 'button' && n.props.children === '查看最新已保存研究').props.onClick();
assert.deepEqual(selected, nav.versionSelection(versions.items[0]), 'latest entry selects the stored identity');
assert.match(renderToStaticMarkup(React.createElement(ResearchVersions, { read: { data: null, loading: false, error: null, closed: false, refetch() {} }, onSelect() {} })), /暂无已存版本/);
for (const endpoint of ['/api/research/workbench/versions', '/api/research/workbench/fulltext']) { assert.equal(classifyPageRequest(endpoint).allowed, true); assert.equal(classifyPageRequest(endpoint + '/extra').allowed, false); }
assert.equal(classifyPageRequest('/api/research/anything').allowed, false);
console.log('Controls/navigation PASS: real server groups, absent counterpart disabled, all views reachable, version selection writes exact ids and preserves repeated encoded filters.');

async function settle(runner) {
  // Native WebCrypto settles on the event loop, beyond the harness microtask tick.
  const deadline = Date.now() + 1500;
  while (runner.flush().loading && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 2));
  const state = runner.flush(); assert.equal(state.loading, false, 'native digest/request settled'); return state;
}
async function hookTransport(file, name, args, dto, nextArgs, nextDto) {
  const pending = [], requests = [];
  const runner = hookRunner(file, name, { '@/adapters/apiClient': { fetchJson(url, init) {
    const task = pending.shift(); assert.ok(task, `unexpected read ${url}`); requests.push({ url, signal: init.signal }); return task.promise;
  } } }, globals, new QueryClient());
  const queue = () => { const task = deferred(); pending.push(task); return task; };
  const first = queue(); assert.equal(runner.render(...args).loading, true); runner.flush(); await tick();
  first.resolve(dto); await tick(); let state = await settle(runner); assert.ok(state.data); assert.equal(state.error, null);
  const failed = queue(); state.refetch(); runner.flush(); await tick(); failed.reject(Object.assign(new Error('synthetic 503'), { status: 503 })); await tick(); state = runner.flush();
  assert.ok(state.data, '503 retains exact same identity'); assert.ok(state.error); assert.equal(state.closed, false);
  const conflict = queue(); state.refetch(); runner.flush(); await tick(); conflict.reject(Object.assign(new Error('synthetic 409'), { status: 409 })); await tick(); state = runner.flush(); assert.equal(state.data, null); assert.equal(state.closed, true);
  const old = queue(); state.refetch(); runner.flush(); await tick();
  const next = queue(); assert.equal(runner.render(...nextArgs).data, null, 'identity changes synchronously clear old content'); runner.flush(); await tick();
  assert.equal(requests.at(-2).signal.aborted, true);
  next.resolve(nextDto); await tick(); state = await settle(runner); assert.ok(state.data); const accepted = JSON.stringify(state.data);
  old.resolve(dto); await tick(); assert.equal(JSON.stringify(runner.flush().data), accepted, 'late response never crosses identity');
  const ending = queue(); runner.flush().refetch(); runner.flush(); await tick(); runner.unmount(); assert.equal(requests.at(-1).signal.aborted, true);
  ending.resolve(nextDto); await tick(); assert.equal(runner.writesAfterUnmount, 0);
}
const secondDto = structuredClone(fixture.workbench); secondDto.identity.view_id = 'slower'; secondDto.delivery.selected_view_id = 'slower';
await hookTransport('@/hooks/useResearchWorkbench', 'useResearchWorkbench', [selection], fixture.workbench, [{ ...selection, viewId: 'slower' }], secondDto);
const secondResult = structuredClone(fixture.workbench); secondResult.identity.result_id = 'synthetic-result-b'; secondResult.delivery.result_id = 'synthetic-result-b';
await hookTransport('@/hooks/useResearchWorkbench', 'useResearchWorkbench', [selection], fixture.workbench, [{ ...selection, resultId: 'synthetic-result-b' }], secondResult);
const secondFulltext = structuredClone(fixture.fulltext); secondFulltext.identity.view_id = 'slower';
await hookTransport('@/hooks/useResearchWorkbenchFulltext', 'useResearchWorkbenchFulltext', [exact], fixture.fulltext, [{ ...exact, viewId: 'slower' }], secondFulltext);
await hookTransport('@/hooks/useResearchWorkbenchVersions', 'useResearchWorkbenchVersions', [], fixture.versions, [version.snapshot_id], fixture.versions);
const disabledCalls = [];
const disabled = hookRunner('@/hooks/useResearchWorkbenchFulltext', 'useResearchWorkbenchFulltext', { '@/adapters/apiClient': { fetchJson(...args) { disabledCalls.push(args); return Promise.resolve(fixture.fulltext); } } }, globals);
assert.equal(disabled.render(null).loading, false); disabled.flush(); await tick(); assert.equal(disabledCalls.length, 0);
assert.equal(disabled.render(exact, false).data, null); disabled.flush(); await tick(); assert.equal(disabledCalls.length, 0);
assert.equal(disabled.render(exact, true).loading, true); disabled.flush(); await tick(); assert.equal(disabledCalls.length, 1); assert.ok((await settle(disabled)).data);
assert.equal(disabled.render(exact, false).data, null); disabled.flush(); disabled.unmount();
console.log('Lifecycle PASS: workbench result/view and catalog/fulltext identities, loading, 503 retention, 409 closure, switches, abort/unmount and late responses. All offline/synthetic.');

// Page orchestration: version/view choices and fulltext deep links use the existing router.
let currentLocation = { pathname: '/dashboard/analysis', search: '?filter=one&filter=two&mode=observation', hash: '#research-explanation', key: 'synthetic-entry', state: null };
let currentData = null, seenSelection, latestEnabled, versionsEnabled;
const navigations = [];
const readState = value => ({ data: value, loading: false, error: null, closed: false, refetch() {} });
const router = {
  Link: ({ to, state, children, ...props }) => React.createElement('a', { href: typeof to === 'string' ? to : to.pathname, ...props }, children),
  useLocation: () => currentLocation, useNavigate: () => (...args) => navigations.push(args),
};
const page = hookRunner('@/components/gold-workspace/GoldWorkspaceResearchPage', 'GoldWorkspaceResearchPage', {
  'react-router-dom': router,
  '@/hooks/useGoldWorkspace': { useGoldWorkspace(enabled) { latestEnabled = enabled; return readState(null); } },
  '@/hooks/useResearchWorkbench': { useResearchWorkbench(value) { seenSelection = value; return readState(currentData); } },
  '@/hooks/useResearchWorkbenchVersions': { useResearchWorkbenchVersions(_snapshot, enabled) { versionsEnabled = enabled; return readState(versions); } },
  '@/hooks/useResearchWorkbenchFulltext': { useResearchWorkbenchFulltext() { return readState(null); } },
  '@/adapters/apiClient': { fetchJson() { throw new Error('No unmocked page reads'); } },
}, globals);
let tree = page.render({ frozenReading: null });
assert.equal(latestEnabled, false, "explicit observation loads directly without requesting latest research identity");
const readingNote = children(tree).find(n => n.type === 'details' && n.props.className === 'research-reading-note');
assert.ok(readingNote, 'version metadata stays in the original title explanation position');
assert.ok(children(readingNote).some(n => n.type?.name === 'ResearchVersions'), 'the real version selector remains connected inside the explanation');
children(tree).find(n => n.type?.name === 'ResearchVersions').props.onSelect(selection);
let [destination, options] = navigations.at(-1);
assert.deepEqual(new URL(destination.search, origin).searchParams.getAll('filter'), ['one', 'two']);
assert.equal(options.state.goldWorkspaceResult, undefined, 'new version clears stale workspace state');
currentLocation = { ...currentLocation, ...destination, state: options.state, key: 'synthetic-selected-version' };
currentData = data;
tree = page.render({ frozenReading: null }); assert.equal(latestEnabled, false); assert.equal(seenSelection.resultId, selection.resultId);
children(tree).find(n => n.type?.name === 'ResearchViewGroup' && n.props.dimension === 'horizon').props.onSelect({ ...selection, viewId: 'slower' });
assert.equal(new URL(navigations.at(-1)[0].search, origin).searchParams.get('view_id'), 'slower');
assert.equal(children(tree).some(n => n.type?.name === 'ResearchFulltext'), false, 'full body is not mounted in the chart view');
currentLocation = { ...currentLocation, hash: '#research-fulltext' };
tree = page.render({ frozenReading: null });
const action = children(tree).find(n => n.type?.name === 'ResearchFulltext');
assert.deepEqual({ ...action.props.selection }, { ...exact }, 'inline reader preserves the selected immutable body');
assert.equal(action.props.disabled, false, 'the selected body is readable on the page');
assert.equal(action.props.open, undefined, 'reading does not require a modal');
assert.equal(children(tree).filter(n => n.props?.role === 'tab').length, 8, 'all eight research sections remain available while reading the separate report');
let prevented = false;
children(tree).find(n => n.props?.role === 'tab').props.onKeyDown({ key: 'End', preventDefault() { prevented = true; } });
assert.equal(prevented, true);
assert.equal(navigations.at(-1)[0].hash, '#research-history', 'End selects the last research tab');
assert.equal(navigations.at(-1)[0].search, currentLocation.search, 'pane changes preserve the exact frozen selection and fulltext URL');
currentData = { ...data, legacy_source: { narrative: { content_hash: 'a'.repeat(64) } } };
tree = page.render({ frozenReading: null });
assert.equal(versionsEnabled, false, 'the closed version catalog does not load on the reading path');
readingNote.props.onToggle({ currentTarget: { open: true } }); page.flush();
assert.equal(versionsEnabled, true, 'opening the catalog discovers saved research');
assert.ok(children(tree).some(n => n.type?.name === 'ResearchVersions'));
assert.ok(children(tree).some(n => n.type === 'p' && n.props.children.includes?.('较早的候选材料')));
page.unmount();

// Visible fulltext states preserve/close content according to the same identity policy.
let visibleRead = readState(fulltext);
const readerLoad = loader({ '@/adapters/apiClient': { fetchJson() { throw new Error('No reader network in render test'); } },
  '@/hooks/useResearchWorkbenchFulltext': { useResearchWorkbenchFulltext() { return visibleRead; } } }, globals);
const { ResearchFulltext } = readerLoad('@/components/research-workbench/ResearchFulltext');
const renderReader = (extra = {}) => renderToStaticMarkup(React.createElement(ResearchFulltext, { selection: exact, asOf: data.identity.as_of, open: true, disabled: false, onOpen() {}, onClose() {}, ...extra }));
assert.doesNotMatch(renderReader(), /<dialog/); assert.match(renderReader(), /id="research-fulltext"/); assert.match(renderReader(), /仅测试来源契约/);
visibleRead = { ...readState(null), loading: true }; assert.match(renderReader(), /正在读取正文/);
visibleRead = readState(unavailable); assert.match(renderReader(), /未保存正文/);
visibleRead = { ...readState(fulltext), error: Object.assign(new Error('synthetic503'), { status: 503 }) };
assert.match(renderReader(), /正文读取失败/); assert.match(renderReader(), /仅测试来源契约/);
visibleRead = { ...readState(null), error: Object.assign(new Error('synthetic409'), { status: 409 }), closed: true };
assert.match(renderReader(), /正文身份或内容校验未通过/); assert.doesNotMatch(renderReader(), /仅测试来源契约/);
assert.match(renderReader({ selection: null }), /正文身份或内容校验未通过/);
console.log('Existing page/reader PASS: exact URL selection and refresh, latest reads disabled for frozen versions, original tabs retained, reader return/hash, loading/empty/503/409 content behavior. No live browser acceptance claimed.');

// Export action must await the stored body; its envelope never substitutes UI prose.
let exportRead = { ...readState(null), loading: false };
const downloads = [], blobs = [];
class DownloadURL extends URL {
  static createObjectURL(blob) { blobs.push(blob); return 'blob:synthetic-export'; }
  static revokeObjectURL() {}
}
const exporter = hookRunner('@/components/research-workbench/ResearchFulltext', 'ResearchFulltext', {
  '@/hooks/useResearchWorkbenchFulltext': { useResearchWorkbenchFulltext(_selection, enabled) { return enabled ? exportRead : readState(null); } },
  '@/adapters/apiClient': { fetchJson() { throw new Error('No real export network'); } },
}, { ...globals, Blob, URL: DownloadURL, document: { createElement() { return { click() { downloads.push(this.download); } }; } }, window: { setTimeout(fn) { fn(); return 0; } } });
const exportProps = { selection: exact, asOf: data.identity.as_of, disabled: false };
let exportTree = exporter.render(exportProps); exporter.flush();
assert.equal(children(exportTree).filter(n => n.type === 'button' && n.props.children === '导出正文').length, 0, 'no export before the stored body is loaded');
exportRead = readState(fulltext); exportTree = exporter.render(exportProps); exporter.flush();
children(exportTree).find(n => n.type === 'button' && n.props.children === '导出正文').props.onClick();
assert.equal(downloads.length, 1); assert.ok((await blobs[0].text()).endsWith(fixture.fulltext.markdown));
assert.equal(downloads[0], `research-${version.result_id}.md`);
exportRead = { ...readState(null), closed: true, error: new Error('synthetic conflict') };
exportTree = exporter.render(exportProps); exporter.flush();
assert.equal(downloads.length, 1, 'identity/hash conflict cannot export');
assert.equal(children(exportTree).filter(n => n.type === 'button' && n.props.children === '导出正文').length, 0);
exporter.unmount();
console.log('Export action PASS: waits for saved body, exports exact markdown plus identity/as_of/boundary, and closes on conflict without producing a file.');

assert.equal(selection.resultHash, version.content_hash);
assert.equal(new URL(nav.deliverySearch('?filter=a&filter=b', selection), origin).searchParams.get('result_hash'), version.content_hash);
const wrongExpectedHash = { ...selection, resultHash: '0'.repeat(64) };
assert.throws(() => adapter.normalizeResearchWorkbench(fixture.workbench, wrongExpectedHash), /不同/);
assert.throws(() => adapter.researchWorkbenchUrl({ mode: 'observation', resultHash: version.content_hash }));
assert.equal(new URL(adapter.researchWorkbenchUrl(selection), origin).searchParams.has('result_hash'), false, 'expected hash is a client reading assertion, not an unimplemented server filter');
console.log('Catalog-to-detail hash PASS: version selection and URL retain expected immutable hash, mismatched detail closes.');
