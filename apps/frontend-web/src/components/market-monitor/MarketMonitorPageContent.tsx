import { useState } from "react";
import { Link } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { FedWatchPanel } from "./FedWatchPanel";
import { useFedWatchHistory } from "@/hooks/useFedWatchHistory";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import {
  MarketMonitorCalendarSection,
  MarketMonitorCrossAssetSection,
  MarketMonitorOverviewSection,
  MarketMonitorPageHeader,
  MarketMonitorPricingChainSection,
} from "@/components/market-monitor/MarketMonitorSections";
import { textOrDash } from "@/components/market-monitor/format";
import type { Jin10CalendarEvent, Jin10CalendarFreshness, Jin10CalendarStats } from "@/hooks/useJin10Calendar";
import type { MarketMonitorHistoryTimeframe } from "@/hooks/useMarketMonitor";
import { FAPageScaffold } from "@/components/shared/FAPageScaffold";
import { MarketMonitorPageChrome } from "@/components/market-monitor/MarketMonitorPageStates";
import { MarketOddsSection } from "@/components/market-monitor/MarketOddsSection";
import { MarketFundsSection } from "@/components/market-monitor/MarketFundsSection";
import { MarketStructureSection } from "@/components/market-monitor/MarketStructureSection";
import { MarketSectionNav } from "@/components/market-monitor/MarketSectionNav";
import { WorkspaceTopicBrief } from "@/components/gold-workspace/TopicBrief";

import type { MarketMonitorMockFile, MarketMonitorSourceTraceItem, MarketMonitorMetric } from "@/types/market-monitor";
import type { MarketMonitorShape } from "./marketMonitorPageModel";

const MARKET_RESEARCH_TOPICS: Record<string, readonly string[]> = {
  "market-overview": ["state", "gold_response"],
  "market-pricing-chain": ["real_rates", "dollar"],
  "market-funds": ["flows"],
  "market-structure": ["flows"],
  "market-calendar": ["calendar"],
};

interface MarketMonitorPageContentProps {
  active: string;
  hasExistingResult: boolean;
  pageStatusLabel: string;
  sourceLabel: string;
  errorReason: string | null | undefined;
  source: string | null | undefined;
  snapshot: MarketMonitorShape;
  metrics: MarketMonitorMetric[];
  marketRegimes: MarketMonitorMockFile["market_regimes"];
  sourceTrace: MarketMonitorSourceTraceItem[];
  calendarEvents: Jin10CalendarEvent[];
  calendarGeneratedAt: string | null;
  calendarStatus: string;
  calendarStats: Jin10CalendarStats | null;
  calendarFreshness: Jin10CalendarFreshness | null;
  calendarIsLoading: boolean;
  calendarIsError: boolean;
  requestError: string | null;
  historyError: string | null;
  isRefreshing: boolean;
  realtimeRegime: MarketMonitorMockFile["realtime_regime"];
  primaryDriver: MarketMonitorMockFile["primary_driver"];
  agentMarketRegime: MarketMonitorMockFile["agent_market_regime"] | null;
  history: MarketMonitorHistoryResponse | null;
  historyTimeframe: MarketMonitorHistoryTimeframe;
  setHistoryTimeframe: (timeframe: MarketMonitorHistoryTimeframe) => void;
  onRefresh: () => void;
}

function headerStatusTone({
  requestError,
  isRefreshing,
  source,
  hasExistingResult,
}: {
  requestError: string | null;
  isRefreshing: boolean;
  source: string | null | undefined;
  hasExistingResult: boolean;
}): FAStatusTone {
  if (requestError) return "down";
  if (isRefreshing) return "info";
  if (source === "unavailable" || !hasExistingResult) return "dim";
  if (source === "mock") return "warn";
  return "neutral";
}

// These views own their own snapshots. A quote outage must not block their controls.
export function MarketExpectations({ active }: { active: "market-policy" | "market-odds" }) {
  const [revision, setRevision] = useState(0);
  const history = useFedWatchHistory(active === "market-policy", revision);
  return <FAPageScaffold className="market-monitor-page-shell" bodyClassName="fa-page-stack"
    toolbar={<header className="v338-page-head market-workspace-header"><h1 className="fa-page-title">政策与赔率</h1></header>}>
    <MarketSectionNav active={active} />
    {active === "market-odds"
      ? <section id="market-odds" className="market-terminal-section" aria-labelledby="market-odds-title"><MarketOddsSection /></section>
      : <section id="market-policy" className="market-terminal-section" aria-label="政策预期">
          <div id="market-fedwatch"><FedWatchPanel historyState={history} reloadToken={revision}
            onRefresh={() => setRevision(value => value + 1)} /></div>
          <Link className="market-rail-link" to="/market-monitor#market-pricing-chain">核对利率、美元与黄金定价链 →</Link>
          <WorkspaceTopicBrief topicKeys={["curve_policy", "labor"]} />
        </section>}
  </FAPageScaffold>;
}

