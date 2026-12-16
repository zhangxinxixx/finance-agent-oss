import { fetchJson } from "@/adapters/apiClient";

export const periods = ["4h", "1h", "15m", "5m"] as const;
export type Period = typeof periods[number];
export type Candle = { t: string; o: number; h: number; l: number; c: number; gap: boolean };
export type Plan = {
  direction: "long" | "short"; entry_low: string; entry_high: string; stop: string;
  tp1: string; tp2: string; trade_permission: false; target_basis: string;
  title: string; condition: string; management: string; invalidation: string;
  rr1: string; rr2: string; stop_distance_usd: string;
};
export type Session = {
  schema: string; report_id: string; historical: boolean; execution_ready: false;
  frames: Record<Period, { candles: Candle[]; judgment: string; evidence: string[] }>;
  plans: Plan[]; chart_at: string | null; strategy_at: string | null; direction_at: string | null;
  source: string; status: string; market_close: string; as_of: string; quiet_hours: boolean;
  trade_date: string; report_cutoff: string; report_title: string; revision: string; summary: string; change: string;
};

export function sessionView(raw: unknown, reportId: string | null) {
  const data = raw as Session | undefined;
  if (data?.schema !== "session_pa.v1" || !data.report_id || (reportId !== null && data.report_id !== reportId)
    || data.execution_ready !== false || typeof data.historical !== "boolean"
    || !periods.every(k => Array.isArray(data.frames?.[k]?.candles) && Array.isArray(data.frames[k].evidence))
    || !Array.isArray(data.plans) || data.plans.some(p => p.trade_permission !== false)) return null;
  return data;
}

export async function fetchSessionStrategy(reportId: string | null, signal: AbortSignal) {
  const query = reportId === null ? "" : "?report_id=" + encodeURIComponent(reportId);
  const raw = await fetchJson<unknown>("/api/live-strategy/session-pa" + query, { signal });
  if (raw === null) return null;
  const view = sessionView(raw, reportId);
  if (!view || !view.report_id.startsWith("gold_session_research:") || !view.revision
    || !Number.isFinite(Date.parse(view.market_close))) throw new Error("短线策略版次不一致");
  return view;
}
