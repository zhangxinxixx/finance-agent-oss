import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchGoldFlash } from "@/adapters/goldFlash";
import { eventEditionFromSearch, eventEditionIssue, withEventEdition } from "@/adapters/eventFlowEdition";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { useNavigate, useSearchParams } from "react-router-dom";
import { GitBranch, Loader2, RefreshCw } from "lucide-react";
import { ErrorState } from "@/components/shared/ErrorState";
import { EventFlowEmptyState } from "@/components/event-flow/EventFlowPageSections";
import { EventFlowImpactAnalysisPanel } from "@/components/event-flow/EventFlowImpactAnalysisPanel";
import { EventFlowLiveBriefsPanel } from "@/components/event-flow/EventFlowLiveBriefsPanel";
import { aggregateEventAssets, isUnsettledMainline } from "@/components/event-flow/eventFlowFormat";
import { EventFlowOverviewPanel } from "@/components/event-flow/EventFlowOverviewPanel";
import { EventFlowReportInputsPanel } from "@/components/event-flow/EventFlowReportInputsPanel";
import { EventFlowTimelinePanel } from "@/components/event-flow/EventFlowTimelinePanel";
import { EventFlowTabs, isEventFlowTab, type EventFlowTabKey } from "@/components/event-flow/EventFlowTabs";
import { MarketMonitorCalendarEventsPanel } from "@/components/market-monitor/MarketMonitorTabSections";
import { sortDashboardCalendarEvents } from "@/components/dashboard/DashboardRightPanelModel";
import { useJin10Calendar } from "@/hooks/useJin10Calendar";
import { formatDateTime } from "@/lib/date";
import { useEventFlow } from "@/hooks/useEventFlow";
import { WorkspaceTopicBrief } from "@/components/gold-workspace/TopicBrief";
import type { EventFlowBriefSummary, EventFlowTimelineItem } from "@/types/event-flow";

function buildTopCounts(summary: EventFlowBriefSummary | null | undefined, timeline: EventFlowTimelineItem[]) {
  if (summary?.counts) {
    return summary.counts;
  }

  return timeline.reduce(
    (acc, event) => {
      if (event.event_kind === "confirmed_event") acc.confirmedEventCount += 1;
      else if (event.event_kind === "calendar") acc.calendarEventCount += 1;
      else if (event.event_kind === "unconfirmed_risk") acc.unconfirmedRiskCount += 1;
      else acc.candidateEventCount += 1;
      acc.sourceRefCount += event.source_refs?.length ?? 0;
      return acc;
    },
    {
      confirmedEventCount: 0,
      candidateEventCount: 0,
      unconfirmedRiskCount: 0,
      calendarEventCount: 0,
      sourceRefCount: 0,
    },
  );
}

function collectDateRange(view: { timeline: EventFlowTimelineItem[] }): string {
  const dates = new Set<string>();

  for (const event of view.timeline) {
    const candidates = [event.date, event.time];
    for (const candidate of candidates) {
      if (!candidate) continue;
      const match = candidate.trim().match(/(\d{4})-(\d{2})-(\d{2})|(\d{2})-(\d{2})/);
      if (!match) continue;
      if (match[1]) dates.add(`${match[2]}-${match[3]}`);
      else if (match[4]) dates.add(`${match[4]}-${match[5]}`);
    }
  }

  const sorted = Array.from(dates).sort();
  if (sorted.length === 0) return "未返回";
  if (sorted.length === 1) return sorted[0];
  return `${sorted[0]} ~ ${sorted[sorted.length - 1]}`;
}

function sourceCoverageLabel(count: number): string {
  if (count <= 0) return "待补";
  if (count >= 1000) return `${Math.round(count / 100) / 10}k 引用`;
  return `${count} 条引用`;
}

