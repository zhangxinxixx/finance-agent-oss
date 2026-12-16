// Offline rendering only. Every number and statement below is a synthetic fixture.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { React, renderToStaticMarkup, loader } from './strategy-test-harness.mjs';

const noNetwork = { '@/adapters/apiClient': { fetchJson() { throw new Error('Network forbidden in isolated render checks'); } } };
const load = loader(noNetwork);
const { V322ResearchExplanation: Explanation, V322ResearchFactors: Factors, V322ResearchReassessment: Reassessment } = load('@/components/research-workbench/V322ResearchPanels');
const { normalizeResearchWorkbench, unknownFactors } = load('@/adapters/researchWorkbench');
const fixture = JSON.parse(readFileSync(new URL('./fixtures/research-workbench/partial.synthetic.json', import.meta.url), 'utf8'));
assert.equal(fixture.synthetic, true);
const data = normalizeResearchWorkbench(fixture, { mode: 'observation' });
const render = (component, props) => {
  const previousError = console.error;
  console.error = (...args) => { throw new Error(`React rendering warning: ${args.join(' ')}`); };
  try { return renderToStaticMarkup(React.createElement(component, props)); }
  finally { console.error = previousError; }
};
const primary = html => html.replace(/<details\b[\s\S]*?<\/details>/g, '');
const marks = html => [...html.matchAll(/<circle\b[^>]*cx="([^"]+)"[^>]*cy="([^"]+)"/g)].map(m => [+m[1], +m[2]]);
const links = html => (html.match(/class="v322-series-line"/g) ?? []).length;

