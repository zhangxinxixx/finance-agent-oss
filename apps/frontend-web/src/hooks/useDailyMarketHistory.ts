import { useQuery } from "@tanstack/react-query";
import { fetchMarketMonitorHistory } from "@/adapters/marketMonitor";
import { marketHistoryKey } from "./researchQueryKeys";

export function useDailyMarketHistory(timeframe: "1W" | "1M", enabled = true) {
  const limit = timeframe === "1W" ? 7 : 30;
  const history = useQuery({
    queryKey: marketHistoryKey(timeframe, limit),
    queryFn: ({ signal }) => fetchMarketMonitorHistory(timeframe, limit, { signal }),
    enabled, staleTime: 60_000,
    retry: false,
  });
  const { data } = history;
  const issue = history.isError ? "历史行情读取失败"
    : data?.normalization_errors?.[0] ?? (data && (data.timeframe !== timeframe || data.source_timeframe !== "1d")
      ? "历史数据的窗口或频率不符" : null);
  return { data: issue ? undefined : data, issue, isFetching: history.isFetching, refetch: history.refetch };
}
