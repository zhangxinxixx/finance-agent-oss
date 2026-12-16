import { ApiError, fetchJson } from "@/adapters/apiClient";
import type { ArtifactRef } from "@/types/artifact";
import type { SourceRef, DataStatus } from "@/types/common";
import type {
  AgentInspectionViewModel,
  AgentTasksViewModel,
  ApiReviewItem,
  ApiReviewsResponse,
  ApiTaskArtifactRef,
  ApiTaskRunEventsResponse,
  ApiTaskRunArtifactsResponse,
  ApiTaskRunLogsResponse,
  ApiTaskRunResponse,
  ApiTaskRunsResponse,
  ApiTaskSourceRef,
  ApiTaskStepResponse,
  TaskLogViewModel,
  TaskReviewViewModel,
  TaskRunSummaryViewModel,
  TaskRunEventViewModel,
  TaskRunViewModel,
  TaskStepViewModel,
  TaskRunStatus,
} from "@/types/agent-task";
import { formatDateTime } from "@/lib/date";
import { mergeDataStatus, normalizeDataStatus } from "@/lib/status";
import { operationStageLabel, operationStatusLabel, operationReadableLabel } from "@/components/operations/operationsLabels";

const AGENT_RUNS_PATH = "/api/runs";
const REVIEWS_PATH = "/api/reviews";
const AGENT_ANALYSIS_INSPECT_PATH = "/api/agent-analysis/inspect";

export type ReviewActionKind = "approve" | "reject" | "rerun" | "use-fallback";

function taskStatusToDataStatus(status: TaskRunStatus): DataStatus {
  const value = String(status ?? "").toLowerCase();
  if (value === "success") return "available";
  if (value === "failed") return "error";
  if (value === "queued" || value === "cancelled" || value === "skipped") return "unavailable";
  return "partial";
}

function mapSourceRef(source: ApiTaskSourceRef): SourceRef {
  return {
    source_ref: source.source_name || source.source_id,
    label: source.source_name,
    endpoint: source.endpoint,
    artifact_path: source.file_path,
    trade_date: source.data_date,
    dataDate: source.data_date,
    asOf: source.captured_at,
    generated_at: source.captured_at,
    provider: source.source_type,
    source_url: source.url,
    status: normalizeDataStatus(source.status),
  };
}

function mapArtifactRef(artifact: ApiTaskArtifactRef): ArtifactRef {
  return {
    artifact_id: artifact.artifact_id,
    artifact_type: artifact.artifact_type,
    file_path: artifact.file_path,
    path: artifact.file_path,
    asOf: artifact.generated_at,
  };
}

function taskStepDisplayLabel(taskName: string, stage?: string | null): string {
  const value = taskName.trim();
  if (/[㐀-鿿]/.test(value)) return value;

  const key = value.toLowerCase();
  if (key.includes("macro")) return "宏观数据步骤";
  if (key.includes("cme") || key.includes("option")) return "CME 结构步骤";
  if (key.includes("news") || key.includes("event")) return "事件数据步骤";
  if (key.includes("report") || key.includes("render")) return "报告输出步骤";
  if (key.includes("collect") || key.includes("ingest")) return "数据采集步骤";
  if (key.includes("parse")) return "数据解析步骤";

  const translatedStage = operationStageLabel(stage);
  if (translatedStage !== "阶段尚未说明") return `${translatedStage}步骤`;
  return operationReadableLabel(value, "运行步骤");
}

function mapReviewSourceRef(source: ApiTaskSourceRef | SourceRef): SourceRef {
  if ("source_id" in source || "source_name" in source || "source_type" in source) {
    return mapSourceRef(source as ApiTaskSourceRef);
  }

  return {
    source_ref: source.source_ref,
    label: source.label ?? source.source_ref,
    endpoint: source.endpoint ?? null,
    artifact_path: source.artifact_path ?? null,
    snapshot_id: source.snapshot_id ?? null,
    input_snapshot_ids: source.input_snapshot_ids ?? null,
    trade_date: source.trade_date ?? source.dataDate ?? null,
    dataDate: source.dataDate ?? source.trade_date ?? null,
    asOf: source.asOf ?? source.generated_at ?? null,
    run_id: source.run_id ?? null,
    generated_at: source.generated_at ?? source.asOf ?? null,
    provider: source.provider ?? null,
    status: normalizeDataStatus(source.status),
    source_url: source.source_url ?? null,
  };
}

