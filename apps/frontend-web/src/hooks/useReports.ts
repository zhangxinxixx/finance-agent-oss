import { useCallback, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchReportsDates, fetchReportsIndex } from "@/adapters/reports";
import type {
  ReportDateItem,
  ReportIndexItem,
  ReportsDatesResponse,
  ReportsIndexResponse,
} from "@/types/reports";

interface ReportsState {
  asset: string;
  dates: ReportDateItem[];
  indexItems: ReportIndexItem[];
  finalReportItems: ReportIndexItem[];
  indexLoading: boolean;
  indexError: Error | null;
  indexHasLoaded: boolean;
  indexReadAt: string | null;
  datesLoading: boolean;
  datesError: Error | null;
  datesHasLoaded: boolean;
  datesReadAt: string | null;
  refetch: () => void;
}

function filterFinalReports(reports: ReportIndexItem[]): ReportIndexItem[] {
  return reports.filter((item) => item.type === "final_report");
}

function normalizeAsset(indexData: ReportsIndexResponse | null, datesData: ReportsDatesResponse | null): string {
  return indexData?.asset ?? datesData?.asset ?? "—";
}

// The read time belongs to this response, including when it is served from the tab cache.
async function read<T>(load: () => Promise<T>) {
  const payload = await load();
  return { payload, readAt: new Date().toISOString() };
}

export function reportsIndexQuery(registeredOnly = false, reportType?: string) {
  const params = { registeredOnly, reportType };
  return {
    queryKey: ["reports", "index", params] as const,
    queryFn: ({ signal }: { signal: AbortSignal }) => read(() => fetchReportsIndex(params, signal)),
    retry: false,
  };
}

export function useReports({ enabled = true, prioritizeIndex = false, includeDates = true, registeredOnly = false } = {}): ReportsState {
  const index = useQuery({ ...reportsIndexQuery(registeredOnly), enabled });
  const dates = useQuery({
    queryKey: ["reports", "dates"],
    queryFn: ({ signal }) => read(() => fetchReportsDates(signal)),
    enabled: enabled && includeDates && (!prioritizeIndex || index.isFetched),
    retry: false,
  });
  const { refetch: refetchIndex } = index;
  const { refetch: refetchDates } = dates;
  const refetch = useCallback(() => {
    if (!enabled) return;
    void refetchIndex();
    if (includeDates) void refetchDates();
  }, [enabled, refetchIndex, refetchDates, includeDates]);

  const reports = index.data?.payload.reports;
  const finalReportItems = useMemo(() => filterFinalReports(reports ?? []), [reports]);

  return {
    asset: normalizeAsset(index.data?.payload ?? null, dates.data?.payload ?? null),
    dates: dates.data?.payload.dates ?? [],
    indexItems: reports ?? [],
    finalReportItems,
    indexLoading: enabled && (index.isPending || index.isFetching),
    indexError: index.isFetching ? null : index.error,
    indexHasLoaded: Boolean(index.data),
    indexReadAt: index.data?.readAt ?? null,
    datesLoading: enabled && includeDates && (dates.isPending || dates.isFetching),
    datesError: dates.isFetching ? null : dates.error,
    datesHasLoaded: Boolean(dates.data),
    datesReadAt: dates.data?.readAt ?? null,
    refetch,
  };
}
