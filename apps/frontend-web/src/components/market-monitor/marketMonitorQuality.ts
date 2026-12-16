import type { MarketMonitorChange, MarketMonitorMetric } from "@/types/market-monitor";

/** 有值且非 unavailable：可展示（含历史/降级值），不代表已核验。 */
export function isDisplayable(metric: MarketMonitorMetric | undefined | null): metric is MarketMonitorMetric {
  if (!metric) return false;
  if (metric.status === "unavailable") return false;
  return metric.latest_value !== null && metric.latest_value !== undefined && metric.latest_value !== "";
}

/** 观测状态已核验：必须有值且后端状态为 ok；warn/error/info 一律不算。 */
export function isVerifiedCurrent(metric: MarketMonitorMetric | undefined | null): metric is MarketMonitorMetric {
  return isDisplayable(metric) && metric.status === "ok";
}

const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})(?:$|[T ])/;
const DAY_MS = 86_400_000;

interface ParsedDateKey {
  key: string;
  timestamp: number;
}

function parseDateKey(value: string | null | undefined): ParsedDateKey | null {
  if (!value) return null;
  const match = value.match(DATE_RE);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const leapYear = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const daysInMonth = [31, leapYear ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
  if (!Number.isInteger(year) || month < 1 || month > 12 || day < 1 || day > (daysInMonth ?? 0)) return null;

  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  date.setUTCHours(0, 0, 0, 0);
  const timestamp = date.getTime();
  if (!Number.isFinite(timestamp)) return null;
  return { key: `${match[1]}-${match[2]}-${match[3]}`, timestamp };
}

export interface MetricSampleWindow {
  earliest: string | null;
  latest: string | null;
  sameDay: boolean;
  spanDays: number | null;
  text: string;
}

export function sampleWindow(metrics: MarketMonitorMetric[]): MetricSampleWindow {
  const parsedDates = metrics.map((metric) => ({ raw: metric.latest_date, parsed: parseDateKey(metric.latest_date) }));
  if (parsedDates.some(({ raw, parsed }) => Boolean(raw && !parsed))) {
    return { earliest: null, latest: null, sameDay: false, spanDays: null, text: "时间待核验" };
  }
  if (parsedDates.some(({ raw }) => !raw)) {
    return { earliest: null, latest: null, sameDay: false, spanDays: null, text: "时间未提供" };
  }
  const dates = parsedDates.map(({ parsed }) => parsed as ParsedDateKey).sort((left, right) => left.timestamp - right.timestamp);
  if (dates.length === 0) return { earliest: null, latest: null, sameDay: false, spanDays: null, text: "时间未提供" };
  const earliest = dates[0];
  const latest = dates[dates.length - 1];
  const spanDays = Math.round((latest.timestamp - earliest.timestamp) / DAY_MS);
  return {
    earliest: earliest.key,
    latest: latest.key,
    sameDay: earliest.key === latest.key,
    spanDays,
    text: earliest.key === latest.key ? earliest.key : `${earliest.key} 至 ${latest.key}`,
  };
}

export type CrossAssetComparisonGateReason =
  | "no-data"
  | "date-unavailable"
  | "date-mismatch"
  | "change-unverified"
  | "no-direction"
  | "period-missing"
  | "unit-unknown";

export interface CrossAssetComparisonGate {
  ready: boolean;
  reason: CrossAssetComparisonGateReason | null;
  observation: MetricSampleWindow;
}

/**
 * The current market-monitor DTO has no authoritative comparison period or
 * start/end dates. Keep the date, change and unit checks useful for visible
 * diagnostics, but fail closed before any cross-asset direction conclusion.
 */
export function crossAssetComparisonGate(
  metrics: Array<MarketMonitorMetric | undefined>,
): CrossAssetComparisonGate {
  const present = metrics.filter((metric): metric is MarketMonitorMetric => Boolean(metric));
  const emptyWindow = sampleWindow([]);
  if (present.length === 0) {
    return { ready: false, reason: "no-data", observation: emptyWindow };
  }

  const observation = sampleWindow(present);
  if (observation.earliest === null || observation.latest === null || observation.spanDays === null) {
    return { ready: false, reason: "date-unavailable", observation };
  }
  if (!observation.sameDay) {
    return { ready: false, reason: "date-mismatch", observation };
  }
  if (metrics.some((metric) => !isVerifiedCurrent(metric))) {
    return { ready: false, reason: "change-unverified", observation };
  }
  if (present.some((metric) => changeDirection(metric.one_week_change) === "missing")) {
    return { ready: false, reason: "change-unverified", observation };
  }
  const directions = present.map((metric) => changeDirection(metric.one_week_change));
  if (!directions.some((direction) => direction === "up" || direction === "down")) {
    // Zero is a valid, verified flat reading, but an all-flat sample has no
    // directional evidence for a cross-asset conclusion.
    return { ready: false, reason: "no-direction", observation };
  }
  if (present.some((metric) => metricChangeUnit(metric) === null)) {
    return { ready: false, reason: "unit-unknown", observation };
  }

  // `latest_date` is only an observation date, not the end of the change
  // interval. Until the API exposes an authoritative interval, do not infer
  // one from extra object properties or from the one_week_change name.
  return { ready: false, reason: "period-missing", observation };
}

const CHANGE_UNIT_LABELS: Record<string, string> = {
  "%": "百分点",
  percent: "百分点",
  pct: "百分点",
  index: "点",
  contracts: "张",
  tonnes: "吨",
  "USD/oz": "美元/盎司",
  bp: "基点",
};

const CHANGE_VALUE_RE = /^([+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+))\s*(%|percent|pct)?$/i;

interface ParsedChangeValue {
  num: number;
  explicitUnit: string | null;
}

function parseChangeValue(value: MarketMonitorChange): ParsedChangeValue | null {
  if (typeof value === "number") return Number.isFinite(value) ? { num: value, explicitUnit: null } : null;
  if (typeof value !== "string") return null;
  const match = value.trim().match(CHANGE_VALUE_RE);
  if (!match) return null;
  const num = Number(match[1].replace(/,/g, ""));
  if (!Number.isFinite(num)) return null;
  return { num, explicitUnit: match[2] ? "%" : null };
}

/**
 * 后端未提供 change_unit；周变化按水平单位的同单位绝对变化推断。
 * 变化值本身带合法百分号后缀时，优先保留该显式单位。
 * 未知单位返回 null，由 UI 显示「单位待核验」。
 */
export function metricChangeUnit(metric: MarketMonitorMetric | undefined | null): string | null {
  const explicitUnit = parseChangeValue(metric?.one_week_change ?? null)?.explicitUnit;
  if (explicitUnit) return explicitUnit;
  const unit = String(metric?.unit ?? "").trim();
  if (!unit) return null;
  return CHANGE_UNIT_LABELS[unit] ?? null;
}

export function changeNumber(value: MarketMonitorChange): number | null {
  return parseChangeValue(value)?.num ?? null;
}

export type ChangeDirection = "up" | "down" | "flat" | "missing";

export function changeDirection(value: MarketMonitorChange): ChangeDirection {
  const num = changeNumber(value);
  if (num === null) return "missing";
  if (num > 0) return "up";
  if (num < 0) return "down";
  return "flat";
}

export function formatSignedChange(value: MarketMonitorChange): string {
  const num = changeNumber(value);
  if (num === null) return "—";
  return num.toLocaleString("zh-CN", { signDisplay: "always", maximumFractionDigits: 3 });
}

export function shortDate(value: string | null | undefined): string {
  const parsed = parseDateKey(value);
  return parsed ? parsed.key.slice(5, 10) : "—";
}
