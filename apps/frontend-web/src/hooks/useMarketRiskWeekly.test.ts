import { describe, expect, it } from "vitest";
import { getReportListStatus, inferAssetLabel, reportTypeLabel } from "@/components/reports/reportListMeta";
import { checkRiskEdition, marketRiskEditions } from "./useMarketRiskWeekly";
import type { ReportDetailResponse, ReportIndexItem } from "@/types/reports";

const item: ReportIndexItem = {
  type: "market_risk_weekly", family: "market_risk_weekly_markdown", trade_date: "2026-12-11",
  report_id: "market_risk_weekly:edition", snapshot_id: "market_risk_weekly:hash", run_id: "edition",
  available: true, format: "markdown+json", data_status: "partial", lifecycle_status: "draft",
  output_mode: "research", authority: "research_candidate", review_status: "pending",
  publication_status: "not_published", publish_allowed: false, analysis_cutoff: "2026-12-13T12:30:00+08:00",
};
const detail: ReportDetailResponse = {
  report_id: "market_risk_weekly:edition", run_id: "edition", snapshot_id: "market_risk_weekly:hash",
  trade_date: item.trade_date, family: "market_risk_weekly_markdown", title: "市场风险周报",
  data_status: "partial", lifecycle_status: "draft", review_status: "pending",
  authority: "research_candidate", output_mode: "research", publish_allowed: false, publication_status: "not_published",
  report_identity: { analysis_cutoff: item.analysis_cutoff },
  source_refs: [], artifact_refs: [], warnings: [], artifacts: [], input_snapshot_ids: [], review_items: [],
};

describe("市场风险周报", () => {
  it("独立登记，不把黄金宏观周报或不完整的索引混入候选目录", () => {
    expect(marketRiskEditions([item, { ...item, type: "gold_macro_weekly" }, { ...item, available: false },
      { ...item, run_id: "another" }, { ...item, snapshot_id: null }])).toEqual([item]);
    expect(reportTypeLabel(item.type)).toBe("市场风险周报");
    expect(inferAssetLabel(item)).toBe("MARKET");
    expect(getReportListStatus(item)).toMatchObject({ key: "review", referenceOnly: true });
  });
  it("校验报告身份、快照、时点与研究资格", () => {
    expect(() => checkRiskEdition(item, detail)).not.toThrow();
    for (const mismatch of [
      { run_id: "new" }, { snapshot_id: "other" }, { report_id: "other" }, { family: "gold_macro_weekly_markdown" },
      { publish_allowed: true }, { authority: "historical_only" }, { report_identity: { analysis_cutoff: "later" } },
      { trade_date: "2026-12-18" }, { data_status: "unavailable" }, { superseded_by_report_id: "later" },
    ]) {
      expect(() => checkRiskEdition(item, { ...detail, ...mismatch })).toThrow();
    }
  });
});