function collectUnsettledMainlineCount(summary: EventFlowBriefSummary | null | undefined, timeline: EventFlowTimelineItem[]): number {
  const eventCount = timeline.filter(isUnsettledMainline).length;
  const followupCount = [
    ...(summary?.watchlist ?? []),
    ...(summary?.riskPoints ?? []),
  ].filter(Boolean).length;
  return eventCount + followupCount;
}

export function EventFlowPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab");
  const activeTab: EventFlowTabKey = isEventFlowTab(requestedTab) ? requestedTab : "timeline";
  const calendarActive = activeTab === "calendar";
  const flashActive = activeTab === "live";
  const flash = useQuery({
    queryKey: ["event-flow", "gold-briefs"],
    queryFn: ({ signal }) => fetchGoldFlash(signal),
    enabled: flashActive,
    retry: false,
  });
  const edition = eventEditionFromSearch(searchParams);
  const { data, isLoading, isError, error, refetch } = useEventFlow(!calendarActive && !flashActive, edition);
  const calendar = useJin10Calendar(calendarActive);
  const onTabChange = (value: EventFlowTabKey) => {
    const next = new URLSearchParams(searchParams);
    next.set("tab", value);
    setSearchParams(next);
  };
  const openEventDetail = (id: string) => {
    const selected = data?.edition ?? edition;
    const returnUrl = withEventEdition(`/event-flow?${searchParams}`, selected);
    navigate(withEventEdition(`/event-flow/${encodeURIComponent(id)}`, selected), {
      state: { eventReturnSearch: returnUrl.split("?")[1] ?? "" },
    });
  };

  const toolbar = (
    <div className="event-flow-top-band-main">
      <div className="v338-page-head-stack">
        <div className="event-flow-top-band-title">
          <GitBranch size={14} className="text-[var(--brand-hover)]" />
          <h1 className="fa-page-title">事件与情报</h1>
        </div>
      </div>
      <EventFlowTabs value={activeTab} onChange={onTabChange}
        liveCount={flashActive && flash.data?.as_of && !flash.isError ? flash.data.items.length : undefined}
        timelineCount={data?.timeline.length}
        onOpenActiveEvent={activeTab === "overview" && data?.timeline[0] ? () => openEventDetail(data.timeline[0].id) : undefined} />
      <div className="event-flow-top-band-actions"><button type="button"
        onClick={flashActive ? () => void flash.refetch() : calendarActive ? calendar.refetch : refetch} className="event-flow-toolbar-button">
        <RefreshCw size={12} />刷新
      </button></div>
    </div>
  );
  function workspace(content: ReactNode, context?: ReactNode) {
    return <div className="finance-page-shell event-flow-page-shell">
      <section className="event-flow-top-band">{toolbar}{context}</section>
      <div className="fa-layout-fill">
        {!edition && !flashActive && <WorkspaceTopicBrief topicKeys={calendarActive ? ["calendar"] : ["calendar", "risks"]}
          note="事件判断来自本版研究报告。下方快讯、日历和影响是独立事件读模型。" />}
        {content}
      </div>
    </div>;
  }

  if (flashActive) {
    if (flash.isError) return workspace(<ErrorState title="黄金快讯读取失败" message={flash.error.message}
      onRetry={() => void flash.refetch()} retryLabel="重试" />);
    if (!flash.data) return workspace(<p role="status" className="finance-panel p-4">正在读取黄金快讯…</p>);
    return workspace(<EventFlowLiveBriefsPanel edition={flash.data} />);
  }

  if (calendarActive) {
    return workspace(<MarketMonitorCalendarEventsPanel initialView="calendar"
      events={sortDashboardCalendarEvents(calendar.data)} generatedAt={calendar.generatedAt} calendarStatus={calendar.status}
      calendarStats={calendar.stats} calendarFreshness={calendar.freshness} isLoading={calendar.isLoading} isError={calendar.isError} />,
      calendar.generatedAt && <p className="event-flow-context-strip">财经日历 · 数据更新 {formatDateTime(calendar.generatedAt)}</p>);
  }

  if (isLoading && !data) {
    return workspace(
      <section className="finance-panel p-4">
        <div className="flex items-center gap-3">
          <Loader2 className="h-4 w-4 animate-spin text-[var(--brand)]" />
          <div>
            <div className="text-[13px] font-semibold text-[var(--fg-2)]">正在加载事件流数据</div>
            <div className="mt-1 text-[11px] text-[var(--fg-4)]">请稍候...</div>
          </div>
        </div>
        <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={`loading-${index}`} className="finance-skeleton-card h-24" />
          ))}
        </div>
      </section>
    );
  }

  if (isError || !data) {
    const issue = eventEditionIssue(error);
    return workspace(
      <ErrorState
        title="事件流加载失败"
        message={issue ?? error?.message ?? "未知错误"}
        onRetry={issue ? undefined : refetch}
        retryLabel="重试"
      />
    );
  }

  if (!data.has_data) {
    return workspace(
      <EventFlowEmptyState source={data.source} updatedAt={data.updated_at} />
    );
  }

  const view = data;
  const counts = buildTopCounts(view.brief_summary, view.timeline);
  const unsettledMainlineCount = collectUnsettledMainlineCount(view.brief_summary, view.timeline);
  const focusAssets = aggregateEventAssets(view.table).slice(0, 4).map(asset => asset.name).join(" / ") || "未返回";
  const dateRange = collectDateRange(view);
  const sourceCoverage = sourceCoverageLabel(
    Math.max(
      counts.sourceRefCount,
      view.source_refs?.length ?? 0,
    ),
  );

  function renderTabContent() {
    switch (activeTab) {
      case "timeline":
        return (
          <EventFlowTimelinePanel
            timeline={view.timeline}
            updatedAt={view.updated_at}
            onOpenDetail={openEventDetail}
          />
        );
      case "impact":
        return (
          <EventFlowImpactAnalysisPanel
            chain={view.chain}
            sentiment={view.sentiment}
            radar={view.radar}
            timeline={view.timeline}
            table={view.table}
          />
        );
      case "inputs":
        return (
          <EventFlowReportInputsPanel
            briefSummary={view.brief_summary}
            articleBriefs={view.article_briefs}
            reportInputItems={view.report_input_items ?? []}
            sourceRefs={view.source_refs ?? []}
          />
        );
      case "overview":
      default:
        return (
          <EventFlowOverviewPanel
            data={view}
            onOpenDetail={openEventDetail}
          />
        );
    }
  }

  return workspace(renderTabContent(),
    <div className="event-flow-context-strip">
      <div className="event-flow-context-group">
        <span className="event-flow-toolbar-label">本批统计</span>
        {[
          ["已确认", counts.confirmedEventCount],
          ["候选", counts.candidateEventCount],
          ["待验证风险", counts.unconfirmedRiskCount],
          ["待落地", unsettledMainlineCount],
        ].map(([label, value]) => (
          <span key={label} className="event-flow-context-chip">
            <span className="event-flow-context-chip-label">{label}</span>
            <span className="event-flow-context-chip-value fa-num">{value}</span>
          </span>
        ))}
      </div>

      <div className="event-flow-context-group event-flow-context-group--compact">
        <span className="event-flow-toolbar-label">摘要</span>
        <span className="event-flow-context-chip event-flow-context-chip--summary">
          <span className="event-flow-context-chip-label">资产</span>
          <span className="event-flow-context-chip-value">{focusAssets}</span>
        </span>
        <span className="event-flow-context-chip event-flow-context-chip--summary">
          <span className="event-flow-context-chip-label">时间</span>
          <span className="event-flow-context-chip-value">{dateRange}</span>
        </span>
        <ResearchDetails label="查看事件记录">{sourceCoverage}</ResearchDetails>
      </div>
    </div>
  );
}

export default EventFlowPage;
