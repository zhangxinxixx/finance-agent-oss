import { useCallback, useEffect, useMemo } from "react";
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchCMEChainWindow, fetchCMEOptionsData, fetchCMEOptionsDates, isCMETradeDate } from "@/adapters/cmeOptions";
import type { CMEOptionsDecisionResponse, CMEOptionsResponse } from "@/types/cme-options";
import { useCMEOptions } from "@/hooks/useCMEOptions";
import { useCMEOptionsDecision } from "@/hooks/useCMEOptionsDecision";

const CME_DATES_QUERY_KEY = ["cme-options", "dates"] as const;
const REFRESH_INTERVAL_MS = 300_000;

function useDateSource(source: "research" | "observation") {
  return useQuery({
    queryKey: [...CME_DATES_QUERY_KEY, source],
    queryFn: ({ signal }) => fetchCMEOptionsDates(source, { signal }),
    staleTime: REFRESH_INTERVAL_MS,
    retry: false,
  });
}

function readableDates(data: string[] | undefined, error: Error | null) {
  // If the server rejects the catalog's identity or withdraws it, drop its old entries.
  const status = error && "status" in error ? error.status : null;
  return status === 404 || status === 409 || status === 410 ? undefined : data;
}

// Legacy decisions can refer to the last usable OI day across a gap. For IV, only show
// published levels from the immediately preceding bulletin, pinned to its original hash.
function usePriorIV(snapshot: CMEOptionsResponse | null, decision: CMEOptionsDecisionResponse | null,
  dates: string[] | null) {
  const source = snapshot?.data_source;
  const day = decision?.meta.previous_trade_date;
  const legacy = snapshot && !snapshot.observation_only && source?.feature_version && source.status !== "UNKNOWN" &&
    snapshot.snapshot_id && decision?.meta.structure_result_id === snapshot.snapshot_id &&
    decision.meta.current_trade_date === snapshot.trade_date && decision.meta.comparison_status === "available" &&
    !decision.expiry_comparison && isCMETradeDate(day) && day < snapshot.trade_date;
  const priorDay = legacy && dates ? dates.find(d => d < snapshot.trade_date) : undefined;
  const date = priorDay && priorDay === day && source?.history_phases?.[day] && source.history_sha256?.[day]
    ? day : undefined;
  const prior = useQuery({
    queryKey: ["cme-options", "prior-iv", snapshot?.snapshot_id, date],
    queryFn: date ? ({ signal }) => fetchCMEOptionsData(date, false, { signal }) : skipToken,
    enabled: !!date, staleTime: 60_000, retry: false,
  });
  if (!legacy) return;
  if (!dates) return { data: null, notice: "暂未核实前一份公告的日期，仅展示本期数据。" };
  if (priorDay && day !== priorDay) {
    return { data: null, notice: `前一份公告（${priorDay}）缺少可比数据，不跨期比较。` };
  }
  if (!date) return;
  if (prior.isLoading) return { data: null, notice: `正在核对 ${date} 的上期公告…` };
  const previous = prior.data;
  if (prior.isError || !previous?.has_data || previous.observation_only) {
    return { data: null, notice: `${date} 的研究快照不可用，仅展示本期数据。` };
  }
  const original = previous.data_source;
  const phase = original.status === "PRELIM" ? "PRELIMINARY" : original.status;
  if (!previous.snapshot_id || previous.snapshot_id === snapshot.snapshot_id ||
      original.product !== source.product || original.feature_version !== source.feature_version ||
      original.feature_revision !== source.feature_revision ||
      original.raw_sha256 !== source.history_sha256?.[date] || phase !== source.history_phases?.[date]) {
    return { data: null, notice: `${date} 的公告版次或模型与本期历史记录不一致，仅展示本期数据。` };
  }
  return { data: previous };
}

