import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { researchTime as beijingTime, researchDate } from "./goldPresentation";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { RESEARCH_READ_TIMEOUT_MESSAGE } from "./WorkspaceReadNotice";
import { biasPresentation } from "./goldPresentation";
import { GoldResearchLinks } from "./GoldResearchLinks";
import type { ReactNode } from "react";

const lead = (value: string | null | undefined): string => {
  if (!value?.trim()) return "";
  const paragraph = value.replace(/\*\*/g, "").split(/\n\s*\n/)[0].trim();
  return paragraph.match(/^.*?[。！？!?]/)?.[0]?.trim() ?? paragraph;
};
const conditions = (value: unknown): string => Array.isArray(value) ? value.join("；") : typeof value === "string" ? value : "";

export function WorkbenchIntegratedJudgment({ data, reviewOnly, embedded = false, pending = false, archive = false, children }: { data: GoldWorkspace; reviewOnly: boolean; embedded?: boolean; pending?: boolean; archive?: boolean; children?: ReactNode }) {
  const className = `workbench-judgment${embedded ? '' : ' fa-card'}`;
  if (data.read_status?.research === "timeout") return <section className={className} id="gold-judgment" aria-label="黄金综合判断">
    <header className="workbench-section-heading"><h2 className="fa-section-title">研究读取超时</h2>
      <p className="fa-body-text">{RESEARCH_READ_TIMEOUT_MESSAGE}</p><FAStatusPill tone="warn">尚未核验</FAStatusPill></header>
  </section>;
  const research = data.research;
  const bias = biasPresentation(research.bias);
  const change = research.topics.find(topic => topic.group === "changes" && topic.status !== "unavailable" && topic.judgment.trim());
  const current = research.status === "current" && !reviewOnly;
  const candidate = research.output_mode === "candidate";
  const summary = lead(research.summary);
  const action = research.trade_plan?.current_action?.trim();
  const invalidation = research.trade_plan?.scenarios[0]?.invalidation;
  const hasReadableHistory = Boolean(research.snapshot_id && research.run_id);
  const currentFactors = data.factors.filter(fact => ['fresh', 'recent'].includes(fact.status));
  const realRate = currentFactors.find(fact => fact.key === 'REAL10Y');
  const dollar = currentFactors.find(fact => fact.key === 'DXY');
  const macroReading = [realRate, dollar].filter(fact => fact && fact.value !== null)
    .map(fact => fact && `${fact.label} ${fact.value} ${fact.unit === 'index' ? '点' : fact.unit}（${researchDate(fact.observed_at) ?? beijingTime(fact.observed_at)}）`).join('，');
  if (embedded) {
    return <section className="workbench-judgment workbench-judgment--embedded" id="gold-judgment" aria-label="黄金综合判断">
      {current && !pending ? <>
        <header className="workbench-edition-kicker"><FAStatusPill tone={bias.tone}>{bias.label}</FAStatusPill>
          <span>截至 {beijingTime(research.research_identity?.data_as_of)}</span><span>研究参考 · 非执行许可</span></header>
        <h3 className="workbench-edition-title" title={summary}>{summary || '暂无一句话结论，请查看完整报告。'}</h3>
        <dl className="home-brief-lines">
          <div><dt>涨跌解释</dt><dd>{lead(research.topics.find(topic => topic.status === 'current' && topic.judgment && lead(topic.judgment) !== summary)?.judgment) || '报告尚未核实本次波动的主因。'}</dd></div>
          <div><dt>宏观背景</dt><dd>{macroReading || '当期美元与实际利率读数待核对。'}</dd></div>
          <div><dt>条件策略</dt><dd>{conditions(research.trade_plan?.scenarios[0]?.price_conditions) || action || '等待本期条件确认。'}</dd></div>
        </dl>
        <div className="home-summary-links">{children}<GoldResearchLinks data={data} only="report" /></div>
      </> : archive && hasReadableHistory && !pending ? <>
        <header className="workbench-edition-kicker"><FAStatusPill tone="dim">{reviewOnly ? '等待本次核验' : candidate ? '历史候选 · 待重验' : '历史研究'}</FAStatusPill>
          <span>上次研究 {researchDate(research.trade_date) ?? beijingTime(research.research_identity?.data_as_of)}</span><span>原判断需用最新行情重验 · 非执行许可</span></header>
        {summary ? <h3 className="workbench-edition-title" title={summary}>{summary}</h3> : null}
        <div className="home-summary-links">{children}<GoldResearchLinks data={data} only="report" /></div>
      </> : <>
        <h3 className="workbench-edition-title">{pending ? '正在更新综合研判' : '当日综合判断待更新'}</h3>
        <dl className="home-brief-lines">
          <div><dt>涨跌解释</dt><dd>暂无可用综合研判，黄金与美元、实际利率的同窗响应待核验。</dd></div>
          <div><dt>宏观背景</dt><dd>{macroReading || '最新美元与实际利率读数待核对。'}</dd></div>
          <div><dt>条件策略</dt><dd>等待本期研究给出确认与失效条件。</dd></div>
        </dl>
        {children}
      </>}
    </section>;
  }
  return <section className={className} id="gold-judgment" aria-label="黄金综合判断">
    <header className="workbench-section-heading">
      <h2 className="fa-section-title">{embedded ? '本版研究 · ' : ''}{current ? "报告判断 · 综合研判" : research.status === "unavailable" ? "报告判断待提供" : "报告判断 · 历史研究"}</h2>
      <FAStatusPill tone={current ? bias.tone : "warn"}>{candidate ? "研究候选 · 待复核" : reviewOnly ? "等待本次核验" : current ? bias.label : research.status === "unavailable" ? "待生成" : "历史研究"}</FAStatusPill>
    </header>
    <div className="workbench-judgment__body">
      {summary ? <p className="workbench-judgment__summary">{summary}</p> : <p className="fa-body-text">完整研究尚未提供一句话结论；当前不补造方向。</p>}
      {candidate ? <p className="workbench-judgment__notice fa-body-text">候选日报正文已生成，研究质量尚待验收；以下为报告当时判断，不授予发布或交易权限。</p> : null}
      {reviewOnly || research.status !== "current" ? <p className="workbench-judgment__notice fa-body-text">原判断需用最新行情重验；当前仅保留研究供复盘。</p> : null}
      {change ? <div className="workbench-judgment__change"><span className="fa-label">较前次：</span><p className="fa-body-text">{reviewOnly ? "等待本次核验。" : lead(change.judgment)}</p></div> : null}
      <div className="workbench-judgment__conditions">
        {action ? <p className="fa-body-text"><strong>当前动作：</strong>{reviewOnly ? "等待本次核验；原条件保留在详情。" : action}</p> : null}
        <p className="fa-body-text"><strong>改判与失效：</strong>{reviewOnly ? "等待本次核验。" : conditions(invalidation) || "研究未提供独立条件，暂不据此确认交易。"}</p>
      </div>
    </div>
    <GoldResearchLinks data={data} overview />
    <footer className="workbench-card-footer">
      <span className="fa-faint-text">研究交易日 {researchDate(research.trade_date) ?? "未提供或待核验"} · 数据时点 {beijingTime(research.research_identity?.data_as_of)}</span>
      <ResearchDetails label="研究身份与完整依据">
        <p className="fa-body-text">{research.reason ?? "当前研究仅作观察参考，不代表正式交易指令。"}</p>
        {data.warnings.map((warning, index) => <p className="fa-body-text" key={index}>{warning}</p>)}
      </ResearchDetails>
    </footer>
  </section>;
}
