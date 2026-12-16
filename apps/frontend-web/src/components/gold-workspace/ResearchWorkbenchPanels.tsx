import { Link, useNavigate } from 'react-router-dom';
import type { MouseEvent } from 'react';
import { ResearchDetails } from '@/components/shared/ResearchDetails';
import { GoldImpactBadge } from '@/components/shared/GoldImpactBadge';
import { FAStatusPill } from '@/components/shared/FAStatusPill';
import { AnalysisChartEmpty, AnalysisChartFrame, ChartPoint, scaleLinear, visualDomain } from '@/components/charts/AnalysisChart';
import type { useResearchWorkbench } from '@/hooks/useResearchWorkbench';
import type { GoldWorkspace } from '@/types/gold-workspace';
import type { ResearchWorkbench, WorkbenchFactor, WorkbenchSelection } from '@/types/research-workbench';
import { goldSourceLabel, researchDate, researchTime, researchQuality, researchHorizon, researchResponse } from './goldPresentation';
import { record, unknownFactors } from '@/adapters/researchWorkbench';
import { readerValue } from '@/lib/readerLabels';
import { captureGoldReadingContext } from './goldReadingNavigation';
import '@/styles/research-workbench.css';

type ReadState = ReturnType<typeof useResearchWorkbench>;
const groupLabels = { rates: '利率曲线与美元', macro: '通胀增长与政策', liquidity: '流动性与信用', funds: '黄金资金与需求', structure: '期货期权结构', price: '价格响应验证' };
const statusLabels = { available: '已存资料可读', partial: '部分资料', unavailable: '资料不可用', mismatched: '版本对不上' };
export function workbenchReadingHref(search: string, selection: WorkbenchSelection, factor?: string, hash = 'research-factors'): string {
  // Preserve unowned query pairs byte-for-byte, including repeated filters.
  let pairs = search.replace(/^\?/, '').split('&').filter(Boolean);
  const set = (key: string, value?: string | null) => {
    pairs = pairs.filter(pair => { try { return decodeURIComponent(pair.split('=')[0]) !== key; } catch { return true; } });
    if (value != null) pairs.push(`${encodeURIComponent(key)}=${encodeURIComponent(value)}`);
  };
  set('mode', selection.mode);
  if (selection.mode === 'frozen_research') {
    set('result_id', selection.resultId); set('view_id', selection.viewId); set('result_hash', selection.resultHash);
    set('snapshot_id', selection.snapshotId); set('run_id', selection.runId); set('research_version', selection.researchVersion);
  } else { set('result_id'); set('view_id'); set('result_hash'); set('snapshot_id'); set('run_id'); set('research_version'); }
  set('factor', factor);
  return `/dashboard/analysis?${pairs.join('&')}#${factor ? `factor-${factor}` : hash}`;
}
function ReadingLink({ children, href, workspace, selection }: { children: React.ReactNode; href: string; workspace: GoldWorkspace | null; selection: WorkbenchSelection }) {
  const navigate = typeof useNavigate === 'function' ? useNavigate() : null;
  function open(event: MouseEvent<HTMLAnchorElement>) {
    if (!navigate || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const context = workspace ? captureGoldReadingContext(workspace, event.currentTarget) : null;
    const pinned = selection.mode === 'frozen_research' && Boolean(selection.snapshotId && selection.runId);
    const search = typeof window === 'undefined' ? '' : window.location?.search ?? '';
    const state = { workbenchReturn: { context: pinned ? context : null, observationContext: pinned ? null : context, search, focusLabel: event.currentTarget.textContent } };
    navigate(`/dashboard${search}`, { replace: true, state: context ? pinned ? { goldWorkspaceResult: context } : { workbenchObservationReturn: context } : null });
    navigate(href, { state });
  }
  return <Link to={href} onClick={open}>{children}</Link>;
}
export function WorkbenchReadStatus({ read }: { read: ReadState }) {
  return <div className="research-workbench-status" role="status" aria-live="polite">
    <FAStatusPill tone={read.error || read.data?.status !== 'available' ? 'warn' : 'info'} dot={false}>
      {read.closed ? '版本对不上 · 已关闭' : read.loading ? '正在读取综合分析' : read.error ? '综合分析读取失败' : read.data ? statusLabels[read.data.status] : '综合分析尚未提供'}
    </FAStatusPill>
    {read.error ? <span className="fa-body-text">{read.closed ? '所选研究与返回记录不一致，请重新选择研究。' : read.data ? '保留上次成功记录，当前状态待核验。' : '综合分析资料暂缺；仍可查看因素目录和待补资料。'}</span> : null}
    {!read.loading ? <button type="button" className="gold-secondary-button" onClick={read.refetch}>重新读取综合分析</button> : null}
    {read.data?.reason_codes.length ? <span className="fa-body-text">部分资料存在缺口或待核验，请查看来源详情。</span> : null}
    {read.data?.reason_codes.length ? <ResearchDetails label="来源详情与诊断"><ul>{read.data.reason_codes.map((reason, i) => <li key={i}>{reason}</li>)}</ul></ResearchDetails> : null}
  </div>;
}
export function WorkbenchFocus({ read, workspace, selection, search = '', embedded = false, compact = false }: { read: ReadState; workspace: GoldWorkspace | null; selection: WorkbenchSelection; search?: string; embedded?: boolean; compact?: boolean }) {
  if (compact) return <div className="home-focus-link">
    <ReadingLink href={workbenchReadingHref(search, selection)} workspace={workspace} selection={selection}>依据与风险 →</ReadingLink>
    {read.closed || read.error ? <span role="status">{read.closed ? '版本对不上 · 已关闭' : '资料读取失败 · 待核验'}<button type="button" className="gold-text-button" onClick={read.refetch}>重试</button></span> : read.loading ? <span role="status">资料核验中</span> : null}
  </div>;
  const data = read.closed ? null : read.data;
  const focus = (data?.focus_factor_ids ?? []).flatMap(id => data?.factors.find(f => f.id === id) ?? []);
  const summaries = (data?.sections.focus_summaries ?? []).flatMap(summary => {
    const factor = data?.factors.find(item => item.id === summary.factor_id);
    return factor ? [{ factor, summary }] : [];
  });
  const rows = summaries.length ? summaries : focus.map(factor => ({ factor, summary: null }));
  const stale = Boolean(read.error || read.loading);
  if (embedded) return <section className="research-workbench-focus home-daily-focus" aria-label="重点因素与下一验证">
    <header className="home-daily-heading"><h3>{read.data?.legacy_source ? "存档事实与待核项" : "每日重点影响因素"} <span>按已存关系归并 · {rows.length} 项</span></h3>
      <ReadingLink workspace={workspace} selection={selection} href={workbenchReadingHref(search, selection)}>完整范围与证据 →</ReadingLink></header>
    <div className="home-daily-table"><table className="research-focus-table" aria-label={read.data?.legacy_source ? "存档事实与待核项" : "每日重点影响因素"}><thead><tr><th scope="col">重点与证据身份</th><th scope="col">关键事实 · 比较窗口</th><th scope="col">影响验证 · 下一步</th></tr></thead>
      <tbody>{rows.length ? rows.slice(0, 3).map(({ factor, summary }) => <tr key={summary?.id ?? factor.id} data-focus-factor={factor.id}>
        <th scope="row"><ReadingLink workspace={workspace} selection={selection} href={workbenchReadingHref(search, selection, factor.id)}>{summary?.label ?? factor.label} →</ReadingLink>
          <p>{summary?.identity ?? `${groupLabels[factor.group]} · ${factor.consumption_status === 'proven' ? '已记录采用' : '采用待核'}`}</p></th>
        <td>{summary ? <><strong>{summary.fact_summary ?? '事实摘要暂缺'}</strong><p>{summary.window ?? '比较窗口待核'}</p></> : <HomeFocusFacts factor={factor} preferAvailable={Boolean(data?.legacy_source)} />}</td>
        <td><GoldImpactBadge presentation={stale ? { label: '上次记录 · 待重验', tone: 'dim' } : { label: ({ bullish: '利多', bearish: '利空', mixed: '分歧 / 待验证', unknown: '未知' })[factor.impact_label], tone: ({ bullish: 'up', bearish: 'down', mixed: 'warn', unknown: 'dim' } as const)[factor.impact_label] }} />
          <span>{summary?.price_response ?? researchResponse(factor.price_response)}</span>
          {summary?.next_verification ? <p>{summary.next_verification}</p> : null}</td>
      </tr>) : <tr><td colSpan={3} role="status">{read.closed ? '版本对不上，所选研究已关闭' : read.loading ? '正在读取所选资料中的重点因素。' : read.error ? '重点因素读取失败，可在说明中重试。' : '重点因素暂缺，完整范围与证据中保留逐项缺口。'}</td></tr>}</tbody></table></div>
    <div className="research-focus-gap" role="note"><strong>必要缺口</strong><span>{data?.sections.summary?.gap ?? (read.closed ? '身份未匹配，不能引用本版结论。' : stale ? '本次资料尚未核验，上次记录仅作参考。' : '已存解释不等于正式 Gold 或执行许可；缺失来源仍待核验。')}</span><details className="home-focus-method"><summary>说明 · 资料状态与来源</summary><div className="home-focus-method-content"><WorkbenchReadStatus read={read} />
      <p>资料整理：{researchTime(data?.generated_at)}；研究时点：{researchTime(data?.identity?.as_of)}。最终模型采用按逐项记录核对，来源、质量与当前执行资格分别核验。</p>
      {workspace ? <><p>研究交易日 {researchDate(workspace.research.trade_date) ?? '未提供'} · {workspace.research.reason}</p>{workspace.warnings.map((warning, i) => <p key={i}>{warning}</p>)}</> : null}
      {data?.legacy_source && data.sections.summary ? <section><h3>完整存档判断与限制</h3>{Object.entries(data.sections.summary).map(([key, value]) => <p key={key}>{value}</p>)}</section> : null}
      {rows.map(({ factor }) => <section key={factor.id}><h3>{factor.label}</h3><FactorFacts factor={factor} compact /></section>)}
    </div></details></div>
    <div className="research-focus-validation">
      <div><h3>最强反证</h3><p>{data?.sections.summary?.counterevidence ?? data?.sections.counterevidence[0] ?? rows.flatMap(r => r.factor.counterevidence)[0] ?? '同版反证资料暂缺。'}</p></div>
      <div><h3>下一验证 / 改判条件</h3><p>{data?.sections.summary?.next_verification ?? rows.map(r => r.summary?.next_verification ?? r.factor.next_verification).find(Boolean) ?? '同版改判条件暂缺，进入完整范围核验。'}</p></div>
    </div>

  </section>;
  return <section className={`${embedded ? '' : 'fa-card '}research-workbench-focus`} aria-label="重点因素与下一验证">
    <header className="gold-section-header"><div><h2 className="fa-section-title">每日重点影响因素 <small className="fa-label">{selection.mode === 'observation' ? '独立观测 · 研究资料待补' : `按已存关系归并 · ${rows.length} 项`}</small></h2></div>
      <ReadingLink workspace={workspace} selection={selection} href={workbenchReadingHref(search, selection)}>查看完整 23 因素 →</ReadingLink></header>
    {read.error || read.loading ? <WorkbenchReadStatus read={read} /> : null}
    {rows.length ? <table className="research-focus-table"><thead><tr><th scope="col">重点与证据身份</th><th scope="col">关键事实 · 比较窗口</th><th scope="col">黄金影响验证 · 下一步</th></tr></thead><tbody>{rows.map(({ factor, summary }) => <tr key={summary?.id ?? factor.id} data-focus-factor={factor.id}>
      <th scope="row"><ReadingLink workspace={workspace} selection={selection} href={workbenchReadingHref(search, selection, factor.id)}>{summary?.label ?? factor.label} →</ReadingLink>
        <p className="fa-label">{summary?.identity ?? `${groupLabels[factor.group]} · ${factor.status === 'available' ? '事实可读' : factor.status === 'partial' ? '事实部分可读' : '事实待补'}`}</p></th>
      <td>{summary ? <><p className="fa-body-text">{summary.fact_summary ?? '事实摘要暂缺'}</p><p className="fa-label">{summary.window ?? '比较窗口待核'}</p></> : <FactorFacts factor={factor} compact />}</td>
      <td><GoldImpactBadge presentation={stale ? { label: '上次记录 · 待重验', tone: 'dim' } : { label: ({ bullish: '利多', bearish: '利空', mixed: '分歧 / 待验证', unknown: '未知' })[factor.impact_label], tone: ({ bullish: 'up', bearish: 'down', mixed: 'warn', unknown: 'dim' } as const)[factor.impact_label] }} />
        {summary ? <><p className="fa-body-text">{summary.price_response ?? '价格接受度待验证'}</p>{summary.next_verification ? <p className="fa-label">{summary.next_verification}</p> : null}</> : <>
        <p className="fa-body-text">期限：{researchHorizon(factor.impact_horizon)} · 价格响应：{researchResponse(factor.price_response)}</p>
        <p className="fa-body-text">机制：{factor.mechanism ?? '解释资料暂缺或尚待核验'}</p>
        <p className="fa-body-text">反证：{factor.counterevidence.join('；') || '反证资料暂缺'}</p>
        <p className="fa-body-text">下一验证：{factor.next_verification ?? '资料暂缺'}</p></>}</td>
    </tr>)}</tbody></table> : <p className="fa-body-text">{read.loading ? '正在读取所选资料中的重点因素。' : '重点因素与下一验证资料暂缺，请查看完整因素中的事实和缺口。'}</p>}
    {data?.sections.summary?.gap ? <p className="research-focus-gap"><strong>必要缺口</strong> {data.sections.summary.gap}</p> : null}
    {selection.mode === 'frozen_research' && data && (data.sections.counterevidence.length || data.sections.reassessment_paths.length || data.sections.summary?.counterevidence || data.sections.summary?.next_verification) ? <div className="research-focus-validation">
      <div><h3 className="fa-card-title">最强反证</h3>{data.sections.summary?.counterevidence ? <p className="fa-body-text">{data.sections.summary.counterevidence}</p> : data.sections.counterevidence.length ? data.sections.counterevidence.map((line, i) => <p key={i} className="fa-body-text">{line}</p>) : <p className="fa-muted-text">同版反证段落暂缺，逐项反证见上表。</p>}</div>
      <div><h3 className="fa-card-title">下一验证 / 改判条件</h3>{data.sections.summary?.next_verification ? <p className="fa-body-text">{data.sections.summary.next_verification}</p> : <SavedPassages rows={data.sections.reassessment_paths} empty="同版改判段落暂缺，逐项下一验证见上表。" />}</div>
    </div> : null}
    <ResearchDetails label="资料状态与来源"><WorkbenchReadStatus read={read} /><p>最终模型采用：{data?.factors.some(f => f.consumption_status === 'proven') ? '按逐项记录核对' : '待核验'}</p>
      <p className="fa-faint-text">资料整理时点：{researchTime(data?.generated_at)}；研究时点：{data?.identity ? researchTime(data.identity.as_of) : selection.mode === 'frozen_research' ? '所选研究时点暂缺' : '独立观测，未绑定研究'}。已存解释不等于正式 Gold 或执行许可。</p>
      {rows.map(({factor}) => <section key={factor.id}><h3>{factor.label}</h3><FactorFacts factor={factor} compact /></section>)}</ResearchDetails>
  </section>;
}

function HomeFocusFacts({ factor, preferAvailable = false }: { factor: WorkbenchFactor; preferAvailable?: boolean }) {
  const all = factor.facts.filter(f => f.kind !== 'input_reference');
  const available = all.filter(f => f.value !== null);
  const observations = preferAvailable && available.length ? available : all;
  return <><strong>{observations.slice(0, 2).map(f => `${f.label} ${factValue(f.value)} ${f.unit ?? '单位待核'}`).join('；') || '观测事实暂缺'}</strong>
    <p>{observations.slice(0, 2).map(f => `${f.observed_date ? researchDate(f.observed_date) ?? '日期待核验' : researchTime(f.observed_at)} · ${researchQuality(f.quality_status)}`).join('；') || '比较窗口、来源与质量待核'}</p></>;
}

function factValue(value: string | number | null) {
  if (typeof value !== 'string') return value ?? '未提供';
  if (/^\d{4}-\d{2}-\d{2}(?:T|$)/.test(value)) return researchTime(value);
  return readerValue(value, '引用资料，见来源详情');
}
function FactorFacts({ factor, compact = false }: { factor: WorkbenchFactor; compact?: boolean }) {
  const observations = factor.facts.filter(f => f.kind !== 'input_reference');
  const references = factor.facts.filter(f => f.kind === 'input_reference');
  return <>
    {observations.length ? <dl className={`research-factor-facts${compact ? ' research-factor-facts--compact' : ''}`}>{observations.map((fact, index) => <div key={`${fact.key}-${index}`}>
      <dt>{fact.label}</dt><dd><span className="fa-num">{factValue(fact.value)} {fact.unit ?? '单位未提供'}</span>
        {compact ? <small>观测 {fact.observed_date == null ? researchTime(fact.observed_at) : researchDate(fact.observed_date) ?? '日期待核验'} · 来源 {goldSourceLabel(fact.source_id)} · 质量 {researchQuality(fact.quality_status)}</small> : <>
          <small>观测日 {fact.observed_date == null ? '未提供' : researchDate(fact.observed_date) ?? '日期待核验'} · 观测时点 {researchTime(fact.observed_at)}</small>
          <small>来源 {goldSourceLabel(fact.source_id)} · 质量 {researchQuality(fact.quality_status)}</small></>}
        {fact.missing_reason ? <small role="note">缺口：{readerValue(fact.missing_reason, '资料缺口待核验，请查看来源详情')}</small> : null}</dd></div>)}</dl>
      : <p className="fa-muted-text">观测事实暂缺，尚无可读数值、单位、日期和来源。</p>}
    {references.length ? <p className="fa-label">输入来源 {references.length} 项，详见来源详情；不作为持仓等观测数值。</p> : null}
    {references.length ? <p className="fa-label" role="note">输入来源质量：{Array.from(new Set(references.map(f => researchQuality(f.quality_status)))).join('；')}{references.some(f => f.missing_reason) ? ' · 引用资料存在缺口，须核对来源详情。' : ''}</p> : null}
    <ResearchDetails label={`${factor.label}：来源详情`}>
      {factor.facts.map((fact, index) => <div key={index}>
        <p>{fact.kind === 'input_reference' ? '输入引用' : '观测事实'}：{fact.label} · {fact.value ?? '未提供'} {fact.unit ?? '单位未提供'}</p>
        <p>来源 {goldSourceLabel(fact.source_id)} · 质量 {researchQuality(fact.quality_status)}</p>
        <p>观测日 {fact.observed_date == null ? '未提供' : researchDate(fact.observed_date) ?? '日期待核验'} · 观测时点 {researchTime(fact.observed_at)}</p>
        {fact.missing_reason ? <p>缺口：{fact.missing_reason}</p> : null}
      </div>)}
    </ResearchDetails>
  </>;
}
export function WorkbenchFactors({ data, selected, stale = false }: { data: ResearchWorkbench | null; selected: string | null; stale?: boolean }) {
  const factors = data?.factors ?? unknownFactors();
  return <section id="research-factors" className="fa-card research-factor-section" aria-label="完整23因素">
    <header className="gold-section-header"><div><h2 className="fa-section-title">完整因素 · 23 项</h2><p className="fa-muted-text">事实保留各自单位、日期和来源；已存解释与最终模型是否采用分别列示。</p></div></header>
    <p className="fa-muted-text" role="note">已存规则或研究解释不等于最终模型已采用，也不等于正式 Gold 或执行许可。来源待核，质量与缺口须逐项阅读。</p>
    <nav className="research-factor-index" aria-label="23因素定位">{factors.map(f => <a key={f.id} href={`#factor-${f.id}`} aria-current={selected === f.id ? 'location' : undefined}>{f.label}</a>)}</nav>
    {selected && !factors.some(f => f.id === selected) ? <p role="alert" className="fa-body-text">所选因素不在固定 23 项目录中。</p> : null}
    <div className="research-factor-table" role="table" aria-label="因素事实与黄金影响">
      <div className="research-factor-row research-factor-heading" role="row"><span role="columnheader">因素 / 分组</span><span role="columnheader">已存事实与来源</span><span role="columnheader">黄金影响 / 机制 / 验证</span></div>
      {factors.map(factor => <article id={`factor-${factor.id}`} key={factor.id} role="row" tabIndex={-1} data-factor-id={factor.id} className={`research-factor-row${selected === factor.id ? ' is-selected' : ''}`}>
        <div role="cell"><h3 className="fa-card-title"><a href={`#factor-${factor.id}`}>{factor.label}</a></h3><p className="fa-label">{groupLabels[factor.group]} · {factor.status === 'available' ? '事实可读' : factor.status === 'partial' ? '事实部分可读' : '事实待补'}</p><p className="fa-label">{factor.consumption_status === 'proven' ? '最终模型采用：已记录' : factor.consumption_status === 'mirror' ? '独立观测 · 最终模型采用待核' : '最终模型采用：待核验'}</p></div>
        <div role="cell"><FactorFacts factor={factor} /></div>
        <div role="cell"><GoldImpactBadge presentation={stale ? { label: '上次记录 · 待重验', tone: 'dim' } : { label: ({ bullish: '利多', bearish: '利空', mixed: '分歧 / 待验证', unknown: '未知' })[factor.impact_label], tone: ({ bullish: 'up', bearish: 'down', mixed: 'warn', unknown: 'dim' } as const)[factor.impact_label] }} />
          <p className="fa-body-text">期限：{researchHorizon(factor.impact_horizon)}<br />机制：{factor.mechanism ?? '解释资料暂缺或尚待核验'}<br />价格响应：{researchResponse(factor.price_response)}</p>
          <ResearchDetails label={`${factor.label}：反证与下一检查`}>
            <p className="fa-body-text">反证：{factor.counterevidence.join('；') || '反证资料暂缺'}</p><p className="fa-body-text">下一检查：{factor.next_verification ?? '下一检查资料暂缺'}</p>
          </ResearchDetails></div>
      </article>)}
    </div>
  </section>;
}

/** Render only saved content. Unknown section shapes remain explicit gaps. */
function SavedPassages({ rows, empty }: { rows: unknown[]; empty: string }) {
  if (!rows.length) return <p className="fa-body-text">{empty}</p>;
  return <ol className="research-saved-passages">{rows.map((value, index) => {
    const row = record(value);
    const title = typeof row.label === 'string' ? row.label : typeof row.title === 'string' ? row.title : null;
    const fields = ['mechanism', 'explanation', 'judgment', 'evidence', 'cause', 'transmission', 'effect', 'competing_explanation', 'counterevidence', 'condition', 'next_verification', 'previous', 'current', 'reason'];
    const content = typeof value === 'string' ? [value] : fields.flatMap(key => typeof row[key] === 'string' ? [`${({ mechanism: '机制', explanation: '解释', judgment: '已存判断', evidence: '证据', cause: '原因', transmission: '传导', effect: '响应', competing_explanation: '竞争解释', counterevidence: '反证', condition: '改判条件', next_verification: '下一验证', previous: '前版', current: '本版', reason: '改判依据' } as Record<string, string>)[key]}：${row[key]}`] : []);
    return <li key={index}>{title ? <h3 className="fa-card-title">{title}</h3> : null}{content.length ? content.map((line, i) => <p key={i} className="fa-body-text">{line}</p>) : <p className="fa-muted-text">已存段落格式尚未支持，不能生成解释。</p>}</li>;
  })}</ol>;
}

function SavedChart({ value, title }: { value: unknown; title: string }) {
  const raw = record(value);
  const series = Array.isArray(raw.series) ? raw.series : [];
  if (!series.length) return <section className="fa-card">
    <h2 className="fa-section-title">{title}</h2>
    <p className="fa-muted-text">{value == null ? '该图表的同窗序列、单位或来源暂缺，等待研究补充。' : '图表资料待核验，暂不展示。'}</p>
  </section>;
  return <div className="research-saved-chart-grid">{series.map((entry, index) => {
    const s = record(entry), points = Array.isArray(s.points) ? s.points.map(record) : [];
    const unit = typeof s.unit === 'string' ? s.unit : null;
    const label = typeof s.label === 'string' ? s.label : `序列 ${index + 1}`;
    const sourceLabel = goldSourceLabel(typeof s.source_id === 'string' ? s.source_id : null);
    const finite = points.flatMap((p, i) => typeof p.value === 'number' && Number.isFinite(p.value) && typeof p.date === 'string' && researchDate(p.date) && unit ? [{ value: p.value, date: p.date, i }] : []);
    const domain = visualDomain(finite.map(p => p.value));
    if (finite.length === 1) {
      const only = finite[0];
      return <section className="fa-card" key={index} aria-label={`${label} · ${unit} · 已存观测点`}>
        <h2 className="fa-section-title">{title} · {label}</h2>
        <p className="fa-body-text"><strong>{only.value} {unit}</strong>（{only.date} · 来源：{sourceLabel}）</p>
      </section>;
    }
    return <AnalysisChartFrame key={index} title={`${title} · ${label}`} unit={unit} source={sourceLabel} observedAt={researchTime(s.observed_at)} comparisonWindow={typeof raw.window === 'string' ? raw.window : null}>
      {finite.length ? <svg viewBox="0 0 1000 180" role="img" aria-label={`${label} · ${unit} · 已存观测点`}>
        {finite.map(p => <ChartPoint key={p.i} label={`${p.date} · ${p.value} ${unit}`}><circle cx={scaleLinear(p.i, [0, Math.max(points.length - 1, 1)], [48, 952])} cy={scaleLinear(p.value, domain, [140, 24])} r={4} fill="var(--brand-link)" /></ChartPoint>)}
        <text x="48" y="170" fill="var(--fa-text-label)">{finite[0].date}</text><text x="952" y="170" textAnchor="end" fill="var(--fa-text-label)">{finite[finite.length - 1].date}</text>
        <text x="4" y="28" fill="var(--fa-text-label)">{domain[1]}</text><text x="4" y="144" fill="var(--fa-text-label)">{domain[0]}</text>
      </svg> : <AnalysisChartEmpty message="缺少有限数值、原始日期或独立单位，无法绘图。" />}
      <ResearchDetails label={`${label} 来源与逐点数值`}><ul>{finite.map(p => <li key={p.i}>{p.date} · {p.value} {unit}</li>)}</ul></ResearchDetails>
    </AnalysisChartFrame>;
  })}</div>;
}
export function WorkbenchExplanation({ data, stale = false }: { data: ResearchWorkbench | null; stale?: boolean }) {
  const projection = data?.evidence_projection;
  const readable = data?.factors.filter(factor => factor.impact_label !== 'unknown') ?? [];
  return <div className="research-workbench-sections">
    <section className="fa-card" id="research-causal-chain"><h2 className="fa-section-title">因果链与竞争解释</h2><SavedPassages rows={data?.sections.causal_chain ?? []} empty="因果链与竞争解释资料暂缺；独立观测不构成黄金方向结论。" /></section>
    <SavedChart title="跨资产同窗响应 · 独立单位" value={data?.sections.cross_asset_response} />
    <SavedChart title="日频对照" value={data?.sections.daily_comparison} />
    <section className="fa-card"><h2 className="fa-section-title">已存证据与解释</h2>
      <p className="fa-body-text" role="note">来源待核。已存解释与最终模型采用状态分别记录，不等于正式 Gold 或执行许可。</p>
      {stale ? <p className="fa-body-text">本次读取尚未成功，上次解释保留待核验，暂不展示为当前方向。</p>
        : readable.length ? readable.map(factor => {
          const conclusion = projection?.projection.conclusions.find(c => c.conclusion_id === factor.conclusion_id);
          return <article key={factor.id} className="research-saved-explanation">
            <h3 className="fa-card-title"><a href={`#factor-${factor.id}`}>{factor.label}</a> · {researchHorizon(factor.impact_horizon)}</h3>
            <GoldImpactBadge presentation={{ label: ({ bullish: '利多', bearish: '利空', mixed: '分歧 / 待验证', unknown: '未知' })[factor.impact_label], tone: ({ bullish: 'up', bearish: 'down', mixed: 'warn', unknown: 'dim' } as const)[factor.impact_label] }} />
            <p className="fa-body-text">{conclusion?.judgment ?? '判断摘要暂缺'}</p>
            <p className="fa-body-text">机制：{factor.mechanism ?? '资料暂缺'}；价格响应：{researchResponse(factor.price_response)}</p>
            <p className="fa-muted-text">研究时点：{researchTime(projection?.projection.selected_identity?.as_of)} · 质量：通过 · 最终模型采用：{factor.consumption_status === 'proven' ? '已记录' : '待核验'}</p>
            {conclusion?.warning_reason_codes.length ? <p className="fa-body-text" role="note">部分辅助证据存在限制，须核对来源详情。</p> : null}
          </article>;
        }) : <p className="fa-body-text">已存解释资料暂缺或尚待核验；不从独立观测推断黄金方向。</p>}
      {projection?.projection.conclusions.some(c => !c.display_eligible || c.warning_reason_codes.length) ? <p className="fa-body-text" role="note">部分解释的质量、时效或依赖资料仍有缺口，不能作为当前方向；详见来源详情。</p> : null}
      {projection ? <ResearchDetails label="已存解释：溯源说明">
        <p>共记录 {projection.projection.conclusions.length} 条结论字段；未关联的结论不代表当前展示判断，也不代表来源核验通过。</p>
      </ResearchDetails> : null}
    </section>
    <section className="fa-card" id="research-counterevidence"><h2 className="fa-section-title">反证与下一检查</h2><SavedPassages rows={data?.sections.counterevidence ?? []} empty="综合反证资料暂缺。各因素下一检查可在完整因素区查看。" /></section>
  </div>;
}
export function WorkbenchReassessment({ data }: { data: ResearchWorkbench | null }) {
  return <section className="fa-card" id="research-reassessment"><h2 className="fa-section-title">前版与改判路径</h2>
    <p className="fa-muted-text">阅读所存前版、变化依据与改判条件；冻结研究保留原有时点。</p>
    <SavedPassages rows={data?.sections.reassessment_paths ?? []} empty="前版、变化依据或改判路径资料暂缺。" />
  </section>;
}