function mapTaskStep(step: ApiTaskStepResponse): TaskStepViewModel {
  const outputRefs = (step.output_refs ?? []).map(mapArtifactRef);
  const artifactRefs = (step.artifact_refs ?? []).map(mapArtifactRef);
  return {
    id: step.step_id,
    label: taskStepDisplayLabel(step.task_name, step.stage),
    stage: step.stage ?? null,
    task_kind: step.task_kind ?? null,
    status: step.status,
    execution_status: step.execution_status ?? null,
    progress: step.execution_status === "unknown" ? null : step.progress ?? null,
    started_at: step.started_at ?? null,
    finished_at: step.ended_at ?? null,
    duration_ms: step.duration_ms ?? null,
    retry_count: step.retry_count ?? 0,
    failure_reason: step.error_message ?? null,
    error_type: step.error_type ?? null,
    logs_available: Boolean(step.error_message || step.started_at || step.ended_at),
    source_refs: (step.source_refs ?? []).map(mapSourceRef),
    artifact_refs: artifactRefs,
    input_refs: (step.input_refs ?? []).map(mapArtifactRef),
    output_refs: outputRefs,
    source_record: step,
  };
}

function mapTaskLogs(runId: string, logs: ApiTaskStepResponse[]): TaskLogViewModel[] {
  return (logs ?? []).map((step) => {
    const lines = [
      `${taskStepDisplayLabel(step.task_name, step.stage)} · ${step.execution_status === "unknown" ? "执行状态未知" : operationStatusLabel(step.execution_status ?? step.status)}`,
      step.started_at ? `开始时间：${formatDateTime(step.started_at)}` : null,
      step.ended_at ? `结束时间：${formatDateTime(step.ended_at)}` : null,
      step.retry_count ? `重试次数：${step.retry_count}` : null,
      step.error_message ? "失败说明已登记，可复制依据记录。" : null,
    ].filter((value): value is string => Boolean(value));

    return {
      task_id: runId,
      step_id: step.step_id,
      started_at: step.started_at ?? null,
      ended_at: step.ended_at ?? null,
      lines,
      status: taskStatusToDataStatus(step.status),
      source_record: step,
    };
  });
}

function mapTaskEvent(event: ApiTaskRunEventsResponse["events"][number]): TaskRunEventViewModel {
  return {
    id: event.id,
    created_at: event.created_at ?? null,
    event_type: event.event_type,
    task_id: event.task_id ?? null,
    payload: event.payload ?? {},
    source_record: event,
  };
}

function mapTaskRunSummary(run: ApiTaskRunResponse): TaskRunSummaryViewModel {
  const runId = run.run_id ?? run.task_id;
  return {
    id: runId,
    run_id: runId,
    task_type: run.task_type,
    status: run.status,
    current_stage: run.current_stage ?? null,
    progress: run.progress ?? null,
    trading_date: run.trading_date ?? null,
    snapshot_id: run.snapshot_id ?? null,
    final_result_id: run.final_result_id ?? null,
    started_at: run.started_at ?? null,
    ended_at: run.ended_at ?? null,
    error_summary: run.error_summary ?? null,
  };
}

function mapTaskRunDetail(
  run: ApiTaskRunResponse,
  artifactsOverride?: ApiTaskRunArtifactsResponse | null,
  logsOverride?: ApiTaskRunLogsResponse | null,
  eventsOverride?: ApiTaskRunEventsResponse | null,
): TaskRunViewModel {
  const runId = run.run_id ?? run.task_id;
  const artifactRefs = artifactsOverride?.artifacts?.length
    ? artifactsOverride.artifacts.map(mapArtifactRef)
    : (run.artifact_refs ?? []).map(mapArtifactRef);
  const steps = (run.steps ?? []).map(mapTaskStep);
  const logs = mapTaskLogs(runId, logsOverride?.logs ?? run.steps ?? []);
  const events = (eventsOverride?.events ?? []).map(mapTaskEvent);

  return {
    ...mapTaskRunSummary(run),
    qualification: run.qualification ?? null,
    workspace_id: run.workspace_id ?? null,
    total_cost_usd: run.total_cost_usd ?? null,
    token_in: run.token_in ?? null,
    token_out: run.token_out ?? null,
    source_refs: (run.source_refs ?? []).map(mapSourceRef),
    artifact_refs: artifactRefs,
    steps,
    events,
    logs,
    asOf: run.ended_at ?? run.started_at ?? null,
    dataDate: run.trading_date ?? null,
  };
}

