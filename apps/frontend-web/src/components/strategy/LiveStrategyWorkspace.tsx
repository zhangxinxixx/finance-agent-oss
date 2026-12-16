import { readableWarning } from "@/lib/researchReading";
import type { ReactNode } from "react";
import {
  Activity,
  AlertTriangle,
  Clock3,
  Database,
  RefreshCw,
  ShieldCheck,
  Target,
} from "lucide-react";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { readingErrorMessage } from "@/components/reading/readingFormat";
import {
  hasVerifiedGoldBaseline,
  type LiveStrategyGoldBaseline,
  type LiveStrategyResponse,
  type LiveStrategySetup,
  type LiveStrategyStatus,
} from "@/types/live-strategy";
import {
  getLiveStrategyQualification,
  getLiveStrategyTrustState,
  isLiveStrategyMarketUsable,
  isLiveStrategyFresh,
  isLiveStrategyCurrent,
  liveStrategyTrustLabel,
  liveStrategyTrustMessage,
  type LiveStrategyTrustState,
} from "./liveStrategyTrust";
import { LiveStrategyQualificationNotice, LiveStrategyScenarios } from "./LiveStrategyScenarios";
import { StrategyConditionMatrix } from "./StrategyConditionMatrix";
import { StrategyLevelMap } from "./StrategyLevelMap";
import {
  isPaAnalysisReadable,
  StrategyPaFootnote,
  StrategyPaPendingStrip,
  StrategyPaRegimeSwitches,
  StrategyPaStructureOverview,
  StrategyPaZoneMap,
} from "./StrategyPaAnalysis";
import {
  liveMarketStatusLabel,
  liveStrategyScenarioStatusLabel,
  preserveStrategyItems,
  strategyAssetLabel,
  strategyEvidenceLabel,
  strategyTimestampLabel,
  strategyValueLabel,
} from "./strategyDisplayLabels";

interface LiveStrategyWorkspaceProps {
  data: LiveStrategyResponse | null;
  isLoading: boolean;
  error: Error | null;
  tradeDate: string | null;
  dailyUpdatedAt: string | null | undefined;
  onRefresh: () => void;
  onUpdateAnalysis?: () => void;
  analysisBusy?: boolean;
  analysisMessage?: string;
  now?: number;
  refreshMs?: number;
  viewTabs?: ReactNode;
  identitySummary?: ReactNode;
}

const feasibilityFields = [
  ["data_ready", "数据就绪"],
  ["level_ready", "关键位就绪"],
  ["trigger_ready", "触发条件"],
  ["risk_ready", "风险参数"],
  ["rr_ready", "风险收益比"],
  ["execution_ready", "执行条件"],
] as const;

const decisionCopy: Record<LiveStrategyStatus, { title: string; action: string }> = {
  SUSPENDED_DATA: { title: "当前不可执行", action: "等待行情和确认数据恢复，不使用旧价格形成新判断。" },
  TRIGGERED: { title: "场景已经触发", action: "核对入场区、失效位和风险收益比，再确认参考条件。" },
  ARMED: { title: "条件接近就绪", action: "等待最后的价格事件与周期确认，不提前执行。" },
  WATCHING: { title: "观察关键位", action: "重点跟踪最近关键位的接近、突破或收回事件。" },
  WAITING: { title: "暂无有效触发", action: "保持观望，等待后端给出完整触发与风险参数。" },
};

