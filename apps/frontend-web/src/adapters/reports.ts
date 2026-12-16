import type { QueryClient } from "@tanstack/react-query";
import { normalizeResearchIdentity } from "@/adapters/researchIdentity";
import { normalizeResearchTradePlan } from "@/adapters/researchTradePlan";
import { ApiError, fetchJson } from "@/adapters/apiClient";
import { safeExternalUrl } from "@/adapters/pageDataBoundary.mjs";
import type { ArtifactRef } from "@/types/artifact";
import type { DataStatus, ReportFormat } from "@/types/common";
import type {
  BackendArtifactRef,
  BackendSourceRef,
  FinalReportResponse,
  FinalReportView,
  Jin10ReportBundleResponse,
  Jin10ReportBundleView,
  Jin10WeeklyReportResponse,
  Jin10WeeklyReportView,
  ReportSourceRef,
  ReportArtifactContentView,
  ReportArtifactPayloadResponse,
  ReportArtifactResponse,
  ReportArtifactTabKey,
  ReportDetailResponse,
  ReportDetailView,
  ReportGenerationTrace,
  ReportWarningItem,
  ReportsDatesResponse,
  ReportsIndexQueryParams,
  ReportsIndexResponse,
  VisualReportResponse,
  VisualReportView,
} from "@/types/reports";
import { normalizeDataStatus } from "@/lib/status";
import { normalizeResultIdentity } from "@/adapters/resultIdentity";
import { createInFlightRequest } from "./inFlightRequest";

const REPORTS_INDEX_PATH = "/api/reports/index";
const REPORTS_DATES_PATH = "/api/reports/dates";
const REPORTS_DETAIL_PATH = "/api/reports";
const FINAL_REPORT_LATEST_PATH = "/api/final-report/latest";
const FINAL_REPORT_PATH = "/api/final-report";
const OPTIONS_VISUAL_REPORT_LATEST_PATH = "/api/options/visual-report/latest";
const OPTIONS_VISUAL_REPORT_PATH = "/api/options/visual-report";
const JIN10_DAILY_REPORT_LATEST_PATH = "/api/jin10/daily-report/latest";
const JIN10_DAILY_REPORT_PATH = "/api/jin10/daily-report";
const JIN10_REPORT_BUNDLE_LATEST_PATH = "/api/jin10/report-bundle/latest";
const JIN10_REPORT_BUNDLE_PATH = "/api/jin10/report-bundle";
const JIN10_WEEKLY_REPORT_LATEST_PATH = "/api/jin10/weekly-report/latest";
const JIN10_WEEKLY_REPORT_PATH = "/api/jin10/weekly-report";
function normalizeReportsIndexPayload(payload: ReportsIndexResponse): ReportsIndexResponse {
  return {
    ...payload,
    reports: payload.reports.map((item) => ({
      ...item,
      publish_allowed: typeof item.publish_allowed === "boolean" ? item.publish_allowed : null,
      research_identity: normalizeResearchIdentity(item.research_identity),
    })),
  };
}

function buildReportsIndexUrl(params?: ReportsIndexQueryParams): string {
  if (!params) return REPORTS_INDEX_PATH;
  const query = new URLSearchParams();
  if (params.asset) query.set("asset", params.asset);
  if (params.reportType) query.set("report_type", params.reportType);
  if (params.tradeDate) query.set("trade_date", params.tradeDate);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);
  if (params.status) query.set("status", params.status);
  if (params.q) query.set("q", params.q);
  if (params.todayOnly) query.set("today_only", "true");
  if (typeof params.page === "number") query.set("page", String(params.page));
  if (typeof params.limit === "number") query.set("limit", String(params.limit));
  if (params.registeredOnly) query.set("registered_only", "true");
  const serialized = query.toString();
  return serialized ? `${REPORTS_INDEX_PATH}?${serialized}` : REPORTS_INDEX_PATH;
}