function mapReview(item: ApiReviewItem): TaskReviewViewModel {
  return {
    review_id: item.review_id,
    run_id: item.run_id ?? null,
    source_module: item.source_module,
    source_step_id: item.source_step_id ?? null,
    agent_output_id: item.agent_output_id ?? null,
    claim_id: item.claim_id ?? null,
    impact_report_ids: item.impact_report_ids ?? [],
    source_refs: (item.source_refs ?? []).map(mapReviewSourceRef),
    severity: item.severity,
    reason: item.reason,
    impact_modules: item.impact_modules ?? [],
    evidence_refs: (item.evidence_refs ?? []).map(mapArtifactRef),
    suggested_action: item.suggested_action ?? null,
    status: item.status,
    resolution_action: item.resolution_action ?? null,
    resolution_note: item.resolution_note ?? null,
    resolution_actor: item.resolution_actor ?? null,
    resolution_request_id: item.resolution_request_id ?? null,
    audit_id: item.audit_id ?? null,
    action_status: item.action_status ?? null,
    next_run_id: item.next_run_id ?? null,
    created_at: item.created_at ?? null,
    updated_at: item.updated_at ?? null,
  };
}

async function fetchOptionalJson<T>(path: string): Promise<T | null> {
  try {
    return await fetchJson<T>(path);
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 404) {
      return null;
    }
    throw cause;
  }
}

async function fetchRunList(): Promise<ApiTaskRunResponse[]> {
  const payload = await fetchJson<ApiTaskRunsResponse>(`${AGENT_RUNS_PATH}?view=ads&limit=20`);
  return payload.runs ?? [];
}

function hasRefs<T>(items: T[] | null | undefined): boolean {
  return Boolean(items && items.length > 0);
}

function isTraceableStep(step: ApiTaskStepResponse): boolean {
  return Boolean(
    step.snapshot_id ||
      hasRefs(step.source_refs) ||
      hasRefs(step.artifact_refs) ||
      hasRefs(step.input_refs) ||
      hasRefs(step.output_refs),
  );
}

function isTraceableRun(run: ApiTaskRunResponse): boolean {
  return Boolean(
    run.snapshot_id ||
      run.final_result_id ||
      hasRefs(run.source_refs) ||
      hasRefs(run.artifact_refs) ||
      (run.steps ?? []).some(isTraceableStep),
  );
}

async function fetchRunDetail(runId: string): Promise<ApiTaskRunResponse | null> {
  return fetchOptionalJson<ApiTaskRunResponse>(`${AGENT_RUNS_PATH}/${encodeURIComponent(runId)}?view=ads`);
}

async function fetchReviews(runId?: string | null): Promise<ApiReviewsResponse> {
  const search = new URLSearchParams({ status: "pending", limit: "20" });
  if (runId) {
    search.set("run_id", runId);
  }
  return fetchJson<ApiReviewsResponse>(`${REVIEWS_PATH}?${search.toString()}`);
}

async function fetchAgentInspection(runId: string, date?: string | null): Promise<AgentInspectionViewModel> {
  const search = new URLSearchParams({ run_id: runId, view: "ads" });
  if (date) search.set("date", date);
  const payload = await fetchJson<AgentInspectionViewModel>(`${AGENT_ANALYSIS_INSPECT_PATH}?${search}`);
  if (payload.run_id !== runId || payload.agents.some((agent) => agent.run_id !== runId)) {
    throw new Error("巡检响应的运行标识与当前任务不符");
  }
  return payload;
}

export async function fetchReviewCenterReviews(params: {
  status?: string;
  sourceModule?: string;
  runId?: string;
  limit?: number;
} = {}, signal?: AbortSignal): Promise<{
  reviews: TaskReviewViewModel[];
  total: number;
  countsByStatus: Record<string, number> | null;
  source: "api" | "unavailable";
}> {
  const search = new URLSearchParams({
    limit: String(params.limit ?? 100),
  });
  if (params.status) search.set("status", params.status);
  if (params.sourceModule) search.set("source_module", params.sourceModule);
  if (params.runId) search.set("run_id", params.runId);

  const payload = await fetchJson<ApiReviewsResponse>(`${REVIEWS_PATH}?${search.toString()}`, signal ? { signal } : undefined);
  return {
    reviews: (payload.reviews ?? []).map(mapReview),
    total: payload.total ?? 0,
    countsByStatus: payload.counts_by_status && typeof payload.counts_by_status === "object"
      ? payload.counts_by_status
      : null,
    source: "api",
  };
}

function reviewActionPath(reviewId: string, action: ReviewActionKind): string {
  const endpointByAction: Record<ReviewActionKind, string> = {
    approve: "approve",
    reject: "reject",
    rerun: "rerun",
    "use-fallback": "use-fallback",
  };
  return `${REVIEWS_PATH}/${encodeURIComponent(reviewId)}/${endpointByAction[action]}`;
}

