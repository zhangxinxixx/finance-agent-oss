import type { ReactNode } from "react";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import type { ReportDetailResponse, ReportIndexItem } from "@/types/reports";
import { latestOptionReports, optionReportReading, useDashboardOptionReports } from "./useDashboardOptionReports";

const day = "2026-12-10", id = "options_research:report-a";
const item: ReportIndexItem = {
  report_id: id, type: "options_report", family: "cme_options_research_markdown",
  trade_date: day, run_id: "a", generated_at: "2026-12-11T10:00:00Z",
  available: true, bulletin_phase: "PRELIMINARY", output_mode: "research", format: "markdown+json",
};
const summary: ReportIndexItem = { ...item, type: "options_analysis", family: "cme",
  report_id: "cme-typed:abc", run_id: "b", trade_date: "2026-12-11", bulletin_phase: undefined };
const primary = { report_id: id, artifact_id: id + ":analysis.md", artifact_type: "analysis_md", file_path: "analysis.md", is_primary: true };
const research: ReportDetailResponse = {
  report_id: id, family: item.family!, trade_date: day, asset: "XAUUSD", run_id: item.run_id, snapshot_id: id,
  data_status: "live", title: "黄金期权结构报告", lifecycle_status: "generated", review_status: "not_required",
  output_mode: "research", publish_allowed: false, artifacts: [primary],
  source_refs: [], artifact_refs: [], input_snapshot_ids: [], warnings: [], review_items: [],
  structured_payload: {
    schema_version: "cme_main_analysis.v1", snapshot_id: id, trade_date: day, run_id: "a",
    data_source: { product: "OG", status: "PRELIMINARY" },
    cme_main_analysis: { trade_date: day, stage: "PRELIMINARY" },
  },
};
const typed: ReportDetailResponse = {
  ...research, family: "cme", trade_date: summary.trade_date, run_id: "b", report_id: summary.report_id!, snapshot_id: null,
  structured_payload: { product: "OG", snapshot_id: "abc", data_source_status: "PRELIM", core_conclusion: "公告结构结论" },
};
afterEach(() => vi.unstubAllGlobals());

it("优先选最新公告日内的终版，并独立保留日期较新的数据报告", () => {
  const final = { ...item, report_id: "final", bulletin_phase: "FINAL" as const, generated_at: "2026-12-11T08:00:00Z" };
  const replay = { ...final, trade_date: "2026-12-12", report_id: "replay", output_mode: "historical_replay" };
  const previous = { ...final, trade_date: "2026-12-09", report_id: "previous" };
  const future = { ...final, trade_date: "2026-12-12", report_id: "not-ready", available: false };
  expect(latestOptionReports([previous, item, final, replay, summary, future])).toEqual({ analysis: summary, research: final });
  expect(latestOptionReports([previous, item, replay]).research).toBe(item);
  expect(latestOptionReports([summary]).research).toBeUndefined();
});

it("不能跨报告、运行、公告版本或快照摘录，初版和终版不能互借", () => {
  expect(optionReportReading(summary, typed)).toMatchObject({ version: "PRELIMINARY", text: "公告结构结论" });
  expect(optionReportReading(item, { ...research, reader_brief: "本版要点<!--research-->全文" }).text).toBe("本版要点");
  for (const patch of [{ report_id: "b" }, { run_id: "b" }, { trade_date: "2026-12-09" }, { snapshot_id: "b" },
    { data_status: "unavailable" }, { output_mode: "historical_replay" }, { superseded_by_report_id: "new" }, { review_status: "blocked" }]) {
    expect(() => optionReportReading(item, { ...research, ...patch })).toThrow();
  }
  expect(() => optionReportReading({ ...item, bulletin_phase: "FINAL" }, research)).toThrow(/版次/);
  expect(() => optionReportReading(summary, { ...typed, structured_payload: { ...typed.structured_payload, snapshot_id: "b" } })).toThrow(/快照/);
});

it("新稿没有独立摘要时按登记 ID 读取主稿，保留反证、上下确认，不请求其他附件", async () => {
  const article = "## 一句话主判断与期货盘面\n\n**盘面** 本版判断和最强反证。\n\n**持仓变化** 按月分开。\n\n**上方确认** 等待。\n\n**下方确认** 暂缺。\n\n## 后文\n\n其他材料";
  const replies = new Map<string, unknown>([
    ["/api/reports/index?report_type=options_analysis%2Coptions_report&registered_only=true", { asset: "XAUUSD", reports: [summary, item] }],
    ["/api/reports/cme-typed%3Aabc?view=reader", typed],
    ["/api/reports/options_research%3Areport-a?view=reader", research],
    ["/api/reports/options_research%3Areport-a/analysis", { ...primary, content: article }],
  ]);
  const request = vi.fn(async (url: string) => Response.json(replies.get(url)));
  vi.stubGlobal("fetch", request);
  const client = new QueryClient();
  const fullIndex = ["reports", "index", { registeredOnly: true }];
  const cached = { payload: { asset: "XAUUSD", reports: [] }, readAt: "2026-12-10T09:00:00Z" };
  client.setQueryData(fullIndex, cached);
  const { result, unmount } = renderHook(() => useDashboardOptionReports(true), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  await waitFor(() => expect(result.current.research.read.isSuccess).toBe(true));
  expect(result.current.analysis.read.data?.text).toBe("公告结构结论");
  expect(result.current.research.read.data?.text).toMatch(/最强反证[\s\S]*持仓变化[\s\S]*上方确认[\s\S]*下方确认/);
  expect(result.current.research.read.data?.text).not.toContain("其他材料");
  expect(request.mock.calls.map(([url]) => url).sort()).toEqual([...replies.keys()].sort());
  expect(client.getQueryData(fullIndex)).toEqual(cached);
  unmount();
  client.clear();
});
