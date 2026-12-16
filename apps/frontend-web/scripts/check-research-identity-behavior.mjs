import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
import React from 'react';
import { StaticRouter } from 'react-router-dom';
import { QueryClient } from '@tanstack/react-query';
import { hookRunner } from './strategy-test-harness.mjs';
import * as jsxRuntime from 'react/jsx-runtime';
import { renderToStaticMarkup } from 'react-dom/server';

function load(file, dependencies = {}, globals = {}) {
  const source = readFileSync(file, 'utf8').replaceAll('import.meta.env', '({})');
  const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const module = { exports: {} };
  vm.runInNewContext(output, { module, exports: module.exports, require(name) {
    if (name === 'react/jsx-runtime') return jsxRuntime;
    if (name in dependencies) return dependencies[name];
    throw new Error(`Unexpected dependency ${name}`);
  }, Headers, AbortController, Error, setTimeout, clearTimeout, ...globals });
  return module.exports;
}
const normalizer = load('src/adapters/researchIdentity.ts');
const identity = normalizer.normalizeResearchIdentity({ schema_version: 'research_identity.v1', report_id: 'r-1', run_id: 'run-1', snapshot_id: 's-1', trade_date: '2020-01-01', research_version: 'revision-7', generated_at: '2030-01-01', data_as_of: null,
  key_level_validity: { status: 'active', data_as_of: null, valid_until: null, reason_codes: ['backend_verified'] } });
assert.equal(identity.data_as_of, null, 'generation time cannot fill research data time');
assert.equal(identity.key_level_validity.status, 'active', 'old dates cannot override backend validity');
assert.equal(normalizer.normalizeResearchIdentity({ schema_version: 'future' }), null);
assert.equal(normalizer.normalizeResearchIdentity({ schema_version: 'research_identity.v1', key_level_validity: { status: 'future' } }).key_level_validity.status, 'unavailable');
// Exercise the actual adapter with wire payloads, including malformed nested shapes.
const plain = value => JSON.parse(JSON.stringify(value)); // Objects originate in the VM realm.
const emptyTimes = { observed_at: null, published_at: null, available_at: null, ingested_at: null };
const metadataFields = ['scope', 'rule_version', 'consumed_version', 'provenance_manifest_id', 'as_of', 'valid_until'];
const extensionFields = ['binding', ...metadataFields, 'time_metadata', 'missing_reasons'];
const legacy = {
  schema_version: 'research_identity.v1', report_id: 'r-1', run_id: 'run-1', snapshot_id: 's-1',
  trade_date: '2020-01-01', research_version: 'revision-7', data_as_of: null, generated_at: '2030-01-01',
  key_level_validity: { status: 'active', data_as_of: null, valid_until: null, reason_codes: ['backend_verified'] },
};
assert.equal(JSON.stringify(identity), JSON.stringify(legacy), 'legacy JSON shape and property order stay unchanged');
for (const field of extensionFields) {
  assert.equal(Object.hasOwn(identity, field), false, `legacy ${field} stays absent and unknown`);
  for (const supplied of [null, undefined]) {
    const extended = normalizer.normalizeResearchIdentity({ ...legacy, [field]: supplied });
    for (const key of metadataFields) assert.equal(extended[key], null, `explicit ${field} enables safe ${key} default`);
    assert.deepEqual(plain(extended.binding), { status: 'unavailable', reason_codes: [] });
    assert.deepEqual(plain(extended.time_metadata), emptyTimes);
    assert.deepEqual(plain(extended.missing_reasons), {});
    assert.deepEqual(plain(extended.key_level_validity), legacy.key_level_validity);
  }
}
for (const value of [null, undefined, [], 'research_identity.v1', 1]) {
  assert.equal(normalizer.normalizeResearchIdentity(value), null);
}
const payload = {
  ...plain(identity),
  binding: { status: 'matched', reason_codes: ['snapshot_identity_matched'] },
  scope: 'gold-research', rule_version: 'rules-v2', consumed_version: 'data-v3', provenance_manifest_id: 'code-manifest-v4',
  as_of: '2020-01-01T01:02:03.123456+00:00', valid_until: '2020-01-02T09:00:00+08:00',
  time_metadata: {
    observed_at: '2019-12-31T01:00:00Z', published_at: '2019-12-31T02:00:00Z',
    available_at: '2019-12-31T03:00:00Z', ingested_at: '2019-12-31T04:00:00Z',
  },
  missing_reasons: { scope: 'backend_scope_reason', observed_at: 'backend_observation_reason' },
};
const enriched = normalizer.normalizeResearchIdentity(payload);
for (const field of metadataFields) assert.equal(enriched[field], payload[field], `preserve backend ${field}`);
for (const field of ['binding', 'time_metadata', 'missing_reasons', 'key_level_validity']) {
  assert.deepEqual(plain(enriched[field]), payload[field], `preserve backend ${field}`);
}
const mismatched = normalizer.normalizeResearchIdentity({ ...payload, snapshot_id: 'selected-other-snapshot',
  binding: { status: 'mismatched', reason_codes: ['snapshot_id_mismatch'] } });
