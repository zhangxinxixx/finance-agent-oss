import { isVerifiedCurrent } from "@/components/market-monitor/marketMonitorQuality";
import { formatMetricValue } from "@/components/market-monitor/format";
import type { GoldFact } from "@/types/gold-workspace";
import type { MarketMonitorMetric } from "@/types/market-monitor";

type Change = { value: number; unit: string } | null;
const unitLabels: Record<string, string> = { index: "点", contracts: "张", tonnes: "吨", B: "十亿美元", "USD/bbl": "美元/桶" };

export function metricReading(value: number | null, unit: string) {
  if (value == null) return "—";
  const amount = formatMetricValue(value, 3);
  return unit ? `${amount}${unit === "%" ? "%" : " " + (unitLabels[unit] ?? unit)}` : amount;
}

export function metricDelta(value: number, unit: string) {
  const text = value.toLocaleString("zh-CN", { signDisplay: "exceptZero", maximumFractionDigits: 3 });
  return unit ? `${text} ${unitLabels[unit] ?? unit}` : text;
}

// The monitor expresses changes in the level's unit. Convert percentage points to bp for display.
function periodChange(value: MarketMonitorMetric["one_week_change"] | undefined, unit?: string): Change {
  if (typeof value !== "number" || !Number.isFinite(value) || !unit) return null;
  return unit === "%" ? { value: value * 100, unit: "bp" } : { value, unit };
}

/** Match the instrument, time, unit and closing value before borrowing a longer window. */
export function comparableMetric(fact: GoldFact, metrics: MarketMonitorMetric[]) {
  return metrics.find(metric =>
    (metric.source_symbol ?? metric.key) === fact.key &&
    !metric.is_synthetic && isVerifiedCurrent(metric) && metric.unit === fact.unit &&
    metric.latest_value === fact.value && !!fact.observed_at && metric.latest_date === fact.observed_at &&
    fact.status !== "unverified" && fact.status !== "unavailable");
}

export function factorChanges(fact: GoldFact, metric?: MarketMonitorMetric): Change[] {
  if (fact.status === "unavailable" || fact.status === "unverified" || fact.value == null) return [null, null, null];
  const missingClose = fact.key === "XAUUSD" && (fact.comparison_value == null || fact.comparison_reason === "same_source_previous_close_missing");
  const observed = !missingClose && fact.change != null && fact.change_unit ? { value: fact.change, unit: fact.change_unit } : null;
  return [
    fact.change_window === "1d" ? observed : null,
    fact.change_window === "1w" ? observed : periodChange(metric?.one_week_change, metric?.unit),
    fact.change_window === "1mo" ? observed : periodChange(metric?.one_month_change, metric?.unit),
  ];
}
