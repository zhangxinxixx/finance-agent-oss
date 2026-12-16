import { RESEARCH_READ_TIMEOUT_MESSAGE } from "./WorkspaceReadNotice";
import { ResearchIdentity } from "@/components/shared/ResearchIdentity";
import { useEffect, useRef } from "react";
import type { MouseEvent as ReactMouseEvent } from "react";
import { Link, useLocation } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { FAWarningBanner } from "@/components/shared/FAWarningBanner";
import { useGoldWorkspace } from "@/hooks/useGoldWorkspace";
import { useGoldAnalysisRefresh } from "@/hooks/useGoldAnalysisRefresh";
import { readableWarning } from "@/lib/researchReading";
import type { GoldWorkspace } from "@/types/gold-workspace";
import type { ResearchPlanConditions } from "@/types/research-trade-plan";
import { biasPresentation, scenarioTone } from "./goldPresentation";
import "@/styles/gold-workspace.css";
import { researchTime as beijingTime, researchDate } from "./goldPresentation";
import { GoldResearchLinks } from "./GoldResearchLinks";
import { restoreGoldDetails, type GoldReadingContext } from "./goldReadingNavigation";
import { WorkbenchIntegratedJudgment } from "./WorkbenchIntegratedJudgment";
import { WorkbenchMarketTicker } from "./WorkbenchMarketTicker";
import { WorkbenchStrategySummary } from "./WorkbenchStrategySummary";
import { WorkbenchTopicGrid } from "./WorkbenchTopicGrid";
import { activeCommentary, HomeDailyBrief } from "@/components/home-workbench/HomeDailyBrief";
import { useWorkbenchEvidence, useWorkbenchLiquidity } from "@/hooks/useWorkbenchEvidence";
import { useLiveStrategy } from "@/hooks/useLiveStrategy";
import "@/styles/workbench-home.css";
import { useResearchWorkbench } from "@/hooks/useResearchWorkbench";
import { WorkbenchFocus, workbenchReadingHref } from "./ResearchWorkbenchPanels";
import { homeWorkbenchSelection } from "@/adapters/researchWorkbench";
import "@/styles/v322-home.css";

const conditions = (value: ResearchPlanConditions) => (Array.isArray(value) ? value : [value]).join("；");
const stepLabel = (value: string) => {
  if (/macro|fred|treasury|fedwatch/i.test(value)) return "宏观与利率";
  if (/cme|option/i.test(value)) return "CME 期权结构";
  if (/news|jin10|event/i.test(value)) return "新闻与事件";
  if (/collect|fetch|market/i.test(value)) return "行情与数据采集";
  if (/snapshot|feature|parse/i.test(value)) return "数据校验与特征";
  if (/review|audit/i.test(value)) return "研究复核";
  if (/render|report|output/i.test(value)) return "报告输出";
  if (/strateg|synth|agent|research|analysis/i.test(value)) return "综合分析与策略";
  return "分析步骤";
};
const stepStatus = (value: string) => ({ success: "完成", running: "进行中", pending: "等待", failed: "失败", blocked: "受阻", skipped: "跳过", unknown: "执行状态未知" }[value] ?? "状态待核验");

function anchorTargetId(href: string | null): string | null {
  if (!href?.startsWith("#") || href === "#") return null;
  try {
    return decodeURIComponent(href.slice(1));
  } catch {
    return href.slice(1);
  }
}

/** Open hidden research containers before the browser performs fragment scrolling. */
export function handleGoldAnchorClick(event: ReactMouseEvent<HTMLElement>): void {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const anchor = event.target instanceof Element
    ? event.target.closest<HTMLAnchorElement>("a[href^='#']")
    : null;
  const id = anchorTargetId(anchor?.getAttribute("href") ?? null);
  if (!anchor || !id) return;
  const root = event.currentTarget;
  const target = document.getElementById(id);
  if (!(target instanceof HTMLElement) || !root.contains(target)) return;

  const childDetails = target.querySelector<HTMLDetailsElement>("details");
  if (childDetails) childDetails.open = true;

  let details: HTMLDetailsElement | null = target instanceof HTMLDetailsElement ? target : target.closest("details");
  while (details && root.contains(details)) {
    details.open = true;
    details = details.parentElement?.closest("details") ?? null;
  }

  // Fragment navigation runs before React's lazy disclosure content has
  // settled. Reapply the scroll after two frames so nested ResearchDetails
  // cannot move the selected section away from the viewport.
  window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
    if (root.contains(target)) target.scrollIntoView({ block: "start", inline: "nearest" });
  }));
}

