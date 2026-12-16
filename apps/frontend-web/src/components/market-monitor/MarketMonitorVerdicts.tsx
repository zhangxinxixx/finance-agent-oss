import type { ReactNode } from "react";
import { FACard } from "@/components/shared/FACard";
import type { FAStatusTone } from "@/components/shared/FAStatusPill";
import type { Jin10CalendarEvent } from "@/hooks/useJin10Calendar";
import { compareCalendarEventTime, formatCalendarEventTime } from "@/lib/calendarEventTime";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { findMetric, formatMetricValue, marketMonitorMetricLabel, marketMonitorUnitLabel } from "./format";
import { HEATMAP_GROUPS } from "./heatmapModel";
import {
  changeDirection,
  crossAssetComparisonGate,
  formatSignedChange,
  isDisplayable,
  isVerifiedCurrent,
  metricChangeUnit,
  sampleWindow,
  shortDate,
  type ChangeDirection,
} from "./marketMonitorQuality";

function metricFact(metric: MarketMonitorMetric | undefined, fallbackLabel: string): string {
  if (!isDisplayable(metric)) return `${fallbackLabel} 暂无观测`;
  const unit = marketMonitorUnitLabel(metric.unit);
  const unitText = unit === "单位未提供" || unit === "单位待确认" ? "" : unit === "%" ? "%" : ` ${unit}`;
  return `${fallbackLabel} ${formatMetricValue(metric.latest_value, 3)}${unitText}（${shortDate(metric.latest_date)}）`;
}

function changeFact(metric: MarketMonitorMetric | undefined): string {
  if (!isDisplayable(metric)) return "—";
  const direction = changeDirection(metric.one_week_change);
  if (direction === "missing") return "周变化未提供";
  const unit = metricChangeUnit(metric);
  return `1W ${formatSignedChange(metric.one_week_change)}${unit ? ` ${unit}` : ""}`;
}

const DIRECTION_ARROW: Record<ChangeDirection, string> = { up: "▲", down: "▼", flat: "—", missing: "—" };
const DIRECTION_COLOR: Record<ChangeDirection, string> = {
  up: "var(--up)",
  down: "var(--down)",
  flat: "var(--fg-4)",
  missing: "var(--fg-5)",
};

const OVERVIEW_KEYS: Array<[string, string]> = [
  ["XAUUSD", "黄金"],
  ["DXY", "美元"],
  ["REAL_10Y", "实际利率"],
  ["US10Y", "名义利率"],
];

/** 总览顶部结论：只陈述事实与核验状态，不生成方向性建议。 */
export function OverviewVerdict({
  metrics,
  context,
  isRefreshing = false,
}: {
  metrics: MarketMonitorMetric[];
  context: ReactNode;
  isRefreshing?: boolean;
}) {
  const keyMetrics = OVERVIEW_KEYS.map(([key, label]) => ({ key, label, metric: findMetric(metrics, key) }));
  const displayable = keyMetrics.filter((item) => isDisplayable(item.metric)).map((item) => item.metric as MarketMonitorMetric);
  const verified = displayable.filter(isVerifiedCurrent);
  const window = sampleWindow(displayable);
  const missing = keyMetrics.filter((item) => !isDisplayable(item.metric)).map((item) => item.label);

  let headline: string;
  if (displayable.length === 0) {
    headline = "关键指标暂无观测，市场方向无法判断";
  } else if (missing.length > 0) {
    headline = `关键指标缺 ${missing.join("、")}，当前方向尚未核验`;
  } else if (!window.sameDay) {
    headline = window.earliest === null
      ? `关键指标${window.text}，当前方向尚未核验`
      : `关键指标观测日不一致（${window.text}），当前方向尚未核验`;
  } else if (verified.length < displayable.length) {
    headline = `关键指标同日观测（${window.text}），其中 ${displayable.length - verified.length} 项待核验`;
  } else {
    headline = `4 项关键指标同日观测（${window.text}），可对照阅读`;
  }

  return (
    <section className="market-monitor-overview-hero" data-testid="overview-verdict">
      <div className="min-w-0">
        <div className="market-monitor-overview-kicker">市场总览 · 核心结论</div>
        <div className="market-monitor-overview-title">{headline}</div>
        <div className="market-monitor-overview-summary">
          {keyMetrics.map((item) => metricFact(item.metric, item.label)).join(" · ")}
          {isRefreshing ? " · 当前刷新尚未完成，以上为上次读取结果" : ""}
        </div>
      </div>
      <div className="market-monitor-overview-context">
        <div className="market-monitor-overview-context-title">阅读边界</div>
        <p>观测状态不等于实时或交易资格。比较前请核对来源、日期和变化窗口。</p>
        <div className="market-monitor-overview-meta">{context}</div>
      </div>
    </section>
  );
}

