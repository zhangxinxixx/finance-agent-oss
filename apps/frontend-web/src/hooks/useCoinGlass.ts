import { useManualGoldSnapshot } from "./useManualGoldSnapshot";

export interface CoinGlassSnapshot {
  snapshot_id: string;
  source_url: string;
  status: string;
  observed_at: string;
  retrieved_at: string;
  reference_market: { exchange: string; instrument: string };
  metrics: Record<string, number | null>;
  positioning?: { headline: string; detail: string; cross_check: string };
  funding_status?: string;
  funding_coverage?: { included: number | null; eligible: number | null; source_time_known: boolean };
  range_status?: string;
  distribution?: {
    symbols: string[];
    observed_at: string;
    open_interest_usd: number | null;
    venues: { name: string; oi_usd: number | null; share_pct: number | null; change_pct_24h: number | null }[];
  } | null;
}

export function useCoinGlass() {
  return useManualGoldSnapshot<CoinGlassSnapshot>("coinglass");
}