const renderExplanation = props => render(Explanation, { ...props, section: 'response' }) + render(Explanation, { ...props, section: 'mechanism' });
const empty = renderExplanation({ data: null });
for (const label of ['美元、利率与黄金响应', '同版研究窗口', '从宏观变化到黄金响应', '竞争解释', '日频对照', '反证与下一检查']) assert.ok(empty.includes(label), label);
assert.equal(marks(empty).length, 0);
assert.equal(links(empty), 0);
assert.ok(empty.includes('保留资料缺口'));
assert.doesNotMatch(empty, /NaN|Infinity|\[object Object\]/);
const factors = render(Factors, { data, selectedFactor: 'real' });
const factorGroups = ['rates', 'macro', 'liquidity', 'funds', 'structure', 'price'];
const allGroups = factorGroups.map(group => render(Factors, { data, group })).join('');
assert.equal((allGroups.match(/data-factor-id=/g) ?? []).length, 23);
assert.equal((factors.match(/class="v322-factor-table"/g) ?? []).length, 1, 'one selected group is visible');
for (const f of unknownFactors()) assert.ok(allGroups.includes(`id="factor-${f.id}"`));
assert.match(factors, /id="factor-real"[^>]*is-selected/);
assert.match(factors, /v322-number">0 /, 'a saved zero remains zero');
assert.doesNotMatch(primary(factors), /MUST_NOT_INFER_FROM_MIRROR|利多/);
assert.ok(factors.includes('来源与诊断'), 'source disclosure remains available');
assert.doesNotMatch(primary(factors), /source_version/);
assert.ok(factors.includes('最终模型采用：待核验'));
assert.equal(factorGroups.reduce((sum, group) => sum + (render(Factors, { data: null, group }).match(/data-factor-id=/g) ?? []).length, 0), 23);
assert.match(render(Factors, { data, selected: 'cme' }), /id="factor-cme"[^>]*is-selected/);
assert.match(render(Factors, { data, selectedFactor: 'outside-registry' }), /role="alert"/);

const saved = structuredClone(data);
saved.sections.cross_asset_response = { window: '隔离样本比较窗口', as_of: '2026-01-01T05:00:00Z', series: [
  { label: '黄金响应', unit: '美元/盎司', source_id: 'synthetic-source', source_version: 'synthetic-v1', quality_status: 'partial', observed_at: '2026-01-01T04:00:00Z', points: [{ date: '2026-01-01T00:00:00Z', value: 0 }, { date: '2026-01-01T01:00:00Z', value: 3 }, { date: '2026-01-01T04:00:00Z', value: 2 }] },
  { label: '实际利率响应', unit: '%', source_id: 'synthetic-rates', points: [{ date: '2026-01-01T00:00:00Z', value: 2 }] },
  { label: '美元响应', unit: '指数点', source_id: 'synthetic-dollar', points: [{ date: '2026-01-01T00:00:00Z', value: null }] },
] };
saved.sections.daily_comparison = { window: '隔离样本日频窗口', series: [{ label: '黄金日频结构', unit: '美元/盎司', points: [{ date: '2026-01-01', value: 3 }, { date: '2026-01-03', value: null }] }, { label: '实际利率日频背景', unit: '%', points: [] }] };
saved.sections.causal_chain = [{ name: '隔离样本传导链', state: 'conflict', reason: '隔离样本反证不足', competing_explanation: '隔离样本竞争解释', evidence: '已存支持事实', counterevidence: ['已存反证'], next_verification: '已存下一检查', nodes: [
  { label: '事实', value: '已存原始事实', note: '保留原始日期', fact: 'observed' },
  { label: '机制', value: '已存机制说明' }, { label: '价格响应', value: '已存响应说明' }, { label: '下一验证', value: '已存验证条件' },
] }];
saved.sections.counterevidence = ['隔离样本综合反证'];
saved.sections.reassessment_paths = [{ label: '隔离样本保持路径', condition: '原始必要条件', previous: '所存前版判断', current: '所存本版判断', effect: '所存判断影响', boundary: '所存条件限制', reason: '所存变化依据', next_verification: '所存下一验证', status: 'pending' }];
const before = JSON.stringify(saved);
const full = renderExplanation({ data: saved });
assert.equal(marks(full).length, 5);
assert.equal(links(full), 0, 'no continuity assertion means isolated points');
const coords = marks(full);
assert.equal(coords[1][0] - coords[0][0], (coords[2][0] - coords[0][0]) / 4, 'time spacing is temporal, never ordinal');
for (const text of ['美元/盎司', '指数点', '已存原始事实', '已存机制说明', '已存响应说明', '已存验证条件', '存在冲突', '隔离样本竞争解释', '隔离样本综合反证']) assert.ok(primary(full).includes(text), text);
assert.equal((full.match(/class="v322-flow-node"/g) ?? []).length, 4, 'only the one saved causal chain is shown; empty slots do not become repeated panels');
assert.equal((empty.match(/class="v322-flow-node"/g) ?? []).length, 0);
assert.equal((empty.match(/class="v322-saved-plot"/g) ?? []).length, 5, 'empty data preserves all original chart coordinate frames');
assert.match(empty, /观察日期待补/);
assert.equal((full.match(/class="v322-facet-value"/g) ?? []).length, 3, 'daily charts keep original panel headings, without a second KPI row');
assert.ok(full.includes('v322-daily-grid'));
assert.match(full, /2026-01-01T04:00:00Z/);
assert.match(full, /质量 部分可用/);
assert.equal(JSON.stringify(saved), before, 'rendering must not modify persisted content');
const path = primary(render(Reassessment, { data: saved }));
for (const text of ['原始必要条件', '所存前版判断', '所存本版判断', '所存判断影响', '所存条件限制', '所存变化依据', '所存下一验证', '待验证']) assert.ok(path.includes(text), text);
assert.match(render(Reassessment, { data: null }), /改判路径资料暂缺/);

function plot(series) {
  const d = structuredClone(data); d.sections.cross_asset_response = { series: [series] };
  return renderExplanation({ data: d });
}
const continuous = { label: '隔离连续序列', unit: '%', source_id: 'synthetic-source', source_version: 'synthetic-v1', continuity: 'continuous', interval_ms: 86400000,
  points: [{ date: '2026-01-01', value: 0 }, { date: '2026-01-02', value: 2 }, { date: '2026-01-03', value: null }, { date: '2026-01-04', value: 4 }, { date: '2026-01-05', value: 5 }] };
assert.equal(links(plot(continuous)), 2, 'null separates continuous segments');
const flatTicks = primary(plot({ ...continuous, display_precision: 0, points: [{ date: '2026-01-01', value: 0 }] }));
for (const tick of ['-1.0', '-0.5', '0.0', '0.5', '1.0']) assert.ok(flatTicks.includes(`>${tick}</text>`), `distinct flat-series axis label ${tick}`);
assert.equal(links(plot({ ...continuous, source_version: null })), 0);
assert.equal(links(plot({ ...continuous, source_id: null })), 0);
assert.equal(links(plot({ ...continuous, continuity: null })), 0);
assert.equal(links(plot({ ...continuous, interval_ms: null })), 0);
assert.equal(links(plot({ ...continuous, points: continuous.points.map((p, i) => ({ ...p, source_id: i === 4 ? 'different' : undefined })) })), 0);
assert.equal(links(plot({ ...continuous, points: [continuous.points[0], continuous.points[3]] })), 0, 'omitted dates are gaps too');
assert.equal(links(plot({ ...continuous, points: [continuous.points[1], continuous.points[0]] })), 0, 'reverse chronology is not reordered');
assert.equal(links(plot({ ...continuous, points: [continuous.points[0], continuous.points[0]] })), 0);
const uneven = { ...continuous, interval_ms: null, points: saved.sections.cross_asset_response.series[0].points };
const expected = uneven.points.map(p => p.date);
assert.equal(links(plot({ ...uneven, expected_dates: expected })), 2, 'explicit saved calendar permits uneven intraday samples');
assert.equal(links(plot({ ...uneven, expected_dates: expected, points: [uneven.points[0], uneven.points[2]] })), 0, 'absent expected sample is a gap');
assert.equal(links(plot({ ...uneven, expected_dates: ['invalid'] })), 0);
assert.equal(links(plot({ ...continuous, points: [{ date: '2026-01-01', value: 1 }, { date: '2026-01-02T00:00:00Z', value: 2 }] })), 0, 'day precision cannot be promoted into an intraday instant');
assert.equal(marks(plot({ ...continuous, unit: null })).length, 0);
assert.equal(marks(plot({ ...continuous, points: [{ date: '2026-02-30', value: 2 }, { date: 'not-a-date', value: 0 }, { date: '2026-01-01', value: Infinity }, { date: '2026-01-02', value: NaN }] })).length, 0);
assert.equal(marks(plot({ ...continuous, points: [{ date: '2026-01-01', value: 2, unit: 'bp' }] })).length, 0, 'conflicting point units cannot enter the axis');
for (const values of [[-1e308, 1e308], [Number.MIN_VALUE, Number.MIN_VALUE]]) assert.doesNotMatch(plot({ ...continuous, points: values.map((value, i) => ({ date: `2026-01-0${i + 1}`, value })) }), /NaN|Infinity/);
assert.doesNotMatch(plot({ series: {} }), /NaN|Infinity|\[object Object\]/);

// Adapter is the only eligibility authority. Rendering receives its normalized result.
const mirror = structuredClone(fixture); mirror.factors[0].impact_label = 'bullish'; mirror.factors[0].mechanism = '不得从独立镜像展示的结论';
const normalizedMirror = normalizeResearchWorkbench(mirror, { mode: 'observation' });
assert.equal(normalizedMirror.factors[0].impact_label, 'unknown');
assert.doesNotMatch(primary(render(Factors, { data: normalizedMirror })), /不得从独立镜像展示的结论|利多/);
const qualified = structuredClone(saved); qualified.factors[0].impact_label = 'bullish'; qualified.factors[0].consumption_status = 'proven';
assert.match(primary(render(Factors, { data: qualified })), /利多/);
assert.doesNotMatch(primary(render(Factors, { data: qualified, stale: true })), />利多</);
assert.match(primary(renderExplanation({ data: qualified, stale: true })), /上次记录 · 待重验/);

// The actual focus control toggles the chain and leaves all other chains visible.
// CausalChains owns its own local state, so use a mocked React renderer to capture
// nested components while preserving their real click handler and useState behavior.
let active = null, handler;
const interactionLoad = loader({ ...noNetwork,
  './SavedResearchChart': { SavedResearchChart: () => null },
  react: { ...React, useState: () => [active, value => { active = value; }] } });
const interactive = interactionLoad('@/components/research-workbench/V322ResearchPanels').V322ResearchExplanation;
function traverse(element) {
  if (!element || typeof element !== 'object') return;
  if (Array.isArray(element)) return element.forEach(traverse);
  if (typeof element.type === 'function') return traverse(element.type(element.props));
  if (element.type === 'button' && Object.hasOwn(element.props, 'aria-pressed')) handler = element.props.onClick;
  traverse(element.props?.children);
}
traverse(interactive({ data: saved, section: 'mechanism' })); assert.equal(active, null); assert.equal(typeof handler, 'function');
handler(); assert.equal(active, 0);
traverse(interactive({ data: saved, section: 'mechanism' })); handler(); assert.equal(active, null);

console.log('V322 research PASS: 23 registry factors / 6 groups, compatible selection props, raw provenance disclosure, saved causal/competing/path content, real focus interaction, independent units, temporal positioning, continuous segments and gaps, missing/invalid data, mirror and stale directions. Offline synthetic render checks only; Core screenshot acceptance remains required.');

const instrumentText = structuredClone(saved);
instrumentText.sections.causal_chain[0].nodes[0].value = 'Brent 115.2';
assert.ok(primary(renderExplanation({ data: instrumentText })).includes('Brent 115.2'), 'instrument names are stored text, not opaque enum codes');
instrumentText.sections.causal_chain[0].nodes[0].value = '<script>alert(1)</script>';
assert.doesNotMatch(renderExplanation({ data: instrumentText }), /<script>/, 'stored text is escaped by React');
const badDateFacts = structuredClone(data);
badDateFacts.factors[0].facts = [{ key: 'date', label: '观测日', value: '2026-02-30', unit: null, observed_date: '2026-02-30', observed_at: '2026-02-30T12:00:00Z', source_id: 'synthetic', source_version: null, quality_status: 'unknown', missing_reason: null }];
const badDates = primary(render(Factors, { data: badDateFacts }));
assert.doesNotMatch(badDates, /2026-02-30/); assert.match(badDates, /日期待核验|时间待核验/);
console.log('Stored text and dates PASS: Latin instrument facts preserved and escaped, invalid observation dates never shown as valid dates.');
