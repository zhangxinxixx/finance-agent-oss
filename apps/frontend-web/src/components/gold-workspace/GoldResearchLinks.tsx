import { Link, useNavigate } from "react-router-dom";
import type { MouseEvent } from "react";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { captureGoldReadingContext, goldStrategyNavigation } from "./goldReadingNavigation";
import { workbenchReadingHref } from "./ResearchWorkbenchPanels";

export function GoldResearchLinks({ data, overview = false, only }: { data: GoldWorkspace; overview?: boolean; only?: "report" | "strategy" }) {
  const navigate = typeof useNavigate === "function" ? useNavigate() : () => undefined;
  const search = typeof window === 'undefined' ? '' : window.location?.search ?? '';
  const selection = { mode: 'frozen_research' as const, snapshotId: data.research.snapshot_id, runId: data.research.run_id, researchVersion: data.research.research_identity?.research_version };
  const analysisHref = (hash: string) => workbenchReadingHref(search, selection, undefined, hash);
  function open(event: MouseEvent<HTMLAnchorElement>, target: string, strategy = false) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const context = captureGoldReadingContext(data, event.currentTarget);
    // Preserve the source entry as well, so browser Back has the same frozen result.
    const fromDetail = Boolean(event.currentTarget.closest(".gold-research-page"));
    const sourceSearch = context.locationSearch ?? "";
    const boundHome = workbenchReadingHref(sourceSearch, selection).split('#')[0].replace('/dashboard/analysis', '/dashboard');
    if (!fromDetail) context.locationSearch = boundHome.slice('/dashboard'.length);
    navigate(fromDetail ? `/dashboard/analysis${sourceSearch}${window.location.hash}` : boundHome, {
      replace: true, state: { goldWorkspaceResult: context, goldResearchReturn: fromDetail },
    });
    const selected = data.research;
    const boundTarget = target.startsWith('/dashboard/analysis')
      ? workbenchReadingHref(search, { mode: 'frozen_research', snapshotId: selected.snapshot_id, runId: selected.run_id, researchVersion: selected.research_identity?.research_version }, undefined, target.split('#')[1] ?? 'research-overview')
      : target;
    navigate(boundTarget, { state: strategy ? goldStrategyNavigation(context) : { goldWorkspaceResult: context } });
  }
  const report = data.research.report_id ? `/reports/${encodeURIComponent(data.research.report_id)}` : null;
  return <div className="gold-decision-links">
    {overview ? <>
      <Link to={analysisHref('research-overview')} onClick={event => open(event, analysisHref('research-overview'))}>完整研判 →</Link>
      <Link to={analysisHref('gold-levels')} onClick={event => open(event, analysisHref('gold-levels'))}>关键价位 →</Link>
      <Link to={analysisHref('gold-strategy')} onClick={event => open(event, analysisHref('gold-strategy'))}>风险条件 →</Link>
    </> : null}
    {!overview && only !== "strategy" && report && data.research.status !== "unavailable" ? <Link to={report} onClick={event => open(event, report)}>{only === "report" ? "查看报告 →" : "查看同一研究报告 →"}</Link> : null}
    {!overview && only !== "report" ? <Link to="/strategy" onClick={event => open(event, "/strategy", true)}>查看策略条件与执行核验 →</Link> : null}
  </div>;
}
