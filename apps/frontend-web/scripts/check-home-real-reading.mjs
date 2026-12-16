import assert from 'node:assert/strict';
import { createHash, webcrypto } from 'node:crypto';
import { loader, React, renderToStaticMarkup } from './strategy-test-harness.mjs';

const load = loader({ '@/adapters/apiClient': { fetchJson() { throw new Error('network forbidden'); } } }, { crypto: webcrypto, TextEncoder, Uint8Array });
const { normalizeResearchWorkbench, unknownFactors, WorkbenchBindingError } = load('@/adapters/researchWorkbench');
const { verifyLegacyNarrative } = load('@/components/research-workbench/LegacyResearchNarrative');
const snapshot = 'synthetic-archive';
const run = '11111111-1111-4111-8111-111111111111';
const body = '# 合成存档验收\n\n' + '完整条件与原始证据。\n\n'.repeat(600) + '末段必须保留。';
const hash = createHash('sha256').update(body).digest('hex');
const raw = { schema_version: 'research_workbench.v1', mode: 'frozen_research', status: 'partial', execution_allowed: false,
  generated_at: '2026-01-02T00:00:00Z', identity: { snapshot_id: snapshot, run_id: run, content_hash: 'a'.repeat(64), as_of: '2026-01-01T00:00:00Z' },
  factors: unknownFactors(), focus_factor_ids: ['real'], sections: { summary: { title: '存档原判断' } },
  legacy_source: { kind: 'legacy_snapshot_agent', snapshot_payload_hash: 'a'.repeat(64), snapshot_status: 'partial',
    output_mode: 'candidate', publish_allowed: false, report_id: 'synthetic-report', unmapped_passport: [], reason_codes: [],
    agents: [{ id: 'synthetic-agent', agent_name: 'gold_macro_daily_research', module: 'gold_macro_daily_report', version: '2.0', payload_hash: 'b'.repeat(64) }],
    narrative: { title: '存档研究正文', markdown: body, content_hash: hash, source_agent_id: 'synthetic-agent', source_payload_hash: 'b'.repeat(64) } } };
raw.factors[0].mechanism = '存档分组判断：保留原文';
raw.factors[0].impact_label = 'bullish';
raw.factors[0].consumption_status = 'proven';
const selection = { mode: 'frozen_research', snapshotId: snapshot, runId: run };
const normalized = normalizeResearchWorkbench(raw, selection);
assert.equal(normalized.factors[0].mechanism, raw.factors[0].mechanism);
assert.equal(normalized.factors[0].impact_label, 'unknown');
assert.equal(normalized.factors[0].consumption_status, 'unknown');
assert.equal(normalized.legacy_source.narrative.markdown, body);
assert.equal(await verifyLegacyNarrative(normalized), true);
const changed = structuredClone(normalized);
changed.legacy_source.narrative.markdown += '不允许的改写';
assert.equal(await verifyLegacyNarrative(changed), false);
for (const mutate of [
  data => { data.legacy_source.publish_allowed = true; },
  data => { data.legacy_source.snapshot_payload_hash = 'c'.repeat(64); },
  data => { data.legacy_source.narrative.source_agent_id = 'different'; },
  data => { data.legacy_source.agents.push(data.legacy_source.agents[0]); },
  data => { data.identity.run_id = null; },
]) {
  const value = structuredClone(raw); mutate(value);
  assert.throws(() => normalizeResearchWorkbench(value, selection), WorkbenchBindingError);
}
console.log('Real reading contract PASS: complete archived body/SHA, exact source bindings, no legacy impact or consumption promotion, malformed identities close. Synthetic test input only.');

const { HomeLiquidity } = load('@/components/home-workbench/HomeEvidenceCharts');
const liquidity = renderToStaticMarkup(React.createElement(HomeLiquidity, { source: { data: null, error: new Error('404'), isLoading: false }, retry() {}, workspace: { factors: [{ key: 'SOFR', label: 'SOFR', value: 3.125, unit: '%', observed_at: '2026-01-01', status: 'stale' }] } }));
assert.ok(liquidity.includes('3.13') && liquidity.includes('独立观测') && liquidity.includes('流动性结论未提供'));
assert.ok(liquidity.includes('2026-01-01'));

assert.throws(() => normalizeResearchWorkbench(raw, { ...selection, resultHash: "c".repeat(64) }), WorkbenchBindingError);
