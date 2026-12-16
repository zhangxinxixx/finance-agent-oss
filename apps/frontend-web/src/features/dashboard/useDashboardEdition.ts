import { skipToken, useQuery } from "@tanstack/react-query";
import { workspaceEditionBinding } from "@/adapters/editionEvidence";
import { fetchReportWorkspace } from "@/adapters/goldWorkspace";
import { sameResearchInstant } from "@/adapters/researchWorkbench";
import type { ReportItem } from "@/types/dashboard";
import type { GoldWorkspace } from "@/types/gold-workspace";

const workspaceFamilies = new Map([
  ["gold_macro_daily", "gold_macro_daily_markdown"],
  ["final_report", "final_report_markdown"],
  ["observation_report", "observation_report_markdown"],
]);

function canReadArchive(item: ReportItem) {
  const expectedFamily = workspaceFamilies.get(item.type ?? "");
  return Boolean(expectedFamily && (!item.family || item.family === expectedFamily) && item.report_id
    && item.status === "ready" && item.available !== false && item.output_mode !== "historical_replay"
    && item.data_status !== "unavailable" && item.review_status !== "blocked" && item.review_status !== "rejected");
}

function verifiedEdition(item: ReportItem, frozen: GoldWorkspace) {
  const edition = frozen.research;
  const indexIdentity = item.research_identity;
  const fields = ["report_id", "run_id", "snapshot_id", "trade_date"] as const;
  const sameFields = fields.every(key => {
    const expected = item[key] ?? indexIdentity?.[key];
    return expected && expected === edition[key] && (indexIdentity?.[key] == null || indexIdentity[key] === expected);
  });
  const cutoff = item.analysis_cutoff ?? indexIdentity?.data_as_of;
  const cutoffs = [indexIdentity?.data_as_of, indexIdentity?.as_of, edition.research_identity?.as_of];
  return edition.status === "historical" && edition.output_mode !== "historical_replay"
    && workspaceEditionBinding(edition) === "matched" && sameFields
    && [indexIdentity?.binding, edition.research_identity?.binding].every(binding => !binding || binding.status === "matched")
    && sameResearchInstant(cutoff, edition.as_of) && sameResearchInstant(edition.research_identity?.data_as_of, edition.as_of)
    && cutoffs.every(value => value == null || sameResearchInstant(value, edition.as_of));
}

export function useDashboardEdition(workspace: GoldWorkspace | undefined, reports: ReportItem[], readFailed: boolean) {
  const research = workspace?.research;
  const hasReadableDraft = research?.has_model_draft && research.latest_run_id && research.latest_trade_date
    && research.latest_reason === "research_draft_needs_revision";
  const needsArchive = !readFailed && workspace?.read_status?.research === "completed" && research?.status === "unavailable"
    && research.latest_reason !== "research_database_unavailable" && research.latest_reason !== "research_projection_unavailable"
    && !hasReadableDraft;
  const archive = needsArchive ? reports.find(canReadArchive) ?? null : null;
  const reportId = archive?.report_id;
  const read = useQuery({
    queryKey: ["report-workspace", reportId],
    queryFn: reportId ? ({ signal }) => fetchReportWorkspace(reportId, signal) : skipToken,
    staleTime: 60_000,
    retry: false,
  });
  const frozen = archive && !read.isPlaceholderData && !read.error ? read.data : undefined;
  const verified = archive && frozen && verifiedEdition(archive, frozen);
  const error = archive && read.error ? "历史研究档案读取或校验失败，请重试。"
    : frozen && !verified ? "历史档案的版本身份或截止时间无法与报告列表核对。" : null;
  return {
    archive,
    archivedResearch: verified ? frozen.research : null,
    isFetching: Boolean(archive && read.isFetching),
    error,
    refetch: () => { if (reportId) void read.refetch(); },
  };
}