export function MarketMonitorPageContent({
  active,
  hasExistingResult,
  pageStatusLabel,
  sourceLabel,
  errorReason,
  source,
  snapshot,
  metrics,
  marketRegimes,
  sourceTrace,
  calendarEvents,
  calendarGeneratedAt,
  calendarStatus,
  calendarStats,
  calendarFreshness,
  calendarIsLoading,
  calendarIsError,
  requestError,
  historyError,
  isRefreshing,
  realtimeRegime,
  primaryDriver,
  agentMarketRegime,
  history,
  historyTimeframe,
  setHistoryTimeframe,
  onRefresh,
}: MarketMonitorPageContentProps) {
  const phase = realtimeRegime?.available && !requestError && !isRefreshing
    ? realtimeRegime.label_zh || realtimeRegime.regime_short_label : null;
  const statusTone = headerStatusTone({ requestError, isRefreshing, source, hasExistingResult });
  const isFunds = active === "market-funds" || active === "market-structure";

  return (
    <FAPageScaffold
      className="market-monitor-page-shell"
      toolbar={(
        <header className="v338-page-head market-workspace-header">
          <div className="market-workspace-title-block">
            <div className="v338-page-head-title market-workspace-title">
              <h1 className="fa-page-title">{isFunds ? "资金与需求" : "行情与预期"}</h1>
              {!isFunds && <FAStatusPill tone={statusTone} dot>
                {textOrDash(snapshot.latest_date)} · {pageStatusLabel}
              </FAStatusPill>}
            </div>
            <MarketMonitorPageChrome
              errorReason={errorReason}
              source={source}
              requestError={requestError}
              historyError={["market-overview", "market-pricing-chain"].includes(active) ? historyError : null}
              isRefreshing={isRefreshing}
              hasExistingResult={hasExistingResult}
              compact
            />
          </div>
          <div className="v338-page-head-actions market-workspace-actions">
            {["market-overview", "market-pricing-chain", "market-calendar"].includes(active) && <button
              type="button"
              onClick={onRefresh}
              disabled={isRefreshing}
              className="v338-btn v338-btn-sm fa-workspace-toolbar-button"
            >
              <RefreshCw size={13} aria-hidden="true" className={isRefreshing ? "animate-spin" : undefined} />
              {isRefreshing ? "正在刷新" : "刷新行情"}
            </button>}
            <ResearchDetails label="查看行情状态与来源">
              <MarketMonitorPageHeader
                pageStatusLabel={pageStatusLabel}
                sourceLabel={sourceLabel}
                latestDate={textOrDash(snapshot.latest_date)}
                realtimeRegime={realtimeRegime}
                primaryDriver={primaryDriver}
                history={history}
              />
            </ResearchDetails>
          </div>
        </header>
      )}
      bodyClassName="fa-page-stack"
    >
      <MarketSectionNav active={active} />

      {active === "market-overview" && (
        <section id="market-overview" tabIndex={-1} className="market-terminal-section market-terminal-overview" aria-label="市场总览">
          <MarketMonitorOverviewSection
            metrics={metrics}
            sourceTrace={sourceTrace}
            calendarEvents={calendarEvents}
            calendarGeneratedAt={calendarGeneratedAt}
            calendarStatus={calendarStatus}
            calendarFreshness={calendarFreshness}
            calendarIsLoading={calendarIsLoading}
            calendarIsError={calendarIsError}
            history={history}
            activeTimeframe={historyTimeframe}
            onTimeframeChange={setHistoryTimeframe}
            marketRegimes={marketRegimes}
            agentMarketRegime={agentMarketRegime}
            realtimeRegime={realtimeRegime}
            overviewTitle={pageStatusLabel}
            sourceLabel={sourceLabel}
            latestDate={textOrDash(snapshot.latest_date)}
            isRefreshing={isRefreshing}
          />
        </section>
      )}

      {active === "market-pricing-chain" && (
        <section id="market-pricing-chain" tabIndex={-1} className="market-terminal-section" aria-labelledby="market-pricing-title">
          <h2 id="market-pricing-title" className="sr-only">定价链</h2>
          <MarketMonitorPricingChainSection
            metrics={metrics}
            history={history}
            activeTimeframe={historyTimeframe}
            onTimeframeChange={setHistoryTimeframe}
          />
        </section>
      )}

      {active === "market-cross-asset" && (
        <section id="market-cross-asset" tabIndex={-1} className="market-terminal-section" aria-label="跨资产工作区">
          <MarketMonitorCrossAssetSection metrics={metrics} sourceTrace={sourceTrace} research={agentMarketRegime} phase={phase}
            onRefresh={onRefresh} refreshing={isRefreshing} />
        </section>
      )}

      {active === "market-calendar" && (
        <section id="market-calendar" tabIndex={-1} className="market-terminal-section" aria-labelledby="market-calendar-title">
          <h2 id="market-calendar-title" className="sr-only">事件日历</h2>
          <MarketMonitorCalendarSection
            sourceLabel={sourceLabel}
            latestDate={textOrDash(snapshot.latest_date)}
            events={calendarEvents}
            generatedAt={calendarGeneratedAt}
            calendarStatus={calendarStatus}
            calendarStats={calendarStats}
            calendarFreshness={calendarFreshness}
            eventsIsLoading={calendarIsLoading}
            eventsIsError={calendarIsError}
            realtimeRegime={realtimeRegime}
            primaryDriver={primaryDriver}
            sourceTrace={sourceTrace}
            marketRegimes={marketRegimes}
            agentMarketRegime={agentMarketRegime}
          />
        </section>
      )}

      {active === "market-funds" && (
        <section id="market-funds" tabIndex={-1} className="market-terminal-section" aria-label="资金持仓">
          <MarketFundsSection metrics={metrics} sourceTrace={sourceTrace} onRefreshMonitor={onRefresh} />
        </section>
      )}

      {active === "market-structure" && (
        <section id="market-structure" tabIndex={-1} className="market-terminal-section" aria-label="结构性需求">
          <MarketStructureSection metrics={metrics} sourceTrace={sourceTrace} onRefreshMonitor={onRefresh} />
        </section>
      )}

      <WorkspaceTopicBrief topicKeys={MARKET_RESEARCH_TOPICS[active] ?? []} />
    </FAPageScaffold>
  );
}