const fetchReportsIndexRequest = createInFlightRequest(async signal =>
  normalizeReportsIndexPayload(await fetchJson<ReportsIndexResponse>(REPORTS_INDEX_PATH, { signal })),
);
const fetchTodayReportsIndexRequest = createInFlightRequest(async signal =>
  normalizeReportsIndexPayload(await fetchJson<ReportsIndexResponse>(`${REPORTS_INDEX_PATH}?today_only=true`, { signal })),
);
const fetchReportsDatesRequest = createInFlightRequest(signal => fetchJson<ReportsDatesResponse>(REPORTS_DATES_PATH, { signal }));
const REPORT_DETAIL_TAB_CONFIG: Record<ReportArtifactTabKey, { label: string; endpoint: string }> = {
  analysis: { label: "分析稿", endpoint: "analysis" },
  source: { label: "来源稿", endpoint: "source" },
  visual: { label: "可视稿", endpoint: "visual" },
  evidence: { label: "证据包", endpoint: "evidence" },
};

const REPORT_TAB_ARTIFACT_TYPES: Record<ReportArtifactTabKey, string[]> = {
  analysis: ["analysis_md"],
  source: ["source_md"],
  visual: ["visual_html"],
  evidence: ["structured_json"],
};

const INFO_ONLY_WARNING_CODES = new Set([
  "legacy-report-adapter",
  "analysis-inputs-agent-fallback",
  "analysis-inputs-unavailable",
  "agent-outputs-unavailable",
]);

function countWarnings(content: string): number {
  const matches = content.match(/WARNING|告警|风险/g);
  return matches?.length ?? 0;
}

function toFinalReportView(payload: FinalReportResponse, sourceEndpoint: string): FinalReportView {
  return {
    ...payload,
    format: payload.format ?? "markdown",
    report_type: "final_report",
    source_endpoint: sourceEndpoint,
    content_length: payload.content.length,
    warning_count: countWarnings(payload.content),
  };
}

function toVisualReportView(payload: VisualReportResponse, sourceEndpoint: string, reportFamily: VisualReportView["report_family"]): VisualReportView {
  return {
    ...payload,
    report_family: reportFamily,
    source_endpoint: sourceEndpoint,
  };
}

function toJin10ReportBundleView(payload: Jin10ReportBundleResponse, sourceEndpoint: string): Jin10ReportBundleView {
  return {
    ...payload,
    report_family: "jin10_daily_visual",
    source_endpoint: sourceEndpoint,
  };
}

export function fetchReportsIndex(params?: ReportsIndexQueryParams, signal?: AbortSignal): Promise<ReportsIndexResponse> {
  const url = buildReportsIndexUrl(params);
  if (url === REPORTS_INDEX_PATH) {
    return fetchReportsIndexRequest(signal);
  }
  if (url === `${REPORTS_INDEX_PATH}?today_only=true`) {
    return fetchTodayReportsIndexRequest(signal);
  }
  return fetchJson<ReportsIndexResponse>(url, { signal }).then(normalizeReportsIndexPayload);
}

export function fetchReportsDates(signal?: AbortSignal): Promise<ReportsDatesResponse> {
  return fetchReportsDatesRequest(signal);
}

export async function fetchLatestFinalReport(): Promise<FinalReportView> {
  const payload = await fetchJson<FinalReportResponse>(FINAL_REPORT_LATEST_PATH);
  return toFinalReportView(payload, FINAL_REPORT_LATEST_PATH);
}

export async function fetchFinalReport(tradeDate: string, runId: string): Promise<FinalReportView> {
  const search = new URLSearchParams({ date: tradeDate, run_id: runId });
  const sourceEndpoint = `${FINAL_REPORT_PATH}?${search.toString()}`;
  const payload = await fetchJson<FinalReportResponse>(sourceEndpoint);
  return toFinalReportView(payload, sourceEndpoint);
}

