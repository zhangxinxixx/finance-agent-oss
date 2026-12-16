import { RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";
import { FactorAnalysis } from "@/components/research/FactorAnalysis";
import { ReadingSurface } from "@/components/shared/ReadingSurface";
import { FAPageScaffold } from "@/components/shared/FAPageScaffold";
import { StateNotice } from "@/components/ui/primitives";
import { useWorkspaceEvidence } from "@/hooks/useWorkspaceEvidence";
import { useMarketMonitor } from "@/hooks/useMarketMonitor";
import { MarketSectionNav } from "./MarketSectionNav";

export function MarketFactorWorkspace() {
  const { workspaceQuery, summaryQuery, archive, report, editionId, researchReadFailed } = useWorkspaceEvidence();
  const monitor = useMarketMonitor("1D", false);
  const workspace = workspaceQuery.data;
  const refreshing = workspaceQuery.isFetching || monitor.isRefreshing || summaryQuery.isFetching || archive.isFetching;
  function refresh() {
    void workspaceQuery.refetch();
    void summaryQuery.refetch();
    archive.refetch();
    monitor.refetch();
  }
  return <FAPageScaffold className="market-monitor-page-shell market-factors" bodyClassName="fa-page-stack" toolbar={
    <header className="v338-page-head market-workspace-header">
      <div className="market-workspace-title-block">
        <h1 className="fa-page-title">因子分析</h1>
        <p className="v338-page-head-meta">黄金现货与跨资产观测 · 各指标按自身可比窗口展示</p>
      </div>
      <div className="v338-page-head-actions">
        <Link to="/dashboard" className="v338-text-link">返回首页</Link>
        <button type="button" className="v338-btn v338-btn-sm" disabled={refreshing} onClick={refresh}>
          <RefreshCw size={14} aria-hidden="true" />{refreshing ? "正在读取" : "刷新因子"}
        </button>
      </div>
    </header>}>
    <MarketSectionNav active="market-factors" />
    <section id="market-factors" aria-label="黄金因子分析">
      {workspaceQuery.isLoading && <StateNotice kind="loading" title="正在读取因子观测…" />}
      {workspaceQuery.isError && <StateNotice kind="error" title={workspace ? "因子刷新失败，以下保留上次观测" : "因子观测读取失败"} onRetry={refresh} />}
      {workspace && <ReadingSurface>
        {monitor.isError && <p role="alert">行情监控读取失败，周月数据可能不完整。</p>}
        {(archive.error || summaryQuery.isError || researchReadFailed) &&
          <p role="status">报告依据未能核实，仍可查看独立观测。</p>}
        <FactorAnalysis factors={workspace.factors} price={workspace.price} watch={workspace.environment_watch}
          metrics={monitor.isError ? [] : monitor.data?.metrics} report={researchReadFailed ? null : report} editionId={editionId} />
      </ReadingSurface>}
    </section>
  </FAPageScaffold>;
}
