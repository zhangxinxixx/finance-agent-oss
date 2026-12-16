import type { PriorContext } from "@/adapters/editionEvidence";
import { researchTime } from "./goldPresentation";

const reasons: Record<string, string> = {
  no_valid_report: "候选报告未通过前序核验",
  no_matching_report: "没有同口径的前序报告",
  publishability_not_proven: "发布资格未证实",
  report_cutoff_invalid: "研究截止时间无效",
  unsupported_data_status: "数据状态不符合读取条件",
};

export function EditionComparisonHistory({ prior }: { prior: PriorContext[] }) {
  return <section className="edition-priors" aria-label="前序报告核验">
    <div className="analysis-section-label"><h2>当时参考了哪些前序研究？</h2></div>
    {prior.length ? <div className="analysis-grid">{prior.map(row => <article className="edition-chart-card" key={row.cadence}>
      <header><h3>{row.cadence === "daily" ? "前序日报" : "前序周报"}</h3>
        <span className="analysis-status">{{ included: "原文已纳入", excluded: "未纳入本版", unverified: "纳入情况待核验" }[row.status]}</span></header>
      {row.status === "included" ? <p>{row.reportId} · 截止 {researchTime(row.cutoff)}</p> : <p>{reasons[row.reason ?? ""] ?? "本版未记录可核验的完整前序资料。"}</p>}
      {row.rejections.length > 0 && <dl className="edition-rejections">{row.rejections.map(item => <div key={item.reason}>
        <dt>{reasons[item.reason] ?? item.reason}</dt><dd>{item.count} 项</dd></div>)}</dl>}
    </article>)}</div> : <p>该快照尚未保存前序研究核验结果。</p>}
  </section>;
}
