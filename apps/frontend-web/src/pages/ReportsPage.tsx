import { useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate, useNavigationType, useSearchParams } from "react-router-dom";
import type { FATabOption } from "@/components/shared/FATabBar";
import type { ReportFilters } from "@/components/reports/reportsRailOptions";
import {
  SUPPORTED_REPORT_TYPES,
  getReportDetailId,
  isSupportedReportType,
  reportTypeLabel,
  type SupportedReportType,
} from "@/components/reports/reportListMeta";
import {
  dedupeSupportedReports,
  filterReports,
  getLatestReportTradeDate,
} from "@/components/reports/reportsPageModel";
import { useReports } from "@/hooks/useReports";
import type { ReportIndexItem } from "@/types/reports";
import { readReportsQuery } from "@/components/reports/reportsNavigation";
import { readingErrorMessage } from "@/components/reading/readingFormat";
import { ReportsReadStatus } from "@/components/reports/ReportsReadStatus";
import { StateNotice } from "@/components/ui/primitives";
import { ReportsCenterView } from "@/features/reports/ReportsCenterView";

export function ReportsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const navigationType = useNavigationType();
  const [params, setParams] = useSearchParams();
  const { searchQuery: urlSearch, allEditions, viewMode, currentPage, filters } =
    useMemo(() => readReportsQuery(params), [params]);
  const [searchQuery, setLocalSearch] = useState(urlSearch);
  useEffect(() => {
    if (navigationType !== "REPLACE") setLocalSearch(urlSearch);
  }, [navigationType, urlSearch]);

  function updateQuery(values: Record<string, string | null>, resetPage = true) {
    setParams((current) => {
      const next = new URLSearchParams(current);
      for (const [key, value] of Object.entries(values)) {
        if (value) next.set(key, value); else next.delete(key);
      }
      if (resetPage) next.delete("page");
      return next;
    }, { replace: true });
  }
  function setSearchQuery(q: string) {
    setLocalSearch(q);
    updateQuery({ q: q || null });
  }
  const setCurrentPage = (page: number) => updateQuery({ page: String(page) }, false);
  function setFilters(next: ReportFilters | ((current: ReportFilters) => ReportFilters)) {
    const value = typeof next === "function" ? next(filters) : next;
    updateQuery({ types: value.reportTypes.join(","), asset: value.asset, status: value.status, source: value.dataSource, range: value.dateRange });
  }
  const {
    asset,
    indexItems,
    indexLoading,
    indexError,
    indexHasLoaded,
    indexReadAt,
    datesLoading,
    datesError,
    datesHasLoaded,
    datesReadAt,
    refetch,
  } = useReports({ prioritizeIndex: true, registeredOnly: true });

  const archive = useMemo(() => dedupeSupportedReports(indexItems, true), [indexItems]);
  const includeAll = allEditions || Boolean(searchQuery.trim());
  const allReports = useMemo(() => includeAll ? archive : dedupeSupportedReports(archive), [archive, includeAll]);

  const filteredReports = useMemo(() => {
    return filterReports(allReports, searchQuery, filters);
  }, [allReports, searchQuery, filters]);

  const latestReportTradeDate = useMemo(() => getLatestReportTradeDate(allReports), [allReports]);

  // Keep pagination stable for saved grid and timeline links.
  const pageSize = viewMode === "list" ? 15 : 12;
  const totalPages = Math.max(1, Math.ceil(filteredReports.length / pageSize));
  const pagedReports = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return filteredReports.slice(start, start + pageSize);
  }, [filteredReports, currentPage, pageSize]);

  const returnId = location.hash && indexHasLoaded && pagedReports.map(getReportDetailId)
    .find(id => id && location.hash === "#report-" + encodeURIComponent(id));
  useEffect(() => {
    if (!returnId) return;
    const row = document.getElementById(`report-${returnId}`);
    row?.focus({ preventScroll: true });
    row?.scrollIntoView({ block: "nearest" });
  }, [returnId]);

  const activeReportTab: SupportedReportType | "all" =
    filters.reportTypes.length === 1 && isSupportedReportType(filters.reportTypes[0])
      ? filters.reportTypes[0]
      : "all";
  const reportTabs = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of allReports) {
      counts.set(item.type, (counts.get(item.type) ?? 0) + 1);
    }

    const activeType = filters.reportTypes.length === 1 ? filters.reportTypes[0] : null;
    const availableTypes = SUPPORTED_REPORT_TYPES.filter(
      (type) => (counts.get(type) ?? 0) > 0 || type === activeType,
    );

    const typesToShow = availableTypes.length > 0
      ? availableTypes
      : SUPPORTED_REPORT_TYPES.slice(0, 5);

    return [
      { value: "all", label: "全部", count: allReports.length },
      ...typesToShow.map((type) => ({
        value: type,
        label: reportTypeLabel(type),
        count: counts.get(type) ?? 0,
      })),
    ] satisfies Array<FATabOption<SupportedReportType | "all">>;
  }, [allReports, filters.reportTypes]);

  useEffect(() => {
    if (indexHasLoaded && !indexLoading && !indexError && currentPage > totalPages) {
      setCurrentPage(totalPages);
    }
  }, [currentPage, totalPages, indexHasLoaded, indexLoading, indexError]);

  function resetFilters() {
    setLocalSearch("");
    updateQuery({
      q: null,
      types: null,
      asset: null,
      status: null,
      source: null,
      range: null,
    });
  }

  function handleReportTabChange(next: SupportedReportType | "all") {
    setFilters((current) => ({
      ...current,
      reportTypes: next === "all" ? [] : [next],
    }));
  }

  function handleCardSelect(item: ReportIndexItem) {
    if (!isSupportedReportType(item.type)) return;
    const reportId = getReportDetailId(item);
    if (!reportId) return;
    navigate(`/reports/${encodeURIComponent(reportId)}`, { state: { reportsReturnTo: `/reports${location.search}`, reportSelection: item } });
  }

  const datesStatus = <ReportsReadStatus kind="dates" loading={datesLoading} error={datesError} hasLoaded={datesHasLoaded} readAt={datesReadAt} />;
  const indexStatus = <ReportsReadStatus kind="index" loading={indexLoading} error={indexError} hasLoaded={indexHasLoaded} readAt={indexReadAt} />;

  if (!indexHasLoaded && indexLoading) {
    return (
      <div className="space-y-3" aria-busy="true">
        <StateNotice kind="loading" title="正在加载报告索引…" message="同步全类别研究报告目录" />
        <div className="text-[11.5px] text-[var(--ink-muted)]">{datesStatus}</div>
      </div>
    );
  }

  if (!indexHasLoaded && indexError) {
    return (
      <div className="space-y-3">
        <StateNotice
          kind="error"
          title="报告索引加载失败"
          message={readingErrorMessage(indexError, "报告索引加载失败，请稍后重试。")}
          onRetry={refetch}
        />
        <div className="text-[11.5px] text-[var(--ink-muted)]">{datesStatus}</div>
      </div>
    );
  }

  return (
    <ReportsCenterView
      allReports={allReports}
      archiveCount={archive.length}
      allEditions={allEditions}
      onEditionsChange={(all) => updateQuery({ editions: all ? "all" : null })}
      filteredReports={filteredReports}
      pagedReports={pagedReports}
      latestTradeDate={latestReportTradeDate}
      isRetainedIndex={indexHasLoaded && (indexLoading || Boolean(indexError))}
      asset={asset}
      searchQuery={searchQuery}
      onSearchChange={setSearchQuery}
      filters={filters}
      onFiltersChange={setFilters}
      onResetFilters={resetFilters}
      activeReportTab={activeReportTab}
      reportTabs={reportTabs}
      onReportTabChange={handleReportTabChange}
      currentPage={currentPage}
      totalPages={totalPages}
      pageSize={pageSize}
      onPageChange={setCurrentPage}
      isRefreshing={indexLoading}
      onRefresh={refetch}
      onSelectReport={handleCardSelect}
      statusFooter={
        <>
          {indexStatus}
          {datesStatus}
        </>
      }
    />
  );
}

export default ReportsPage;