export function useCMEOptionsPageData(selectedDate?: string, detail?: "smile" | { expiry?: string; width: number }) {
  const client = useQueryClient();
  const research = useDateSource("research");
  const observations = useDateSource("observation");
  const researchDates = readableDates(research.data, research.error);
  const observationDates = readableDates(observations.data, observations.error);
  const availableDates = useMemo(() => Array.from(new Set([
    ...(researchDates ?? []), ...(observationDates ?? []),
  ])).sort().reverse(), [researchDates, observationDates]);
  const dateReads = [
    { label: "研究报告", query: research, dates: researchDates },
    { label: "公告观测", query: observations, dates: observationDates },
  ];
  const datesError = dateReads.filter(({ query }) => query.error && !query.isFetching)
    .map(({ label, query, dates }) => `${label}日期读取失败（${query.error?.message}）${dates ? "，暂用上次目录" : ""}`).join("。");
  const datesPending = dateReads.filter(({ query, dates }) => query.isFetching && !dates)
    .map(({ label }) => label).join("、");
  const refreshResearchDates = research.refetch;
  const refreshObservationDates = observations.refetch;

  // Fetch snapshot and decision in parallel on mount instead of waiting on slow date discovery.
  const snapshotState = useCMEOptions(selectedDate, true);
  const decisionState = useCMEOptionsDecision(selectedDate, true);
  const snapshot = snapshotState.data;
  const priorIV = usePriorIV(detail === "smile" ? snapshot : null, decisionState.data,
    researchDates && observationDates && !datesError ? availableDates : null);
  const overview = detail === "smile" ? undefined : detail;
  const anchor = snapshot?.parameters?.report_p0 ?? snapshot?.parameters?.p0 ?? snapshot?.parameters?.f_value;
  const windowRequest = overview && snapshot?.has_data && !snapshot.observation_only && anchor != null && snapshot.trade_date !== "unavailable"
    ? { ...overview, date: snapshot.trade_date, anchor } : null;
  const chainWindow = useQuery({
    queryKey: ["cme-options", "window", snapshot?.snapshot_id, windowRequest],
    queryFn: windowRequest ? ({ signal }) =>
      fetchCMEChainWindow(windowRequest.date, windowRequest.expiry, windowRequest.anchor, windowRequest.width, signal) : skipToken,
    enabled: !!windowRequest,
    staleTime: 60_000,
    retry: false,
  });
  const refreshSnapshot = snapshotState.refetch;
  const refreshDecision = decisionState.refetch;
  const reload = useCallback((manual: boolean) => {
    // Explicit refresh supersedes even the first in-flight date discovery.
    if (manual) void client.cancelQueries({ queryKey: CME_DATES_QUERY_KEY });
    void refreshResearchDates({ cancelRefetch: false });
    void refreshObservationDates({ cancelRefetch: false });
    refreshSnapshot();
    refreshDecision();
    void client.invalidateQueries({ queryKey: ["cme-options", "window"] });
    void client.invalidateQueries({ queryKey: ["cme-options", "chain"] });
    void client.invalidateQueries({ queryKey: ["cme-options", "prior-iv"] });
  }, [client, refreshResearchDates, refreshObservationDates, refreshSnapshot, refreshDecision]);
  const refreshCME = useCallback(() => reload(true), [reload]);

  useEffect(() => {
    if (selectedDate !== undefined) return;
    const refreshLatest = () => {
      if (document.visibilityState === "visible") reload(false);
    };
    const timer = window.setInterval(refreshLatest, REFRESH_INTERVAL_MS);
    window.addEventListener("focus", refreshLatest);
    document.addEventListener("visibilitychange", refreshLatest);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refreshLatest);
      document.removeEventListener("visibilitychange", refreshLatest);
    };
  }, [selectedDate, reload]);

  return {
    availableDates,
    selectedDate,
    priorIV,
    chainWindow: windowRequest ? chainWindow : null,
    isDatesLoading: !researchDates && !observationDates && (research.isFetching || observations.isFetching),
    datesPending: (!researchDates && !observationDates) ? null : datesPending || null,
    datesError: datesError || null,
    snapshotState,
    decisionState,
    refreshCME,
  };
}