/** 定价链只列示分项变化；观测日期不能替代实际比较区间。 */
export function PricingChainVerdict({ metrics }: { metrics: MarketMonitorMetric[] }) {
  const rows: Array<[string, string]> = [
    ["REAL_10Y", "10年实际利率"],
    ["DXY", "美元指数"],
    ["T10YIE", "10年通胀预期"],
    ["XAUUSD", "现货黄金"],
  ];
  const items = rows.map(([key, label]) => ({ key, label, metric: findMetric(metrics, key) }));
  const displayable = items.filter((item) => isDisplayable(item.metric)).map((item) => item.metric as MarketMonitorMetric);
  const window = sampleWindow(displayable);
  const dir = (key: string) => changeDirection(findMetric(metrics, key)?.one_week_change ?? null);
  const gold = dir("XAUUSD");
  const comparisonGate = crossAssetComparisonGate(items.map((item) => item.metric));
  const allVerified = items.every((item) => isVerifiedCurrent(item.metric));
  const missingChangeCore = items
    .filter((item) => ["REAL_10Y", "DXY", "XAUUSD"].includes(item.key))
    .filter((item) => changeDirection(item.metric?.one_week_change ?? null) === "missing")
    .map((item) => item.label);

  let conclusion: string;
  let tone: FAStatusTone = "warn";
  const missingCore = items.filter((item) => ["REAL_10Y", "DXY", "XAUUSD"].includes(item.key) && !isDisplayable(item.metric));
  if (missingCore.length > 0) {
    conclusion = `待验证：缺少 ${missingCore.map((item) => item.label).join("、")} 的有效观测，传导解释暂不成立。`;
  } else if (!window.sameDay) {
    conclusion = window.earliest === null
      ? `观察事实：各指标${window.text}，利率、美元与黄金是否同向/背离暂不能核验。`
      : `观察事实：各指标观测日不同（${window.text}），利率、美元与黄金是否同向/背离需核验完整比较区间。`;
  } else if (!allVerified) {
    conclusion = "部分指标未通过核验（近期值/待核验），仅列示观察，不据此判断传导。";
  } else if (gold === "missing") {
    conclusion = "黄金周变化未提供，无法判断利率、美元与黄金是否背离。";
    tone = "info";
  } else if (missingChangeCore.length > 0) {
    conclusion = `周变化未提供：${missingChangeCore.join("、")}，无法判断利率、美元与黄金是否背离。`;
  } else {
    conclusion = comparisonGate.reason === "unit-unknown"
      ? "变化单位待核验，且实际比较区间未提供；仅列示分项变化，不判断同向、背离或传导。"
      : "实际比较区间未提供，观测日期相同也不能证明窗口一致；仅列示分项变化，不判断同向、背离或传导。";
  }

  return (
    <FACard title="定价链核心结论" eyebrow="分项观测 · 比较窗口未核验" accent={tone === "info" ? "info" : "warn"} density="compact" bodyClassName="space-y-2">
      <p data-testid="pricing-chain-verdict" className="text-[12px] font-semibold leading-5 text-[var(--fg-1)]">{conclusion}</p>
      <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-4">
        {items.map((item) => {
          const direction = changeDirection(item.metric?.one_week_change ?? null);
          return (
            <div key={item.key} className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2">
              <div className="text-[11.5px] font-semibold text-[var(--ink-muted)]">{item.label}</div>
              <div className="fa-num text-[14px] font-semibold text-[var(--ink-1)]">
                {isDisplayable(item.metric) ? formatMetricValue(item.metric.latest_value, 3) : "—"}
                <small className="ml-1.5 text-[11px] font-normal text-[var(--ink-muted)]">{shortDate(item.metric?.latest_date)}</small>
              </div>
              <div className="fa-num text-[11.5px]" style={{ color: DIRECTION_COLOR[direction] }}>
                {DIRECTION_ARROW[direction]} {changeFact(item.metric)}
              </div>
            </div>
          );
        })}
      </div>
      <p className="text-[11.5px] leading-5 text-[var(--ink-muted)]">
        改判条件：比较周期、实际起止区间与变化字段均经后端核验后，才评估同向或背离；观测日期相同不足以确认可比，缺失或过期时只保留分项事实。
      </p>
    </FACard>
  );
}