function restoreFrozenReading(root: HTMLElement, reading: GoldReadingContext, cancelled: () => boolean, frameIds: number[]): void {
  let pass = 0;
  const restore = () => {
    if (cancelled()) return;
    restoreGoldDetails(root, reading.expandedSections);
    pass += 1;
    if (pass < 5) {
      frameIds.push(window.requestAnimationFrame(restore));
      return;
    }
    frameIds.push(window.requestAnimationFrame(() => {
      if (cancelled()) return;
      frameIds.push(window.requestAnimationFrame(() => {
        if (cancelled()) return;
        document.querySelector<HTMLElement>(".app-content")?.scrollTo({ top: reading.scrollTop, left: 0 });
        const focusLabel = reading.focusLabel?.replace(/\s+/g, " ").trim();
        if (!focusLabel) return;
        const link = Array.from(root.querySelectorAll<HTMLAnchorElement>("a"))
          .find(candidate => candidate.textContent?.replace(/\s+/g, " ").trim() === focusLabel);
        link?.focus({ preventScroll: true });
      }));
    }));
  };
  frameIds.push(window.requestAnimationFrame(restore));
}

export function GoldResearchDecision({ data, reviewOnly }: { data: GoldWorkspace; reviewOnly: boolean }) {
  if (data.read_status?.research === "timeout") return <section className="fa-card gold-research-decision" aria-label="黄金方向与条件策略">
    <h2 className="fa-section-title">研究读取超时</h2><p className="fa-body-text">{RESEARCH_READ_TIMEOUT_MESSAGE}</p>
  </section>;
  const r = data.research;
  const current = r.status === "current" && !reviewOnly;
  const bias = biasPresentation(r.bias);
  const change = r.topics.find(topic => topic.group === "changes" && topic.status !== "unavailable"
    && topic.judgment.trim() && topic.judgment.trim() !== r.summary.trim());
  return <section className="fa-card gold-research-decision" aria-label="黄金方向与条件策略">
    <header className="gold-section-header"><div><h2 className="fa-section-title">{current ? "当前研究判断" : r.status === "unavailable" ? "研究判断待生成" : "最近研究判断"}</h2>
      <p className="fa-muted-text">研究交易日 {researchDate(r.trade_date) ?? "未提供或待核验"} · 数据时点 {beijingTime(r.research_identity?.data_as_of)}</p></div>
      <FAStatusPill tone={current ? "info" : "warn"}>{current ? "本次研究" : r.status === "unavailable" ? "待生成" : "历史研究 · 需更新"}</FAStatusPill></header>
    {r.status === "unavailable" ? <p className="fa-body-text">完整研究尚未可用。先更新数据并生成分析，当前不补造涨跌方向或入场价位。</p> : <>
      <div className="gold-research-summary"><div className="gold-direction-line"><span className="fa-label">{current ? "综合方向" : "报告当时方向"}</span>
        <FAStatusPill tone={reviewOnly ? "warn" : bias.tone}>{reviewOnly ? "等待本次核验" : bias.label}</FAStatusPill></div>
        {r.summary ? <><MarkdownViewer content={r.summary.split(/\n\s*\n/)[0]} readingMode="full" />
          {r.summary.split(/\n\s*\n/).length > 1 ? <ResearchDetails label="展开研究摘要全文"><MarkdownViewer content={r.summary} readingMode="full" /></ResearchDetails> : null}</>
          : <p className="fa-muted-text">一句话结论尚未提供，可查看同一报告正文。</p>}</div>
    </>}
    <div className="gold-reading-risk" role="note" aria-label="优先阅读的风险与限制">
      <strong className="fa-card-title">{r.latest_status === "unavailable" ? "本次研究未完成" : reviewOnly ? "上次结果 · 等待本次核验" : r.status === "historical" ? "历史研究 · 原条件需重验" : "研究观察 · 条件未确认触发"}</strong>
      <p className="fa-body-text">{reviewOnly || r.status !== "current" ? "原判断需用最新行情重验；原策略仅供阅读，不能确认当前入场。" : r.trade_plan?.current_action ?? "策略条件未提供，需核验。"}</p>
      <p className="fa-body-text">{r.trade_plan?.attention_points[0] ?? data.warnings[0] ?? "重大风险未提供，进入同一研究报告核验。"}</p>
      <a className="fa-label" href="#gold-strategy">查看失效条件与完整情景 ↓</a>
    </div>
    <div className="gold-research-summary"><span className="fa-label">{current ? "主要变化" : "报告当时变化"}</span>
      {change ? <MarkdownViewer content={change.judgment.split(/\n\s*\n/)[0]} readingMode="full" />
        : <p className="fa-muted-text">未提供独立变化摘要，进入同一报告核验。</p>}</div>
    <GoldResearchLinks data={data} />
    <ResearchDetails label="查看研究身份、点位有效性与其他限制">
      <ResearchIdentity identity={r.research_identity} />
      <p className="fa-body-text">当前研究仅作观察参考，不代表正式交易指令。</p>
      {data.warnings.map((warning, index) => <p key={index} className="fa-body-text">{warning}</p>)}
    </ResearchDetails>
  </section>;
}

