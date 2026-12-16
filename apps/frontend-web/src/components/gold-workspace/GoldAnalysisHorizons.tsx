import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import type { GoldWorkspace } from "@/types/gold-workspace";

export function GoldAnalysisHorizons({ data, reviewOnly }: { data: GoldWorkspace; reviewOnly: boolean }) {
  return <section className="fa-card gold-reading-horizons" aria-label="短线与长线对照">
    <header className="gold-section-header"><h2 className="fa-section-title">短线与长线</h2>
      <span className="fa-muted-text">{reviewOnly ? "读取时的研究判断" : data.research.status === "historical" ? "报告当时判断" : "报告周期判断"}</span></header>
    <div className="gold-reading-horizon-scale" aria-hidden="true"><span>短期观察</span><span>中长期背景</span></div>
    {([
      ["short_term", "短线", "价格结构与确认条件"],
      ["long_term", "长线", "趋势与宏观背景"],
    ] as const).map(([key, label, focus]) => {
      const value = data.research.horizons[key];
      return <div key={key} className={`gold-reading-horizon-row gold-reading-horizon-row--${key}`} data-horizon={key}>
        <div className="gold-reading-horizon-label"><h3 className="fa-card-title">{label}</h3>
          <p className="fa-muted-text">{value.horizon}</p><span className="fa-faint-text">{focus}</span></div>
        <div className="gold-reading-horizon-judgment">{value.status === "unavailable"
          ? <p className="fa-muted-text">未提供独立{label}判断</p>
          : <>{value.basis === "report_excerpt" ? <p className="fa-muted-text">报告背景摘录</p> : null}
            <MarkdownViewer content={value.summary} readingMode="full" /></>}</div>
      </div>;
    })}
  </section>;
}
