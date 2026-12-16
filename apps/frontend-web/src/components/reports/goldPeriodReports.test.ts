import { expect, it } from "vitest";
import { reportFamilyLabel } from "./reportDetailMeta";
import { getReportListStatus, getReportTitle, isPeriodReview, reportTypeLabel } from "./reportListMeta";
import { dedupeSupportedReports, filterReports } from "./reportsPageModel";
import { readReportsQuery } from "./reportsNavigation";

it.each([["gold_close_review", "黄金收盘复盘"], ["gold_macro_weekly", "黄金宏观周报"]])(
  "%s 可按现货黄金筛选，研究版次与旧日结各自保留", (type, label) => {
    const family = type + "_markdown";
    const rows = ["初稿", "修订"].map((title, i) => ({
      type, family, trade_date: "2026-12-11", available: true, format: "markdown",
      output_mode: "research", publish_allowed: false, report_id: type + ":" + i, run_id: "edition-" + i, title,
    }));
    const old = { ...rows[0], type: "gold_policy_daily", family: "gold_policy_daily_report", report_id: "old" };
    const all = dedupeSupportedReports([...rows, rows[1], old]);
    expect(all.map(getReportTitle)).toEqual(["初稿", "修订", "初稿"]);
    const { filters } = readReportsQuery(new URLSearchParams("asset=XAUUSD&types=" + type));
    expect(filterReports(all, "", filters)).toEqual(rows);
    expect(filterReports(all, "", { ...filters, asset: "OG" })).toEqual([]);
    expect(reportFamilyLabel(family)).toBe(label);
    expect(reportTypeLabel(type)).toBe(label);
    expect(isPeriodReview(family)).toBe(true);
    expect(isPeriodReview(old.family)).toBe(false);
    expect(getReportListStatus(rows[0])).toMatchObject({ label: "仅供研究", referenceOnly: true });
  },
);
