import { useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { calendarSummaryQuery } from "@/adapters/calendarSummary";
import { cmeOptionsDecisionQueryKey } from "./useCMEOptionsDecision";
import { fedWatchHistoryKey, fedWatchLatestKey, marketHistoryKey, observedKey } from "./researchQueryKeys";
import { fetchCMEOptionsDecision } from "@/adapters/cmeOptions";
import { fetchMarketMonitorHistory, type MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { CMEOptionsDecisionResponse } from "@/types/cme-options";
import type { FedWatchMeeting } from "@/hooks/useFedWatch";
import type { LiquidityReadModel, MacroLatestResponse } from "@/types/market-monitor";
import { fetchMacroFedWatchLatest, fetchMacroFedWatchHistory, fetchMarketLiquidityLatest } from "@/adapters/macroDetail";

export interface WorkbenchFedWatchSnapshot {
  result_as_of?: string | null;
  source_as_of?: string | null;
  snapshot_id: string | null;
  as_of: string | null;
  status: string | null;
  meetings: FedWatchMeeting[];
  current_target_range: { lower: number | null; upper: number | null; midpoint: number | null; effective_at: string | null; published_at: string | null } | null;
}

export interface WorkbenchFedWatchLatest extends WorkbenchFedWatchSnapshot {
  source_health: { status: string; reason?: string | null };
  next_meeting: FedWatchMeeting | null;
  year_end: FedWatchMeeting | null;
  repricing: { direction: string | null; strength: string | null } | null;
}

export interface WorkbenchCalendarEvent {
  title: string;
  pub_time: string | null;
  event_date: string | null;
  star: number | null;
  actual: string | null;
  consensus: string | null;
  previous: string | null;
  affect_txt: string | null;
  release_state: "upcoming" | "released" | "pending" | null;
  is_high_impact: boolean;
}

export interface WorkbenchCalendarData {
  generated_at: string | null;
  status: string;
  events: WorkbenchCalendarEvent[];
  freshness: { is_stale: boolean; reason: string; cache_age_seconds: number | null } | null;
}

export interface WorkbenchEvidenceSource<T> {
  data: T | null;
  isLoading: boolean;
  error: Error | null;
}

export interface WorkbenchEvidenceState {
  loading: boolean;
  fetchedAt: string | null;
  history: WorkbenchEvidenceSource<MarketMonitorHistoryResponse>;
  /** Macro latest is optional so the shared workspace contract stays compatible. */
  macro?: WorkbenchEvidenceSource<MacroLatestResponse>;
  /** Background liquidity view is optional for non-macro workspace consumers. */
  liquidity?: WorkbenchEvidenceSource<LiquidityReadModel>;
  fedwatch: WorkbenchEvidenceSource<WorkbenchFedWatchLatest> & { history: WorkbenchEvidenceSource<WorkbenchFedWatchSnapshot[]> };
  cme: WorkbenchEvidenceSource<CMEOptionsDecisionResponse>;
  calendar: WorkbenchEvidenceSource<WorkbenchCalendarData>;
  refetch: () => void;
}

const asRecord = (value: unknown): Record<string, unknown> => (
  value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {}
);

const asString = (value: unknown): string | null => typeof value === "string" && value.trim() ? value : null;

const asNumber = (value: unknown): number | null => typeof value === "number" && Number.isFinite(value) ? value : null;

const asDisplayValue = (value: unknown): string | null => {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return asString(value);
};

function asMeeting(value: unknown): FedWatchMeeting | null {
  const raw = asRecord(value);
  const bins = Array.isArray(raw.bins) ? raw.bins.map(item => {
    const row = asRecord(item);
    const targetLow = asNumber(row.target_low), targetHigh = asNumber(row.target_high), probability = asNumber(row.probability);
    return targetLow !== null && targetHigh !== null && probability !== null && probability >= 0 && probability <= 1
      ? { target_low: targetLow, target_high: targetHigh, probability } : null;
  }).filter((item): item is { target_low: number; target_high: number; probability: number } => item !== null) : [];
  const comparisonRaw = asRecord(raw.comparisons);
  const comparisons = Object.fromEntries(["1d", "1w", "1m"].map(window => {
    const comparison = asRecord(comparisonRaw[window]);
    return [window, { expected_rate_delta_bp: asNumber(comparison.expected_rate_delta_bp) }];
  }));
  const meetingDate = asString(raw.meeting_date) ?? asString(raw.date);
  if (!meetingDate) return null;
  return {
    meeting_date: meetingDate,
    expected_rate_pct: asNumber(raw.expected_rate_pct),
    expected_change_bp: asNumber(raw.expected_change_bp),
    cut_probability: asNumber(raw.cut_probability),
    hold_probability: asNumber(raw.hold_probability),
    hike_probability: asNumber(raw.hike_probability),
    prob_below_current_target: asNumber(raw.prob_below_current_target),
    prob_at_current_target: asNumber(raw.prob_at_current_target),
    prob_above_current_target: asNumber(raw.prob_above_current_target),
    comparisons,
    bins,
  };
}

function meetingList(value: unknown): FedWatchMeeting[] {
  return Array.isArray(value) ? value.map(asMeeting).filter((item): item is FedWatchMeeting => item !== null) : [];
}

function targetRange(value: unknown): WorkbenchFedWatchSnapshot["current_target_range"] {
  const raw = asRecord(value);
  if (!Object.keys(raw).length) return null;
  return {
    lower: asNumber(raw.lower ?? raw.target_low),
    upper: asNumber(raw.upper ?? raw.target_high),
    midpoint: asNumber(raw.midpoint ?? raw.current_target_midpoint),
    effective_at: asString(raw.effective_at),
    published_at: asString(raw.published_at),
  };
}

function normalizeFedWatchLatest(value: unknown): WorkbenchFedWatchLatest {
  const raw = asRecord(value);
  const factor = asRecord(raw.factor);
  const path = asRecord(factor.market_implied_path);
  const meetings = meetingList(path.meetings);
  const nextMeeting = asMeeting(raw.next_meeting) ?? asMeeting(path.next_meeting) ?? meetings[0] ?? null;
  const yearEnd = asMeeting(raw.year_end) ?? asMeeting(path.year_end) ?? null;
  const health = asRecord(raw.source_health);
  const repricing = asRecord(raw.repricing ?? factor.repricing);
  return {
    snapshot_id: asString(raw.snapshot_id),
    as_of: asString(raw.as_of),
    status: asString(raw.status) ?? asString(factor.status),
    source_health: { status: asString(health.status) ?? "missing", reason: asString(health.reason) },
    next_meeting: nextMeeting,
    year_end: yearEnd,
    meetings,
    current_target_range: targetRange(raw.official_policy ?? factor.official_policy ?? path.current_target_range),
    repricing: Object.keys(repricing).length ? { direction: asString(repricing.direction), strength: asString(repricing.strength) } : null,
  };
}

function normalizeFedWatchHistory(value: unknown): WorkbenchFedWatchSnapshot[] {
  const raw = asRecord(value);
  const rows = Array.isArray(raw.items) ? raw.items : Array.isArray(value) ? value : [];
  return rows.map(item => {
    const row = asRecord(item);
    return {
      snapshot_id: asString(row.snapshot_id),
      as_of: asString(row.as_of),
      status: asString(row.status),
      meetings: meetingList(row.meetings),
      current_target_range: targetRange(row.official_policy ?? row.current_target_range),
    };
  }).filter(row => row.meetings.length > 0 || row.as_of !== null);
}

function normalizeCalendar(value: unknown): WorkbenchCalendarData {
  const raw = asRecord(value);
  const freshnessRaw = asRecord(raw.freshness);
  const events = Array.isArray(raw.events) ? raw.events.map(item => {
    const row = asRecord(item);
    const state = row.release_state === "upcoming" || row.release_state === "released" || row.release_state === "pending"
      ? row.release_state : null;
    return {
      title: asString(row.title) ?? "未提供事件标题",
      pub_time: asString(row.pub_time),
      event_date: asString(row.event_date),
      star: asNumber(row.star),
      actual: asDisplayValue(row.actual),
      consensus: asDisplayValue(row.consensus),
      previous: asDisplayValue(row.previous),
      affect_txt: asString(row.affect_txt),
      release_state: state,
      is_high_impact: row.is_high_impact === true,
    } satisfies WorkbenchCalendarEvent;
  }).filter(row => row.pub_time !== null || row.event_date !== null) : [];
  return {
    generated_at: asString(raw.generated_at),
    status: asString(raw.status) ?? "unavailable",
    events,
    freshness: Object.keys(freshnessRaw).length ? {
      is_stale: freshnessRaw.is_stale === true,
      reason: asString(freshnessRaw.reason) ?? "",
      cache_age_seconds: asNumber(freshnessRaw.cache_age_seconds) ?? asNumber(freshnessRaw.age_seconds),
    } : null,
  };
}

function source<T>(data: T | null = null, isLoading = false, error: Error | null = null): WorkbenchEvidenceSource<T> {
  return { data, isLoading, error };
}

function evidenceSource<T>(
  query: { data?: T; isFetching: boolean; isPending: boolean; error: Error | null },
  enabled: boolean,
): WorkbenchEvidenceSource<T> {
  return enabled ? source(query.data ?? null, query.isFetching || query.isPending, query.isFetching ? null : query.error) : source<T>();
}

export function useWorkbenchEvidence(enabled = true, deferHistory = false): WorkbenchEvidenceState {
  const options = { enabled, retry: false, staleTime: 60_000, refetchOnWindowFocus: false, refetchOnReconnect: false };
  const history = useQuery({
    ...options,
    queryKey: observedKey(marketHistoryKey("1M", 30), enabled),
    queryFn: ({ signal }) => fetchMarketMonitorHistory("1M", 30, { signal }),
  });
  const latest = useQuery({
    ...options,
    queryKey: observedKey(fedWatchLatestKey, enabled),
    queryFn: ({ signal }) => fetchMacroFedWatchLatest(signal),
    select: normalizeFedWatchLatest,
  });
  const cme = useQuery({
    ...options,
    queryKey: observedKey(cmeOptionsDecisionQueryKey(), enabled),
    queryFn: ({ signal }) => fetchCMEOptionsDecision(undefined, { signal }),
  });
  const calendar = useQuery({
    ...calendarSummaryQuery,
    ...options,
    queryKey: observedKey(calendarSummaryQuery.queryKey, enabled),
    select: normalizeCalendar,
  });

  // The large archive starts after the first workspace read and is excluded
  // from visibility refreshes and polling.
  const readArchive = enabled && !deferHistory;
  const archive = useQuery({
    ...options,
    enabled: readArchive,
    queryKey: observedKey(fedWatchHistoryKey(30, "full"), readArchive),
    queryFn: ({ signal }) => fetchMacroFedWatchHistory(30, signal),
    select: normalizeFedWatchHistory,
  });

  const { refetch: refreshHistory } = history;
  const { refetch: refreshLatest } = latest;
  const { refetch: refreshCme } = cme;
  const { refetch: refreshCalendar } = calendar;
  const { refetch: refreshArchive } = archive;
  const refreshCurrent = useCallback((cancelRefetch: boolean) => {
    if (!enabled) return;
    for (const refresh of [refreshHistory, refreshLatest, refreshCme, refreshCalendar]) {
      void refresh({ cancelRefetch });
    }
  }, [enabled, refreshHistory, refreshLatest, refreshCme, refreshCalendar]);

  useEffect(() => {
    if (!enabled) return;
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") refreshCurrent(false);
    };
    const interval = window.setInterval(refreshWhenVisible, 60_000);
    window.addEventListener("focus", refreshWhenVisible);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener("focus", refreshWhenVisible);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [enabled, refreshCurrent]);

  const refetch = useCallback(() => {
    refreshCurrent(true);
    if (readArchive) void refreshArchive();
  }, [refreshCurrent, readArchive, refreshArchive]);

  const current = [history, latest, cme, calendar];
  const updatedAt = Math.max(...current.map(query => Math.max(query.dataUpdatedAt, query.errorUpdatedAt)));
  return {
    loading: enabled && current.some(query => query.isFetching || query.isPending),
    fetchedAt: enabled && updatedAt ? new Date(updatedAt).toISOString() : null,
    history: evidenceSource(history, enabled),
    fedwatch: {
      ...evidenceSource(latest, enabled),
      history: deferHistory ? source<WorkbenchFedWatchSnapshot[]>(null, enabled) : evidenceSource(archive, enabled),
    },
    cme: evidenceSource(cme, enabled),
    calendar: evidenceSource(calendar, enabled),
    refetch,
  };
}

/** Independently retained liquidity read; existing four-source consumers stay stable. */
export function useWorkbenchLiquidity(enabled = true) {
  const [reload, setReload] = useState(0);
  const [state, setState] = useState(() => source<LiquidityReadModel>(null, enabled));
  const refetch = useCallback(() => setReload(value => value + 1), []);
  useEffect(() => {
    if (!enabled) { setState(source<LiquidityReadModel>()); return; }
    let cancelled = false, pending = false;
    const controllers = new Set<AbortController>();
    const load = async () => {
      if (pending || cancelled) return;
      pending = true;
      const controller = new AbortController(); controllers.add(controller);
      setState(previous => ({ ...previous, isLoading: true, error: null }));
      try {
        const data = await fetchMarketLiquidityLatest(controller.signal);
        if (!cancelled) setState(source(data));
      } catch (cause) {
        if (!cancelled) setState(previous => ({ ...previous, isLoading: false, error: cause instanceof Error ? cause : new Error('流动性读取失败') }));
      } finally { pending = false; controllers.delete(controller); }
    };
    void load();
    const visible = () => { if (document.visibilityState === 'visible') void load(); };
    const timer = window.setInterval(visible, 60_000);
    window.addEventListener('focus', visible); document.addEventListener('visibilitychange', visible);
    return () => { cancelled = true; controllers.forEach(c => c.abort()); window.clearInterval(timer); window.removeEventListener('focus', visible); document.removeEventListener('visibilitychange', visible); };
  }, [enabled, reload]);
  return { ...(enabled ? state : source<LiquidityReadModel>()), refetch };
}