const reasonLabels: Record<string, string> = {
  canonical_candle_stale: "现货黄金 5 分钟行情窗口已过期",
  canonical_candle_window_gap: "现货黄金 5 分钟行情窗口缺失、过期或时间戳不在允许窗口",
  quote_cache_stale: "实时报价缓存已过期",
  cme_unavailable: "芝商所期权结构数据不可用",
  cme_quality_not_final: "芝商所数据尚未达到最终质量状态",
  baseline_options_trade_date_mismatch: "期权基线日期与当前策略不一致",
  option_key_levels_coordinate_mismatch: "黄金期货结构位未验证基差，不与现货黄金价格计算距离",
  option_key_levels_unavailable: "黄金期权关键位数据不可用",
  reference_level_unavailable: "参考关键位不可用",
  risk_reward_insufficient: "风险收益比参数不足",
  execution_intentionally_not_supported: "当前后端未提供执行条件支持",
  fresh_canonical_5m_required: "等待新的现货黄金 5 分钟行情观测",
  confirmed_price_event_required: "等待关键位价格事件确认",
  blocked_data: "数据完整性条件 未通过",
  canonical_xauusd_5m_unavailable_or_stale: "等待新的现货黄金 5 分钟行情观测",
  no_directional_price_event: "等待关键位价格事件确认",
  gold_direction_authority_unavailable: "等待已核验的黄金日结方向",
  gold_daily_close_prebootstrap_hold: "尚无可用黄金日结基线（首个有效日结尚未建立）",
  gold_direction_authority_invalid: "黄金日结方向基线校验未通过",
  gold_strategy_status_not_directional: "黄金日结未给出可用方向",
};

const updateMessageLabels: Record<string, string> = {
  canonical_candle_stale: "现货黄金 5 分钟行情窗口缺失、过期或时间戳无效。",
  canonical_candle_window_gap: "现货黄金 5 分钟行情窗口缺失、过期或时间戳不在允许窗口；当前不能核验触发条件。",
  outside_approach_range: "当前价格距离最近关键位较远，尚未进入确定性观察区间。",
  gold_daily_close_prebootstrap_hold: "尚未形成可核验的黄金日结方向；5分钟和15分钟仅保留监控，不生成方向性策略。",
  gold_direction_authority_invalid: "黄金日结方向基线校验未通过；5分钟和15分钟不生成方向性策略。",
  gold_strategy_status_not_directional: "黄金日结未给出可用方向；5分钟和15分钟不生成方向性策略。",
};

