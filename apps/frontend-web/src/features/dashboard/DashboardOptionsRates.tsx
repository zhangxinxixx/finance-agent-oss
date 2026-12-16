import { lazy, memo, Suspense } from "react";
import { Link } from "react-router-dom";
import type { EChartsOption } from "echarts";
import type { EChartPalette } from "@/components/charts/EChartBox";
import { translateEvidence } from "@/components/cme-options/cmeOptionsFormat";
import { InlineMarkdown } from "@/components/reports/MarkdownViewerBlocks";
import { parseInlineMarkdown, parseMarkdown } from "@/components/reports/markdownViewerModel";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { PriceLevelMap, readOptionLevels } from "@/components/research/PriceLevelMap";
import { metricReading, metricDelta } from "@/components/research/MetricHistory";
import { legacyGoldImpact } from "@/components/shared/goldImpactPresentation";
import { StateNotice } from "@/components/ui/primitives";
import { readingErrorMessage } from "@/components/reading/readingFormat";
import type { GoldFact, GoldWorkspace } from "@/types/gold-workspace";
import type { useDashboardOptionReports } from "./useDashboardOptionReports";

const EChartBox = lazy(() => import("@/components/charts/EChartBox").then(m => ({ default: m.EChartBox })));
const anchors = [
  ["US02Y", "2Y 名义", "blue"], ["US10Y", "10Y 名义", "blue"], ["US30Y", "30Y 名义", "purple"],
  ["REAL10Y", "10Y 实际", "support"], ["T10YIE", "10Y 通胀补偿", "gold"], ["HY_OAS", "高收益信用利差", "pressure"],
] as const;

function rateRows(factors: GoldFact[]) {
  return anchors.map(([key, label, tone]) => {
    const fact = factors.find(row => row.key === key);
    const usable = fact && fact.unit === "%" && fact.status !== "unavailable" && fact.status !== "unverified";
    return { key, label, tone, fact, value: usable ? fact.value : null };
  });
}

type Rates = ReturnType<typeof rateRows>;

const RateAnchors = memo(function RateAnchors({ factors }: { factors: GoldFact[] }) {
  const rows = rateRows(factors);
  const scale = Math.max(...rows.map(row => Math.abs(row.value ?? 0)));
  const real = rows.find(row => row.key === "REAL10Y")?.fact;
  return <section className="v338-panel home-rate-anchors" aria-label="利率曲线与信用利差">
    <div className="home-section-head"><h2>利率曲线与信用利差</h2>
      <Link className="v338-text-link" to="/rates-dollar?section=curve">美债曲线 →</Link>
      <Link className="v338-text-link" to="/rates-dollar?section=liquidity">流动性与信用 →</Link>
    </div>
    <TermStructure rows={rows} />
    <div className="home-spreads">
      {([["YIELD_SPREAD_10Y_2Y", "10Y − 2Y"], ["YIELD_SPREAD_30Y_10Y", "30Y − 10Y"]] as const).map(([key, label]) => {
        const fact = factors.find(row => row.key === key);
        return <div key={key}>
          <span>{label}</span>
          <strong className="v338-num">{fact?.value != null && fact.status !== "unavailable" && fact.status !== "unverified"
            ? metricReading(fact.value, fact.unit) : "暂缺"}</strong>
          {fact?.observed_at && <small>{fact.observed_at.slice(5, 10)}{fact.status === "stale" && " · 陈旧"}</small>}
        </div>;
      })}
    </div>
    <div className="v338-anchor-bars">
      {rows.map(({ key, label, tone, value, fact }) => {
        const impactTone = fact && fact.status !== "stale" ? legacyGoldImpact(fact.impact, false, fact.status).tone : "dim";
        return (
        <div className="v338-anchor-bar-row" key={key}>
          <div className="v338-anchor-bar-meta">
            <strong>{label}</strong>
            <span title={fact?.observed_at ?? undefined}>{fact?.observed_at?.slice(5, 10) || "—"}</span>
          </div>
          <div className="v338-dbar-cell" data-tone={tone}>
            {value !== null && scale > 0 && <div className="v338-dbar-fill" style={{ width: Math.abs(value) / scale * 100 + "%" }} />}
            <span className="v338-dbar-val v338-num">
              {value === null ? "暂缺" : metricReading(value, "%")}
              {value !== null && fact?.change != null && fact.change_unit && <small data-impact={impactTone}> {metricDelta(fact.change, fact.change_unit)} {fact.change_window}</small>}
              {fact?.status === "stale" && <small className="home-warning"> 陈旧</small>}
            </span>
          </div>
        </div>
        );
      })}
    </div>
    {real && ["fresh", "recent"].includes(real.status) && real.macro_effect.basis !== "unavailable" &&
      <p className="home-rate-reading"><strong>实际利率对黄金的影响</strong> {real.short_term_summary} {real.macro_effect.summary}</p>}
  </section>;
});

