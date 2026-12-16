import { useCallback, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { CMEOptionsDecisionResponse } from "@/types/cme-options";
import type {
  WorkbenchCalendarData,
  WorkbenchEvidenceSource,
  WorkbenchEvidenceState,
  WorkbenchFedWatchLatest,
  WorkbenchFedWatchSnapshot,
} from "./useWorkbenchEvidence";
import {
  normalizeMacroFedWatchHistory,
  normalizeMacroFedWatchLatest,
  fetchMacroFedWatchHistory,
  fetchMacroFedWatchLatest,
  fetchMacroHistory,
  fetchMarketLiquidityLatest,
  fetchMarketMacroLatest,
} from "@/adapters/macroDetail";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { LiquidityReadModel, MacroLatestResponse } from "@/types/market-monitor";
import { fedWatchHistoryKey, fedWatchLatestKey, marketHistoryKey, observedKey } from "./researchQueryKeys";

const MACRO_DETAIL_STALE_MS = 60_000;

export const MACRO_DETAIL_KEYS = {
  history: marketHistoryKey("1M", 30),
  macro: ["macro-detail", "macro"] as const,
  liquidity: ["macro-detail", "liquidity"] as const,
  fedwatchLatest: fedWatchLatestKey,
  fedwatchHistory: fedWatchHistoryKey(30, "full"),
};

function emptySource<T>(isLoading = false): WorkbenchEvidenceSource<T> {
  return { data: null, isLoading, error: null };
}

const asError = (cause: unknown, fallback: string): Error => (
  cause instanceof Error ? cause : new Error(fallback)
);

function toEvidenceSource<T>(
  query: {
    data: T | undefined;
    isFetching: boolean;
    isPending: boolean;
    error: Error | null;
  },
  fallbackMessage: string,
): WorkbenchEvidenceSource<T> {
  return {
    data: query.data ?? null,
    isLoading: query.isFetching || query.isPending,
    error: query.isFetching
      ? null
      : query.error
        ? asError(query.error, fallbackMessage)
        : null,
  };
}

export function useMacroDetailEvidence(enabled = true): WorkbenchEvidenceState {
  const queryClient = useQueryClient();

  const historyQuery = useQuery<MarketMonitorHistoryResponse, Error>({
    queryKey: observedKey(MACRO_DETAIL_KEYS.history, enabled),
    queryFn: ({ signal }) => fetchMacroHistory(signal),
    enabled,
    staleTime: MACRO_DETAIL_STALE_MS,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  const macroQuery = useQuery<MacroLatestResponse, Error>({
    queryKey: observedKey(MACRO_DETAIL_KEYS.macro, enabled),
    queryFn: ({ signal }) => fetchMarketMacroLatest(signal),
    enabled,
    staleTime: MACRO_DETAIL_STALE_MS,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  const liquidityQuery = useQuery<LiquidityReadModel, Error>({
    queryKey: observedKey(MACRO_DETAIL_KEYS.liquidity, enabled),
    queryFn: ({ signal }) => fetchMarketLiquidityLatest(signal),
    enabled,
    staleTime: MACRO_DETAIL_STALE_MS,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  const fedwatchLatestQuery = useQuery({
    queryKey: observedKey(MACRO_DETAIL_KEYS.fedwatchLatest, enabled),
    queryFn: ({ signal }) => fetchMacroFedWatchLatest(signal),
    select: normalizeMacroFedWatchLatest,
    enabled,
    staleTime: MACRO_DETAIL_STALE_MS,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  const fedwatchHistoryQuery = useQuery({
    queryKey: observedKey(MACRO_DETAIL_KEYS.fedwatchHistory, enabled),
    queryFn: ({ signal }) => fetchMacroFedWatchHistory(30, signal),
    select: normalizeMacroFedWatchHistory,
    enabled,
    staleTime: MACRO_DETAIL_STALE_MS,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  useEffect(() => {
    if (!enabled) return undefined;

    const refreshLatestWhenVisible = () => {
      if (document.visibilityState === "visible") {
        void queryClient.refetchQueries(
          { queryKey: MACRO_DETAIL_KEYS.fedwatchLatest, exact: true, type: "active" },
          { cancelRefetch: false },
        );
        void queryClient.refetchQueries(
          { queryKey: MACRO_DETAIL_KEYS.liquidity, exact: true, type: "active" },
          { cancelRefetch: false },
        );
      }
    };

    const interval = window.setInterval(refreshLatestWhenVisible, MACRO_DETAIL_STALE_MS);
    window.addEventListener("focus", refreshLatestWhenVisible);
    document.addEventListener("visibilitychange", refreshLatestWhenVisible);

    return () => {
      window.clearInterval(interval);
      window.removeEventListener("focus", refreshLatestWhenVisible);
      document.removeEventListener("visibilitychange", refreshLatestWhenVisible);
    };
  }, [enabled, queryClient]);

  const refetch = useCallback(() => {
    if (!enabled) return;
    for (const queryKey of Object.values(MACRO_DETAIL_KEYS)) {
      void queryClient.refetchQueries({ queryKey, exact: true, type: "active" });
    }
  }, [enabled, queryClient]);

  if (!enabled) {
    return {
      loading: false,
      fetchedAt: null,
      history: emptySource<MarketMonitorHistoryResponse>(false),
      macro: emptySource<MacroLatestResponse>(false),
      liquidity: emptySource<LiquidityReadModel>(false),
      fedwatch: {
        ...emptySource<WorkbenchFedWatchLatest>(false),
        history: emptySource<WorkbenchFedWatchSnapshot[]>(false),
      },
      // The macro page does not request unrelated CME or calendar sources. The
      // shared evidence chart contract keeps these fields inert for this route.
      cme: emptySource<CMEOptionsDecisionResponse>(),
      calendar: emptySource<WorkbenchCalendarData>(),
      refetch,
    };
  }

  const allQueries = [
    historyQuery,
    macroQuery,
    liquidityQuery,
    fedwatchLatestQuery,
    fedwatchHistoryQuery,
  ];
  const loading = allQueries.some((query) => query.isPending);
  const latestUpdatedAt = Math.max(...allQueries.map((query) => query.dataUpdatedAt));

  return {
    loading,
    fetchedAt: latestUpdatedAt > 0 ? new Date(latestUpdatedAt).toISOString() : null,
    history: toEvidenceSource(historyQuery, "宏观数据读取失败"),
    macro: toEvidenceSource(macroQuery, "宏观数据读取失败"),
    liquidity: toEvidenceSource(liquidityQuery, "宏观数据读取失败"),
    fedwatch: {
      ...toEvidenceSource(fedwatchLatestQuery, "宏观数据读取失败"),
      history: toEvidenceSource(fedwatchHistoryQuery, "宏观数据读取失败"),
    },
    cme: emptySource<CMEOptionsDecisionResponse>(),
    calendar: emptySource<WorkbenchCalendarData>(),
    refetch,
  };
}
