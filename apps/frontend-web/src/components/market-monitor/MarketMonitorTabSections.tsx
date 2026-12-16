import { ReadingSurface } from "@/components/shared/ReadingSurface";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { FedWatchBrief } from "./FedWatchPanel";
import { MarketChartViews } from "./MarketChartViews";
import { CrossAssetDrivers, CrossAssetObservationTable } from "./CrossAssetDrivers";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useGoldWorkspace } from "@/hooks/useGoldWorkspace";
import { TopicBrief } from "@/components/gold-workspace/TopicBrief";
import { MarketPriceCards } from "@/components/market-monitor/MarketPriceCards";
import { FactorPanel, PricingChainDiagnosticsPanel } from "@/components/market-monitor/FactorPanel";
import { MultiLineChart } from "@/components/market-monitor/MultiLineChart";
import { CalendarHighlights, OverviewVerdict, PricingChainVerdict, calendarImportanceLabel, calendarStarValue } from "@/components/market-monitor/MarketMonitorVerdicts";
import { CalendarEventBrief } from "@/components/market-monitor/MarketMonitorOverviewBlocks";
import { RightPanel } from "@/components/market-monitor/RightPanel";
import { SourceTracePanel } from "@/components/market-monitor/SourceTracePanel";
import { MarketEvidenceTable } from "@/components/market-monitor/MarketEvidenceTable";
import { MarketEvidenceVisuals } from "@/components/market-monitor/MarketEvidenceVisuals";
import { MarketEvidenceRail } from "@/components/market-monitor/MarketEvidenceRail";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import { calendarPanelValue } from "@/components/dashboard/DashboardRightPanelPrimitives";
import { formatCalendarEventTime } from "@/lib/calendarEventTime";
import { sortDashboardCalendarEvents } from "@/components/dashboard/DashboardRightPanelModel";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FACard } from "@/components/shared/FACard";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import type { Jin10CalendarEvent, Jin10CalendarFreshness, Jin10CalendarStats } from "@/hooks/useJin10Calendar";
import type { MarketMonitorHistoryTimeframe } from "@/hooks/useMarketMonitor";
import { formatDateTime } from "@/lib/date";
import type { MarketMonitorMetric, MarketMonitorMockFile, MarketMonitorSourceTraceItem } from "@/types/market-monitor";

type CalendarEventView = "priority" | "calendar";

const CALENDAR_EVENT_PAGE_SIZE = 5;

export function MarketMonitorOverviewSection({
  metrics,
  sourceTrace,
  calendarEvents,
  calendarGeneratedAt,
  calendarStatus,
  calendarFreshness,
  calendarIsLoading,
  calendarIsError,
  history,
  activeTimeframe,
  onTimeframeChange,
  marketRegimes,
  agentMarketRegime,
  realtimeRegime,
  sourceLabel,
  latestDate,
  isRefreshing = false,
}: {
  metrics: MarketMonitorMetric[];
  sourceTrace: MarketMonitorSourceTraceItem[];
  calendarEvents: Jin10CalendarEvent[];
  calendarGeneratedAt: string | null;
  calendarStatus: string;
  calendarFreshness: Jin10CalendarFreshness | null;
  calendarIsLoading: boolean;
  calendarIsError: boolean;
  history: MarketMonitorHistoryResponse | null;
  activeTimeframe: MarketMonitorHistoryTimeframe;
  onTimeframeChange: (timeframe: MarketMonitorHistoryTimeframe) => void;
  marketRegimes: MarketMonitorMockFile["market_regimes"];
  agentMarketRegime: MarketMonitorMockFile["agent_market_regime"] | null | undefined;
  realtimeRegime: MarketMonitorMockFile["realtime_regime"];
  overviewTitle: string;
  sourceLabel: string;
  latestDate: string;
  isRefreshing?: boolean;
}) {
  return (
    <>
      <div className="market-terminal-hero">
        <OverviewVerdict
          metrics={metrics}
          isRefreshing={isRefreshing}
          context={`来源：${sourceLabel} · 快照 ${latestDate} · ${realtimeRegime?.available === true ? "当前阶段已核验" : "当前阶段未核验"}`}
        />
        <MarketPriceCards metrics={metrics} only="primary" />
      </div>
      <div className="market-terminal-layout">
        <div className="market-terminal-main">
          <MarketEvidenceVisuals metrics={metrics} history={history} timeframe={activeTimeframe} onTimeframeChange={onTimeframeChange} />
          <MarketEvidenceTable metrics={metrics} sourceTrace={sourceTrace} />
          <Link className="market-rail-link" to="/market-monitor#market-policy">查看政策预期和会议概率 →</Link>
          <ResearchDetails label="其他指标：通胀预期、利差、TGA、RRP、COT、GLD">
            <MarketPriceCards metrics={metrics} only="secondary" />
          </ResearchDetails>
          <ResearchDetails label={agentMarketRegime?.createdAt ? `历史模型存档（${formatDateTime(agentMarketRegime.createdAt)}，非当前研判）` : "历史模型存档（暂无）"}>
            <RightPanel marketRegimes={marketRegimes} agentMarketRegime={agentMarketRegime} currentRegimeAvailable={realtimeRegime?.available === true} />
          </ResearchDetails>
        </div>
        <MarketEvidenceRail metrics={metrics} history={history} sourceTrace={sourceTrace} events={calendarEvents} generatedAt={calendarGeneratedAt} status={calendarStatus} freshness={calendarFreshness} isLoading={calendarIsLoading} isError={calendarIsError} />
      </div>
    </>
  );
}

