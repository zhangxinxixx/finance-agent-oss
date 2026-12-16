import { useState } from 'react';
import { record, unknownFactors } from '@/adapters/researchWorkbench';
import { GoldImpactBadge } from '@/components/shared/GoldImpactBadge';
import { FAStatusPill } from '@/components/shared/FAStatusPill';
import { goldSourceLabel, researchDate, researchHorizon, researchQuality, researchResponse, researchTime } from '@/components/gold-workspace/goldPresentation';
import { readerValue } from '@/lib/readerLabels';
import type { ResearchWorkbench, WorkbenchFactor, FactorGroup } from '@/types/research-workbench';
import { SavedResearchChart } from './SavedResearchChart';
import { first, passage, RecordDetails, SavedContext, savedText, SectionHead } from './savedPresentation';
import '@/styles/v322-research.css';

export interface V322ResearchExplanationProps { data: ResearchWorkbench | null; stale?: boolean; section?: 'response' | 'mechanism' }
export interface V322ResearchFactorsProps extends V322ResearchExplanationProps {
  selectedFactor?: string | null;
  /** Alias for the existing WorkbenchFactors call site. */
  selected?: string | null;
  group?: string;
  onGroupSelect?: (group: string) => void;
}
export interface V322ResearchReassessmentProps { data: ResearchWorkbench | null }
const groups: Array<{ id: FactorGroup; label: string; note: string }> = [
  { id: 'rates', label: '利率曲线与美元', note: '机会成本、曲线与计价环境；同一冲击不重复计票。' },
  { id: 'macro', label: '通胀、增长与政策', note: '统计趋势、发布偏差和市场定价分别阅读。' },
  { id: 'liquidity', label: '流动性与信用', note: '融资价格、资金数量与执行成本分别验证。' },
  { id: 'funds', label: '黄金资金与需求', note: '保留统计期与披露时点；慢频背景不归因日内波动。' },
  { id: 'structure', label: '期货期权结构', note: '结构证据与价格确认分开；缺项不视作中性。' },
  { id: 'price', label: '价格响应验证', note: '按原比较窗口核对黄金是否接受本次变化。' },
];
function Impact({ factor, stale = false }: { factor: WorkbenchFactor; stale?: boolean }) {
  return <GoldImpactBadge presentation={stale ? { label: '上次记录 · 待重验', tone: 'dim' } : {
    label: ({ bullish: '利多', bearish: '利空', mixed: '分歧 / 待验证', unknown: '未知' })[factor.impact_label],
    tone: ({ bullish: 'up', bearish: 'down', mixed: 'warn', unknown: 'dim' } as const)[factor.impact_label],
  }} />;
}
const modelUse = (factor: WorkbenchFactor) => factor.consumption_status === 'proven' ? '最终模型采用：已记录' : factor.consumption_status === 'mirror' ? '独立观测 · 模型采用待核' : '最终模型采用：待核验';
const factsOf = (factor: WorkbenchFactor) => factor.facts.filter(f => f.kind !== 'input_reference');
const observedDate = (value: string | null) => value == null ? '未提供' : researchDate(value) ?? '日期待核验';
const observationValue = (value: string | number | null) => value == null ? '—' : typeof value === 'number' ? value : /^\d{4}-\d{2}-\d{2}(?:T|$)/.test(value) ? researchTime(value) : savedText(value, '见来源记录');
function FactorObservations({ factor }: { factor: WorkbenchFactor }) {
  const facts = factsOf(factor), references = factor.facts.filter(f => f.kind === 'input_reference');
  return <>
    {facts.length ? facts.slice(0, 2).map((fact, i) => <div key={i} className="v322-observation">
      <span className="v322-observation-label">{savedText(fact.label, '观测事实')}</span>
      <strong className="v322-number">{observationValue(fact.value)} <small>{fact.unit ?? '单位待补'}</small></strong>
      <span className="v322-meta">观测日 {observedDate(fact.observed_date)} · {fact.observed_at ? researchTime(fact.observed_at) : '时点未提供'}</span>
      <span className="v322-meta">{goldSourceLabel(fact.source_id)} · 质量 {researchQuality(fact.quality_status)}</span>
      {fact.missing_reason ? <span className="v322-gap-text">缺口：{readerValue(fact.missing_reason, '资料待核验，见原始记录')}</span> : null}
    </div>) : <p className="v322-gap-text">观测事实暂缺；不补零。</p>}
    {facts.length > 2 ? <p className="v322-meta">另 {facts.length - 2} 项已存观测，见来源与诊断。</p> : null}
    {references.length ? <p className="v322-meta">输入引用 {references.length} 项 · 不作为观测数值；质量 {Array.from(new Set(references.map(f => researchQuality(f.quality_status)))).join('、')}{references.some(f => f.missing_reason) ? ' · 引用存在缺口' : ''}</p> : null}
    <RecordDetails label={`${factor.label}：来源与诊断`} value={factor}><p>{modelUse(factor)}。保留原始单位、观测时点和质量。缺了的来源会标明。</p></RecordDetails>
  </>;
}
export function V322ResearchFactors({ data, selectedFactor, selected, group: selectedGroup, onGroupSelect, stale = false }: V322ResearchFactorsProps) {
  const active = selectedFactor ?? selected ?? null;
  // Registry order and missing rows are structural, never a frontend ranking.
  const factors = unknownFactors().map(base => data?.factors.find(f => f.id === base.id) ?? base);
  const activeGroup = groups.find(group => group.id === selectedGroup)?.id ?? factors.find(factor => factor.id === active)?.group ?? 'rates';
  const members = factors.filter(f => f.group === activeGroup);
  const dossier = members.find(f => f.id === active) ?? members[0];
  const [direction, setDirection] = useState("all");
  const impactOf = (f: WorkbenchFactor) => stale ? "unknown" : f.impact_label;
  const directions = new Set(members.map(impactOf));
  const choices = [["bullish", "利多"], ["bearish", "利空"], ["mixed", "分歧"], ["unknown", "待核验"]] as const;
  const filter = choices.some(([key]) => key === direction && directions.has(key)) ? direction : "all";
  const matches = (f: WorkbenchFactor) => filter === "all" || impactOf(f) === filter;
  return <div className="v322-research v322-research-sections"><section id="research-factors" aria-label="完整23因素" className="analysis-view">
    <div className="analysis-section-label"><h2>因素证据</h2><span>{data?.mode === "observation" ? "独立市场观测" : "所选研究记录"} · 23 项登记因素</span></div>
    <div className="analysis-factor-layout">
      <nav className="analysis-factor-index analysis-panel" aria-label="因素分组定位">{groups.map(g => <div key={g.id}>
        <a href={`#research-group-${g.id}`} aria-current={activeGroup === g.id ? "page" : undefined}
          onClick={event => { if (onGroupSelect && event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) { event.preventDefault(); onGroupSelect(g.id); } }}>
          {g.label}<small>{factors.filter(f => f.group === g.id).length}</small></a>
        {activeGroup === g.id && <ul>{members.map(f => <li key={f.id}><a href={`#factor-${f.id}`} aria-current={f.id === dossier.id ? "location" : undefined}>{f.label}</a></li>)}</ul>}
      </div>)}</nav>
      <article id={`factor-${dossier.id}`} className="analysis-panel analysis-factor-dossier is-selected" tabIndex={-1}>
        <header><h3>{dossier.label}</h3><Impact factor={dossier} stale={stale} /></header>
        <div className="analysis-grid"><div><h4>观测值与时点</h4><FactorObservations factor={dossier} /></div>
          <dl className="analysis-rows"><div><dt>传导解释</dt><dd>{savedText(dossier.mechanism, "本版未保存独立解释。")}</dd></div>
            <div><dt>价格响应</dt><dd>{researchResponse(dossier.price_response)}</dd></div>
            <div><dt>反证与下一验证</dt><dd>{dossier.counterevidence.join("；") || dossier.next_verification || "尚待核验"}</dd></div>
          </dl></div>
      </article>
    </div>
    {active && !factors.some(f => f.id === active) ? <p className="v322-gap-text" role="alert">所选因素不在固定 23 项目录中。</p> : null}
    {groups.filter(group => group.id === activeGroup).map(group => <section id={`research-group-${group.id}`} className="v322-factor-group analysis-panel" key={group.id} aria-label={group.label}>
      <header className="v322-group-head"><div><h3>{group.label}</h3><FAStatusPill tone="dim" dot={false}>分组影响未提供</FAStatusPill></div><p>{group.note}</p></header>
      <label className="analysis-date">影响筛选 <select value={filter} onChange={event => setDirection(event.target.value)}>
        <option value="all">全部方向</option>{choices.filter(([key]) => directions.has(key)).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
      </select></label>
      <div className="v322-table-scroll" tabIndex={0} role="region" aria-label={`${group.label}因素表，可横向滚动`}><table className="v322-factor-table" aria-label={group.label}>
        <colgroup><col style={{ width: '17%' }} /><col style={{ width: '25%' }} /><col style={{ width: '22%' }} /><col style={{ width: '9%' }} /><col style={{ width: '27%' }} /></colgroup>
        <thead><tr><th scope="col">因素与证据状态</th><th scope="col">观察值与比较窗口</th><th scope="col">研究含义</th><th scope="col">对黄金的影响</th><th scope="col">限制 / 下一验证</th></tr></thead>
        <tbody>{members.filter(matches).map(factor => <tr key={factor.id} id={factor.id === dossier.id ? undefined : `factor-${factor.id}`} data-factor-id={factor.id} tabIndex={-1} className={active === factor.id ? 'is-selected' : undefined} aria-current={active === factor.id ? 'location' : undefined}>
          <th scope="row"><a href={`#factor-${factor.id}`}>{factor.label}</a><span className="v322-factor-state">{factor.status === 'available' ? '事实可读' : factor.status === 'partial' ? '事实部分可读' : '事实待补'}</span></th>
          <td><FactorObservations factor={factor} /></td>
          <td><p>{savedText(factor.mechanism, '机制解释暂缺或尚待核验')}</p><p className="v322-meta">价格接受：{researchResponse(factor.price_response)}</p></td>
          <td><Impact factor={factor} stale={stale} /><span className="v322-meta">{researchHorizon(factor.impact_horizon)}</span></td>
          <td><p><span className="v322-cell-label">反证</span>{factor.counterevidence.length ? factor.counterevidence.map(c => savedText(c)).join('；') : '反证资料暂缺'}</p><p><span className="v322-cell-label">下一验证</span>{savedText(factor.next_verification, '下一检查资料暂缺')}</p></td>
        </tr>)}{!members.some(matches) && <tr><td colSpan={5}>本组没有符合该方向的记录。</td></tr>}</tbody>
      </table></div>
    </section>)}
    <RecordDetails label="说明 · 来源与读取状态"><SavedContext data={data} stale={stale} /></RecordDetails>
  </section>
    <p className="v322-inline-risk" aria-label="周度风险底座">周度风险尚未确认：所选版本未提供独立读数、阈值与持续期；周度背景不代表独立周报。</p>
  </div>;
}

const stepNames = ['事实', '机制', '价格响应', '下一验证'];
const stepKeys = [['evidence', 'fact', 'cause'], ['mechanism', 'transmission', 'explanation'], ['price_response', 'effect', 'judgment'], ['next_verification', 'condition']];
const savedState = (value: unknown) => ({ pending: '待验证', conditional: '条件待确认', conflict: '存在冲突', confirmed: '已确认', observed: '已观察', historical: '历史观察', missing: '缺失', retained: '保留观察', unknown: '待核验' }[String(value)] ?? savedText(value, '状态待核验'));
function CausalChains({ rows, stale }: { rows: unknown[]; stale: boolean }) {
  const [focus, setFocus] = useState<number | null>(0);
  const displayed = rows;
  if (!displayed.length) return <p className="v322-gap-text">同版传导链尚未提供，不能把美元、利率与黄金的独立涨跌当成已确认机制。</p>;
  return <div className="v322-causal-matrix">{displayed.map((value, index) => {
    const row = record(value), nodes = Array.isArray(row.nodes) ? row.nodes.map(record) : [];
    return <article key={index} className={`v322-causal-row${value != null && focus === index ? ' is-focused' : ''}`}>
      <header className="v322-chain-title"><h3>{first(row, ['label', 'title', 'name'], `传导链 ${index + 1} · 资料暂缺`)}</h3><FAStatusPill tone="neutral" dot={false}>{stale ? '上次记录 · 待重验' : value == null ? '资料暂缺' : `已存状态 · ${savedState(row.state ?? row.status)}`}</FAStatusPill><p>{first(row, ['reason', 'competing_explanation'], '传导状态与竞争解释须分别核验。')}</p>{value != null ? <button type="button" aria-pressed={focus === index} onClick={() => setFocus(focus === index ? null : index)}>{focus === index ? '取消聚焦' : '聚焦此链'}</button> : null}</header>
      <div className="v322-chain-flow">{stepNames.map((label, i) => {
        const node = nodes[i];
        return <div className="v322-flow-node" key={label}><span>{i + 1} · {node ? savedText(node.label, label) : label}</span><strong>{node ? first(node, ['value', 'judgment', 'evidence'], `${label}资料暂缺`) : typeof value === 'string' && i === 0 ? savedText(value) : first(row, stepKeys[i], `${label}资料暂缺`)}</strong>{node?.fact ? <span className="v322-node-state">{savedState(node.fact)}</span> : null}{node?.note ? <p>{savedText(node.note)}</p> : null}{i < 3 ? <b className="v322-flow-arrow" aria-hidden="true">→</b> : null}</div>;
      })}</div>

    </article>;
  })}<RecordDetails value={rows} label="原样本口径 · 因果链的状态、依据与来源记录" /></div>;
}
function Hypotheses({ data, stale }: V322ResearchExplanationProps) {
  const saved = data?.sections.competing_explanations ?? [];
  const chains = (data?.sections.causal_chain ?? []).filter(value => {
    const row = record(value); return !!passage(row.competing_explanation);
  });
  const factors = data?.factors.filter(f => f.mechanism != null) ?? [];
  return <div className="v322-table-scroll" tabIndex={0} role="region" aria-label="竞争解释表，可横向滚动"><table className="v322-hypothesis-table" aria-label="竞争解释">
    <thead><tr><th scope="col">解释候选</th><th scope="col">支持事实</th><th scope="col">反证 / 缺口</th><th scope="col">下一验证</th><th scope="col">当前身份</th></tr></thead>
    <tbody>{saved.map((row, i) => <tr key={`s${i}`}><th scope="row">{savedText(row.label)}</th><td>{savedText(row.evidence)}</td><td>{savedText(row.counterevidence)}</td><td>{savedText(row.next_verification)}</td><td>{stale ? '上次记录 · 待重验' : savedText(row.status, '已存解释 · 待核验')}</td></tr>)}
      {!saved.length ? chains.map((value, i) => { const row = record(value); return <tr key={`c${i}`}><th scope="row">{first(row, ['competing_explanation'])}</th><td>{first(row, ['evidence', 'cause', 'fact'])}</td><td>{first(row, ['counterevidence', 'missing_reason'])}</td><td>{first(row, ['next_verification', 'condition'])}</td><td>{stale ? '上次记录 · 待重验' : '已存候选解释'}</td></tr>; }) : null}
      {!saved.length ? factors.map(f => <tr key={f.id}><th scope="row"><a href={`#factor-${f.id}`}>{f.label}</a><p>{savedText(f.mechanism)}</p></th><td>{factsOf(f).length ? factsOf(f).map((fact, i) => <p key={i}>{savedText(fact.label, '观测事实')}：{fact.value == null ? '—' : typeof fact.value === 'number' ? fact.value : savedText(fact.value)} {fact.unit ?? '单位待补'}<span className="v322-meta">{observedDate(fact.observed_date)} · {goldSourceLabel(fact.source_id)}</span></p>) : '支持事实暂缺'}</td><td>{f.counterevidence.map(c => savedText(c)).join('；') || '反证资料暂缺'}</td><td>{savedText(f.next_verification)}</td><td><Impact factor={f} stale={stale} /><span className="v322-meta">{modelUse(f)}</span></td></tr>) : null}
      {!saved.length && !chains.length && !factors.length ? <tr><td colSpan={5} className="v322-gap-text">竞争解释、支持事实与反证资料暂缺；不从观测涨跌生成候选解释。</td></tr> : null}
    </tbody>
  </table></div>;
}
function EvidenceNotes({ data, stale }: V322ResearchExplanationProps) {
  const normalized = data?.evidence_projection, projection = normalized?.projection;
  const readable = data?.factors.filter(f => f.impact_label !== 'unknown') ?? [];
  return <section className="v322-panel v322-evidence-notes"><SectionHead title="已存证据与解释" note="所选版本的判断、质量与采用状态分别保留；来源未自动核验。" />
    {!stale && readable.length ? <div className="v322-stored-judgments">{readable.map(f => {
      const conclusion = projection?.conclusions.find(c => c.conclusion_id === f.conclusion_id);
      return <article key={f.id}><header><h3>{f.label}</h3><Impact factor={f} /></header><p>{savedText(conclusion?.judgment, '判断摘要暂缺')}</p><p className="v322-meta">{researchHorizon(f.impact_horizon)} · 质量 {researchQuality(conclusion?.quality_status ?? 'unknown')} · {modelUse(f)}</p>{conclusion?.warning_reason_codes.length ? <p className="v322-gap-text">辅助证据存在限制，请核对原始记录。</p> : null}</article>;
    })}</div> : <p className="v322-gap-text">{stale ? '本次读取尚未成功；上次解释保留待核验，暂不展示为当前方向。' : '已存解释资料暂缺或尚待核验；不从独立观测推断黄金方向。'}</p>}
    {projection?.conclusions.some(c => !c.display_eligible || c.warning_reason_codes.length) ? <p className="v322-gap-text">部分解释的质量、时效或依赖存在缺口，不能作为当前方向。</p> : null}
    <RecordDetails value={normalized} label="已存投影、依赖与质量详情"><p>以下记录仅供溯源；未关联或不可展示的结论不代表当前判断。</p></RecordDetails>
  </section>;
}
export function V322ResearchExplanation({ data, stale = false, section = 'response' }: V322ResearchExplanationProps) {
  const sections = data?.sections;
  return <div className="v322-research v322-research-sections">
    {section === 'response' ? <><section className="v322-panel" id="research-response"><SectionHead title="美元、利率与黄金响应" note="同版研究窗口 · 各资产单位与时点分别保留" aside={<FAStatusPill tone="neutral" dot={false}>{stale ? '上次记录 · 待重验' : '待验证'}</FAStatusPill>} />
      <SavedResearchChart value={sections?.cross_asset_response} />
      <div className="v322-analysis-conclusion"><strong>本窗口能说明什么</strong><p>{first(record(sections?.cross_asset_response), ['explanation', 'judgment'], '同窗解释尚未提供；保留独立观测，不输出跨资产一致性或金融结论。')}{stale ? ' 当前条件待重验。' : ''}</p></div>
    </section>
    <section className="v322-daily-section" id="research-daily-comparison" aria-label="日频对照"><SavedResearchChart value={sections?.daily_comparison} daily /></section>
    </> : <>
    <section className="v322-panel" id="research-causal-chain"><SectionHead title="从宏观变化到黄金响应" note="利率预期 → 实际利率与美元 → 黄金；以同版已存解释验证传导。" /><CausalChains rows={sections?.causal_chain ?? []} stale={stale} /></section>
    <section className="v322-panel" id="research-hypotheses"><SectionHead title="竞争解释：哪些有证据，哪些仍是假设" note="观察到数值，与确认传导分开；不按支持项数量决定方向。" /><Hypotheses data={data} stale={stale} /></section>
    <p className="v322-inline-risk">最强反证：{savedText(sections?.summary?.counterevidence ?? sections?.counterevidence[0], '反证资料暂缺；不将缺少反证视作支持。')}</p>
    <RecordDetails label="说明 · 反证、质量与模型采用口径">
      <section id="research-counterevidence"><SectionHead title="反证与下一检查" />
        {sections?.counterevidence.length ? <ul className="v322-counter-list">{sections.counterevidence.map((line, i) => <li key={i}>{savedText(line)}</li>)}</ul> : <p className="v322-gap-text">综合反证资料暂缺；不将缺少反证视作支持。</p>}
      </section><EvidenceNotes data={data} stale={stale} />
    </RecordDetails>
    </>}
  </div>;
}

export function V322ResearchReassessment({ data }: V322ResearchReassessmentProps) {
  const paths = data?.sections.reassessment_paths ?? [];
  return <div id="research-reassessment" className="v322-research v322-research-sections">
    <section className="v322-panel" id="research-paths"><SectionHead title="同期限路径：保持、增强与撤销" note="研究条件，不是执行指令；保留原有截止和阈值。" aside={<FAStatusPill tone="neutral" dot={false}>条件尚未确认</FAStatusPill>} />
      <div className="v322-table-scroll" tabIndex={0} role="region" aria-label="同期限路径表，可横向滚动"><table className="v322-path-table" aria-label="前版与改判路径"><thead><tr><th scope="col">路径</th><th scope="col">必要条件与下一验证</th><th scope="col">判断变化与影响</th><th scope="col">依据与限制</th><th scope="col">本版状态</th></tr></thead>
        <tbody>{paths.length ? paths.map((value, i) => {
          const row = record(value), condition = first(row, ['condition', 'evidence', 'next_verification']);
          const next = passage(row.next_verification), current = passage(row.current ?? row.judgment), effect = first(row, ['effect', 'judgment', 'current']);
          const boundary = first(row, ['boundary', 'counterevidence', 'reason']), reason = passage(row.reason ?? row.explanation);
          return <tr key={i}><th scope="row">{first(row, ['label', 'title', 'name'], '已存改判路径')}</th>
            <td><p>{condition}</p>{next && next !== condition ? <p><span className="v322-cell-label">下一验证</span>{savedText(next)}</p> : null}</td>
            <td>{row.previous ? <p><span className="v322-cell-label">前版</span>{savedText(row.previous)}</p> : null}{current && current !== effect ? <p><span className="v322-cell-label">本版</span>{savedText(current)}</p> : null}<p>{effect}</p></td>
            <td><p>{boundary}</p>{reason && reason !== boundary ? <p><span className="v322-cell-label">变化依据</span>{savedText(reason)}</p> : null}</td><td>{savedState(row.status)}</td></tr>;
        }) : <tr><td colSpan={5} className="v322-gap-text">前版、变化依据或改判路径资料暂缺；不生成概率、阈值或反向结论。</td></tr>}</tbody>
      </table></div>
      <div className="v322-hand-off"><span>原阈值不因看法改变而移动；未确认上涨不等于已确认下跌。不填未经校准的概率。</span><a href="/strategy">查看独立计划核验 →</a></div>
    </section>
    <p id="research-changes" className="v322-gap-text">所选版本未提供接力检查点与节点时间，不能核验研究接力；前后版本与变化依据以表内已存记录为准。</p>
    <RecordDetails label="阅读本版变化与下一验证原文">
      <section><SectionHead title="本版变化" /><p>{savedText(data?.sections.summary?.change)}</p></section>
      <section><SectionHead title="下一验证" /><p>{savedText(data?.sections.summary?.next_verification)}</p></section>
    </RecordDetails>
    <RecordDetails value={paths} label="说明 · 路径与来源"><SavedContext data={data} /><p>周度只作背景，不是独立周报；这里没有单独的接力时间。</p></RecordDetails>
  </div>;
}
