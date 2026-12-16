import { fetchJson } from '@/adapters/apiClient';
import { normalizeResearchEvidenceProjection, validResearchTimestamp } from './researchEvidence';
import { FACTOR_REGISTRY, type ResearchWorkbench, type WorkbenchSelection, type WorkbenchFactor, type WorkbenchFact } from '@/types/research-workbench';
import { normalizeResearchIdentity } from '@/adapters/researchIdentity';
import type { WorkbenchView, WorkbenchDelivery, WorkbenchVersions, WorkbenchFulltext, WorkbenchFulltextSelection, LegacyResearchSource } from '@/types/research-workbench';
import type { GoldWorkspace } from '@/types/gold-workspace';

/** Select stored research separately from the homepage's independent observations. */
export function homeWorkbenchSelection(workspace: GoldWorkspace | null, query: URLSearchParams | null, saved?: GoldWorkspace['research']): WorkbenchSelection {
  if (saved || query?.has('result_id') || query?.has('snapshot_id') || query?.get('mode') === 'frozen_research') return {
    mode: 'frozen_research', resultId: query?.get('result_id'), viewId: query?.get('view_id'), resultHash: query?.get('result_hash'), snapshotId: query?.get('snapshot_id') ?? saved?.snapshot_id,
    runId: query?.get('run_id') ?? saved?.run_id,
    researchVersion: query?.get('research_version') ?? query?.get('version'),
  };
  const research = workspace?.research;
  const exactId = (value: unknown): value is string => typeof value === 'string' && value.length > 0 && value.trim() === value;
  const identity = research?.research_identity;
  if (!research || research.status === 'unavailable' || research.latest_status === 'unavailable' || workspace?.read_status?.research === 'timeout'
    || !exactId(research.snapshot_id) || !exactId(research.run_id)
    || identity?.binding?.status === 'mismatched'
    || (identity?.snapshot_id != null && identity.snapshot_id !== research.snapshot_id)
    || (identity?.run_id != null && identity.run_id !== research.run_id)
    || (identity?.research_version != null && !exactId(identity.research_version))) return { mode: 'observation' };
  return { mode: 'frozen_research', snapshotId: research.snapshot_id, runId: research.run_id };
}

export const record = (v: unknown): Record<string, unknown> => v && typeof v === 'object' && !Array.isArray(v) ? v as Record<string, unknown> : {};
const text = (v: unknown): string | null => typeof v === 'string' && v.length > 0 ? v : null;
const strings = (v: unknown): string[] => Array.isArray(v) ? v.filter((s): s is string => typeof s === 'string') : [];
// Compare aware instants only after calendar validation. Date.parse truncates
// sub-millisecond digits, so retain the full fraction when checking identity.
export const sameResearchInstant = (a: unknown, b: unknown): boolean => {
  if (!validResearchTimestamp(a) || !validResearchTimestamp(b)) return false;
  const fraction = (value: string) => (value.match(/\.(\d+)/)?.[1] ?? '').replace(/0+$/, '');
  return Date.parse(a) === Date.parse(b) && fraction(a) === fraction(b);
};
export class WorkbenchBindingError extends Error {}
export function researchWorkbenchUrl(selection: WorkbenchSelection): string {
  const query = new URLSearchParams({ mode: selection.mode });
  if (selection.mode === 'frozen_research') {
    if (selection.resultHash != null) requireHash(selection.resultHash);
    if (selection.resultId == null && selection.snapshotId == null) throw new WorkbenchBindingError('冻结研究缺少精确 snapshot_id 或 result_id');
    for (const [key, value] of [['snapshot_id', selection.snapshotId], ['run_id', selection.runId], ['result_id', selection.resultId], ['view_id', selection.viewId]]) {
      if (value != null) { requireId(value, key!); query.set(key!, value); }
    }
  } else if (selection.resultId != null || selection.viewId != null || selection.resultHash != null) throw new WorkbenchBindingError('独立观测不能指定 result/view');
  return `/api/research/workbench?${query}`;
}
function fact(value: unknown): WorkbenchFact {
  const r = record(value);
  if (r.kind != null && r.kind !== 'observation' && r.kind !== 'input_reference') throw new Error('事实类型不可识别');
  return { kind: r.kind === 'input_reference' ? 'input_reference' : 'observation', key: text(r.key) ?? 'unknown', label: text(r.label) ?? text(r.key) ?? '未命名事实',
    value: typeof r.value === 'string' || (typeof r.value === 'number' && Number.isFinite(r.value)) ? r.value : null,
    unit: text(r.unit), observed_date: text(r.observed_date), observed_at: text(r.observed_at),
    source_id: text(r.source_id), source_version: text(r.source_version), quality_status: text(r.quality_status) ?? 'unknown', missing_reason: text(r.missing_reason),
    source_path: text(r.source_path), source_payload_hash: text(r.source_payload_hash), reported_record: r.reported_record == null ? null : record(r.reported_record) };
}

