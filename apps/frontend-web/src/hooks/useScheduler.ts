import { useQuery } from "@tanstack/react-query";
import { beijingDay } from "@/lib/date";
import { fetchSchedulerOverview, matchesTaskStatus, SCHEDULER_PAGE_SIZE } from "@/adapters/scheduler";
import type { SchedulerOverviewResponse, SchedulerTaskPage } from "@/adapters/scheduler";
import { fetchDagsterRuns, fetchDagsterSchedules, mapDagsterStatus, type DagsterRunSummary } from "@/adapters/dagster";

interface UseSchedulerState {
  data: SchedulerOverviewResponse | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  refresh: () => void;
}

function dagsterSortValue(run: DagsterRunSummary, field: SchedulerTaskPage["sortBy"]): string | number | null {
  switch (field) {
    case "name":
    case "task_name": return run.jobName.toLowerCase();
    case "task_type": return (run.tags?.pipeline || run.jobName).toLowerCase();
    case "trade_date": return run.tradeDate;
    case "status": return run.status;
    case "started_at": return run.startedAt;
    case "step_count": return null;
    case "duration_ms": {
      if (!run.startedAt || !run.endedAt) return null;
      const duration = Date.parse(run.endedAt) - Date.parse(run.startedAt);
      return duration >= 0 ? duration : null;
    }
    default: return run.createdAt;
  }
}

// Build a SchedulerOverviewResponse-compatible object from Dagster data.
// Errors intentionally propagate so the page never silently presents stale data.
async function fetchFromDagster(days: number, apiReason: string, signal: AbortSignal, page?: SchedulerTaskPage): Promise<SchedulerOverviewResponse> {
  const [premarketRuns, goldPerpRuns, schedules] = await Promise.all([
    fetchDagsterRuns("premarket_job", 100, signal),
    fetchDagsterRuns("gold_perp_ingestion_job", 100, signal),
    fetchDagsterSchedules(signal),
  ]);

  const cutoff = Date.now() - days * 86400_000;
  const recentRuns = [...premarketRuns, ...goldPerpRuns]
    .filter((r) => new Date(r.createdAt).getTime() >= cutoff)
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt));

  const successCount = recentRuns.filter((r) => r.status === "success").length;
  const failedCount = recentRuns.filter((r) => r.status === "failed").length;
  const runningCount = recentRuns.filter((r) => r.status === "running").length;
  const pendingCount = recentRuns.filter((r) => r.status === "pending" || r.status === "queued").length;

  const today = beijingDay(new Date());
  const todayRuns = recentRuns.filter((r) => beijingDay(new Date(r.createdAt)) === today);

  const needle = page?.search.trim().toLowerCase();
  const matched = recentRuns.filter(run =>
    (!page || page.statusGroup === "all" || matchesTaskStatus(run.status, page.statusGroup)) &&
    (!needle || [run.jobName, run.tags?.pipeline, run.tradeDate].some(value => value?.toLowerCase().includes(needle))),
  );
  if (page?.sortBy || page?.sortDir) {
    const direction = page.sortDir === "asc" ? 1 : -1;
    matched.sort((a, b) => {
      const left = dagsterSortValue(a, page.sortBy);
      const right = dagsterSortValue(b, page.sortBy);
      if (left === right) return 0;
      if (left == null) return 1;
      if (right == null) return -1;
      return (left < right ? -1 : 1) * direction;
    });
  }
  const offset = page?.offset ?? 0;
  const limit = page ? SCHEDULER_PAGE_SIZE : matched.length;
  const runs = matched.slice(offset, offset + limit);

  return {
      overview_source: "dagster_fallback",
      data_completeness: "partial",
      missing_sections: ["data_sources", "input_source_matrix", "artifacts"],
      partial_reason: apiReason,
      generated_at: new Date().toISOString(),
      period_days: days,
      offset, limit,
      has_more: offset + runs.length < matched.length,
      filtered_total: matched.length,
      summary: {
        total_runs: recentRuns.length,
        today_runs: todayRuns.length,
        success_count: successCount,
        failed_count: failedCount,
        running_count: runningCount,
        pending_count: pendingCount,
        data_sources_ok: null,
        data_sources_total: null,
        artifacts_today: null,
        input_sources_connected: null,
        input_sources_data_only: null,
        input_sources_waiting: null,
      },
      task_runs: runs.map((r) => ({
        run_id: r.runId,
        task_name: r.jobName,
        task_type: r.tags?.pipeline || r.jobName,
        category: r.tags?.pipeline || r.jobName,
        status: r.status,
        current_stage: null,
        trade_date: r.tradeDate,
        started_at: r.startedAt,
        ended_at: r.endedAt,
        error_summary: null,
        progress: null,
        step_count: 0,
        snapshot_id: null,
      })),
      category_stats: {},
      daily_summary: [],
      data_source_status: null,
      cron_jobs: schedules.map((s) => ({
        job_id: s.name,
        name: s.name,
        schedule: { kind: "cron", expr: s.cronSchedule, display: s.cronSchedule },
        enabled: s.status === "RUNNING",
        last_run_at: s.lastRunAt,
        last_status: s.lastRunStatus ? mapDagsterStatus(s.lastRunStatus) : null,
        next_run_at: s.status === "RUNNING" ? s.nextTickAt : null,
        source: "dagster",
        status: s.status,
        pipeline_name: s.pipelineName,
        execution_timezone: s.executionTimezone,
        next_tick_at: s.nextTickAt,
      })),
      cron_jobs_source: "dagster",
      cron_jobs_error: null,
      artifacts_summary: null,
      input_source_summary: null,
      input_source_matrix: null,
  };
}

export function useSchedulerOverview(days: number = 7, page?: SchedulerTaskPage): UseSchedulerState {
  const query = useQuery({
    queryKey: ["scheduler-overview", days, page],
    queryFn: async ({ signal }) => {
      try {
        return await fetchSchedulerOverview(days, signal, page);
      } catch (cause) {
        signal.throwIfAborted();
        const apiMessage = cause instanceof Error ? cause.message : "调度中心 API 加载失败";
        try {
          return await fetchFromDagster(days, apiMessage, signal, page);
        } catch (fallbackCause) {
          signal.throwIfAborted();
          const dagsterMessage = fallbackCause instanceof Error ? fallbackCause.message : "Dagster fallback 加载失败";
          throw new Error(`${apiMessage}；${dagsterMessage}`);
        }
      }
    },
    retry: false,
  });

  return {
    data: query.isError ? null : query.data ?? null,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    refresh: () => { void query.refetch(); },
  };
}
