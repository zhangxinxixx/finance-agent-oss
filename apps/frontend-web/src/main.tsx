import { marketDestination, mergedWorkspaceDestination, savedSystemDestination } from "./components/workbenchNavigation";
import React, { Suspense, lazy } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, useLocation, useParams, Routes, Route, Navigate } from "react-router-dom";
import { AppProviders } from "./app/queryClient";
import { AppShell } from "./app/AppShell";
import { PlaceholderWorkspacePage } from "./app/PlaceholderWorkspacePage";
import "./styles/fonts.css";
import "./index.css";
import "./styles/v338-tokens.css";
import "./styles/v338-shell.css";
import "./styles/v338-components.css";

const DashboardPage = lazy(() => import("./pages/DashboardPage").then((module) => ({ default: module.DashboardPage })));
const DashboardAnalysisPage = lazy(() => import("./pages/DashboardAnalysisPage").then((module) => ({ default: module.DashboardAnalysisPage })));
const RatesDollarPage = lazy(() => import("./pages/RatesDollarPage").then((module) => ({ default: module.RatesDollarPage })));
const DataIngestionPage = lazy(() => import("./pages/DataIngestionPage").then((module) => ({ default: module.DataIngestionPage })));
const MarketMonitorPage = lazy(() => import("./pages/MarketMonitorPage").then((module) => ({ default: module.MarketMonitorPage })));
const CMEOptionsPage = lazy(() => import("./pages/CMEOptionsPage").then((module) => ({ default: module.CMEOptionsPage })));
const ReportsPage = lazy(() => import("./pages/ReportsPage").then((module) => ({ default: module.ReportsPage })));
const ReportDetailPage = lazy(() => import("./pages/ReportDetailPage").then((module) => ({ default: module.ReportDetailPage })));
const GoldMacroDraftPage = lazy(() => import("./pages/GoldMacroDraftPage"));
const EventFlowPage = lazy(() => import("./pages/EventFlowPage").then((module) => ({ default: module.EventFlowPage })));
const EventFlowDetailPage = lazy(() => import("./pages/EventFlowDetailPage").then((module) => ({ default: module.EventFlowDetailPage })));
const KnowledgeBasePage = lazy(() => import("./pages/KnowledgeBasePage").then((module) => ({ default: module.KnowledgeBasePage })));
const SchedulerCenterPage = lazy(() => import("./pages/SchedulerCenterPage").then((module) => ({ default: module.SchedulerCenterPage })));
const TaskScheduleListPage = lazy(() => import("./pages/TaskScheduleListPage").then((module) => ({ default: module.TaskScheduleListPage })));
const DailyPipelineMap = lazy(() => import("./features/pipeline-map/DailyPipelineMap"));
const PipelineDagPage = lazy(() => import("./pages/PipelineDagPage").then((module) => ({ default: module.PipelineDagPage })));
const ProcessingMonitorPage = lazy(() => import("./pages/ProcessingMonitorPage").then((module) => ({ default: module.ProcessingMonitorPage })));
const AgentTaskDetailPage = lazy(() => import("./pages/AgentTaskDetailPage").then((module) => ({ default: module.AgentTaskDetailPage })));
const ReviewCenterPage = lazy(() => import("./pages/ReviewCenterPage").then((module) => ({ default: module.ReviewCenterPage })));
const StrategyPage = lazy(() => import("./pages/StrategyPage").then((module) => ({ default: module.StrategyPage })));
const SystemHealthPage = lazy(() => import("./pages/SystemHealthPage"));
const LlmAuditPage = lazy(() => import("./pages/LlmAuditPage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage").then((module) => ({ default: module.SettingsPage })));
const SettingsAuditPage = lazy(() => import("./pages/SettingsAuditPage").then((module) => ({ default: module.SettingsAuditPage })));

function SchedulerEntry() {
  const query = new URLSearchParams(useLocation().search);
  return query.get("view") === "dag" || query.has("job") || query.has("focus")
    ? <PipelineDagPage /> : <DailyPipelineMap />;
}

function MarketOddsRedirect() {
  const location = useLocation();
  const target = marketDestination(location, "odds");
  return <Navigate to={target.to} state={target.state} replace />;
}

function MergedWorkspaceRedirect() {
  const location = useLocation();
  return <Navigate to={mergedWorkspaceDestination(location)} state={location.state} replace />;
}

function SavedSystemRedirect({ to }: { to: string }) {
  const location = useLocation();
  const { sourceId } = useParams();
  return <Navigate to={savedSystemDestination(location, to, sourceId)} state={location.state} replace />;
}

function RouteFallback() {
  return (
    <div className="finance-page-shell">
      <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg-surface)] p-4">
        <div className="h-3 w-36 animate-pulse rounded bg-[var(--bg-hover)]" />
        <div className="mt-3 grid gap-2">
          <div className="h-20 animate-pulse rounded-[var(--radius-md)] bg-[var(--bg-subtle)]" />
          <div className="h-20 animate-pulse rounded-[var(--radius-md)] bg-[var(--bg-subtle)]" />
        </div>
      </div>
    </div>
  );
}

