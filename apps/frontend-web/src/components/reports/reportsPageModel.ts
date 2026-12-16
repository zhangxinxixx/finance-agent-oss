import { getReportItemKey, getReportListStatus, isSupportedReportType, reportMatchesAsset, reportSearchText } from "@/components/reports/reportListMeta";
import type { ReportFilters } from "@/components/reports/reportsRailOptions";
import type { ReportIndexItem } from "@/types/reports";

const shanghaiDay = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" });

/** The filters refer to inclusive Shanghai calendar dates, not rolling 24-hour windows. */
function tradeDateRange(range: string | null) {
  const days = range === "1d" ? 1 : range === "7d" ? 7 : range === "30d" ? 30 : 0;
  if (!days) return null;
  const end = shanghaiDay.format(new Date());
  const start = new Date(end + "T00:00:00Z");
  start.setUTCDate(start.getUTCDate() - days + 1);
  return { start: start.toISOString().slice(0, 10), end };
}

export function dedupeSupportedReports(indexItems: ReportIndexItem[], allEditions = false): ReportIndexItem[] {
  const seen = new Map<string, ReportIndexItem>();
  for (const [index, item] of indexItems.entries()) {
    if (!isSupportedReportType(item.type)) continue;
    const byEdition = allEditions || item.type === "gold_policy_daily" || item.type === "gold_macro_daily"
      || item.type === "gold_session_research" || item.type === "gold_close_review" || item.type === "gold_macro_weekly"
      || item.type === "jin10_market_observation_report" || item.type === "final_report";
    // Re-running one archived morning edition can otherwise fill the whole first page.
    // Search and the all-editions view always address individual registered reports.
    const replay = !allEditions && item.type === "gold_macro_daily" && item.output_mode === "historical_replay"
      && item.authority === "historical_only" && item.analysis_cutoff && item.title;
    const key = replay
      ? JSON.stringify([item.type, item.output_mode, item.trade_date, item.analysis_cutoff, item.title, getReportListStatus(item).label])
      : byEdition ? getReportItemKey(item, index) : JSON.stringify([item.type, item.trade_date]);
    const existing = seen.get(key);
    if (!existing || compareReportFreshness(item, existing) > 0) {
      seen.set(key, item);
    }
  }
  return Array.from(seen.values()).sort((a, b) => {
    const left = typeof a.trade_date === "string" ? a.trade_date : "";
    const right = typeof b.trade_date === "string" ? b.trade_date : "";
    return right.localeCompare(left);
  });
}

/**
 * The report index can contain incomplete or malformed records. A header date
 * is useful only when the record supplies a real calendar day, not a timestamp
 * or a date string that JavaScript happens to coerce.
 */
export function isValidReportTradeDate(value: string | null | undefined): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  if (year < 1) return false;

  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  date.setUTCHours(0, 0, 0, 0);
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

/** Latest valid trade day across the already displayable report index. */
export function getLatestReportTradeDate(allReports: ReportIndexItem[]): string | null {
  let latestDate: string | null = null;
  for (const report of allReports) {
    if (isValidReportTradeDate(report.trade_date) && (!latestDate || report.trade_date > latestDate)) {
      latestDate = report.trade_date;
    }
  }
  return latestDate;
}

function compareReportFreshness(next: ReportIndexItem, current: ReportIndexItem): number {
  if (next.family === "cme_options_research_markdown" && current.family === next.family) {
    const finalEdition = (item: ReportIndexItem) => item.available && item.bulletin_phase === "FINAL";
    if (finalEdition(next) !== finalEdition(current)) return finalEdition(next) ? 1 : -1;
  }
  const nextGeneratedAt = Date.parse(next.generated_at ?? "");
  const currentGeneratedAt = Date.parse(current.generated_at ?? "");
  const hasNextGeneratedAt = Number.isFinite(nextGeneratedAt);
  const hasCurrentGeneratedAt = Number.isFinite(currentGeneratedAt);
  if (hasNextGeneratedAt || hasCurrentGeneratedAt) {
    return (hasNextGeneratedAt ? nextGeneratedAt : 0) - (hasCurrentGeneratedAt ? currentGeneratedAt : 0);
  }
  return (next.run_id ?? "").localeCompare(current.run_id ?? "");
}

export function filterReports(
  allReports: ReportIndexItem[],
  searchQuery: string,
  filters: ReportFilters,
): ReportIndexItem[] {
  const searchNeedle = searchQuery.trim().toLowerCase();
  const dates = tradeDateRange(filters.dateRange);

  return allReports.filter((item) => {
    if (searchNeedle) {
      const matchesSearch = reportSearchText(item).includes(searchNeedle);
      if (!matchesSearch) return false;
    }

    if (filters.reportTypes.length > 0 && !filters.reportTypes.includes(item.type)) {
      return false;
    }

    if (filters.asset && filters.asset !== "all") {
      if (!reportMatchesAsset(item, filters.asset)) {
        return false;
      }
    }

    if (filters.status) {
      if (getReportListStatus(item).key !== filters.status) return false;
    }

    if (dates && (!isValidReportTradeDate(item.trade_date) || item.trade_date < dates.start || item.trade_date > dates.end)) {
      return false;
    }

    return true;
  });
}
