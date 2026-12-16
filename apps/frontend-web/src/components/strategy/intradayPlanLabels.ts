import type { ActionState, AdsNumber } from "@/types/intraday-plan";

export const actionLabels: Record<ActionState, [string, string]> = {
  CANDIDATE_ACTIONABLE: ["候选条件已满足", "形态已确认，闭合报价在候选可接受范围内。"],
  PATTERN_CONFIRMED_PRICE_MISSED: ["形态成立，价格已错过", "触发形态成立，当前机会已错过，不追价。"],
  WAITING_FOR_SETUP: ["等待入场条件", "等待候选区域、确认形态与报价条件就绪。"],
  POSITION_MANAGEMENT: ["优先管理模拟持仓", "跟踪已有仓位的锁定风险、分批止盈和移动止损。"],
  EVENT_PAUSE_WINDOW: ["重大数据窗口 · 暂停新仓", "事件前 30 分钟至数据后 15 分钟暂停新仓。"],
  WAIT_H1_RECOVERY: ["等待 1H 收复", "1H 保护结构失守或方向冲突，等待收复后重新评估。"],
  SESSION_CLOSED_OR_QUIET: ["休市或静默期", "本时段暂停评估新仓。"],
  DATA_SUSPENDED: ["数据暂停", "本次读数不足以核验新的候选条件。"],
  NO_TRADE: ["观望", "当前方向未获许可。"],
};

export const levelStates: Record<string, string> = {
  UNTOUCHED: "尚未触及",
  TESTED_REJECTED: "触及后拒绝",
  BROKEN_AWAITING_RETEST: "突破待回踩",
  RETESTED_HELD: "回踩守住",
  SWEPT_RECLAIMED: "假破收回",
};

const labels: Record<string, string> = {
  S1: "S1 趋势回踩",
  S2: "S2 突破回踩",
  S3: "S3 假破收回",
  S4: "S4 区间边缘",
  long: "多头",
  short: "空头",
  LONG: "多头",
  SHORT: "空头",
  BULLISH: "偏多",
  BEARISH: "偏空",
  TRANSITION: "过渡",
  NEUTRAL: "中性",
  CONFLICTED: "证据冲突",
  UNKNOWN: "未知",
  UNCLEAR: "未明确",
  LONG_ONLY: "仅多",
  SHORT_ONLY: "仅空",
  RANGE_EDGES: "区间边缘",
  NONE: "观望",
  UPTREND_PROTECTED: "上行保护有效",
  DOWNTREND_PROTECTED: "下行保护有效",
  PROTECTION_BROKEN: "保护位失守",
  BOUNDED_RANGE: "有界区间",
  TRIGGERED: "已触发",
  WAITING_15M: "等待 15m",
  ARMED_WAITING_5M: "等待 5m",
  MISSED_TARGET_REACHED_EARLY: "未回踩先到 TP1",
  CANCELLED_H1_BROKEN: "1H 保护失效，已取消",
  INVALIDATED_STOP_ZONE: "止损区失效",
  EXPIRED_QUIET_HOURS: "静默期到期",
  WAITING_FOR_ENTRY_ZONE: "等待进入候选区",
  OPEN: "持仓中 · 初始止损",
  TRAILING_AFTER_TP1: "TP1 已平半 · 15m 跟踪中",
  CLOSED_AT_TP2: "TP2 全部止盈",
  CLOSED_AT_STOP: "触发止损离场",
  CLOSED_AT_BREAKEVEN: "保本离场",
  CLOSED_AT_TRAIL: "15m 跟踪止盈离场",
  CLOSED_AT_QUIET_HOURS: "静默期前平仓",
  CLOSED_AT_SESSION_END: "尾盘平仓",
  quote_missing: "缺少闭合报价",
  quote_invalid: "报价无效",
  quote_stale: "报价已陈旧",
  options_decision_unavailable: "当期 CME 期权判断暂不可用",
  dealer_position_unknown: "做市商持仓未知",
  batch_outside_current_session: "批次在当前时段之外",
  ASIA_OPEN: "亚洲早盘",
  EUROPE_PRE: "欧盘前",
  EVENT_PRE_WARNING: "重大数据预警",
  NY_PRE: "纽约盘前",
  EVENT_POST_EVAL: "数据后评估",
  NY_MORNING_REVIEW: "纽约上午复核",
  PRELIMINARY: "初版",
  FINAL: "终版",
  primary_resistance: "主要阻力",
  primary_support: "主要支撑",
  resistance: "阻力",
  support: "支撑",
  call_wall: "看涨期权墙",
  put_wall: "看跌期权墙",
  oi_concentration: "持仓密集区",
  tail_protection: "尾部保护",
  ...levelStates,
  ...Object.fromEntries(Object.entries(actionLabels).map(([key, [text]]) => [key, text])),
};