export async function fetchLatestOptionsVisualReport(): Promise<VisualReportView> {
  const payload = await fetchJson<VisualReportResponse>(OPTIONS_VISUAL_REPORT_LATEST_PATH);
  return toVisualReportView(payload, OPTIONS_VISUAL_REPORT_LATEST_PATH, "cme_options_visual");
}

export async function fetchOptionsVisualReport(tradeDate: string, runId?: string): Promise<VisualReportView> {
  const search = new URLSearchParams({ date: tradeDate });
  if (runId) {
    search.set("run_id", runId);
  }
  const sourceEndpoint = `${OPTIONS_VISUAL_REPORT_PATH}?${search.toString()}`;
  const payload = await fetchJson<VisualReportResponse>(sourceEndpoint);
  return toVisualReportView(payload, sourceEndpoint, "cme_options_visual");
}

export async function fetchLatestJin10DailyVisualReport(): Promise<VisualReportView> {
  const payload = await fetchJson<VisualReportResponse>(JIN10_DAILY_REPORT_LATEST_PATH);
  return toVisualReportView(payload, JIN10_DAILY_REPORT_LATEST_PATH, "jin10_daily_visual");
}

export async function fetchJin10DailyVisualReport(tradeDate: string, runId: string): Promise<VisualReportView> {
  const search = new URLSearchParams({ date: tradeDate, run_id: runId });
  const sourceEndpoint = `${JIN10_DAILY_REPORT_PATH}?${search.toString()}`;
  const payload = await fetchJson<VisualReportResponse>(sourceEndpoint);
  return toVisualReportView(payload, sourceEndpoint, "jin10_daily_visual");
}

export async function fetchLatestJin10ReportBundle(): Promise<Jin10ReportBundleView> {
  const payload = await fetchJson<Jin10ReportBundleResponse>(JIN10_REPORT_BUNDLE_LATEST_PATH);
  return toJin10ReportBundleView(payload, JIN10_REPORT_BUNDLE_LATEST_PATH);
}

export async function fetchJin10ReportBundle(tradeDate: string, runId: string): Promise<Jin10ReportBundleView> {
  const search = new URLSearchParams({ date: tradeDate, run_id: runId });
  const sourceEndpoint = `${JIN10_REPORT_BUNDLE_PATH}?${search.toString()}`;
  const payload = await fetchJson<Jin10ReportBundleResponse>(sourceEndpoint);
  return toJin10ReportBundleView(payload, sourceEndpoint);
}

export async function fetchLatestJin10WeeklyReport(): Promise<Jin10WeeklyReportView> {
  const payload = await fetchJson<Jin10WeeklyReportResponse>(JIN10_WEEKLY_REPORT_LATEST_PATH);
  return { ...payload, report_family: "jin10_weekly_visual", source_endpoint: JIN10_WEEKLY_REPORT_LATEST_PATH };
}

export async function fetchJin10WeeklyReport(date: string, runId: string): Promise<Jin10WeeklyReportView> {
  const search = new URLSearchParams({ date, run_id: runId });
  const sourceEndpoint = `${JIN10_WEEKLY_REPORT_PATH}?${search.toString()}`;
  const payload = await fetchJson<Jin10WeeklyReportResponse>(sourceEndpoint);
  return { ...payload, report_family: "jin10_weekly_visual", source_endpoint: sourceEndpoint };
}

function mapSourceRef(source: BackendSourceRef): ReportSourceRef {
  return {
    source_id: source.source_id,
    source_ref: source.source_name || source.source_id,
    label: source.source_name,
    symbol: source.symbol,
    observation_date: source.observation_date,
    retrieved_at: source.retrieved_at,
    recorded_status: source.status ?? null,
    trade_date: source.data_date,
    dataDate: source.data_date,
    asOf: source.captured_at,
    generated_at: source.captured_at,
    provider: source.source_type,
    source_url: safeExternalUrl(source.url),
    status: source.status ? normalizeDataStatus(source.status) : null,
  };
}

