import { useCallback, useMemo } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchCMEOptionsData } from "@/adapters/cmeOptions";
import type { CMEOptionsResponse } from "@/types/cme-options";

interface CMEOptionsState {
  data: CMEOptionsResponse | null;
  isLoading: boolean;
  isRefreshing: boolean;
  isError: boolean;
  error: Error | null;
  refetch: () => void;
}

const SNAPSHOT_CACHE_TTL_MS = 60_000;

export function cmeOptionsSnapshotQueryKey(date?: string) {
  return ["cme-options", "snapshot", date ?? "__latest__", { includeObservations: true }] as const;
}

export function useCMEOptions(date?: string, enabled = true): CMEOptionsState {
  const queryClient = useQueryClient();
  const queryKey = useMemo(() => cmeOptionsSnapshotQueryKey(date), [date]);

  const query = useQuery<CMEOptionsResponse, Error>({
    queryKey,
    enabled,
    // Valid date snapshots stay warm for 60s under their own date key; never cache unavailable responses.
    staleTime: (current) => (current.state.data?.source === "unavailable" ? 0 : SNAPSHOT_CACHE_TTL_MS),
    retry: false,
    queryFn: async ({ signal }) => {
      const existing = queryClient.getQueryData<CMEOptionsResponse>(queryKey);
      const nextData = await fetchCMEOptionsData(date, true, { signal });
      // A failed refresh is represented by the adapter as an unavailable
      // read model. Keep the last same-date result visible and expose the
      // failure beside it instead of replacing trusted evidence with an
      // empty response.
      if (nextData.source === "unavailable" && existing && existing.source !== "unavailable") {
        throw new Error(nextData.error_reason || "CME 期权结构刷新失败");
      }
      return nextData;
    },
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
      ? (query.error instanceof Error ? query.error : new Error("加载 CME Options 数据失败"))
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