export function MarketMonitorPricingChainSection({
  metrics,
  history,
  activeTimeframe,
  onTimeframeChange,
}: {
  metrics: MarketMonitorMetric[];
  history: MarketMonitorHistoryResponse | null;
  activeTimeframe: MarketMonitorHistoryTimeframe;
  onTimeframeChange: (timeframe: MarketMonitorHistoryTimeframe) => void;
}) {
  return (
    <>
      <PricingChainVerdict metrics={metrics} />
      <div className="market-pricing-detail-grid">
        <FactorPanel metrics={metrics} />
        <PricingChainDiagnosticsPanel metrics={metrics} />
      </div>
      <div className="market-pricing-secondary">
        <Link to="/market-monitor#market-policy" className="market-rail-link">查看 FedWatch 会议概率与来源 →</Link>
        <ResearchDetails label="展开历史指标对照与外部看盘">
        <MultiLineChart
          metrics={metrics}
          history={history}
          activeTimeframe={activeTimeframe}
          onTimeframeChange={onTimeframeChange}
        />
        </ResearchDetails>
      </div>
    </>
  );
}

export function MarketMonitorCrossAssetSection({ metrics, sourceTrace = [], research, onRefresh, refreshing, phase }: {
  phase?: string | null;
  metrics: MarketMonitorMetric[];
  sourceTrace?: MarketMonitorSourceTraceItem[];
  research?: MarketMonitorMockFile["agent_market_regime"];
  onRefresh: () => void;
  refreshing: boolean;
}) {
  const workspace = useGoldWorkspace(true, { includeOptions: false, includeTopics: true, includeCommentary: false });
  const data = workspace.error ? null : workspace.data;
  const [policyRevision, setPolicyRevision] = useState(0);
  const policy = <FedWatchBrief reloadToken={policyRevision} />;
  return <>
    <ReadingSurface className="cross-asset-workspace">
      <MarketChartViews policy={policy} observations={metrics} workspace={data} phase={phase}
        refreshing={refreshing || workspace.loading}
        onRefresh={() => { onRefresh(); void workspace.refetch(); setPolicyRevision(n => n + 1); }}>
        <CrossAssetDrivers policy={policy} metrics={metrics} research={research} factors={data?.factors} watch={data?.environment_watch} />
      </MarketChartViews>
    </ReadingSurface>
    {workspace.error && <p className="fa-muted-text" role="status">工作台读取失败。保留独立报价，暂不判断各项变化对黄金的影响。</p>}
    {data?.research.status === "current" && <TopicBrief report={data.research} topicKeys={["dollar", "real_rates", "gold_response"]} />}
    <CrossAssetObservationTable metrics={metrics} sourceTrace={sourceTrace} />
  </>;
}

