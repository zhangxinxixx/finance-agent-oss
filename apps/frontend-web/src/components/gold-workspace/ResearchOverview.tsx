import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { legacyGoldImpact } from "@/components/shared/goldImpactPresentation";
import type { GoldFact, GoldWorkspace } from "@/types/gold-workspace";
import type { ResearchWorkbench } from "@/types/research-workbench";
import { useEditionEvidence } from "./EditionEvidenceRead";
import { EditionDayReadings, EditionWeekReading, EditionWindowMatrix } from "./EditionWindowReading";
import { biasPresentation, goldSourceLabel, researchTime } from "./goldPresentation";
import {
  ReadingHeading,
  reportTopic,
  ResearchMetrics,
  ResearchRows,
  ResearchTake,
} from "./ResearchReadingLayout";

function fmtSpot(val: number | null | undefined, digits = 2, suffix = ""): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  const str = val.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return suffix ? `${str}${suffix}` : str;
}

function plain(value: string | null | undefined): string {
  return (value ?? "").replace(/\*\*/g, "").replace(/\s+/g, " ").trim();
}

function quoteNote(fact: Pick<GoldFact, "observed_at" | "status" | "change" | "change_unit" | "source" | "impact">, isSpot = false): ReactNode {
  const time = fact.observed_at ? researchTime(fact.observed_at) : "时间未提供";
  const quality = fact.status === "stale" ? "已过期" : fact.status === "unverified" ? "未核验" : "";
  let change = "";
  if (typeof fact.change === "number" && Number.isFinite(fact.change)) {
    const sign = fact.change > 0 ? "+" : "";
    const unit = fact.change_unit === "tonnes" ? "吨" : fact.change_unit === "contracts" ? "张" : fact.change_unit || "";
    const num = unit === "张" ? Math.round(fact.change).toLocaleString("en-US") : Number(fact.change.toFixed(2)).toString();
    change = unit === "%" ? `${sign}${num}%` : `${sign}${num}${unit ? ` ${unit}` : ""}`;
  }
  const deltaTone = isSpot
    ? (typeof fact.change === "number" && fact.change > 0 ? "up" : typeof fact.change === "number" && fact.change < 0 ? "down" : undefined)
    : (fact.status === "stale" || fact.status === "unverified" ? undefined : legacyGoldImpact(fact.impact, false, fact.status).tone);
  const source = fact.source ? goldSourceLabel(fact.source) : "";
  const parts: ReactNode[] = [time];
  if (quality) parts.push(<span key="q" className="analysis-metric-delta" data-tone="warn">{quality}</span>);
  if (change) parts.push(<span key="c" className="analysis-metric-delta" data-tone={deltaTone}>{change}</span>);
  if (source) parts.push(source);
  return parts.map((part, idx) => (
    <span key={idx}>{idx > 0 ? " · " : ""}{part}</span>
  ));
}

const quoteSpecs = [
  ["REAL10Y", "10Y 实际利率", "%", 2],
  ["US10Y", "10Y 名义利率", "%", 2],
  ["DXY", "美元指数 DXY", "", 2],
  ["GLD_HOLDINGS", "SPDR GLD 持金", " 吨", 2],
  ["COT_GOLD_NET", "CFTC 基金净持仓", " 张", 0],
] as const;

function observationQuotes(source: { price?: GoldFact | null; factors?: GoldFact[] | null } | null | undefined) {
  if (!source) return [];
  const items: { label: string; value: string; note: ReactNode; tone?: "gold" | "up" | "down" | "warn" | "neutral"; stale?: boolean }[] = [];
  const price = source.price;
  if (typeof price?.value === "number" && Number.isFinite(price.value)) {
    items.push({
      label: "黄金现货（美元/盎司）",
      value: fmtSpot(price.value, 2),
      note: quoteNote(price, true),
      tone: "gold",
      stale: price.status === "stale" || price.status === "unverified",
    });
  }
  for (const [key, label, suffix, digits] of quoteSpecs) {
    const fact = source.factors?.find(row => row.key === key);
    if (typeof fact?.value !== "number" || !Number.isFinite(fact.value)) continue;
    items.push({
      label,
      value: fmtSpot(fact.value, digits, suffix),
      note: quoteNote(fact),
      stale: fact.status === "stale" || fact.status === "unverified",
    });
  }
  return items;
}

