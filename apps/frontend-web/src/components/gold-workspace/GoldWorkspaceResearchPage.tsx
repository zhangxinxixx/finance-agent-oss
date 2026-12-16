import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { FAWarningBanner } from "@/components/shared/FAWarningBanner";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { useGoldWorkspace } from "@/hooks/useGoldWorkspace";
import { useResearchWorkbench } from "@/hooks/useResearchWorkbench";
import { homeWorkbenchSelection } from '@/adapters/researchWorkbench';
import { workspaceEditionBinding } from "@/adapters/editionEvidence";
import type { WorkbenchSelection } from "@/types/research-workbench";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { handleGoldAnchorClick } from "./GoldWorkspacePanel";
import { GoldSpotLevels, GoldCmeLevels, GoldEnvironmentWatch } from "./GoldKeyLevels";
import { GoldAnalysisHorizons } from "./GoldAnalysisHorizons";
import { restoreGoldDetails, restoreGoldReadingScroll, type GoldReadingContext } from "./goldReadingNavigation";
import { GoldReadingConditions, GoldReadingJudgment } from "./GoldResearchReadingPanels";
import { GoldReadingEvidence } from "./GoldReadingEvidence";
import { WorkbenchReadStatus } from "./ResearchWorkbenchPanels";
import { V322ResearchExplanation as WorkbenchExplanation, V322ResearchFactors as WorkbenchFactors, V322ResearchReassessment as WorkbenchReassessment } from '@/components/research-workbench/index';
import { ResearchOverview } from './ResearchOverview';
import { MarketRiskLink } from "./MarketRiskWeekly";
import { useResearchWorkbenchVersions } from '@/hooks/useResearchWorkbenchVersions';
import { ResearchVersions, ResearchViewGroup } from '@/components/research-workbench/ResearchDeliveryControls';
import { ResearchFulltext, fulltextSelection } from '@/components/research-workbench/ResearchFulltext';
import { LegacyResearchNarrative } from '@/components/research-workbench/LegacyResearchNarrative';
import { deliverySearch } from '@/components/research-workbench/deliveryNavigation';
import { reportsReturnTarget } from "@/components/reports/reportsNavigation";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { researchTime } from './goldPresentation';
import { ResearchReportFactors } from "./ResearchReportFactors";
import { GoldResearchNarrative } from "./GoldResearchNarrative";
import { ReportArchiveList, ResearchDrivers, ResearchReview, ResearchTopicEvidence } from "./ResearchEditionPanels";
import { reportTopic, ResearchTake } from "./ResearchReadingLayout";
import { ResearchObservationHistory } from "./ResearchObservationHistory";
import "@/styles/gold-research-reading.css";
import "@/styles/research-reference.css";

const tabs = [
  { key: "overview", label: "综合判断", anchor: "research-overview" },
  { key: "causal", label: "因果与驱动", anchor: "research-causal-chain" },
  { key: "factors", label: "因素证据", anchor: "research-factors" },
  { key: "residual", label: "黄金背离", anchor: "research-explanation" },
  { key: "levels", label: "关键位生命周期", anchor: "gold-levels" },
  { key: "scenarios", label: "情景与改判", anchor: "research-reassessment" },
  { key: "review", label: "预测复盘", anchor: "research-review" },
  { key: "history", label: "观点演进", anchor: "research-history" },
] as const;
type ResearchTab = typeof tabs[number]["key"] | "report";
const TAB_ROOT_ANCHORS = new Set<string>([...tabs.map(tab => tab.anchor), "research-fulltext"]);

