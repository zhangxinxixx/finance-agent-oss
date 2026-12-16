import { useQuery } from "@tanstack/react-query";
import { fetchJson } from "@/adapters/apiClient";

interface HealthCheck {
  name: string;
  status: string;
  reason?: string;
  source?: string;
  job?: string;
  unit?: string;
  run_id?: string;
  percent?: number;
  last_trigger?: string;
  checked_at?: string;
  freshness?: string;
}

interface HealthSnapshot {
  checked_at: string;
  status: string;
  layers: Record<"infrastructure" | "scheduler" | "data", { status: string; checks: HealthCheck[] }>;
}

interface WarehouseSnapshot {
  checked_at: string;
  status: string;
  items: { source: string; status: string; reason?: string }[];
}

export interface DailyOperation {
  id: string;
  group: string;
  label: string;
  cadence: string;
  href: string;
  status: string;
  detail: string;
  schedule: string | null;
  run_state: string | null;
  run_id: string | null;
  evidence_id: string | null;
  reason_code?: string | null;
  diagnostic?: string;
  observed_at: string | null;
}

export interface VerifiedCmeInterest {
  report_id?: string;
  trade_date: string;
  phase: "FINAL" | "PRELIMINARY";
  source_sha256: string;
  binding_id: string;
  checked_fields: number;
  expiries: number;
  open_interest: number;
  oi_change: number;
  sides: Record<"CALL" | "PUT", { open_interest: number; oi_change: number }>;
  concentrations: Array<{ expiry: string; open_interest: number; peaks: Array<{
    side: "CALL" | "PUT"; strike: number; open_interest: number; oi_change: number | null;
  }> }>;
  settlement?: CmeSettlementMetrics;
}

export interface CmeSettlementMetrics {
  bulletin: string;
  available_at: string;
  printed_controls: number;
  sources: Record<"PG62" | "PG64", { sha256: string; acquired_at: string }>;
  net_gex: number | null;
  gamma_flips: number[] | null;
  months: Array<{
    expiry: string; last_trade_at: string; underlying: string; settlement: number;
    rows: number; modelled_rows: number; open_interest: number; modelled_oi: number;
    atm_iv: number | null; skew_25d: number | null; net_gex: number | null;
    peaks: Array<{ option_type: "CALL" | "PUT"; strike: number; open_interest: number; oi_change: number }>;
  }>;
}

interface DailyOperations {
  day: string;
  checked_at: string;
  observation: "current" | "archived" | "stale";
  items: DailyOperation[];
  cme_open_interest?: VerifiedCmeInterest | null;
}

export function useDailyOperations(day: string) {
  return useOperationsRead<DailyOperations>(`/api/monitoring/daily-operations?day=${encodeURIComponent(day)}`);
}

interface Publication {
  id: string;
  url: string;
  published_at: string;
}

interface GrokAlert extends Publication {
  title: string;
  publisher: string | null;
  summary?: string;
  content_kind: "event" | "institutional_view";
}

function useOperationsRead<T>(path: string) {
  return useQuery({
    queryKey: ["system-health", path],
    queryFn: ({ signal }) => fetchJson<T>(path, { signal }),
    retry: false,
  });
}

export function useSystemHealth() {
  return {
    health: useOperationsRead<HealthSnapshot>("/api/monitoring/system-health/latest"),
    warehouse: useOperationsRead<WarehouseSnapshot>("/api/monitoring/warehouse-freshness/latest"),
    alerts: useOperationsRead<{ alerts: GrokAlert[] }>("/api/news/grok/alerts"),
    translations: useOperationsRead<{ pending: Publication[] }>("/api/news/grok/translations/pending"),
  };
}
