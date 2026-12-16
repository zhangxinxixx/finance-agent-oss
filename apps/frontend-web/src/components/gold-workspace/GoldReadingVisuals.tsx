import { useState } from "react";
import { AnalysisChartEmpty, AnalysisChartFrame, ChartPoint, scaleLinear, visualDomain } from "@/components/charts/AnalysisChart";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import type { GoldFact, GoldWorkspace } from "@/types/gold-workspace";
import { factChange, goldNumber } from "./GoldEvidenceMatrix";

const changeUnit = (unit: string) => ({ bp: "基点", index: "点", tonnes: "吨", contracts: "手", B: "十亿美元", "USD/bbl": "美元/桶", percent: "%", percentage_points: "百分点" }[unit] ?? unit);
const observationDate = (value: string) => value.slice(0, 10);

/** A cohort shares its unit, observation timestamp and comparison window. Never join missing history. */
export function changeCohorts(factors: GoldFact[]) {
  const groups = new Map<string, GoldFact[]>();
  for (const fact of factors) {
    if (fact.value === null || fact.change === null || !Number.isFinite(fact.change) || !fact.change_unit || !fact.source || !fact.observed_at
      || !["1d", "1w"].includes(fact.change_window ?? "") || ["unavailable", "unverified"].includes(fact.status)) continue;
    const key = JSON.stringify([fact.change_unit, fact.change_window, fact.observed_at]);
    groups.set(key, [...(groups.get(key) ?? []), fact]);
  }
  return [...groups.entries()].sort(([, left], [, right]) => right.length - left.length);
}

export function GoldReadingChangeChart({ factors, reviewOnly, onInspect }: { factors: GoldFact[]; reviewOnly: boolean; onInspect: (key: string) => void }) {
  const cohorts = changeCohorts(factors);
  const [selection, setSelection] = useState("");
  const selected = cohorts.find(([key]) => key === selection) ?? cohorts[0];
  const rows = selected?.[1] ?? [];
  const extent = Math.max(...rows.map(row => Math.abs(row.change!)), 1);
  const domain = [-extent, extent] as const;
  const x = (value: number) => scaleLinear(value, domain, [212, 600]);
  const height = rows.length * 46 + 44;
  const stale = reviewOnly || rows.some(row => row.status === "stale");
  return <AnalysisChartFrame className="gold-reading-change-chart" compact title="指标变化"
    subtitle="柱色表示指标升降，黄金影响见下方标注。"
    status={<FAStatusPill tone={!rows.length || stale ? "warn" : "info"}>{!rows.length ? "数据不足" : stale ? "历史／快照观测" : "最近披露"}</FAStatusPill>}
    controls={cohorts.length ? <label className="gold-reading-chart-select">比较口径 <select value={selected?.[0]} onChange={event => setSelection(event.target.value)}>
      {cohorts.map(([key, group]) => <option key={key} value={key}>{group[0].change_window === "1d" ? "日变动" : "周变动"} · {changeUnit(group[0].change_unit)} · {observationDate(group[0].observed_at!)}</option>)}
    </select></label> : undefined}
    legend={rows.length ? [{ label: "指标上升", color: "var(--up)" }, { label: "指标下降", color: "var(--down)" }, { label: "持平", color: "var(--fa-text-muted)" }] : undefined}>
    {rows.length ? <svg viewBox={`0 0 720 ${height}`} className="gold-reading-svg" role="group" aria-label="指标变化条形图">
      <line x1={x(0)} x2={x(0)} y1="12" y2={height - 28} className="gold-reading-zero-line" />
      {rows.map((row, index) => {
        const change = row.change!;
        const tone = change > 0 ? "up" : change < 0 ? "down" : "dim";
        const y = index * 46 + 24;
        return <ChartPoint key={row.key} label={`${row.label}：${factChange(row)}；${row.observed_at}；${stale ? "历史或快照观测，不确认当前影响" : "最近披露"}`} onInspect={() => onInspect(row.key)}>
          <text x="8" y={y + 4} className="gold-reading-axis-label">{row.label}</text>
          <line x1="212" x2="600" y1={y} y2={y} className="gold-reading-chart-guide" />
          {change === 0 ? <circle cx={x(0)} cy={y} r="4" fill="var(--fa-text-muted)" />
            : <rect x={Math.min(x(0), x(change))} y={y - 8} width={Math.abs(x(change) - x(0))} height="16" rx="3" fill={`var(--${tone})`} />}
          <text x="620" y={y + 4} className={`gold-reading-chart-value gold-tone--${tone}`}>{change > 0 ? "+" : ""}{goldNumber(change)}</text>
        </ChartPoint>;
      })}
      {[-extent, 0, extent].map(value => <text key={value} x={x(value)} y={height - 5} textAnchor="middle" className="gold-reading-axis-tick">{goldNumber(value)} {changeUnit(rows[0].change_unit)}</text>)}
    </svg> : <AnalysisChartEmpty message="没有同口径的可比变化，暂不绘图。" />}
  </AnalysisChartFrame>;
}

