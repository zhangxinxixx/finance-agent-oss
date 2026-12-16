import type { ReactNode } from "react";
import { RefreshCw, Search } from "lucide-react";
import {
  getReportDetailId,
  shortRunId,
  getReportItemKey,
  getReportListStatus,
  getReportTitle,
  reportEditionStamp,
  inferAssetLabel,
  reportAssetLabel,
  reportTypeLabel,
  type ReportListStatusKey,
  type SupportedReportType,
} from "@/components/reports/reportListMeta";
import {
  ASSET_OPTIONS,
  DATE_RANGE_OPTIONS,
  STATUS_OPTIONS,
  type ReportFilters,
} from "@/components/reports/reportsRailOptions";
import { Button, StateNotice, StatusPill, type PillTone } from "@/components/ui/primitives";
import type { ReportIndexItem } from "@/types/reports";

interface ReportTabOption {
  value: SupportedReportType | "all";
  label: string;
  count?: number;
}

// Keep the reading sequence stable even when one archive has many historical editions.
const QUICK_REPORTS: ReportTabOption["value"][] = [
  "all", "gold_macro_daily", "options_report", "gold_session_research", "gold_macro_weekly",
  "market_risk_weekly", "gold_policy_daily", "macro_report", "final_report",
];

export interface ReportsCenterViewProps {
  allReports: ReportIndexItem[];
  archiveCount: number;
  allEditions: boolean;
  onEditionsChange: (all: boolean) => void;
  filteredReports: ReportIndexItem[];
  pagedReports: ReportIndexItem[];
  latestTradeDate: string | null;
  isRetainedIndex?: boolean;
  asset: string | null;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  filters: ReportFilters;
  onFiltersChange: (next: ReportFilters | ((current: ReportFilters) => ReportFilters)) => void;
  onResetFilters: () => void;
  activeReportTab: SupportedReportType | "all";
  reportTabs: ReportTabOption[];
  onReportTabChange: (value: SupportedReportType | "all") => void;
  currentPage: number;
  totalPages: number;
  pageSize: number;
  onPageChange: (page: number) => void;
  isRefreshing: boolean;
  onRefresh: () => void;
  onSelectReport: (item: ReportIndexItem) => void;
  statusFooter?: ReactNode;
}

function statusPillTone(key: ReportListStatusKey): PillTone {
  if (key === "published") return "good";
  if (key === "review") return "warn";
  if (key === "archived") return "neutral";
  return "info";
}

function reportTypeTone(type: string | null | undefined): "gold" | "blue" | "purple" | "up" | "info" | "neutral" {
  switch (type) {
    case "gold_macro_daily":
    case "gold_macro_weekly":
    case "gold_policy_daily":
      return "gold";
    case "options_report":
    case "options_analysis":
    case "cme_options_daily":
      return "blue";
    case "gold_session_research":
    case "gold_period_review":
      return "purple";
    case "gold_close_review":
    case "final_report":
      return "up";
    case "macro_report":
    case "market_risk_weekly":
    case "jin10_market_observation_report":
      return "info";
    default:
      return "neutral";
  }
}

function buildVisiblePages(currentPage: number, totalPages: number): Array<number | "ellipsis"> {
  const candidates = Array.from({ length: totalPages }, (_, idx) => idx + 1).filter(
    (page) => page === 1 || page === totalPages || Math.abs(page - currentPage) <= 1,
  );
  const result: Array<number | "ellipsis"> = [];
  candidates.forEach((page, idx) => {
    result.push(page);
    const next = candidates[idx + 1];
    if (next && next - page > 1) result.push("ellipsis");
  });
  return result;
}