export function MarketMonitorCalendarSection({
  sourceLabel,
  latestDate,
  events,
  generatedAt,
  calendarStatus,
  calendarStats,
  calendarFreshness,
  eventsIsLoading,
  eventsIsError,
  realtimeRegime,
  sourceTrace,
  marketRegimes,
  agentMarketRegime,
}: {
  sourceLabel: string;
  latestDate: string;
  events: Jin10CalendarEvent[];
  generatedAt: string | null;
  calendarStatus: string;
  calendarStats: Jin10CalendarStats | null;
  calendarFreshness: Jin10CalendarFreshness | null;
  eventsIsLoading: boolean;
  eventsIsError: boolean;
  realtimeRegime: MarketMonitorMockFile["realtime_regime"] | null | undefined;
  primaryDriver: MarketMonitorMockFile["primary_driver"] | null | undefined;
  sourceTrace: MarketMonitorSourceTraceItem[];
  marketRegimes: MarketMonitorMockFile["market_regimes"];
  agentMarketRegime: MarketMonitorMockFile["agent_market_regime"] | null | undefined;
}) {
  const sortedEvents = sortDashboardCalendarEvents(events);

  return (
    <>
      <CalendarEventBrief
        sourceLabel={sourceLabel}
        latestDate={latestDate}
        generatedAt={generatedAt}
        calendarStatus={calendarStatus}
        calendarStats={calendarStats}
        calendarFreshness={calendarFreshness}
        realtimeRegime={realtimeRegime}
        sourceTraceCount={sourceTrace.length}
      />
      <CalendarHighlights events={sortedEvents} />
      <MarketMonitorCalendarEventsPanel
        events={sortedEvents}
        generatedAt={generatedAt}
        calendarStatus={calendarStatus}
        calendarStats={calendarStats}
        calendarFreshness={calendarFreshness}
        isLoading={eventsIsLoading}
        isError={eventsIsError}
      />
      <div className="grid gap-3 xl:grid-cols-2">
        <ResearchDetails label="查看历史阶段诊断参考与关联报告（非日历实时判断）">
          <RightPanel
            marketRegimes={marketRegimes}
            agentMarketRegime={agentMarketRegime}
            currentRegimeAvailable={realtimeRegime?.available === true}
          />
        </ResearchDetails>
        <ResearchDetails label="查看数据记录"><SourceTracePanel sourceTrace={sourceTrace} /></ResearchDetails>
      </div>
    </>
  );
}

