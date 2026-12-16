import { useManualGoldSnapshot } from "./useManualGoldSnapshot";

export interface GateFlowPoint {
  time: number;
  observed: boolean;
  mark_price: number | null;
  price_change: number | null;
  open_interest: number | null;
  oi_change: number | null;
  top_long: number | null;
  top_long_change: number | null;
  top_short: number | null;
  top_short_change: number | null;
  long_users: number | null;
  long_users_change: number | null;
  short_users: number | null;
  short_users_change: number | null;
  buy: number | null;
  sell: number | null;
  delta: number | null;
  cvd: number | null;
  long_liq: number | null;
  short_liq: number | null;
}

export interface FootprintCell {
  buy: number;
  sell: number;
  delta: number;
  trades: number;
}

export interface GateFootprint {
  status: "available" | "limited" | "empty";
  start: number;
  end: number;
  step: number;
  trade_count: number;
  first_trade_at: number | null;
  last_trade_at: number | null;
  rows: { low: number; high: number; total: number; cells: (FootprintCell | null)[] }[];
  columns: { time: number; buy: number | null; sell: number | null; delta: number | null; trades: number }[];
}

export interface GateFlowSnapshot {
  snapshot_id: string;
  status: "available" | "partial";
  observed_at: string;
  retrieved_at: string;
  start: number;
  end: number;
  observed: number;
  points: GateFlowPoint[];
  footprint: GateFootprint | { status: "unavailable" };
  totals: Pick<GateFlowPoint, "buy" | "sell" | "delta" | "long_liq" | "short_liq" | "oi_change" |
    "top_long_change" | "top_short_change" | "long_users_change" | "short_users_change" | "price_change">;
}

export function useGateFlow() {
  return useManualGoldSnapshot<GateFlowSnapshot>("gate-flow");
}