function selectedTab(hash: string, factor: string | null): ResearchTab {
  const tab = tabs.find(item => hash === "#" + item.anchor);
  if (tab) return tab.key;
  if (hash === "#research-fulltext" || hash === "#gold-legacy-judgment") return "report";
  if (["#research-hypotheses", "#research-counterevidence"].includes(hash)) return "causal";
  if (["#gold-strategy", "#gold-environment", "#research-paths"].includes(hash)) return "scenarios";
  if (["#research-response", "#research-daily-comparison"].includes(hash)) return "residual";
  if (hash === "#research-changes") return "history";
  if (hash === "#report-topics" || hash.startsWith("#topic-") || hash.startsWith("#factor-") || hash.startsWith("#research-group-") || ["#gold-evidence", "#gold-topics-full", "#gold-original"].includes(hash) || (!hash && factor)) return "factors";
  return "overview";
}

/** Frozen research never mounts independent latest evidence hooks. */
export function GoldWorkspaceResearchPage({ frozenReading, reportWorkspace }: { frozenReading: GoldReadingContext | null; reportWorkspace?: GoldWorkspace }) {
  const location = useLocation();
  const navigate = useNavigate();
  const query = new URLSearchParams(location.search);
  const frozen = Boolean(reportWorkspace || frozenReading || ["result_id", "snapshot_id", "view_id", "run_id", "result_hash", "research_version", "version"].some(key => query.has(key)) || query.get("mode") === "frozen_research");
  const saved = reportWorkspace?.research ?? frozenReading?.workspace.research;
  const selectedFactor = location.hash.startsWith("#factor-") ? location.hash.slice(8) : query.get("factor");
  const legacyFunds = !location.hash && query.get("quant_focus") === "funds";
  const requestedTab = legacyFunds ? "factors" : selectedTab(location.hash || (query.get('fulltext') === '1' ? '#research-fulltext' : ''), selectedFactor);
  const explicitObservation = query.get('mode') === 'observation';
  const workspace = useGoldWorkspace(!frozen && !explicitObservation, { includeOptions: requestedTab === "levels", includeTopics: true, includeCommentary: requestedTab === "overview" });
  const selection: WorkbenchSelection = frozen ? {
    mode: "frozen_research", resultId: query.get("result_id"), viewId: query.get("view_id"), resultHash: query.get("result_hash"), snapshotId: query.get("snapshot_id") ?? saved?.snapshot_id,
    runId: query.get("run_id") ?? saved?.run_id,
    researchVersion: query.get("research_version") ?? query.get("version") ?? saved?.research_identity?.research_version,
  } : explicitObservation ? { mode: 'observation' } : homeWorkbenchSelection(workspace.data, null);
  const selectionConflict = Boolean(saved && ((query.has("snapshot_id") && query.get("snapshot_id") !== saved.snapshot_id)
    || (query.has("run_id") && query.get("run_id") !== saved.run_id)
    || (selection.researchVersion && selection.researchVersion !== saved.research_identity?.research_version)
    || query.get("mode") === "observation" || (reportWorkspace && (query.has("result_id") || query.has("view_id") || query.has("result_hash")))));
  // Registered daily research already carries its own bound report, topics and evidence.
  // Its report run is not a legacy workbench task.
  const latestEdition = workspace.data?.research;
  const readingRegisteredDaily = !frozen && !explicitObservation && latestEdition?.status !== "unavailable"
    && latestEdition?.report_id?.startsWith("gold_macro_daily:") && workspaceEditionBinding(latestEdition) === "matched";
  const workbench = useResearchWorkbench(selection, !reportWorkspace && !readingRegisteredDaily && !selectionConflict && (frozen || explicitObservation || !workspace.loading || Boolean(workspace.data)));
  const read = selectionConflict ? { ...workbench, data: null, closed: true, loading: false, error: new Error("入口研究身份与所选参数不同") } : workbench;
  const activeTab = explicitObservation && !location.hash && !selectedFactor && !query.has("fulltext") ? "factors" : requestedTab;
  const [versionsRequested, setVersionsRequested] = useState(false);
  const versions = useResearchWorkbenchVersions(undefined, !reportWorkspace && (versionsRequested || (activeTab === "history" && !read.closed)));
  const source = explicitObservation || read.closed || selection.resultId || selection.viewId ? null
    : reportWorkspace ?? frozenReading?.workspace ?? (!frozen ? workspace.data : null);
  // A historical report is independently readable through the workspace. Its identity
  // must still match before its topics can accompany a separate observation read.
  const edition = source?.research;
  const binding = edition && workspaceEditionBinding(edition);
  const data = edition && edition.status !== "unavailable" && binding !== "mismatched" &&
    (selection.mode !== "observation" || binding === "matched") ? source : null;
  const report = data?.research;
  const workbenchFactors = location.hash.startsWith("#factor-") || location.hash.startsWith("#research-group-")
    || location.hash === "#gold-evidence" || ((!location.hash || location.hash === "#research-factors") && Boolean(selectedFactor));
  const reviewOnly = Boolean(frozen || report?.status === "historical" || workspace.loading || workspace.error);
  const stale = read.loading || Boolean(read.error);
  const awaitingWorkspace = !frozen && !explicitObservation && workspace.loading && !workspace.data;
  const root = useRef<HTMLElement>(null);
  const restoredLocation = useRef<string | null>(null);
  function selectHash(anchor: string) {
    navigate({ pathname: location.pathname, search: location.search, hash: `#${anchor}` }, {
      state: { ...location.state, goldResearchReturn: false },
    });
  }
  function selectFilter(name: string, value: string) {
    const next = new URLSearchParams(location.search);
    if (value) next.set(name, value);
    else next.delete(name);
    navigate({ pathname: location.pathname, search: next.toString(), hash: location.hash }, { state: location.state });
  }
  function selectTab(index: number) {
    const tab = tabs[index];
    selectHash(tab.anchor);
    root.current?.querySelector<HTMLButtonElement>(`#gold-reading-tab-${tab.key}`)?.focus({ preventScroll: true });
  }

  useEffect(() => {
    if (!root.current || restoredLocation.current === location.key) return;
    const container = root.current;
    const frames: number[] = [];
    let cancelled = false;
    const restore = (pass: number) => {
      if (cancelled) return;
      if (frozenReading) restoreGoldDetails(container, frozenReading.expandedSections);
      const hashId = location.hash.slice(1) || (selectedFactor ? `factor-${selectedFactor}` : "");
      const target = document.getElementById(hashId);
      if (target && container.contains(target)) {
        const childDetails = hashId.startsWith('gold-') && !TAB_ROOT_ANCHORS.has(hashId) ? target.querySelector<HTMLDetailsElement>("details") : null;
        if (childDetails) childDetails.open = true;
        let details = target.closest("details");
        while (details && container.contains(details)) { details.open = true; details = details.parentElement?.closest("details") ?? null; }
      }
      if (pass < 5) { frames.push(window.requestAnimationFrame(() => restore(pass + 1))); return; }
      if (location.state?.goldResearchReturn && frozenReading) {
        restoreGoldReadingScroll(container, frozenReading.scrollTop);
        const label = frozenReading.focusLabel?.replace(/\s+/g, ' ').trim();
        if (label) Array.from(container.querySelectorAll<HTMLAnchorElement>('a')).find(link => link.textContent?.replace(/\s+/g, ' ').trim() === label)?.focus({ preventScroll: true });
      }
      else if (target && container.contains(target) && !hashId.startsWith('research-group-') && !TAB_ROOT_ANCHORS.has(hashId)) { target.scrollIntoView({ block: "start" }); if (target instanceof HTMLElement) target.focus({ preventScroll: true }); }
      restoredLocation.current = location.key;
    };
    const timer = window.setTimeout(() => frames.push(window.requestAnimationFrame(() => restore(0))), 220);
    return () => { cancelled = true; window.clearTimeout(timer); frames.forEach(frame => window.cancelAnimationFrame(frame)); };
  }, [data, frozenReading, location.hash, location.key, location.state, read.data, selectedFactor]);

  const returnContext = frozenReading ?? location.state?.workbenchReturn?.context ?? null;
  const observationReturn = location.state?.workbenchReturn?.observationContext ?? null;
  const returnSearch = location.state?.workbenchReturn?.search ?? frozenReading?.locationSearch ?? location.search;
  function selectDelivery(next: WorkbenchSelection) {
    // A newly selected immutable result must not inherit an older workspace in router state.
    navigate({ pathname: location.pathname, search: deliverySearch(location.search, next), hash: location.hash }, {
      state: { workbenchReturn: location.state?.workbenchReturn ?? { context: returnContext, observationContext: observationReturn, search: returnSearch } },
    });
  }
  const exactFulltext = fulltextSelection(read.data);
  const asOf = report?.as_of ?? read.data?.identity?.as_of;
  const editionLabel = report?.status === "historical" ? (report.output_mode === "candidate" ? "历史候选研究" : "历史研究") : read.data?.legacy_source ? "历史候选"
    : report?.output_mode === "candidate" ? "候选研究" : selection.mode === "frozen_research" ? "冻结研究" : "独立市场观测";
  const researchExport = read.closed ? null : read.data?.mode === "frozen_research" && read.data.identity && read.data.status !== "unavailable" ? read.data : report;
  // A separately loading observation workbench does not change the bound report being downloaded.
  const exportNeedsWorkbench = selection.mode !== "observation" || binding !== "matched" || researchExport !== report;
  function exportSnapshot() {
    if (!researchExport) return;
    const file = new Blob([JSON.stringify({ research: researchExport, execution_allowed: false }, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = `gold-research-${asOf?.slice(0, 10) ?? "snapshot"}.json`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section ref={root} className="finance-page-shell gold-workspace gold-research-page research-workbench" aria-label="完整研究与证据" onClick={event => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const anchor = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>("a[href^='#factor-']") : null;
    if (anchor) {
      event.preventDefault();
      const next = new URLSearchParams(location.search);
      next.set("factor", anchor.hash.slice(8));
      navigate({ pathname: location.pathname, search: `?${next}`, hash: anchor.hash }, { state: location.state });
    } else handleGoldAnchorClick(event);
  }}>
    <header className="gold-workspace-header">
      <div><div className="research-title-line"><h1 className="fa-page-title">综合研究</h1>
        <span className="research-title-meta">{asOf ? researchTime(asOf) + " · " : ""}{editionLabel}</span>
        {report && !frozen && report.latest_status === "unavailable" && <small className="reading-edition-status" role="status">最新完整研究尚未就绪</small>}
        <details className="research-reading-note" onToggle={event => { if (event.currentTarget.open) setVersionsRequested(true); }} onKeyDown={event => { if (event.key === "Escape") event.currentTarget.open = false; }}>
          <summary aria-label="综合分析说明与版本">版本与来源</summary>
          <div className="research-reading-popover"><strong>研究版本与来源</strong>
            {read.data?.legacy_source && <p>这是较早的候选材料，不能当作当前研究。</p>}
            {report && <p>报告交易日 {report.trade_date}</p>}
            {reportWorkspace ? <Link to="/reports">选择其他归档报告 →</Link> : <>
              <ResearchVersions read={versions} selected={selection.resultId ?? read.data?.delivery?.result_id} onSelect={selectDelivery} />
              <ResearchDetails label="研究来源、时点与读取状态"><WorkbenchReadStatus read={read} /></ResearchDetails>
            </>}
          </div>
        </details>
      </div></div>
      <div className="research-page-actions">
        <MarketRiskLink />
        {!read.closed && <><button type="button" className="gold-secondary-button" onClick={exportSnapshot}
          disabled={!researchExport || (exportNeedsWorkbench && stale) || Boolean(workspace.error)}>导出研究快照</button>
        {report?.report_id && !read.data?.delivery && !read.data?.legacy_source ?
          <Link className="gold-primary-button" state={{ reportsReturnTo: reportsReturnTarget(location.state) }} to={`/reports/${encodeURIComponent(report.report_id)}`}>同版研究报告 →</Link> :
          <button type="button" className="gold-primary-button" onClick={() => selectHash("research-fulltext")}>同版研究报告 →</button>}</>}
      </div>
    </header>
    {awaitingWorkspace && <p className="analysis-caption" role="status">正在读取研究与来源…</p>}
    {read.error || (read.loading && !report) ? <WorkbenchReadStatus read={read} /> : null}
    {read.loading && report && <span className="sr-only" role="status">正在读取独立工作台证据</span>}
    {workspace.error && !frozen && !explicitObservation && <p className="analysis-note" role="alert">研究工作台读取失败。{workspace.error.message} <button className="gold-text-button" onClick={() => void workspace.refetch()}>重新读取</button></p>}
    {read.closed ? <FAWarningBanner tone="down" title="所选研究对不上" description="已停止对照，请回到原来的研究重新打开。" /> : <>
      <div className="gold-reading-tabs" role="tablist" aria-label="研究阅读内容">
        {tabs.map((tab, index) => <button key={tab.key} id={`gold-reading-tab-${tab.key}`} type="button" role="tab"
          data-index={String(index + 1).padStart(2,"0")} aria-label={tab.label} aria-selected={activeTab === tab.key} aria-controls={`gold-reading-panel-${tab.key}`} tabIndex={activeTab === tab.key || (activeTab === "report" && index === 0) ? 0 : -1}
          onClick={() => selectTab(index)} onKeyDown={event => {
            const next = event.key === "ArrowRight" ? (index + 1) % tabs.length : event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length : event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : null;
            if (next !== null) { event.preventDefault(); selectTab(next); }
          }}>{tab.label}</button>)}
      </div>
      {!report && !frozen && !explicitObservation && workspace.data?.research.latest_status === "unavailable" && <p className="analysis-edition-notice" role="status">
        最新完整研究尚未就绪，可查阅独立市场观测。
      </p>}
      {read.data?.delivery && <div className="research-scenario-bar">
        <ResearchViewGroup data={read.data} dimension="horizon" disabled={stale} onSelect={selectDelivery} />
        <ResearchViewGroup data={read.data} dimension="scenario" disabled={stale} onSelect={selectDelivery} />
      </div>}
      <div id="gold-research-details">
        {tabs.map(tab => <div key={tab.key} role="tabpanel" id={`gold-reading-panel-${tab.key}`} aria-labelledby={`gold-reading-tab-${tab.key}`} hidden={activeTab !== tab.key}>
          {activeTab === tab.key && !awaitingWorkspace && renderPanel(tab.key)}
        </div>)}
        {activeTab === "report" && <div className="analysis-view" aria-label="同版研究报告">
          {read.data?.legacy_source ? <LegacyResearchNarrative key={JSON.stringify([read.data.identity, read.data.legacy_source.narrative?.content_hash])}
            data={read.data} disabled={stale} /> : !exactFulltext && report && !read.data?.delivery ?
            <div id="research-fulltext"><GoldResearchNarrative research={report} /></div> :
            <ResearchFulltext key={JSON.stringify([selection.resultId, selection.viewId, selection.resultHash, selection.snapshotId, selection.runId])}
              selection={exactFulltext} asOf={asOf ?? null} disabled={!exactFulltext} unverified={stale} />}
          {data && <div id="gold-legacy-judgment"><ResearchDetails label="报告判断与原条件"><GoldReadingJudgment data={data} reviewOnly={reviewOnly} /></ResearchDetails></div>}
          {read.data?.sections.summary && <ResearchDetails label="本版完整判断、数据限制与下一验证" className="research-summary-source">
            {Object.entries({ "已存判断": read.data.sections.summary.title, "传导机制": read.data.sections.summary.mechanism, "相对前版": read.data.sections.summary.change, "反证": read.data.sections.summary.counterevidence, "数据限制": read.data.sections.summary.gap, "下一验证": read.data.sections.summary.next_verification }).filter(([, value]) => value).map(([label, value]) => <section key={label}><h2>{label}</h2><p>{value}</p></section>)}
          </ResearchDetails>}
        </div>}
      </div>
    </>}
    {read.closed && !frozen && <Link className="gold-text-button" to="/dashboard/analysis?mode=observation">查看独立市场观测</Link>}
    <div className="research-return"><Link to={reportWorkspace ? "/dashboard" : `/dashboard${returnSearch}`} state={returnContext ? { goldWorkspaceResult: returnContext } : observationReturn ? { workbenchObservationReturn: observationReturn } : null} className="gold-text-button">返回首页</Link></div>
  </section>;

  function observationHistory(spotOnly = false) {
    const checks = ["levels", "observation"].map(key => reportTopic(report,key)).filter(t => t?.falsification);
    return <ResearchObservationHistory spotOnly={spotOnly} through={query.get("observation_end") ?? ""} report={report}
      review={spotOnly && <article className="analysis-panel"><h3>原预测关键位复核</h3>
        {checks.length ? <><small>报告原条件 · {researchTime(report?.as_of)}</small>
          <table className="analysis-table reading-window-table"><thead><tr><th>原始问题</th><th>验证条件</th><th>裁决</th></tr></thead>
            <tbody>{checks.map(t => t && <tr key={t.key}><th scope="row">{t.label}</th><td>{t.falsification}</td><td>{t.judgment || "待复核"}</td></tr>)}</tbody></table></> :
          <p>当前版本没有可核对的原条件。</p>}</article>}
      onChange={date => selectFilter("observation_end", date)} />;
  }

  function renderPanel(tab: typeof tabs[number]["key"]) {
    switch (tab) {
      case "overview": return <>
        <ResearchOverview workspace={data} read={read.data} navigateTo={anchor => {
          selectHash(anchor);
          root.current?.querySelector(".gold-reading-tabs")?.scrollIntoView({ block: "nearest" });
        }} longTerm={query.get("analysis_period") === "long"} onPeriodChange={long => selectFilter("analysis_period", long ? "long" : "")}
          observations={!frozen && !explicitObservation ? workspace.data : null} stale={(!report && stale) || Boolean(workspace.error)}>
          {!report && (!frozen && selection.mode === "observation" ? observationHistory() :
            read.data?.sections.cross_asset_response || read.data?.sections.daily_comparison ? <WorkbenchExplanation data={read.data} stale={stale} section="response" /> : null)}
        </ResearchOverview>
        {data && <div id="gold-horizons"><ResearchDetails label="分期限研判"><GoldAnalysisHorizons data={data} reviewOnly={reviewOnly} /></ResearchDetails></div>}
      </>;
      case "causal": return <div className="analysis-view">
        {report && <ResearchDrivers report={report} selectedKey={query.get("driver")} onSelect={key => selectFilter("driver", key)} onOpen={key => selectHash("topic-" + key)} />}
        {(!report || read.data?.sections.causal_chain.length || read.data?.sections.competing_explanations?.length) ?
          <WorkbenchExplanation data={read.data} stale={stale} section="mechanism" /> : null}
      </div>;
      case "factors": return <>
        {report?.topics.length && !workbenchFactors ? <ResearchReportFactors report={report} read={read.data}
          selectedKey={location.hash.startsWith("#topic-") ? location.hash.slice(7) : legacyFunds ? "flows" : undefined}
          allowObservations={!frozen && !explicitObservation} onSelect={key => selectHash("topic-" + key)}
          onWorkbench={id => selectHash(id ? "factor-" + id : "research-group-rates")} /> :
        <WorkbenchFactors data={read.data} selected={selectedFactor} group={location.hash.startsWith("#research-group-") ? location.hash.slice(16) : undefined}
          onGroupSelect={group => { const next = new URLSearchParams(location.search); next.delete("factor"); navigate({ pathname: location.pathname, search: next.toString(), hash: `#research-group-${group}` }, { state: location.state }); }} stale={stale} />}
        {data && workbenchFactors && <div id="gold-evidence"><ResearchDetails label="工作台读取时的独立指标与来源"><GoldReadingEvidence data={data} reviewOnly={reviewOnly} /></ResearchDetails></div>}
      </>;
      case "residual": return <div className="analysis-view" id="research-explanation">
        {selection.mode === "observation" && !frozen ? observationHistory() : <WorkbenchExplanation data={read.data} stale={stale} section="response" />}
        {report && <ResearchTopicEvidence report={report} topicKey="gold_response" compact />}
      </div>;
      case "levels": return <div className="analysis-view" id="gold-levels">
        <ResearchTake title="价位生命周期" text={reportTopic(report,"levels")?.judgment || "按原观察日期回看现货结构与 GC 期货价位。"} next={reportTopic(report,"levels")?.falsification} />
        {selection.mode === "observation" && !frozen && observationHistory(true)}
        {data ? <><div className="gold-key-level-grid"><GoldSpotLevels data={data} reviewOnly={reviewOnly} />
          {reportWorkspace ? <article className="analysis-panel"><h3>本版 GC 期货结构</h3>
            <p>{reportTopic(report, "options")?.judgment || "本版没有登记独立期权判断。"}</p>
            {report?.report_id?.startsWith("gold_macro_daily:") && <Link to={reportEditionLink("/cme-options", report.report_id)}>查看本版公告范围与估值 →</Link>}
          </article> : <GoldCmeLevels data={data} reviewOnly={reviewOnly} />}</div>
          <ResearchTopicEvidence report={data.research} topicKey="levels" /></> : <p className="analysis-panel">所选版本没有可核验的 XAUUSD 价位台账或 GC 期限结构。</p>}
      </div>;
      case "scenarios": return <div className="analysis-view">
        {data && <><div id="gold-strategy"><GoldReadingConditions data={data} reading /></div>
          <ResearchTopicEvidence report={data.research} topicKey="scenarios" />
          <div id="gold-environment"><p className="analysis-caption">{frozen ? "工作台读取时的环境观测" : "独立市场观测"} · 各自观察时点</p><GoldEnvironmentWatch data={data} reviewOnly={reviewOnly} /></div></>}
        {(!data || read.data?.sections.reassessment_paths.length) ? <WorkbenchReassessment data={read.data} /> : null}
      </div>;
      case "review": return <ResearchReview report={report} read={read.data} />;
      case "history": return <section className="analysis-view" id="research-history">
        <ResearchTake title="观点演进" text="按各期报告的原始时点核对主因、抵消因素、较前变化与当时的验证条件。" />
        {!frozen && !explicitObservation && <ReportArchiveList report={report} />}
        {report && <ResearchDetails label="当前版的变化与接续"><div className="analysis-grid"><ResearchTopicEvidence report={report} topicKey="market_evolution" /><ResearchTopicEvidence report={report} topicKey="continuity" /></div></ResearchDetails>}
        {read.data?.sections.summary?.change && <article id="research-changes" className="analysis-panel"><h3>本版变化</h3><p>{read.data.sections.summary.change}</p></article>}
        {reportWorkspace ? <Link to="/reports">前往报告中心选择其他版本 →</Link> : <section className="analysis-panel"><h3>工作台已存版本</h3><ResearchVersions read={versions} selected={selection.resultId ?? read.data?.delivery?.result_id} onSelect={selectDelivery} /></section>}
      </section>;
    }
  }
}