function normalizeLegacy(value: unknown, identity: Record<string, unknown>): LegacyResearchSource {
  const r = record(value);
  requireId(identity.snapshot_id, 'snapshot_id'); requireId(identity.run_id, 'run_id');
  requireHash(r.snapshot_payload_hash);
  if (r.kind !== 'legacy_snapshot_agent' || r.publish_allowed !== false || r.output_mode !== 'candidate'
    || r.snapshot_payload_hash !== identity.content_hash || !['partial', 'success'].includes(String(r.snapshot_status))
    || !Array.isArray(r.agents) || !r.agents.length || r.agents.length > 16) throw new WorkbenchBindingError('存档研究来源不匹配');
  const agents = r.agents.map(value => {
    const a = record(value);
    for (const key of ['id', 'agent_name', 'module', 'version']) requireId(a[key], key);
    requireHash(a.payload_hash);
    return a as unknown as LegacyResearchSource['agents'][number];
  });
  if (new Set(agents.map(a => a.id)).size !== agents.length) throw new WorkbenchBindingError('存档来源重复');
  let narrative: LegacyResearchSource['narrative'] = null;
  if (r.narrative != null) {
    const n = record(r.narrative); requireHash(n.content_hash); requireHash(n.source_payload_hash);
    if (typeof n.markdown !== 'string' || !n.markdown.length || n.title !== '存档研究正文'
      || !agents.some(a => a.id === n.source_agent_id && a.payload_hash === n.source_payload_hash)) throw new WorkbenchBindingError('存档正文来源不匹配');
    narrative = n as unknown as NonNullable<LegacyResearchSource['narrative']>;
  }
  return { kind: 'legacy_snapshot_agent', snapshot_payload_hash: r.snapshot_payload_hash as string,
    agents, report_id: text(r.report_id), snapshot_status: r.snapshot_status as string, output_mode: 'candidate',
    publish_allowed: false, narrative, unmapped_passport: Array.isArray(r.unmapped_passport) ? r.unmapped_passport.map(record) : [], reason_codes: strings(r.reason_codes) };
}
export function unknownFactors(): WorkbenchFactor[] {
  return FACTOR_REGISTRY.map(([id, label, group]) => ({ id, label, group, status: 'unknown', facts: [], impact_label: 'unknown', impact_horizon: null, mechanism: null, price_response: null, counterevidence: [], next_verification: null, consumption_status: 'unknown' }));
}
/** Transport validation only. No factor ranking, financial derivation or eligibility calculation. */
export function normalizeResearchWorkbench(value: unknown, selection: WorkbenchSelection): ResearchWorkbench {
  const raw = record(value), id = record(raw.identity), ri = record(id.research_identity);
  if (raw.schema_version !== 'research_workbench.v1' || raw.mode !== selection.mode || raw.execution_allowed !== false
    || !['available', 'partial', 'unavailable', 'mismatched'].includes(String(raw.status)) || !Array.isArray(raw.factors)) throw new Error('综合分析 DTO 格式不可用');
  if (raw.status === 'mismatched') throw new WorkbenchBindingError('所选研究身份错配，已关闭内容');
  if (selection.mode === 'frozen_research' && ((raw.status !== 'unavailable' || raw.identity !== null)
    && ((selection.snapshotId != null && id.snapshot_id !== selection.snapshotId) || (selection.resultId != null && id.result_id !== selection.resultId) || (selection.viewId != null && id.view_id !== selection.viewId) || (selection.runId && id.run_id !== selection.runId)
      || (selection.researchVersion && ri.research_version !== selection.researchVersion)))) throw new WorkbenchBindingError('所选 snapshot/run/version 与返回研究不同');
  if (Object.keys(ri).length && ((ri.snapshot_id && ri.snapshot_id !== id.snapshot_id) || (ri.run_id && ri.run_id !== id.run_id))) throw new WorkbenchBindingError('研究身份内部错配');
  const delivery = raw.delivery == null ? null : normalizeDelivery(raw.delivery, id, selection);
  const legacy = raw.legacy_source == null ? null : normalizeLegacy(raw.legacy_source, id);
  if (legacy && (selection.mode !== 'frozen_research' || delivery || selection.resultId != null || selection.viewId != null || selection.resultHash != null || raw.evidence_projection != null || raw.status !== 'partial')) throw new WorkbenchBindingError('存档阅读不能混入当前交付资格');
  if (selection.mode === 'observation' && delivery) throw new WorkbenchBindingError('独立观测不能承接冻结交付');
  if (selection.resultId && raw.status !== 'unavailable' && !delivery) throw new WorkbenchBindingError('所选结果缺少交付身份');
  const rows = raw.factors.map(record);
  if (new Set(rows.map(r => r.id)).size !== rows.length || rows.some(r => !FACTOR_REGISTRY.some(([id]) => id === r.id))) throw new Error('因素 ID 重复或不在23项登记中');
  const usable = raw.status !== 'unavailable';
  const projection = raw.evidence_projection == null || !usable ? null : normalizeResearchEvidenceProjection(raw.evidence_projection);
  const p = projection?.schema_parsed ? projection.projection : null;
  const binding = p?.selected_identity;
  if (p && selection.mode === 'frozen_research' && (p.status === 'mismatched' || (binding &&
    ((selection.snapshotId != null && binding.snapshot_id !== selection.snapshotId) || binding.snapshot_id !== id.snapshot_id || binding.run_id !== id.run_id
      || binding.research_version !== ri.research_version || (selection.runId && binding.run_id !== selection.runId)
      || (selection.researchVersion && binding.research_version !== selection.researchVersion)
      || ['scope', 'rule_version'].some(key => ri[key] != null && ri[key] !== binding[key as keyof typeof binding])
      || (ri.as_of != null && !sameResearchInstant(ri.as_of, binding.as_of))
      || (ri.valid_until != null && !sameResearchInstant(ri.valid_until, binding.valid_until))
      || (id.as_of != null && !sameResearchInstant(id.as_of, binding.as_of)))))) throw new WorkbenchBindingError('已存证据投影与所选研究身份不同');
  const factors = unknownFactors().map(base => {
    const r = usable ? rows.find(r => r.id === base.id) : undefined;
    if (!r) return base;
    const proven = r.consumption_status === 'proven';
    // Backend owns qualification. Require its exact conclusion assertion and matching
    // display fields, independently of whether the final model consumed this factor.
    const conclusionId = text(r.conclusion_id);
    const conclusion = p?.conclusions.find(c => c.conclusion_id === conclusionId);
    const explained = selection.mode === 'frozen_research' && binding && p?.status === 'available' && p.binding_status === 'matched'
      && conclusion?.display_eligible === true && conclusionId?.trim() === conclusionId
      && r.impact_label === conclusion.effective_impact_label && r.impact_horizon === conclusion.impact_horizon
      && r.mechanism === conclusion.impact_mechanism && r.price_response === conclusion.price_response
      && r.next_verification === conclusion.next_verification && JSON.stringify(r.counterevidence) === JSON.stringify(conclusion.counterevidence);
    return { ...base, status: r.status === 'available' || r.status === 'partial' ? r.status : 'unknown',
      conclusion_id: conclusionId,
      facts: Array.isArray(r.facts) ? r.facts.map(fact) : [],
      impact_label: explained ? conclusion.effective_impact_label : 'unknown',
      impact_horizon: explained ? conclusion.impact_horizon : null, mechanism: explained ? conclusion.impact_mechanism : legacy ? text(r.mechanism) : null,
      price_response: explained ? conclusion.price_response : null, counterevidence: strings(r.counterevidence), next_verification: text(r.next_verification),
      consumption_status: legacy ? 'unknown' : proven ? 'proven' : r.consumption_status === 'mirror' ? 'mirror' : 'unknown',
    } as WorkbenchFactor;
  });
  const sections = usable ? record(raw.sections) : {};
  const savedSections = selection.mode === 'frozen_research' ? sections : {};
  const summary = record(savedSections.summary);
  const focusSummaries = Array.isArray(savedSections.focus_summaries) ? savedSections.focus_summaries.map(record).flatMap(row => {
    const factor = factors.find(item => item.id === row.factor_id);
    if (!factor || typeof row.id !== 'string' || !row.id || row.id.trim() !== row.id || typeof row.label !== 'string' || !row.label.trim()) return [];
    return [{ id: row.id, label: row.label, factor_id: factor.id, identity: text(row.identity), fact_summary: text(row.fact_summary), window: text(row.window),
      mechanism: text(row.mechanism), price_response: text(row.price_response), next_verification: text(row.next_verification) }];
  }) : [];
  const competing = Array.isArray(savedSections.competing_explanations) ? savedSections.competing_explanations.map(record).map(row => ({
    label: text(row.label), evidence: text(row.evidence), counterevidence: text(row.counterevidence), next_verification: text(row.next_verification), status: text(row.status),
  })) : [];
  return { schema_version: 'research_workbench.v1', mode: selection.mode,
    status: raw.status === 'available' && rows.length !== 23 ? 'partial' : raw.status as ResearchWorkbench['status'],
    delivery, legacy_source: legacy, generated_at: text(raw.generated_at), identity: text(id.snapshot_id) ? { snapshot_id: id.snapshot_id as string, result_id: text(id.result_id), view_id: text(id.view_id), run_id: text(id.run_id), content_hash: text(id.content_hash), as_of: text(id.as_of), research_identity: normalizeResearchIdentity(id.research_identity) } : null,
    factors, focus_factor_ids: usable ? strings(raw.focus_factor_ids).filter((id): id is WorkbenchFactor['id'] => factors.some(f => f.id === id)) : [],
    sections: { summary: Object.keys(summary).length ? { title: text(summary.title), mechanism: text(summary.mechanism), change: text(summary.change), counterevidence: text(summary.counterevidence), gap: text(summary.gap), next_verification: text(summary.next_verification) } : null,
      focus_summaries: focusSummaries, competing_explanations: competing,
      causal_chain: Array.isArray(sections.causal_chain) ? sections.causal_chain : [], cross_asset_response: sections.cross_asset_response ?? null, daily_comparison: sections.daily_comparison ?? null,
      counterevidence: strings(sections.counterevidence), reassessment_paths: Array.isArray(sections.reassessment_paths) ? sections.reassessment_paths : [] },
    evidence_projection: projection, reason_codes: strings(raw.reason_codes), execution_allowed: false };
}
export async function fetchResearchWorkbench(selection: WorkbenchSelection, signal?: AbortSignal): Promise<ResearchWorkbench> {
  return normalizeResearchWorkbench(await fetchJson<unknown>(researchWorkbenchUrl(selection), { signal }), selection);
}