const driverKeys = ["real_rates", "dollar", "treasury_turn", "curve_policy", "gold_response", "flows", "credit", "liquidity", "oil", "options", "observation", "calendar", "risks"] as const;
const driverLabels: Record<string, string> = {
  real_rates: "实际利率", dollar: "美元", treasury_turn: "美债拐点", curve_policy: "曲线与政策",
  gold_response: "金价响应", flows: "配置与仓位", credit: "信用与流动性", liquidity: "流动性",
  oil: "能源传导", options: "期权与持仓", observation: "已核验时点", calendar: "事件日历", risks: "风险",
};

export function ResearchOverview({ workspace, read, observations, stale, navigateTo, longTerm, onPeriodChange, children }: {
  workspace: GoldWorkspace | null; read: ResearchWorkbench | null; observations: GoldWorkspace | null;
  stale: boolean; children?: ReactNode; longTerm: boolean; onPeriodChange: (long: boolean) => void; navigateTo: (anchor: string) => void;
}) {
  const report = workspace?.research;
  const summary = report && read?.mode === "observation" ? null : read?.sections.summary;
  const topic = (key: string) => reportTopic(report, key);
  const { evidence, notice, loading } = useEditionEvidence(report);
  const long = report?.horizons.long_term;
  const week = Boolean(!read?.delivery && longTerm && long && long.status !== "unavailable");
  const judgment = week ? long?.summary : report?.summary || summary?.title;
  const next = summary?.next_verification || topic("state")?.falsification || topic("risks")?.falsification || topic("gold_response")?.falsification || topic("levels")?.falsification;
  const shownNext = plain(week ? topic("real_rates")?.falsification || long?.note : next);
  const bid = biasPresentation(report?.bias ?? null);
  const commentary = observations?.market_commentary;
  const spotRoles: Record<string, string> = { support: "支撑", resistance: "阻力", reclaim: "收复", trigger: "触发", invalidation: "失效" };
  const spotLevels = report?.key_levels.filter(row => typeof row.price === "number").map(row =>
    [spotRoles[String(row.role)], row.price].filter(value => value != null).join(" "));
  const levelFacts = topic("levels")?.facts;
  const gcFacts = levelFacts?.split(/(?<=[。！？\n])/u).filter(sentence => /\bGC\b|期货/.test(sentence)).join("").trim();
  const quotes = observationQuotes(observations);
  const seen = new Set([plain(judgment), shownNext]);
  const driverRows: [string, string][] = [];
  if (report) {
    for (const key of driverKeys) {
      const item = topic(key);
      const text = plain(key === "calendar" ? item?.facts || item?.judgment : item?.judgment);
      if (!text || seen.has(text)) continue;
      seen.add(text);
      driverRows.push([item?.label || driverLabels[key] || key, text]);
    }
  }
  const attribution = ([
    ["传导机制", summary?.mechanism],
    ["反向证据", summary?.counterevidence],
    ["本版变化", topic("market_evolution")?.facts || summary?.change],
    ["金价响应", topic("gold_response")?.response],
    ["证据缺口", summary?.gap || topic("gold_response")?.pending?.join("；")],
  ] as [string, string | null | undefined][]).flatMap(([label, value]) => {
    const text = plain(value);
    if (!text || seen.has(text)) return [];
    seen.add(text);
    return [[label, text] as [string, string]];
  });
  const priceRows: [string, string][] = [];
  if (spotLevels?.length) priceRows.push(["XAUUSD 现货", `${spotLevels.join(" / ")} 美元/盎司`]);
  if (gcFacts) priceRows.push(["GC 期货", gcFacts]);
  const spotGap = Boolean(report && !week && !spotLevels?.length && !evidence && !loading);

  return <div className="analysis-view" id="research-overview">
    {report && <div className="analysis-toolbar"><div className="reading-period"><strong className="reading-eyebrow">研究期限</strong>
      {!read?.delivery && <div className="analysis-segment" role="group" aria-label="研究期限">
        <button type="button" aria-pressed={!week} onClick={() => onPeriodChange(false)}>当日研究</button>
        <button type="button" aria-pressed={week} disabled={!long || long.status === "unavailable"} onClick={() => onPeriodChange(true)}>一周背景</button>
      </div>}</div>
      <div className="reading-flags">
        {report.as_of && <span data-tone="info">研究截止 · {researchTime(report.as_of)}</span>}
        <span data-tone={bid.tone}>研究偏向 · {bid.label}</span>
        {evidence?.jointResponse?.label && <span data-tone="warn">日度传导 · {evidence.jointResponse.label}</span>}
        <span data-tone="info">观察窗 · {week ? long?.horizon : report.horizons.short_term.horizon}</span>
        {report.report_id && <Link className="gold-text-button" to={`/reports/${encodeURIComponent(report.report_id)}`}>同版研究报告 →</Link>}
      </div>
    </div>}
    <ResearchTake
      title={week ? "周度背景" : "本版判断"}
      text={judgment || "本版暂无综合判断。"}
      next={week ? topic("real_rates")?.falsification || long?.note : next}
      bias={report?.bias}
    />
    {quotes.length > 0 && <section aria-label="独立行情">
      <p className="analysis-caption">独立行情 · 按各项观测时间展示</p>
      <ResearchMetrics label="独立行情" items={quotes} />
    </section>}
    {commentary?.headline && <article className="analysis-panel" aria-label="独立情报">
      <header><h3>市场快讯</h3><small>{researchTime(commentary.as_of)}</small></header>
      <p>{commentary.headline}</p>
      <Link to="/event-flow?tab=live">查看快讯 →</Link>
    </article>}
    {stale && <small className="analysis-caption" role="status">上次读数，等待重新核验</small>}
    {driverRows.length > 0 && <section className="analysis-panel" aria-label="本版驱动">
      <header><h3>本版驱动</h3><small>{report?.as_of ? researchTime(report.as_of) : "同版原文"}</small></header>
      <ResearchRows rows={driverRows} />
      <footer><button type="button" className="gold-text-button" onClick={() => navigateTo("research-causal-chain")}>查看影响因素 →</button></footer>
    </section>}
    {report && evidence ? (week ? <EditionWeekReading evidence={evidence} allowObservations={Boolean(observations)} /> :
      <EditionDayReadings evidence={evidence} report={report} />) : report && notice ? <div className={loading ? week ? "reading-week-loading" : "reading-kpis-loading" : undefined}>{notice}</div> : null}
    {report && !week && priceRows.length > 0 && <section className="analysis-panel research-price-structure" aria-label="本版价格结构">
      <header><h3>本版价格结构</h3><small>{researchTime(report.as_of)}</small></header>
      <ResearchRows rows={priceRows} />
      <footer><button type="button" className="gold-text-button" onClick={() => navigateTo("gold-levels")}>查看价位与失效条件 →</button>
        {report.report_id?.startsWith("gold_macro_daily:") && <Link to={reportEditionLink("/cme-options", report.report_id)}>核对本版 CME 快照 →</Link>}</footer>
    </section>}
    {spotGap && <p className="analysis-caption" role="status">本版未登记现货结构位。</p>}
    {children}
    {(evidence || attribution.length > 0) && <>
      <ReadingHeading section="同版对照" title={attribution.length && evidence ? "主导归因与多窗口对照" : evidence ? "多窗口传导" : "主导归因"} note="同版已保存的对照" />
      {attribution.length > 0 && <article className="analysis-panel"><h3>主导因素与待核对照</h3><ResearchRows rows={attribution} /></article>}
      {evidence && <article className="analysis-panel"><h3>多窗口传导对照（共同观察日）</h3>
        <EditionWindowMatrix evidence={evidence} />
        <footer><button type="button" className="gold-text-button" onClick={() => navigateTo("research-explanation")}>进入背离诊断 →</button>
          <Link to={reportEditionLink("/rates-dollar?section=transmission", report?.report_id)}>利率拆解 →</Link></footer>
      </article>}
    </>}
  </div>;
}
