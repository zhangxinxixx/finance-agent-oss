import { Link } from "react-router-dom";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { researchTime as beijingTime } from "./goldPresentation";
import { formatDateTime } from "@/lib/date";
import { getLiveStrategyQualification, getLiveStrategyTrustState } from "@/components/strategy/liveStrategyTrust";
import { strategyEvidenceLabel } from "@/components/strategy/strategyDisplayLabels";
import { hasVerifiedGoldBaseline, type LiveStrategyResponse, type LiveStrategyStatus } from "@/types/live-strategy";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { goldNumber } from "./GoldEvidenceMatrix";

const STATUS_LABELS: Record<LiveStrategyStatus, string> = {
  WAITING: "等待中", WATCHING: "观察中", ARMED: "待确认", TRIGGERED: "已触发", SUSPENDED_DATA: "数据暂停",
};

function readableStrategyReason(value: string | null | undefined, fallback: string): string {
  const label = strategyEvidenceLabel(value);
  return label && !label.startsWith("中文说明缺口") ? label : fallback;
}

function StrategyContent({ data, workspace, isLoading, error, now }: { data: LiveStrategyResponse; workspace: GoldWorkspace; isLoading: boolean; error: Error | null; now: number }) {
  const trustState = getLiveStrategyTrustState({ isLoading, error });
  const qualification = getLiveStrategyQualification(data, trustState, hasVerifiedGoldBaseline(data.data_quality.gold_baseline), now);
  const strategyResearchCutoff = typeof data.data_quality.effective_strategy_as_of === "string"
    ? data.data_quality.effective_strategy_as_of
    : data.result_identity?.effective_baseline?.decision_as_of ?? null;
  const integratedResearchCutoff = workspace.research.as_of;
  const setup = data.active_scenario === "long" || data.active_scenario === "short"
    ? data.setups.find(item => item.direction === data.active_scenario) ?? null
    : null;
  const waiting = data.no_trade.waiting_conditions[0] ?? data.no_trade.reasons[0] ?? data.feasibility.reasons.trigger?.[0];
  const condition = setup?.confirmation_conditions[0] ?? setup?.trigger_conditions[0] ?? waiting;
  const canShowRisk = !qualification.blocked;
  const invalidation = !canShowRisk ? "当前不可核验"
    : setup?.invalidation_level !== null && setup?.invalidation_level !== undefined ? `失效参考 ${setup.invalidation_level}`
      : setup?.gate.reasons[0] ?? data.no_trade.reasons[0];
  const actionText = readableStrategyReason(qualification.reason ?? data.update_reason.message, "当前动作待核验。");
  const conditionText = readableStrategyReason(condition, "未提供确认条件。");
  const invalidationText = readableStrategyReason(invalidation, "未提供失效条件。");
  const pathText = data.active_scenario === "no_trade"
    ? "暂不交易"
    : data.active_scenario
      ? qualification.blocked
        ? `历史路径：${data.active_scenario === "long" ? "做多" : "做空"}`
        : `当前路径：${data.active_scenario === "long" ? "做多" : "做空"}`
      : qualification.blocked ? "路径待核验" : "路径未提供";
  const firstTarget = setup?.targets.find(target => target.price !== null && target.price !== undefined);
  const targetText = canShowRisk && firstTarget?.price !== null && firstTarget?.price !== undefined ? `${firstTarget.label ?? "目标"} ${goldNumber(firstTarget.price)} USD/oz` : "—";
  const stopText = canShowRisk && setup?.stop_reference !== null && setup?.stop_reference !== undefined ? `${goldNumber(setup.stop_reference)} USD/oz` : "—";
  return <>
    <div className="workbench-strategy-summary__status">
      <FAStatusPill tone={qualification.blocked ? "warn" : "info"}>{qualification.blocked ? "当前条件无法核验" : STATUS_LABELS[qualification.displayStatus]}</FAStatusPill>
      <span className="fa-muted-text">{pathText}</span>
    </div>
    <div className="workbench-strategy-summary__rows">
      <div><span className="fa-label">当前动作</span><p className="fa-body-text">{actionText}</p></div>
      <div><span className="fa-label">等待确认</span><p className="fa-body-text">{conditionText}</p></div>
      <div><span className="fa-label">失效与风险</span><p className="fa-body-text">{invalidationText}</p></div>
      <div><span className="fa-label">止损 / 第一目标</span><p className="fa-body-text">{stopText} / {targetText}</p></div>
    </div>
    <ResearchDetails label="查看策略身份、行情与研究时点">
      <dl className="workbench-meta-list">
        <div><dt>策略身份</dt><dd>{data.strategy_id ?? "—"}</dd></div>
        <div><dt>规则版本</dt><dd>{data.strategy_version ?? data.baseline.version ?? "—"}</dd></div>
        <div><dt>行情观测</dt><dd>{beijingTime(data.live_market.timestamps.canonical)}</dd></div>
        <div><dt>策略研究截止</dt><dd>{beijingTime(strategyResearchCutoff)}</dd></div>
        <div><dt>综合研究截止</dt><dd>{beijingTime(integratedResearchCutoff)}</dd></div>
        <div><dt>策略读取时间</dt><dd>{formatDateTime(data.updated_at)}</dd></div>
      </dl>
      {data.data_quality.warnings.map((warning, index) => <p className="fa-body-text" key={index}>{readableStrategyReason(warning, "数据质量说明待核验。")}</p>)}
    </ResearchDetails>
  </>;
}

