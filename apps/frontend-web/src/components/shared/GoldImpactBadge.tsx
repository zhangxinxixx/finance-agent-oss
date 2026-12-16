import { FAStatusPill } from './FAStatusPill';
import { effectiveGoldImpact, legacyGoldImpact, type GoldImpactPresentation } from './goldImpactPresentation';
import type { GoldFactStatus } from '@/types/gold-workspace';
import type { NormalizedResearchEvidence } from '@/types/research-evidence';
import { ResearchContextMeta } from './ResearchContextMeta';
import '@/styles/research-impact.css';

export function GoldImpactBadge(props: { impact: unknown; reviewOnly?: boolean; status?: GoldFactStatus } | { presentation: GoldImpactPresentation }) {
  const view = 'presentation' in props ? props.presentation : legacyGoldImpact(props.impact, props.reviewOnly, props.status);
  return <FAStatusPill tone={view.tone} dot={false} className={`gold-impact-badge${view.tone === 'up' || view.tone === 'down' ? ` gold-impact-badge--${view.tone}` : ''}`}>{view.label}</FAStatusPill>;
}
const qualityLabels = { passed: '通过', partial: '部分通过', failed: '失败', unknown: '未知' };
const validityLabels = { current: '当前', historical: '历史', expired: '已到期', invalidated: '已作废', unknown: '未知' };
const eligibilityLabels = { eligible: '合格', ineligible: '不合格', unknown: '未知', unavailable: '不可用', historical: '历史', expired: '已到期' };
const responseLabels = { confirmed: '已确认', not_realized: '未兑现', contradicted: '价格背离', mixed: '分歧', unknown: '未知' };
const storedLabels = { bullish: '利多', bearish: '利空', mixed: '分歧', unknown: '未知' };

const horizonLabel = (value: string) => ({ short: '短期', long: '长期', short_term: '短期', long_term: '长期' }[value] ?? value);
// Translate saved reason codes only; never derive eligibility from evidence here.
function reasonLabel(code: string): string {
  const labels: Record<string, string> = {
    invalid_projection_transport: '研究记录格式不完整或相互矛盾，当前影响标注暂不可用',
    source_contract_unavailable: '暂无可用的已存研究证据记录',
    schema_version_missing: '这份研究记录暂时读不了',
    evaluation_at_missing: '缺少本次投影的评估时点',
    evaluation_before_as_of: '记录的评估时点早于研究时点',
    collection_expired_at_evaluation: '研究记录在所存评估时点已到期',
    impact_label_unknown: '记录的研究方向未知',
    required_evidence_dependency_missing: '结论未记录必要证据依赖',
  };
  if (Object.prototype.hasOwnProperty.call(labels, code)) return labels[code];
  if (/^binding_.+_mismatch$/.test(code)) return '所选研究和保存记录不是同一版';
  for (const [prefix, label] of [['unsupported_schema_version:', '这份研究记录暂时读不了'], ['selected_identity_invalid:', '所选研究记录不完整'], ['collection_invalid:', '保存的研究记录不完整'], ['evaluation_at_invalid:', '记录的评估时间无效']]) {
    if (code.startsWith(prefix)) return label;
  }
  const state = /^(collection|conclusion)_(historical|expired|invalidated|unknown)$/.exec(code);
  if (state) return `${state[1] === 'collection' ? '研究记录' : '结论'}${validityLabels[state[2] as keyof typeof validityLabels] === '未知' ? '的有效状态未知' : `已标记为${validityLabels[state[2] as keyof typeof validityLabels]}`}`;
  const quality = /^(?:conclusion|evidence_.+)_quality_(passed|partial|failed|unknown)$/.exec(code);
  if (quality) return `记录的${code.startsWith('conclusion_') ? '结论' : '证据'}质量检查：${qualityLabels[quality[1] as keyof typeof qualityLabels]}`;
  const eligibility = /^(?:conclusion|evidence_.+)_eligibility_(eligible|ineligible|unknown|unavailable|historical|expired)$/.exec(code);
  if (eligibility) return `记录的${code.startsWith('conclusion_') ? '结论' : '证据'}资格：${eligibilityLabels[eligibility[1] as keyof typeof eligibilityLabels]}`;
  const evidenceReasons: Record<string, string> = {
    source_refs_missing: '证据缺少来源引用', source_identity_unreferenced: '证据来源与引用身份不对应',
    observation_missing: '证据缺少观测时间或观察期', available_at_missing: '证据缺少可用时间',
    available_after_as_of: '证据在研究时点之后才可用', observed_after_as_of: '证据观测时间晚于研究时点',
    published_after_as_of: '证据发布时间晚于研究时点', ingested_after_evaluation: '证据入库时间晚于所存评估时点',
    horizon_mismatch: '证据适用期限与结论期限不一致', missing: '引用的证据记录缺失',
  };
  if (code.startsWith('evidence_')) {
    for (const [suffix, label] of Object.entries(evidenceReasons)) if (code.endsWith(`_${suffix}`)) return label;
  }
  return '记录中仍有未能解释的限制，请核对对应研究与证据记录';
}
const reasonText = (codes: string[]) => codes.map(reasonLabel).join('；');