function requireId(value: unknown, label: string): asserts value is string {
  if (typeof value !== 'string' || !value || value.trim() !== value) throw new WorkbenchBindingError(`${label} 精确身份无效`);
}
function requireHash(value: unknown): asserts value is string {
  if (typeof value !== 'string' || !/^[a-f0-9]{64}$/.test(value)) throw new WorkbenchBindingError('交付内容 hash 无效');
}
function normalizeViews(value: unknown): WorkbenchView[] {
  if (!Array.isArray(value) || !value.length || value.length > 16) throw new WorkbenchBindingError('已存视角目录无效');
  const views = value.map(item => {
    const r = record(item); requireId(r.view_id, 'view_id'); requireId(r.label, 'view label');
    for (const dimension of ['horizon', 'scenario']) {
      const key = r[`${dimension}_key`], label = r[`${dimension}_label`];
      if (key !== null) { requireId(key, dimension); requireId(label, `${dimension} label`); }
      else if (label !== null) throw new WorkbenchBindingError('视角分组 key/label 不一致');
    }
    return { view_id: r.view_id, label: r.label, horizon_key: r.horizon_key as string | null, horizon_label: r.horizon_label as string | null,
      scenario_key: r.scenario_key as string | null, scenario_label: r.scenario_label as string | null };
  });
  if (new Set(views.map(v => v.view_id)).size !== views.length) throw new WorkbenchBindingError('已存视角 ID 重复');
  for (const dimension of ['horizon', 'scenario'] as const) {
    const labels = new Map<string | null, string | null>();
    for (const view of views) {
      const key = view[`${dimension}_key`], label = view[`${dimension}_label`];
      if (labels.has(key) && labels.get(key) !== label) throw new WorkbenchBindingError('视角分组标签冲突');
      labels.set(key, label);
    }
  }
  return views;
}
function normalizeDelivery(value: unknown, id: Record<string, unknown>, selection: WorkbenchSelection): WorkbenchDelivery {
  const d = record(value), fulltext = record(d.fulltext);
  requireId(d.result_id, 'result_id'); requireHash(d.content_hash);
  const views = normalizeViews(d.views);
  requireId(id.snapshot_id, 'snapshot_id'); requireId(id.run_id, 'run_id'); requireHash(id.content_hash);
  // identity.content_hash remains the AnalysisSnapshot hash; delivery.content_hash is the immutable result hash.
  if (d.result_id !== id.result_id || d.selected_view_id !== id.view_id
    || !views.some(v => v.view_id === d.default_view_id) || !views.some(v => v.view_id === d.selected_view_id)
    || (selection.resultHash != null && d.content_hash !== selection.resultHash)
    || (selection.resultId != null && d.result_id !== selection.resultId) || (selection.viewId != null && d.selected_view_id !== selection.viewId)) throw new WorkbenchBindingError('交付 result/view/hash 与所选研究不同');
  if (typeof fulltext.available !== 'boolean') throw new WorkbenchBindingError('正文可用状态无效');
  if (fulltext.available) requireHash(fulltext.content_hash);
  else if (fulltext.content_hash != null) requireHash(fulltext.content_hash);
  return { result_id: d.result_id, content_hash: d.content_hash, default_view_id: d.default_view_id as string,
    selected_view_id: d.selected_view_id as string, views,
    fulltext: { available: fulltext.available, content_hash: text(fulltext.content_hash), title: text(fulltext.title) } };
}
export function researchWorkbenchVersionsUrl(snapshotId?: string | null, limit = 30): string {
  if (!Number.isInteger(limit) || limit < 1 || limit > 30) throw new Error('版本目录读取上限为30');
  const query = new URLSearchParams({ limit: String(limit) });
  if (snapshotId != null) { requireId(snapshotId, 'snapshot_id'); query.set('snapshot_id', snapshotId); }
  return `/api/research/workbench/versions?${query}`;
}
export function normalizeResearchWorkbenchVersions(value: unknown, snapshotId?: string | null, limit = 30): WorkbenchVersions {
  const r = record(value);
  if (r.schema_version !== 'research_workbench_versions.v1' || r.execution_allowed !== false
    || !['available', 'partial', 'unavailable'].includes(String(r.status)) || !Array.isArray(r.items) || r.items.length > limit) throw new Error('版本目录 DTO 格式不可用');
  const items = r.items.map(item => {
    const v = record(item);
    for (const key of ['result_id', 'snapshot_id', 'run_id', 'label']) requireId(v[key], key);
    requireHash(v.content_hash);
    const views = normalizeViews(v.views);
    if (!views.some(view => view.view_id === v.default_view_id) || !validResearchTimestamp(v.produced_at)
      || (snapshotId != null && v.snapshot_id !== snapshotId) || typeof v.fulltext_available !== 'boolean') throw new WorkbenchBindingError('版本目录身份/来源无效');
    return { result_id: v.result_id as string, snapshot_id: v.snapshot_id as string, run_id: v.run_id as string, label: v.label as string,
      content_hash: v.content_hash, produced_at: v.produced_at, trade_date: text(v.trade_date), as_of: text(v.as_of),
      default_view_id: v.default_view_id as string, views, fulltext_available: v.fulltext_available };
  });
  if (new Set(items.map(v => v.result_id)).size !== items.length || (r.status === 'unavailable' && items.length)) throw new WorkbenchBindingError('版本目录记录冲突');
  return { schema_version: 'research_workbench_versions.v1', status: r.status as WorkbenchVersions['status'], generated_at: text(r.generated_at), items, reason_codes: strings(r.reason_codes), execution_allowed: false };
}
export async function fetchResearchWorkbenchVersions(snapshotId?: string | null, signal?: AbortSignal): Promise<WorkbenchVersions> {
  return normalizeResearchWorkbenchVersions(await fetchJson<unknown>(researchWorkbenchVersionsUrl(snapshotId), { signal }), snapshotId);
}
export function researchWorkbenchFulltextUrl(selection: WorkbenchFulltextSelection): string {
  const query = new URLSearchParams();
  for (const [key, value] of [['result_id', selection.resultId], ['view_id', selection.viewId], ['snapshot_id', selection.snapshotId], ['run_id', selection.runId]]) {
    requireId(value, key); query.set(key, value);
  }
  requireHash(selection.resultContentHash); requireHash(selection.fulltextContentHash);
  return `/api/research/workbench/fulltext?${query}`;
}
export async function normalizeResearchWorkbenchFulltext(value: unknown, selection: WorkbenchFulltextSelection): Promise<WorkbenchFulltext> {
  researchWorkbenchFulltextUrl(selection);
  const r = record(value), id = record(r.identity);
  if (r.schema_version !== 'research_workbench_fulltext.v1' || r.execution_allowed !== false || !['available', 'unavailable'].includes(String(r.status))) throw new Error('同版全文 DTO 格式不可用');
  if (id.result_id !== selection.resultId || id.view_id !== selection.viewId || id.snapshot_id !== selection.snapshotId
    || id.run_id !== selection.runId || id.content_hash !== selection.resultContentHash) throw new WorkbenchBindingError('同版全文 result/view/snapshot/run/hash 不同');
  if (r.status === 'available') {
    if (typeof r.markdown !== 'string' || !r.markdown.length || r.content_hash !== selection.fulltextContentHash) throw new WorkbenchBindingError('同版正文 hash 或内容无效');
    const bytes = new TextEncoder().encode(r.markdown);
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
    if (hash !== r.content_hash) throw new WorkbenchBindingError('同版正文 SHA256 校验失败');
  } else if (r.markdown != null || r.content_hash != null) throw new WorkbenchBindingError('不可用全文包含未核验正文');
  return { schema_version: 'research_workbench_fulltext.v1', status: r.status as WorkbenchFulltext['status'],
    identity: { result_id: id.result_id as string, view_id: id.view_id as string, snapshot_id: id.snapshot_id as string, run_id: id.run_id as string, content_hash: id.content_hash as string },
    title: text(r.title), markdown: r.status === 'available' ? r.markdown as string : null, content_hash: text(r.content_hash), execution_allowed: false };
}
export async function fetchResearchWorkbenchFulltext(selection: WorkbenchFulltextSelection, signal?: AbortSignal): Promise<WorkbenchFulltext> {
  return normalizeResearchWorkbenchFulltext(await fetchJson<unknown>(researchWorkbenchFulltextUrl(selection), { signal }), selection);
}