function lazyPage(page: React.ReactNode) {
  return <Suspense fallback={<RouteFallback />}>{page}</Suspense>;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <AppProviders>
      <BrowserRouter>
        <Routes>
          <Route element={<AppShell />}>
            <Route index element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={lazyPage(<DashboardPage />)} />
            <Route path="/dashboard/analysis" element={lazyPage(<DashboardAnalysisPage />)} />
            <Route path="/gold-mainlines" element={<MergedWorkspaceRedirect />} />
            <Route path="/rates-dollar" element={lazyPage(<RatesDollarPage />)} />
            <Route path="/oil-geopolitics" element={<MergedWorkspaceRedirect />} />
            <Route path="/data-ingestion" element={lazyPage(<DataIngestionPage />)} />
            <Route path="/data-sources/:sourceId" element={<SavedSystemRedirect to="/data-ingestion" />} />
            <Route path="/market-monitor" element={lazyPage(<MarketMonitorPage />)} />
            <Route path="/market-monitor/odds" element={<MarketOddsRedirect />} />
            <Route path="/cme-options" element={lazyPage(<CMEOptionsPage />)} />
            <Route path="/reports" element={lazyPage(<ReportsPage />)} />
            <Route path="/reports/drafts/:taskId" element={lazyPage(<GoldMacroDraftPage />)} />
            <Route path="/reports/:reportId" element={lazyPage(<ReportDetailPage />)} />
            <Route path="/event-flow" element={lazyPage(<EventFlowPage />)} />
            <Route path="/event-flow/:eventId" element={lazyPage(<EventFlowDetailPage />)} />
            <Route path="/feishu-monitor" element={<MergedWorkspaceRedirect />} />
            <Route path="/knowledge" element={lazyPage(<KnowledgeBasePage />)} />
            <Route path="/knowledge-base" element={lazyPage(<KnowledgeBasePage />)} />
            <Route path="/knowledge/:knowledgeId" element={lazyPage(<KnowledgeBasePage />)} />
            <Route path="/agent-tasks" element={<SavedSystemRedirect to="/scheduler" />} />
            <Route path="/agent-tasks/:runId" element={lazyPage(<AgentTaskDetailPage />)} />
            <Route path="/scheduler" element={lazyPage(<SchedulerEntry />)} />
            <Route path="/scheduler/grid" element={lazyPage(<SchedulerCenterPage />)} />
            <Route path="/scheduler/tasks" element={lazyPage(<TaskScheduleListPage />)} />
            <Route path="/processing-monitor" element={lazyPage(<ProcessingMonitorPage />)} />
            <Route path="/scheduler/processing-monitor" element={<SavedSystemRedirect to="/processing-monitor" />} />
            <Route path="/review-center" element={lazyPage(<ReviewCenterPage />)} />
            <Route path="/strategy" element={lazyPage(<StrategyPage />)} />
            <Route path="/settings" element={lazyPage(<SettingsPage />)} />
            <Route path="/settings/audit" element={lazyPage(<SettingsAuditPage />)} />
            <Route path="/settings/llm-audit" element={lazyPage(<LlmAuditPage />)} />
            <Route path="/system-health" element={lazyPage(<SystemHealthPage />)} />

            {/* Saved workspace links and direct-access lab previews. */}
            <Route path="/intel" element={<MergedWorkspaceRedirect />} />
            <Route path="/global-risk" element={<MergedWorkspaceRedirect />} />
            <Route
              path="/quant/regime-bus"
              element={
                <PlaceholderWorkspacePage
                  title="市场状态与策略路由"
                  subtitle="市场状态、规则触发和信号资格尚未接入"
                  stageLabel="尚未接入"
                  description="交易资格仍以策略页已经保存的条件为准。这里还不能下结论。"
                  relatedLinks={[
                    { to: "/strategy", label: "前往计划与条件" },
                    { to: "/cme-options", label: "前往 CME 期权" },
                  ]}
                />
              }
            />
            <Route
              path="/quant/strategy-library"
              element={
                <PlaceholderWorkspacePage
                  title="量化策略库"
                  subtitle="多策略适用状态和规则说明尚未接入"
                  stageLabel="尚未接入"
                  description="策略条件仍以策略页已经保存的结果为准。"
                  relatedLinks={[
                    { to: "/strategy", label: "前往计划与条件" },
                    { to: "/knowledge", label: "前往研究方法" },
                  ]}
                />
              }
            />
            <Route
              path="/quant/lab"
              element={
                <PlaceholderWorkspacePage
                  title="回测与风控实验室"
                  subtitle="净值、回撤和组合风险试算尚未接入"
                  stageLabel="尚未接入"
                  description="历史和模拟结果不会变成下单。策略条件仍以策略页为准。"
                  relatedLinks={[
                    { to: "/strategy", label: "前往计划与条件" },
                    { to: "/dashboard", label: "返回研究首页" },
                  ]}
                />
              }
            />
          </Route>
        </Routes>
      </BrowserRouter>
    </AppProviders>
  </React.StrictMode>,
);
