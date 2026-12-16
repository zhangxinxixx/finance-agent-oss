import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { researchTime as beijingTime, researchDate } from "./goldPresentation";
import type { GoldWorkspace } from "@/types/gold-workspace";
import type { ResearchPlanConditions } from "@/types/research-trade-plan";
import { biasPresentation } from "./goldPresentation";
import { GoldResearchLinks } from "./GoldResearchLinks";
import { reportTopic, ResearchRows, ResearchTake } from "./ResearchReadingLayout";
import { scenarioTone } from "./goldPresentation";

export function GoldReadingJudgment({ data, reviewOnly }: { data: GoldWorkspace; reviewOnly: boolean }) {
  const r = data.research;
  const bias = biasPresentation(r.bias);
  const change = r.topics.find(topic => topic.group === "changes" && topic.status !== "unavailable"
    && topic.judgment.trim() && topic.judgment.trim() !== r.summary.trim());
  return <section className="fa-card gold-reading-judgment" aria-label="研究结论">
    <header className="gold-section-header"><h2 className="fa-section-title">研究结论</h2>
      <FAStatusPill tone={r.status === "unavailable" ? "warn" : bias.tone}>{r.status === "unavailable" ? "方向待核验" : `报告方向 · ${bias.label}`}</FAStatusPill></header>
    <p className="fa-muted-text">交易日 {researchDate(r.trade_date) ?? "未提供或待核验"} · 数据时点 {beijingTime(r.research_identity?.data_as_of ?? r.as_of)}</p>
    <div className="gold-reading-lead">{r.status === "unavailable" ? <p className="fa-body-text">研究尚未可用，暂不提供方向和入场判断。</p>
      : r.summary ? <MarkdownViewer content={r.summary.split(/\n\s*\n/)[0]} readingMode="full" /> : <p className="fa-body-text">报告未提供结论摘要。</p>}</div>
    {change ? <div className="gold-reading-change"><h3 className="fa-card-title">{r.status === "current" && !reviewOnly ? "主要变化" : "报告当时变化"}</h3>
      <MarkdownViewer content={change.judgment.split(/\n\s*\n/)[0]} readingMode="full" /></div> : null}
    <dl className="gold-reading-takeaways"><div><dt>报告当时建议</dt><dd>{r.trade_plan?.current_action ?? "报告未提供操作建议"}</dd></div>
      <div><dt>优先留意</dt><dd>{r.trade_plan?.attention_points[0] ?? data.warnings[0] ?? "报告未提供独立风险摘要"}</dd></div></dl>
  </section>;
}

const conditions = (value: ResearchPlanConditions) => (Array.isArray(value) ? value : [value]).join("；") || "未提供";
export function GoldReadingConditions({ data, reading = false }: { data: GoldWorkspace; reading?: boolean }) {
  const plan = data.research.trade_plan;
  if (reading && plan?.scenarios.length) {
    const topic = reportTopic(data.research, "scenarios");
    return <section className="analysis-view" aria-label="情景与失效条件">
      <ResearchTake title="同期限条件路径" text={topic?.judgment || plan.summary} next={topic?.falsification || plan.reason} />
      <div className="reading-paths">{plan.scenarios.map((path, i) => <article className="analysis-panel reading-path" data-tone={scenarioTone(path.name)} key={i}>
        <header><span className="reading-eyebrow">Path {String(i + 1).padStart(2,"0")}</span><small>报告候选 · 待确认</small></header>
        <h3>{path.name}</h3><ResearchRows rows={[
          ["宏观与资金", conditions(path.macro_conditions)], ["价格触发 / 确认", conditions(path.price_conditions)],
          ["失效与切换", conditions(path.invalidation)],
        ]} /></article>)}</div>
      <div className="reading-scenario-bottom"><article className="analysis-panel"><h3>路径矩阵对照总表</h3>
        <table className="analysis-table reading-window-table"><thead><tr><th>路径</th><th>价格条件</th><th>失效与切换</th></tr></thead>
          <tbody>{plan.scenarios.map((path,i) => <tr key={i}><th scope="row">{path.name}</th><td>{conditions(path.price_conditions)}</td><td>{conditions(path.invalidation)}</td></tr>)}</tbody>
        </table></article>
        <article className="analysis-panel"><h3>共同执行约束</h3><ResearchRows rows={[["报告当时建议", plan.current_action], ["确认条件", plan.reason],
          ["风险边界", reportTopic(data.research, "observation")?.falsification]]} />
          <ResearchDetails label="查看原报告的持仓条件"><ResearchRows rows={[["空仓", plan.position_guidance.flat],["已有多仓",plan.position_guidance.long],["已有空仓",plan.position_guidance.short]]} /></ResearchDetails>
        </article></div>
      <GoldResearchLinks data={data} only="strategy" />
    </section>;
  }
  return <section className="fa-card gold-reading-conditions" aria-label="情景与失效条件">
    <header className="gold-section-header"><div><h2 className="fa-section-title">什么条件会改变判断</h2><p className="fa-muted-text">以下为报告原条件，尚未确认触发。</p></div></header>
    {plan?.scenarios.length ? <div className="gold-reading-scenarios">{plan.scenarios.map((path, index) => <article key={index}>
      <h3 className="fa-card-title">{path.name}</h3><dl><div><dt>宏观条件</dt><dd>{conditions(path.macro_conditions)}</dd></div>
        <div><dt>价格条件</dt><dd>{conditions(path.price_conditions)}</dd></div>
        <div className="gold-reading-invalidation"><dt>失效条件</dt><dd>{conditions(path.invalidation)}</dd></div></dl>
    </article>)}</div> : <p className="fa-body-text">报告尚未提供完整情景和失效条件。</p>}
    {plan ? <ResearchDetails label="其他风险与持仓条件">
      {plan.attention_points.length ? <ul>{plan.attention_points.map((point, index) => <li key={index}>{point}</li>)}</ul> : null}
      {([ ["flat", "空仓"], ["long", "已有多仓"], ["short", "已有空头持仓"] ] as const).map(([key, label]) => plan.position_guidance[key] ? <p key={key} className="fa-body-text"><strong>{label}：</strong>{plan.position_guidance[key]}</p> : null)}
    </ResearchDetails> : null}
    <GoldResearchLinks data={data} only="strategy" />
  </section>;
}