assert.equal(mismatched.snapshot_id, 'selected-other-snapshot');
assert.deepEqual(plain(mismatched.binding), { status: 'mismatched', reason_codes: ['snapshot_id_mismatch'] });
assert.equal(mismatched.key_level_validity.status, 'active', 'binding cannot rewrite backend validity');
assert.equal(mismatched.as_of, payload.as_of, 'adapter preserves supplied metadata without rebinding it');
const unknown = normalizer.normalizeResearchIdentity({ ...payload, scope: null, consumed_version: null, as_of: null, valid_until: null,
  time_metadata: null, data_as_of: '2020-01-01T00:00:00Z', generated_at: '2030-01-01T00:00:00Z',
  key_level_validity: { status: 'historical', valid_until: '2040-01-01T00:00:00Z' },
  missing_reasons: { consumed_version: 'research_consumed_version_not_recorded' } });
assert.equal(unknown.consumed_version, null, 'code provenance and research_version cannot fill consumed version');
assert.equal(unknown.provenance_manifest_id, 'code-manifest-v4');
assert.equal(unknown.scope, null);
assert.equal(unknown.as_of, null, 'data_as_of and generated_at cannot fill cutoff');
assert.equal(unknown.valid_until, null, 'point validity cannot fill research lifetime');
assert.deepEqual(plain(unknown.time_metadata), emptyTimes, 'other timestamps cannot fill unknown fact times');
assert.equal(unknown.key_level_validity.status, 'historical', 'historical backend state survives future point deadline');
assert.equal(unknown.missing_reasons.consumed_version, 'research_consumed_version_not_recorded');
for (const shape of [undefined, null, [], ['matched'], 'matched', 7, true]) {
  const malformed = normalizer.normalizeResearchIdentity({ ...payload, binding: shape, time_metadata: shape, missing_reasons: shape });
  assert.deepEqual(plain(malformed.binding), { status: 'unavailable', reason_codes: [] });
  assert.deepEqual(plain(malformed.time_metadata), emptyTimes);
  assert.deepEqual(plain(malformed.missing_reasons), {});
}
const badReasons = normalizer.normalizeResearchIdentity({ ...payload,
  binding: { status: 'future', reason_codes: ['backend_reason', 2, null, {}, [], false, ' '] },
  missing_reasons: { scope: 7, rule_version: [], consumed_version: {}, as_of: false, valid_until: ' ',
    observed_at: 'backend_missing', unknown_field: 'ignored' },
});
assert.deepEqual(plain(badReasons.binding), { status: 'unavailable', reason_codes: ['backend_reason'] });
assert.deepEqual(plain(badReasons.missing_reasons), { observed_at: 'backend_missing' });
assert.deepEqual(plain(normalizer.normalizeResearchIdentity({ ...payload, binding: { status: 'unavailable', reason_codes: 'reason' } }).binding),
  { status: 'unavailable', reason_codes: [] });
