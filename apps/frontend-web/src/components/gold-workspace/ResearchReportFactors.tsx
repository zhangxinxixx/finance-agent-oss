import { useState } from "react";
import { Link } from "react-router-dom";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import type { EditionEvidence, EditionMetric } from "@/adapters/editionEvidence";
import type { MarketMonitorHistoryPoint } from "@/adapters/marketMonitor";
import type { ResearchWorkbench } from "@/types/research-workbench";
import { EditionEvidenceRead } from "./EditionEvidenceRead";
import { EditionEvidenceDesk } from "./EditionEvidenceDesk";
import { ReadingLineChart, useObservationHistory } from "./ResearchComparisonCharts";
import { type ReadingReport, ResearchRows } from "./ResearchReadingLayout";
import { goldSourceLabel, researchTime } from "./goldPresentation";

const factorKeys: Record<string, string[]> = {
  dollar: ["DXY", "DXY_DAILY_PROXY"], gold_response: ["XAUUSD_DAILY", "DXY_DAILY_PROXY"], real_rates: ["REAL10Y", "US10Y"],
  oil: ["BRENT_SPOT", "WTI_SPOT"], liquidity: ["SOFR", "RESERVES"], credit: ["HY_OAS", "VIX"],
  growth_inflation: ["CPI", "PCE"], labor: ["JOLTS", "INITIAL_CLAIMS"], curve_policy: ["US02Y", "US10Y"], treasury_turn: ["US10Y", "US30Y"],
};
const roleNames = { changes: "变化与接续", macro: "宏观传导", funds: "资金与结构", price: "价格验证", risk: "风险边界" };
const labels = { bullish: "利多", bearish: "利空", mixed: "分歧", unknown: "待核验" } as const;
const rateTopics = new Set(["real_rates", "treasury_turn", "curve_policy"]);
const preferred = ["dollar", "gold_response", "real_rates", "oil", "liquidity", "credit", "flows", "options", "growth_inflation", "calendar"];
const subjectLinks: Record<string, string> = {
  dollar: "/rates-dollar?section=real", real_rates: "/rates-dollar?section=transmission", treasury_turn: "/rates-dollar?section=turning",
  curve_policy: "/rates-dollar?section=policy", growth_inflation: "/rates-dollar?section=inflation", labor: "/rates-dollar?section=inflation",
  liquidity: "/rates-dollar?section=liquidity", credit: "/rates-dollar?section=liquidity", flows: "/market-monitor#market-funds",
  oil: "/market-monitor#market-cross-asset", options: "/cme-options", calendar: "/event-flow?tab=calendar", gold_response: "/market-monitor#market-cross-asset",
  risks: "/rates-dollar?section=liquidity",
};

function unit(value: string) {
  return ({ index: "点", thousands: "千人", claims: "人", B: "十亿美元" } as Record<string, string>)[value] ?? value;
}

function IndependentFactorLine({ field, label, end }: { field: "DXY" | "XAUUSD"; label: string; end: string }) {
  const { rows, notice, history } = useObservationHistory();
  const window = rows.filter(r => r.date <= end).slice(-12);
  if (notice) return notice;
  return <><ReadingLineChart dates={window.map(r => r.date)} label={label + "独立日线"} unit={field === "DXY" ? "指数点" : "USD/oz"}
    lines={[{ name: label, color: field === "DXY" ? "purple" : "gold", pointsOnly: history?.series_metadata?.[field]?.line_eligible === false,
      values: window.map((r: MarketMonitorHistoryPoint) => r[field] ?? null) }]} height={150} daily />
    <small>独立日线回看 · 截至 {end} · 市场日频读模型</small></>;
}

function MetricEndpoints({ metric }: { metric: EditionMetric }) {
  const points = [metric.week, metric.day, metric.endDate && metric.value !== null ? { date: metric.endDate, value: metric.value } : null]
    .filter(p => p !== null).sort((a, b) => a.date.localeCompare(b.date)).filter((p, i, all) => i === 0 || p.date !== all[i - 1].date);
  return <ReadingLineChart label={metric.label + "的报告观测端点"} unit={unit(metric.unit)} dates={points.map(p => p.date)}
    lines={[{ name: metric.label + " · 已存端点", color: "purple", values: points.map(p => p.value) }]} height={150} />;
}

function FactorSnapshot({ evidence, topic, end, observed, facts }: {
  evidence: EditionEvidence; topic: string; end: string; observed: boolean; facts: string;
}) {
  const metrics = (factorKeys[topic] ?? []).flatMap(key => evidence.metrics.filter(m => m.key === key));
  if (topic === "flows" && evidence.holdings) metrics.push(evidence.holdings);
  const primary = metrics.find(m => m.value !== null);
  return <div className="reading-factor-visual"><strong className="reading-eyebrow">观测序列</strong>
    {metrics.length > 0 && <div className="reading-mini-metrics">{metrics.map(m => <div key={m.key}><span>{m.label}</span>
      <b>{m.value?.toLocaleString("zh-CN", { maximumFractionDigits: 3 }) ?? "—"} <small>{unit(m.unit)}</small></b>
      <small>{m.endDate ?? "缺少端点"} · {goldSourceLabel(m.source)}</small></div>)}</div>}
    {observed && end && (topic === "dollar" || topic === "gold_response") ? <IndependentFactorLine field={topic === "dollar" ? "DXY" : "XAUUSD"} end={end} label={topic === "dollar" ? "美元指数" : "黄金日收"} /> :
      primary ? <MetricEndpoints metric={primary} /> : <ResearchRows rows={[["报告中的观测依据", facts || "本版没有结构化观测端点。"]]} />}
  </div>;
}

