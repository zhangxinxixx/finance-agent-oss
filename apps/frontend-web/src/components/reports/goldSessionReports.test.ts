import { expect, it } from "vitest";
import { getReportListStatus, getReportTitle } from "./reportListMeta";
import { dedupeSupportedReports, filterReports } from "./reportsPageModel";
import { readReportsQuery } from "./reportsNavigation";

it("同日初版、美盘前与数据后研判分别可读，仅重复的报告折叠", () => {
  const rows = ["首版", "美盘前", "数据后"].map((title, i) => ({
    type: "gold_session_research", family: "gold_session_research_markdown", trade_date: "2026-12-11",
    available: true, format: "markdown", output_mode: "research", publish_allowed: false,
    report_id: "gold_session_research:" + i, run_id: "edition-" + i, title,
  }));
  expect(dedupeSupportedReports([...rows, rows[1]]).map(getReportTitle)).toEqual(["首版", "美盘前", "数据后"]);
  const { filters } = readReportsQuery(new URLSearchParams("asset=XAUUSD&types=gold_session_research"));
  expect(filterReports(rows, "", filters)).toEqual(rows);
  expect(filterReports(rows, "", { ...filters, asset: "OG" })).toEqual([]);
  expect(getReportListStatus(rows[0]).label).toBe("仅供研究");
  expect(getReportListStatus({ ...rows[1], authority: "historical_only", output_mode: "historical_replay" }).label).toBe("历史参考");
});
