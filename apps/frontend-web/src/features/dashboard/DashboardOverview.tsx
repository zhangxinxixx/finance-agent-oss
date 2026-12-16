import { useMemo } from "react";
import { Link } from "react-router-dom";
import { useIsFetching, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ArrowUp, RefreshCw } from "lucide-react";
import { factorFreshnessCensus } from "@/features/dashboard/factorFreshness";
import { DashboardEvents, flashKey, overviewKey } from "./DashboardEvents";
import { fetchGoldWorkspaceOptions } from "@/adapters/goldWorkspace";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { useLiveStrategy } from "@/hooks/useLiveStrategy";
import { fetchDataStatusSummary } from "@/hooks/useDataStatus";
import { reportTypeLabel } from "@/components/reports/reportListMeta";
import { Button, StateNotice } from "@/components/ui/primitives";
import { getStatusLabel } from "@/components/shared/statusMeta";
import type { ReportItem } from "@/types/dashboard";
import { DashboardOptionsRates } from "./DashboardOptionsRates";
import { useDashboardOptionReports } from "./useDashboardOptionReports";
import { DashboardConclusion, DashboardConditions, driverTopics, DriverReadings, ResearchOutlook } from "./DashboardResearch";
import { ReadingSurface } from "@/components/shared/ReadingSurface";
import { DashboardMarket, DashboardStrategyStatus } from "./DashboardMarket";
import { useWorkspaceEvidence } from "@/hooks/useWorkspaceEvidence";
import "./dashboard.css";

const connectionStates: Record<string, string> = {
  not_connected: "未连接",
  degraded: "部分可用",
  stale: "更新滞后",
  unavailable: "暂不可用",
  failed: "采集失败",
  error: "采集异常",
};

function reportItemStatus(item: ReportItem) {
  const labels = [];
  if (item.output_mode === "historical_replay") labels.push("历史回放");
  if (item.data_status === "stale" || item.data_status === "partial") labels.push(getStatusLabel(item.data_status));
  else if (item.data_status === "unavailable") labels.push("数据不可用");
  if (item.status === "pending") labels.push("处理中");
  else if (item.status === "missing" || item.available === false) labels.push("暂缺");
  else if (item.status === "degraded") labels.push("降级");
  return labels.length ? labels.join(" · ") : item.status === "ready" ? "可读" : "待核验";
}

function SectionJump({ target, label }: { target: string; label: string }) {
  return <button type="button" aria-controls={target} onClick={() => {
    const section = document.getElementById(target);
    section?.focus({ preventScroll: true });
    section?.scrollIntoView();
  }}>{label}</button>;
}

