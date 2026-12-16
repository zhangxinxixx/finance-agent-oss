import { useEffect, useState } from "react";
import type { ComponentType, ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { FAPageScaffold } from "@/components/shared/FAPageScaffold";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { IntradayDisclosure } from "@/components/strategy/IntradayOptionMapDrawer";
import { IntradayLedgerReview, type LedgerBatchSelection } from "@/components/strategy/IntradayLedgerReview";
import { SessionStrategyDesk } from "@/components/strategy/SessionStrategyDesk";
import { IntradayPlanWorkspace } from "@/components/strategy/IntradayPlanWorkspace";
import { StrategyFilterBar } from "@/components/strategy/StrategyFilterBar";
import { StrategyCalibrationPanel, StrategyHistoryListSection } from "@/components/strategy/StrategyHistoryCalibration";
import {
  StrategyPageErrorState,
  StrategyPageLoadingState,
} from "@/components/strategy/StrategyPageStates";
import { StrategyHeroSection } from "@/components/strategy/StrategyHeroSection";
import { StrategyScenarioSection } from "@/components/strategy/StrategyScenarioSection";
import { StrategyModuleSignalsSection, StrategyPlaybookMatchesSection } from "@/components/strategy/StrategySignalsPanels";
import { StrategyDataTraceSection } from "@/components/strategy/StrategyTracePanel";
import { LiveStrategyDiagnostics, LiveStrategyTrustNotice, LiveStrategyWorkspace } from "@/components/strategy/LiveStrategyWorkspace";
import { LiveStrategyQualificationNotice, LiveStrategyScenarios } from "@/components/strategy/LiveStrategyScenarios";
import { liveStrategyStatusLabel, strategyEvidenceLabel } from "@/components/strategy/strategyDisplayLabels";
import { ShadowEvaluationPanel } from "@/components/strategy/ShadowEvaluationPanel";
import {
  DEFAULT_STRATEGY_ASSET,
  useStrategyPageState,
} from "@/hooks/useStrategyPageState";
import { useStrategy } from "@/hooks/useStrategy";
import { useIntradayPlan } from "@/hooks/useIntradayPlan";
import { useLiveStrategy } from "@/hooks/useLiveStrategy";
import { useGoldAnalysisRefresh } from "@/hooks/useGoldAnalysisRefresh";
import { fetchGoldWorkspace } from "@/adapters/goldWorkspace";
import { useLatestShadowEvaluation } from "@/hooks/useShadowEvaluation";
import { useShadowEvaluationHistory } from "@/hooks/useShadowEvaluationHistory";
import { ShadowEvaluationHistoryPanel } from "@/components/strategy/ShadowEvaluationHistoryPanel";
import { LegacyStrategyIdentityNotice, ResultIdentityBar } from "@/components/shared/ResultIdentityBar";
import { hasVerifiedGoldBaseline } from "@/types/live-strategy";
import {
  getLiveStrategyQualification,
  getLiveStrategyTrustState,
  isLiveStrategyResultIdentityTrusted,
  isLiveStrategyFresh,
  isLiveStrategyMarketUsable,
} from "@/components/strategy/liveStrategyTrust";
import {
  readStrategyNavigationState,
  StrategyEvaluationScopeNotice,
  StrategySourceNotice,
} from "@/components/strategy/StrategyEntryContext";
import { readingErrorMessage } from "@/components/reading/readingFormat";
import { WorkspaceTopicBrief } from "@/components/gold-workspace/TopicBrief";
import { isKnownResultIdentity } from "@/types/result-identity";
import type { GoldWorkspace } from "@/types/gold-workspace";
import type { LiveStrategyResponse } from "@/types/live-strategy";
import "@/styles/workbench-strategy.css";

// ── Page ──

type StrategyView = "short" | "current" | "daily" | "history" | "evaluation" | "evidence" | "structure";

const STRATEGY_VIEW_TABS: Array<{ value: StrategyView; label: string }> = [
  { value: "short", label: "日内短线" },
  { value: "current", label: "当前策略" },
  { value: "daily", label: "日度研究" },
  { value: "history", label: "策略历史" },
  { value: "evaluation", label: "表现评估" },
  { value: "evidence", label: "数据证据" },
  { value: "structure", label: "看盘与分析" },
];

const STRATEGY_NAV_ORDER: StrategyView[] = ["short", "current", "structure", "daily", "history", "evaluation", "evidence"];

const STRATEGY_TAB_LABELS = new Map<StrategyView, string>(
  STRATEGY_VIEW_TABS.map((item) => [item.value, item.label]),
);

function StrategyViewNavigation({ activeView, onChange }: { activeView: StrategyView; onChange: (view: StrategyView) => void }) {
  return (
    <div className="strategy-desk-masthead">
      <div className="strategy-desk-masthead-left">
        <span className="strategy-desk-title">XAUUSD 交易中台</span>
      </div>
      <nav className="strategy-sheet-nav" aria-label="策略页面内容分页">
        <div className="strategy-sheet-tabs" role="tablist" aria-label="策略工作面分页">
          {STRATEGY_NAV_ORDER.map((view) => {
            const active = view === activeView;
            return (
              <button
                key={view}
                type="button"
                role="tab"
                aria-selected={active}
                className={active ? "is-active" : ""}
                onClick={() => onChange(view)}
              >
                {STRATEGY_TAB_LABELS.get(view) ?? view}
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}

function formatPulsePrice(value: number | null | undefined, digits = 2): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "暂缺";
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function StrategyDecisionPulseStrip({
  data,
  qualification,
  activeView,
  onNavigateView,
}: {
  data: LiveStrategyResponse;
  qualification: ReturnType<typeof getLiveStrategyQualification>;
  activeView: StrategyView;
  onNavigateView: (view: StrategyView) => void;
}) {
  const statusMeta = liveStrategyStatusLabel(qualification.displayStatus);
  const statusTone =
    qualification.displayStatus === "TRIGGERED"
      ? "up"
      : qualification.displayStatus === "ARMED"
        ? "warn"
        : qualification.displayStatus === "SUSPENDED_DATA"
          ? "down"
          : qualification.displayStatus === "WATCHING"
            ? "info"
            : "neutral";
  const matchedSetup =
    !qualification.blocked && data.active_scenario
      ? data.setups.find((item) => item.direction === data.active_scenario) ?? null
      : null;
  const entryText = matchedSetup?.entry_zone
    ? `${formatPulsePrice(matchedSetup.entry_zone[0])}–${formatPulsePrice(matchedSetup.entry_zone[1])}`
    : null;
  const stopValue = matchedSetup?.stop_reference ?? matchedSetup?.invalidation_level ?? null;
  const rrValue = matchedSetup?.risk_reward?.tp1 ?? null;
  const nearest = data.market_state.nearest_level;
  const atr14 = data.market_state.atr14;
  const conf15m = data.market_state.confirmation_15m;
  const firstWaiting = data.no_trade.waiting_conditions[0]
    ? strategyEvidenceLabel(data.no_trade.waiting_conditions[0])
    : null;
  const safeWaiting = firstWaiting && !firstWaiting.startsWith("中文说明缺口") ? firstWaiting : null;

  return (
    <section className="strategy-v4-pulse-strip" aria-label="XAUUSD 实时策略脉冲摘要">
      <div className="strategy-v4-pulse-cell">
        <span className="strategy-v4-pulse-label">策略状态</span>
        <div className="strategy-v4-pulse-status">
          <FAStatusPill tone={statusTone} dot={false}>{statusMeta.label}</FAStatusPill>
        </div>
        <span className="strategy-v4-pulse-sub">
          {qualification.blocked ? "等待资格核验" : "XAUUSD 现货"}
        </span>
      </div>

      <div className="strategy-v4-pulse-cell">
        <span className="strategy-v4-pulse-label">现价 / ATR14</span>
        <strong className="strategy-v4-pulse-value">{formatPulsePrice(data.live_market.price)}</strong>
        <span className="strategy-v4-pulse-sub">
          ATR14 {atr14 !== null && Number.isFinite(atr14) ? formatPulsePrice(atr14) : "暂缺"}
        </span>
      </div>

      <div className="strategy-v4-pulse-cell strategy-v4-pulse-cell--wide">
        <span className="strategy-v4-pulse-label">
          {!qualification.blocked && matchedSetup ? "参考入场 / 失效 / R:R" : "当前触发条件"}
        </span>
        {!qualification.blocked && matchedSetup ? (
          <>
            <strong className="strategy-v4-pulse-value">
              {matchedSetup.direction === "long" ? "多头" : "空头"} {entryText ?? "入场待定"}
            </strong>
            <span className="strategy-v4-pulse-sub">
              失效 {formatPulsePrice(stopValue)}
              {typeof rrValue === "number" && Number.isFinite(rrValue) ? ` · R:R 1:${rrValue.toFixed(2)}` : ""}
            </span>
          </>
        ) : (
          <>
            <strong className="strategy-v4-pulse-value">
              {qualification.blocked ? "暂不激活方案" : "等待条件触发"}
            </strong>
            <span className="strategy-v4-pulse-sub">
              {qualification.blocked
                ? "详见下方核验说明"
                : safeWaiting ?? "持续跟踪关键位价格事件"}
            </span>
          </>
        )}
      </div>

      <div className="strategy-v4-pulse-cell">
        <span className="strategy-v4-pulse-label">最近关键位</span>
        <strong className="strategy-v4-pulse-value">{formatPulsePrice(nearest?.value)}</strong>
        <span className="strategy-v4-pulse-sub">
          {typeof nearest?.distance_pct === "number" && Number.isFinite(nearest.distance_pct)
            ? `距离 ${nearest.distance_pct >= 0 ? "+" : ""}${nearest.distance_pct.toFixed(2)}%`
            : "距离暂缺"}
          {nearest?.coordinate_space === "gc_futures" ? " · GC" : ""}
        </span>
      </div>

      <button
        type="button"
        className="strategy-v4-pulse-cell strategy-v4-pulse-cell--action"
        onClick={() => onNavigateView(activeView === "structure" ? "current" : "structure")}
      >
        <span className="strategy-v4-pulse-label">15m 确认与看盘</span>
        <strong className="strategy-v4-pulse-value">
          {conf15m ? (conf15m.confirmed ? "15m 已确认" : "15m 待确认") : "15m 暂缺"}
        </strong>
        <span className="strategy-v4-pulse-link">
          {activeView === "structure" ? "返回当前策略 →" : "打开看盘与分析 →"}
        </span>
      </button>
    </section>
  );
}

export function completedResearchMatchesTask(workspace: GoldWorkspace, taskId: string): boolean {
  const research = workspace.research;
  const identity = research.research_identity;
  const identityMatches = Boolean(identity && (
    identity.run_id === taskId
      && identity.report_id === research.report_id
      && identity.snapshot_id === research.snapshot_id
      && identity.trade_date === research.trade_date
  ));
  return research.run_id === taskId
    && research.status !== "unavailable"
    && research.latest_status === "available"
    && identityMatches;
}

export function liveResultMatchesCompletedResearch(data: LiveStrategyResponse | null, workspace: GoldWorkspace): boolean {
  const identity = data?.result_identity;
  const researchRunId = workspace.research.research_identity?.run_id ?? workspace.research.run_id;
  if (!researchRunId || !completedResearchMatchesTask(workspace, researchRunId)) return false;

  // The completed comprehensive research R and the formal daily-close
  // strategy baseline G are independent read models.  The workspace read
  // above proves that R reached its own registered projection.  The live
  // response is accepted only when its separate G identity is verified; R
  // and G must not be forced to share a run, result, or strategy ID.
  return Boolean(data && hasVerifiedGoldBaseline(data.data_quality.gold_baseline)
    && isLiveStrategyResultIdentityTrusted(identity));
}

export async function readCompletedResearch(taskId: string): Promise<GoldWorkspace | null> {
  // A task can report success just before its registered workspace projection
  // catches up. Read the completed task's own result twice at most; every
  // attempt bypasses any request started before task completion.
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const workspace = await fetchGoldWorkspace({ force: true });
    if (completedResearchMatchesTask(workspace, taskId)) return workspace;
    if (attempt === 0) await new Promise<void>((resolve) => window.setTimeout(resolve, 400));
  }
  return null;
}

function currentIdentitySummary(data: LiveStrategyResponse | null): ReactNode {
  const identity = data?.result_identity;
  const status = identity?.relationship.status;
  const trusted = Boolean(data && hasVerifiedGoldBaseline(data.data_quality.gold_baseline)
    && isLiveStrategyResultIdentityTrusted(identity));
  const known = isKnownResultIdentity(identity);
  const strategyId = data?.strategy_id ?? identity?.subject.strategy_id;
  const researchCutoff = typeof data?.data_quality.effective_strategy_as_of === "string"
    ? data.data_quality.effective_strategy_as_of
    : identity?.effective_baseline?.decision_as_of;
  const label = !known
    ? "无法核验"
    : trusted
      ? "同一有效基线"
      : status === "different_result"
        ? "不同结果"
        : status === "unavailable"
          ? "当前基线不可用"
          : "待核验";
  const tone = trusted ? "info" : status === "unavailable" ? "dim" : "warn";
  return (
    <div className="workbench-strategy-identity-inline" aria-label="研究身份关系">
      <span>研究身份</span>
      <FAStatusPill tone={tone} dot={false}>{label}</FAStatusPill>
      <span>{strategyId ? `策略身份 ${strategyId}` : "策略身份未提供"}</span>
      <span>{researchCutoff ? `研究截止 ${researchCutoff}` : "研究截止时间未提供"}</span>
    </div>
  );
}

export function StrategyPage() {
  const location = useLocation();
  const [selectedAsset, setSelectedAsset] = useState<string>(DEFAULT_STRATEGY_ASSET);
  const strategyNavigation = readStrategyNavigationState(location.state);
  const reportId = new URLSearchParams(location.search).get("report_id");
  const [activeView, setActiveView] = useState<StrategyView>(strategyNavigation ? "current" : "short");
  const [dailyAnalysisOpen, setDailyAnalysisOpen] = useState(false);
  const [reviewBatch, setReviewBatch] = useState<LedgerBatchSelection>();
  const [StructureDesk, setStructureDesk] = useState<ComponentType<{ children?: ReactNode }> | null>(null);
  const [structureDeskError, setStructureDeskError] = useState<string | null>(null);
  const [structureDeskAttempt, setStructureDeskAttempt] = useState(0);
  useEffect(() => {
    if (activeView !== "structure" || StructureDesk) return undefined;
    let cancelled = false;
    setStructureDeskError(null);
    void import("@/components/strategy/StrategyStructureDesk")
      .then((module) => {
        if (!cancelled) setStructureDesk(() => module.StrategyStructureDesk);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setStructureDeskError(cause instanceof Error ? cause.message : "模块加载失败");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeView, StructureDesk, structureDeskAttempt]);
  const liveCurrentView = activeView === "current" && selectedAsset === "XAUUSD";
  const intradayLedgerView = selectedAsset === "XAUUSD" && (activeView === "history" || activeView === "evaluation");
  const intradayPlan = useIntradayPlan(liveCurrentView || intradayLedgerView);
  const dailyAnalysisVisible = activeView !== "short" && (!liveCurrentView || dailyAnalysisOpen);
  const liveStrategy = useLiveStrategy(selectedAsset === "XAUUSD" && (dailyAnalysisVisible || strategyNavigation) ? "XAUUSD" : null);
  const shadowEvaluation = useLatestShadowEvaluation(activeView === "evaluation" && selectedAsset === "XAUUSD");
  const shadowEvaluationHistory = useShadowEvaluationHistory(activeView === "evaluation" && selectedAsset === "XAUUSD");
  const {
    data,
    isLoading,
    isError,
    error,
    selectedStrategyCardId,
    isDetailLoading,
    detailError,
    isTraceLoading,
    traceError,
    assetOptions,
    selectStrategyCard,
    refetch,
  } = useStrategy(selectedAsset, activeView === "evidence", dailyAnalysisVisible);
  const {
    selectedWindow,
    setSelectedWindow,
    setSelectedRegime,
    assetTabs,
    selectedAssetSummary,
    regimeTabs,
    activeRegime,
    visibleHistory,
    selectedWindowLabel,
    selectedRegimeLabel,
  } = useStrategyPageState(selectedAsset, assetOptions, data?.history ?? []);
  const unavailableReason = data?.unavailable_reason ?? null;
  const hasVerifiedLiveGoldBaseline = liveStrategy.data
    ? hasVerifiedGoldBaseline(liveStrategy.data.data_quality.gold_baseline)
    : false;
  const liveStrategyTrustState = getLiveStrategyTrustState({
    isLoading: liveStrategy.isLoading,
    error: liveStrategy.error,
  });
  const liveStrategyDataGateBlocked = liveStrategy.data
    ? liveStrategy.data.status !== "available"
      || !liveStrategy.data.feasibility.data_ready
      || !isLiveStrategyMarketUsable(liveStrategy.data.live_market)
      || !isLiveStrategyFresh(liveStrategy.data, liveStrategy.now)
    : true;
  const liveQualification = liveStrategy.data
    ? getLiveStrategyQualification(liveStrategy.data, liveStrategyTrustState, hasVerifiedLiveGoldBaseline, liveStrategy.now)
    : null;

  const analysis = useGoldAnalysisRefresh(async (taskId) => {
    // Re-read the completed task's own workspace identity before asking the
    // live hook for a replacement. A forced live read cannot reuse a request
    // started before the analysis completed, and its DTO is only committed
    // when its independent formal Gold baseline remains verified.
    const workspace = await readCompletedResearch(taskId);
    if (!workspace) return false;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const nextLive = await liveStrategy.forceRefetch({
        accept: (candidate) => liveResultMatchesCompletedResearch(candidate, workspace),
      });
      if (liveResultMatchesCompletedResearch(nextLive, workspace)) {
        refetch();
        return true;
      }
      if (attempt === 0) await new Promise<void>((resolve) => window.setTimeout(resolve, 400));
    }
    return false;
  }, liveCurrentView && dailyAnalysisOpen);

  const unsupportedCurrentView = activeView === "current" && selectedAsset !== "XAUUSD";
  const navigateView = (view: StrategyView) => {
    if (view === "short") setSelectedAsset("XAUUSD");
    setReviewBatch(undefined);
    setDailyAnalysisOpen(false);
    setActiveView(view);
  };
  const viewNavigation = <StrategyViewNavigation activeView={activeView} onChange={navigateView} />;

  const researchContext = (
    <>
      {selectedAsset === "XAUUSD"
        && liveStrategy.data
        && liveQualification
        && (activeView === "current" || activeView === "daily" || activeView === "structure") ? (
          <StrategyDecisionPulseStrip
            data={liveStrategy.data}
            qualification={liveQualification}
            activeView={activeView}
            onNavigateView={navigateView}
          />
        ) : null}
      {selectedAsset === "XAUUSD" && (activeView === "current" || activeView === "daily" || activeView === "structure") ? (
        <WorkspaceTopicBrief
          topicKeys={activeView === "structure" ? ["levels", "observation"] : ["scenarios", "levels", "observation"]}
          note="这些是研究报告里的条件与价位。本页策略读模型单独决定能否执行，研究判断不授予交易资格。"
        />
      ) : null}
    </>
  );

  if (activeView === "short") {
    return (
      <FAPageScaffold bodyClassName="fa-page-stack strategy-page-body">
        {viewNavigation}
        <SessionStrategyDesk reportId={reportId} />
      </FAPageScaffold>
    );
  }

  if (isLoading && !data && !liveCurrentView && !intradayLedgerView && !unsupportedCurrentView && activeView !== "structure") {
    return (
      <FAPageScaffold bodyClassName="fa-page-stack strategy-page-body">
        {viewNavigation}
        <StrategyPageLoadingState />
      </FAPageScaffold>
    );
  }

  if ((isError || !data) && !liveCurrentView && !intradayLedgerView && !unsupportedCurrentView && activeView !== "structure") {
    return (
      <FAPageScaffold bodyClassName="fa-page-stack strategy-page-body">
        {viewNavigation}
        <StrategyPageErrorState message={readingErrorMessage(error, "策略页面加载失败，请稍后重试。")} onRetry={refetch} />
      </FAPageScaffold>
    );
  }

  return (
    <FAPageScaffold
      toolbar={assetTabs.length > 1 ? (
        <StrategyFilterBar
          assetTabs={assetTabs}
          selectedAsset={selectedAsset}
          onAssetChange={setSelectedAsset}
          selectedWindow={selectedWindow}
          onWindowChange={setSelectedWindow}
          regimeTabs={regimeTabs}
          activeRegime={activeRegime}
          onRegimeChange={setSelectedRegime}
          showHistoryFilters={false}
          onRefresh={() => {
            refetch();
            void liveStrategy.refetch();
            if (liveCurrentView || intradayLedgerView) void intradayPlan.refetch();
            shadowEvaluation.refetch();
            shadowEvaluationHistory.refetch();
          }}
        />
      ) : undefined}
      bodyClassName="fa-page-stack strategy-page-body"
    >
      {strategyNavigation ? (
        <StrategySourceNotice
          navigation={strategyNavigation}
          currentIdentity={liveStrategy.data?.result_identity}
        />
      ) : null}
      {viewNavigation}
      {liveCurrentView ? (
        <IntradayPlanWorkspace
          latest={intradayPlan}
          onReview={(day, batchId) => {
            setReviewBatch({ day, batchId });
            setActiveView("history");
          }}
          extraDrawer={(
            <IntradayDisclosure
              title="日度黄金分析"
              onOpenChange={setDailyAnalysisOpen}
            >
              {dailyAnalysisOpen && <div className="intraday-legacy-stack">
                {researchContext}
                <LiveStrategyWorkspace
                  data={liveStrategy.data}
                  isLoading={liveStrategy.isLoading}
                  error={liveStrategy.error}
                  tradeDate={data?.hero.trade_date ?? data?.trade_date ?? null}
                  dailyUpdatedAt={data?.updated_at}
                  now={liveStrategy.now}
                  refreshMs={liveStrategy.refreshMs}
                  identitySummary={currentIdentitySummary(liveStrategy.data)}
                  onUpdateAnalysis={() => void analysis.start()}
                  analysisBusy={analysis.busy}
                  analysisMessage={analysis.message}
                  onRefresh={() => {
                    refetch();
                    void liveStrategy.refetch();
                  }}
                />
              </div>}
            </IntradayDisclosure>
          )}
        />
      ) : researchContext}

      {activeView === "structure" ? (
        <section className="strategy-tab-panel" aria-label="看盘与分析">
          {selectedAsset !== "XAUUSD" ? (
            <button type="button" onClick={() => setSelectedAsset("XAUUSD")}>查看 XAUUSD 看盘与分析</button>
          ) : StructureDesk ? (
            <StructureDesk>
              <section className="structure-reading-scope" aria-label="正式策略条件">
                <p><span>正式策略</span><strong>
                  {liveQualification ? liveStrategyStatusLabel(liveQualification.displayStatus).label : "待核验"}
                </strong><button type="button" className="structure-reading-source-link" onClick={() => setActiveView("current")}>查看完整条件 →</button></p>
                {liveQualification?.reason && <p>{liveQualification.reason}</p>}
                {liveStrategyTrustState === "current" && liveStrategy.data && liveQualification?.blocked && liveStrategy.data.no_trade.waiting_conditions.length > 0 &&
                  <p>等待条件 · {liveStrategy.data.no_trade.waiting_conditions.map(strategyEvidenceLabel).join("、")}</p>}
              </section>
            </StructureDesk>
          ) : structureDeskError ? (
            <div className="finance-panel p-3 text-[length:var(--type-body-sm)] text-[var(--fg-3)]" role="alert">
              <p>看盘与分析模块加载失败：{structureDeskError}</p>
              <button
                type="button"
                className="mt-2 text-[var(--brand)]"
                onClick={() => {
                  setStructureDeskError(null);
                  setStructureDeskAttempt((value) => value + 1);
                }}
              >
                重试加载模块
              </button>
            </div>
          ) : <p role="status">正在打开看盘与分析。</p>}
        </section>
      ) : null}

      {activeView === "current" && selectedAsset !== "XAUUSD" ? (
        <section className="strategy-current-empty" aria-label={`${selectedAsset} 当前策略`}>
          <div>
            <span className="fa-eyebrow">{selectedAsset} · 当前策略</span>
            <h1>该资产暂无实时策略读模型</h1>
            <p>当前策略仅支持 XAUUSD。资产的日度研究、策略历史和数据证据仍可从上方分页进入；页面不把其他资产的价格或黄金结构位混用。</p>
          </div>
          <FAStatusPill tone="dim">当前不可用</FAStatusPill>
        </section>
      ) : null}

      {activeView !== "current" && activeView !== "structure" && !intradayLedgerView ? <LegacyStrategyIdentityNotice /> : null}

      {(activeView === "daily" || activeView === "evidence" || (activeView === "history" && !intradayLedgerView)) && (isDetailLoading || detailError) ? (
        <div className="finance-panel p-3 text-[length:var(--type-body-sm)] text-[var(--fg-3)]" role="status" aria-live="polite">
          {isDetailLoading ? <span>正在加载所选策略详情，正文与依据等待同一记录核验。</span> : (
            <><p>{readingErrorMessage(detailError, "所选策略详情读取失败，请重试。")}</p><button type="button" className="mt-2 text-[var(--brand)]" onClick={() => selectedStrategyCardId && selectStrategyCard(selectedStrategyCardId)}>重试所选记录</button></>
          )}
        </div>
      ) : null}

      {activeView === "daily" ? (
        <section className="strategy-tab-panel" aria-label="日度研究">
          {!data ? (
            <StrategyPageErrorState
              message={isLoading ? "正在读取日度研究结果。" : readingErrorMessage(error, "日度研究结果不可用，请重试。")}
              onRetry={refetch}
            />
          ) : null}
          {data && liveStrategy.data && liveQualification ? (
            <LiveStrategyQualificationNotice qualification={liveQualification} recordedStatus={liveStrategy.data.strategy_status} activeScenario={liveStrategy.data.active_scenario} />
          ) : null}
          {data && liveStrategy.data && liveQualification ? (
            <LiveStrategyScenarios
              activeScenario={liveStrategy.data.active_scenario}
              setups={liveStrategy.data.setups}
              noTrade={liveStrategy.data.no_trade}
              dataBlocked={liveQualification.blocked}
              strategyStatus={liveQualification.displayStatus}
              qualification={liveQualification}
            />
          ) : null}
          {data && !isDetailLoading && !detailError ? (
            <>
              <StrategyHeroSection
                hero={data.hero}
                qualification={data.qualification}
                scenario={data.scenario}
                dailyUpdate={data.daily_update}
                weekendContext={data.weekend_context}
                asset={selectedAsset}
                sampleSize={data.sample_size}
                source={data.source}
                updatedAt={data.updated_at}
              />
              {data.scenario ? <StrategyScenarioSection scenario={data.scenario} /> : null}
              <div className="grid gap-3 lg:grid-cols-2">
                <StrategyModuleSignalsSection signals={data.module_signals} />
                <StrategyPlaybookMatchesSection matches={data.playbook_matches} />
              </div>
            </>
          ) : null}
        </section>
      ) : null}

      {activeView === "history" ? (
        <section className="strategy-tab-panel" aria-label="策略历史">
          {selectedAsset === "XAUUSD" ? (
            <>
              <IntradayLedgerReview
                defaultDay={intradayPlan.data?.strategy_day}
                latestBatchId={intradayPlan.data?.current_batch?.batch_id}
                mode="review"
                initialBatch={reviewBatch}
              />
              {data ? (
                <IntradayDisclosure
                  title="旧版日度策略卡片历史"
                  subtitle="历史日度策略卡片与体制分布归档（旧读模型）"
                  badge={`归档 · ${data.sample_size} 样本`}
                >
                  <div className="intraday-legacy-stack">
                    <LegacyStrategyIdentityNotice />
                    <StrategyFilterBar
                      assetTabs={assetTabs}
                      selectedAsset={selectedAsset}
                      onAssetChange={setSelectedAsset}
                      selectedWindow={selectedWindow}
                      onWindowChange={setSelectedWindow}
                      regimeTabs={regimeTabs}
                      activeRegime={activeRegime}
                      onRegimeChange={setSelectedRegime}
                      onRefresh={refetch}
                      showAssetTabs={false}
                      showRefresh={false}
                    />
                    <div className="fa-page-grid lg:grid-cols-[minmax(0,1.2fr)_minmax(320px,0.8fr)]">
                      <StrategyHistoryListSection items={visibleHistory} selectedId={selectedStrategyCardId} onSelect={selectStrategyCard} isDetailLoading={isDetailLoading} sampleSize={data.sample_size} windowLabel={selectedWindowLabel} regimeLabel={selectedRegimeLabel} />
                      <StrategyCalibrationPanel asset={selectedAsset} sampleSize={data.sample_size} visibleCount={visibleHistory.length} windowLabel={selectedWindowLabel} regimeLabel={selectedRegimeLabel} regimeCounts={selectedAssetSummary?.regime_counts ?? []} status={data.status} unavailableReason={unavailableReason} />
                    </div>
                    {isDetailLoading ? (
                      <div className="finance-panel flex items-center gap-2 p-3 text-[length:var(--type-caption)] text-[var(--fg-4)]">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--brand)]" />
                        <span>正在加载策略详情...</span>
                      </div>
                    ) : null}
                  </div>
                </IntradayDisclosure>
              ) : null}
            </>
          ) : (
            <>
              <StrategyFilterBar
                assetTabs={assetTabs}
                selectedAsset={selectedAsset}
                onAssetChange={setSelectedAsset}
                selectedWindow={selectedWindow}
                onWindowChange={setSelectedWindow}
                regimeTabs={regimeTabs}
                activeRegime={activeRegime}
                onRegimeChange={setSelectedRegime}
                onRefresh={refetch}
                showAssetTabs={false}
                showRefresh={false}
              />
              <div className="fa-page-grid lg:grid-cols-[minmax(0,1.2fr)_minmax(320px,0.8fr)]">
                <StrategyHistoryListSection items={visibleHistory} selectedId={selectedStrategyCardId} onSelect={selectStrategyCard} isDetailLoading={isDetailLoading} sampleSize={data!.sample_size} windowLabel={selectedWindowLabel} regimeLabel={selectedRegimeLabel} />
                <StrategyCalibrationPanel asset={selectedAsset} sampleSize={data!.sample_size} visibleCount={visibleHistory.length} windowLabel={selectedWindowLabel} regimeLabel={selectedRegimeLabel} regimeCounts={selectedAssetSummary?.regime_counts ?? []} status={data!.status} unavailableReason={unavailableReason} />
              </div>
              {isDetailLoading ? (
                <div className="finance-panel flex items-center gap-2 p-3 text-[length:var(--type-caption)] text-[var(--fg-4)]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--brand)]" />
                  <span>正在加载策略详情...</span>
                </div>
              ) : null}
            </>
          )}
        </section>
      ) : null}

      {activeView === "evaluation" ? (
        <section className="strategy-tab-panel" aria-label="表现评估">
          {selectedAsset === "XAUUSD" ? (
            <>
              <IntradayLedgerReview
                defaultDay={intradayPlan.data?.strategy_day}
                latestBatchId={intradayPlan.data?.current_batch?.batch_id}
                mode="performance"
              />
              <IntradayDisclosure
                title="旧版影子评估归档"
                subtitle="旧版日度策略影子验证与历史质量阻断样本（仅作历史核查）"
                badge="历史只读"
              >
                <div className="intraday-legacy-stack">
                  <LegacyStrategyIdentityNotice />
                  <StrategyEvaluationScopeNotice
                    evaluationDate={shadowEvaluation.data?.trade_date}
                    currentStrategyDate={data?.hero.trade_date ?? data?.trade_date ?? null}
                  />
                  <ShadowEvaluationPanel data={shadowEvaluation.data} isLoading={shadowEvaluation.isLoading} isUnavailable={shadowEvaluation.isUnavailable} error={shadowEvaluation.error} />
                  <ShadowEvaluationHistoryPanel data={shadowEvaluationHistory.data} isLoading={shadowEvaluationHistory.isLoading} isUnavailable={shadowEvaluationHistory.isUnavailable} error={shadowEvaluationHistory.error} />
                </div>
              </IntradayDisclosure>
            </>
          ) : (
            <>
              <StrategyEvaluationScopeNotice
                evaluationDate={shadowEvaluation.data?.trade_date}
                currentStrategyDate={data?.hero.trade_date ?? data?.trade_date ?? null}
              />
              <ShadowEvaluationPanel data={shadowEvaluation.data} isLoading={shadowEvaluation.isLoading} isUnavailable={shadowEvaluation.isUnavailable} error={shadowEvaluation.error} />
              <ShadowEvaluationHistoryPanel data={shadowEvaluationHistory.data} isLoading={shadowEvaluationHistory.isLoading} isUnavailable={shadowEvaluationHistory.isUnavailable} error={shadowEvaluationHistory.error} />
            </>
          )}
        </section>
      ) : null}

      {activeView === "evidence" ? (
        <section className="strategy-tab-panel" aria-label="数据证据">
          <ResultIdentityBar
            identity={liveStrategy.data?.result_identity}
            subjectLabel="策略所用正式结果"
            baselineLabel="当前有效黄金日结基线"
          />
          {liveStrategy.data ? (
            <LiveStrategyTrustNotice
              trustState={liveStrategyTrustState}
              error={liveStrategy.error}
              lastResultAt={liveStrategy.data.updated_at}
              dataGateBlocked={liveStrategyDataGateBlocked}
            />
          ) : null}
          <LiveStrategyDiagnostics data={liveStrategy.data} />
          {!isDetailLoading && !detailError ? <StrategyDataTraceSection data={data!} isTraceLoading={isTraceLoading} traceError={traceError} /> : null}
        </section>
      ) : null}
    </FAPageScaffold>
  );
}

export default StrategyPage;
