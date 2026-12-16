import { skipToken, useQuery } from "@tanstack/react-query";
import { fetchIntradayDay, fetchIntradayLatest } from "@/adapters/intradayPlan";

export function useIntradayPlan(enabled: boolean) {
  return useQuery({
    queryKey: ["intraday-plan", "XAUUSD", "latest"],
    queryFn: enabled ? ({ signal }) => fetchIntradayLatest(signal) : skipToken,
    staleTime: 120_000,
    refetchInterval: 300_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
  });
}

export function useIntradayPlanDay(day: string | null, latestBatchId: string) {
  return useQuery({
    queryKey: ["intraday-plan", "XAUUSD", day, latestBatchId],
    queryFn: day ? ({ signal }) => fetchIntradayDay(day, signal) : skipToken,
  });
}