export function GoldConditionalStrategy({ data, reviewOnly }: { data: GoldWorkspace; reviewOnly: boolean }) {
  const r = data.research, plan = r.trade_plan;
  const current = r.status === "current" && !reviewOnly;
  return <section className="fa-card gold-conditional-strategy" aria-label="黄金条件策略与失效条件">
    <header className="gold-section-header"><div><h2 className="fa-section-title">策略与改判条件</h2><p className="fa-muted-text">未来1—3个交易日 · 以下路径尚未确认触发</p></div>
      <FAStatusPill tone="warn">{current ? "条件未确认触发" : "原研究策略 · 需重验"}</FAStatusPill></header>
    <div className="gold-execution-rule"><span className="fa-body-text">4H／1H过滤方向，15m确认结构。</span>
      <strong className="fa-body-text gold-tone--warn">结构止损超过20美元/盎司 → 等待或跳过</strong></div>
    {plan?.scenarios[0] ? <p className="fa-body-text"><strong className="gold-tone--warn">{plan.scenarios[0].name}的失效条件：</strong>{conditions(plan.scenarios[0].invalidation)}</p>
      : <p className="fa-muted-text">本研究未提供失效条件，需进入报告核验。</p>}
    <ResearchDetails label="展开完整情景、宏观与价格条件">
    <div className="gold-scenario-grid" aria-label="主路径与方向切换条件">{plan?.scenarios.length ? plan.scenarios.map((path, index) =>
      <article key={index} className={`gold-scenario gold-scenario--${scenarioTone(path.name)}`}><h3 className={`fa-card-title gold-tone--${scenarioTone(path.name)}`}>{path.name}</h3>
        <dl><div><dt>宏观条件</dt><dd>{conditions(path.macro_conditions)}</dd></div>
          <div><dt>价格条件</dt><dd>{conditions(path.price_conditions)}</dd></div>
          <div><dt className="gold-tone--warn">失效条件</dt><dd>{conditions(path.invalidation)}</dd></div></dl></article>)
      : <p className="fa-muted-text">同一研究尚未提供完整情景，不补造主路径或做多／做空价位。</p>}</div>
    {plan?.attention_points.length ? <div className="gold-notice gold-structure-notes"><h3 className="fa-card-title">本研究的结构与事件限制</h3>
      <ul>{plan.attention_points.map((point, index) => <li key={index} className="fa-body-text">{point}</li>)}</ul></div> : null}
    {plan && Object.values(plan.position_guidance).some(Boolean) ? <ResearchDetails label="按空仓、多仓、空头持仓查看条件">
      <div className="gold-position-guidance">{([
        ["flat", "空仓"], ["long", "已有多仓"], ["short", "已有空头持仓"],
      ] as const).map(([key, label]) => plan.position_guidance[key] ? <p key={key} className="fa-body-text"><strong className={key === "long" ? "gold-tone--up" : key === "short" ? "gold-tone--down" : ""}>{label}：</strong>{plan.position_guidance[key]}</p> : null)}</div>
    </ResearchDetails> : null}
    </ResearchDetails>
    {r.narrative ? <ResearchDetails label="展开本次研究完整正文"><MarkdownViewer content={r.narrative} readingMode="full" /></ResearchDetails> : null}
  </section>;
}

