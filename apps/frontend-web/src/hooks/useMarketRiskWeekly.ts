import { skipToken, useQuery } from "@tanstack/react-query";
import { fetchRegisteredAnalysis, fetchReportDetail } from "@/adapters/reports";
import { reportsIndexQuery } from "@/hooks/useReports";
import type { ReportDetailResponse, ReportIndexItem } from "@/types/reports";

const TYPE = "market_risk_weekly";
const FAMILY = "market_risk_weekly_markdown";

export function marketRiskEditions(items: ReportIndexItem[]) {
  return items.filter(item => item.available && item.type === TYPE && item.family === FAMILY
    && item.report_id && item.run_id && item.trade_date && item.snapshot_id
    && item.report_id === TYPE + ":" + item.run_id);
}

export function checkRiskEdition(item: ReportIndexItem, detail: ReportDetailResponse) {
  if (detail.family !== FAMILY || !item.report_id || detail.report_id !== item.report_id
      || detail.trade_date !== item.trade_date || detail.run_id !== item.run_id
      || !detail.snapshot_id || detail.snapshot_id !== item.snapshot_id || detail.superseded_by_report_id
      || detail.report_identity?.analysis_cutoff !== item.analysis_cutoff
      || detail.output_mode !== "research" || detail.publish_allowed !== false || detail.authority !== "research_candidate"
      || detail.publication_status !== "not_published" || detail.review_status !== "pending"
      || !["live", "partial"].includes(detail.data_status)) {
    throw new Error("目录和正文的版次或研究状态不一致，请重新读取。");
  }
}

export function useMarketRiskWeekly(requested: string | null) {
  const index = useQuery(reportsIndexQuery(true, TYPE));
  const editions = marketRiskEditions(index.data?.payload.reports ?? []);
  const selected = requested === null ? editions[0] : editions.find(item => item.report_id === requested);
  const id = selected?.report_id;
  const article = useQuery({
    queryKey: ["reports", TYPE, id, selected?.snapshot_id, selected?.trade_date, selected?.analysis_cutoff],
    queryFn: id && selected ? async ({ signal, client }) => {
      const detail = await fetchReportDetail(id, signal, "article");
      checkRiskEdition(selected, detail);
      const content = await fetchRegisteredAnalysis(detail, signal, client);
      if (!content?.trim()) throw new Error("该期周报缺少已登记的正文。");
      return content;
    } : skipToken,
    retry: false,
  });
  return { index, editions, selected, article };
}
