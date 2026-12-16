import type { EditionEvidence, EditionMetric } from "@/adapters/editionEvidence";
import { goldNumber } from "./GoldEvidenceMatrix";
import { goldSourceLabel } from "./goldPresentation";
import { IndexedPrices, WeeklyObservationPrices } from "./ResearchComparisonCharts";
import { ResearchMetrics, type ReadingReport } from "./ResearchReadingLayout";

const number = (n: number | null | undefined) => n == null ? "—" : goldNumber(n);
const signed = (n: number) => new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero", maximumFractionDigits: 3 }).format(n);
const delta = (n: number | undefined, unit: string) => n == null ? "—" : unit === "%" ? signed(n * 100) + " bp" : signed(n) + " " + (unit === "index" ? "点" : unit);
const find = (e: EditionEvidence, key: string) => e.metrics.find(m => m.key === key);

export function EditionDayReadings({ evidence, report }: { evidence: EditionEvidence; report: ReadingReport }) {
  const gold = find(evidence, "XAUUSD_DAILY"), real = find(evidence, "REAL10Y"), dxy = find(evidence, "DXY");
  const reclaim = report.key_levels.find(row => row.role === "reclaim" && typeof row.price === "number");
  return <ResearchMetrics label="报告当时的五项读数" items={[
    { label: "报告内金价（XAUUSD）", value: number(gold?.value), note: gold?.endDate ? gold.endDate + " · 日线代理收盘" : "本版无合格现货收盘" },
    { label: "较前收盘价差", value: delta(gold?.day?.change, "USD"), note: gold?.day ? number(gold.day.value) + " → " + number(gold.value) : "本版缺少可比前收" },
    { label: "首要待收复位", value: number(reclaim?.price as number | undefined), note: reclaim ? "报告原现货结构 · USD/oz" : "本版未确认现货收复位" },
    { label: "10Y 实际利率", value: real?.value == null ? "—" : number(real.value) + "%", note: (real?.endDate?.slice(5) ?? "日期缺失") + " · 日 " + delta(real?.day?.change, "%") + " · 周 " + delta(real?.week?.change, "%") },
    { label: "美元指数 DXY", value: number(dxy?.value), note: [dxy?.endDate, goldSourceLabel(dxy?.source)].filter(Boolean).join(" · ") },
  ]} />;
}

export function EditionWeekReading({ evidence, allowObservations }: { evidence: EditionEvidence; allowObservations: boolean }) {
  const real = find(evidence, "REAL10Y"), usd = find(evidence, "DXY_DAILY_PROXY"), gold = find(evidence, "XAUUSD_DAILY");
  const start = real?.week?.date, end = real?.endDate;
  const match = (m: EditionMetric | undefined) => m?.week && m.week.date === start && m.endDate === end ? m.week : null;
  const g = match(gold), d = match(usd);
  return <div className="analysis-grid reading-week">
    <article className="analysis-panel"><header><h3>一周背景 · 跨资产关键变化</h3><small>报告留存端点</small></header>
      <table className="analysis-table"><thead><tr><th>指标</th><th>{start && end ? start.slice(5) + " → " + end.slice(5) : "比较区间待核验"}</th><th>变化</th></tr></thead><tbody>
        {([["黄金日收盘", gold], ["10Y 实际利率", real], ["10Y 名义收益率", find(evidence, "US10Y")], ["DXY 日收", usd]] as const).map(([label, m]) => {
          const anchor = match(m);
          return <tr key={label}><th scope="row">{label}</th><td>{anchor ? number(anchor.value) + " → " + number(m?.value) : "同窗端点不足"}</td><td>{delta(anchor?.change, m?.unit ?? "")}</td></tr>;
        })}
      </tbody></table>
    </article>
    <article className="analysis-panel"><header><h3>黄金与美元共同观察日走势（基期 100）</h3></header>
      {g && d && start && end ? <IndexedPrices rows={[{ date: start, XAUUSD: g.value, DXY: d.value }, { date: end, XAUUSD: gold?.value, DXY: usd?.value }]} /> :
        allowObservations && start && end ? <WeeklyObservationPrices start={start} end={end} /> : <p className="reading-chart-empty">本版缺少同窗金价与美元的起止读数。</p>}
    </article>
  </div>;
}

export function EditionWindowMatrix({ evidence }: { evidence: EditionEvidence }) {
  const gold = find(evidence, "XAUUSD_DAILY"), usd = find(evidence, "DXY_DAILY_PROXY"), real = find(evidence, "REAL10Y");
  return <table className="analysis-table reading-window-table"><thead><tr>{["共同窗口", "黄金日收", "10Y 实际", "美元日收", "传导诊断"].map(x => <th key={x}>{x}</th>)}</tr></thead><tbody>
    {(["day", "week"] as const).map(period => {
      const base = real?.[period];
      const aligned = (m?: EditionMetric) => base && m?.[period]?.date === base.date && m.endDate === real?.endDate ? m[period] : null;
      const goldPair = aligned(gold), usdPair = aligned(usd);
      return <tr key={period}><th scope="row">{period === "day" ? "最近一日" : "近一周"}{base && <small>{base.date.slice(5)} → {real?.endDate?.slice(5)}</small>}</th>
        <td>{delta(goldPair?.change, "USD/oz")}</td><td>{delta(base?.change, "%")}</td><td>{delta(usdPair?.change, "index")}</td>
        <td>{period === "day" && evidence.jointResponse?.start === base?.date && evidence.jointResponse?.end === real?.endDate && evidence.jointResponse
          ? evidence.jointResponse.label : goldPair && usdPair ? "未保存该窗裁决" : "同窗端点不足"}</td></tr>;
    })}
    <tr><th scope="row">月内区间</th><td>—</td><td>—</td><td>—</td><td>本版未提供月度比较</td></tr>
  </tbody><caption>黄金与 DXY 列为日收盘价差。本版联合传导裁决另用广义美元及实际利率。</caption></table>;
}
