import { CircleAlert, CircleCheck, CircleDashed } from "lucide-react";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import { AnalysisChartFrame } from "@/components/charts/AnalysisChart";
import { hasVerifiedGoldBaseline, type LiveStrategyResponse, type LiveStrategySetup } from "@/types/live-strategy";
import type { LiveStrategyQualification } from "./liveStrategyTrust";
import { strategyEvidenceLabel } from "./strategyDisplayLabels";

interface StrategyConditionMatrixProps {
  data: LiveStrategyResponse;
  qualification: LiveStrategyQualification;
  blocked: boolean;
  reviewOnly: boolean;
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return "未提供";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

function formatNumber(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—";
}

function setupFor(data: LiveStrategyResponse): LiveStrategySetup | null {
  if (data.active_scenario !== "long" && data.active_scenario !== "short") return null;
  return data.setups.find((setup) => setup.direction === data.active_scenario) ?? null;
}

function reasonText(value: string): { label: string; technical: string | null } {
  const labels: Record<string, string> = {
    canonical_5m_price_event_matches_direction: "5分钟价格事件与方向一致",
    two_canonical_5m_closes_and_completed_15m_close_for_accepted_break: "两个5分钟收盘与完整15分钟收盘已提供",
    fresh_canonical_5m_required: "等待新的现货行情观测",
    confirmed_price_event_required: "等待关键位价格事件确认",
    verified_gold_direction_required: "等待已核验的黄金日结方向",
    risk_reward_insufficient: "风险收益参数不足",
    targets_unavailable: "目标位未提供",
  };
  if (labels[value]) return { label: labels[value], technical: null };
  if (/[\u3400-\u9fff]/.test(value)) return { label: value, technical: null };
  return { label: "条件说明待核验", technical: value };
}

function stateMeta(ready: boolean, blocked: boolean): { label: string; tone: FAStatusTone } {
  if (blocked) return { label: "当前不可核验", tone: "dim" };
  return ready ? { label: "已确认", tone: "up" } : { label: "待满足", tone: "warn" };
}

function BooleanState({ ready, blocked }: { ready: boolean; blocked: boolean }) {
  const meta = stateMeta(ready, blocked);
  return <FAStatusPill tone={meta.tone} dot={false}>{meta.label}</FAStatusPill>;
}

export function StrategyConditionMatrix({ data, qualification, blocked, reviewOnly }: StrategyConditionMatrixProps) {
  const setup = setupFor(data);
  const goldAuthorityReady = hasVerifiedGoldBaseline(data.data_quality.gold_baseline);
  const confirmation = data.market_state.confirmation_15m;
  const qualityCutoff = typeof data.data_quality.effective_strategy_as_of === "string" ? data.data_quality.effective_strategy_as_of : null;
  const researchCutoff = qualityCutoff ?? data.result_identity?.effective_baseline?.decision_as_of;
  const quoteTime = data.live_market.timestamps.quote_cache ?? data.live_market.timestamps.canonical_closed_at ?? data.live_market.timestamps.canonical;
  const conditionItems = setup ? [...setup.trigger_conditions, ...setup.confirmation_conditions] : data.no_trade.waiting_conditions;
  const qualificationLabel = blocked ? (reviewOnly ? "上次结果 · 仅供复盘" : "当前资格暂停") : qualification.displayStatus === "TRIGGERED" ? "条件已触发" : "等待条件核验";
  const updateReason = data.update_reason.message ? strategyEvidenceLabel(data.update_reason.message) : null;
  const readableUpdate = updateReason?.startsWith("中文说明缺口") ? "更新原因待核验，原始说明见依据详情。" : updateReason;
  const researchBasisValue = blocked
    ? `上次结果：${goldAuthorityReady ? "已核验" : "待核验"}`
    : goldAuthorityReady ? "已核验" : "待核验";
  const confirmationValue = confirmation
    ? confirmation.confirmed ? `已确认 · ${formatNumber(confirmation.close)}` : "15m待确认"
    : "缺少独立条件";
  const evidence15m = confirmation ? (confirmation.confirmed ? "已核验" : "15m待确认") : "缺少独立条件";

  return (
    <AnalysisChartFrame
      className="strategy-condition-matrix"
      title="条件与资格"
      subtitle="策略有效性 · XAUUSD"
      status={<FAStatusPill tone={blocked ? "down" : "info"}>{qualificationLabel}</FAStatusPill>}
      summary={qualification.reason ?? "条件状态来自策略结果；文本条件作为待核验依据展示。"}
      source="实时策略数据"
      observedAt={<>行情时间 {formatTimestamp(quoteTime)}</>}
    >
      <div className="strategy-condition-rows">
        <div className="strategy-condition-row strategy-condition-row--primary">
          <div><span>行情数据</span><strong>{blocked ? `上次结果：${data.status === "available" ? "返回可用" : data.status === "partial" ? "部分可用" : "不可用"}` : data.status === "available" ? "返回可用" : data.status === "partial" ? "部分可用" : "不可用"}</strong></div>
          <BooleanState ready={data.status === "available" && data.feasibility.data_ready} blocked={blocked} />
        </div>
        <div className="strategy-condition-row strategy-condition-row--primary">
          <div><span>研究依据</span><strong>{researchBasisValue}</strong></div>
          <BooleanState ready={goldAuthorityReady} blocked={blocked} />
        </div>
        <div className="strategy-condition-row">
          <div><span>关键位条件</span><strong>{blocked ? "保留上次结构位" : data.feasibility.level_ready ? "关键位已就绪" : "等待可核验结构位"}</strong></div>
          <BooleanState ready={data.feasibility.level_ready} blocked={blocked} />
        </div>
        <div className="strategy-condition-row">
          <div><span>15m 确认</span><strong>{blocked ? `上次结果：${confirmationValue}` : confirmationValue}</strong></div>
          {confirmation ? <BooleanState ready={confirmation.confirmed === true} blocked={blocked} /> : <FAStatusPill tone="dim" dot={false}>未提供</FAStatusPill>}
        </div>
        <div className="strategy-condition-row">
          <div><span>风险 / 策略有效性</span><strong>{blocked ? `上次结果：${setup ? (setup.gate.passed ? "方案条件已满足" : "方案条件未满足") : "暂无方向方案"}` : setup ? (setup.gate.passed ? "方案条件已满足" : "方案条件未满足") : "暂无方向方案"}</strong></div>
          <BooleanState ready={setup?.gate.passed === true && data.feasibility.risk_ready && data.feasibility.rr_ready} blocked={blocked} />
        </div>
      </div>
      <div className="strategy-evidence-periods" aria-label="证据周期">
        <span>15m 执行 <b>{evidence15m}</b></span>
        <span>1h 过滤 <b>缺少独立条件</b></span>
        <span>4h 过滤 <b>缺少独立条件</b></span>
      </div>
      <details className="strategy-condition-disclosure">
      <summary>条件文本与策略身份 · {conditionItems.length} 项待核验依据</summary>
      <div className="strategy-condition-detail">
        <div className="strategy-condition-detail-heading"><span>条件文本</span><small>文本没有逐项布尔值，不自动打勾</small></div>
        {conditionItems.length > 0 ? <ul>{conditionItems.map((item, index) => {
          const reason = reasonText(item);
          return <li key={`${item}-${index}`} title={reason.technical ? `技术值：${reason.technical}` : undefined}><CircleDashed size={14} aria-hidden="true" />{reason.label}</li>;
        })}</ul> : <p>暂无触发或等待条件。</p>}
      </div>
      <dl className="strategy-condition-identity">
        <div><dt>研究依据</dt><dd>正式日结基线 G · {goldAuthorityReady ? "已核验" : "待核验"}</dd></div>
        <div><dt>行情时间</dt><dd>{formatTimestamp(quoteTime)}</dd></div>
        <div><dt>研究截止</dt><dd>{formatTimestamp(researchCutoff)}</dd></div>
        <div><dt>数据契约</dt><dd>live_strategy.v1</dd></div>
        <div><dt>策略 ID</dt><dd>{data.strategy_id ?? "未提供"}</dd></div>
        <div><dt>规则版本</dt><dd>{data.strategy_version ?? "未提供"}</dd></div>
      </dl>
      <div className="strategy-condition-footnote">
        <span>{!blocked && data.feasibility.execution_ready ? <CircleCheck size={14} aria-hidden="true" /> : <CircleAlert size={14} aria-hidden="true" />}</span>
        <p title={data.update_reason.message ?? undefined}>{blocked ? "当前资格已降级；保留身份、时间和依据字段，等待新的有效读模型。" : readableUpdate ?? "本次更新原因待核验。"}</p>
      </div>
      </details>
    </AnalysisChartFrame>
  );
}
