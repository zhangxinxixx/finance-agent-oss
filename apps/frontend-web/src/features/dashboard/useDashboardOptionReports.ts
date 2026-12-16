import { useMemo } from "react";
import { skipToken, useQuery } from "@tanstack/react-query";
import { cmeReportEvidence } from "@/adapters/cmeReportEvidence";
import { fetchRegisteredAnalysis, fetchReportDetail } from "@/adapters/reports";
import { cmeReaderBrief, cmeReaderParts } from "@/components/reports/ReportArtifactPanel";
import { dedupeSupportedReports } from "@/components/reports/reportsPageModel";
import { reportsIndexQuery } from "@/hooks/useReports";
import type { ReportDetailResponse, ReportIndexItem } from "@/types/reports";

const families = { options_analysis: "cme", options_report: "cme_options_research_markdown" } as const;
type Kind = keyof typeof families;

/** The bulletin data report and the analyst's research may have different dates. */
export function latestOptionReports(items: ReportIndexItem[]) {
  const selected = dedupeSupportedReports(items.filter(item =>
    (item.type === "options_report" || item.type === "options_analysis") && item.family === families[item.type]
    && item.report_id && item.available && item.output_mode !== "historical_replay"
    && item.report_identity?.output_mode !== "historical_replay"));
  return {
    analysis: selected.find(item => item.type === "options_analysis"),
    research: selected.find(item => item.type === "options_report"),
  };
}

function phase(value?: string | null) {
  return value === "PRELIM" ? "PRELIMINARY" : value;
}

export function optionReportReading(item: ReportIndexItem, detail: ReportDetailResponse) {
  const kind = item.type as Kind;
  if (!item.report_id || detail.report_id !== item.report_id || detail.family !== families[kind]
    || !item.trade_date || detail.trade_date !== item.trade_date
    || (item.run_id && detail.run_id !== item.run_id) || (item.snapshot_id && detail.snapshot_id !== item.snapshot_id)
    || detail.superseded_by_report_id) {
    throw new Error("期权报告与目录版次不一致，请刷新目录。");
  }
  if (!["live", "partial"].includes(detail.data_status) || ["blocked", "rejected"].includes(detail.review_status ?? "")
    || detail.output_mode === "historical_replay" || detail.report_identity?.output_mode === "historical_replay") {
    throw new Error("本版期权报告待核验，仅保留档案入口。");
  }
  const payload = detail.structured_payload;
  if (kind === "options_analysis") {
    if (payload?.product !== "OG" || !payload.snapshot_id || item.report_id !== "cme-typed:" + payload.snapshot_id) {
      throw new Error("数据报告与黄金期权快照不一致。");
    }
    return {
      version: phase(typeof payload.data_source_status === "string" ? payload.data_source_status : null),
      text: typeof payload.core_conclusion === "string" ? payload.core_conclusion.trim() : null,
      partial: detail.data_status === "partial",
    };
  }
  const evidence = cmeReportEvidence(detail, item.report_id);
  if (item.bulletin_phase && phase(evidence.version) !== item.bulletin_phase) {
    throw new Error("期权研究与所选公告版次不一致。");
  }
  return { version: phase(evidence.version), text: cmeReaderParts(detail.reader_brief).opening, partial: detail.data_status === "partial" };
}

function useOptionReading(item?: ReportIndexItem) {
  const id = item?.report_id;
  const read = useQuery({
    queryKey: ["reports", "dashboard-option", id, item?.run_id, item?.snapshot_id, item?.trade_date, item?.bulletin_phase],
    queryFn: item && id ? async ({ signal, client }) => {
      const detail = await fetchReportDetail(id, signal, "reader");
      const reading = optionReportReading(item, detail);
      if (item.type === "options_report" && !reading.text) {
        const text = await fetchRegisteredAnalysis(detail, signal, client);
        if (text) reading.text = cmeReaderBrief(text);
      }
      return reading;
    } : skipToken,
    staleTime: 5 * 60_000, retry: false,
  });
  return { item, read };
}

export function useDashboardOptionReports(enabled: boolean) {
  // The general dashboard list is capped at five across all families.
  const index = useQuery({
    ...reportsIndexQuery(true, "options_analysis,options_report"),
    enabled,
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
  });
  const reports = index.data?.payload.reports;
  const latest = useMemo(() => latestOptionReports(reports ?? []), [reports]);
  const analysis = useOptionReading(enabled ? latest.analysis : undefined);
  const research = useOptionReading(enabled ? latest.research : undefined);
  return {
    index, analysis, research,
    isFetching: index.isFetching || analysis.read.isFetching || research.read.isFetching,
    refetch() {
      void index.refetch();
      if (analysis.item) void analysis.read.refetch();
      if (research.item) void research.read.refetch();
    },
  };
}
