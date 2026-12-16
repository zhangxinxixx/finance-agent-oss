import type { MacroIndicatorView } from "@/types/market-monitor";
import type { RateWindow } from "@/adapters/ratesEdition";
import { researchDate } from "@/components/gold-workspace/goldPresentation";

export type Indicators = Record<string, MacroIndicatorView>;
export const periods: { key: RateWindow; label: string }[] = [
  { key: "day", label: "日变化" },
  { key: "week", label: "周变化" },
  { key: "month", label: "月内" },
];
export const spreads = ["YIELD_SPREAD_2Y_3M", "YIELD_SPREAD_10Y_2Y", "YIELD_SPREAD_30Y_10Y"] as const;
export const slopes = ["2Y−3M", "10Y−2Y", "30Y−10Y"];
export const valueText = (v: number | null | undefined, digits = 2) =>
  v == null || !Number.isFinite(v)
    ? "—"
    : v.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
export function signed(v: number | null | undefined, unit = "bp") {
  return v == null || !Number.isFinite(v)
    ? "—"
    : v.toLocaleString("zh-CN", { signDisplay: "exceptZero", maximumFractionDigits: 3 }) + " " + unit;
}

export function reading(m: MacroIndicatorView | undefined, unit?: string) {
  return m &&
    !["unavailable", "failed", "blocked", "rejected"].includes(m.status ?? "") &&
    (!unit || m.unit === unit) &&
    researchDate(m.date) &&
    typeof m.value === "number" &&
    Number.isFinite(m.value)
    ? m.value
    : null;
}
export function base(m: MacroIndicatorView | undefined, period: RateWindow) {
  if (!m || reading(m) === null || !m.date) return null;
  const [date, value, change] =
    period === "day"
      ? ([m.previous_date, m.previous_value, m.daily_change] as const)
      : period === "week"
        ? ([m.weekly_anchor_date, m.weekly_anchor_value, m.weekly_change] as const)
        : ([m.monthly_anchor_date, m.monthly_anchor_value, m.monthly_change] as const);
  if (!researchDate(date) || !date || date >= m.date || value == null || !Number.isFinite(value)) return null;
  return { date, value, change: typeof change === "number" && Number.isFinite(change) ? change : null };
}
export function rateChange(m: MacroIndicatorView | undefined, period: RateWindow) {
  const change = base(m, period)?.change;
  return change == null
    ? "—"
    : signed(m?.unit === "%" ? change * 100 : change, m?.unit === "%" ? "bp" : m?.unit);
}
export function datedValues(m: MacroIndicatorView | undefined, scale = 1) {
  const points = new Map<string, number>();
  if (!m || reading(m) === null || !m.date) return points;
  for (const { key } of [...periods].reverse()) {
    const p = base(m, key);
    if (p) points.set(p.date, p.value * scale);
  }
  points.set(m.date, m.value! * scale);
  return points;
}
export function nominalTenors(ms: Indicators) {
  const keys = new Set(["US03M", "US02Y", "US05Y", "US10Y", "US30Y"]);
  Object.keys(ms)
    .filter((k) => /^US\d+(?:\.\d+)?[MY]$/.test(k))
    .forEach((k) => keys.add(k));
  const months = (k: string) => Number(k.slice(2, -1)) * (k.endsWith("Y") ? 12 : 1);
  return Array.from(keys).sort((a, b) => months(a) - months(b));
}
export const tenorLabel = (s: string) => s.replace(/^(?:US|REAL)0?/, "");
export function comparison(ms: Indicators, period: RateWindow) {
  const tenors = nominalTenors(ms);
  const anchor =
    reading(ms.US10Y, "%") !== null ? ms.US10Y : tenors.map((k) => ms[k]).find((m) => reading(m, "%") !== null);
  const end = anchor?.date ?? null,
    start = base(anchor, period)?.date ?? null;
  const rows = tenors.map((key) => {
    const m = ms[key],
      pair = base(m, period);
    const current = m?.date === end ? reading(m, "%") : null;
    const same = current !== null && pair && start && pair.date === start ? pair : null;
    return {
      key,
      label: tenorLabel(key),
      current,
      previous: same?.value ?? null,
      bp: same?.change == null ? null : same.change * 100,
    };
  });
  return { start, end, rows };
}
