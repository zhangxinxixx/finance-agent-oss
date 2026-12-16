import { Link, useLocation, useSearchParams } from "react-router-dom";
import { ReaderToc, ReportReader } from "@/components/research/ReportReader";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import { StateNotice } from "@/components/ui/primitives";
import { useMarketRiskWeekly } from "@/hooks/useMarketRiskWeekly";
import { researchTime } from "./goldPresentation";

export const marketRiskLocation = "/dashboard/analysis?view=market-risk-weekly";

export function MarketRiskLink() {
  const { search, hash, state } = useLocation();
  return <Link className="gold-secondary-button" to={marketRiskLocation}
    state={{ returnResearch: { search, hash, state } }}>市场风险周报</Link>;
}

function downloadMarkdown(content: string, day: string) {
  const url = URL.createObjectURL(new Blob([content], { type: "text/markdown;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "市场风险周报-" + day + ".md";
  a.click();
  URL.revokeObjectURL(url);
}

/** An independent weekly edition. Never blend the gold workspace's current or frozen selection. */
export function MarketRiskWeekly() {
  const location = useLocation();
  const back = location.state?.returnResearch;
  const [params, setParams] = useSearchParams();
  const requested = params.get("week_report");
  const { index, editions, selected, article } = useMarketRiskWeekly(requested);
  const content = !index.error && !article.error && selected ? article.data : null;
  const select = (id: string) => {
    const next = new URLSearchParams({ view: "market-risk-weekly" });
    if (id) next.set("week_report", id);
    setParams(next, { state: location.state });
  };
  return <section className="finance-page-shell gold-workspace gold-research-page market-risk-reading" aria-label="综合研究中的市场风险周报">
    <header className="gold-workspace-header">
      <div>
        <Link className="gold-text-button" to={{ pathname: "/dashboard/analysis", search: back?.search, hash: back?.hash }}
          state={back?.state}>← 返回综合研究</Link>
        <h1 className="fa-page-title">市场风险周报</h1>
      </div>
      <div className="research-page-actions">
        {!!editions.length && <label className="fa-label">报告版次 <select className="gold-secondary-button"
          value={requested ?? ""} onChange={event => select(event.target.value)}>
          <option value="">最新一期</option>
          {requested !== null && !selected && <option value={requested} disabled>所选版次不可用</option>}
          {editions.map(item => <option key={item.report_id} value={item.report_id!}>
            {item.trade_date} · {researchTime(item.generated_at).replace(" 北京时间", "")} 生成
          </option>)}
        </select></label>}
        {content && selected && <button type="button" className="gold-secondary-button"
          onClick={() => downloadMarkdown(content, selected.trade_date)}>下载正文</button>}
      </div>
    </header>
    {index.isPending ? <StateNotice kind="loading" title="正在读取周报目录…" /> :
      index.error ? <StateNotice kind="error" title="周报目录读取失败" onRetry={() => void index.refetch()} /> :
      !selected ? <StateNotice kind="empty" title={requested !== null ? "所选周报不可用" : "尚无市场风险周报"}
        message={requested !== null ? "请通过版次选择其他已登记的报告。" : "首期报告生成并完成登记后将在这里显示。"} /> :
      article.error ? <StateNotice kind="error" title="本期周报读取失败" message={article.error.message}
        onRetry={() => { void index.refetch(); void article.refetch(); }} /> :
      !content ? <StateNotice kind="loading" title="正在读取本期周报…" /> :
      <ReportReader>
        <div className="v338-reader-page">
          <div className="v338-reader-layout">
            <aside className="v338-reader-rail" aria-label="周报信息与目录">
              <section className="v338-reader-archive">
                <h2>{selected.trade_date} 当周</h2>
                <p className="fa-muted-text">研究稿 · 待复核{selected.data_status === "partial" ? " · 数据部分可用" : ""}</p>
                <p className="fa-muted-text">资料截止 {researchTime(selected.analysis_cutoff)}</p>
                <Link className="v338-text-link" to={"/reports/" + encodeURIComponent(selected.report_id!)}
                  state={{ reportsReturnTo: "/reports?types=market_risk_weekly" }}>查看报告档案 →</Link>
              </section>
              <ReaderToc content={content} />
            </aside>
            <section className="v338-reader-main v338-reader-sheet" aria-label="完整周报" key={selected.report_id}>
              <MarkdownViewer readingMode="full" content={content} />
            </section>
          </div>
        </div>
      </ReportReader>}
  </section>;
}