for (const invalid of [undefined, null, 7, false, {}, [], ['value'], '', ' ']) {
  const malformed = normalizer.normalizeResearchIdentity({ ...payload,
    ...Object.fromEntries(metadataFields.map(field => [field, invalid])),
    time_metadata: Object.fromEntries(Object.keys(emptyTimes).map(field => [field, invalid])),
  });
  for (const field of metadataFields) assert.equal(malformed[field], null, `invalid ${field} becomes unknown`);
  assert.deepEqual(plain(malformed.time_metadata), emptyTimes);
}
for (const invalid of ['2020-01-01', '2020-01-01T12:00:00', 'not-a-time', '2020-02-30T00:00:00Z',
  '2020-13-01T00:00:00Z', '2020-01-01T24:00:00Z', '2020-01-01T00:00:00+24:00']) {
  const malformed = normalizer.normalizeResearchIdentity({ ...payload, as_of: invalid, valid_until: invalid,
    time_metadata: Object.fromEntries(Object.keys(emptyTimes).map(field => [field, invalid])) });
  assert.equal(malformed.as_of, null);
  assert.equal(malformed.valid_until, null);
  assert.deepEqual(plain(malformed.time_metadata), emptyTimes);
}
// Normalizing historical payloads must not consult the current clock at all.
class ClockForbidden extends Date {
  constructor(...args) { if (!args.length) throw new Error('browser clock accessed'); super(...args); }
  static now() { throw new Error('browser clock accessed'); }
}
const clockless = load('src/adapters/researchIdentity.ts', {}, { Date: ClockForbidden });
for (const status of ['active', 'expired', 'historical', 'unavailable']) {
  assert.equal(clockless.normalizeResearchIdentity({ ...payload, key_level_validity: { ...payload.key_level_validity, status } }).key_level_validity.status, status);
}
console.log('Additive research metadata OK: exact legacy shape, explicit extension defaults, backend preservation, malformed boundaries, independent versions and unknown times.');
const timeHelpers = { '@/components/dashboard/DashboardResearchBriefModel': load('src/components/dashboard/DashboardResearchBriefModel.ts') };
const component = load('src/components/shared/ResearchIdentity.tsx', timeHelpers).ResearchIdentity;
const context = load('src/components/shared/ResearchContextMeta.tsx', timeHelpers).ResearchContextMeta;
// Render the real shared component, preserving explicit unknown timing.
const rendered = renderToStaticMarkup(React.createElement(component, { identity }));
assert.equal(renderToStaticMarkup(React.createElement(component, { identity: enriched })), rendered,
  'additive metadata preserves the existing shared component SSR');
assert.match(rendered, /交易日：2020-01-01/);
assert.match(renderToStaticMarkup(React.createElement(context, { identity, evaluationAt: null })), /revision-7/);
assert.match(rendered, /研究数据时点：未知/);
assert.match(rendered, /点位状态：有效/);
assert.match(renderToStaticMarkup(React.createElement(component)), /点位状态：未知/);
assert.match(renderToStaticMarkup(React.createElement(component, { identity: unknown })), /点位状态：历史参考/);
let calls = 0;
const boundaryDependency = { '@/adapters/pageDataBoundary.mjs': { assertPageRequestAllowed() {} } };
const client = load('src/adapters/apiClient.ts', boundaryDependency, { fetch: async () => { calls++; return new Response('{"ok":true}', { status: 200 }); } });
assert.equal((await client.fetchJson('/success')).ok, true);
const aborted = new AbortController(); aborted.abort();
await assert.rejects(client.fetchJson('/aborted', { signal: aborted.signal }), /已取消/);
assert.equal(calls, 1, 'already cancelled requests must not reach transport');
const hanging = load('src/adapters/apiClient.ts', boundaryDependency, { fetch: () => new Promise(() => {}) });
await assert.rejects(hanging.fetchJson('/slow', undefined, 5), /超时/);
const bodyHanging = load('src/adapters/apiClient.ts', boundaryDependency, { fetch: async () => ({ ok: true, clone() { return this; }, json: () => new Promise(() => {}) }) });
await assert.rejects(bodyHanging.fetchJson('/slow-body', undefined, 5), /超时/);
const failed = load('src/adapters/apiClient.ts', boundaryDependency, { fetch: async () => new Response('unavailable', { status: 503 }) });
await assert.rejects(failed.fetchJson('/failed'), error => error instanceof failed.ApiError && error.status === 503 && error.responseBody === 'unavailable');