export function cmeRoleTone(role: string) {
  if (["primary_support", "secondary_support", "support"].includes(role)) return "up";
  if (["primary_resistance", "secondary_resistance", "resistance"].includes(role)) return "down";
  if (["gamma_flip", "invalidation", "trigger"].includes(role)) return "warn";
  return "info";
}

export function sortCmeLevels(levels: GoldWorkspace["cme_structure"]["levels"]) {
  const price = (level: typeof levels[number]) => level.price ?? level.upper ?? level.lower ?? -Infinity;
  return [...levels].sort((left, right) => price(right) - price(left));
}

export function cmeExpiryLabel(expiry: string | null) {
  if (expiry === "aggregate") return "多到期月合并";
  if (!expiry) return "到期月未提供";
  const match = /^(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2}|\d{4})$/i.exec(expiry);
  if (!match) return `到期标签：${expiry}`;
  const months = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
  return `到期月：${match[2].length === 2 ? `20${match[2]}` : match[2]}年${months.indexOf(match[1].toUpperCase()) + 1}月`;
}

export function GoldReadingCmeMap({ levels, tradeDate }: { levels: GoldWorkspace["cme_structure"]["levels"]; tradeDate: string | null }) {
  const [low, high] = visualDomain(levels.flatMap(level => [level.price, level.lower, level.upper]));
  const x = (value: number) => scaleLinear(value, [low, high], [170, 410]);
  const height = levels.length * 48 + 46;
  return <svg viewBox={`0 0 560 ${height}`} className="gold-reading-svg" role="group" aria-label="GC结构价位分布图">
    {[low, high].map(value => <g key={value}><line x1={x(value)} x2={x(value)} y1="8" y2={height - 32} className="gold-reading-chart-guide" />
      <text x={x(value)} y={height - 8} textAnchor="middle" className="gold-reading-axis-tick">{goldNumber(value)}</text></g>)}
    {sortCmeLevels(levels).map((level, index) => {
      const tone = cmeRoleTone(level.role);
      const y = index * 48 + 24;
      const price = level.price !== null ? goldNumber(level.price) : `${goldNumber(level.lower)}—${goldNumber(level.upper)}`;
      return <ChartPoint key={index} label={`${level.label}，${price}美元/盎司，${cmeExpiryLabel(level.expiry)}；公报交易日：${tradeDate ?? "未提供"}；${level.meaning}`}>
        <text x="4" y={y - 3} className={`gold-reading-axis-label gold-tone--${tone}`}>{level.label}</text>
        <text x="4" y={y + 13} className="gold-reading-axis-tick">{cmeExpiryLabel(level.expiry)}</text>
        <line x1="170" x2="410" y1={y} y2={y} className="gold-reading-chart-guide" />
        {level.price !== null ? <circle cx={x(level.price)} cy={y} r="6" fill={`var(--${tone})`} />
          : level.lower !== null && level.upper !== null ? <rect x={x(level.lower)} y={y - 7} width={Math.max(x(level.upper) - x(level.lower), 2)} height="14" rx="3" fill={`var(--${tone})`} /> : null}
        <text x="426" y={y + 4} className="gold-reading-chart-value">{price}</text>
      </ChartPoint>;
    })}
  </svg>;
}