export function MarketMonitorCalendarEventsPanel({
  initialView = "priority",
  events,
  calendarStatus,
  calendarFreshness,
  isLoading,
  isError,
}: {
  initialView?: CalendarEventView;
  events: Jin10CalendarEvent[];
  generatedAt: string | null;
  calendarStatus: string;
  calendarStats: Jin10CalendarStats | null;
  calendarFreshness: Jin10CalendarFreshness | null;
  isLoading: boolean;
  isError: boolean;
}) {
  const priorityEvents = events.filter((event) => event.is_high_impact === true || (calendarStarValue(event.star) ?? -1) >= 4);
  const [activeView, setActiveView] = useState<CalendarEventView>(initialView);
  const [priorityPage, setPriorityPage] = useState(1);
  const [calendarPage, setCalendarPage] = useState(1);
  const isStale = calendarFreshness?.is_stale || calendarStatus === "stale";
  const available = calendarStatus === "available" || calendarStatus === "ok";
  const statusTone = isStale ? "warn" : available ? "info" : "dim";
  const statusLabel = calendarStatus === "unavailable" ? "当前不可用" : isStale ? "窗口偏旧" : available ? "当前窗口" : "待核验";
  const activeEvents = activeView === "priority" ? priorityEvents : events;
  const activePage = activeView === "priority" ? priorityPage : calendarPage;
  const pageCount = Math.max(1, Math.ceil(activeEvents.length / CALENDAR_EVENT_PAGE_SIZE));
  const normalizedPage = Math.min(activePage, pageCount);
  const visibleEvents = activeEvents.slice(
    (normalizedPage - 1) * CALENDAR_EVENT_PAGE_SIZE,
    normalizedPage * CALENDAR_EVENT_PAGE_SIZE,
  );
  const activeEmptyTitle = activeView === "priority" ? "暂无重点事件" : "暂无财经日历事件";
  const activeEmptyDescription = activeView === "priority"
    ? "当前窗口内没有四星及以上日历事件。"
    : "当前接口没有返回上一周到未来两周的日历事件。";

  function handleViewChange(nextView: CalendarEventView) {
    setActiveView(nextView);
  }

  function handlePageChange(nextPage: number) {
    const safePage = Math.min(Math.max(nextPage, 1), pageCount);
    if (activeView === "priority") setPriorityPage(safePage);
    else setCalendarPage(safePage);
  }

  return (
    <FACard
      title={activeView === "priority" ? "重点事件" : "财经日历"}
      eyebrow={activeView === "priority" ? "重点影响" : "日历窗口"}
      accent={activeView === "priority" ? "warn" : "brand"}
      action={(
        <FAStatusPill tone={events.length > 0 ? statusTone : "dim"} dot={false}>
          {isLoading ? "正在读取" : isError ? "读取失败" : !available && events.length === 0 ? statusLabel : events.length > 0 ? `${statusLabel} · ${priorityEvents.length} 重点 / ${events.length} 日历` : isStale ? "窗口偏旧" : "暂无事件"}
        </FAStatusPill>
      )}
      bodyClassName="space-y-3"
    >
      <div className="grid gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3.5 py-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
        <div className="space-y-1">
          <div className="text-[12.5px] leading-5 text-[var(--fg-3)]">
            {activeView === "priority"
              ? "先看四星及以上事件，判断本窗口真正可能影响黄金定价的发布。"
              : "查看上一周到未来两周的完整财经日历明细。"}
          </div>
        </div>
        <CalendarEventViewToggle
          activeView={activeView}
          priorityCount={priorityEvents.length}
          calendarCount={events.length}
          onChange={handleViewChange}
        />
      </div>

      {isError ? (
        <FAEmptyState title="日历加载失败" description="当前财经日历服务不可用，稍后重试。" className="py-6" />
      ) : isLoading ? (
        <CalendarEventLoadingList />
      ) : calendarStatus === "unavailable" ? (
        <FAEmptyState title="日历数据不可用" description="当前无法确认事件窗口，不能据此判断暂无事件。" className="py-6" />
      ) : isStale && activeEvents.length === 0 ? (
        <FAEmptyState title="日历窗口偏旧" description="旧窗口没有返回事件，无法确认当前是否有事件。" className="py-6" />
      ) : activeEvents.length === 0 ? (
        <FAEmptyState title={activeEmptyTitle} description={activeEmptyDescription} className="py-6" />
      ) : (
        <>
          <div className="grid gap-2">
            {visibleEvents.map((event, index) => (
              <CalendarEventCard
                key={`${activeView}-${event.pub_time}-${event.title}-${normalizedPage}-${index}`}
                event={event}
              />
            ))}
          </div>
          <CalendarEventPagination
            currentPage={normalizedPage}
            pageCount={pageCount}
            totalCount={activeEvents.length}
            onPageChange={handlePageChange}
          />
        </>
      )}
    </FACard>
  );
}

function CalendarEventViewToggle({
  activeView,
  priorityCount,
  calendarCount,
  onChange,
}: {
  activeView: CalendarEventView;
  priorityCount: number;
  calendarCount: number;
  onChange: (view: CalendarEventView) => void;
}) {
  const options: Array<{ view: CalendarEventView; label: string; count: number }> = [
    { view: "priority", label: "重点事件", count: priorityCount },
    { view: "calendar", label: "财经日历", count: calendarCount },
  ];

  return (
    <div className="flex shrink-0 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-card-inner)] p-1">
      {options.map((option) => {
        const isActive = option.view === activeView;
        return (
          <button
            key={option.view}
            type="button"
            onClick={() => onChange(option.view)}
            className={`rounded-[var(--radius-sm)] px-3 py-1.5 text-[12px] font-semibold transition ${
              isActive
                ? "bg-[var(--bg-surface)] text-[var(--ink-1)] shadow-[var(--shadow-card)]"
                : "text-[var(--fg-4)] hover:bg-[var(--bg-hover)] hover:text-[var(--fg-2)]"
            }`}
            aria-pressed={isActive}
          >
            {option.label}
            <span className="fa-num ml-1.5 text-[11px] opacity-75">{option.count}</span>
          </button>
        );
      })}
    </div>
  );
}

