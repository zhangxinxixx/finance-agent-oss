import { Link } from "react-router-dom";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import { researchTime } from "./goldPresentation";
import type { GoldWorkspace } from "@/types/gold-workspace";

export function GoldResearchNarrative({ research }: { research: GoldWorkspace["research"] }) {
  return <section className="gold-research-narrative" aria-label="完整黄金分析">
    <header className="gold-section-header">
      <div><h2 className="fa-section-title">分析正文</h2>
        {research.narrative ? <p className="fa-muted-text">{researchTime(research.as_of)} · {research.status === "historical" ? "历史研究" : research.publish_allowed ? "已发布研究" : "候选研究"}</p> : null}</div>
      {research.report_id ? <Link className="gold-text-button" to={`/reports/${encodeURIComponent(research.report_id)}`}>报告来源 →</Link> : null}
    </header>
    {research.narrative ? <article className="gold-research-narrative-body"><MarkdownViewer content={research.narrative} readingMode="full" /></article>
      : <p className="fa-body-text">暂无已保存的黄金分析正文。</p>}
  </section>;
}