export function DashboardOverview() {
  const client = useQueryClient();
  const { workspaceQuery, summaryQuery, reports, archive, report, draftUrl, editionId, researchReadFailed } = useWorkspaceEvidence();
  const cmeWorkspaceQuery = useQuery({
    queryKey: ["gold-workspace-options"],
    queryFn: ({ signal }) => fetchGoldWorkspaceOptions({ signal }),
    enabled: Boolean(workspaceQuery.data),
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
    retry: false,
  });
  const optionReports = useDashboardOptionReports(true);
  const sourceCatalog = useQuery({
    queryKey: ["data-status-summary"],
    queryFn: ({ signal }) => fetchDataStatusSummary({ signal }),
    staleTime: 30_000,
  });
  const strategy = useLiveStrategy("XAUUSD");
  const readingFlash = useIsFetching({ queryKey: flashKey });
  const readingEvents = useIsFetching({ queryKey: overviewKey });
  const isRefreshing =
    archive.isFetching ||
    workspaceQuery.isFetching ||
    cmeWorkspaceQuery.isFetching ||
    optionReports.isFetching ||
    summaryQuery.isFetching ||
    sourceCatalog.isFetching ||
    strategy.isLoading ||
    readingFlash > 0 || readingEvents > 0;

  function handleRefreshAll() {
    archive.refetch();
    optionReports.refetch();
    void Promise.all([
      workspaceQuery.refetch(),
      cmeWorkspaceQuery.refetch(),
      summaryQuery.refetch(),
      sourceCatalog.refetch(),
      strategy.refetch(),
      client.refetchQueries({ queryKey: flashKey, type: "active" }),
      client.refetchQueries({ queryKey: overviewKey, type: "active" }),
    ]);
  }

  const workspace = useMemo(() => {
    const base = workspaceQuery.data;
    if (!base) return undefined;
    const options = cmeWorkspaceQuery.data;
    return options
      ? {
          ...base,
          cme_structure: options.cme_structure,
          read_status: base.read_status && { ...base.read_status, options: options.read_status.options },
        }
      : base;
  }, [workspaceQuery.data, cmeWorkspaceQuery.data]);
  const summary = summaryQuery.data;

  if (workspaceQuery.isLoading && !workspace) {
    return (
      <StateNotice
        kind="loading"
        title="正在加载市场总览…"
        message="正在读取研究结论和市场观测。"
      />
    );
  }

  if (workspaceQuery.isError && !workspace) {
    return (
      <StateNotice
        kind="error"
        title="市场总览数据加载失败"
        message={workspaceQuery.error instanceof Error ? workspaceQuery.error.message : "请确认后端服务可用后重试"}
        onRetry={() => {
          void workspaceQuery.refetch();
        }}
      />
    );
  }

  if (!workspace) {
    return <StateNotice kind="empty" title="暂无可用工作台观测数据" onRetry={handleRefreshAll} />;
  }

  const freshness = factorFreshnessCensus(workspace.factors);
  const current = workspace.research;
  const registered = reports.find(item => item.report_id === report?.report_id && item.trade_date === report?.trade_date);
  const otherReports = reports.filter(item => item !== registered && item !== archive.archive &&
    (!item.report_id || item.report_id !== optionReports.research.item?.report_id)).slice(0, 3);

  const sourceAlerts: { key: string; state: string }[] = [];
  const marketAlerts: string[] = [];
  for (const alert of new Set(summary?.risk_alerts ?? [])) {
    const match = /^Data source ([\w.-]+): ([\w.-]+)$/i.exec(alert);
    if (match) sourceAlerts.push({ key: match[1], state: match[2].toLowerCase() });
    else marketAlerts.push(alert);
  }
  const allDisconnected = sourceAlerts.every((item) => item.state === "not_connected");

  return (
    <ReadingSurface className="v338-home-root">
      <header className="v338-page-head v338-home-masthead">
        <div className="v338-page-head-title">
          <h1>黄金市场总览</h1>
          <Link to="/market-monitor#market-factors" className="v338-text-link home-factor-link">因子分析 <ArrowRight size={14} aria-hidden="true" /></Link>
        </div>
        <nav className="home-jumps" aria-label="总览内跳转">
          <SectionJump target="home-options-rates" label="期权与利率" />
          {report && driverTopics(report).length > 0 && <SectionJump target="home-drivers" label="驱动分析" />}
          {report?.horizons.short_term.summary && <SectionJump target="home-report-scenarios" label="短线情景" />}
          <SectionJump target="home-events" label="事件与报告" />
        </nav>
        <div className="v338-page-head-actions">
          <span className="home-census">因子（不含现货）{freshness.valued}/{freshness.total} 有值 · 新鲜或近期 {freshness.fresh} · 陈旧 {freshness.stale}</span>
          <Button size="sm" onClick={handleRefreshAll} disabled={isRefreshing}>
            <RefreshCw size={13} className={isRefreshing ? "animate-spin" : ""} aria-hidden="true" />刷新数据
          </Button>
          {archive.archivedResearch && <span className="home-footnote">本期研究暂缺</span>}
          <Link to={reportEditionLink("/dashboard/analysis", editionId)} className="v338-btn v338-btn-sm v338-btn-primary">
            {editionId && report?.status === "historical" ? "查看历史研究" : editionId ? "本版综合研究" : "综合研究"}
            <ArrowRight size={13} aria-hidden="true" />
          </Link>
        </div>
      </header>

      {workspaceQuery.isError && <p className="home-warning" role="alert">工作台刷新失败，以下保留上次观测。可重新刷新数据。</p>}
      <section className="home-split home-opening" aria-label="研究结论与独立行情"
        aria-busy={!report && !draftUrl && !researchReadFailed && (summaryQuery.isLoading || archive.isFetching)}>
        <DashboardConclusion key={draftUrl || report?.report_id} current={current} report={report}
          draftUrl={draftUrl} registered={registered} editionId={editionId} failed={researchReadFailed} archive={archive}
          warnings={workspace.warnings} catalogLoading={summaryQuery.isLoading} />
        <section className="v338-panel home-evidence" aria-label="独立行情与本版改判条件">
          <DashboardMarket workspace={workspace} reportId={report?.report_id ?? null} />
          <DashboardStrategyStatus strategy={strategy} marketOpen={workspaceQuery.isError ? null : workspace.price.market_open} />
          <DashboardConditions report={report} />
        </section>
      </section>
      <DashboardOptionsRates workspace={workspace} reports={optionReports}
        optionsPending={cmeWorkspaceQuery.isPending} optionsError={cmeWorkspaceQuery.error?.message} />
      {report && <DriverReadings key={report.report_id} report={report} editionId={editionId} />}

      {report && <ResearchOutlook report={report} editionId={editionId} />}

      <section className="home-split" aria-label="事件与其他报告" id="home-events" tabIndex={-1}>
        <DashboardEvents editionId={editionId}>
          {marketAlerts.length > 0 && <div className="home-warning">
            <strong>{summaryQuery.isError ? "上次市场提醒" : "市场提醒"}</strong>
            {marketAlerts.map(alert => <p key={alert}>{alert}</p>)}
          </div>}
        </DashboardEvents>
        <aside className="v338-panel home-context">
          <div className="home-section-head">
            <h2>其他报告</h2>
            <Link className="v338-text-link" to="/reports">报告档案 <ArrowRight size={13} /></Link>
          </div>
          {summaryQuery.isError ? <p role="alert">报告目录和接入提醒读取失败。<button className="v338-text-link" onClick={() => void summaryQuery.refetch()}>重读目录</button></p>
            : summaryQuery.isLoading ? <p>正在读取目录…</p> : otherReports.length ? (
              <ul className="home-reports">{otherReports.map(item => {
                const target = item.available !== false && (item.status === "ready" || item.status === "degraded") ? item.report_id : null;
                return <li key={item.report_id || item.title}>
                  {target ? <Link to={`/reports/${encodeURIComponent(target)}`}>{item.title}</Link> : <span>{item.title}</span>}
                  <small>{item.trade_date || "日期待核"} · {reportTypeLabel(item.type)} · {reportItemStatus(item)}</small>
                </li>;
              })}</ul>
            ) : <p>暂无其他报告。</p>}
          <div className="home-links">
            {!summaryQuery.isError && sourceAlerts.length > 0 && <details>
              <summary>{allDisconnected ? `${sourceAlerts.length} 个来源标记为未连接` : `${sourceAlerts.length} 条接入提醒`}</summary>
              <ul>{sourceAlerts.map(({ key, state }) => <li key={key}>
                {sourceCatalog.data?.sources.find(source => source.name === key)?.label || key}
                {!allDisconnected && ` · ${connectionStates[state] ?? "状态待核对"}`}
              </li>)}</ul>
            </details>}
            <Link to="/data-ingestion">查看接入记录 <ArrowRight size={13} /></Link>
          </div>
        </aside>
      </section>
      <button type="button" className="v338-text-link justify-self-end" aria-label="返回顶部" onClick={() => {
        document.getElementById("workbench-main")?.focus({ preventScroll: true });
        window.scrollTo({ top: 0 });
      }}>
        <ArrowUp size={13} aria-hidden="true" />返回顶部
      </button>
    </ReadingSurface>
  );
}