/** Report origin and citations have different meanings, even when there is just one citation. */
function originalReportUrl(payload: ReportDetailResponse["structured_payload"]): string | null {
  const direct = safeExternalUrl(payload?.source_url);
  if (direct || !Array.isArray(payload?.source_refs)) return direct;
  for (const ref of payload.source_refs) {
    if (typeof ref?.asset_type !== "string" || !["report_md", "meta_json"].includes(ref.asset_type.toLowerCase())) continue;
    const url = safeExternalUrl(ref.source_url);
    if (url) return url;
  }
  return null;
}

function extractGenerationTrace(payload: Record<string, unknown> | null | undefined): ReportGenerationTrace | null {
  const trace = payload?._generation_trace;
  if (!trace || typeof trace !== "object" || Array.isArray(trace)) {
    return null;
  }
  return trace as ReportGenerationTrace;
}

function mapArtifactRef(artifact: BackendArtifactRef | ReportArtifactResponse): ArtifactRef {
  return {
    artifact_id: artifact.artifact_id,
    artifact_type: artifact.artifact_type,
    file_path: artifact.file_path,
    path: artifact.file_path,
    content_type: "content_type" in artifact ? artifact.content_type : null,
    is_primary: "is_primary" in artifact ? artifact.is_primary : null,
    asOf: artifact.generated_at,
  };
}

function inferArtifactFormat(payload: ReportArtifactPayloadResponse): ReportFormat {
  const contentType = payload.content_type?.toLowerCase() ?? "";
  const artifactType = payload.artifact_type?.toLowerCase() ?? "";
  const path = payload.path?.toLowerCase() ?? "";
  if (contentType.includes("html") || artifactType.includes("html") || path.endsWith(".html")) return "html";
  if (contentType.includes("json") || artifactType.includes("json") || path.endsWith(".json")) return "json";
  if (contentType.includes("markdown") || artifactType.includes("_md") || path.endsWith(".md")) return "markdown";
  return "text";
}

function normalizeArtifactContent(payload: ReportArtifactPayloadResponse): string {
  if (typeof payload.content === "string") {
    return payload.content;
  }
  if (payload.content == null) {
    return "";
  }
  try {
    return JSON.stringify(payload.content, null, 2);
  } catch {
    return String(payload.content);
  }
}