export function GoldWorkspacePanel({ frozenReading, onLatest }: { frozenReading?: GoldReadingContext | null; onLatest?: () => void }) {
  const route = typeof useLocation === 'function' ? useLocation() : null;
  const observationReturn = route?.state?.workbenchObservationReturn as GoldReadingContext | undefined;
  const restoredObservation = useRef<GoldReadingContext | null>(null);
  const query = typeof window !== 'undefined' && window.location?.search ? new URLSearchParams(window.location.search) : null;
  const frozen = Boolean(frozenReading || query?.has('result_id') || query?.has('snapshot_id') || query?.get('mode') === 'frozen_research');
  const saved = frozenReading?.workspace.research;
  const workspace = useGoldWorkspace(!frozen);
  const selection = homeWorkbenchSelection(workspace.data, query, saved);
  const selectionConflict = Boolean(saved && ((query?.has('snapshot_id') && selection.snapshotId !== saved.snapshot_id) || (query?.has('run_id') && selection.runId !== saved.run_id) || (selection.researchVersion && selection.researchVersion !== saved.research_identity?.research_version)));
  const selectedRead = useResearchWorkbench(selection, frozen || !workspace.loading || Boolean(workspace.data));
  const researchWorkbench = selectionConflict ? { ...selectedRead, data: null, loading: false, closed: true, error: new Error('所选研究和当前入口不是同一版') } : selectedRead
  const liveStrategy = useLiveStrategy(frozen ? null : "XAUUSD");
  const workspaceStale = Boolean(workspace.loading || workspace.error);
  // Independent evidence stays mounted through observation polling, while
  // pinned snapshot URLs (including browser reload) disable every latest read.
  const originalEvidence = useWorkbenchEvidence(!frozen, !workspace.data && workspace.loading && !workspace.error);
  const liquidity = useWorkbenchLiquidity(!frozen);
  const evidence = { ...originalEvidence, liquidity, loading: originalEvidence.loading || liquidity.isLoading,
    refetch: () => { originalEvidence.refetch(); liquidity.refetch(); } };
  // One explicit read covers every source promised by this page. Each hook
  // retains its own loading/error state; a failed peer never blocks rendering.
  // Archive reads stay in this manual/completion path, outside the poll loop.
  const refreshVisibleSources = async () => {
    if (frozen) return null;
    evidence.refetch();
    researchWorkbench.refetch();
    void liveStrategy.forceRefetch();
    return workspace.refetch({ force: true });
  };
  const readingLatest = workspace.loading || workspace.enriching || evidence.loading || evidence.fedwatch.history.isLoading || liveStrategy.isLoading;
  const analysis = useGoldAnalysisRefresh(async taskId => {
    const next = await refreshVisibleSources();
    return Boolean(next && next.research.run_id === taskId && next.research.status !== "unavailable");
  }, !frozen);
  const data = selectionConflict || (frozen && researchWorkbench.closed) ? null : frozenReading?.workspace ?? (frozen ? null : workspace.data);
  const reviewOnly = Boolean(frozen || data && workspaceStale);
  const brief = frozen ? null : activeCommentary(data, liveStrategy.now);
  useEffect(() => {
    if (frozen || !observationReturn || workspace.loading || !workspace.data || restoredObservation.current === observationReturn) return;
    let disposed = false;
    const frameIds: number[] = [];
    const timer = window.setTimeout(() => {
      const root = document.querySelector<HTMLElement>(".gold-workspace");
      if (root) {
        restoredObservation.current = observationReturn;
        restoreFrozenReading(root, observationReturn, () => disposed, frameIds);
      }
    }, 220);
    return () => { disposed = true; window.clearTimeout(timer); frameIds.forEach(frame => window.cancelAnimationFrame(frame)); };
  }, [frozen, observationReturn, workspace.loading, workspace.data]);
  useEffect(() => {
    if (!frozenReading) return;
    let disposed = false;
    const frameIds: number[] = [];
    // AppShell resets route scroll at 0/150ms. Restore only this page, after
    // the stable disclosure pass and lazy ResearchDetails content have mounted.
    const timer = window.setTimeout(() => {
      const root = document.querySelector<HTMLElement>(".gold-workspace");
      if (root) restoreFrozenReading(root, frozenReading, () => disposed, frameIds);
    }, 220);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      frameIds.forEach(frame => window.cancelAnimationFrame(frame));
    };
  }, [frozenReading]);
  return <section className="gold-workspace workbench-home v322-home" aria-label="黄金核心工作台" onClick={handleGoldAnchorClick}>
    <header className="gold-workspace-header"><div><h1 className="fa-page-title">黄金市场总览</h1>
      <p className="fa-muted-text">{frozen ? "冻结研究 · 保留原研究时点" : "行情与研究各自保留时点"}</p>
      <details className="home-header-note"><summary>说明</summary><div className="home-header-note-content">
        <p>行情与研究分别保留时点，冻结研究不混入最新观测。研究参考不代表执行许可。</p>
        {data ? [data.price, ...data.factors.filter(f => ['DXY', 'US10Y', 'REAL10Y', 'BRENT', 'WTI_SPOT'].includes(f.key))].map(f => <p key={f.key}>{f.label} · 观测 {beijingTime(f.observed_at)} · 来源 {f.source ?? '待核验'} · 质量 {f.status}</p>) : null}
        {!frozen ? <><button type="button" className="gold-secondary-button" disabled={readingLatest}
        title="读取行情、分析图表（含政策历史快照）与策略摘要；不启动新分析"
        onClick={() => void refreshVisibleSources()}><RefreshCw size={14} />读取最新观测</button></> : null}</div></details></div>
      <div className="gold-workspace-actions">
        {frozen ? <button type="button" className="gold-secondary-button" onClick={onLatest}>返回最新黄金工作台</button> : <>
        <Link className="gold-primary-button" to={workbenchReadingHref(typeof window === 'undefined' ? '' : window.location?.search ?? '', selection, undefined, 'research-overview')}>综合分析 →</Link></>}</div></header>
    {workspace.error ? <FAWarningBanner tone="down" title="最新观测读取失败" description="暂保留上次成功结果，以下历史读数和原判断不能确认当前入场；可重新读取观测。" /> : null}
    {data && workspace.loading && !frozen && !workspace.error ? <p className="gold-notice fa-body-text" role="status">正在读取最新观测，暂保留上次结果；等待本次核验。</p> : null}
    {!data ? <div className="fa-card gold-empty" data-workspace-ready="false" data-workspace-state={workspace.error ? "error" : workspace.loading ? "loading" : "empty"}><p className="fa-body-text">{frozen ? "冻结研究的首页资料暂缺；下方仅展示所选版本的综合分析。" : workspace.loading ? "正在读取工作台判断、策略和因子；已返回的独立证据先行显示。" : workspace.error ? "工作台判断、策略和因子读取失败；已返回的独立证据仍可查看。" : "工作台判断、策略和因子尚未可用；已返回的独立证据仍可查看。"}</p>{!frozen && !workspace.loading ? <button type="button" className="gold-secondary-button" onClick={() => void workspace.refetch({ force: true })}>{workspace.error ? "重新读取工作台" : "读取工作台"}</button> : null}</div> : null}
    <div className="home-reading-desk">
    <div className="workbench-edition" aria-label="本版研究与每日重点">
      <header className="home-summary-heading"><h2>市场研判</h2>
        {!frozen ? <button type="button" className="gold-secondary-button" disabled={analysis.busy} onClick={() => void analysis.start()}>
          <RefreshCw size={14} />{analysis.busy ? "分析中…" : analysis.phase === "uncertain" ? "核对进度" : "更新分析"}</button> : null}
      </header>
      {brief ? <HomeDailyBrief brief={brief} /> : data ? <WorkbenchIntegratedJudgment data={data} reviewOnly={reviewOnly} embedded pending={analysis.busy} archive={frozen}>
        <WorkbenchFocus read={researchWorkbench} workspace={data} selection={selection} search={typeof window === "undefined" ? "" : window.location?.search ?? ""} compact />
      </WorkbenchIntegratedJudgment> : <WorkbenchFocus read={researchWorkbench} workspace={data} selection={selection} search={typeof window === "undefined" ? "" : window.location?.search ?? ""} compact />}
      {analysis.message ? <details className="gold-analysis-progress home-summary-progress"><summary>查看本次进度</summary>
        <p className="fa-body-text">{analysis.message}</p>
        {analysis.task?.steps.length ? <ol>{analysis.task.steps.map((step, index) => <li key={index} className={`gold-step gold-step--${step.status}`}>
          <span>{stepLabel(step.name)}</span><span>{stepStatus(step.status)}</span>
          {step.error ? <small>{readableWarning(step.error)}</small> : null}</li>)}</ol> : null}
        {["blocked", "failed", "uncertain"].includes(analysis.phase) || analysis.lookupError ? <div className="gold-decision-links"><Link to="/scheduler">查看分析记录 →</Link><Link to="/data-ingestion">查看数据缺口 →</Link></div> : null}
        {analysis.phase === "uncertain" ? <button type="button" className="gold-text-button" onClick={analysis.clearUncertain}>已核对分析记录，恢复分析按钮</button> : null}
      </details> : null}
    {data ? <WorkbenchStrategySummary workspace={data} frozen={frozen} workspaceStale={workspaceStale} live={liveStrategy.data} isLoading={liveStrategy.isLoading} error={liveStrategy.error} now={liveStrategy.now} compact /> : null}
    </div>
    <WorkbenchTopicGrid data={data} reviewOnly={reviewOnly} priceMap={brief?.price_map} evidence={evidence}
      workspaceLoading={workspace.loading} workspaceError={workspace.error}
      ticker={data && <WorkbenchMarketTicker data={data} reviewOnly={reviewOnly} />} />
    </div>
  </section>;
}