function formatNumber(value: number | null | undefined, digits = 2) {
  return value === null || value === undefined || !Number.isFinite(value)
    ? "—"
    : value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function formatPercent(value: number | null | undefined) {
  return value === null || value === undefined ? "—" : `${value.toFixed(2)}%`;
}

function formatTimestamp(value: string | null | undefined) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

function liveStatusTone(status: LiveStrategyStatus): FAStatusTone {
  if (status === "SUSPENDED_DATA") return "down";
  if (status === "TRIGGERED") return "up";
  if (status === "ARMED") return "warn";
  if (status === "WATCHING") return "info";
  return "neutral";
}

function availabilityTone(status: LiveStrategyResponse["status"]): FAStatusTone {
  if (status === "available") return "up";
  if (status === "partial") return "warn";
  return "down";
}

function reasonFor(data: LiveStrategyResponse, key: string, ready: boolean) {
  if (ready) return "已核验";
  const reasons = data.feasibility.reasons[key] ?? [];
  return reasons.length > 0 ? reasons.map(readableReason).join("；") : "缺少独立原因说明";
}

function readableReason(reason: string) {
  const translated = reasonLabels[reason] ?? strategyEvidenceLabel(reason) ?? readableWarning(reason);
  return translated.startsWith("中文说明缺口") ? "条件说明待核验" : translated;
}

function technicalReasonTitle(reason: string) {
  const translated = strategyEvidenceLabel(reason);
  return translated.startsWith("中文说明缺口") ? `技术值：${reason}` : undefined;
}

function goldBaselineLabel(baseline: LiveStrategyGoldBaseline) {
  if (hasVerifiedGoldBaseline(baseline) && baseline.direction === "long") return baseline.gold_head_held ? "沿用已核验多头" : "已核验多头";
  if (hasVerifiedGoldBaseline(baseline) && baseline.direction === "short") return baseline.gold_head_held ? "沿用已核验空头" : "已核验空头";
  if (baseline.status === "invalid") return "日结基线无效";
  return "日结方向待建立";
}

function liveStatusLabel(status: LiveStrategyStatus, reviewOnly = false) {
  const labels: Record<LiveStrategyStatus, string> = {
    SUSPENDED_DATA: "数据暂停",
    TRIGGERED: "已触发",
    ARMED: "待确认",
    WATCHING: "观察中",
    WAITING: "等待中",
  };
  return reviewOnly && status === "SUSPENDED_DATA" ? "当前核验暂停" : labels[status];
}

function availabilityLabel(status: LiveStrategyResponse["status"]) {
  return status === "available" ? "数据可用" : status === "partial" ? "部分可用" : "数据不可用";
}

function strategyLabel(value: string | null | undefined) {
  return strategyValueLabel(value).label;
}

function dedupeReasons(reasons: string[]) {
  const familyFor = (reason: string) => {
    if (["fresh_canonical_5m_required", "canonical_xauusd_5m_unavailable_or_stale"].includes(reason)) return "fresh_5m";
    if (["confirmed_price_event_required", "no_directional_price_event"].includes(reason)) return "price_event";
    return reason;
  };
  const seen = new Set<string>();
  return reasons.filter((reason) => {
    const family = familyFor(reason);
    if (seen.has(family)) return false;
    seen.add(family);
    return true;
  });
}

function formatSigned(value: number | null | undefined, digits = 0) {
  if (value === null || value === undefined) return "—";
  const formatted = formatNumber(Math.abs(value), digits);
  return value > 0 ? `+${formatted}` : value < 0 ? `-${formatted}` : formatted;
}

function StrategyMainChart({ data, blocked, reviewOnly }: { data: LiveStrategyResponse; blocked: boolean; reviewOnly: boolean }) {
  return <StrategyLevelMap data={data} blocked={blocked} reviewOnly={reviewOnly} />;
}

function StrategyCurrentConditions({
  data,
  qualification,
  blocked,
  reviewOnly,
}: {
  data: LiveStrategyResponse;
  qualification: ReturnType<typeof getLiveStrategyQualification>;
  blocked: boolean;
  reviewOnly: boolean;
}) {
  return <StrategyConditionMatrix data={data} qualification={qualification} blocked={blocked} reviewOnly={reviewOnly} />;
}

function LiveStrategyUnavailable({ isLoading, error }: Pick<LiveStrategyWorkspaceProps, "isLoading" | "error">) {
  return (
    <section className="live-strategy-unavailable" aria-live="polite">
      <AlertTriangle size={16} aria-hidden="true" />
      <div>
        <strong>当前策略{isLoading ? "加载中" : "不可用"}</strong>
        <p>{isLoading ? "正在读取最新策略状态。" : readingErrorMessage(error, "后端未返回实时策略；页面不会使用旧数据补造判断。")}</p>
      </div>
    </section>
  );
}

export function LiveStrategyTrustNotice({
  trustState,
  error,
  lastResultAt,
  dataGateBlocked = false,
}: {
  trustState: LiveStrategyTrustState;
  error: Error | null;
  lastResultAt: string | null | undefined;
  dataGateBlocked?: boolean;
}) {
  if (isLiveStrategyCurrent(trustState) && !dataGateBlocked) return null;
  const requestBlocked = !isLiveStrategyCurrent(trustState);
  return (
    <div className="live-strategy-quality" role="status" aria-live="polite">
      <AlertTriangle size={16} aria-hidden="true" />
      <div>
        <strong>{requestBlocked ? liveStrategyTrustLabel(trustState) : "当前行情不可核验"}</strong>
        <p>{requestBlocked
          ? `${liveStrategyTrustMessage(trustState)} 上次结果更新时间：${formatTimestamp(lastResultAt)}。`
          : "后端行情完整性门禁未通过；保留后端原始策略状态供复盘，不把它当作当前触发或执行判断。"}</p>
        {error ? <p>请求状态：{readingErrorMessage(error, "请求失败，当前条件无法核验。")} </p> : null}
      </div>
    </div>
  );
}

function CompactRiskStrip({
  data,
  trustState,
  error,
}: {
  data: LiveStrategyResponse;
  trustState: LiveStrategyTrustState;
  error: Error | null;
}) {
  const trustIssue = trustState === "refreshing"
    ? "live_strategy_refreshing"
    : trustState === "unavailable"
      ? "live_strategy_refresh_failed"
      : null;
  const availabilityIssue = data.status === "partial"
    ? "live_strategy_partial"
    : data.status === "unavailable"
      ? "live_strategy_unavailable"
      : null;
  // Reason identity comes from the original code. Untranslated reasons may
  // share a display label without describing the same risk.
  const issues = Array.from(new Set([
    ...(trustIssue ? [trustIssue] : []),
    ...(availabilityIssue ? [availabilityIssue] : []),
    ...data.data_quality.warnings,
    ...data.no_trade.reasons,
  ].filter(Boolean)));
  const recovery = Array.from(new Set([
    ...data.no_trade.waiting_conditions,
    ...(data.feasibility.reasons.data_ready ?? []),
    ...(data.feasibility.reasons.trigger_ready ?? []),
  ].filter((reason) => reason && !issues.includes(reason))));

  const issueLabel = (reason: string) => {
    if (reason === "live_strategy_refreshing") return "正在刷新，当前条件无法核验";
    if (reason === "live_strategy_refresh_failed") return error
      ? `刷新失败：${readingErrorMessage(error, "当前条件无法核验")}`
      : "刷新失败，当前条件无法核验";
    if (reason === "live_strategy_partial") return "当前只拿到部分数据，条件无法完整核验";
    if (reason === "live_strategy_unavailable") return "当前没有可用数据，条件无法核验";
    return readableReason(reason);
  };

  const issueEntries = issues.map((reason) => ({ reason, label: issueLabel(reason) }));
  const recoveryEntries = recovery.map((reason) => ({ reason, label: readableReason(reason) }));

  return (
    <section className="live-strategy-risk-strip" aria-label="数据风险与恢复条件">
      <div className="live-strategy-risk-title">
        <AlertTriangle size={16} aria-hidden="true" />
        <div>
          <span>当前风险约束</span>
          <div className="flex flex-wrap gap-x-2 gap-y-1 text-[length:var(--type-body-sm)] font-semibold leading-[var(--lh-body-sm)] text-[var(--fa-text-body)]">
            {issueEntries.length > 0 ? issueEntries.map(({ reason, label }, index) => <span key={reason} data-reason={reason} title={technicalReasonTitle(reason)}>{index + 1}. {label}</span>) : <span>阻断原因待核验</span>}
          </div>
        </div>
      </div>
      <div className="live-strategy-recovery-list">
        <span>恢复后自动重评</span>
        {(recoveryEntries.length > 0 ? recoveryEntries : [{ reason: "default", label: "等待完整数据恢复" }]).map(({ reason, label }, index) => (
          <b key={reason} data-recovery-reason={reason} title={technicalReasonTitle(reason)}><ShieldCheck size={13} aria-hidden="true" />{index + 1}. {label}</b>
        ))}
      </div>
    </section>
  );
}

function ActiveSetupSummary({ data }: { data: LiveStrategyResponse }) {
  const setup: LiveStrategySetup | undefined = data.setups.find((item) => item.direction === data.active_scenario);
  if (!setup || data.active_scenario === "no_trade") {
    const waitingConditions = dedupeReasons([
      ...preserveStrategyItems(data.no_trade.waiting_conditions),
      ...preserveStrategyItems(data.no_trade.reasons),
    ]);
    return (
      <section className="live-strategy-active-plan">
        <div><span>当前场景</span><strong>观望 / 未激活</strong></div>
        <div><span>观望区间</span><strong className="fa-num">{data.no_trade.range ? `${formatNumber(data.no_trade.range[0])} – ${formatNumber(data.no_trade.range[1])}` : "—"}</strong></div>
        <p><b>等待 / 不交易条件：</b>{waitingConditions.length > 0 ? waitingConditions.map(readableReason).join("；") : "等待可执行场景。"}</p>
      </section>
    );
  }
  const firstTarget = setup.targets.find((target) => target.price !== null && target.price !== undefined);
  const conditions = dedupeReasons([
    ...preserveStrategyItems(setup.trigger_conditions),
    ...preserveStrategyItems(setup.confirmation_conditions),
  ]);
  const setupStatus = liveStrategyScenarioStatusLabel(setup.status);
  return (
    <section className="live-strategy-active-plan">
      <div><span>当前场景</span><strong>{setup.direction === "long" ? "多头" : "空头"} · {setupStatus.label}</strong></div>
      <div><span>入场区</span><strong className="fa-num">{setup.entry_zone ? `${formatNumber(setup.entry_zone[0])} – ${formatNumber(setup.entry_zone[1])}` : "—"}</strong></div>
      <div><span>失效 / 第一目标</span><strong className="fa-num">{formatNumber(setup.invalidation_level)} / {formatNumber(firstTarget?.price)}</strong></div>
      <p><b>触发 / 确认条件：</b>{conditions.length > 0 ? conditions.map(readableReason).join("；") : "暂无触发条件。"}</p>
    </section>
  );
}

function Diagnostics({ data }: { data: LiveStrategyResponse }) {
  const event = data.market_state.latest_price_event;
  const confirmation15m = data.market_state.confirmation_15m;
  const timestamps = Object.entries(data.live_market.timestamps);
  const reasonCode = data.update_reason.reason_code;
  return (
    <div className="live-strategy-diagnostics-body">
      <section>
        <h3><Target size={14} aria-hidden="true" />策略标识</h3>
        <div className="live-strategy-diagnostic-grid">
          <div><span>正式基线</span><b>{data.baseline_strategy_id ?? data.baseline.strategy_card_id ? "已绑定" : "未提供"}</b></div>
          <div><span>当前结果</span><b>{data.strategy_id ? "已绑定" : "未提供"}</b></div>
          <div><span>规则版本</span><b>{data.strategy_version ?? data.baseline.version ? "已提供" : "未提供"}</b></div>
          <div><span>更新原因</span><b title={reasonCode ? technicalReasonTitle(reasonCode) : undefined}>{reasonCode ? readableReason(reasonCode) : "后端未提供"}</b></div>
        </div>
        <div className="mt-2"><EvidenceRecordActions label="策略技术追踪记录" record={{ baseline_strategy_id: data.baseline_strategy_id ?? data.baseline.strategy_card_id, strategy_id: data.strategy_id, strategy_version: data.strategy_version ?? data.baseline.version, update_reason: reasonCode }} /></div>
      </section>
      <section>
        <h3><Activity size={14} aria-hidden="true" />价格事件证据</h3>
        <div className="live-strategy-diagnostic-grid">
          <div><span>事件价格 / 时间</span><b className="fa-num">{formatNumber(event?.price)} / {formatTimestamp(event?.detected_at)}</b></div>
          <div><span>5分钟收盘价</span><b className="fa-num">{event?.confirmation.five_minute_closes.map((value) => formatNumber(value)).join(" / ") || "—"}</b></div>
          <div><span>15分钟收盘价</span><b className="fa-num">{formatNumber(confirmation15m?.close ?? event?.confirmation.fifteen_minute_close)}</b></div>
          <div><span>关键位事件</span><b>{data.market_state.level_event ?? "—"}</b></div>
        </div>
      </section>
      <section className="live-strategy-diagnostic-wide">
        <h3><Database size={14} aria-hidden="true" />完整可行性门禁</h3>
        <div className="live-strategy-feasibility-grid">
          {feasibilityFields.map(([key, label]) => {
            const ready = data.feasibility[key];
            return <div className="live-strategy-feasibility-item" key={key}><div><strong>{label}</strong><FAStatusPill tone={ready ? "up" : "dim"} dot={false}>{ready ? "就绪" : "未就绪"}</FAStatusPill></div><p>{reasonFor(data, key, ready)}</p></div>;
          })}
        </div>
      </section>
      <section className="live-strategy-diagnostic-wide">
        <h3><Clock3 size={14} aria-hidden="true" />数据时间戳</h3>
        <div className="live-strategy-timestamp-list">
          {timestamps.length > 0 ? timestamps.map(([label, value]) => <span key={label}>{strategyTimestampLabel(label)} <b className="fa-num">{formatTimestamp(value)}</b></span>) : <span>后端未提供数据时间戳</span>}
        </div>
      </section>
    </div>
  );
}

export function LiveStrategyDiagnostics({ data }: { data: LiveStrategyResponse | null }) {
  if (!data) {
    return <div className="finance-panel p-3 text-[length:var(--type-body-sm)] text-[var(--fg-4)]">实时策略诊断数据不可用。</div>;
  }
  return (
    <section className="live-strategy-diagnostics-view" aria-label="实时策略技术诊断">
      <header><span className="fa-eyebrow">技术诊断</span><h2>实时策略技术诊断</h2></header>
      <Diagnostics data={data} />
    </section>
  );
}

export function LiveStrategyWorkspace({
  data,
  isLoading,
  error,
  tradeDate,
  dailyUpdatedAt,
  onRefresh,
  onUpdateAnalysis,
  analysisBusy = false,
  analysisMessage,
  now = Date.now(),
  refreshMs = 30_000,
  viewTabs,
  identitySummary,
}: LiveStrategyWorkspaceProps) {
  if (!data) {
    return (
      <section className="live-strategy-workspace live-strategy-workspace--focused" aria-label="现货黄金当前策略">
        <header className="live-strategy-focus-header">
          <div>
            <div className="live-strategy-focus-status">
              <h1>{isLoading ? "正在读取策略与研究依据" : "当前策略数据不可用"}</h1>
              <span className="strategy-asset-tag">XAUUSD</span>
              <FAStatusPill tone={isLoading ? "info" : "down"}>{isLoading ? "读取中" : "无法核验"}</FAStatusPill>
            </div>
            <p>保留数据来源和有效性边界；没有有效读模型时不补造图表、触发或风险条件。</p>
          </div>
          <div className="live-strategy-focus-time">
            <span>每 {Math.round(refreshMs / 1000)} 秒轻量读取</span>
            <div className="workbench-strategy-actions">
              <button type="button" onClick={onRefresh} disabled={isLoading}>
                <RefreshCw size={13} aria-hidden="true" />{isLoading ? "读取中…" : "重新读取已入库结果"}
              </button>
              {onUpdateAnalysis ? (
                <button type="button" className="is-primary" onClick={onUpdateAnalysis} disabled={analysisBusy}>
                  <RefreshCw size={13} aria-hidden="true" />{analysisBusy ? "分析进行中…" : "更新数据并分析"}
                </button>
              ) : null}
            </div>
          </div>
        </header>
        {viewTabs}
        {!isLoading ? identitySummary : null}
        {analysisMessage ? <p className="workbench-strategy-analysis-status" role="status" aria-live="polite">{analysisMessage}</p> : null}
        <LiveStrategyUnavailable isLoading={isLoading} error={error} />
      </section>
    );
  }
  const level = data.market_state.nearest_level;
  const goldBaseline = data.data_quality.gold_baseline;
  const goldAuthorityReady = hasVerifiedGoldBaseline(goldBaseline);
  const trustState = getLiveStrategyTrustState({ isLoading, error });
  const qualification = getLiveStrategyQualification(data, trustState, goldAuthorityReady, now);
  const strategyStatus = qualification.displayStatus;
  const copy = decisionCopy[strategyStatus];
  const updateMessage = trustState !== "current"
    ? liveStrategyTrustMessage(trustState)
    : data.status !== "available" || !data.feasibility.data_ready || !isLiveStrategyMarketUsable(data.live_market)
      ? "后端行情完整性门禁未通过；当前不能核验触发或执行条件。"
      : !goldAuthorityReady
        ? updateMessageLabels[goldBaseline.reason_code ?? ""] ?? "黄金日结方向尚未通过核验；5分钟和15分钟仅保留监控，不生成方向性策略。"
        : updateMessageLabels[data.update_reason.reason_code ?? ""] ?? data.update_reason.message ?? "状态说明待核验。";
  const dataGateBlocked = data.status !== "available"
    || !data.feasibility.data_ready
    || !isLiveStrategyMarketUsable(data.live_market)
    || !isLiveStrategyFresh(data, now);
  const blocked = qualification.blocked || strategyStatus === "SUSPENDED_DATA" || dataGateBlocked || !goldAuthorityReady;
  const reviewOnly = trustState !== "current";
  const marketStatus = liveMarketStatusLabel(data.live_market.status);
  const gcReportOnly = data.cme_positioning.structure_summary.execution_scope === "gc_report_only"
    || data.cme_positioning.scenario_paths.some((path) => path.execution_scope === "gc_report_only");
  const nearestSpot = !gcReportOnly
    && level?.value !== null
    && level?.value !== undefined
    && (!level.coordinate_space || level.coordinate_space === "XAUUSD spot");
  const paAnalysis = data.pa_analysis ?? null;
  const paReadable = isPaAnalysisReadable(paAnalysis);
  const paSetupNotes = !blocked && paReadable && paAnalysis.status === "accepted" ? paAnalysis.setup_notes : undefined;

  return (
    <section className="live-strategy-workspace live-strategy-workspace--focused" aria-label="现货黄金当前策略">
      <header className="live-strategy-focus-header">
        <div>
          <div className="live-strategy-focus-status">
            <h1>{copy.title}</h1>
            <span className="strategy-asset-tag">{strategyAssetLabel(data.asset)} · {data.asset}</span>
            <FAStatusPill tone={liveStatusTone(strategyStatus)}>{liveStatusLabel(strategyStatus, reviewOnly || dataGateBlocked)}</FAStatusPill>
            <FAStatusPill tone={trustState !== "current" ? trustState === "refreshing" ? "warn" : "down" : dataGateBlocked ? "down" : availabilityTone(data.status)}>
              {trustState !== "current" ? liveStrategyTrustLabel(trustState) : dataGateBlocked ? "当前条件无法核验" : availabilityLabel(data.status)}
            </FAStatusPill>
          </div>
          <p>{readableWarning(updateMessage)}</p>
        </div>
        <div className="live-strategy-focus-time">
          <div className="strategy-masthead-meta">
            <span>日度 <b className="fa-num">{tradeDate ?? "—"}</b></span>
            {dailyUpdatedAt ? <span>日度读取 <b className="fa-num">{formatTimestamp(dailyUpdatedAt)}</b></span> : null}
            <span>策略读取 <b className="fa-num">{formatTimestamp(data.updated_at)}</b></span>
            <span>每 {Math.round(refreshMs / 1000)}s</span>
          </div>
          <div className="workbench-strategy-actions">
            <button type="button" onClick={onRefresh} disabled={isLoading}>
              <RefreshCw size={13} aria-hidden="true" />{isLoading ? "读取中…" : "刷新已入库结果"}
            </button>
            {onUpdateAnalysis ? (
              <button type="button" className="is-primary" onClick={onUpdateAnalysis} disabled={analysisBusy}>
                <RefreshCw size={13} aria-hidden="true" />{analysisBusy ? "分析进行中…" : "更新数据并分析"}
              </button>
            ) : null}
          </div>
        </div>
      </header>

      <div className="strategy-nav-bar">
        {viewTabs}
        {identitySummary}
      </div>

      {analysisMessage ? <p className="workbench-strategy-analysis-status" role="status" aria-live="polite">{analysisMessage}</p> : null}

      {qualification.blocked ? <LiveStrategyQualificationNotice qualification={qualification} recordedStatus={data.strategy_status} activeScenario={data.active_scenario} /> : null}

      <div className="strategy-kpi-rail" aria-label="当前核心行情与基线摘要">
        <div className="strategy-kpi-tile is-primary">
          <div className="strategy-kpi-top">
            <span>现货黄金</span>
            <span className="strategy-kpi-code">{data.asset}</span>
          </div>
          <div className="strategy-kpi-value">
            <strong className="fa-price-num">{formatNumber(data.live_market.price)}</strong>
            <span className="strategy-kpi-unit">USD/oz</span>
          </div>
          <small>{blocked || reviewOnly ? "当前不可核验 · 仅复盘" : data.live_market.change_pct !== null ? `变动 ${formatSigned(data.live_market.change_pct, 2)}%` : marketStatus.label}</small>
        </div>
        <div className="strategy-kpi-tile">
          <div className="strategy-kpi-top">
            <span>正式日结基线</span>
            <span className="strategy-kpi-code">G</span>
          </div>
          <strong>{goldBaselineLabel(goldBaseline)}</strong>
          <small>{goldAuthorityReady ? "日结方向已核验" : "未核验时不生成方向策略"}</small>
        </div>
        <div className="strategy-kpi-tile">
          <div className="strategy-kpi-top">
            <span>最近现货关键位</span>
            <span className="strategy-kpi-code">SPOT</span>
          </div>
          <strong className="fa-price-num">{nearestSpot ? formatNumber(level?.value) : "—"}</strong>
          <small>{nearestSpot ? `${strategyLabel(level?.role)} · 距离 ${formatPercent(level?.distance_pct)}` : gcReportOnly ? "期货结构位未与现货混算" : "暂未提供可核验现货位"}</small>
        </div>
        <div className="strategy-kpi-tile">
          <div className="strategy-kpi-top">
            <span>ATR(14) · 15m 确认</span>
            <span className="strategy-kpi-code">15M</span>
          </div>
          <strong className="fa-price-num">{formatNumber(data.market_state.atr14)}</strong>
          <small>{blocked || reviewOnly ? "当前不可核验 · 仅复盘" : data.market_state.confirmation_15m ? (data.market_state.confirmation_15m.confirmed ? "15m 已确认" : "15m 待确认") : "15m 确认未提供"}</small>
        </div>
      </div>

      {paReadable ? <StrategyPaStructureOverview analysis={paAnalysis} blocked={blocked} /> : null}

      <div className="workbench-strategy-primary-grid">
        <StrategyMainChart data={data} blocked={blocked} reviewOnly={reviewOnly} />
        <StrategyCurrentConditions data={data} qualification={qualification} blocked={blocked} reviewOnly={reviewOnly} />
      </div>

      {paReadable ? <StrategyPaZoneMap analysis={paAnalysis} blocked={blocked} /> : null}

      <LiveStrategyScenarios
        activeScenario={data.active_scenario}
        setups={data.setups}
        noTrade={data.no_trade}
        dataBlocked={blocked}
        strategyStatus={strategyStatus}
        qualification={qualification}
        paSetupNotes={paSetupNotes}
      />

      {blocked ? <CompactRiskStrip data={data} trustState={trustState} error={error} /> : <ActiveSetupSummary data={data} />}

      {paReadable ? (
        <>
          <StrategyPaRegimeSwitches analysis={paAnalysis} blocked={blocked} />
          <StrategyPaFootnote analysis={paAnalysis} />
        </>
      ) : (
        <StrategyPaPendingStrip analysis={paAnalysis} />
      )}

    </section>
  );
}