/** Read-only rendering of normalized saved output; no fetch or domain qualification. */
export function ResearchImpactSummary({ data }: { data: NormalizedResearchEvidence }) {
  const p = data.projection;
  return <section className="research-impact-summary" aria-label="已存研究影响与质量">
    <p className="fa-muted-text">{data.schema_parsed ? '研究记录格式可读；格式检查不代表质量或来源核验通过。' : '研究记录格式不可用，当前影响标注暂不可用。'}本次投影未执行来源核验，请以引用证据和对应核验记录为准。</p>
    <ResearchContextMeta identity={p.selected_identity} evaluationAt={p.evaluation_at} />
    {p.reason_codes.length ? <p className="fa-body-text">投影限制：{reasonText(p.reason_codes)}</p> : null}
    {!p.conclusions.length ? <p className="fa-body-text">影响未知：暂无可读的已存结论。</p> : null}
    {p.conclusions.map(c => {
      const history = ['historical', 'expired'].includes(p.collection_status ?? '') || ['historical', 'expired'].includes(c.validity_status) || ['historical', 'expired'].includes(c.stored_eligibility);
      const view = effectiveGoldImpact(c.effective_impact_label, c.display_eligible, history);
      const current = c.display_eligible && view.tone !== 'dim';
      return <article className="research-impact-conclusion" key={c.conclusion_id} aria-label={`已存研究结论 · ${horizonLabel(c.impact_horizon)}`}>
        <div className="research-impact-heading"><GoldImpactBadge presentation={view} /><span className="fa-label">期限：{horizonLabel(c.impact_horizon)}</span></div>
        {c.judgment ? <p className="fa-body-text">{current ? '已存判断' : '原研究判断（审计参考）'}：{c.judgment}</p> : null}
        {!current ? <p className="fa-body-text">原研究方向（审计参考）：{storedLabels[c.stored_impact_label]}；不代表当前方向。</p> : null}
        <p className="fa-body-text">机制：{c.impact_mechanism ?? '未提供'}</p>
        <p className="fa-body-text">{c.stored_impact_label === 'bullish' && c.price_response === 'not_realized' ? current ? '利多未兑现' : '原研究价格响应（审计参考）：利多未兑现' : `价格响应${current ? '' : '（原研究记录）'}：${responseLabels[c.price_response]}`}；价格响应独立于研究方向。</p>
        <p className="fa-body-text">反证：{c.counterevidence.length ? c.counterevidence.join('；') : '未提供'}</p>
        <p className="fa-body-text">下一验证：{c.next_verification ?? '未提供'}</p>
        <p className="fa-body-text">记录时质量检查：{qualityLabels[c.quality_status]}；记录时资格：{eligibilityLabels[c.stored_eligibility]}；记录时生命周期：{validityLabels[c.validity_status]}；{current ? '本次投影按保存的结论标注' : '本次投影影响标注暂不可用'}。</p>
        {!current ? <p className="fa-body-text">当前展示限制：{c.block_reason_codes.length ? reasonText(c.block_reason_codes) : `集合${p.collection_status ? validityLabels[p.collection_status] : '未知'} / 方向不可用`}</p> : null}
        {c.warning_reason_codes.length ? <p className="fa-body-text">可选证据限制：{reasonText(c.warning_reason_codes)}</p> : null}
      </article>;
    })}
  </section>;
}