function runner(file, name, dependency, fetcher, globals = {}) {
  const slots = [], effects = []; let cursor = 0, effectCursor = 0;
  const react = {
    useState(initial) { const index = cursor++; if (!(index in slots)) slots[index] = initial; return [slots[index], value => { slots[index] = typeof value === 'function' ? value(slots[index]) : value; }]; },
    useRef(initial) { const index = cursor++; return slots[index] ??= { current: initial }; },
    useEffect(effect, deps) { const index = effectCursor++; const old = effects[index]; if (!old || deps.some((value, i) => old.deps[i] !== value)) { effects[index] = { effect, deps, cleanup: old?.cleanup, dirty: true }; } },
  };
  const client = {};
  const hook = load(file, { react, '@tanstack/react-query': { useQueryClient: () => client }, [dependency]: fetcher }, globals)[name];
  return { render(...args) { cursor = 0; effectCursor = 0; return hook(...args); }, flush() { for (const slot of effects) if (slot.dirty) { slot.cleanup?.(); slot.cleanup = slot.effect(); slot.dirty = false; } }, unmount() { for (const slot of effects) slot.cleanup?.(); } };
}
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const tick = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); };
const requests = [];
const report = runner('src/hooks/useReportDetail.ts', 'useReportDetail', '@/adapters/reports', { invalidatesReportDetail: cause => cause.status === 404, fetchReportDetailView(id, signal, options) { const pending = deferred(); requests.push({ id, options, ...pending }); return pending.promise; } });
report.render('old'); report.flush();
assert.equal(report.render('new').data, null); report.flush();
requests[1].options.onPrimaryRead({ report_id: 'new' });
assert.equal(report.render('new').loadingAttachments, true);
assert.equal(report.render('new').data.report_id, 'new');
requests[0].options.onPrimaryRead({ report_id: 'old' });
assert.equal(report.render('new').data.report_id, 'new', 'obsolete attachment progress cannot replace the current report');
requests[1].resolve({ report_id: 'new' }); await tick();
requests[0].resolve({ report_id: 'old' }); await tick();
let view = report.render('new'); assert.equal(view.data.report_id, 'new', 'late old request cannot overwrite selected report');
view.refetch(); view.refetch(); report.render('new'); report.flush();
assert.equal(requests.length, 3, 'synchronous duplicate clicks launch one refresh');
requests[2].reject(new Error('503')); await tick();
view = report.render('new'); assert.equal(view.data.report_id, 'new'); assert.match(view.error.message, /503/);
view.refetch(); report.render('new'); report.flush(); assert.equal(requests.length, 4, 'failure releases refresh lock');
requests[3].reject(Object.assign(new Error('withdrawn'), { status: 404 })); await tick();
view = report.render('new'); assert.equal(view.data, null, 'withdrawal clears the previously readable report');
view.refetch(); report.render('new'); report.flush(); report.unmount();
requests[4].resolve({ report_id: 'late' }); await tick();
console.log('Research identity and request behavior OK: backend validity, unknown timing, SSR, timeout/body timeout, cancellation, HTTP errors, route race and repeated refresh.');

// Saved research opens by exact report ID, including separate editions on the same trade date.
const workspaceRequests = [];
const cache = new QueryClient();
const registered = hookRunner('@/components/gold-workspace/RegisteredResearch', 'RegisteredResearch', {
  '@/adapters/apiClient': { ApiError: client.ApiError },
  '@/adapters/goldWorkspace': {
    fetchReportWorkspace(reportId, signal) {
      const request = { reportId, signal, ...deferred() };
      workspaceRequests.push(request);
      return request.promise;
    },
  },
}, {}, cache);
const selectReport = reportId => registered.render({ reportId, title: '综合研究', children: data => data });
const firstId = 'gold_macro_daily:2026-11-24';
const secondId = 'gold_macro_daily:2026-11-25-am';
const finalId = 'gold_macro_daily:2026-11-25-pm';
selectReport(firstId); registered.flush();
workspaceRequests[0].resolve({ report_id: firstId }); await tick();
assert.equal(registered.flush().report_id, firstId);
assert.match(renderToStaticMarkup(React.createElement(StaticRouter, {}, selectReport(secondId))), /正在核对所选报告/,
  'the first render after a date switch must hide the previous edition');
registered.flush();
workspaceRequests[1].reject(new Error('unavailable')); await tick();
const retry = React.Children.toArray(registered.flush().props.children).find(child => child.type === 'button');
retry.props.onClick(); retry.props.onClick(); registered.flush();
assert.deepEqual(workspaceRequests.map(request => request.reportId), [firstId, secondId, secondId], 'repeated retry shares one read');
selectReport(finalId); registered.flush();
assert.equal(workspaceRequests[2].signal.aborted, true);
assert.equal(workspaceRequests[3].reportId, finalId);
workspaceRequests[3].resolve({ report_id: finalId }); await tick();
workspaceRequests[2].resolve({ report_id: secondId }); await tick();
assert.equal(registered.flush().report_id, finalId, 'a late read cannot replace a different same-day edition');
registered.unmount();
cache.clear();
console.log('Registered workspace behavior OK: date and edition isolation, repeated retry and late response suppression.');