export function ResearchReportFactors({ report, selectedKey, read, allowObservations, onSelect, onWorkbench }: {
  report: ReadingReport; selectedKey?: string; read: ResearchWorkbench | null; allowObservations: boolean;
  onSelect: (key: string) => void; onWorkbench: (id?: string) => void;
}) {
  const topics = [...preferred.flatMap(key => report.topics.filter(t => t.key === key)), ...report.topics.filter(t => !preferred.includes(t.key))];
  const selected = selectedKey ? topics.find(t => t.key === selectedKey) : topics.find(t => t.status !== "unavailable");
  const destination = selected && subjectLinks[selected.key];
  const sameEdition = destination?.startsWith("/rates-dollar") || (destination === "/cme-options" && report.report_id?.startsWith("gold_macro_daily:"));
  const [filter, setFilter] = useState("all");
  const factors = read?.factors ?? [];
  return <section className="reading-factor-layout" aria-label="研究主题阅读">
    <nav className="analysis-panel reading-factor-list" aria-label="因素索引">
      <strong className="reading-eyebrow">因素（{topics.length}）</strong>
      {topics.map((t, i) => <button key={t.key} type="button" aria-current={selected?.key === t.key ? "page" : undefined}
        onClick={() => onSelect(t.key)}><span><small>{String(i + 1).padStart(2, "0")}</small><small>{t.status === "unavailable" ? "资料暂缺" : roleNames[t.group]}</small></span>
        <b>{t.label}</b></button>)}
    </nav>
    <div className="reading-factor-main">{selected ? <article className="analysis-panel">
      <div className="reading-factor-dossier"><div><strong className="reading-eyebrow">{roleNames[selected.group]}</strong>
        <h2>{selected.label}</h2><p className="reading-factor-conclusion">{selected.judgment || "本版没有独立判断。"}</p>
        <small>同版报告 · {researchTime(selected.as_of)}</small>
        <ResearchRows rows={[["传导解释", selected.transmission || selected.sections[0]?.content], ["价格响应 / 验证", selected.response]]} />
        <div className="reading-dossier-links">{destination && <Link to={sameEdition ? reportEditionLink(destination, report.report_id) : destination}>{sameEdition ? "核对同版专题证据" : "查看独立观测"} →</Link>}
          <Link to={`/reports/${encodeURIComponent(report.report_id!)}`}>阅读同版研究报告 →</Link></div></div>
        <EditionEvidenceRead report={report}>{e => <FactorSnapshot evidence={e} topic={selected.key} facts={selected.facts}
          observed={allowObservations} end={report.trade_date ?? ""} />}</EditionEvidenceRead>
      </div>
      <details className="reading-disclosure"><summary>原始事实、竞争解释与下一验证</summary>
        <ResearchRows rows={[["观测事实", selected.facts], ["竞争解释", selected.alternatives], ["改判条件", selected.falsification], ["下一验证", selected.pending.join("；")]]} />
        {selected.basis === "report_excerpt" && selected.sections.map((s,i) => <p key={i}>{s.title} · {s.content}</p>)}</details>
    </article> : <p role="status" className="analysis-panel">所选报告主题暂缺，可从因素索引选择其他记录。</p>}
      {selected && (rateTopics.has(selected.key) || selected.key === "flows") && <EditionEvidenceDesk key={selected.key} report={report} funds={selected.key === "flows"} />}
      <section className="analysis-panel reading-factor-matrix"><header><h3>{read?.mode === "observation" ? "独立市场因素" : "工作台因素"}证据总表 · 方向筛选</h3>
        <button type="button" className="gold-text-button" onClick={() => onWorkbench()}>打开完整工作台因素 →</button></header>
        <div className="analysis-segment" role="group" aria-label="因素影响筛选">{["all", ...Object.keys(labels)].map(key => {
          const count = key === "all" ? factors.length : factors.filter(f => f.impact_label === key).length;
          return <button type="button" key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{key === "all" ? "全部" : labels[key as keyof typeof labels]}（{count}）</button>;
        })}</div>
        <table className="analysis-table reading-window-table"><thead><tr><th>因素</th><th>原始观测</th><th>对黄金的影响</th><th>下一验证</th></tr></thead>
          <tbody>{factors.filter(f => filter === "all" || f.impact_label === filter).map(f => {
            const fact = f.facts.find(x => x.kind !== "input_reference" && x.value != null);
            return <tr key={f.id}><th><button type="button" className="gold-text-button" onClick={() => onWorkbench(f.id)}>{f.label}</button></th>
              <td>{fact ? [fact.value, fact.unit, fact.observed_date].filter(v => v != null).join(" · ") : "—"}</td><td>{labels[f.impact_label]}</td><td>{f.next_verification || "待核验"}</td></tr>;
          })}</tbody></table>
        {!factors.some(f => filter === "all" || f.impact_label === filter) && <p>该筛选下没有已记录的因素。</p>}
      </section>
    </div>
  </section>;
}