/** 跨资产：按组汇总已核验、同窗口的方向计数；不做跨单位幅度比较。 */
export function CrossAssetVerdict({ metrics }: { metrics: MarketMonitorMetric[] }) {
  const groups = HEATMAP_GROUPS.map((group) => {
    const verified = group.cells
      .map((cell) => findMetric(metrics, cell.key))
      .filter(isVerifiedCurrent);
    const dirs = verified.map((metric) => changeDirection(metric.one_week_change));
    return {
      group,
      up: dirs.filter((item) => item === "up").length,
      down: dirs.filter((item) => item === "down").length,
      flat: dirs.filter((item) => item === "flat").length,
      unknown: group.cells.length - dirs.filter((item) => item !== "missing").length,
    };
  });
  const comparisonMetrics = HEATMAP_GROUPS.flatMap((group) => group.cells.map((cell) => findMetric(metrics, cell.key)));
  const comparisonGate = crossAssetComparisonGate(comparisonMetrics);
  const attention = metrics.filter((metric) => isDisplayable(metric) && metric.status !== "ok");
  const opposing = groups.filter((item) => item.up > 0 && item.down > 0).map((item) => item.group.title);
  const verifiedChangeCount = groups.reduce((total, item) => total + item.up + item.down + item.flat, 0);
  const hasComparableChanges = verifiedChangeCount > 0;
  let conclusion: string;
  if (!comparisonGate.ready) {
    switch (comparisonGate.reason) {
      case "no-data":
        conclusion = "当前没有足够的已核验变化数据，暂不形成跨资产方向结论。";
        break;
      case "date-unavailable":
        conclusion = `观测日期${comparisonGate.observation.text}，实际比较区间未提供，暂不形成跨资产方向结论；以下仅列示分项变化。`;
        break;
      case "date-mismatch":
        conclusion = `观测日期未对齐（${comparisonGate.observation.text}），且实际比较区间未提供，暂不形成跨资产方向结论；以下仅列示分项变化。`;
        break;
      case "change-unverified":
        conclusion = "存在缺失或未通过核验的变化字段，暂不形成跨资产方向结论；以下仅列示分项变化。";
        break;
      case "no-direction":
        conclusion = "已核验变化均为零，缺少可比较的方向证据，暂不形成跨资产方向结论；以下仅列示分项变化。";
        break;
      case "unit-unknown":
        conclusion = "存在单位待核验的变化，暂不形成跨资产方向结论；以下仅列示分项变化。";
        break;
      case "period-missing":
      default:
        conclusion = "实际比较区间未提供，无法确认是否为同一比较周期，暂不形成跨资产方向结论；以下仅列示分项变化。";
        break;
    }
  } else if (!hasComparableChanges) {
    conclusion = "当前没有足够的已核验变化数据，暂不形成跨资产方向结论。";
  } else if (opposing.length > 0) {
    conclusion = `${opposing.join("、")} 内部出现相反方向的同窗口已核验变化；这只是观察，不等于统计相关或因果。`;
  } else {
    conclusion = "各分组内同窗口已核验的变化方向未出现相互矛盾；这只是观察，不等于统计相关或因果。";
  }

  return (
    <FACard title="跨资产观察结论" eyebrow={comparisonGate.ready ? "同窗口·已核验变化方向" : "窗口未核验·分项变化"} accent={hasComparableChanges && comparisonGate.ready ? "info" : "warn"} density="compact" bodyClassName="space-y-2">
      <p data-testid="cross-asset-verdict" className="text-[12px] font-semibold leading-5 text-[var(--fg-1)]">
        {conclusion}
      </p>
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
        {groups.map((item) => (
          <div key={item.group.key} className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2">
            <div className="text-[11.5px] font-semibold text-[var(--ink-muted)]">{item.group.title}</div>
            <div className="fa-num text-[12px] text-[var(--ink-2)]">
              <span style={{ color: "var(--up)" }}>▲{item.up}</span>{" "}
              <span style={{ color: "var(--down)" }}>▼{item.down}</span>{" "}
              <span className="text-[var(--ink-muted)]">—{item.flat + item.unknown}</span>
            </div>
          </div>
        ))}
      </div>
      {attention.length > 0 ? (
        <div className="space-y-1" data-testid="cross-asset-attention">
          <div className="text-[11.5px] font-semibold text-[var(--warn)]">需复核（有值但未通过核验，{attention.length} 项）</div>
          <ul className="grid gap-1 sm:grid-cols-2">
            {attention.slice(0, 6).map((metric) => (
              <li key={metric.key} className="fa-num text-[11.5px] text-[var(--ink-3)]">
                {metricFact(metric, marketMonitorMetricLabel(metric.key, metric.label))} · {changeFact(metric)} ·{" "}
                {metric.status === "warn" ? "近期值" : metric.status === "error" ? "读取失败" : "待核验"}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </FACard>
  );
}

function parseNumeric(value: string | number | null | undefined): { num: number; suffix: string } | null {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "number") return Number.isFinite(value) ? { num: value, suffix: "" } : null;
  const match = String(value).trim().replace(/,/g, "").match(/^([+-]?\d+(?:\.\d+)?)\s*(.*)$/);
  if (!match) return null;
  return { num: Number(match[1]), suffix: match[2].trim() };
}

export function calendarSurprise(event: Jin10CalendarEvent): string | null {
  const actual = parseNumeric(event.actual);
  const consensus = parseNumeric(event.consensus);
  if (!actual || !consensus || actual.suffix !== consensus.suffix) return null;
  const delta = Math.round((actual.num - consensus.num) * 1e6) / 1e6;
  const suffix = ["%", "percent", "pct"].includes(actual.suffix) ? " 个百分点" : actual.suffix;
  return `${delta > 0 ? "+" : ""}${delta}${suffix}`;
}

export function calendarStarValue(star: number | null | undefined): number | null {
  return typeof star === "number" && Number.isInteger(star) && star >= 0 && star <= 5 ? star : null;
}

export function calendarImportanceLabel(star: number | null | undefined): string {
  const value = calendarStarValue(star);
  return value === null ? "重要性未提供" : value === 0 ? "低" : "★".repeat(Math.min(value, 4));
}

const isKeyEvent = (event: Jin10CalendarEvent) => event.is_high_impact === true || (calendarStarValue(event.star) ?? -1) >= 4;

/** 日历顶部：下一项重点事件 + 最近已公布结果与预期差（缺 actual 不计算）。 */
export function CalendarHighlights({ events }: { events: Jin10CalendarEvent[] }) {
  if (events.length === 0) return null;
  const upcoming = events.filter((event) => event.release_state === "upcoming");
  const next = [...upcoming.filter(isKeyEvent)].sort(compareCalendarEventTime)[0]
    ?? [...upcoming].sort(compareCalendarEventTime)[0];
  const released = events.filter((event) => event.release_state === "released");
  const latest = [...released.filter((event) => event.actual !== null && event.actual !== undefined && event.actual !== "")]
    .sort((a, b) => compareCalendarEventTime(a, b, true))[0];
  const surprise = latest ? calendarSurprise(latest) : null;
  const cell = (label: string, value: string | number | null | undefined) => (
    <div className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-1.5">
      <div className="text-[11px] font-semibold text-[var(--ink-muted)]">{label}</div>
      <div className="fa-num text-[13px] font-semibold text-[var(--ink-1)]">{value === null || value === undefined || value === "" ? "—" : value}</div>
    </div>
  );

  return (
    <div className="grid gap-3 lg:grid-cols-2" data-testid="calendar-highlights">
      <FACard title="下一项重点事件" eyebrow="待公布" accent="warn" density="compact" bodyClassName="space-y-2">
        {next ? (
          <>
            <div className="text-[13px] font-semibold text-[var(--ink-1)]">{next.title}</div>
            <div className="fa-num text-[11.5px] text-[var(--ink-muted)]">
              {formatCalendarEventTime(next)} · {calendarImportanceLabel(next.star)}{next.is_high_impact === true ? " · 高影响" : ""}
            </div>
            <div className="grid grid-cols-2 gap-1.5">{cell("预期", next.consensus)}{cell("前值", next.previous)}</div>
          </>
        ) : (
          <div className="text-[12px] text-[var(--ink-3)]">当前窗口没有待公布事件。</div>
        )}
      </FACard>
      <FACard title="最近已公布 · 预期差" eyebrow="已公布" accent="info" density="compact" bodyClassName="space-y-2">
        {latest ? (
          <>
            <div className="text-[13px] font-semibold text-[var(--ink-1)]">{latest.title}</div>
            <div className="fa-num text-[11.5px] text-[var(--ink-muted)]">{formatCalendarEventTime(latest)}</div>
            <div className="grid grid-cols-4 gap-1.5">
              {cell("实际", latest.actual)}{cell("预期", latest.consensus)}{cell("前值", latest.previous)}
              {cell("预期差", surprise ?? "无法计算")}
            </div>
          </>
        ) : (
          <div className="text-[12px] text-[var(--ink-3)]">最近没有带实际值的已公布事件；预期差待公布，不计算。</div>
        )}
      </FACard>
    </div>
  );
}
