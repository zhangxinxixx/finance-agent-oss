import { Ban, CheckCircle2, CircleAlert, ShieldAlert, Target } from "lucide-react";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import type { LiveStrategyNoTrade, LiveStrategySetup } from "@/types/live-strategy";
import type { PaSetupNote } from "@/types/strategy-pa-analysis";
import { liveStrategyScenarioStatusLabel, preserveStrategyItems, strategyEvidenceLabel } from "./strategyDisplayLabels";
import type { LiveStrategyQualification } from "./liveStrategyTrust";

interface LiveStrategyScenariosProps {
  activeScenario: "long" | "short" | "no_trade" | null;
  setups: LiveStrategySetup[];
  noTrade: LiveStrategyNoTrade;
  dataBlocked: boolean;
  strategyStatus: "WAITING" | "WATCHING" | "ARMED" | "TRIGGERED" | "SUSPENDED_DATA";
  qualification?: LiveStrategyQualification;
  /** Accepted LLM setup annotations; display-only and never change eligibility or order. */
  paSetupNotes?: PaSetupNote[];
}

export function LiveStrategyQualificationNotice({ qualification, recordedStatus, activeScenario }: {
  qualification: LiveStrategyQualification;
  recordedStatus: string;
  activeScenario: LiveStrategyScenariosProps["activeScenario"];
}) {
  if (!qualification.blocked) return null;
  const statusLabels: Record<string, string> = { TRIGGERED: "已触发", ARMED: "待确认", WATCHING: "观察中", WAITING: "等待中", SUSPENDED_DATA: "数据暂停" };
  const scenarioLabels = { long: "多头", short: "空头", no_trade: "不交易" };
  const keepsLastResult = /正在刷新|刷新失败/.test(qualification.reason ?? "");
  return (
    <div className="live-strategy-quality" role="status" aria-label="当前参考资格">
      <CircleAlert size={16} aria-hidden="true" />
      <div>
        <strong>当前：暂停参考</strong>
        <p>{qualification.reason}；响应当时：{statusLabels[recordedStatus] ?? "状态未知"}{activeScenario ? `；记录场景：${scenarioLabels[activeScenario]}` : ""}。{keepsLastResult ? "保留上次成功结果供复盘。" : "保留历史记录供复盘。"}</p>
      </div>
    </div>
  );
}