export function sanitizeReportAnalysisMarkdown(content: string): string {
  const title = content.match(/^#\s+(XAUUSD 宏观 \/ 流动性更新（[^\n]+）)\s*$/m);
  const table = content.match(/## 流动性与利率统一数据表\s*\n([\s\S]*?)(?=\n##\s|$)/);
  if (!title || !table) return content;

  const dataRows = table[1]
    .split("\n")
    .filter((line) => /^\|/.test(line.trim()))
    .slice(2);
  const allRowsMissing = dataRows.length > 0
    && dataRows.every((line) => (line.match(/明确缺失/g) ?? []).length >= 5);
  if (!allRowsMissing) return content;

  return [
    `# ${title[1]}`,
    "",
    "## 本次报告不可用",
    "",
    "本次宏观采集没有获得任何有效指标，因此不展示方向、阶段或交易含义判断。",
    "",
    "请在数据接入或调度中心检查该次运行的采集失败原因并重试。",
    "",
  ].join("\n");
}

async function fetchOptionalJson<T>(path: string, signal?: AbortSignal): Promise<T | null> {
  try {
    return await fetchJson<T>(path, { signal });
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 404) {
      return null;
    }
    throw cause;
  }
}

async function fetchReportArtifactPayload(
  reportId: string,
  tab: ReportArtifactTabKey,
  signal?: AbortSignal,
  { canonicalReportId = reportId, artifact, cache, forceRead, expectedIds }: {
    canonicalReportId?: string;
    artifact?: ReportArtifactResponse;
    cache?: QueryClient;
    forceRead?: boolean;
    expectedIds?: readonly string[];
  } = {},
): Promise<ReportArtifactContentView | null> {
  const config = REPORT_DETAIL_TAB_CONFIG[tab];
  const sourceEndpoint = `${REPORTS_DETAIL_PATH}/${encodeURIComponent(reportId)}/${config.endpoint}`;
  // A freshly read registry identifies the bytes. Legacy or ambiguous manifests always go to the server.
  const key = artifact?.report_id === canonicalReportId && artifact.artifact_id && /^[a-f0-9]{64}$/.test(artifact.sha256 ?? "")
    ? ["reports", "artifact", reportId, canonicalReportId, tab, artifact.artifact_id, artifact.sha256] : null;
  if (key && cache && !forceRead) {
    const content = cache.getQueryData<ReportArtifactContentView>(key);
    if (content) return content;
  }
  // Once the server has been asked again, an older response cannot mask a failed read on return.
  if (key && forceRead) cache?.removeQueries({ queryKey: key, exact: true });
  const payload = await fetchOptionalJson<ReportArtifactPayloadResponse>(sourceEndpoint, signal);
  if (!payload) {
    return null;
  }
  if (expectedIds && (payload.report_id !== canonicalReportId || !expectedIds.includes(payload.artifact_id)
    || !REPORT_TAB_ARTIFACT_TYPES[tab].includes(payload.artifact_type))) {
    throw new ReportDetailIdentityError(`${tab === "evidence" ? "证据包" : "分析稿"}与本版登记不一致，请刷新报告后再核对。`);
  }
  if (typeof payload.report_id === "string" && payload.report_id !== canonicalReportId) {
    throw new ApiError("报告正文身份与元数据不一致，未合并该内容", { url: sourceEndpoint });
  }
  const format = inferArtifactFormat(payload);
  const rawContent = normalizeArtifactContent(payload);
  const content: ReportArtifactContentView = {
    key: tab,
    label: config.label,
    available: true,
    artifact_type: payload.artifact_type,
    content_type: payload.content_type,
    format,
    content: tab === "analysis" && format === "markdown" ? sanitizeReportAnalysisMarkdown(rawContent) : rawContent,
    path: payload.path,
    asset_base_url: payload.asset_base_url ?? null,
    source_endpoint: sourceEndpoint,
  };
  if (key && cache && artifact && payload.report_id === canonicalReportId && payload.artifact_id === artifact.artifact_id
      && typeof payload.content === "string" && globalThis.crypto?.subtle) {
    const bytes = new TextEncoder().encode(payload.content);
    const buffer = await crypto.subtle.digest("SHA-256", bytes);
    const digest = Array.from(new Uint8Array(buffer), byte => byte.toString(16).padStart(2, "0")).join("");
    throwIfAborted(signal);
    // The server may normalize line endings. Only exact manifest bytes can be reused.
    if (digest === artifact.sha256) cache.setQueryData(key, content);
  }
  return content;
}

interface OptionalReportPart<T> {
  value: T | null;
  warning: ReportWarningItem | null;
}

function isAbortFailure(cause: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) {
    return true;
  }
  if (cause instanceof ApiError) {
    return isAbortFailure(cause.cause, signal);
  }
  return typeof cause === "object" && cause !== null && "name" in cause && cause.name === "AbortError";
}

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) {
    throw signal.reason ?? new DOMException("请求已取消", "AbortError");
  }
}

async function readOptionalReportPart<T>(
  read: () => Promise<T | null>,
  missingWarning: ReportWarningItem | null,
  failedWarning: ReportWarningItem,
  signal?: AbortSignal,
): Promise<OptionalReportPart<T>> {
  throwIfAborted(signal);
  try {
    const value = await read();
    throwIfAborted(signal);
    return { value, warning: value === null ? missingWarning : null };
  } catch (cause) {
    if (isAbortFailure(cause, signal)) {
      throw cause;
    }
    return { value: null, warning: failedWarning };
  }
}