function CalendarEventPagination({
  currentPage,
  pageCount,
  totalCount,
  onPageChange,
}: {
  currentPage: number;
  pageCount: number;
  totalCount: number;
  onPageChange: (page: number) => void;
}) {
  if (pageCount <= 1) {
    return (
      <div className="text-right text-[11.5px] text-[var(--fg-5)] fa-num">
        共 {totalCount} 条
      </div>
    );
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3.5 py-2">
      <div className="text-[11.5px] text-[var(--fg-4)] fa-num">
        共 {totalCount} 条 · 第 {currentPage} / {pageCount} 页
      </div>
      <div className="flex items-center gap-2">
        <button
          type="button"
          className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1 text-[11.5px] font-semibold text-[var(--fg-2)] disabled:cursor-not-allowed disabled:opacity-40"
          disabled={currentPage <= 1}
          onClick={() => onPageChange(currentPage - 1)}
        >
          上一页
        </button>
        <button
          type="button"
          className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1 text-[11.5px] font-semibold text-[var(--fg-2)] disabled:cursor-not-allowed disabled:opacity-40"
          disabled={currentPage >= pageCount}
          onClick={() => onPageChange(currentPage + 1)}
        >
          下一页
        </button>
      </div>
    </div>
  );
}

function CalendarEventLoadingList() {
  return (
    <div className="grid gap-2">
      {Array.from({ length: 6 }).map((_, index) => (
        <div
          key={`calendar-loading-${index}`}
          className="animate-pulse rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-subtle)] px-4 py-4"
        >
          <div className="h-3 w-28 rounded bg-[var(--bg-hover)]" />
          <div className="mt-3 h-4 w-4/5 rounded bg-[var(--bg-hover)]" />
          <div className="mt-3 grid grid-cols-3 gap-2">
            <div className="h-3 rounded bg-[var(--bg-hover)]" />
            <div className="h-3 rounded bg-[var(--bg-hover)]" />
            <div className="h-3 rounded bg-[var(--bg-hover)]" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function CalendarEventCard({ event }: { event: Jin10CalendarEvent }) {
  const isFuture = event.release_state === "upcoming";
  const statusLabel = isFuture ? "未公布" : event.release_state === "released" ? (event.affect_txt || "已公布") : "结果待确认";
  const impactTone = event.affect_txt === "利多"
    ? "var(--up)"
    : event.affect_txt === "利空"
      ? "var(--down)"
      : isFuture
        ? "var(--brand)"
        : "var(--fg-4)";

  return (
    <article className="grid gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3.5 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11.5px] text-[var(--fg-4)]">
            <span className="fa-num font-semibold text-[var(--fg-3)]">
              {formatCalendarEventTime(event)}
            </span>
            <span>{calendarImportanceLabel(event.star)}</span>
            {event.is_high_impact === true ? <FAStatusPill tone="warn" dot={false}>高</FAStatusPill> : null}
          </div>
          <div className="mt-1 text-[13px] font-semibold leading-5 text-[var(--fg-1)]">
            {event.title}
          </div>
        </div>
        <div className="shrink-0 text-[11.5px] font-semibold" style={{ color: impactTone }}>
          {statusLabel}
        </div>
      </div>

      <div className="grid gap-2 sm:grid-cols-3">
        <CalendarMetric label="实际" value={calendarPanelValue(event.actual)} />
        <CalendarMetric label="预期" value={calendarPanelValue(event.consensus)} />
        <CalendarMetric label="前值" value={calendarPanelValue(event.previous)} />
      </div>
    </article>
  );
}

function CalendarMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-1.5">
      <div className="text-[11px] font-semibold tracking-[0.04em] text-[var(--fg-5)]">{label}</div>
      <div className="fa-num mt-0.5 text-[12.5px] font-medium text-[var(--fg-1)]">{value}</div>
    </div>
  );
}
