import { formatDateTime } from "@/lib/date";
import type { MarketMonitorMockFile } from "@/types/market-monitor";
import type { Jin10CalendarFreshness, Jin10CalendarStats } from "@/hooks/useJin10Calendar";
import { textOrDash } from "./format";

const REALTIME_REGIME_LABELS: Record<string, string> = {
  dovish_gold_friendly: "宽松环境，黄金偏友好",
  hawkish_gold_pressure: "鹰派环境，黄金承压",
  neutral_soft: "中性偏宽松",
  neutral_firm: "中性偏紧",
  neutral: "中性阶段",
};

export function formatRealtimeRegimeLabel(
  realtimeRegime: MarketMonitorMockFile["realtime_regime"] | null | undefined,
): string {
  if (realtimeRegime?.available !== true) return "待确认";
  return REALTIME_REGIME_LABELS[realtimeRegime.regime] ?? "阶段待确认";
}

export function OverviewHero({
  title,
  meta,
  summary,
}: {
  title: string;
  meta: string;
  summary: string;
}) {
  return (
    <section className="market-monitor-overview-hero">
      <div className="min-w-0">
        <div className="market-monitor-overview-kicker">市场总览</div>
        <div className="market-monitor-overview-title">{title}</div>
        <div className="market-monitor-overview-summary">{summary}</div>
      </div>
      <div className="market-monitor-overview-context">
        <div className="market-monitor-overview-meta">{meta}</div>
      </div>
    </section>
  );
}

export function CalendarEventBrief({
  generatedAt,
  calendarStatus,
  calendarStats,
  calendarFreshness,
}: {
  sourceLabel?: string;
  latestDate?: string;
  generatedAt: string | null;
  calendarStatus: string;
  calendarStats: Jin10CalendarStats | null;
  calendarFreshness: Jin10CalendarFreshness | null;
  realtimeRegime?: MarketMonitorMockFile["realtime_regime"] | null | undefined;
  sourceTraceCount?: number;
}) {
  const isStale = Boolean(calendarFreshness?.is_stale) || calendarStatus === "stale";
  const unavailable = calendarStatus === "unavailable";
  const statusText = unavailable ? "当前不可用" : isStale ? "窗口偏旧，先核对事件发布时间" : "当前窗口";
  const windowText = calendarStats?.window_start_date && calendarStats.window_end_date
    ? `${calendarStats.window_start_date} → ${calendarStats.window_end_date}`
    : "上一周 → 未来两周";
  const tone = isStale || unavailable ? "text-[var(--warn)]" : "text-[var(--fg-4)]";

  return (
    <section className="market-monitor-calendar-brief" data-testid="calendar-info-bar">
      <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] ${tone}`}>
        <strong className="text-[var(--fg-2)]">日历 / 事件</strong>
        <span>{statusText}</span>
        <span>窗口 {windowText}</span>
        <span>数据时点 {generatedAt ? formatDateTime(generatedAt) : "—"}</span>
        <span>
          待公布 {textOrDash(calendarStats?.upcoming)} · 已公布 {textOrDash(calendarStats?.released)} · 高影响 {textOrDash(calendarStats?.high_impact)}
        </span>
      </div>
    </section>
  );
}
