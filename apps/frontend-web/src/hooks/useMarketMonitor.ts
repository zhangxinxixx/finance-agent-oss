import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { normalizeCrossAssetCalendar, fetchMarketMonitorData, fetchMarketMonitorHistory, type MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import { marketHistoryKey, observedKey } from "./researchQueryKeys";
import { calendarSummaryQuery } from "@/adapters/calendarSummary";
import type { CrossAssetWindow, MarketMonitorResponse } from "@/types/market-monitor";

export type MarketMonitorHistoryTimeframe = "15M" | "30M" | "1H" | "4H" | "1D" | "1W" | "1M" | "3M" | "6M" | "1Y";

/** History is keyed by its exact trading window. Calendar events span all windows. */
export function useCrossAssetMonitor() {
  const [window, setWindow] = useState<CrossAssetWindow>("30D");
  const limit = window === "30D" ? 30 : 90;
  const history = useQuery({
    queryKey: marketHistoryKey(window, limit),
    queryFn: ({ signal }) => fetchMarketMonitorHistory(window, limit, { signal }),
    staleTime: 60_000,
    retry: false,
  });
  const calendar = useQuery({ ...calendarSummaryQuery, select: normalizeCrossAssetCalendar });
  return {
    window, setWindow,
    history: history.isFetching || history.isError ? null : history.data ?? null,
    calendar: calendar.isFetching || calendar.isError ? null : calendar.data ?? null,
    historyLoading: history.isPending || history.isFetching,
    calendarLoading: calendar.isPending || calendar.isFetching,
    historyError: !history.isFetching && history.isError ? "历史窗口读取失败，请重试。" : null,
    calendarError: !calendar.isFetching && calendar.isError ? "事件来源读取失败，无法定位事件。" : null,
    refetch: () => {
      void history.refetch();
      void calendar.refetch();
    },
  };
}

interface MarketMonitorState {
  data: MarketMonitorResponse | null;
  history: MarketMonitorHistoryResponse | null;
  historyTimeframe: MarketMonitorHistoryTimeframe;
  isLoading: boolean;
  isRefreshing: boolean;
  isError: boolean;
  error: Error | null;
  historyError: Error | null;
  refetch: () => void;
  setHistoryTimeframe: (timeframe: MarketMonitorHistoryTimeframe) => void;
}

export function useMarketMonitor(initialTimeframe: MarketMonitorHistoryTimeframe = "1D", includeHistory = true): MarketMonitorState {
  const [historyTimeframe, setHistoryTimeframe] = useState(initialTimeframe);
  const overview = useQuery({
    queryKey: ["market-monitor"],
    queryFn: ({ signal }) => fetchMarketMonitorData({ signal }),
    retry: false,
  });
  const history = useQuery({
    enabled: includeHistory,
    queryKey: observedKey(marketHistoryKey(historyTimeframe, 30), includeHistory),
    queryFn: ({ signal }) => fetchMarketMonitorHistory(historyTimeframe, 30, { signal }),
    staleTime: 60_000,
    retry: false,
  });
  const hasResult = overview.data !== undefined || (includeHistory && history.data !== undefined);
  const fetching = overview.isFetching || (includeHistory && history.isFetching);
  const error = overview.isFetching ? null : overview.error;

  return {
    data: overview.data ?? null,
    history: includeHistory ? history.data ?? null : null,
    historyTimeframe,
    isLoading: !hasResult && fetching,
    isRefreshing: hasResult && fetching,
    isError: error !== null,
    error,
    historyError: !includeHistory || history.isFetching ? null : history.error,
    refetch: () => {
      void overview.refetch();
      if (includeHistory) void history.refetch();
    },
    setHistoryTimeframe,
  };
}