export async function resolveReviewCenterReview(
  reviewId: string,
  action: ReviewActionKind,
  body: {
    reason?: string | null;
    note?: string | null;
    actor?: string | null;
    requestId?: string | null;
    expectedStatus?: string | null;
  } = {},
) {
  const payload = await fetchJson<ApiReviewItem & { execution_mode?: string; message_zh?: string }>(reviewActionPath(reviewId, action), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      reason: body.reason ?? undefined,
      note: body.note ?? undefined,
      actor: body.actor ?? "review_center",
      request_id: body.requestId ?? `review-center:${reviewId}:${action}`,
      expected_status: body.expectedStatus ?? undefined,
    }),
  });
  return { ...mapReview(payload), execution_mode: payload.execution_mode, message_zh: payload.message_zh };
}

function dedupeSourceRefs(refs: SourceRef[]): SourceRef[] {
  const seen = new Set<string>();
  const output: SourceRef[] = [];
  for (const ref of refs) {
    const key = `${ref.source_ref}|${ref.snapshot_id ?? ""}|${ref.artifact_path ?? ""}`;
    if (seen.has(key)) continue;
    seen.add(key);
    output.push(ref);
  }
  return output;
}

function buildViewModel({
  runs,
  selectedRun,
  selectedRunId,
  reviews,
  agentInspection,
  detailError,
}: {
  runs: ApiTaskRunResponse[];
  selectedRun: TaskRunViewModel | null;
  selectedRunId?: string | null;
  reviews: ApiReviewsResponse | null;
  agentInspection?: AgentInspectionViewModel | null;
  detailError?: string | null;
}): AgentTasksViewModel {
  const runSummaries = runs.map(mapTaskRunSummary);
  const pageRefs = dedupeSourceRefs([
    ...runs.flatMap((run) => (run.source_refs ?? []).map(mapSourceRef)),
    ...(selectedRun?.source_refs ?? []),
  ]);
  const pageStatus = mergeDataStatus([
    detailError ? "partial" : "available",
    selectedRun ? taskStatusToDataStatus(selectedRun.status) : runs.length === 0 ? "available" : "partial",
  ]);

  return {
    status: pageStatus,
    source: "api",
    updated_at: new Date().toISOString(),
    runs: runSummaries,
    selected_run_id: selectedRunId ?? null,
    selected_run: selectedRun,
    detail_error: detailError ?? null,
    reviews: (reviews?.reviews ?? []).map(mapReview),
    reviews_total: reviews?.total ?? 0,
    agent_inspection: agentInspection ?? null,
    source_refs: pageRefs,
    has_data: runs.length > 0,
  };
}

export async function fetchAgentTasksView(selectedRunId?: string | null): Promise<AgentTasksViewModel> {
  try {
    const requestedRunId = selectedRunId || null;
    const runs = requestedRunId ? [] : (await fetchRunList()).filter(isTraceableRun);
    const fallbackRunId = runs[0]?.run_id ?? runs[0]?.task_id ?? null;
    const effectiveRunId = requestedRunId ?? fallbackRunId;
    const reviews = await fetchReviews(effectiveRunId);

    let selectedRun: TaskRunViewModel | null = null;
    let agentInspection: AgentInspectionViewModel | null = null;
    let detailError: string | null = null;

    if (effectiveRunId) {
      const detail = await fetchRunDetail(effectiveRunId);
      const baseRun = detail ?? runs.find((run) => (run.run_id ?? run.task_id) === effectiveRunId) ?? null;
      if (baseRun && (baseRun.run_id ?? baseRun.task_id) !== effectiveRunId) {
        throw new Error("任务详情的运行标识与请求不符");
      }
      if (baseRun) {
        selectedRun = mapTaskRunDetail(baseRun, null, null, null);
        if (requestedRunId) {
          try {
            agentInspection = await fetchAgentInspection(requestedRunId, baseRun.trading_date);
          } catch (cause) {
            detailError = cause instanceof Error ? cause.message : "巡检请求失败";
          }
        }
      } else {
        detailError = `run ${effectiveRunId} 不存在`;
      }
    }

    const resolvedRunId = selectedRun?.run_id ?? (requestedRunId ? requestedRunId : fallbackRunId);

    return buildViewModel({
      runs,
      selectedRun,
      selectedRunId: resolvedRunId,
      reviews,
      agentInspection,
      detailError,
    });
  } catch (cause) {
    throw cause instanceof Error ? cause : new Error("任务运行状态暂时无法读取");
  }
}
