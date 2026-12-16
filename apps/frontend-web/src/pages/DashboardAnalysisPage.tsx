import { Link, useLocation, useNavigate } from "react-router-dom";
import type { DashboardDataResponse } from "@/types/dashboard";
import { ArrowLeft } from "lucide-react";
import { EmptyState as SharedEmptyState } from "@/components/shared/EmptyState";
import { FACard } from "@/components/shared/FACard";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { DashboardComposite } from "@/components/dashboard/DashboardComposite";
import { dashboardResearchDate } from "@/components/dashboard/DashboardIntegratedMacroModel";
import { GoldWorkspaceResearchPage } from "@/components/gold-workspace/GoldWorkspaceResearchPage";
import { MarketRiskLink, MarketRiskWeekly } from "@/components/gold-workspace/MarketRiskWeekly";
import { RegisteredResearch } from "@/components/gold-workspace/RegisteredResearch";
import { readGoldReadingContext } from "@/components/gold-workspace/goldReadingNavigation";

function LegacyDashboardAnalysisPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const frozen = location.state?.dashboardResult as DashboardDataResponse | undefined;

  if (!frozen?.has_data || frozen.summary === null || frozen.summary === undefined) {
    return (
      <div className="finance-page-shell">
        <SharedEmptyState title="暂无综合分析详情" description="当前交易日没有可展示的综合研究结果。" />
      </div>
    );
  }

  const { summary, view_model: viewModel } = frozen;
  const dataDate = dashboardResearchDate(summary, viewModel);

  return (
    <div className="finance-page-shell">
      <FACard
        title="综合分析详情"
        eyebrow="综合研究"
        accent="warn"
        action={
          <div className="flex items-center gap-2">
            <FAStatusPill tone="info">研究基线 {dataDate}</FAStatusPill>
            <MarketRiskLink />
            <FAStatusPill tone="dim">CME 公告 {summary.cme_options.trade_date || "未提供"}</FAStatusPill>
            <Link
              to="/dashboard"
              state={{ dashboardResult: frozen }}
              className="inline-flex h-8 items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-3 text-[11px] font-semibold text-[var(--fg-2)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
            >
              <ArrowLeft size={12} />
              返回总览
            </Link>
          </div>
        }
        bodyClassName="space-y-3"
      >
        <div className="text-[11px] leading-5 text-[var(--fg-4)]">
          本页展示已有综合分析及结构证据。研究基线与CME公告分别标时点；缺少情景或影响分析时不补造结论。
          {" 当前沿用首页进入时的同一结果。"}
          <button type="button" className="ml-2 fa-label text-[var(--brand)]" onClick={() => navigate("/dashboard/analysis", { replace: true, state: null })}>读取最新结果</button>
        </div>
      </FACard>

      <DashboardComposite summary={summary} viewModel={viewModel} dashboardResult={frozen} />
    </div>
  );
}

export function DashboardAnalysisPage() {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  if (params.get("view") === "market-risk-weekly") return <MarketRiskWeekly />;
  const reportId = params.get("report_id");
  if (reportId !== null) return <RegisteredResearch key={reportId} reportId={reportId} title="综合研究">
    {workspace => <GoldWorkspaceResearchPage frozenReading={null} reportWorkspace={workspace} />}
  </RegisteredResearch>;
  // Keep existing composite-result links bound to their original read model.
  return location.state?.dashboardResult
    ? <LegacyDashboardAnalysisPage />
    : <GoldWorkspaceResearchPage frozenReading={readGoldReadingContext(location.state?.goldWorkspaceResult)} />;
}

export default DashboardAnalysisPage;
