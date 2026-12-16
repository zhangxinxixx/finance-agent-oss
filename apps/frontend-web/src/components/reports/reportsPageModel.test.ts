import { afterEach, expect, it, vi } from "vitest";
import type { ReportIndexItem } from "@/types/reports";
import { reportEditionStamp } from "./reportListMeta";
import { readReportsQuery } from "./reportsNavigation";
import { dedupeSupportedReports, filterReports } from "./reportsPageModel";

const replay: ReportIndexItem = {
  type: "gold_macro_daily", trade_date: "2026-12-11", format: "markdown", available: true,
  title: "黄金宏观早报", report_id: "morning-1", run_id: "run-1", snapshot_id: "snapshot-1",
  output_mode: "historical_replay", authority: "historical_only",
  analysis_cutoff: "2026-12-11T02:35:00Z", generated_at: "2026-12-11T16:05:00Z",
};
const { filters } = readReportsQuery(new URLSearchParams());
afterEach(() => vi.useRealTimers());

it("同一历史回放只在默认列表折叠，其他截点、研究候选和精确版次仍可达", () => {
  const later = { ...replay, report_id: "morning-2", run_id: "run-2", snapshot_id: "snapshot-2", generated_at: "2026-12-11T18:00:00Z" };
  const different = { ...replay, report_id: "other", analysis_cutoff: "2026-12-11T04:00:00Z" };
  const candidate = { ...replay, report_id: "candidate", output_mode: "candidate", authority: "research_candidate" };
  const items = [replay, later, different, candidate, { ...candidate, report_id: "candidate-2" }];
  expect(dedupeSupportedReports(items).map(item => item.report_id)).toEqual(["morning-2", "other", "candidate", "candidate-2"]);
  const all = dedupeSupportedReports(items, true);
  expect(all).toHaveLength(5);
  for (const key of ["snapshot-2", "run-2", "MORNING-2"]) {
    expect(filterReports(all, key, filters)).toEqual([later]);
  }
});

it("今日和近七天按北京时间的自然日过滤，交易日不随浏览器时区改变", () => {
  vi.useFakeTimers();
  const days = ["2026-12-05", "2026-12-06", "2026-12-11", "2026-12-12", "2026-12-13", "2026-12-60"];
  const items = days.map(trade_date => ({ ...replay, trade_date }));
  const range = (dateRange: string) => filterReports(items, "", { ...filters, dateRange }).map(row => row.trade_date);
  vi.setSystemTime(new Date("2026-12-11T15:59:59Z"));
  expect(range("1d")).toEqual(["2026-12-11"]);
  vi.setSystemTime(new Date("2026-12-11T16:00:00Z"));
  expect(range("1d")).toEqual(["2026-12-12"]);
  expect(range("7d")).toEqual(["2026-12-06", "2026-12-11", "2026-12-12"]);
  expect(reportEditionStamp(replay)).toBe("截止 2026-12-11 10:35 · 生成 2026-12-12 00:05");
});