/** Only nominal tenors on the same observation date form a curve. */
function TermStructure({ rows }: { rows: Rates }) {
  const tenors = rows.slice(0, 3);
  const date = tenors[0].fact?.observed_at;
  if (!date || !tenors.every(row => row.value !== null && row.fact?.observed_at === date)) {
    return <StateNotice kind="empty" title="缺少同日的 2Y、10Y 和 30Y 名义利率" message="各期限的独立读数见下方利率与信用利差。" />;
  }
  const option = (palette: EChartPalette): EChartsOption => ({
    animation: false, tooltip: { trigger: "axis", confine: true, renderMode: "richText" },
    grid: { left: 52, right: 24, top: 25, bottom: 25 },
    xAxis: { type: "category", data: tenors.map(row => row.label), axisLabel: { color: palette.ink3 } },
    yAxis: { type: "value", scale: true, splitNumber: 3, axisLabel: { formatter: "{value}%", color: palette.inkMuted }, splitLine: { lineStyle: { color: palette.grid } } },
    series: [{ type: "line", name: "名义收益率 (%)", data: tenors.map(row => row.value), symbolSize: 9,
      lineStyle: { color: palette.blue }, itemStyle: { color: palette.blue },
      label: { show: true, position: "top", formatter: "{c}%", color: palette.ink1 } }],
  });
  return <>
    <p className="home-footnote">{date.slice(0, 10)} · 美债名义收益率（%）{tenors.some(row => row.fact?.status === "stale") && " · 含陈旧观测"}</p>
    <Suspense fallback={<p role="status">正在加载曲线…</p>}><EChartBox option={option} height={132} /></Suspense>
  </>;
}

type Reports = ReturnType<typeof useDashboardOptionReports>;

const briefKindMap: Record<string, "up" | "down" | "info" | "gold"> = {
  "上方确认": "up",
  "下方确认": "down",
  "盘面": "info",
  "持仓变化": "gold",
};

function ResearchExcerpt({ text }: { text: string }) {
  return parseMarkdown(text).map((block, index) => {
    if (block.type === "heading") return <h3 key={index}><InlineMarkdown text={block.content} /></h3>;
    if (block.type === "paragraph") {
      const [lead] = parseInlineMarkdown(block.content);
      if (lead?.type === "bold" && lead.text in briefKindMap) {
        return <p key={index} className="home-brief-line"><strong data-brief-kind={briefKindMap[lead.text]}>{lead.text}</strong>
          <span><InlineMarkdown text={block.content.slice(lead.text.length + 4).trimStart()} /></span></p>;
      }
      return <p key={index}><InlineMarkdown text={block.content} /></p>;
    }
    if (block.type === "list") return <ul key={index}>{block.items.map((line, n) => <li key={n}><InlineMarkdown text={line} /></li>)}</ul>;
    return null;
  });
}

function OptionReport({ result, research = false }: { result: Reports["analysis"]; research?: boolean }) {
  const { item, read } = result;
  const id = item?.report_id;
  const label = research ? "期权研究" : "结构分析";
  if (!id) return <p className="home-footnote">暂无已登记的{label}报告。</p>;
  const data = read.error ? null : read.data;
  const phase = data?.version === "FINAL" ? "终版" : data?.version === "PRELIMINARY" ? "初版" : data?.version;
  return <section className="home-option-report" aria-label={research ? "最新期权研究报告" : "最新期权数据报告"}>
    <div className="home-option-heading">
      <strong>{label}</strong>
      <span>{item.trade_date}{phase && ` · ${phase}`}{data?.partial && " · 部分可用"}</span>
      <Link to={`/reports/${encodeURIComponent(id)}`} className="v338-text-link">{label}原文 →</Link>
      {research && data && <Link to={reportEditionLink("/cme-options", id)} className="v338-text-link">同版证据 →</Link>}
    </div>
    {read.error ? <p role="alert" className="home-warning">{readingErrorMessage(read.error, "本版期权报告读取失败。")}
      <button type="button" className="v338-text-link" onClick={() => void read.refetch()}>重新读取</button></p>
    : read.isPending ? <p role="status" className="home-footnote">正在核对{label}版次…</p>
    : !data?.text ? <p className="home-footnote">本版未登记摘要，可查看原文。</p>
    : research ? <ResearchExcerpt text={data.text} /> :
      <p>{translateEvidence(data.text.replace(/Selected Expiry Window Proxy Gamma Flip\s*位于/gi, "所选到期月的模型 Gamma 切换位为"))}</p>}
  </section>;
}

export function DashboardOptionsRates({ workspace, reports, optionsPending, optionsError }: {
  workspace: GoldWorkspace;
  reports: Reports;
  optionsPending: boolean;
  optionsError?: string;
}) {
  const { index, analysis, research } = reports;
  return <section className="home-split home-options-rates" id="home-options-rates" tabIndex={-1} aria-label="期权筹码重点墙位与利率曲线">
    <article className="v338-panel home-options" aria-label="期权分析">
      <div className="home-section-head">
        <h2>期权分析</h2><small>GC 期货 · 仅供研究</small>
        <Link className="v338-text-link" to="/reports?types=options_report">全部期权研究 →</Link>
      </div>
      <PriceLevelMap options={readOptionLevels(workspace, optionsPending, optionsError)} />
      {index.error ? <p role="alert" className="home-warning">期权报告目录读取失败。
        <button className="v338-text-link" type="button" onClick={() => void index.refetch()}>重读目录</button></p>
      : index.isPending ? <p role="status" className="home-footnote">正在读取最新期权报告…</p>
      : <><OptionReport result={analysis} /><OptionReport result={research} research /></>}
    </article>
    <RateAnchors factors={workspace.factors} />
  </section>;
}