function artifactReadWarnings(tab: ReportArtifactTabKey): { missing: ReportWarningItem; failed: ReportWarningItem } {
  const label = REPORT_DETAIL_TAB_CONFIG[tab].label;
  return {
    missing: {
      code: "report-artifact-content-missing",
      message: `${label}已在报告元数据登记，但内容读取返回 404，无法核验该证据。`,
      severity: "warning",
      field: tab,
    },
    failed: {
      code: "report-artifact-read-failed",
      message: `${label}读取失败，无法核验该证据。`,
      severity: "warning",
      field: tab,
    },
  };
}

class ReportDetailIdentityError extends Error {}

export function invalidatesReportDetail(cause: unknown): boolean {
  return cause instanceof ReportDetailIdentityError || (cause instanceof ApiError && [401, 403, 404, 410].includes(cause.status ?? 0));
}

export async function fetchReportDetail(reportId: string, signal?: AbortSignal, view: "full" | "reader" | "article" = "full"): Promise<ReportDetailResponse> {
  const query = view === "article" ? "?view=reader&compact=true" : view === "reader" ? "?view=reader" : "";
  const url = `${REPORTS_DETAIL_PATH}/${encodeURIComponent(reportId)}${query}`;
  const detail = await fetchJson<ReportDetailResponse>(url, { signal });
  // The API also supports an explicit run_id alias for legacy report links.
  if (detail.report_id !== reportId && detail.run_id !== reportId) {
    throw new ReportDetailIdentityError("报告身份与请求不一致，未合并正文与资格");
  }
  return detail;
}

export async function fetchReportEvidence(reportId: string, artifactIds: readonly string[], signal: AbortSignal) {
  const evidence = await fetchReportArtifactPayload(reportId, "evidence", signal, { expectedIds: artifactIds });
  if (!evidence) throw new Error("本版已登记证据包，暂时无法读取。");
  return evidence;
}

/** Read the registered primary article without fetching any of the report's JSON supplements. */
export async function fetchRegisteredAnalysis(detail: ReportDetailResponse, signal: AbortSignal, cache: QueryClient) {
  const primary = detail.artifacts.find(a => a.is_primary && a.artifact_type === "analysis_md" && a.report_id === detail.report_id);
  if (!primary?.artifact_id) return null;
  const article = await fetchReportArtifactPayload(detail.report_id, "analysis", signal, {
    artifact: primary, expectedIds: [primary.artifact_id], cache,
  });
  if (!article) throw new Error("本版登记的分析稿暂时无法读取。");
  return article.content;
}

