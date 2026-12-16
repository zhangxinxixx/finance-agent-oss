import { fetchJson } from "@/adapters/apiClient";

export interface Jin10CalendarEvent {
  title: string;
  pub_time: string | null;
  star?: number | null;
  actual: string | null;
  consensus: string | null;
  previous: string | null;
  affect_txt: string;
  release_state?: "upcoming" | "released" | "pending";
  event_date?: string | null;
  start_date?: string | null;
  time_precision?: string | null;
  time_status?: string | null;
  timezone?: string | null;
  is_high_impact?: boolean | null;
}

export interface Jin10CalendarStats {
  total: number;
  upcoming: number;
  released: number;
  high_impact: number;
  earliest_event_date: string | null;
  latest_event_date: string | null;
  window_start_date?: string | null;
  window_end_date?: string | null;
}

export interface Jin10CalendarFreshness {
  is_stale: boolean;
  reason: string;
  cache_age_seconds: number | null;
}

interface Jin10CalendarResponse {
  generated_at?: string;
  events: Jin10CalendarEvent[];
  status?: string;
  stats?: Jin10CalendarStats;
  freshness?: Jin10CalendarFreshness;
}

// Calendar, workbench and cross-asset views project the same raw bulletin.
export const calendarSummaryQuery = {
  queryKey: ["events", "calendar-summary"] as const,
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    fetchJson<Jin10CalendarResponse>("/api/events/calendar-summary", { signal }),
  retry: false,
};
