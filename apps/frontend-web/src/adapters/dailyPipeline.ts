import { useQuery } from "@tanstack/react-query";
import { fetchJson } from "./apiClient";

export interface Clock {
  name: string; location: string; job: string | null; timezone: string | null; expression: string; status: string; slots: string[];
}
export interface Timer {
  name: string; expressions: string[]; status: string; state: string; last_at: string | null; next_at: string | null;
}
export interface Run {
  run_id: string; at: string; status: string;
}
export interface ScheduledRun extends Run { schedule: string | null; job: string }
export interface Task extends Run { name: string | null; kind: string | null; business_day: string | null }
export interface Call extends Omit<Run, "run_id"> {
  run_id: string | null;
  audit_id: string; kind: string | null; caller: string; model: string | null; requested: string | null;
  effort: string | null; provider: string | null; request_sha256: string | null; business_day: string | null;
}
export interface PipelineDay {
  day: string; checked_at: string; tasks: Task[]; unavailable: string[];
  dagster: { clocks: Clock[]; runs: ScheduledRun[]; truncated: boolean } | null;
  timers: Timer[] | null;
}

function useDayProjection<T extends { day: string }>(path: string, day: string) {
  return useQuery({
    queryKey: [path, day],
    queryFn: async ({ signal }) => {
      const data = await fetchJson<T>(path + "?day=" + encodeURIComponent(day), { signal });
      if (data.day !== day) throw new Error("返回日期与所选日期不一致");
      return data;
    },
    staleTime: 30_000, gcTime: 0, retry: false,
  });
}
export function usePipelineDay(day: string) {
  return useDayProjection<PipelineDay>("/api/scheduler/day-map", day);
}
export function useDayCalls(day: string) {
  return useDayProjection<{ day: string; calls: Call[] }>("/api/scheduler/day-calls", day);
}

type ActivitySource = "dagster" | "systemd" | "database";
export interface ActivityItem {
  id: string;
  run_id: string | null;
  name: string;
  kind: "collection" | "processing" | "analysis" | "monitoring" | "other";
  status: "running" | "queued" | "unconfirmed" | "success" | "partial_success" | "failed" | "blocked" | "canceled";
  stage: string | null;
  source: ActivitySource;
  started_at: string | null;
  updated_at: string | null;
  ended_at: string | null;
  detail: string | null;
}
export interface SchedulerActivity {
  checked_at: string;
  timezone: "Asia/Shanghai";
  status: "ok" | "partial" | "unavailable";
  sources: { source: ActivitySource; status: "ok" | "unavailable"; reason: string | null }[];
  items: ActivityItem[];
}

export const activityInterval = 10_000;
export function useSchedulerActivity() {
  return useQuery({
    queryKey: ["/api/scheduler/activity"],
    queryFn: ({ signal }) => fetchJson<SchedulerActivity>("/api/scheduler/activity", { signal, cache: "no-store" }, activityInterval),
    staleTime: 0, gcTime: 0, retry: false, networkMode: "always",
    refetchInterval: activityInterval, refetchIntervalInBackground: false, refetchOnWindowFocus: true,
  });
}