export async function fetchReportDetailView(
  reportId: string,
  signal?: AbortSignal,
  options: { view?: "reader" | "article"; cache?: QueryClient; forceRead?: boolean; onPrimaryRead?: (view: ReportDetailView) => void } = {},
): Promise<ReportDetailView> {
  const detail = await fetchReportDetail(reportId, signal, options.view);
  const parts: Partial<Record<ReportArtifactTabKey, ReportArtifactContentView | null>> = {};
  const warnings: ReportWarningItem[] = [];
  const tabs = (Object.keys(REPORT_DETAIL_TAB_CONFIG) as ReportArtifactTabKey[]).flatMap(tab => {
    const artifacts = (detail.artifacts ?? []).filter(a => REPORT_TAB_ARTIFACT_TYPES[tab].includes(a.artifact_type?.toLowerCase()));
    return artifacts.length ? [{ tab, artifacts }] : [];
  });
  async function read({ tab, artifacts }: (typeof tabs)[number]) {
    const artifact = artifacts.length === 1 ? artifacts[0] : undefined;
    const warning = artifactReadWarnings(tab);
    const result = await readOptionalReportPart(
      () => fetchReportArtifactPayload(reportId, tab, signal, {
        canonicalReportId: detail.report_id, artifact, cache: options.cache, forceRead: options.forceRead,
      }),
      warning.missing, warning.failed, signal,
    );
    parts[tab] = result.value;
    return result.warning;
  }
  // Defer only a registered supplement. A JSON-only archive must still open immediately.
  const evidence = options.view === "article" && tabs.length > 1
    ? tabs.find(entry => entry.tab === "evidence" && entry.artifacts.every(a => a.report_id === detail.report_id && a.artifact_id))
    : undefined;
  const initialTabs = evidence ? tabs.filter(entry => entry !== evidence) : tabs;
  if (options.onPrimaryRead && initialTabs.length > 1) {
    const primary = initialTabs.shift()!;
    const warning = await read(primary);
    if (warning) warnings.push(warning);
    if (parts[primary.tab]) options.onPrimaryRead(normalizeReportDetail(detail, { ...parts, warnings }));
  }
  const remaining = await Promise.all(initialTabs.map(read));
  const defer = evidence && Object.values(parts).some(Boolean);
  if (evidence && !defer) remaining.push(await read(evidence));
  const view = normalizeReportDetail(detail, { ...parts, warnings: warnings.concat(remaining.filter(w => w !== null)) });
  // The named CME reader already opens the frozen chain. The generic JSON
  // summary would read it again and display only the trade date.
  const frozenCme = detail.family === "cme_options_research_markdown" && parts.analysis &&
    (detail.structured_payload?.schema_version === "cme_main_analysis.v1" ||
     detail.structured_payload?.schema_version === "cme_options_analysis.v2");
  if (evidence && defer && !frozenCme) view.deferred_evidence_ids = evidence.artifacts.map(a => a.artifact_id);
  return view;
}

