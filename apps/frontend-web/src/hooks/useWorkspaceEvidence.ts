import { useQuery } from "@tanstack/react-query";
import { ApiError, fetchJson } from "@/adapters/apiClient";
import { fetchGoldWorkspace } from "@/adapters/goldWorkspace";
import { workspaceEditionBinding } from "@/adapters/editionEvidence";
import { useDashboardEdition } from "@/features/dashboard/useDashboardEdition";
import type { DashboardOverviewResponse } from "@/types/dashboard";

// Both surfaces use the same verified edition. Market data remains independently readable.
export function useWorkspaceEvidence() {
  const workspaceQuery = useQuery({
    queryKey: ["gold-workspace", { includeOptions: false, includeTopics: true, includeCommentary: false }],
    queryFn: ({ signal }) =>
      fetchGoldWorkspace({ includeOptions: false, includeTopics: true, includeCommentary: false, signal }),
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
    retry: 1,
  });
  const summaryQuery = useQuery({
    queryKey: ["dashboard-overview", { includeLiveContext: false }],
    queryFn: ({ signal }) =>
      fetchJson<Pick<DashboardOverviewResponse, "latest_reports" | "risk_alerts">>(
        "/api/dashboard/overview?include_live_context=false",
        { signal },
      ),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: (failureCount, err) => !(err instanceof ApiError && err.status === 404) && failureCount < 1,
  });
  const reports = summaryQuery.data?.latest_reports ?? [];
  const archive = useDashboardEdition(workspaceQuery.data, reports, workspaceQuery.isError || summaryQuery.isError);
  const workspace = workspaceQuery.data;
  const reads = { workspaceQuery, summaryQuery, reports, archive };
  if (!workspace) return { ...reads, report: null, draftUrl: null, editionId: null, researchReadFailed: workspaceQuery.isError };
  const current = workspace.research;
  const researchReadFailed = workspaceQuery.isError || workspace.read_status?.research === "timeout" ||
    current.latest_reason === "research_database_unavailable" || current.latest_reason === "research_projection_unavailable";
  const draftUrl = !researchReadFailed && current.has_model_draft && current.latest_run_id &&
    current.latest_trade_date && current.latest_reason === "research_draft_needs_revision"
    ? `/reports/drafts/${encodeURIComponent(current.latest_run_id)}` : null;
  const report = draftUrl ? null : current.status !== "unavailable" && current.report_id && current.trade_date
    ? current : archive.archivedResearch;
  const editionId = report && workspaceEditionBinding(report) === "matched" ? report.report_id : null;
  return { ...reads, report, draftUrl, editionId, researchReadFailed };
}
