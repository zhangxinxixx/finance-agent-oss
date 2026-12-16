import { useQuery } from "@tanstack/react-query";
import { calendarSummaryQuery, type Jin10CalendarEvent, type Jin10CalendarStats, type Jin10CalendarFreshness } from "@/adapters/calendarSummary";
import { observedKey } from "./researchQueryKeys";

export { calendarSummaryQuery, type Jin10CalendarEvent, type Jin10CalendarStats, type Jin10CalendarFreshness } from "@/adapters/calendarSummary";

interface Jin10CalendarState {
  data: Jin10CalendarEvent[];
  generatedAt: string | null;
  status: string;
  stats: Jin10CalendarStats | null;
  freshness: Jin10CalendarFreshness | null;
  isLoading: boolean;
  isError: boolean;
  refetch: () => void;
}

export function useJin10Calendar(enabled = true): Jin10CalendarState {
  const query = useQuery({ ...calendarSummaryQuery, queryKey: observedKey(calendarSummaryQuery.queryKey, enabled), enabled });
  const result = query.data;
  return {
    data: result?.events ?? [],
    generatedAt: result?.generated_at ?? null,
    status: query.isError ? "error" : result?.status ?? (result ? "ok" : "loading"),
    stats: result?.stats ?? null,
    freshness: result?.freshness ?? null,
    isLoading: enabled && (query.isPending || query.isFetching),
    isError: query.isError || result?.status === "error",
    refetch: () => { void query.refetch(); },
  };
}