export function WorkbenchStrategySummary({ workspace, frozen, workspaceStale, live, isLoading, error, now, compact = false }: {
  workspace: GoldWorkspace;
  frozen: boolean;
  workspaceStale: boolean;
  live: LiveStrategyResponse | null;
  isLoading: boolean;
  error: Error | null;
  now: number;
  compact?: boolean;
}) {
  if (compact) {
    const qualification = live && !frozen
      ? getLiveStrategyQualification(live, getLiveStrategyTrustState({ isLoading, error }), hasVerifiedGoldBaseline(live.data_quality.gold_baseline), now)
      : null;
    const label = frozen ? '冻结研究' : qualification ? (qualification.blocked || workspaceStale ? '条件待核验' : STATUS_LABELS[qualification.displayStatus])
      : isLoading ? '读取中' : error ? '读取失败' : '暂无结果';
    return <p className="home-strategy-status">系统策略 <strong>{label}</strong><Link to="/strategy">策略详情</Link></p>;
  }
  const strategyResearchCutoff = typeof live?.data_quality.effective_strategy_as_of === "string"
    ? live.data_quality.effective_strategy_as_of
    : live?.result_identity?.effective_baseline?.decision_as_of ?? null;

  return <section className="workbench-strategy-summary fa-card" aria-label="当前实时策略摘要">
    <header className="workbench-section-heading">
      <h2 className="fa-section-title">XAUUSD 条件摘要</h2>
      <Link to="/strategy" className="fa-label">进入策略页 →</Link>
    </header>
    <div className="workbench-strategy-summary__body">
      {frozen ? <div className="workbench-state workbench-state--warning"><FAStatusPill tone="warn">冻结研究</FAStatusPill><p className="fa-body-text">当前工作台保留历史研究身份；实时策略资格不沿用到冻结快照。</p></div>
        : isLoading && !live ? <div className="workbench-state" role="status"><span className="workbench-skeleton" /><p className="fa-body-text">正在核对实时策略与行情资格…</p></div>
        : error && !live ? <div className="workbench-state workbench-state--error" role="alert"><FAStatusPill tone="warn">读取失败</FAStatusPill><p className="fa-body-text">实时策略暂不可用，请进入策略页重试。</p><Link to="/strategy" className="fa-label">打开策略页重试 →</Link></div>
        : live ? <>{workspaceStale || isLoading || error ? <div className="workbench-state workbench-state--warning"><FAStatusPill tone="warn">{isLoading ? "刷新中" : error ? "刷新失败" : "研究读数待核验"}</FAStatusPill><p className="fa-body-text">保留上次结果供复盘；当前资格按最新读取状态重新核验。</p></div> : null}<StrategyContent data={live} workspace={workspace} isLoading={isLoading} error={error} now={now} /></>
        : <div className="workbench-state"><FAStatusPill tone="warn">暂无策略结果</FAStatusPill><p className="fa-body-text">可核验策略资料暂缺，方向与胜率待核。</p></div>}
      <div className="workbench-strategy-summary__meta" aria-label="策略与研究身份时点">
        <span>行情观测：{beijingTime(live?.live_market.timestamps.canonical)}</span>
        <span>策略研究截止：{beijingTime(strategyResearchCutoff)}</span>
        <span>综合研究截止：{beijingTime(workspace.research.as_of)}</span>
      </div>
    </div>
    <footer className="workbench-card-footer">
      <span className="fa-faint-text">资格在策略页独立核验</span>
      <Link to="/strategy" className="fa-label">查看完整策略与情景 →</Link>
    </footer>
  </section>;
}
