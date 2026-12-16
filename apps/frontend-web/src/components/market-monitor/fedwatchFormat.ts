import type { FedWatchBin, FedWatchMeeting, FedWatchOfficialPolicy } from "@/hooks/useFedWatch";

const REASON_LABELS: Record<string, string> = {
  factor_stale: "超过时效阈值",
  latest_collection_failed_cached_snapshot: "最新采集失败 · 沿用缓存快照",
  latest_collection_not_materialized: "最新采集尚未物化为结果",
  dws_factor_unavailable: "尚无已入库概率快照",
  fedwatch_stale: "快照已过期 · 实时重定价停用",
  fedwatch_missing: "暂无快照",
  fedwatch_parse_failed: "源数据解析失败",
};

const PATTERN_LABELS: Record<string, string> = {
  insufficient_curve_coverage: "缺少年末对照，无法判断整条路径",
  mixed_path_shift: "不同期限变化方向不一致",
  year_end_terminal_repricing: "调整主要集中在年末",
  non_parallel_path_shift: "不同期限的调整幅度不一致",
  no_material_repricing: "市场定价变化有限",
  parallel_path_shift: "整条利率路径同步移动",
  front_end_repricing: "近端会议重定价主导",
  long_end_repricing: "远端路径重定价主导",
  near_term_steepening: "近端与远端分化",
  bull_steepening: "近端更趋宽松",
  bear_flattening: "近端更趋偏鹰",
};

export function formatFedWatchBjt(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return iso;
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Shanghai",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(new Date(ts));
    const map = Object.fromEntries(parts.map((part) => [part.type, part.value]));
    return `${map.year}-${map.month}-${map.day} ${map.hour}:${map.minute} BJT`;
  } catch {
    return iso;
  }
}

export function formatFedWatchAge(seconds: number | null | undefined): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) return "未知";
  if (seconds < 60) return `${Math.round(seconds)} 秒`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟`;
  if (seconds < 86_400) return `${(seconds / 3600).toFixed(1)} 小时`;
  return `${(seconds / 86_400).toFixed(1)} 天`;
}

export function formatOfficialPolicyRange(policy: FedWatchOfficialPolicy | null | undefined): string {
  if (!policy || typeof policy.lower !== "number" || typeof policy.upper !== "number") return "—";
  return `${policy.lower.toFixed(2)}% – ${policy.upper.toFixed(2)}%`;
}

export function fedwatchReasonLabel(reason: string | null | undefined): string {
  if (!reason) return "正常";
  return REASON_LABELS[reason] ?? reason;
}

export function fedwatchPathPatternLabel(pattern: string | null | undefined): string {
  if (!pattern) return "—";
  return PATTERN_LABELS[pattern] ?? pattern;
}

export type BinPosition = "below" | "at" | "above" | "unknown";

export function classifyTargetBin(
  bin: FedWatchBin,
  policy: FedWatchOfficialPolicy | null | undefined,
): BinPosition {
  if (bin.policy_classification === "cut" || bin.policy_classification === "below") return "below";
  if (bin.policy_classification === "hold" || bin.policy_classification === "at") return "at";
  if (bin.policy_classification === "hike" || bin.policy_classification === "above") return "above";
  if (!policy || typeof policy.lower !== "number" || typeof policy.upper !== "number") return "unknown";
  if (bin.target_high <= policy.lower + 1e-6) return "below";
  if (bin.target_low >= policy.upper - 1e-6) return "above";
  return "at";
}

export function meetingProbabilities(meeting: FedWatchMeeting) {
  return {
    below: meeting.prob_below_current_target === undefined ? meeting.cut_probability : meeting.prob_below_current_target,
    at: meeting.prob_at_current_target === undefined ? meeting.hold_probability : meeting.prob_at_current_target,
    above: meeting.prob_above_current_target === undefined ? meeting.hike_probability : meeting.prob_above_current_target,
  };
}

export function formatSignedBp(value: number | null | undefined, digits = 2): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const prefix = value > 0 ? "+" : "";
  return `${prefix}${value.toFixed(digits)} bp`;
}

export function formatProbability(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 1) return "—";
  if (value > 0 && value < 0.0005) return "<0.1%";
  if (value < 1 && value >= 0.9995) return ">99.9%";
  return (value * 100).toFixed(1) + "%";
}

export function formatBin(bin: FedWatchBin) {
  return bin.target_low.toFixed(2) + "–" + bin.target_high.toFixed(2) + "%";
}

// Rank reported bins without summing or inferring a policy move.
export function leadingBins(meeting?: FedWatchMeeting | null) {
  const bins = (meeting?.bins ?? []).filter(b => Number.isFinite(b.target_low) && Number.isFinite(b.target_high)
    && b.target_low < b.target_high && b.probability > 0 && b.probability <= 1);
  const top = Math.max(...bins.map(b => b.probability));
  return bins.filter(b => b.probability === top);
}

export function formatPp(value?: number | null) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return (value > 0 ? "+" : "") + value.toFixed(2);
}