/** Editorial v3.3.8 / v3.3.9 Reports Center surface preserving backend report qualification metadata. */
export function ReportsCenterView({
  allReports,
  archiveCount,
  allEditions,
  onEditionsChange,
  filteredReports,
  pagedReports,
  latestTradeDate,
  isRetainedIndex = false,
  asset,
  searchQuery,
  onSearchChange,
  filters,
  onFiltersChange,
  onResetFilters,
  activeReportTab,
  reportTabs,
  onReportTabChange,
  currentPage,
  totalPages,
  pageSize,
  onPageChange,
  isRefreshing,
  onRefresh,
  onSelectReport,
  statusFooter,
}: ReportsCenterViewProps) {
  const hasActiveFilters =
    Boolean(searchQuery.trim()) ||
    filters.reportTypes.length > 0 ||
    filters.asset !== null ||
    filters.status !== null ||
    filters.dataSource !== null ||
    filters.dateRange !== null;

  const visibleTabs = QUICK_REPORTS.flatMap(value => reportTabs.filter(tab => tab.value === value));
  if (!QUICK_REPORTS.includes(activeReportTab)) {
    visibleTabs.push(...reportTabs.filter(tab => tab.value === activeReportTab));
  }

  const startItem = filteredReports.length === 0 ? 0 : (currentPage - 1) * pageSize + 1;
  const endItem = Math.min(filteredReports.length, currentPage * pageSize);
  const visiblePages = buildVisiblePages(currentPage, totalPages);

  return (
    <div>
      <header className="v338-page-head">
        <div className="v338-page-head-stack">
          <div className="v338-page-head-title">
            <h1>报告中心</h1>
            <span className="v338-page-head-meta v338-num">
              共 {archiveCount} 份已登记报告 · <span>{isRetainedIndex ? "上次索引内最新报告交易日" : "索引内最新报告交易日"}</span><span className="fa-workspace-context-chip-value">{latestTradeDate ?? "未知"}</span> · 默认资产 {reportAssetLabel(asset)}
            </span>
          </div>
        </div>
        <div className="v338-page-head-actions">
          <Button size="sm" onClick={onRefresh} disabled={isRefreshing}>
            <RefreshCw size={13} className={isRefreshing ? "animate-spin" : ""} aria-hidden="true" />
            刷新索引
          </Button>
        </div>
      </header>

      <section className="v338-panel" aria-label="报告筛选与列表">
        <div className="v338-report-filterbar" aria-label="筛选导航">
          <div className="v338-seg" role="tablist" aria-label="快捷报告分类">
            {visibleTabs.map((tab) => (
              <button
                key={tab.value}
                type="button"
                role="tab"
                aria-selected={activeReportTab === tab.value}
                className={activeReportTab === tab.value ? "active" : ""}
                onClick={() => onReportTabChange(tab.value)}
              >
                {tab.value === "gold_macro_daily" ? "宏观早报与收盘复盘" : tab.label}
                {typeof tab.count === "number" ? (
                  <span className="v338-num ml-1 opacity-70">{tab.count}</span>
                ) : null}
              </button>
            ))}
          </div>

          <div className="v338-report-controls">
            <label className="relative inline-flex items-center">
              <span className="sr-only">搜索报告</span>
              <Search
                size={13}
                className="pointer-events-none absolute left-2.5 text-[var(--ink-muted)]"
                aria-hidden="true"
              />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => onSearchChange(e.target.value)}
                placeholder="标题、交易日或报告 ID…"
                className="h-8 w-[210px] rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--bg-surface)] pl-8 pr-2.5 text-[12px] text-[var(--ink-1)] placeholder:text-[var(--ink-muted)]"
              />
            </label>

            <select
              aria-label="按报告类型筛选"
              className="v338-select"
              value={activeReportTab}
              onChange={(e) => onReportTabChange(e.target.value as SupportedReportType | "all")}
            >
              {reportTabs.map((tab) => (
                <option key={tab.value} value={tab.value}>
                  {tab.value === "all" ? "全部报告类型" : `${tab.label} (${tab.count ?? 0})`}
                </option>
              ))}
            </select>

            <select
              aria-label="按报告状态筛选"
              className="v338-select"
              value={filters.status ?? ""}
              onChange={(e) =>
                onFiltersChange((curr) => ({
                  ...curr,
                  status: e.target.value || null,
                }))
              }
            >
              <option value="">全部状态</option>
              {STATUS_OPTIONS.map((opt) => (
                <option key={opt.key} value={opt.key}>
                  {opt.label}
                </option>
              ))}
            </select>

            <select
              aria-label="按资产筛选"
              className="v338-select"
              value={filters.asset ?? "all"}
              onChange={(e) =>
                onFiltersChange((curr) => ({
                  ...curr,
                  asset: e.target.value === "all" ? null : e.target.value,
                }))
              }
            >
              {ASSET_OPTIONS.map((opt) => (
                <option key={opt.key} value={opt.key}>
                  {opt.key === "all" ? "全部资产" : opt.label}
                </option>
              ))}
            </select>

            <select
              aria-label="按时间范围筛选"
              className="v338-select"
              value={filters.dateRange ?? "all"}
              onChange={(e) =>
                onFiltersChange((curr) => ({
                  ...curr,
                  dateRange: e.target.value === "all" ? null : e.target.value,
                }))
              }
            >
              {DATE_RANGE_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>
                  {value === "all" ? "全部时间" : label}
                </option>
              ))}
            </select>

            {hasActiveFilters ? (
              <Button size="sm" variant="ghost" onClick={onResetFilters}>
                重置筛选
              </Button>
            ) : null}
          </div>
        </div>

        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-2 text-[11.5px] text-[var(--ink-muted)]">
          <span className="v338-num">
            筛选结果 {filteredReports.length} / {allReports.length} 份
          </span>
          <span>交易日从新到旧 · 时间为北京时间</span>
          {searchQuery.trim() ? <span>搜索覆盖全部版次</span> :
            <label className="v338-report-editions">
              <input type="checkbox" checked={allEditions} onChange={(event) => onEditionsChange(event.target.checked)} />
              显示全部版次
              {!allEditions && archiveCount > allReports.length && <span>（另有 {archiveCount - allReports.length} 版）</span>}
            </label>}
        </div>

        {filteredReports.length === 0 ? (
          <StateNotice
            kind="empty"
            title={allReports.length === 0 ? "暂无已登记报告" : "没有匹配的报告"}
            message={
              allReports.length === 0
                ? "报告索引已加载，当前尚无可展示的报告。"
                : "请调整搜索关键词或清除筛选条件后重试。"
            }
          />
        ) : (
          <div className="v338-report-list">
            {pagedReports.map((item, idx) => {
              const statusMeta = getReportListStatus(item);
              const id = getReportDetailId(item);
              return (
                <button
                  key={getReportItemKey(item, idx)}
                  type="button"
                  id={id ? `report-${id}` : undefined}
                  disabled={!id}
                  className="v338-report-row"
                  onClick={() => onSelectReport(item)}
                >
                  <div className="v338-report-meta-col">
                    <strong className="v338-num">{item.trade_date || "—"}</strong>
                    <span className="v338-report-type-tag" data-tone={reportTypeTone(item.type)}>{reportTypeLabel(item.type)}</span>
                  </div>
                  <div className="v338-report-body min-w-0">
                    <div className="v338-report-title">{getReportTitle(item)}</div>
                    <div className="v338-report-sub v338-num">
                      {item.output_mode === "historical_replay" && <span>历史回放</span>}
                      <span>{reportEditionStamp(item)}</span>
                      <span>{reportAssetLabel(inferAssetLabel(item))}</span>
                      {id && <span title={id}>版次 {shortRunId(item.run_id || id)}</span>}
                    </div>
                  </div>
                  <div className="flex items-center gap-2.5 shrink-0">
                    <StatusPill tone={statusPillTone(statusMeta.key)}>{statusMeta.label}</StatusPill>
                    <span className="v338-text-link">{id ? "阅读 →" : "缺少报告标识"}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {totalPages > 1 ? (
          <div className="mt-4 pt-3 border-t border-[var(--border)] flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11.5px] text-[var(--ink-muted)] v338-num">
              第 {startItem}–{endItem} 份 / 共 {filteredReports.length} 份
            </span>
            <div className="flex items-center gap-1.5">
              <Button
                size="sm"
                onClick={() => onPageChange(currentPage - 1)}
                disabled={currentPage <= 1}
              >
                上一页
              </Button>
              {visiblePages.map((page, idx) =>
                page === "ellipsis" ? (
                  <span key={`ellipsis-${idx}`} className="px-1.5 text-[11.5px] text-[var(--ink-muted)]">
                    …
                  </span>
                ) : (
                  <Button
                    key={page}
                    size="sm"
                    variant={currentPage === page ? "primary" : "ghost"}
                    className="v338-num"
                    onClick={() => onPageChange(page)}
                  >
                    {page}
                  </Button>
                ),
              )}
              <Button
                size="sm"
                onClick={() => onPageChange(currentPage + 1)}
                disabled={currentPage >= totalPages}
              >
                下一页
              </Button>
            </div>
          </div>
        ) : null}
      </section>

      {statusFooter ? (
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11.5px] text-[var(--ink-muted)]">
          {statusFooter}
        </div>
      ) : null}
    </div>
  );
}
