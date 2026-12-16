import { useQuery } from "@tanstack/react-query";
import {
  fetchMarketFundsSummary,
  fetchMarketStructureSummary,
  type MarketFundsSummaryResponse,
  type MarketStructureSummaryResponse,
} from "@/adapters/marketFunds";

export interface UseMarketAsyncState<T> {
  data: T | null;
  isLoading: boolean;
  isRefreshing: boolean;
  error: Error | null;
  refetch: () => void;
}

function useMarketSummaryResource<T>(
  resource: "funds" | "structure",
  fetcher: (init?: RequestInit) => Promise<T>,
): UseMarketAsyncState<T> {
  const query = useQuery({
    queryKey: ["market-summary", resource],
    queryFn: ({ signal }) => fetcher({ signal }),
    retry: false,
  });
  return {
    data: query.data ?? null,
    isLoading: query.isLoading,
    isRefreshing: query.isRefetching,
    error: query.isFetching ? null : query.error,
    refetch: query.refetch,
  };
}

export function useMarketFunds(): UseMarketAsyncState<MarketFundsSummaryResponse> {
  return useMarketSummaryResource("funds", fetchMarketFundsSummary);
}

export function useMarketStructure(): UseMarketAsyncState<MarketStructureSummaryResponse> {
  return useMarketSummaryResource("structure", fetchMarketStructureSummary);
}
