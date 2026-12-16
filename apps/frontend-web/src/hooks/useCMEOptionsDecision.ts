import { useCallback, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchCMEOptionsDecision } from "@/adapters/cmeOptions";
import type { CMEOptionsDecisionResponse } from "@/types/cme-options";

interface CMEOptionsDecisionState {
  data: CMEOptionsDecisionResponse | null;
  isLoading: boolean;
  isRefreshing: boolean;
  isError: boolean;
  error: Error | null;
  refetch: () => void;
}

const DECISION_CACHE_TTL_MS = 60_000;

export function cmeOptionsDecisionQueryKey(date?: string) {
  return ["cme-options", "decision", date ?? "__latest__"] as const;
}

export function useCMEOptionsDecision(date?: string, enabled = true): CMEOptionsDecisionState {
  const queryKey = useMemo(() => cmeOptionsDecisionQueryKey(date), [date]);

  const query = useQuery<CMEOptionsDecisionResponse, Error>({
    queryKey,
    enabled,
    staleTime: DECISION_CACHE_TTL_MS,
    retry: false,
    queryFn: ({ signal }) => fetchCMEOptionsDecision(date, { signal }),
  });

  const queryRefetch = query.refetch;
  const refetch = useCallback(() => {
    if (!enabled) return;
    void queryRefetch({ cancelRefetch: true });
  }, [enabled, queryRefetch]);

  if (!enabled) {
    return {
      data: null,
      isLoading: false,
      isRefreshing: false,
      isError: false,
      error: null,
      refetch,
    };
  }

  const data = query.data ?? null;
  const hasData = data !== null;
  const isFetching = query.isFetching;
  const error = isFetching
    ? null
    : query.error
      ? (query.error instanceof Error ? query.error : new Error("加载 CME Options 决策数据失败"))
      : null;

  return {
    data,
    isLoading: !hasData && (query.isPending || isFetching),
    isRefreshing: hasData && isFetching,
    isError: error !== null,
    error,
    refetch,
  };
}