export function label(code?: string | null) {
  return code ? labels[code] ?? code : "—";
}

export function editionLabel(edition?: string | null) {
  if (!edition || edition === "NONE") return "暂未发布";
  return labels[edition] ?? edition;
}

export function sourceLabel(source?: string | null) {
  if (!source) return "—";
  if (source === "twelvedata_xauusd_5m") return "Twelve Data 5 分钟";
  if (source === "twelvedata_xauusd_15m") return "Twelve Data 15 分钟";
  return source;
}

export function value(number?: AdsNumber) {
  if (number == null || number === "") return "—";
  const raw = String(number).trim();
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return raw;
  const dot = raw.indexOf(".");
  if (dot !== -1 && raw.length - dot - 1 > 2) {
    return parsed.toFixed(2);
  }
  return raw;
}

export function rawValue(number?: AdsNumber) {
  return number == null || number === "" ? undefined : String(number);
}

export function band(low?: AdsNumber, high?: AdsNumber) {
  if (low == null && high == null) return "—";
  const lo = value(low);
  const hi = value(high);
  return lo === hi ? lo : `${lo}–${hi}`;
}

const clock = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

export function time(stamp?: string | null) {
  if (!stamp) return "—";
  const date = new Date(stamp);
  return Number.isFinite(date.getTime()) ? clock.format(date) : "—";
}

const LEVEL_ID_TS_RE = /^(\d+[hm])-([a-z]+)-(\d{4}-\d{2}-\d{2}T.+)$/i;
const LEVEL_ID_DATE_RE = /^(\d+[dw])-([a-z]+)-(\d{4}-\d{2}-\d{2})$/i;

export function formatLevelId(levelId: string): { title: string; detail: string | null; timeframe: string } {
  const trimmed = levelId.trim();
  const tsMatch = LEVEL_ID_TS_RE.exec(trimmed);
  if (tsMatch) {
    const tf = tsMatch[1].toUpperCase();
    const kind = tsMatch[2].toLowerCase() === "high" ? "高点" : tsMatch[2].toLowerCase() === "low" ? "低点" : tsMatch[2];
    const stamp = time(tsMatch[3]);
    return { title: `${tf} ${kind}`, detail: stamp === "—" ? null : stamp, timeframe: tf };
  }
  const dateMatch = LEVEL_ID_DATE_RE.exec(trimmed);
  if (dateMatch) {
    const tf = dateMatch[1].toUpperCase();
    const tfLabel = tf === "1D" ? "日线" : tf === "1W" ? "周线" : tf;
    const kind = dateMatch[2].toLowerCase() === "high" ? "高点" : dateMatch[2].toLowerCase() === "low" ? "低点" : dateMatch[2];
    const shortDate = dateMatch[3].slice(5).replace("-", "/");
    return { title: `${tfLabel}${kind}`, detail: shortDate, timeframe: tf };
  }
  return { title: trimmed, detail: null, timeframe: "OTHER" };
}

export type SemanticTone = "support" | "pressure" | "mixed" | "info" | "neutral";

export function judgmentTone(code?: string | null): SemanticTone {
  switch (code) {
    case "BULLISH":
    case "LONG_ONLY":
    case "UPTREND_PROTECTED":
    case "CANDIDATE_ACTIONABLE":
      return "support";
    case "BEARISH":
    case "SHORT_ONLY":
    case "DOWNTREND_PROTECTED":
    case "PROTECTION_BROKEN":
    case "WAIT_H1_RECOVERY":
    case "EVENT_PAUSE_WINDOW":
    case "DATA_SUSPENDED":
      return "pressure";
    case "CONFLICTED":
    case "TRANSITION":
    case "RANGE_EDGES":
    case "BOUNDED_RANGE":
    case "WAITING_FOR_SETUP":
    case "PATTERN_CONFIRMED_PRICE_MISSED":
      return "mixed";
    case "POSITION_MANAGEMENT":
      return "info";
    default:
      return "neutral";
  }
}