function formatNumber(value: number | null | undefined, digits = 2) {
  return value === null || value === undefined
    ? "—"
    : value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function formatRange(range: [number, number] | null) {
  return range ? `${formatNumber(range[0])} – ${formatNumber(range[1])}` : "—";
}

function levelRoleLabel(value: string | null | undefined): string {
  const labels: Record<string, string> = {
    primary_resistance: "主压力",
    secondary_resistance: "次级压力",
    primary_support: "主支撑",
    secondary_support: "次级支撑",
    gamma_flip: "伽马转换带",
    magnet_pin: "磁吸位",
    tail_protection: "尾部保护",
  };
  if (!value) return "关键位角色待核验";
  return labels[value] ?? "关键位角色待核验";
}

function scenarioTone(status: LiveStrategySetup["status"]): FAStatusTone {
  if (status === "triggered") return "up";
  if (status === "armed" || status === "blocked_rr") return "warn";
  if (status === "watching") return "info";
  return "dim";
}

function ListValue({ items, empty }: { items: string[]; empty: string }) {
  return items.length > 0 ? <ul>{items.map((item, index) => {
    const translated = strategyEvidenceLabel(item);
    const label = translated.startsWith("中文说明缺口") ? "条件说明待核验" : translated;
    return <li key={`${item}-${index}`} title={translated.startsWith("中文说明缺口") ? `技术值：${item}` : undefined}>{label}</li>;
  })}</ul> : <p>{empty}</p>;
}

const paPriorityLabels: Record<NonNullable<PaSetupNote["priority"]>, string> = {
  primary: "优先方案",
  secondary: "次选方案",
  counter_trend: "逆势参考",
};

const paKindLabels: Record<NonNullable<PaSetupNote["kind"]>, string> = {
  pullback: "回踩",
  breakout: "突破",
  reversal: "反转",
};

function formatPaNoteText(note: PaSetupNote): string | null {
  const parts: string[] = [];
  if (note.priority) parts.push(paPriorityLabels[note.priority]);
  if (note.kind) parts.push(paKindLabels[note.kind]);
  if (note.label) parts.push(note.label);
  return parts.length > 0 ? parts.join(" · ") : null;
}

function findPaNote(setup: LiveStrategySetup, notes?: PaSetupNote[]): PaSetupNote | null {
  if (!notes || notes.length === 0) return null;
  if (setup.setup_id) {
    const exact = notes.find((item) => item.setup_id === setup.setup_id);
    if (exact) return exact;
  }
  return notes.find((item) => !item.setup_id && item.direction === setup.direction) ?? null;
}

function SetupCard({ setup, activeScenario, dataBlocked, pauseReason, paNote }: { setup: LiveStrategySetup; activeScenario: LiveStrategyScenariosProps["activeScenario"]; dataBlocked: boolean; pauseReason?: string | null; paNote?: PaSetupNote | null }) {
  const isBlocked = dataBlocked || setup.status === "blocked_data";
  const status = isBlocked ? "blocked_data" : setup.status;
  const paNoteText = !isBlocked && paNote ? formatPaNoteText(paNote) : null;
  const targets = ["TP1", "TP2", "TP3"].map((label) => ({
    label,
    target: setup.targets.find((item) => item.label?.toUpperCase() === label) ?? null,
    riskReward: setup.risk_reward[label.toLowerCase() as keyof LiveStrategySetup["risk_reward"]],
  }));
  const targetLabel = (value: string) => value === "TP1" ? "目标1（TP1）" : value === "TP2" ? "目标2（TP2）" : "目标3（TP3）";
  const availableTargets = targets.filter(({ target, riskReward }) => target?.price !== null && target?.price !== undefined || riskReward !== null);
  const missingTargetLabels = targets.filter(({ target, riskReward }) =>
    (target?.price === null || target?.price === undefined) && riskReward === null).map(({ label }) => label);
  const hasTargets = availableTargets.length > 0;
  const statusMeta = liveStrategyScenarioStatusLabel(status);
  const triggerConditions = preserveStrategyItems(setup.trigger_conditions);
  const confirmationConditions = preserveStrategyItems(setup.confirmation_conditions);
  const gateReasons = preserveStrategyItems(setup.gate.reasons);

  return (
    <article className="live-strategy-scenario-card">
      <div className="live-strategy-panel-heading">
        <div><Target size={15} aria-hidden="true" /><h2>{setup.direction === "long" ? "多头场景" : "空头场景"}</h2></div>
        <FAStatusPill tone={scenarioTone(status)}>{dataBlocked ? "暂停参考" : statusMeta.label}</FAStatusPill>
      </div>
      {activeScenario === setup.direction ? <p className="live-strategy-scenario-active"><CheckCircle2 size={14} aria-hidden="true" />当前场景</p> : null}
      {paNoteText ? <p className={`live-strategy-scenario-pa-note is-${paNote?.priority ?? "secondary"}`}>模型注记：{paNoteText}</p> : null}
      {isBlocked ? <p className="live-strategy-scenario-blocked"><CircleAlert size={14} aria-hidden="true" />{pauseReason ?? "行情条件尚未完整核验"}；以下仅保留复盘字段。</p> : null}
      {dataBlocked && setup.status === "triggered" ? <p className="fa-muted-text">响应当时：已触发；当前暂停参考。</p> : null}
      <div className="live-strategy-scenario-values">
        <div><span>参考位</span><strong title={setup.reference_level?.role ?? undefined}>{setup.reference_level ? `${levelRoleLabel(setup.reference_level?.role)} ${formatNumber(setup.reference_level?.value)}` : "—"}</strong></div>
        <div><span>入场区</span><strong className="fa-num">{formatRange(setup.entry_zone)}</strong></div>
        <div><span>失效位</span><strong className="fa-num">{formatNumber(setup.invalidation_level)}</strong></div>
        <div><span>止损参考</span><strong className="fa-num">{formatNumber(setup.stop_reference)}</strong></div>
      </div>
      {hasTargets || missingTargetLabels.length > 0 ? (
        <div className="live-strategy-scenario-targets" aria-label={`${setup.direction === "long" ? "多头" : "空头"}目标与风险收益比`}>
          {availableTargets.map(({ label, target, riskReward }) => (
            <div key={label}>
              <span>{targetLabel(label)}</span>
              <strong className="fa-num">{formatNumber(target?.price)}</strong>
              <small title={target?.source_role ?? undefined}>{target?.source_role ? levelRoleLabel(target.source_role) : "来源角色待核验"}</small>
              <b className="fa-num">{riskReward === null ? "风险回报比未提供" : `风险回报比 1:${formatNumber(riskReward)}`}</b>
            </div>
          ))}
          {missingTargetLabels.length > 0 ? <p className="live-strategy-scenario-targets-missing">未提供：{missingTargetLabels.join("、")}</p> : null}
        </div>
      ) : null}
      <div className="live-strategy-scenario-lists">
        <div><span>触发条件</span><ListValue items={triggerConditions} empty="暂无触发条件。" /></div>
        <div><span>确认条件</span><ListValue items={confirmationConditions} empty="暂无确认条件。" /></div>
        <div><span>条件门禁阻断</span><ListValue items={gateReasons} empty={setup.gate.passed ? "条件门禁已通过。" : "暂无条件门禁说明。"} /></div>
      </div>
    </article>
  );
}

function NoTradeCard({ noTrade, activeScenario, dataBlocked, pauseReason }: { noTrade: LiveStrategyNoTrade; activeScenario: LiveStrategyScenariosProps["activeScenario"]; dataBlocked: boolean; pauseReason?: string | null }) {
  return (
    <article className="live-strategy-scenario-card live-strategy-no-trade-card">
      <div className="live-strategy-panel-heading">
        <div><Ban size={15} aria-hidden="true" /><h2>不交易场景</h2></div>
        <FAStatusPill tone={dataBlocked ? "dim" : "neutral"}>{dataBlocked ? "暂停参考" : "不交易"}</FAStatusPill>
      </div>
      {activeScenario === "no_trade" ? <p className="live-strategy-scenario-active"><CheckCircle2 size={14} aria-hidden="true" />当前场景</p> : null}
      {dataBlocked ? <p className="live-strategy-scenario-blocked"><CircleAlert size={14} aria-hidden="true" />{pauseReason ?? "等待完整数据恢复"}；以下仅供复盘。</p> : null}
      <div className="live-strategy-no-trade-range"><span>观望区间</span><strong className="fa-num">{formatRange(noTrade.range)}</strong></div>
      <div className="live-strategy-scenario-lists">
        <div><span>不交易原因</span><ListValue items={preserveStrategyItems(noTrade.reasons)} empty="暂无不交易原因。" /></div>
        <div><span>等待条件</span><ListValue items={preserveStrategyItems(noTrade.waiting_conditions)} empty="暂无等待条件。" /></div>
      </div>
    </article>
  );
}

export function LiveStrategyScenarios({ activeScenario, setups, noTrade, dataBlocked, strategyStatus, qualification, paSetupNotes }: LiveStrategyScenariosProps) {
  const longSetup = setups.find((setup) => setup.direction === "long");
  const shortSetup = setups.find((setup) => setup.direction === "short");
  const fallbackSetup = (direction: "long" | "short"): LiveStrategySetup => ({ direction, status: "unavailable", setup_id: null, reference_level: null, entry_zone: null, trigger_conditions: [], confirmation_conditions: [], invalidation_level: null, stop_reference: null, volatility_buffer: null, spread_buffer: null, targets: [], risk_reward: { tp1: null, tp2: null, tp3: null }, gate: { passed: false, reasons: [] }, calculation: { ruleset: null, inputs: {} } });
  const orderedSetups = [longSetup ?? fallbackSetup("long"), shortSetup ?? fallbackSetup("short")]
    .sort((left, right) => Number(right.direction === activeScenario && !dataBlocked) - Number(left.direction === activeScenario && !dataBlocked));
  const visibleActiveScenario = dataBlocked ? null : activeScenario;
  const scenarioLabel = visibleActiveScenario ? { long: "多头", short: "空头", no_trade: "不交易" }[visibleActiveScenario] : null;

  return (
    <section className="live-strategy-scenarios" aria-label="实时策略场景">
      <div className="live-strategy-scenarios-heading">
        <div className="v338-panel-title"><ShieldAlert size={15} aria-hidden="true" /><h2>执行策略 · 三路径对照</h2></div>
        <span>当前场景：<b>{dataBlocked ? "无法核验（上次结果仅供复盘）" : scenarioLabel ?? (strategyStatus === "WAITING" ? "等待关键位接近/确认" : strategyStatus === "SUSPENDED_DATA" ? "数据暂停" : "尚未激活")}</b></span>
      </div>
      <div className="live-strategy-scenarios-grid">
        {visibleActiveScenario === "no_trade" ? <NoTradeCard noTrade={noTrade} activeScenario={visibleActiveScenario} dataBlocked={dataBlocked} pauseReason={qualification?.reason} /> : null}
        {orderedSetups.map((setup) => <SetupCard key={setup.direction} setup={setup} activeScenario={visibleActiveScenario} dataBlocked={dataBlocked} pauseReason={qualification?.reason} paNote={findPaNote(setup, paSetupNotes)} />)}
        {visibleActiveScenario !== "no_trade" ? <NoTradeCard noTrade={noTrade} activeScenario={visibleActiveScenario} dataBlocked={dataBlocked} pauseReason={qualification?.reason} /> : null}
      </div>
    </section>
  );
}
