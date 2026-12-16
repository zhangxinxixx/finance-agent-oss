import "@/styles/v322-market.css";
import { useLocation } from "react-router-dom";
import { MarketExpectations, MarketMonitorPageContent } from "@/components/market-monitor/MarketMonitorPageContent";
import {
  MarketMonitorPageLoadingState,
} from "@/components/market-monitor/MarketMonitorPageStates";
import { useJin10Calendar } from "@/hooks/useJin10Calendar";
import { useMarketMonitor } from "@/hooks/useMarketMonitor";
import { buildMarketMonitorPageModel } from "@/components/market-monitor/marketMonitorPageModel";
import { resolveMarketSection } from "@/components/market-monitor/MarketSectionNav";
import { SavedFedWatchPanel } from "@/components/market-monitor/SavedFedWatchPanel";
import { MarketFactorWorkspace } from "@/components/market-monitor/MarketFactorWorkspace";
import { GoldOrderflowStudy } from "@/components/market-monitor/GoldOrderflowStudy";

export function MarketMonitorPage() {
  const { hash, search } = useLocation();
  const section = resolveMarketSection(hash, search);
  if (section === "market-factors") return <MarketFactorWorkspace />;
  if (section === "market-orderflow") return <GoldOrderflowStudy />;
  const params = new URLSearchParams(search);
  if (section === "market-policy" && (params.has("policy_at") || params.has("policy_result_at"))) {
    return <SavedFedWatchPanel snapshotId={params.get("policy_at")} resultAsOf={params.get("policy_result_at")}
      meeting={params.get("meeting")} />;
  }
  if (section === "market-odds" || section === "market-policy") return <MarketExpectations active={section} />;
  return <MarketMonitorSnapshotPage section={section} />;
}

function MarketMonitorSnapshotPage({ section }: { section: string }) {
  const showCalendar = section === "market-overview" || section === "market-calendar";
  const {
    data,
    history,
    historyTimeframe,
    setHistoryTimeframe,
    isLoading,
    isRefreshing,
    isError,
    error,
    historyError,
    refetch,
  } = useMarketMonitor("1D", section === "market-overview" || section === "market-pricing-chain");
  const calendar = useJin10Calendar(showCalendar);
  const {
    snapshot, metrics, marketRegimes, sourceTrace, realtimeRegime, primaryDriver,
    agentMarketRegime, sourceLabel, pageStatusLabel, hasExistingResult,
  } = buildMarketMonitorPageModel({ data, history, isLoading, isRefreshing, isError });
  if (isLoading && !hasExistingResult) {
    return <MarketMonitorPageLoadingState />;
  }

  return (
    <MarketMonitorPageContent
      active={section}
      hasExistingResult={hasExistingResult}
      pageStatusLabel={pageStatusLabel}
      sourceLabel={sourceLabel}
      errorReason={snapshot.error_reason}
      source={snapshot.source}
      snapshot={snapshot}
      metrics={metrics}
      marketRegimes={marketRegimes}
      sourceTrace={sourceTrace}
      calendarEvents={calendar.data}
      calendarGeneratedAt={calendar.generatedAt}
      calendarStatus={calendar.status}
      calendarStats={calendar.stats}
      calendarFreshness={calendar.freshness}
      calendarIsLoading={calendar.isLoading}
      calendarIsError={calendar.isError}
      requestError={error?.message ?? null}
      historyError={historyError?.message ?? null}
      isRefreshing={isRefreshing}
      realtimeRegime={realtimeRegime}
      primaryDriver={primaryDriver}
      agentMarketRegime={agentMarketRegime}
      history={history}
      historyTimeframe={historyTimeframe}
      setHistoryTimeframe={setHistoryTimeframe}
      onRefresh={() => { refetch(); if (showCalendar) calendar.refetch(); }}
    />
  );
}

export default MarketMonitorPage;