export function normalizeReportDetail(detail: ReportDetailResponse, parts: {
  analysis?: ReportArtifactContentView | null;
  source?: ReportArtifactContentView | null;
  visual?: ReportArtifactContentView | null;
  evidence?: ReportArtifactContentView | null;
  warnings?: ReportWarningItem[];
} = {}): ReportDetailView {
  const { analysis = null, source = null, visual = null, evidence = null } = parts;

  const tabs: Partial<Record<ReportArtifactTabKey, ReportArtifactContentView>> = {};
  if (analysis) tabs.analysis = analysis;
  const bundle = detail.structured_payload;
  if (analysis?.format === "markdown" && detail.reader_markdown
      && (detail.family === "gold_policy_daily_report" || detail.family === "gold_session_research_markdown"
        || detail.family === "final_report_markdown" || detail.family === "macro_report")) {
    tabs.analysis = { ...analysis, content: detail.reader_markdown, originalContent: analysis.content };
  }
  if (analysis?.format === "markdown" && detail.family === "gold_macro_daily_markdown"
      && bundle?.schema_version === "gold_macro_daily_bundle.v1" && Array.isArray(bundle.sections)) {
    let body = (detail.reader_markdown || analysis.content).replace(/^(分析截止北京时间 [^\n]+?。)不使用金十数据。$/m, "$1");
    for (const section of bundle.sections) {
      if (section.section_id === "research_scope" || section.section_id === "research_quality") {
        body = body.replace(`\n\n## ${section.title}\n\n${section.body}`, "");
      }
    }
    if (body !== analysis.content) tabs.analysis = { ...analysis, content: body, originalContent: analysis.content };
  }
  if (source) tabs.source = source;
  if (visual) tabs.visual = visual;
  if (evidence) tabs.evidence = evidence;

  const availableTabs = (Object.keys(REPORT_DETAIL_TAB_CONFIG) as ReportArtifactTabKey[]).filter(
    (tab) => tabs[tab]?.available,
  );
  const analysisUnavailable = detail.family === "macro_report"
    && analysis?.content.includes("## 本次报告不可用") === true;
  const dataStatus = analysisUnavailable
    ? "unavailable"
    : normalizeDataStatus(detail.data_status) as DataStatus;
  // The same release URL can be cited across series, dates and availability states.
  const sourceRefs = (detail.source_refs ?? []).map(mapSourceRef);
  const artifactRefs = (detail.artifact_refs ?? detail.artifacts ?? []).map(mapArtifactRef);
  const warnings = [
    ...(detail.warnings ?? []),
    ...(parts.warnings ?? []),
  ]
    .filter((item, index, array) => array.findIndex((candidate) => candidate.code === item.code && candidate.message === item.message) === index)
    .filter((item) => !INFO_ONLY_WARNING_CODES.has(item.code));

  // Weekly revision detail qualification is part of its structured read model,
  // whereas the index exposes these fields directly. Do not inspect arbitrary
  // report artifacts or borrow the list's qualification to fill a detail.
  const weeklyQualification = detail.family === "weekly_context_revision_supplement"
    ? detail.structured_payload : null;
  const bool = (value: unknown) => typeof value === "boolean" ? value : null;
  const text = (value: unknown) => typeof value === "string" && value.trim() ? value.trim() : null;
  const topPermission = bool(detail.publish_allowed);
  const structuredPermission = bool(weeklyQualification?.publish_allowed);
  const topPublication = text(detail.publication_status);
  const structuredPublication = text(weeklyQualification?.publication_status);
  const qualificationConflict = (topPermission !== null && structuredPermission !== null && topPermission !== structuredPermission)
    || (topPublication !== null && structuredPublication !== null && topPublication.toLowerCase() !== structuredPublication.toLowerCase());

  return {
    report_id: detail.report_id,
    original_url: originalReportUrl(bundle),
    meta: {
      report_id: detail.report_id,
      superseded_by_report_id: detail.superseded_by_report_id ?? undefined,
      type: detail.family,
      family: detail.family,
      title: detail.title,
      asset: detail.asset ?? undefined,
      trade_date: detail.trade_date ?? undefined,
      dataDate: detail.trade_date ?? undefined,
      asOf: normalizeResearchIdentity(detail.research_identity)?.data_as_of ?? undefined,
      run_id: detail.run_id ?? undefined,
      snapshot_id: detail.snapshot_id ?? undefined,
      format: analysis?.format ?? visual?.format ?? evidence?.format ?? source?.format ?? "markdown",
      status: dataStatus,
      generated_at: detail.generated_at ?? undefined,
      source_refs: sourceRefs,
      lifecycle_status: detail.lifecycle_status,
      review_status: detail.review_status,
      input_snapshot_ids: detail.input_snapshot_ids ?? [],
      warning_count: warnings.length,
      artifact_count: detail.artifacts?.length ?? 0,
      report_identity: detail.report_identity ?? null,
      publish_allowed: topPermission ?? structuredPermission,
      qualification: detail.qualification ?? null,
      authority: detail.authority,
      output_mode: detail.output_mode,
      publication_status: topPublication ?? structuredPublication,
      qualification_conflict: qualificationConflict,
    },
    data_status: dataStatus,
    source_refs: sourceRefs,
    artifact_refs: artifactRefs,
    warnings,
    tabs,
    available_tabs: availableTabs,
    final_trade_plan: normalizeResearchTradePlan(detail.structured_payload?._reader_trade_plan, {
      report_id: detail.report_id, run_id: detail.run_id, snapshot_id: detail.snapshot_id ?? null, trade_date: detail.trade_date,
    }),
    structured_payload: detail.structured_payload ?? null,
    reader_brief: detail.reader_brief ?? null,
    research_identity: normalizeResearchIdentity(detail.research_identity),
    current_context: detail.current_context?.relationship === "current_context_only" ? detail.current_context : null,
    result_identity: normalizeResultIdentity(detail.result_identity),
    generation_trace: extractGenerationTrace(detail.structured_payload),
    gold_macro_overview: detail.gold_macro_overview ?? null,
    market_odds_evidence: detail.market_odds_evidence ?? null,
    llm_audits: detail.llm_audits ?? [],
  };
}
